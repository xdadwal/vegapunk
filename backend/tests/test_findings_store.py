from datetime import UTC, datetime, timedelta

import pytest

from vegapunk.watch import findings as fmod
from vegapunk.watch.findings import (
    MAX_DIAGNOSIS,
    MAX_EVIDENCE_LINES,
    MAX_EVIDENCE_TEXT,
    MAX_FIX,
    MAX_TITLE,
    EvidenceLine,
    FindingDraft,
    get_finding,
    investigation_counts,
    list_findings,
    load_check_settings,
    load_check_state,
    open_count,
    open_keys,
    record_investigation,
    resolve,
    review,
    save_check_settings,
    set_placeholder,
    upsert_finding,
    used_markers,
)

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def draft(subject="web", title="Web is down", evidence=None, **over):
    ev = (EvidenceLine("log", "boom", "2026-01-01T11:59:00Z"),) if evidence is None else evidence
    args = {"subject": subject, "title": title, "diagnosis": "d", "suggested_fix": "f"}
    args.update(over)
    return FindingDraft(evidence=ev, **args)


def up(conn, d=None, key="crash:web", now=NOW, trigger="watch"):
    return upsert_finding(conn, d or draft(), key=key, trigger=trigger, now=now)


def test_upsert_twice_keeps_one_row_and_replaces_evidence(conn):
    a = up(conn)
    b = up(
        conn,
        draft(evidence=(EvidenceLine("metric", "cpu 99%", None),)),
        now=NOW + timedelta(hours=1),
    )
    assert a == b
    assert conn.execute("SELECT COUNT(*) FROM findings").fetchone()[0] == 1
    f = get_finding(conn, a)
    assert f["evidence"] == [{"source": "metric", "text": "cpu 99%", "at": None}]
    assert f["first_seen_at"] == "2026-01-01T12:00:00Z"
    assert f["last_seen_at"] == "2026-01-01T13:00:00Z"
    assert f["key"] == "crash:web" and f["status"] == "open" and f["trigger"] == "watch"


def test_reviewed_finding_is_not_reopened_a_new_one_is_created(conn):
    a = up(conn)
    assert review(conn, a, NOW) is True
    b = up(conn, now=NOW + timedelta(hours=1))
    assert a != b
    assert get_finding(conn, a)["status"] == "reviewed"
    assert get_finding(conn, b)["status"] == "open"
    assert open_keys(conn) == {"crash:web"}


def test_long_fields_and_evidence_are_cut(conn):
    ev = tuple(EvidenceLine("log", "x" * 1000, None) for _ in range(50))
    d = draft(title="t" * 500, diagnosis="d" * 5000, suggested_fix="f" * 5000, evidence=ev)
    f = get_finding(conn, up(conn, d))
    assert len(f["title"]) == MAX_TITLE == 120
    assert len(f["diagnosis"]) == MAX_DIAGNOSIS == 1200
    assert len(f["suggested_fix"]) == MAX_FIX == 600
    assert len(f["evidence"]) == MAX_EVIDENCE_LINES == 20
    assert all(len(e["text"]) == MAX_EVIDENCE_TEXT == 300 for e in f["evidence"])


def test_review_unknown_id_is_false_and_reviewed_twice_is_false(conn):
    assert review(conn, 999, NOW) is False
    a = up(conn)
    assert review(conn, a, NOW) is True
    assert review(conn, a, NOW) is False


def test_get_unknown_is_none(conn):
    assert get_finding(conn, 1) is None


def test_resolve_marks_open_finding_resolved(conn):
    a = up(conn)
    resolve(conn, "crash:web", NOW + timedelta(hours=2))
    f = get_finding(conn, a)
    assert f["status"] == "resolved" and f["resolved_at"] == "2026-01-01T14:00:00Z"
    assert open_keys(conn) == set() and open_count(conn) == 0


def test_list_filters_and_orders_open_first_newest_first(conn):
    old = up(conn, draft(subject="db", title="Disk full"), key="disk:db", now=NOW)
    new = up(
        conn, draft(subject="web", title="Web down"), key="crash:web", now=NOW + timedelta(hours=1)
    )
    done = up(
        conn, draft(subject="cache", title="Cache"), key="x:cache", now=NOW + timedelta(hours=2)
    )
    resolve(conn, "x:cache", NOW)
    assert [f["id"] for f in list_findings(conn, status=None, query=None)] == [new, old, done]
    assert [f["id"] for f in list_findings(conn, status="resolved", query=None)] == [done]
    assert [f["id"] for f in list_findings(conn, status=None, query="DISK")] == [old]
    assert [f["id"] for f in list_findings(conn, status=None, query="WEB")] == [new]
    assert "evidence" not in list_findings(conn, status=None, query=None)[0]


def test_open_count_counts_only_open(conn):
    a = up(conn)
    up(conn, key="b:web")
    up(conn, key="c:web")
    review(conn, a, NOW)
    resolve(conn, "c:web", NOW)
    assert open_count(conn) == 1


def test_check_settings_default_and_save(conn):
    s = load_check_settings(conn)
    assert s.enabled is True and s.hour == 2 and s.watch_enabled is True
    save_check_settings(conn, False, 23)
    s = load_check_settings(conn)
    assert s.enabled is False and s.hour == 23 and s.watch_enabled is True
    save_check_settings(conn, True, 4, watch_enabled=False)
    s = load_check_settings(conn)
    assert (s.enabled, s.hour, s.watch_enabled) == (True, 4, False)
    assert load_check_state(conn).watch_enabled is False
    for bad in (-1, 24):
        with pytest.raises(ValueError):
            save_check_settings(conn, True, bad)
    for bad in (1, 0, "yes", None):
        with pytest.raises(ValueError):
            save_check_settings(conn, True, 4, watch_enabled=bad)
    assert load_check_settings(conn).watch_enabled is False  # unchanged by the rejected saves


def test_migrate_creates_tables_and_default_row(conn):
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {
        "findings",
        "finding_evidence",
        "check_settings",
        "investigations",
        "container_restarts",
    } <= names
    assert conn.execute("SELECT id, enabled, hour FROM check_settings").fetchall()[0][:] == (
        1,
        1,
        2,
    )
    cols = {r[1] for r in conn.execute("PRAGMA table_info(containers)")}
    assert "oom_killed" in cols


def test_deleting_a_finding_deletes_evidence(conn):
    a = up(conn)
    assert conn.execute("SELECT COUNT(*) FROM finding_evidence").fetchone()[0] == 1
    conn.execute("DELETE FROM findings WHERE id = ?", (a,))
    assert conn.execute("SELECT COUNT(*) FROM finding_evidence").fetchone()[0] == 0


def test_investigation_counts_every_outcome_in_24h(conn):
    assert investigation_counts(conn, "k", NOW) == (None, None, 0)
    record_investigation(conn, "k", "watch", NOW - timedelta(hours=30), "failed", "old")
    record_investigation(conn, "k", "watch", NOW - timedelta(hours=5), "nothing")
    record_investigation(conn, "k", "watch", NOW - timedelta(hours=3), "failed", "err")
    record_investigation(conn, "k", "watch", NOW - timedelta(hours=1), "finding")
    record_investigation(conn, "other", "watch", NOW, "finding")
    last, failed, count = investigation_counts(conn, "k", NOW)
    assert last == NOW - timedelta(hours=1)
    assert failed == NOW - timedelta(hours=3)
    assert count == 3


def test_used_markers(conn):
    record_investigation(conn, "k", "watch", NOW, "finding", marker="m1")
    record_investigation(conn, "k", "watch", NOW, "nothing", marker="m2")
    record_investigation(conn, "k", "watch", NOW, "nothing")
    record_investigation(conn, "o", "watch", NOW, "nothing", marker="m3")
    assert used_markers(conn, "k") == {"m1", "m2"}


def state(conn, fid):
    return conn.execute("SELECT agent_state FROM findings WHERE id = ?", (fid,)).fetchone()[0]


def test_upsert_defaults_to_done_and_takes_a_given_state(conn):
    assert state(conn, up(conn)) == "done"
    with fmod.transaction(conn):
        fid = fmod._upsert(conn, draft(), key="k2", trigger="watch", now=NOW, agent_state="waiting")
    assert state(conn, fid) == "waiting"
    with fmod.transaction(conn):
        fmod._upsert(conn, draft(), key="k2", trigger="watch", now=NOW, agent_state="done")
    assert state(conn, fid) == "done"


def test_set_placeholder_updates_a_waiting_finding(conn):
    with fmod.transaction(conn):
        fid = fmod._upsert(conn, draft(), key="k", trigger="watch", now=NOW, agent_state="waiting")
    later = NOW + timedelta(minutes=5)
    assert set_placeholder(conn, "k", "failed", "x" * (MAX_DIAGNOSIS + 5), later) is True
    row = get_finding(conn, fid)
    assert row["agent_state"] == "failed"
    assert len(row["diagnosis"]) == MAX_DIAGNOSIS
    assert row["last_seen_at"].startswith("2026-01-01T12:05")
    assert list_findings(conn, status=None, query=None)[0]["agent_state"] == "failed"


def test_set_placeholder_never_touches_done_or_closed_findings(conn):
    fid = up(conn, key="k")
    assert set_placeholder(conn, "k", "failed", "nope", NOW) is False
    assert get_finding(conn, fid)["diagnosis"] == "d"
    with fmod.transaction(conn):
        w = fmod._upsert(conn, draft(), key="w", trigger="watch", now=NOW, agent_state="waiting")
    resolve(conn, "w", NOW)
    assert set_placeholder(conn, "w", "none", "nope", NOW) is False
    assert state(conn, w) == "waiting"
    assert set_placeholder(conn, "missing", "none", "nope", NOW) is False


def test_set_placeholder_rejects_done_and_unknown_states(conn):
    for bad in ("done", "bogus"):
        with pytest.raises(ValueError):
            set_placeholder(conn, "k", bad, "t", NOW)
