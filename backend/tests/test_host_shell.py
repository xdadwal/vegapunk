"""HostShell, run without entering the host: `/bin/sh -c` on this machine, in harmless ways."""

import inspect
import os
import threading
import time

import pytest

from vegapunk.host import shell as shell_module
from vegapunk.host.shell import CommandRefused, HostShell, check_command

LOCAL = HostShell(prefix=())


def test_public_methods_are_pinned():
    public = {
        n for n, _ in inspect.getmembers(HostShell, inspect.isfunction) if not n.startswith("_")
    }
    assert public == {"run", "kill", "available"}


def test_success_and_output():
    result = LOCAL.run("echo hello; echo oops >&2", timeout=10)
    assert result.exit_code == 0 and not result.timed_out and not result.stopped
    assert "hello" in result.output and "oops" in result.output


def test_a_failing_command_reports_its_exit_code():
    assert LOCAL.run("exit 3", timeout=10).exit_code == 3


def test_only_path_and_home_reach_the_command(monkeypatch):
    monkeypatch.setenv("VEGAPUNK_SECRET_THING", "sk-should-never-leak")
    out = LOCAL.run("env", timeout=10).output
    names = {line.split("=", 1)[0] for line in out.splitlines() if "=" in line}
    assert "sk-should-never-leak" not in out
    assert names <= {"PATH", "HOME", "PWD", "SHLVL", "_", "OLDPWD"}


def test_stdin_is_closed():
    result = LOCAL.run("cat; echo done", timeout=10)
    assert result.exit_code == 0 and "done" in result.output


def test_long_output_keeps_the_newest_part(monkeypatch):
    monkeypatch.setattr(shell_module, "MAX_OUTPUT_BYTES", 1000)
    result = LOCAL.run("i=0; while [ $i -lt 400 ]; do echo line$i; i=$((i+1)); done", timeout=10)
    assert "line399" in result.output and "line0\n" not in result.output
    assert len(result.output.encode()) <= 1000


def test_a_timeout_kills_the_whole_group(tmp_path):
    marker = tmp_path / "late"
    started = time.monotonic()
    result = LOCAL.run(f"(sleep 3; touch {marker}) & sleep 30", timeout=0.5)
    assert result.timed_out and result.exit_code is None
    assert time.monotonic() - started < 5
    time.sleep(3.5)
    assert not marker.exists()  # the child was killed with the group


def test_a_background_child_holding_the_output_cannot_hang_it():
    started = time.monotonic()
    result = LOCAL.run("sleep 30 & echo started", timeout=10)
    assert result.exit_code == 0 and "started" in result.output
    assert time.monotonic() - started < 5


def test_kill_stops_a_running_command():
    results = []
    worker = threading.Thread(target=lambda: results.append(LOCAL.run("sleep 30", timeout=60)))
    started = time.monotonic()
    worker.start()
    time.sleep(0.3)
    LOCAL.kill()
    worker.join(5)
    assert results and results[0].stopped and results[0].exit_code is None
    assert time.monotonic() - started < 5
    LOCAL.kill()  # nothing running: harmless


@pytest.mark.parametrize("bad", ["", "   ", "a\x00b", "x" * 4_001, "a\x1bb"])
def test_refused_commands(bad):
    with pytest.raises(CommandRefused):
        check_command(bad)
    with pytest.raises(CommandRefused):
        LOCAL.run(bad, timeout=1)


def test_newlines_and_tabs_are_fine():
    assert check_command("echo a\n\techo b") == "echo a\n\techo b"


def test_available_without_the_prefix_works():
    assert LOCAL.available() is None


def test_available_says_why_not(monkeypatch):
    if hasattr(os, "geteuid"):
        monkeypatch.setattr(os, "geteuid", lambda: 1000)
    assert HostShell().available().startswith("Vegapunk isn't running as root.")
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    assert "can't enter the host's namespaces" in HostShell(prefix=("/bin/false",)).available()
    missing = HostShell(prefix=("/no/such/nsenter",)).available()
    assert missing.endswith("See docs/host-fixes.md.")
