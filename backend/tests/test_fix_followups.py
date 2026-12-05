"""Follow-ups to host commands as the user: the fix flow's edges (fake shell only)."""

import asyncio
import threading

import pytest
from logpose import RunTimeoutError

from tests.agent_helpers import FakeProvider, Turn
from tests.test_fix_execute import CONFIG, NOW, read_fix
from tests.test_fix_host import (
    ASK_ROOT,
    FakeDecider,
    FakeShell,
    make_executor,
    make_host_fix,
    requests_of,
    root_executor,
    run_to_end,
    steps,
    waiting_fix,
)
from vegapunk.db import connect
from vegapunk.fixes import store
from vegapunk.fixes.execute import ExecutorBusy, RequestConflict
from vegapunk.options import Options


def run_sql(db_path, sql, *args):
    conn = connect(db_path)
    try:
        conn.execute(sql, args)
        conn.commit()
    finally:
        conn.close()


# ---- item 4: each part of maintain is contained


def test_an_error_in_the_probe_does_not_skip_the_discard(settings, db_path, monkeypatch):
    ex = make_executor(settings, FakeProvider([]), FakeShell())
    called = []

    async def discard(now, opts):
        called.append(1)

    async def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(ex, "probe_tools", boom)
    monkeypatch.setattr(ex, "discard_expired", discard)
    asyncio.run(ex.maintain(NOW, Options.defaults()))
    assert called == [1]


def test_an_error_in_the_sweep_does_not_skip_the_rest(settings, db_path, monkeypatch):
    ex = make_executor(settings, FakeProvider([]), FakeShell())
    called = []

    async def discard(now, opts):
        called.append(1)

    def boom(*a):
        raise RuntimeError("x")

    monkeypatch.setattr(store, "stuck_waiting", boom)
    monkeypatch.setattr(ex, "discard_expired", discard)
    asyncio.run(ex.maintain(NOW, Options.defaults()))
    assert called == [1]


# ---- item 5: a waiting run records no error


def test_a_waiting_run_is_recorded_with_no_error(settings, db_path):
    fid = waiting_fix(settings, db_path)
    conn = connect(db_path)
    try:
        run = conn.execute("SELECT outcome, error FROM agent_runs WHERE fix_id = ?", (fid,))
        row = run.fetchone()
    finally:
        conn.close()
    assert row["outcome"] == "done" and row["error"] is None


# ---- item 6: Stop, timeout and the decision point, with requests


def test_stopping_a_running_fix_with_requests_ends_it_stopped_and_skips_them(settings, db_path):
    fid = make_host_fix(db_path)
    shell = FakeShell(block=threading.Event())
    provider = FakeProvider(
        [
            Turn.tool("request_root", ASK_ROOT),
            Turn.tool("host_command", {"command": "sleep 999"}),
            Turn.text("x"),
        ],
        repeat_last=True,
    )

    async def go():
        ex = make_executor(settings, provider, shell)
        await ex.check_host()
        await ex.start(fid, CONFIG)
        for _ in range(300):
            if shell.commands:
                break
            await asyncio.sleep(0.01)
        assert await ex.stop(fid)
        await asyncio.wait([ex._task])

    asyncio.run(go())
    assert read_fix(db_path, fid)["status"] == "stopped"
    [req] = requests_of(db_path, fid)
    assert req["state"] == "skipped" and req["skipped_by"] == "auto"


def test_a_timed_out_run_skips_its_requests(settings, db_path):
    fid = make_host_fix(db_path)
    provider = FakeProvider(
        [Turn.tool("request_root", ASK_ROOT), Turn.fail(RunTimeoutError("s", [], 600))]
    )
    asyncio.run(run_to_end(make_executor(settings, provider, FakeShell()), fid))
    fix = read_fix(db_path, fid)
    assert fix["status"] == "failed" and "took too long" in fix["report"]
    [req] = requests_of(db_path, fid)
    assert req["state"] == "skipped"


def test_a_raising_decider_refuses_an_admin_run(settings, db_path):
    class Broken:
        def decide(self, check):
            raise RuntimeError("boom")

    fid = waiting_fix(settings, db_path)
    shell = FakeShell()
    ex = root_executor(settings, FakeProvider([]), shell, Broken())
    [req] = requests_of(db_path, fid)
    asyncio.run(ex.run_request(fid, req["id"], None, 60))
    assert shell.commands == []
    assert steps(db_path, fid)[-1]["output"] == "Refused: the decision could not be made."


# ---- item 7: a refusal with no reason


@pytest.mark.parametrize("reason", ["", None])
def test_a_refusal_without_a_reason_says_just_refused(settings, db_path, reason):
    fid = make_host_fix(db_path)
    shell = FakeShell()
    provider = FakeProvider([Turn.tool("host_command", {"command": "df"}), Turn.text("x")])
    ex = root_executor(settings, provider, shell, FakeDecider("refuse", reason))
    asyncio.run(run_to_end(ex, fid))
    assert steps(db_path, fid)[0]["output"] == "Refused."


@pytest.mark.parametrize("reason", ["", None])
def test_an_admin_run_refused_without_a_reason_says_just_refused(settings, db_path, reason):
    fid = waiting_fix(settings, db_path)
    shell = FakeShell()
    ex = root_executor(settings, FakeProvider([]), shell, FakeDecider("refuse", reason))
    [req] = requests_of(db_path, fid)
    asyncio.run(ex.run_request(fid, req["id"], None, 60))
    assert steps(db_path, fid)[-1]["output"] == "Refused." and shell.commands == []


# ---- item 8: a fix that ends done after its finding closed is not verified


@pytest.mark.parametrize("closed", ["resolved", "reviewed"])
def test_finish_done_on_a_closed_finding_is_not_applicable(settings, db_path, closed):
    fid = make_host_fix(db_path)
    run_sql(
        db_path,
        "UPDATE findings SET status = ?, key = 'restart_loop:web' "
        "WHERE id = (SELECT finding_id FROM fixes WHERE id = ?)",
        closed,
        fid,
    )
    ex = make_executor(settings, FakeProvider([]), FakeShell())
    run_sql(db_path, "UPDATE fixes SET status = 'running' WHERE id = ?", fid)
    assert asyncio.run(ex._finish(fid, "done", "It worked."))
    fix = read_fix(db_path, fid)
    assert fix["status"] == "done" and fix["verification"] == "not_applicable"


# ---- item 9: a sweep settles a waiting fix with nothing left to decide


def test_maintain_settles_a_waiting_fix_with_no_open_request(settings, db_path):
    fid = waiting_fix(settings, db_path, step_ok=True)
    run_sql(db_path, "UPDATE command_requests SET state = 'skipped' WHERE fix_id = ?", fid)
    assert read_fix(db_path, fid)["status"] == "waiting"
    ex = make_executor(settings, FakeProvider([]), FakeShell())
    asyncio.run(ex.maintain(NOW, Options.defaults()))
    assert read_fix(db_path, fid)["status"] == "done"


def test_the_sweep_leaves_a_fix_with_a_pending_or_running_request(settings, db_path):
    pending = waiting_fix(settings, db_path)
    ex = make_executor(settings, FakeProvider([]), FakeShell())
    asyncio.run(ex.maintain(NOW, Options.defaults()))
    assert read_fix(db_path, pending)["status"] == "waiting"
    run_sql(db_path, "UPDATE command_requests SET state = 'running' WHERE fix_id = ?", pending)
    asyncio.run(ex.maintain(NOW, Options.defaults()))
    assert read_fix(db_path, pending)["status"] == "waiting"


def test_the_sweep_does_not_run_while_a_fix_runs(settings, db_path):
    fid = waiting_fix(settings, db_path)
    run_sql(db_path, "UPDATE command_requests SET state = 'skipped' WHERE fix_id = ?", fid)
    ex = make_executor(settings, FakeProvider([]), FakeShell())
    with ex.hold_action():
        asyncio.run(ex.maintain(NOW, Options.defaults()))
    assert read_fix(db_path, fid)["status"] == "waiting"


# ---- item 10: a given note and a closed finding


def test_a_given_note_keeps_the_closed_note_after_it(settings, db_path):
    fid = waiting_fix(settings, db_path)
    run_sql(
        db_path,
        "UPDATE findings SET status = 'resolved' "
        "WHERE id = (SELECT finding_id FROM fixes WHERE id = ?)",
        fid,
    )
    conn = connect(db_path)
    try:
        store.settle_waiting(conn, fid, NOW, "Skipped: no decision within 24 hours.")
    finally:
        conn.close()
    report = read_fix(db_path, fid)["report"]
    first, second = (
        report.index("Skipped: no decision"),
        report.index("Closed: the finding was resolved."),
    )
    assert first < second < report.index("Waiting.")


def test_a_closed_note_given_is_not_doubled(settings, db_path):
    fid = waiting_fix(settings, db_path)
    run_sql(
        db_path,
        "UPDATE findings SET status = 'resolved' "
        "WHERE id = (SELECT finding_id FROM fixes WHERE id = ?)",
        fid,
    )
    conn = connect(db_path)
    try:
        store.settle_waiting(conn, fid, NOW, store.CLOSED_RESOLVED)
    finally:
        conn.close()
    assert read_fix(db_path, fid)["report"].count("Closed: the finding was resolved.") == 1


# ---- item 11: a fix starting meets an admin command holding the lock


def test_start_refuses_when_the_action_lock_was_taken_meanwhile(settings, db_path, monkeypatch):
    fid = make_host_fix(db_path)
    ex = make_executor(settings, FakeProvider([]), FakeShell())
    monkeypatch.setattr(ex, "busy", lambda: False)  # the check before it passed

    async def go():
        with ex.hold_action(), pytest.raises(ExecutorBusy):
            await ex.start(fid, CONFIG)
        assert not ex.running()

    asyncio.run(go())
    assert read_fix(db_path, fid)["status"] == "approved"


def test_an_admin_command_refuses_when_a_fix_started_meanwhile(settings, db_path):
    fid = waiting_fix(settings, db_path)
    ex = make_executor(settings, FakeProvider([]), FakeShell())
    [req] = requests_of(db_path, fid)
    ex._starting = True  # a fix has just begun to start
    with pytest.raises(ExecutorBusy):
        asyncio.run(ex.run_request(fid, req["id"], None, 60))
    assert not ex._action_lock.locked()


# ---- item 12: only a conflict is a 409


def test_a_decided_request_is_a_conflict(settings, db_path):
    fid = waiting_fix(settings, db_path)
    ex = make_executor(settings, FakeProvider([]), FakeShell())
    [req] = requests_of(db_path, fid)
    asyncio.run(ex.run_request(fid, req["id"], None, 60))
    with pytest.raises(RequestConflict):
        asyncio.run(ex.run_request(fid, req["id"], None, 60))
    with pytest.raises(RequestConflict):
        asyncio.run(ex.run_request(fid, req["id"] + 99, None, 60))


# ---- item 13: start_request needs a waiting fix


def test_start_request_needs_its_fix_to_be_waiting(settings, db_path):
    fid = waiting_fix(settings, db_path)
    [req] = requests_of(db_path, fid)
    run_sql(db_path, "UPDATE fixes SET status = 'failed' WHERE id = ?", fid)
    conn = connect(db_path)
    try:
        assert store.start_request(conn, req["id"], command="x", timeout=60, now=NOW) is None
        assert store.requests(conn, fid)[0]["state"] == "pending"
    finally:
        conn.close()


# ---- item 15: a Stop between claiming the lock and the command is not erased


def test_the_stop_flag_is_cleared_before_a_stop_can_reach_the_request(settings, db_path):
    seen = []

    class Watching(FakeShell):
        def clear_stop(self):
            seen.append(ex._request)  # a Stop acts only when this is set
            super().clear_stop()

    fid = waiting_fix(settings, db_path)
    ex = make_executor(settings, FakeProvider([]), Watching())
    [req] = requests_of(db_path, fid)
    asyncio.run(ex.run_request(fid, req["id"], None, 60))
    assert seen and seen[-1] is None


# ---- item 16: shutdown kills every command that holds the lock


def test_shutdown_keeps_killing_until_no_request_holds_the_lock(settings, db_path):
    class Stubborn(FakeShell):
        def kill(self):
            self.killed += 1
            if self.killed >= 3:  # the first kills reach a command that was not up yet
                self.block.set()

    fid = waiting_fix(settings, db_path)
    shell = Stubborn(block=threading.Event())
    ex = make_executor(settings, FakeProvider([]), shell)
    [req] = requests_of(db_path, fid)

    async def go():
        runner = asyncio.create_task(ex.run_request(fid, req["id"], None, 60))
        for _ in range(300):
            if shell.commands:
                break
            await asyncio.sleep(0.01)
        await ex.shutdown()
        await runner

    asyncio.run(go())
    assert shell.killed >= 3


# ---- item 17: a command ran but its record could not be saved


def test_a_lost_step_is_said_in_the_fix_report(settings, db_path, monkeypatch):
    fid = waiting_fix(settings, db_path)
    ex = make_executor(settings, FakeProvider([]), FakeShell())
    [req] = requests_of(db_path, fid)

    def boom(*a, **k):
        raise RuntimeError("disk")

    monkeypatch.setattr(store, "add_step", boom)
    asyncio.run(ex.run_request(fid, req["id"], None, 60))
    report = read_fix(db_path, fid)["report"]
    assert "A command ran but its record couldn't be saved." in report
    assert "Waiting." in report


# ---- item 23: at uid 0 a decision request is a root request


def test_a_decision_request_at_uid_0_is_stored_as_root(settings, db_path, monkeypatch):
    from vegapunk.fixes import execute

    monkeypatch.setattr(execute, "running_as_root", lambda: True)
    fid = make_host_fix(db_path)
    decider = FakeDecider("ask", "Looks risky.")
    provider = FakeProvider([Turn.tool("host_command", {"command": "rm -rf /x"}), Turn.text("ok")])
    asyncio.run(run_to_end(root_executor(settings, provider, FakeShell(), decider), fid))
    [req] = requests_of(db_path, fid)
    assert req["source"] == "decision" and req["as_root"] is True
    # The administrator's Run says root too, and the decision point is told so.
    shell = FakeShell()
    ex = root_executor(settings, FakeProvider([]), shell, FakeDecider("allow"))
    asyncio.run(ex.run_request(fid, req["id"], None, 60))
    assert shell.kwargs["as_root"] is True
    assert ex._decider.checks[0].as_root is True
