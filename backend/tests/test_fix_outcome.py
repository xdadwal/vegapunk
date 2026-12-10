"""What a fix's agent says it achieved, asked once its run ends: a fix is done only if the
change is in place, not because some action or command (a read, say) worked."""

import asyncio
import json

from logpose import ProviderError

from tests.agent_helpers import FakeProvider, Turn
from tests.test_fix_execute import (
    CONFIG,
    NOW,
    FakeActions,
    executor,
    make_fix,
    outcome,
    read_fix,
    report,
    run_to_end,
)
from tests.test_fix_host import (
    ASK_ROOT,
    FakeShell,
    make_executor,
    make_host_fix,
)
from tests.test_fix_host import (
    run_to_end as run_host,
)
from vegapunk.ai import history
from vegapunk.db import connect
from vegapunk.fixes import store
from vegapunk.fixes.execute import NO_ACTION, NO_TOOLS_NOW, OUTCOME_REQUEST
from vegapunk.host.shell import ShellResult

RESTART = Turn.tool("container_action", {"action": "restart"})


def run_container(settings, db_path, turns, actions=None) -> tuple[dict, FakeProvider]:
    fid = make_fix(db_path)
    provider = FakeProvider(turns)
    asyncio.run(run_to_end(executor(settings, provider, actions), fid))
    return read_fix(db_path, fid), provider


def run_events(db_path, fid) -> list[tuple[str, str]]:
    conn = connect(db_path)
    try:
        return [
            (r["kind"], r["text"])
            for r in conn.execute(
                "SELECT e.kind, e.text FROM agent_run_events e "
                "JOIN agent_runs r ON r.id = e.run_id WHERE r.fix_id = ? ORDER BY e.position",
                (fid,),
            )
        ]
    finally:
        conn.close()


def test_applied_with_an_action_is_done_and_verified(settings, db_path):
    fix, provider = run_container(
        settings, db_path, [RESTART, report(), outcome("applied", "It answers again.")]
    )
    assert fix["status"] == "done"
    assert fix["report"] == "I restarted `web` and it answers again."
    assert (fix["agent_outcome"], fix["agent_reason"]) == ("applied", "It answers again.")
    assert fix["verification"] == "pending"
    # asked in the same conversation, after the report, for a shape
    last = provider.requests[-1]
    assert "response_format" in last.extra
    assert OUTCOME_REQUEST in json.dumps([str(m.content) for m in last.messages])
    kinds = [k for k, _ in run_events(db_path, fix["id"])]
    assert kinds[-3:] == ["answer", "request", "answer"]


def test_not_applied_fails_the_fix_with_its_line_and_reason(settings, db_path):
    fix, _ = run_container(
        settings,
        db_path,
        [RESTART, report("I stopped before changing anything."), outcome("not_applied", "Unsafe.")],
    )
    assert fix["status"] == "failed"
    assert fix["report"] == (
        "The agent reports nothing was changed. Unsafe.\n\nI stopped before changing anything."
    )
    assert fix["agent_outcome"] == "not_applied"
    assert fix["verification"] == "not_applicable"  # nothing to verify


def test_partly_fails_the_fix(settings, db_path):
    fix, _ = run_container(settings, db_path, [RESTART, report(), outcome("partly", "Half.")])
    assert fix["status"] == "failed"
    assert fix["report"].startswith("The agent reports the fix was only partly applied. Half.")
    assert fix["verification"] == "not_applicable"


def test_applied_without_an_action_keeps_the_floor(settings, db_path):
    fix, _ = run_container(settings, db_path, [report("Done."), outcome("applied")])
    assert fix["status"] == "failed"
    assert fix["report"] == f"{NO_ACTION}\n\nDone."


def test_not_applied_without_an_action_says_both(settings, db_path):
    fix, _ = run_container(settings, db_path, [report("Nothing."), outcome("not_applied", "No.")])
    assert fix["report"] == f"{NO_ACTION}\n\nThe agent reports nothing was changed. No.\n\nNothing."


def test_a_failed_follow_up_falls_back_to_the_action(settings, db_path, caplog):
    fail = Turn.fail(ProviderError("busy", status_code=503))
    fix, _ = run_container(settings, db_path, [RESTART, report(), fail])
    assert fix["status"] == "done" and fix["agent_outcome"] is None
    assert fix["report"] == "I restarted `web` and it answers again."
    assert "Could not read a fix's outcome: ProviderError" in caplog.text


def test_an_answer_that_does_not_parse_falls_back(settings, db_path):
    fix, _ = run_container(
        settings, db_path, [RESTART, report(), *[Turn.text("Yes, it worked.")] * 4]
    )
    assert fix["status"] == "done" and fix["agent_outcome"] is None


def test_no_tool_runs_while_the_outcome_is_asked(settings, db_path):
    actions = FakeActions()
    fix, provider = run_container(
        settings,
        db_path,
        [RESTART, report(), RESTART, outcome("applied")],
        actions,
    )
    assert actions.calls == [("c1", "restart")]  # the second restart was refused
    assert NO_TOOLS_NOW in str(provider.requests[-1].messages[-1].content)
    assert fix["status"] == "done" and len(fix["steps"]) == 1


def test_a_model_that_keeps_calling_tools_gives_no_outcome(settings, db_path):
    fix, provider = run_container(settings, db_path, [RESTART, report(), *[RESTART] * 3])
    assert fix["status"] == "done" and fix["agent_outcome"] is None
    assert len(provider.requests) == 5  # three turns for the answer, then it stops asking


def test_a_host_read_that_worked_is_not_done_when_nothing_changed(settings, db_path):
    fid = make_host_fix(db_path)
    provider = FakeProvider(
        [
            Turn.tool("host_command", {"command": "ls -la"}),
            Turn.text("The plan was unsafe, so I stopped."),
            outcome("not_applied", "The plan was unsafe."),
        ]
    )
    asyncio.run(run_host(make_executor(settings, provider, FakeShell()), fid))
    fix = read_fix(db_path, fid)
    assert fix["status"] == "failed"
    assert fix["report"].startswith("The agent reports nothing was changed. The plan was unsafe.")


# ---- a fix left waiting for root requests


def waiting(settings, db_path, said: str) -> int:
    fid = make_host_fix(db_path)
    provider = FakeProvider(
        [
            Turn.tool("host_command", {"command": "df -h /"}),
            Turn.tool("request_root", ASK_ROOT),
            Turn.text("I need root for the rest."),
            outcome(said, "Root is needed."),
        ]
    )
    asyncio.run(run_host(make_executor(settings, provider, FakeShell()), fid))
    fix = read_fix(db_path, fid)
    assert fix["status"] == "waiting" and fix["agent_outcome"] == said
    assert fix["report"] == "I need root for the rest."  # nothing said until it settles
    return fid


def ran_request(db_path, fid, ok: bool) -> None:
    """The administrator ran the fix's request, and its command exited 0 (or not)."""
    conn = connect(db_path)
    try:
        [req] = store.requests(conn, fid)
        position = store.add_step(
            conn,
            fid,
            tool=store.ROOT_TOOL,
            input="x",
            output="Exit code 0." if ok else "Exit code 1.",
            ok=ok,
            now=NOW,
            running_only=False,
        )
        conn.execute(
            "UPDATE command_requests SET state = 'ran', step_position = ? WHERE id = ?",
            (position, req["id"]),
        )
        conn.commit()
    finally:
        conn.close()


def skip_all(db_path, fid) -> None:
    conn = connect(db_path)
    try:
        store.skip_pending(conn, fid, NOW)
    finally:
        conn.close()


def settle(settings, fid) -> str | None:
    ex = make_executor(settings, FakeProvider([]), FakeShell())
    return asyncio.run(ex.settle(fid))


def test_a_requested_command_that_worked_makes_it_done_whatever_was_said(settings, db_path):
    fid = waiting(settings, db_path, "not_applied")
    ran_request(db_path, fid, ok=True)
    assert settle(settings, fid) == "done"
    fix = read_fix(db_path, fid)
    assert fix["verification"] == "pending" and fix["report"] == "I need root for the rest."


def test_partly_with_every_request_skipped_is_failed_with_its_line(settings, db_path):
    fid = waiting(settings, db_path, "partly")
    skip_all(db_path, fid)
    assert settle(settings, fid) == "failed"
    fix = read_fix(db_path, fid)
    assert fix["report"] == (
        "The agent reports the fix was only partly applied. Root is needed.\n\n"
        "I need root for the rest."
    )
    assert fix["verification"] == "not_applicable"


def test_partly_with_a_failed_request_is_failed(settings, db_path):
    fid = waiting(settings, db_path, "partly")
    ran_request(db_path, fid, ok=False)
    assert settle(settings, fid) == "failed"


def test_applied_with_requests_skipped_settles_on_the_commands(settings, db_path):
    # The agent said the change was in place before it asked for root: its own command counts.
    fid = waiting(settings, db_path, "applied")
    skip_all(db_path, fid)
    assert settle(settings, fid) == "done"


def test_an_unknown_outcome_settles_as_before(settings, db_path):
    fid = make_host_fix(db_path)
    provider = FakeProvider(
        [
            Turn.tool("host_command", {"command": "df -h /"}),
            Turn.tool("request_root", ASK_ROOT),
            Turn.text("Waiting."),
        ]
    )  # no outcome turn: the follow-up fails
    asyncio.run(run_host(make_executor(settings, provider, FakeShell()), fid))
    assert read_fix(db_path, fid)["agent_outcome"] is None
    skip_all(db_path, fid)
    assert settle(settings, fid) == "done"  # the user's command exited 0


def test_settling_with_a_failed_user_command_and_no_outcome_is_failed(settings, db_path):
    fid = make_host_fix(db_path)
    provider = FakeProvider(
        [
            Turn.tool("host_command", {"command": "df -h /"}),
            Turn.tool("request_root", ASK_ROOT),
            Turn.text("Waiting."),
        ]
    )
    shell = FakeShell([ShellResult(1, "no")])
    asyncio.run(run_host(make_executor(settings, provider, shell), fid))
    skip_all(db_path, fid)
    assert settle(settings, fid) == "failed"


# ---- what later runs are told


def test_history_shows_a_fix_that_was_not_applied_in_detail(settings, db_path):
    fix, _ = run_container(
        settings, db_path, [RESTART, report("I stopped."), outcome("applied", "Fine.")]
    )
    conn = connect(db_path)
    try:
        conn.execute(
            "UPDATE fixes SET status = 'done', agent_outcome = 'not_applied' WHERE id = ?",
            (fix["id"],),
        )
        conn.commit()
        text = history.fixes_text(conn, fix["finding_id"], "web", secret=None)
    finally:
        conn.close()
    assert "agent says nothing was changed" in text
    assert "Report: I stopped." in text


def test_the_fix_payload_carries_the_outcome(settings, db_path):
    fix, _ = run_container(settings, db_path, [RESTART, report(), outcome("partly", "Half.")])
    conn = connect(db_path)
    try:
        [listed] = store.list_fixes(conn)
    finally:
        conn.close()
    assert (listed["agent_outcome"], listed["agent_reason"]) == ("partly", "Half.")
    assert CONFIG.model  # the run used the configured model
