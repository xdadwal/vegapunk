import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from vegapunk.fixes import store
from vegapunk.fixes.store import FixDraft
from vegapunk.watch.findings import FindingDraft, upsert_finding

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


def make_fix(conn, key="a", run=True):
    """A host fix, running unless `run` is false (requests are stored only while it runs)."""
    fid = upsert_finding(
        conn, FindingDraft(key, "t", "d", "f", ()), key=key, trigger="watch", now=NOW
    )
    fix = store.propose(
        conn, fid, FixDraft("host", "s", "p"), target_id=None, target_name="Host", now=NOW
    )
    if run:
        store.decide(conn, fix, "approved", NOW)
        store.start(conn, fix, NOW)
    return fix, fid


def test_waiting_is_live_and_holds_the_one_live_slot(conn):
    fix, fid = make_fix(conn)
    conn.execute("UPDATE fixes SET status = 'waiting' WHERE id = ?", (fix,))
    assert "waiting" in store.LIVE
    assert (
        store.propose(
            conn, fid, FixDraft("host", "s", "p"), target_id=None, target_name="Host", now=NOW
        )
        is None
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO fixes (finding_id, finding_title, kind, target_name, summary, prompt, "
            "status, created_at) VALUES (?, 't', 'host', 'Host', 's', 'p', 'approved', 'c')",
            (fid,),
        )


def test_add_and_list_requests_oldest_first(conn):
    fix, _ = make_fix(conn)
    a = store.add_request(conn, fix, "ls", "look", as_root=True, source="agent", now=NOW)
    b = store.add_request(conn, fix, "id", "who", as_root=False, source="decision", now=NOW)
    reqs = store.requests(conn, fix)
    assert [r["id"] for r in reqs] == [a, b]
    assert reqs[0]["as_root"] is True and reqs[1]["as_root"] is False
    assert reqs[0]["state"] == "pending" and reqs[0]["decided_at"] is None
    assert store.get(conn, fix)["requests"] == reqs
    assert store.pending_count(conn, fix) == 2


def test_a_request_runs_only_through_start_and_finish(conn):
    fix, _ = make_fix(conn)
    rid = store.add_request(conn, fix, "ls", "r", as_root=True, source="agent", now=NOW)
    with pytest.raises(ValueError):
        store.claim_request(conn, rid, state="ran", command="x", timeout=None, now=NOW)
    conn.execute("UPDATE fixes SET status = 'waiting' WHERE id = ?", (fix,))
    first = store.start_request(conn, rid, command="ls -l", timeout=60, now=NOW)
    assert first["state"] == "running" and first["decided_command"] == "ls -l"
    assert first["timeout"] == 60
    assert store.start_request(conn, rid, command=None, timeout=None, now=NOW) is None
    assert (
        store.claim_request(conn, rid, state="skipped", command=None, timeout=None, now=NOW) is None
    )
    assert store.pending_count(conn, fix) == 0
    store.finish_request(conn, rid, 3)
    assert store.requests(conn, fix)[0]["state"] == "ran"
    assert store.requests(conn, fix)[0]["step_position"] == 3


def test_claim_request_skips_once(conn):
    fix, _ = make_fix(conn)
    rid = store.add_request(conn, fix, "ls", "r", as_root=True, source="agent", now=NOW)
    first = store.claim_request(conn, rid, state="skipped", command=None, timeout=None, now=NOW)
    assert first["state"] == "skipped"
    assert (
        store.claim_request(conn, rid, state="skipped", command=None, timeout=None, now=NOW) is None
    )


def test_skip_pending_returns_the_count(conn):
    fix, _ = make_fix(conn)
    a = store.add_request(conn, fix, "a", "r", as_root=True, source="agent", now=NOW)
    store.add_request(conn, fix, "b", "r", as_root=True, source="agent", now=NOW)
    conn.execute("UPDATE fixes SET status = 'waiting' WHERE id = ?", (fix,))
    store.start_request(conn, a, command="a", timeout=None, now=NOW)
    store.finish_request(conn, a, None)
    assert store.skip_pending(conn, fix, NOW) == 1
    assert [r["state"] for r in store.requests(conn, fix)] == ["ran", "skipped"]
    assert store.skip_pending(conn, fix, NOW) == 0


def test_expired_waiting_at_24_hours(conn):
    fix, _ = make_fix(conn)
    store.add_request(conn, fix, "a", "r", as_root=True, source="agent", now=NOW)
    conn.execute("UPDATE fixes SET status = 'waiting' WHERE id = ?", (fix,))
    assert store.REQUEST_KEEP == timedelta(hours=24)
    assert store.expired_waiting(conn, NOW + timedelta(hours=24) - timedelta(seconds=1)) == []
    assert store.expired_waiting(conn, NOW + timedelta(hours=24)) == [fix]
    store.skip_pending(conn, fix, NOW)
    assert store.expired_waiting(conn, NOW + timedelta(days=2)) == []


def test_requests_go_with_their_fix(conn):
    fix, _ = make_fix(conn)
    store.add_request(conn, fix, "a", "r", as_root=True, source="agent", now=NOW)
    conn.execute("DELETE FROM fixes WHERE id = ?", (fix,))
    assert conn.execute("SELECT count(*) FROM command_requests").fetchone()[0] == 0


running_fix = make_fix


def test_a_request_is_stored_only_while_its_fix_runs(conn):
    fix, _ = make_fix(conn, run=False)
    assert store.add_request(conn, fix, "ls", "r", as_root=True, source="agent", now=NOW) is None
    store.decide(conn, fix, "approved", NOW)
    store.start(conn, fix, NOW)
    assert store.add_request(conn, fix, "ls", "r", as_root=True, source="agent", now=NOW)
    store.finish(conn, fix, "stopped", "Stopped.", NOW)
    late = store.add_request(conn, fix, "id", "r", as_root=True, source="agent", now=NOW)
    assert late is None
    assert [r["state"] for r in store.requests(conn, fix)] == ["skipped"]


def test_startup_skips_the_requests_of_interrupted_fixes(conn):
    fix, _ = running_fix(conn)
    store.add_request(conn, fix, "ls", "r", as_root=True, source="agent", now=NOW)
    assert store.interrupt_all(conn, NOW) == 1
    [req] = store.requests(conn, fix)
    assert req["state"] == "skipped" and req["skipped_by"] == "auto"
    assert store.get(conn, fix)["status"] == "failed"


def test_a_run_that_waits_on_a_closed_finding_is_settled_at_once(conn):
    fix, fid = running_fix(conn)
    store.add_request(conn, fix, "ls", "r", as_root=True, source="agent", now=NOW)
    conn.execute("UPDATE findings SET status = 'resolved' WHERE id = ?", (fid,))
    assert store.finish(conn, fix, "waiting", "I asked for root.", NOW)
    got = store.get(conn, fix)
    assert got["status"] == "failed" and got["finished_at"] is not None
    assert got["report"] == f"{store.CLOSED_RESOLVED}\n\nI asked for root."
    assert got["verification"] != "pending"
    [req] = store.requests(conn, fix)
    assert req["state"] == "skipped" and req["skipped_by"] == "auto"


def test_a_run_that_waits_on_an_open_finding_waits(conn):
    fix, _ = running_fix(conn)
    store.add_request(conn, fix, "ls", "r", as_root=True, source="agent", now=NOW)
    assert store.finish(conn, fix, "waiting", "I asked for root.", NOW)
    assert store.get(conn, fix)["status"] == "waiting"
    assert store.requests(conn, fix)[0]["state"] == "pending"


def test_a_request_time_limit_is_one_of_the_offered_ones(conn):
    fix, _ = make_fix(conn)
    rid = store.add_request(conn, fix, "ls", "r", as_root=True, source="agent", now=NOW)
    for good in (None, 60, 120, 300, 600):
        conn.execute("UPDATE command_requests SET timeout = ? WHERE id = ?", (good, rid))
    for bad in (0, 61, 3600):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE command_requests SET timeout = ? WHERE id = ?", (bad, rid))
