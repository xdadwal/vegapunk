"""Host fixes: the executor runs `host_command` through a fake shell (never a real one)."""

import asyncio
import threading

from tests.agent_helpers import FakeDocker, FakeProvider, Turn, agent_factory
from tests.helpers import add_request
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

    def run(self, command, timeout, **kwargs):
        self.kwargs = kwargs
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
    assert tool_names("host") == ("host_command", "request_root")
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


# ---- root requests, the decision point and waiting

from datetime import timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from vegapunk.fixes import execute  # noqa: E402
from vegapunk.fixes.decide import Verdict  # noqa: E402
from vegapunk.options import Options  # noqa: E402
from vegapunk.watch import findings as findings_mod  # noqa: E402


class FakeDecider:
    def __init__(self, decision, reason=""):
        self.verdict = Verdict(decision, reason)
        self.checks = []

    def decide(self, check):
        self.checks.append(check)
        return self.verdict


def requests_of(db_path, fid):
    conn = connect(db_path)
    try:
        return store.requests(conn, fid)
    finally:
        conn.close()


def root_executor(settings, provider, shell, decider=None, calls=None) -> Executor:
    ex = make_executor(settings, provider, shell, calls)
    if decider is not None:
        ex._decider = decider
    return ex


ASK_ROOT = {"command": "apt-get install -y perl", "reason": "Needs root to install."}


def test_request_root_runs_nothing_and_is_recorded(settings, db_path):
    fid = make_host_fix(db_path)
    shell = FakeShell()
    provider = FakeProvider([Turn.tool("request_root", ASK_ROOT), Turn.text("Waiting on you.")])
    asyncio.run(run_to_end(make_executor(settings, provider, shell), fid))
    assert shell.commands == []
    shown = provider.requests[1].messages[-1].content[0].content
    assert "Asked the administrator to run it as root." in str(shown)
    [req] = requests_of(db_path, fid)
    assert req["as_root"] is True and req["source"] == "agent" and req["state"] == "pending"
    assert req["command"] == ASK_ROOT["command"] and req["reason"] == ASK_ROOT["reason"]
    assert steps(db_path, fid) == []  # a request is not a step


def test_request_root_checks_its_command_and_reason(settings, db_path):
    fid = make_host_fix(db_path)
    provider = FakeProvider(
        [
            Turn.tool("request_root", {"command": " ", "reason": "x"}),
            Turn.tool("request_root", {"command": "ls", "reason": "x" * 201}),
            Turn.tool("request_root", {"command": "ls", "reason": "two\nlines"}),
            Turn.text("ok"),
        ]
    )
    asyncio.run(run_to_end(make_executor(settings, provider, FakeShell()), fid))
    # "two\nlines" is folded to one line, so it is the only valid one
    assert [r["reason"] for r in requests_of(db_path, fid)] == ["two lines"]


def test_a_fix_with_pending_requests_ends_waiting(settings, db_path):
    fid = make_host_fix(db_path)
    provider = FakeProvider(
        [
            Turn.tool("host_command", {"command": "df -h /"}),
            Turn.tool("request_root", ASK_ROOT),
            Turn.text("I need root for the rest."),
        ]
    )
    asyncio.run(run_to_end(make_executor(settings, provider, FakeShell()), fid))
    fix = read_fix(db_path, fid)
    assert fix["status"] == "waiting" and fix["report"] == "I need root for the rest."
    assert fix["finished_at"] is None and fix["verification"] == "not_applicable"


def test_one_without_ends_as_before(settings, db_path):
    fid = make_host_fix(db_path)
    provider = FakeProvider([Turn.tool("host_command", {"command": "df"}), Turn.text("ok")])
    asyncio.run(run_to_end(make_executor(settings, provider, FakeShell()), fid))
    fix = read_fix(db_path, fid)
    assert fix["status"] == "done" and fix["verification"] == "pending"


def test_ask_verdict_turns_a_command_into_a_request(settings, db_path):
    fid = make_host_fix(db_path)
    shell = FakeShell()
    decider = FakeDecider("ask", "Looks risky.")
    provider = FakeProvider([Turn.tool("host_command", {"command": "rm -rf /x"}), Turn.text("ok")])
    asyncio.run(run_to_end(root_executor(settings, provider, shell, decider), fid))
    assert shell.commands == []
    [req] = requests_of(db_path, fid)
    assert (req["source"], req["as_root"], req["command"]) == ("decision", False, "rm -rf /x")
    assert steps(db_path, fid) == []
    assert read_fix(db_path, fid)["status"] == "waiting"
    [check] = decider.checks
    assert (check.command, check.as_root, check.asked_by) == ("rm -rf /x", False, "agent")
    assert check.fix_id == fid and check.finding_id is not None
    shown = provider.requests[1].messages[-1].content[0].content
    assert "administrator" in str(shown)


def test_refuse_verdict_records_a_refused_step(settings, db_path):
    fid = make_host_fix(db_path)
    shell = FakeShell()
    provider = FakeProvider([Turn.tool("host_command", {"command": "rm -rf /"}), Turn.text("no")])
    asyncio.run(
        run_to_end(root_executor(settings, provider, shell, FakeDecider("refuse", "No.")), fid)
    )
    assert shell.commands == []
    [step] = steps(db_path, fid)
    assert step["output"] == "Refused: No." and step["ok"] == 0
    fix = read_fix(db_path, fid)
    assert fix["status"] == "failed" and requests_of(db_path, fid) == []


def test_commands_get_the_fix_id_for_the_helper_label(settings, db_path):
    fid = make_host_fix(db_path)
    shell = FakeShell()
    provider = FakeProvider([Turn.tool("host_command", {"command": "df"}), Turn.text("ok")])
    asyncio.run(run_to_end(make_executor(settings, provider, shell), fid))
    assert shell.kwargs["fix_id"] == fid


def waiting_fix(settings, db_path, step_ok=None):
    """A host fix left waiting with one pending root request (and a user step, if asked)."""
    fid = make_host_fix(db_path)
    turns = [Turn.tool("request_root", ASK_ROOT), Turn.text("Waiting.")]
    if step_ok is not None:
        turns.insert(0, Turn.tool("host_command", {"command": "df"}))
    shell = FakeShell([ShellResult(0 if step_ok else 1, "out")])
    asyncio.run(run_to_end(make_executor(settings, FakeProvider(turns), shell), fid))
    assert read_fix(db_path, fid)["status"] == "waiting"
    return fid


def test_settle_ends_done_if_any_command_exited_0(settings, db_path):
    fid = waiting_fix(settings, db_path, step_ok=False)
    conn = connect(db_path)
    try:  # the user's command failed; the root request's command later exited 0
        store.add_step(
            conn,
            fid,
            tool="root_command",
            input="x",
            output="Exit code 0.",
            ok=True,
            now=NOW,
            running_only=False,
        )
    finally:
        conn.close()
    ex = make_executor(settings, FakeProvider([]), FakeShell())
    assert asyncio.run(ex.settle(fid)) == "done"
    fix = read_fix(db_path, fid)
    assert fix["status"] == "done" and fix["finished_at"] and fix["verification"] == "pending"
    assert asyncio.run(ex.settle(fid)) is None  # settled once


def test_settle_ends_failed_when_no_command_worked(settings, db_path):
    fid = waiting_fix(settings, db_path, step_ok=False)
    ex = make_executor(settings, FakeProvider([]), FakeShell())
    assert asyncio.run(ex.settle(fid)) == "failed"
    assert read_fix(db_path, fid)["verification"] == "not_applicable"


def test_resolving_the_finding_skips_pending_requests(settings, db_path):
    fid = waiting_fix(settings, db_path, step_ok=True)
    conn = connect(db_path)
    try:
        findings_mod.resolve(conn, "disk:host", NOW + timedelta(minutes=5))
    finally:
        conn.close()
    fix = read_fix(db_path, fid)
    assert fix["status"] == "done" and fix["report"].startswith("Closed: the finding was resolved.")
    assert fix["verification"] == "not_applicable"
    assert [r["state"] for r in requests_of(db_path, fid)] == ["skipped"]


def test_reviewing_the_finding_skips_pending_requests(settings, db_path):
    fid = waiting_fix(settings, db_path)
    conn = connect(db_path)
    try:
        finding_id = conn.execute("SELECT finding_id FROM fixes WHERE id = ?", (fid,)).fetchone()[0]
        assert findings_mod.review(conn, finding_id, NOW + timedelta(minutes=5))
    finally:
        conn.close()
    fix = read_fix(db_path, fid)
    assert fix["status"] == "failed" and fix["report"].startswith(
        "Closed: the finding was reviewed."
    )
    assert [r["state"] for r in requests_of(db_path, fid)] == ["skipped"]


def test_requests_expire_after_24h(settings, db_path):
    fid = waiting_fix(settings, db_path, step_ok=True)
    conn = connect(db_path)
    try:
        conn.execute(
            "UPDATE command_requests SET created_at = ?", (NOW.strftime("%Y-%m-%dT%H:%M:%SZ"),)
        )
        conn.commit()
    finally:
        conn.close()
    ex = make_executor(settings, FakeProvider([]), FakeShell())
    opts = Options.defaults()
    asyncio.run(ex.maintain(NOW + timedelta(hours=23), opts))
    assert read_fix(db_path, fid)["status"] == "waiting"
    asyncio.run(ex.maintain(NOW + timedelta(hours=24), opts))
    fix = read_fix(db_path, fid)
    assert fix["status"] == "done" and fix["report"].startswith("Skipped: no decision within 24")
    assert fix["verification"] == "pending"
    assert [r["state"] for r in requests_of(db_path, fid)] == ["skipped"]


def test_requests_do_not_count_against_the_action_budget(settings, db_path):
    fid = make_host_fix(db_path)
    calls: list[dict] = []
    provider = FakeProvider([Turn.tool("request_root", ASK_ROOT), Turn.text("ok")])
    asyncio.run(run_to_end(make_executor(settings, provider, FakeShell(), calls=calls), fid))
    gate = calls[0]["on_tool_call"]
    for _ in range(Options.defaults().fixes.max_actions + 20):
        assert gate(SimpleNamespace(name="request_root", input={})) is None
    assert gate(SimpleNamespace(name="host_command", input={})) is None  # budget untouched


def test_uid_0_gets_no_request_root(settings, db_path, monkeypatch):
    monkeypatch.setattr(execute, "running_as_root", lambda: True)
    fid = make_host_fix(db_path)
    calls: list[dict] = []
    provider = FakeProvider([Turn.tool("host_command", {"command": "df"}), Turn.text("ok")])
    asyncio.run(run_to_end(make_executor(settings, provider, FakeShell(), calls=calls), fid))
    names = [t.name for t in calls[0]["tools"]]
    assert "host_command" in names and "request_root" not in names


def test_a_stopped_fix_keeps_no_pending_request(settings, db_path):
    fid = waiting_fix(settings, db_path)
    conn = connect(db_path)
    try:
        assert store.finish(conn, fid, "stopped", "x", NOW) is False  # not running: untouched
    finally:
        conn.close()


def test_a_waiting_fix_survives_a_restart(settings, db_path):
    fid = waiting_fix(settings, db_path)
    conn = connect(db_path)
    try:
        store.interrupt_all(conn, NOW)
    finally:
        conn.close()
    assert read_fix(db_path, fid)["status"] == "waiting"


# ---- fix round 1: only commands that ran count; never settle mid-command; fail closed

from vegapunk.fixes.store import ROOT_TOOL  # noqa: E402
from vegapunk.fixes.tools import BUSY, build_action_tools  # noqa: E402


def host_tools(shell, **kwargs):
    recorded = []
    tools = build_action_tools(
        FakeActions(),
        kind="host",
        stop_timeout=30,
        shell=shell,
        on_outcome=lambda name, args, outcome, shown: recorded.append(
            (name, bool(getattr(outcome, "ok", True)))
        ),
        on_request=lambda *r: recorded.append(("request", r)),
        **kwargs,
    )
    return {t.name: t for t in tools}, recorded


def invoke(tool, **args):
    return tool.handler(**args)


def test_a_busy_host_command_is_not_a_success(settings, db_path):
    lock = threading.Lock()
    lock.acquire()
    tools, recorded = host_tools(FakeShell(), lock=lock)
    out = invoke(tools["host_command"], command="df")
    assert out == BUSY
    assert recorded == [("host_command", False)]


def test_two_concurrent_host_commands_count_one_success(settings, db_path):
    inside = threading.Event()
    block = threading.Event()

    class Slow(FakeShell):
        def run(self, command, timeout, **kwargs):
            inside.set()
            block.wait(5)
            return ShellResult(0, "ok")

    tools, recorded = host_tools(Slow())
    first = threading.Thread(target=lambda: invoke(tools["host_command"], command="a"))
    first.start()
    assert inside.wait(5)  # the first holds the action lock
    assert invoke(tools["host_command"], command="b") == BUSY
    block.set()
    first.join()
    assert sorted(recorded) == [("host_command", False), ("host_command", True)]


def add_steps(db_path, fid, *steps_):
    conn = connect(db_path)
    try:
        for tool, ok in steps_:
            store.add_step(
                conn, fid, tool=tool, input="x", output="o", ok=ok, now=NOW, running_only=False
            )
    finally:
        conn.close()


def test_only_command_steps_count_for_settle(settings, db_path):
    fid = waiting_fix(settings, db_path)
    add_steps(db_path, fid, ("host_command", False), ("verify", True), ("container_action", True))
    ex = make_executor(settings, FakeProvider([]), FakeShell())
    assert asyncio.run(ex.settle(fid)) == "failed"


def test_a_root_step_counts_for_settle(settings, db_path):
    fid = waiting_fix(settings, db_path)
    add_steps(db_path, fid, ("host_command", False), (ROOT_TOOL, True))
    ex = make_executor(settings, FakeProvider([]), FakeShell())
    assert asyncio.run(ex.settle(fid)) == "done"


def test_an_unknown_verdict_refuses(settings, db_path):
    fid = make_host_fix(db_path)
    shell = FakeShell()
    for decision in ("alow", None):
        decider = FakeDecider(decision)
        provider = FakeProvider([Turn.tool("host_command", {"command": "df"}), Turn.text("x")])
        fid = fid if decision == "alow" else make_host_fix(db_path, "Free space again.")
        asyncio.run(run_to_end(root_executor(settings, provider, shell, decider), fid))
        [step] = steps(db_path, fid)
        assert step["output"] == "Refused: unknown decision." and step["ok"] == 0
        conn = connect(db_path)
        conn.execute("UPDATE fixes SET status = 'failed' WHERE id = ?", (fid,))
        conn.commit()
        conn.close()
    assert shell.commands == []


def test_a_failing_decider_refuses(settings, db_path):
    class Broken:
        def decide(self, check):
            raise RuntimeError("boom")

    fid = make_host_fix(db_path)
    shell = FakeShell()
    provider = FakeProvider([Turn.tool("host_command", {"command": "df"}), Turn.text("x")])
    asyncio.run(run_to_end(root_executor(settings, provider, shell, Broken()), fid))
    [step] = steps(db_path, fid)
    assert step["ok"] == 0 and step["output"].startswith("Refused:") and shell.commands == []


def test_maintain_does_nothing_while_busy(settings, db_path):
    fid = waiting_fix(settings, db_path, step_ok=True)
    conn = connect(db_path)
    conn.execute("UPDATE command_requests SET created_at = '2026-01-01T00:00:00Z'")
    conn.commit()
    conn.close()
    ex = make_executor(settings, FakeProvider([]), FakeShell())
    with ex.hold_action():
        asyncio.run(ex.maintain(NOW + timedelta(days=3), Options.defaults()))
    assert read_fix(db_path, fid)["status"] == "waiting"
    asyncio.run(ex.maintain(NOW + timedelta(days=3), Options.defaults()))
    assert read_fix(db_path, fid)["status"] == "done"


def test_an_error_in_expiry_does_not_skip_the_discard(settings, db_path, monkeypatch):
    ex = make_executor(settings, FakeProvider([]), FakeShell())
    called = []

    async def discard(now, opts):
        called.append(1)

    def boom(*a):
        raise RuntimeError("x")

    monkeypatch.setattr(store, "expired_waiting", boom)
    monkeypatch.setattr(ex, "discard_expired", discard)
    asyncio.run(ex.maintain(NOW, Options.defaults()))
    assert called == [1]


def test_a_running_request_is_not_settled_under_its_command(settings, db_path):
    fid = waiting_fix(settings, db_path, step_ok=True)
    [req] = requests_of(db_path, fid)
    conn = connect(db_path)
    try:
        assert store.start_request(conn, req["id"], command=None, timeout=60, now=NOW)
        # resolving the finding skips only pending requests and leaves the fix waiting
        findings_mod.resolve(conn, "disk:host", NOW + timedelta(minutes=5))
        assert store.get(conn, fid)["status"] == "waiting"
        assert store.requests(conn, fid)[0]["state"] == "running"
    finally:
        conn.close()
    ex = make_executor(settings, FakeProvider([]), FakeShell())
    assert asyncio.run(ex.settle(fid)) is None  # still running
    conn = connect(db_path)
    try:
        store.finish_request(conn, req["id"], None)
    finally:
        conn.close()
    assert asyncio.run(ex.settle(fid)) == "done"


# ---- fix round 2: a command interrupted by a restart settles its fix

import pytest  # noqa: E402

from vegapunk.fixes import verify as verify_mod  # noqa: E402


def running_request(db_path, fid, as_root=True):
    [req] = requests_of(db_path, fid)
    conn = connect(db_path)
    try:
        conn.execute(
            "UPDATE command_requests SET as_root = ? WHERE id = ?", (int(as_root), req["id"])
        )
        conn.commit()
        assert store.start_request(
            conn, req["id"], command="apt-get -y upgrade", timeout=60, now=NOW
        )
    finally:
        conn.close()
    return req["id"]


def restart(db_path):
    conn = connect(db_path)
    try:
        store.interrupt_all(conn, NOW)
        return verify_mod.settle_interrupted(conn, NOW)
    finally:
        conn.close()


def test_a_command_interrupted_by_a_restart_settles_its_fix(settings, db_path):
    fid = waiting_fix(settings, db_path, step_ok=False)  # the user's command failed
    rid = running_request(db_path, fid)
    assert restart(db_path) == [fid]
    [req] = requests_of(db_path, fid)
    assert req["id"] == rid and req["state"] == "ran" and req["step_position"] is not None
    last = steps(db_path, fid)[-1]
    assert last["tool"] == ROOT_TOOL and last["ok"] == 0
    assert last["output"] == "Interrupted: Vegapunk stopped while this command ran."
    assert "apt-get -y upgrade" in last["input"]
    fix = read_fix(db_path, fid)
    assert fix["status"] == "failed" and fix["verification"] == "not_applicable"


def test_an_interrupted_command_leaves_a_fix_with_pending_requests_waiting(settings, db_path):
    fid = waiting_fix(settings, db_path)
    running_request(db_path, fid)
    conn = connect(db_path)
    add_request(conn, fid, "ls", "r", as_root=True, source="agent", now=NOW)
    conn.close()
    assert restart(db_path) == []
    assert read_fix(db_path, fid)["status"] == "waiting"


def test_an_interrupted_user_command_is_a_host_command_step(settings, db_path):
    fid = waiting_fix(settings, db_path, step_ok=True)  # an earlier command exited 0
    running_request(db_path, fid, as_root=False)
    restart(db_path)
    assert steps(db_path, fid)[-1]["tool"] == "host_command"
    fix = read_fix(db_path, fid)
    assert fix["status"] == "done" and fix["verification"] == "pending"


# ---- fix round 3: recovery is redacted, contained; closed findings are never verified


def test_an_interrupted_command_is_stored_redacted(settings, db_path):
    fid = waiting_fix(settings, db_path, step_ok=False)
    rid = running_request(db_path, fid)
    conn = connect(db_path)
    conn.execute(
        "UPDATE command_requests SET decided_command = ? WHERE id = ?",
        ("curl -H 'Authorization: Bearer sk-abcdefghijklmnop123456' x", rid),
    )
    conn.commit()
    conn.close()
    restart(db_path)
    last = steps(db_path, fid)[-1]
    assert "curl" in last["input"] and "abcdefghijklmnop123456" not in last["input"]


@pytest.mark.parametrize(
    "closed,note", [("resolved", "was resolved"), ("reviewed", "was reviewed")]
)
def test_a_fix_whose_finding_closed_during_its_command_is_not_verified(
    settings, db_path, closed, note
):
    fid = waiting_fix(settings, db_path, step_ok=True)
    running_request(db_path, fid)
    conn = connect(db_path)
    conn.execute(
        "UPDATE findings SET status = ?, key = 'restart_loop:web' "
        "WHERE id = (SELECT finding_id FROM fixes WHERE id = ?)",
        (closed, fid),
    )
    conn.commit()
    conn.close()
    restart(db_path)
    fix = read_fix(db_path, fid)
    assert fix["status"] == "done" and fix["verification"] == "not_applicable"
    assert f"Closed: the finding {note}." in fix["report"]


# ---- agent reliability (2026-12-09): one tool at a time, refunds, running out, notes

from logpose.messages import Message, TextBlock, ToolUseBlock  # noqa: E402

from vegapunk.ai import history  # noqa: E402
from vegapunk.ai.operator import NO_POINTERS  # noqa: E402
from vegapunk.options import OptionStore  # noqa: E402


def two_commands(first="df", second="du -sh /var", text=None) -> Turn:
    """One model turn that asks for two host commands at once."""
    blocks = [TextBlock(text=text)] if text else []
    blocks += [
        ToolUseBlock(id="toolu_a1", name="host_command", input={"command": first}),
        ToolUseBlock(id="toolu_a2", name="host_command", input={"command": second}),
    ]
    return Turn(message=Message(role="assistant", content=blocks), stop_reason="tool_use")


def raw_fix(db_path, fid) -> dict:
    conn = connect(db_path)
    try:
        return dict(conn.execute("SELECT * FROM fixes WHERE id = ?", (fid,)).fetchone())
    finally:
        conn.close()


def test_two_commands_in_one_turn_both_run_in_order(settings, db_path):
    fid = make_host_fix(db_path)
    shell = FakeShell([ShellResult(0, "a"), ShellResult(0, "b")])
    calls: list[dict] = []
    provider = FakeProvider([two_commands(), Turn.text("Freed space.")])
    asyncio.run(run_to_end(make_executor(settings, provider, shell, calls), fid))
    assert [c for c, _ in shell.commands] == ["df", "du -sh /var"]
    assert all(s["output"] != BUSY for s in steps(db_path, fid))
    assert calls[0]["max_concurrent_tools"] == 1
    assert calls[0]["pointer_min_chars"] == NO_POINTERS
    assert read_fix(db_path, fid)["status"] == "done"
    assert raw_fix(db_path, fid)["ran_out"] is None


def test_refused_commands_do_not_use_the_action_budget(settings, db_path):
    fid = make_host_fix(db_path)
    calls: list[dict] = []
    provider = FakeProvider([Turn.tool("host_command", {"command": "x"}), Turn.text("no")])
    ex = root_executor(settings, provider, FakeShell(), FakeDecider("refuse", "No."), calls)
    asyncio.run(run_to_end(ex, fid))
    assert ex._gate.actions_used == 0  # the refused one was handed back
    assert calls[0]["on_tool_call"](SimpleNamespace(name="host_command", input={})) is None


def test_an_asked_or_invalid_command_is_handed_back():
    refunds = []
    for decider, command in ((FakeDecider("ask", "Check."), "df"), (None, "")):
        tools, _ = host_tools(
            FakeShell(),
            decider=decider,
            on_refused=lambda: refunds.append(1),
        )
        invoke(tools["host_command"], command=command)
    assert len(refunds) == 2
    tools, _ = host_tools(FakeShell(), on_refused=lambda: refunds.append(1))
    assert invoke(tools["host_command"], command="df").startswith("Exit code 0.")
    assert len(refunds) == 2  # it ran: it counts


def test_a_fix_that_uses_every_command_says_so_and_the_next_proposal_sees_it(
    settings, db_path, tmp_path
):
    options = OptionStore(tmp_path / "vegapunk.toml", env={})
    options.save({"fixes.max_actions": 1}, None)
    fid = make_host_fix(db_path)
    provider = FakeProvider(
        [
            Turn.tool("host_command", {"command": "df"}, text="Checking the disk first."),
            Turn.tool("host_command", {"command": "rm /var/tmp/big"}),
            Turn.text("I checked the disk."),
        ]
    )
    ex = Executor(
        settings,
        FakeDocker(),
        FakeActions(),
        b"unused",
        NOW,
        agent_factory(provider),
        None,
        options,
        shell=FakeShell(),
    )
    asyncio.run(run_to_end(ex, fid))
    fix = raw_fix(db_path, fid)
    assert fix["status"] == "done" and fix["ran_out"] == "actions"
    assert "The agent used the one command allowed for this fix" in fix["report"]
    shown = str(provider.requests[2].messages[-1].content[0].content)
    assert "You have used the one command allowed for this fix." in shown
    conn = connect(db_path)
    try:
        text = history.fixes_text(conn, fix["finding_id"], "host", secret=None)
    finally:
        conn.close()
    assert "did not finish: ran out of commands" in text
    assert "Report: I checked the disk." in text  # in detail, though a command exited 0
    assert "Notes the agent wrote while carrying out the newest earlier fix:" in text
    assert "Checking the disk first." in text


def test_a_fix_cut_short_by_its_step_limit_records_it(settings, db_path, tmp_path):
    options = OptionStore(tmp_path / "vegapunk.toml", env={})
    options.save({"fixes.max_steps": 1}, None)
    fid = make_host_fix(db_path)
    provider = FakeProvider([Turn.tool("host_command", {"command": "df"}), Turn.text("x")])
    ex = Executor(
        settings,
        FakeDocker(),
        FakeActions(),
        b"unused",
        NOW,
        agent_factory(provider),
        None,
        options,
        shell=FakeShell(),
    )
    asyncio.run(run_to_end(ex, fid))
    assert raw_fix(db_path, fid)["ran_out"] == "steps"
