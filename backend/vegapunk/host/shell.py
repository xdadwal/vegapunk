"""The one module that runs a command on the host, for an approved `host` fix and nothing else.

`host/docker.py` stays read-only and `host/actions.py` changes containers; this module runs
host commands. Each command starts a short-lived helper container from Vegapunk's own image
through Docker (privileged, `pid: host`, no network, no mounts, no environment of Vegapunk's),
which runs `python -m vegapunk.host.enter` (`host/enter.py`): it enters the host and becomes
the owner's user (or root, for an approved root command) and runs the command with
`/bin/sh -l -c`. Vegapunk itself is neither root nor privileged. The helper is removed when
the command ends, times out or is stopped; any left over from a crash are removed at startup.

Docker keeps stdout and stderr apart: the output holds both, as Docker returns them, newest
64 KiB. stdin is never attached. If the helper can't enter or switch it exits 125 with one
line, which is the reason; a command is never retried as root. On Docker Desktop the host is
Docker's own Linux VM, where the user usually has no account: if a fixed `true` then runs as
root, host fixes work in root-only mode (`root_only`), where only approved root requests run.
The public methods are pinned by a test; adding one is a deliberate, reviewed step.
"""

import contextlib
import logging
import os
import re
import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from docker.errors import APIError
from requests.exceptions import ReadTimeout
from urllib3.exceptions import ReadTimeoutError

log = logging.getLogger(__name__)

MAX_OUTPUT_BYTES = 64 * 1024  # the newest part of a command's output is kept
MAX_COMMAND = 4_000  # characters
PROBE_TIMEOUT = 10.0  # a privileged helper can be slow to start on a small host
HELPER_PREFIX = "vegapunk-host-command-"
ROLE_LABEL = "vegapunk.role"
ROLE = "host-command"
FIX_LABEL = "vegapunk.fix"
# The name of the Vegapunk container that started a helper: the startup sweep removes only
# its own (a name, not an id, so a recreated Vegapunk still finds a crash's helpers).
OWNER_LABEL = "vegapunk.owner"
IMAGE_USER_UID = 10001  # the image's own user: compose ran without the owner's identity
KILLED = 137  # exit code of a process ended by SIGKILL (a kill, or the command itself)
ENTER_REFUSED = 125  # the helper's exit code when it can't enter or switch

PROBE_RUN_TIMEOUT = 15.0  # the tool probe runs a handful of `command -v`
# The tools the probe looks for; its output is checked against this list, so nothing the host
# prints can add a name the agent is told about.
TOOL_NAMES = (
    "docker",
    "podman",
    "systemctl",
    "journalctl",
    "apt",
    "dnf",
    "apk",
    "pacman",
    "perl",
    "python3",
    "curl",
    "du",
    "df",
    "find",
    "logrotate",
    "crontab",
    "snap",
    "nix",
    "brew",
)
# The one fixed script of the tool probe (never built from input). One `key=value` line each.
PROBE_SCRIPT = (
    "([ -r /etc/os-release ] && . /etc/os-release; printf 'os=%s\\n' \"${PRETTY_NAME:-$NAME}\"); "
    "printf 'user=%s\\n' \"$(id -un 2>/dev/null)\"; "
    'case "$(readlink -f /bin/sh 2>/dev/null)" in *busybox*) b=1;; *) b=0;; esac; '
    "printf 'busybox=%s\\n' $b; "
    "h=; for t in " + " ".join(TOOL_NAMES) + "; do "
    'command -v "$t" >/dev/null 2>&1 && h="$h $t"; done; '
    "printf 'have=%s\\n' \"$h\"; "
    'if [ -S "/run/user/$(id -u)/docker.sock" ]; then r=1; else r=0; fi; '
    "printf 'rootless=%s\\n' $r; "
    "printf 'home=%s\\n' \"$HOME\""
)
# The helper's line for a user with no account on the host (`host/enter.py` `lookup`): the one
# refusal after which root is tried, for root-only mode.
_UNKNOWN_UID = re.compile(r"uid \d+ doesn't exist on the host")
_HOME = re.compile(r"/[\x21-\x7e]{0,255}")  # an absolute path of printable characters
_USER = re.compile(r"[A-Za-z0-9._][A-Za-z0-9._-]{0,31}")

SEE_DOCS = "See docs/host-fixes.md."
NO_IDENTITY = "Set VEGAPUNK_UID and VEGAPUNK_GID: run scripts/setup.sh again."
NO_IMAGE = "Vegapunk can't find its own image to start a helper from. " + SEE_DOCS
PRIVILEGED_REFUSED = (
    "Docker refused to start a privileged helper container. Behind the Docker socket proxy "
    "(compose.socket-proxy.yaml) host commands can't run. " + SEE_DOCS
)
HELPER_FAILED = "Vegapunk couldn't start a helper container: {why}. " + SEE_DOCS


def _is_read_timeout(exc: BaseException) -> bool:
    """A Docker read timeout, however requests wrapped it (a ConnectionError can carry a
    urllib3 ReadTimeoutError as its cause or first argument)."""
    seen: set[int] = set()
    todo: list[Any] = [exc]
    while todo:
        e = todo.pop()
        if id(e) in seen or not isinstance(e, BaseException):
            continue
        seen.add(id(e))
        if isinstance(e, TimeoutError | ReadTimeout | ReadTimeoutError):
            return True
        todo += [e.__cause__, e.__context__, *e.args]
    return False


@dataclass(frozen=True)
class HostTools:
    """What the host has, as the probe found it (run as the configured user, not as root)."""

    os: str
    busybox: bool
    user: str
    available: tuple[str, ...]
    missing: tuple[str, ...]
    rootless_docker: bool
    home: str = ""


def parse_probe(output: str) -> HostTools | None:
    """The probe's output as `HostTools`, or None when it isn't the shape the script prints.
    Only names in TOOL_NAMES are kept; the OS name is one short printable line."""
    found: dict[str, str] = {}
    for line in output.splitlines():
        key, sep, value = line.partition("=")
        if sep and key in ("os", "user", "busybox", "have", "rootless", "home"):
            found[key] = value.strip()
    if not {"os", "user", "busybox", "have", "rootless"} <= set(found):
        return None
    user = found["user"]
    name = " ".join(found["os"].split())[:60]
    if not _USER.fullmatch(user) or not name.isprintable():
        return None
    if found["busybox"] not in ("0", "1") or found["rootless"] not in ("0", "1"):
        return None
    have = {w for w in found["have"].split() if w in TOOL_NAMES}
    return HostTools(
        os=name or "unknown",
        busybox=found["busybox"] == "1",
        user=user,
        available=tuple(t for t in TOOL_NAMES if t in have),
        missing=tuple(t for t in TOOL_NAMES if t not in have),
        rootless_docker=found["rootless"] == "1",
        home=found["home"] if _HOME.fullmatch(found.get("home", "")) else "",
    )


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
    def __init__(
        self,
        client_factory: Callable[[], Any],
        own_image: Callable[[], str | None],
        *,
        uid: int | None = None,
        gid: int | None = None,
        own_id: Callable[[], str | None] | None = None,
    ) -> None:
        self._client_factory = client_factory
        self._own_image = own_image
        self._own_id = own_id or (lambda: None)
        self._owner_name: str | None = None
        self._warned_owner = False
        # Root-only mode: the user has no account on the host (Docker Desktop's VM), but the
        # helper enters it as root. Only approved root requests run then; the reason says why.
        self._root_only: str | None = None
        # The identity is the one Vegapunk's own process runs as.
        self._uid = os.getuid() if uid is None else uid
        self._gid = os.getgid() if gid is None else gid
        self._lock = threading.Lock()
        self._running: Any = None
        self._probe_containers: set[Any] = set()  # probe helpers: only `stop_probes` ends them
        self._stopped = False

    @property
    def identity(self) -> tuple[int, int]:
        """The uid and gid host commands run as."""
        return self._uid, self._gid

    @property
    def root_only(self) -> str | None:
        """Why commands can't run as the user while root ones can (from the last
        `available`); None when they run as the user."""
        return self._root_only

    def run(
        self,
        command: str,
        timeout: float,
        *,
        as_root: bool = False,
        cwd: str | None = None,
        fix_id: int | None = None,
    ) -> ShellResult:
        """Run one command in a helper and wait for it, at most `timeout` seconds. Raises
        CommandRefused for a command it won't run."""
        check_command(command)
        image, reason = self._image()
        if reason:
            return ShellResult(exit_code=None, output=reason)
        if self._root_only and not as_root:  # never run as root in the user's place
            return ShellResult(
                exit_code=None, output=f"Commands can't run as the user: {self._root_only}."
            )
        if self._stop_requested():  # Stop held until the next fix starts (`clear_stop`)
            return ShellResult(exit_code=None, output="", stopped=True)
        return self._run(command, timeout, as_root, cwd, fix_id, image=image)

    def _image(self) -> tuple[str | None, str | None]:
        """Vegapunk's own image (looked up once per run) and, when the helper can't run,
        why not."""
        if self._uid == IMAGE_USER_UID:
            return None, NO_IDENTITY
        try:
            image = self._own_image()
        except Exception:
            image = None
        return (image, None) if image else (None, NO_IMAGE)

    def _command(self, command: str, as_root: bool, cwd: str | None) -> list[str]:
        argv = ["python", "-m", "vegapunk.host.enter", "--uid", str(self._uid)]
        argv += ["--gid", str(self._gid)]
        if as_root:
            argv.append("--root")
        if cwd:
            argv += ["--cwd", cwd]
        return [*argv, "--", command]

    def clear_stop(self) -> None:
        """Forget an earlier Stop. The executor calls it when a new fix starts, before the
        agent can call a tool; until then every `run` answers `stopped`."""
        with self._lock:
            self._stopped = False

    def _run(
        self,
        command: str,
        timeout: float,
        as_root: bool,
        cwd: str | None,
        fix_id: int | None,
        probe: bool = False,
        image: str | None = None,
    ) -> ShellResult:
        # A probe (`available`) is not a fix run: it ignores the stop flag and is never
        # registered as running, so `kill()` leaves it alone.
        track = not probe
        stop_now = self._stop_requested if track else (lambda: False)
        try:
            if not image:
                return ShellResult(exit_code=None, output=NO_IMAGE)
            client = self._client_factory()
            container = client.containers.create(
                image,
                self._command(command, as_root, cwd),
                name=f"{HELPER_PREFIX}{secrets.token_hex(6)}",
                labels={
                    ROLE_LABEL: ROLE,
                    FIX_LABEL: "" if fix_id is None else str(fix_id),
                    OWNER_LABEL: self._owner() or "",
                },
                privileged=True,
                pid_mode="host",
                network_mode="none",
                userns_mode="host",
                user="0",
                healthcheck={"test": ["NONE"]},  # not the image's own HEALTHCHECK
                # The helper's own log is capped; its output is read from it.
                log_config={
                    "Type": "json-file",
                    "Config": {"max-size": "1m", "max-file": "1"},
                },
            )
        except APIError as exc:
            if getattr(exc, "status_code", None) == 403:
                return ShellResult(exit_code=None, output=PRIVILEGED_REFUSED)
            return ShellResult(exit_code=None, output=HELPER_FAILED.format(why=type(exc).__name__))
        except Exception as exc:
            return ShellResult(exit_code=None, output=HELPER_FAILED.format(why=type(exc).__name__))
        with self._lock:
            if track:
                self._running = container
            else:
                self._probe_containers.add(container)
        code: int | None = None
        timed_out = False
        failed: str | None = None
        stopped = False
        kept = bytearray()
        try:
            if stop_now():  # a Stop that came while Docker was creating it
                stopped = True
            else:
                try:
                    container.start()
                except Exception:
                    if not stop_now():  # a Stop in between makes start refuse
                        raise
                if stop_now():
                    stopped = True
            if not stopped:
                try:
                    code = int(container.wait(timeout=timeout).get("StatusCode"))
                except Exception as exc:
                    if not stop_now():
                        if _is_read_timeout(exc):
                            timed_out = True
                        else:
                            failed = HELPER_FAILED.format(why=type(exc).__name__)
                stopped = stop_now()
            if (timed_out or stopped) and code is None:
                code = self._exited_by_itself(container)  # a kill that lost the race
            if code is not None and code != KILLED and not failed:
                timed_out = stopped = False
            if timed_out or stopped or failed:
                with contextlib.suppress(Exception):
                    container.kill()
            with contextlib.suppress(Exception):
                # Streamed, keeping only the newest part, so a flood of output can't fill memory.
                for chunk in container.logs(stdout=True, stderr=True, stream=True, follow=False):
                    kept += chunk
                    if len(kept) > 2 * MAX_OUTPUT_BYTES:
                        del kept[:-MAX_OUTPUT_BYTES]
        except Exception as exc:
            stopped = stop_now()  # a Stop makes whatever broke a stop, not a failure
            failed = None if stopped else HELPER_FAILED.format(why=type(exc).__name__)
            if stopped:
                with contextlib.suppress(Exception):
                    container.kill()
        finally:
            with self._lock:
                if track:
                    self._running = None
                else:
                    self._probe_containers.discard(container)
            with contextlib.suppress(Exception):
                container.remove(v=True, force=True)  # v: its anonymous volume too
        if failed:
            return ShellResult(exit_code=None, output=failed)
        killed = timed_out or stopped
        return ShellResult(
            exit_code=None if killed else code,
            output=bytes(kept[-MAX_OUTPUT_BYTES:]).decode("utf-8", errors="replace"),
            timed_out=timed_out,
            stopped=stopped and not timed_out,
        )

    @staticmethod
    def _exited_by_itself(container: Any) -> int | None:
        """The exit code of a helper that has already exited, else None."""
        try:
            container.reload()
            state = container.attrs["State"]
            if state.get("Status") == "exited" and state.get("ExitCode") not in (None, KILLED):
                return int(state["ExitCode"])
        except Exception:
            pass
        return None

    def _stop_requested(self) -> bool:
        with self._lock:
            return self._stopped

    def kill(self) -> None:
        """End the running command's helper (Stop, shutdown)."""
        with self._lock:
            container = self._running
            self._stopped = True  # seen by a run still creating or about to start its helper
        if container is not None:
            self._end(container)

    def _end(self, container: Any) -> None:
        """Kill a helper; one that is only created (Docker refuses to kill it) is removed so
        it can never start."""
        try:
            container.kill()
        except Exception:
            with contextlib.suppress(Exception):
                container.reload()
                if container.attrs["State"].get("Status") == "created":
                    container.remove(v=True, force=True)

    def stop_probes(self) -> None:
        """End a probe helper that is still running (shutdown). A fix's Stop (`kill`) never
        does."""
        with self._lock:
            containers = list(self._probe_containers)
        for container in containers:
            self._end(container)

    def available(self) -> str | None:
        """None when host commands can run, else why not. Starts one helper that runs `true`
        as the user, at most PROBE_TIMEOUT seconds; the helper's own 125 line is the reason.
        When the user has no account on the host but a fixed `true` runs as root, it is
        root-only mode (`root_only` says why) and this answers None: only approved root
        requests run."""
        self._root_only = None
        image, reason = self._image()
        if reason:
            return reason
        result = self._run("true", PROBE_TIMEOUT, False, None, None, probe=True, image=image)
        if result.exit_code == 0:
            return None
        if result.exit_code == ENTER_REFUSED:
            line = result.output.strip().splitlines()
            why = line[-1] if line else "The helper couldn't enter the host."
            if _UNKNOWN_UID.fullmatch(why):
                root = self._run("true", PROBE_TIMEOUT, True, None, None, probe=True, image=image)
                if root.exit_code == 0:
                    self._root_only = why
                    return None
            return why
        if result.timed_out:
            return f"The helper container didn't answer within {PROBE_TIMEOUT:g} s. {SEE_DOCS}"
        return result.output or f"The helper exited with code {result.exit_code}. {SEE_DOCS}"

    def probe(self) -> HostTools | None:
        """Which tools the host has: one fixed script, run as the configured user (as root
        only in root-only mode, where the user has no account) through the same helper, at
        most PROBE_RUN_TIMEOUT seconds. It ignores the Stop flag.
        None when the output isn't the expected shape; raises RuntimeError when the helper
        couldn't run it (the caller keeps what it knew)."""
        image, reason = self._image()
        if reason:
            raise RuntimeError("the helper is not set up")
        as_root = self._root_only is not None
        result = self._run(
            PROBE_SCRIPT, PROBE_RUN_TIMEOUT, as_root, None, None, probe=True, image=image
        )
        if result.exit_code != 0:
            raise RuntimeError("the probe did not finish")
        return parse_probe(result.output)

    def _owner(self) -> str | None:
        """The name of the container Vegapunk runs in; None when it can't be found."""
        if self._owner_name is None:
            try:
                own = self._own_id()
                if own:
                    self._owner_name = str(self._client_factory().containers.get(own).name)
            except Exception:
                self._owner_name = None
        return self._owner_name or None

    def remove_leftovers(self) -> int:
        """Remove the helper containers a crash of this Vegapunk left behind: named as a
        helper and labelled with this container's name. When Vegapunk can't find its own
        container, any helper by name and role (logged once). Returns how many."""
        client = self._client_factory()
        labels = [f"{ROLE_LABEL}={ROLE}"]
        owner = self._owner()
        if owner:
            labels.append(f"{OWNER_LABEL}={owner}")
        elif not self._warned_owner:
            self._warned_owner = True
            log.warning(
                "Vegapunk couldn't find its own container; leftover host-command helpers are "
                "matched by name and role only."
            )
        removed = 0
        for container in client.containers.list(
            all=True, filters={"label": labels if owner else labels[0]}
        ):
            if not str(getattr(container, "name", "")).startswith(HELPER_PREFIX):
                continue
            # Maybe another Vegapunk's helper, mid-command: without an owner, only a helper
            # that is no longer running is removed.
            if not owner and getattr(container, "status", "") not in ("exited", "created", "dead"):
                continue
            with contextlib.suppress(Exception):
                container.remove(v=True, force=True)
                removed += 1
        return removed
