"""The one module that runs a command on the host: a shell command, as root, in the host's
namespaces, for an approved `host` fix and nothing else.

`host/docker.py` stays read-only and `host/actions.py` changes containers; this module runs
host commands. It needs Vegapunk to run as root with `privileged: true` and `pid: host`
(`compose.yaml`); `available()` says why it can't when it can't. On Docker Desktop the host
is Docker's own Linux VM.

Each command runs on its own (`/bin/sh -c`), with an environment of only PATH and HOME, so
none of Vegapunk's own environment reaches it; stdin is closed and stderr is merged into
stdout. It runs in a new session, so a timeout, Stop or shutdown kills its whole process
group. A command that leaves its group on purpose (`setsid`, a double fork) is not stopped.
The public methods are pinned by a test; adding one is a deliberate, reviewed step.
"""

import contextlib
import os
import signal
import subprocess
import threading
from collections import deque
from dataclasses import dataclass

# Enter every namespace of the host's first process: its filesystem, hostname, IPC, network,
# processes and cgroup (so a command is not killed with Vegapunk's container).
ENTER = (
    "nsenter",
    "--target",
    "1",
    "--mount",
    "--uts",
    "--ipc",
    "--net",
    "--pid",
    "--cgroup",
    "--",
)
SHELL = ("/bin/sh", "-c")
ENV = {
    "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
    "HOME": "/root",
}
MAX_OUTPUT_BYTES = 64 * 1024  # the newest part of a command's output is kept
MAX_COMMAND = 4_000  # characters
READER_JOIN = 2.0  # seconds to wait for the output after the command ends
PROBE_TIMEOUT = 5.0

NOT_ROOT = "Vegapunk isn't running as root."
NO_NAMESPACES = (
    "Vegapunk can't enter the host's namespaces: it needs `privileged: true` and `pid: host`."
)
SEE_DOCS = "See docs/host-fixes.md."


class CommandRefused(ValueError):
    """The command is not one Vegapunk will hand to the shell (empty, too long, a NUL)."""


@dataclass(frozen=True)
class ShellResult:
    exit_code: int | None  # None: it was killed (timeout or stop) before it exited
    output: str
    timed_out: bool = False
    stopped: bool = False


def check_command(command: str) -> str:
    if not isinstance(command, str) or not command.strip():
        raise CommandRefused("Give a command to run.")
    if len(command) > MAX_COMMAND:
        raise CommandRefused(f"A command can be up to {MAX_COMMAND:,} characters.")
    if any(not (c.isprintable() or c in "\n\t") for c in command):
        raise CommandRefused("A command can't hold control characters.")
    return command


class HostShell:
    def __init__(self, prefix: tuple[str, ...] = ENTER) -> None:
        # The prefix that enters the host; tests run with none.
        self._prefix = prefix
        self._lock = threading.Lock()
        self._running: subprocess.Popen | None = None
        self._stopped = False

    def run(self, command: str, timeout: float) -> ShellResult:
        """Run one command and wait for it, at most `timeout` seconds. Raises CommandRefused
        for a command it won't run."""
        check_command(command)
        proc = subprocess.Popen(
            [*self._prefix, *SHELL, command],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=dict(ENV),
            cwd="/",
            start_new_session=True,  # its own process group, killed as one
            close_fds=True,
        )
        with self._lock:
            self._running, self._stopped = proc, False
        kept: deque[bytes] = deque()
        size = 0

        def read() -> None:
            nonlocal size
            assert proc.stdout is not None
            for chunk in iter(lambda: proc.stdout.read1(8192), b""):  # type: ignore[union-attr]
                kept.append(chunk)
                size += len(chunk)
                while size - len(kept[0]) >= MAX_OUTPUT_BYTES:
                    size -= len(kept.popleft())

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        timed_out = False
        try:
            proc.wait(timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
        finally:
            # A background child may still hold the output open: end the whole group.
            self._kill_group(proc)
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(READER_JOIN)
            reader.join(READER_JOIN)
            with self._lock:
                stopped, self._running = self._stopped, None
            if proc.stdout is not None:
                with contextlib.suppress(OSError):
                    proc.stdout.close()
        data = b"".join(kept)[-MAX_OUTPUT_BYTES:]
        killed = timed_out or stopped
        return ShellResult(
            exit_code=None if killed else proc.returncode,
            output=data.decode("utf-8", errors="replace"),
            timed_out=timed_out,
            stopped=stopped and not timed_out,
        )

    def kill(self) -> None:
        """End the running command and everything in its process group (Stop, shutdown)."""
        with self._lock:
            proc = self._running
            if proc is not None:
                self._stopped = True
        if proc is not None:
            self._kill_group(proc)

    @staticmethod
    def _kill_group(proc: subprocess.Popen) -> None:
        with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
            os.killpg(proc.pid, signal.SIGKILL)

    def available(self) -> str | None:
        """None when host commands can run, else why not. Runs one harmless command (`true`
        in the host's namespaces, through its shell), at most PROBE_TIMEOUT seconds."""
        if hasattr(os, "geteuid") and os.geteuid() != 0 and self._prefix:
            return f"{NOT_ROOT} {SEE_DOCS}"
        try:
            done = subprocess.run(
                [*self._prefix, *SHELL, "true"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=dict(ENV),
                timeout=PROBE_TIMEOUT,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return f"{NO_NAMESPACES} {SEE_DOCS}"
        return None if done.returncode == 0 else f"{NO_NAMESPACES} {SEE_DOCS}"
