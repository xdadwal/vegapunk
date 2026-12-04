"""Host fixes: the executor runs `host_command` through a fake shell (never a real one)."""

import asyncio
import threading

from tests.agent_helpers import FakeDocker, FakeProvider, Turn, agent_factory
from tests.test_fix_execute import CONFIG, KEY, NOW, FakeActions, read_fix
from vegapunk.db import connect
from vegapunk.fixes import store
from vegapunk.fixes.execute import NO_COMMAND_WORKED, Executor
from vegapunk.fixes.store import FixDraft
from vegapunk.fixes.tools import tool_names
from vegapunk.host.shell import CommandRefused, ShellResult, check_command
from vegapunk.watch.findings import FindingDraft, upsert_finding


class FakeShell:
    def __init__(self, results=None, reason=None, block=None):
        self.results = list(results or [ShellResult(0, "Filesystem  Use%\n/dev/sda1   91%")])
        self.reason = reason
        self.block = block  # an Event the command waits on, to test Stop
        self.commands: list[tuple[str, float]] = []
        self.killed = 0
        self.probes = 0
        self.events: list[str] = []

    def run(self, command, timeout):
        check_command(command)
        self.events.append("run")
        self.commands.append((command, timeout))
        if self.block is not None:
            self.block.wait(5)
            return ShellResult(None, "", stopped=True)
        return self.results.pop(0) if len(self.results) > 1 else self.results[0]

    def clear_stop(self):
        self.events.append("clear_stop")

    def kill(self):
        self.killed += 1
        if self.block is not None:
            self.block.set()

    def available(self):
        self.probes += 1
        return self.reason


def make_host_fix(db_path, prompt="Free space on /: check with df first.") -> int:
    conn = connect(db_path)
    try:
        finding = upsert_finding(
            conn,
            FindingDraft("host", "Disk is filling", "/ is 91% full.", "Free space.", ()),
            key="disk:host",
            trigger="watch",
            now=NOW,
        )
        fid = store.propose(
            conn,
            finding,
            FixDraft("host", "Free space on /.", prompt),
            target_id=None,
            target_name=store.HOST_TARGET,
            now=NOW,
        )
        store.decide(conn, fid, "approved", NOW)
        return fid
    finally:
        conn.close()


def make_executor(settings, provider, shell, calls=None) -> Executor:
    return Executor(
        settings,
        FakeDocker(),
        FakeActions(),
        b"unused",
        NOW,
        agent_factory(provider, calls),
        None,
        shell=shell,
    )


async def run_to_end(ex: Executor, fid: int, config=CONFIG) -> None:
    await ex.check_host()
    await ex.start(fid, config)
    await asyncio.wait([ex._task])


def steps(db_path, fid):
    conn = connect(db_path)
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM fix_steps WHERE fix_id = ?", (fid,))]
    finally:
        conn.close()


def test_the_host_tool_belongs_to_host_fixes_only():
    assert tool_names("host") == ("host_command",)
    for kind in ("container", "docker", "repository"):
        assert "host_command" not in tool_names(kind)


def test_a_host_fix_runs_commands_and_is_done_when_one_exits_0(settings, db_path):
    fid = make_host_fix(db_path)
    shell = FakeShell()
    calls: list[dict] = []
    provider = FakeProvider(
        [Turn.tool("host_command", {"command": "df -h /"}), Turn.text("/ is at 91%; I checked.")]
    )
    asyncio.run(run_to_end(make_executor(settings, provider, shell, calls), fid))
    fix = read_fix(db_path, fid)
    assert fix["status"] == "done" and fix["report"] == "/ is at 91%; I checked."
    assert shell.commands == [("df -h /", 60)]
    assert "host_command" in [t.name for t in calls[0]["tools"]]
    assert calls[0]["tool_timeout"] >= 70  # the command limit plus slack
    [step] = steps(db_path, fid)
    assert step["tool"] == "host_command" and step["ok"] == 1
    assert step["output"].startswith("Exit code 0.\nFilesystem")
    # the model saw the same
    shown = provider.requests[1].messages[-1].content[0].content
    assert "Exit code 0." in str(shown)


def test_only_failing_commands_fail_the_fix(settings, db_path):
    fid = make_host_fix(db_path)
    shell = FakeShell([ShellResult(1, "rm: cannot remove: Permission denied")])
    provider = FakeProvider(
        [Turn.tool("host_command", {"command": "rm /x"}), Turn.text("It didn't work.")]
    )
    asyncio.run(run_to_end(make_executor(settings, provider, shell), fid))
    fix = read_fix(db_path, fid)
    assert fix["status"] == "failed"
    assert fix["report"] == f"{NO_COMMAND_WORKED}\n\nIt didn't work."
    [step] = steps(db_path, fid)
    assert step["ok"] == 0 and step["output"].startswith("Exit code 1.")


def test_a_timeout_says_so(settings, db_path):
    fid = make_host_fix(db_path)
    shell = FakeShell([ShellResult(None, "partial", timed_out=True)])
    provider = FakeProvider([Turn.tool("host_command", {"command": "sleep 999"}), Turn.text("x")])
    asyncio.run(run_to_end(make_executor(settings, provider, shell), fid))
    [step] = steps(db_path, fid)
    assert step["output"].startswith("Stopped after 60 seconds, with everything it started.")
    assert step["ok"] == 0


def test_secrets_in_commands_and_output_are_redacted(settings, db_path):
    fid = make_host_fix(db_path)
    shell = FakeShell([ShellResult(0, f"key={KEY}\npassword=hunter2secret")])
    provider = FakeProvider(
        [
            Turn.tool("host_command", {"command": "echo password=hunter2secret; cat key"}),
            Turn.text("done"),
        ]
    )
    asyncio.run(run_to_end(make_executor(settings, provider, shell), fid))
    [step] = steps(db_path, fid)
    assert KEY not in step["output"] and "hunter2secret" not in step["output"]
    assert "hunter2secret" not in step["input"]
    sent = str(provider.requests[1].messages[-1].content)
    assert KEY not in sent and "hunter2secret" not in sent


def test_a_refused_command_is_said_not_run(settings, db_path):
    fid = make_host_fix(db_path)
    shell = FakeShell()
    provider = FakeProvider([Turn.tool("host_command", {"command": "  "}), Turn.text("x")])
    asyncio.run(run_to_end(make_executor(settings, provider, shell), fid))
    [step] = steps(db_path, fid)
    assert step["output"] == "Give a command to run." and shell.commands == []
    assert CommandRefused


def test_a_host_that_cannot_run_commands_fails_the_fix_before_the_model(settings, db_path):
    fid = make_host_fix(db_path)
    shell = FakeShell(reason="Vegapunk isn't running as root. See docs/host-fixes.md.")
    provider = FakeProvider([])
    asyncio.run(run_to_end(make_executor(settings, provider, shell), fid))
    fix = read_fix(db_path, fid)
    assert fix["status"] == "failed" and fix["report"].startswith("Vegapunk isn't running as root.")
    assert provider.requests == []


def test_stop_kills_the_running_command(settings, db_path):
    fid = make_host_fix(db_path)
    block = threading.Event()
    shell = FakeShell(block=block)
    provider = FakeProvider(
        [Turn.tool("host_command", {"command": "sleep 999"}), Turn.text("x")], repeat_last=True
    )

    async def go():
        ex = make_executor(settings, provider, shell)
        await ex.check_host()
        await ex.start(fid, CONFIG)
        for _ in range(200):
            if shell.commands:
                break
            await asyncio.sleep(0.01)
        assert await ex.stop(fid)
        await asyncio.wait([ex._task])

    asyncio.run(go())
    assert shell.killed >= 1
    fix = read_fix(db_path, fid)
    assert fix["status"] == "stopped"
    assert "A command was running and was stopped" in fix["report"]


def test_shutdown_kills_the_running_command(settings, db_path):
    fid = make_host_fix(db_path)
    block = threading.Event()
    shell = FakeShell(block=block)
    provider = FakeProvider([Turn.tool("host_command", {"command": "sleep 999"})], repeat_last=True)

    async def go():
        ex = make_executor(settings, provider, shell)
        await ex.check_host()
        await ex.start(fid, CONFIG)
        for _ in range(200):
            if shell.commands:
                break
            await asyncio.sleep(0.01)
        await ex.shutdown()

    asyncio.run(go())
    assert shell.killed >= 1


def test_the_host_check_is_cached_and_rechecked_only_while_unavailable(settings, monkeypatch):
    from datetime import timedelta

    from vegapunk.fixes import execute

    shell = FakeShell(reason="no")
    ex = make_executor(settings, FakeProvider([]), shell)

    async def go():
        assert await ex.check_host() == "no"
        assert await ex.check_host() == "no"  # within a minute: cached
        assert shell.probes == 1
        monkeypatch.setattr(execute, "HOST_RECHECK", timedelta(0))
        shell.reason = None
        assert await ex.check_host() is None
        assert await ex.check_host() is None  # available: not probed again
        assert shell.probes == 2
        assert ex.host_reason is None

    asyncio.run(go())


def test_without_a_shell_host_fixes_cannot_run(settings):
    ex = Executor(settings, FakeDocker(), FakeActions(), b"k", NOW)
    assert asyncio.run(ex.check_host()) == "Host fixes can't run here."


def test_a_new_fix_run_clears_an_old_stop_before_any_tool_runs(settings, db_path):
    fid = make_host_fix(db_path)
    shell = FakeShell()
    provider = FakeProvider([Turn.tool("host_command", {"command": "df"}), Turn.text("ok")])
    asyncio.run(run_to_end(make_executor(settings, provider, shell), fid))
    assert shell.events == ["clear_stop", "run"]
