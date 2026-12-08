"""The record of agent runs: rows, events within their caps, redaction, usage and retention."""

from datetime import UTC, datetime, timedelta

import pytest

from vegapunk.capture.rollup import prune as prune_all
from vegapunk.db import connect
from vegapunk.options import Options
from vegapunk.runs import store
from vegapunk.runs.store import (
    MAX_EVENTS,
    RESULT_CAP,
    STEPS_CAP,
    TEXT_CAP,
    RunEvent,
    RunUsage,
)
from vegapunk.watch.findings import FindingDraft, upsert_finding

T = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
SECRET = "sk-abcdefghijklmnopqrstuvwxyz0123"


@pytest.fixture
def conn(db_path):
    c = connect(db_path)
    yield c
    c.close()


def ev(kind="tool_call", text="x", name="container_logs", at=T) -> RunEvent:
    return RunEvent(kind, text, at, name)


def events_of(conn, run_id) -> list[dict]:
    return store.get_run(conn, run_id)["events"]


def test_a_run_starts_open_and_finishes_once(conn):
    rid = store.start_run(conn, "investigation", model="m", subject="web", now=T)
    run = store.get_run(conn, rid)
    assert run["finished_at"] is None and run["outcome"] is None
    assert (run["kind"], run["model"], run["subject"]) == ("investigation", "m", "web")
    usage = RunUsage(2, 100, 20, 30, 5)
    assert store.finish_run(conn, rid, outcome="done", usage=usage, now=T + timedelta(seconds=9))
    # A second end (a stop racing the run's own end) changes nothing.
    assert not store.finish_run(conn, rid, outcome="failed", error="x", usage=RunUsage(), now=T)
    run = store.get_run(conn, rid)
    assert run["outcome"] == "done" and run["error"] is None
    assert run["finished_at"] == "2026-12-02T09:00:09Z"
    assert (
        run["requests"],
        run["input_tokens"],
        run["output_tokens"],
        run["cached_tokens"],
        run["reasoning_tokens"],
    ) == (2, 100, 20, 30, 5)


def test_an_unknown_kind_is_refused(conn):
    with pytest.raises(ValueError):
        store.start_run(conn, "other", model="m", now=T)  # type: ignore[arg-type]


def test_event_text_is_redacted_then_cut(conn):
    rid = store.start_run(conn, "check", model="m", now=T)
    long = "\n".join(["y" * 99] * 100)  # 10,000 characters in lines of 100
    store.add_events(
        conn,
        rid,
        [
            ev("tool_result", f"password={SECRET}\n" + long),
            ev("notes", f"the key is {SECRET} " + long, name=None),
            ev("tool_call", f'{{"token": "{SECRET}"}}'),
        ],
    )
    result, notes, call = events_of(conn, rid)
    assert SECRET not in result["text"] and "[redacted]" in result["text"]
    assert len(result["text"]) == RESULT_CAP
    assert SECRET not in notes["text"] and len(notes["text"]) == TEXT_CAP
    assert SECRET not in call["text"]
    assert [e["position"] for e in (result, notes, call)] == [0, 1, 2]


def test_a_private_key_across_lines_is_redacted(conn):
    rid = store.start_run(conn, "check", model="m", now=T)
    key = "-----BEGIN RSA PRIVATE KEY-----\nMIIE\nabc\n-----END RSA PRIVATE KEY-----"
    store.add_events(conn, rid, [ev("tool_result", f"before\n{key}\nafter")])
    (only,) = events_of(conn, rid)
    assert "MIIE" not in only["text"] and "after" in only["text"]


def test_the_error_is_redacted(conn):
    rid = store.start_run(conn, "check", model="m", now=T)
    store.finish_run(conn, rid, outcome="failed", error=f"bad {SECRET}", usage=RunUsage(), now=T)
    assert SECRET not in store.get_run(conn, rid)["error"]


def test_hundreds_of_tool_calls_keep_190_events_and_count_the_rest(conn):
    rid = store.start_run(conn, "investigation", model="m", now=T)
    for batch in range(5):  # 5 batches of 120 events: 600 in all
        store.add_events(conn, rid, [ev(text=f"{batch}-{i}") for i in range(120)])
    events = events_of(conn, rid)
    assert len(events) == STEPS_CAP + 1
    assert [e["position"] for e in events] == [*range(STEPS_CAP), MAX_EVENTS]
    assert events[STEPS_CAP - 1]["text"] == "1-69"
    note = events[-1]
    assert (note["kind"], note["name"]) == ("notes", store.OMITTED)
    assert note["text"] == "… 410 more events not kept"
    assert store.get_run(conn, rid)["tool_calls"] == STEPS_CAP


def test_how_a_run_ended_is_kept_past_the_cap(conn):
    rid = store.start_run(conn, "investigation", model="m", now=T)
    store.add_events(conn, rid, [ev(text=str(i)) for i in range(300)])
    finals = [ev("notes", "the notes"), ev("answer", "the answer"), ev("error", "it broke")]
    store.add_events(conn, rid, [*finals, ev(text="late")])
    events = events_of(conn, rid)
    assert [(e["kind"], e["text"]) for e in events[STEPS_CAP : STEPS_CAP + 3]] == [
        ("notes", "the notes"),
        ("answer", "the answer"),
        ("error", "it broke"),
    ]
    assert events[-1]["text"] == "… 111 more events not kept"
    # Past the room kept for them, final events are counted too.
    store.add_events(conn, rid, [ev("notes", "n") for _ in range(10)])
    events = events_of(conn, rid)
    assert len(events) == MAX_EVENTS + 1 and events[-1]["text"] == "… 114 more events not kept"


def test_one_event_over_the_cap_is_said_in_the_singular(conn):
    rid = store.start_run(conn, "check", model="m", now=T)
    store.add_events(conn, rid, [ev() for _ in range(STEPS_CAP + 1)])
    assert events_of(conn, rid)[-1]["text"] == "… 1 more event not kept"


def test_list_runs_filters_and_orders_newest_first(conn):
    finding = upsert_finding(
        conn, FindingDraft("web", "t", "d", "f", ()), key="k", trigger="watch", now=T
    )
    a = store.start_run(conn, "investigation", model="m", finding_id=finding, now=T)
    b = store.start_run(conn, "check", model="m", now=T + timedelta(minutes=1))
    c = store.start_run(conn, "proposal", model="m", now=T + timedelta(minutes=2))
    store.update_run_link(conn, c, finding)
    store.add_events(conn, a, [ev(), ev("tool_result"), ev()])
    assert [r["id"] for r in store.list_runs(conn)] == [c, b, a]
    assert [r["id"] for r in store.list_runs(conn, finding_id=finding)] == [c, a]
    assert [r["id"] for r in store.list_runs(conn, kind="check")] == [b]
    assert [r["id"] for r in store.list_runs(conn, limit=1)] == [c]
    assert store.list_runs(conn, finding_id=finding)[1]["tool_calls"] == 2
    assert "events" not in store.list_runs(conn)[0]
    assert store.get_run(conn, 999) is None


def test_a_pruned_finding_leaves_its_runs_unlinked(conn):
    finding = upsert_finding(
        conn, FindingDraft("web", "t", "d", "f", ()), key="k", trigger="watch", now=T
    )
    rid = store.start_run(conn, "investigation", model="m", finding_id=finding, now=T)
    conn.execute("DELETE FROM findings WHERE id = ?", (finding,))
    assert store.get_run(conn, rid)["finding_id"] is None


def test_usage_totals_by_kind_since_a_time(conn):
    for at, kind, tokens in [
        (T - timedelta(days=2), "chat", 1000),
        (T, "chat", 10),
        (T + timedelta(hours=1), "chat", 20),
        (T, "title", 3),
    ]:
        rid = store.start_run(conn, kind, model="m", now=at)
        store.finish_run(conn, rid, outcome="done", usage=RunUsage(1, tokens, 1, 2, 0), now=at)
    store.start_run(conn, "check", model="m", now=T)  # still running: no usage yet
    totals = store.usage_totals(conn, T)
    assert totals["chat"] == {
        "runs": 2,
        "requests": 2,
        "input_tokens": 30,
        "output_tokens": 2,
        "cached_tokens": 4,
        "reasoning_tokens": 0,
    }
    assert totals["title"]["input_tokens"] == 3
    assert totals["check"]["runs"] == 1 and totals["check"]["input_tokens"] == 0


def test_runs_still_open_at_startup_end_interrupted(conn):
    open_run = store.start_run(conn, "fix", model="m", now=T)
    done = store.start_run(conn, "fix", model="m", now=T)
    store.finish_run(conn, done, outcome="done", usage=RunUsage(), now=T)
    assert store.interrupt_all(conn, T + timedelta(hours=1)) == 1
    run = store.get_run(conn, open_run)
    assert run["outcome"] == "interrupted" and run["finished_at"]
    assert store.get_run(conn, done)["outcome"] == "done"


def test_the_app_ends_open_runs_at_startup(settings, db_path):
    from fastapi.testclient import TestClient

    from vegapunk.app import create_app

    c = connect(db_path)
    rid = store.start_run(c, "chat", model="m", now=T)
    c.close()
    with TestClient(create_app(settings)):
        pass
    c = connect(db_path)
    try:
        assert store.get_run(c, rid)["outcome"] == "interrupted"
    finally:
        c.close()


def test_retention_prunes_runs_and_their_events(conn):
    old = store.start_run(conn, "check", model="m", now=T - timedelta(days=8))
    new = store.start_run(conn, "check", model="m", now=T - timedelta(days=6))
    store.add_events(conn, old, [ev(), ev()])
    store.add_events(conn, new, [ev()])
    prune_all(conn, T)  # the default keeps 7 days
    assert [r["id"] for r in store.list_runs(conn)] == [new]
    left = conn.execute("SELECT DISTINCT run_id FROM agent_run_events").fetchall()
    assert [r[0] for r in left] == [new]
    prune_all(conn, T, Options.defaults().replace({"capture.run_keep": timedelta(days=1)}))
    assert store.list_runs(conn) == []
    assert conn.execute("SELECT count(*) FROM agent_run_events").fetchone()[0] == 0


def test_run_keep_is_bounded_to_1_to_90_days():
    from vegapunk.options.schema import OPTIONS

    (option,) = [o for o in OPTIONS if o.name == "capture.run_keep"]
    assert option.coerce("1d") == timedelta(days=1)
    assert option.coerce("90d") == timedelta(days=90)
    for bad in ("23h", "91d"):
        with pytest.raises(ValueError):
            option.coerce(bad)
    assert "token use" in option.hint


def test_events_left_out_by_the_caller_are_counted_in_the_note(conn):
    rid = store.start_run(conn, "check", model="m", now=T)
    store.add_events(conn, rid, [ev() for _ in range(STEPS_CAP)])
    store.add_events(conn, rid, [], omitted=3)
    store.add_events(conn, rid, [ev()], omitted=2)
    assert events_of(conn, rid)[-1]["text"] == "… 6 more events not kept"
    store.add_events(conn, rid, [])  # nothing to add, nothing changes
    assert len(events_of(conn, rid)) == STEPS_CAP + 1


def test_a_large_batch_is_stored_redacted_and_cut(conn):
    rid = store.start_run(conn, "check", model="m", now=T)
    batch = [ev("tool_result", f"password={SECRET}\n" + "z" * 9000) for _ in range(150)]
    store.add_events(conn, rid, batch)
    stored = events_of(conn, rid)
    assert len(stored) == 150
    assert all(SECRET not in e["text"] and len(e["text"]) <= store.RESULT_CAP for e in stored)


def _finding(conn, key="k"):
    return upsert_finding(
        conn, FindingDraft("web", "t", "d", "f", ()), key=key, trigger="watch", now=T
    )


def _run(conn, kind, finding, days_ago):
    return store.start_run(
        conn, kind, model="m", finding_id=finding, now=T - timedelta(days=days_ago)
    )


def _ids(conn):
    return {r["id"] for r in store.list_runs(conn, limit=1000)}


def test_runs_of_an_open_finding_are_kept_past_run_keep(conn):
    finding = _finding(conn)
    old = _run(conn, "investigation", finding, 40)
    fix = _run(conn, "fix", finding, 40)
    unlinked = _run(conn, "check", None, 40)
    store.add_events(conn, old, [ev(kind="notes", text="what was found")])
    prune_all(conn, T)
    assert _ids(conn) == {old, fix}
    assert events_of(conn, old)[0]["text"] == "what was found"
    assert unlinked not in _ids(conn)


def test_an_open_finding_keeps_its_fix_runs_and_its_newest_other_runs(conn):
    finding = _finding(conn)
    others = [_run(conn, "investigation", finding, 60 - i) for i in range(store.KEEP_OPEN + 5)]
    fixes = [_run(conn, "fix", finding, 59), _run(conn, "fix", finding, 58)]
    prune_all(conn, T)
    assert _ids(conn) == set(others[5:]) | set(fixes)


def test_runs_of_a_closed_finding_go_run_keep_after_it_closed(conn):
    resolved = _finding(conn, "a")
    reviewed = _finding(conn, "b")
    long_ago = _finding(conn, "c")
    r1 = _run(conn, "investigation", resolved, 40)
    r2 = _run(conn, "proposal", reviewed, 40)
    r3 = _run(conn, "investigation", long_ago, 40)
    for fid, col, days in (
        (resolved, "resolved", 3),
        (reviewed, "reviewed", 3),
        (long_ago, "resolved", 20),
    ):
        conn.execute(
            f"UPDATE findings SET status = ?, {col}_at = ? WHERE id = ?",
            (col, (T - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ"), fid),
        )
    conn.commit()
    prune_all(conn, T)  # 7 days by default
    assert _ids(conn) == {r1, r2}
    assert r3 not in _ids(conn)
    prune_all(conn, T + timedelta(days=12))
    assert _ids(conn) == set()


def test_a_finding_resolved_long_ago_then_reviewed_counts_from_the_review(conn):
    finding = _finding(conn)
    rid = _run(conn, "investigation", finding, 40)
    conn.execute(
        "UPDATE findings SET status = 'reviewed', resolved_at = ?, reviewed_at = ? WHERE id = ?",
        ("2026-10-01T00:00:00Z", (T - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ"), finding),
    )
    conn.commit()
    prune_all(conn, T)
    assert _ids(conn) == {rid}


def test_a_check_records_whether_it_was_started_on_demand(conn):
    daily = store.start_run(conn, "check", model="m", now=T)
    asked = store.start_run(conn, "check", model="m", now=T + timedelta(minutes=1), on_demand=True)
    other = store.start_run(conn, "investigation", model="m", now=T, on_demand=True)
    by_id = {r["id"]: r["on_demand"] for r in store.list_runs(conn)}
    assert by_id == {daily: False, asked: True, other: False}  # only a check can be on demand
    assert store.get_run(conn, asked)["on_demand"] is True
