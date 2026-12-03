import sqlite3
from datetime import UTC, datetime

import pytest

from vegapunk.fixes import store
from vegapunk.fixes.store import FixDraft
from vegapunk.watch.findings import FindingDraft, upsert_finding

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def finding(conn, key="a", title="Web is down"):
    return upsert_finding(
        conn, FindingDraft(key, title, "d", "f", ()), key=key, trigger="watch", now=NOW
    )


def propose(conn, fid, summary="s", prompt="p"):
    return store.propose(
        conn,
        fid,
        FixDraft("container", summary, prompt),
        target_id="c1",
        target_name="web",
        now=NOW,
    )


def test_propose_redacts_and_cuts(conn):
    fid = propose(conn, finding(conn), summary="key sk-" + "a" * 30, prompt=("x" * 99 + "\n") * 50)
    fix = store.get(conn, fid)
    assert "sk-" not in fix["summary"] and "[redacted]" in fix["summary"]
    assert len(fix["prompt"]) == 4_000
    assert fix["finding_title"] == "Web is down" and fix["status"] == "proposed"
    assert fix["prompt_edited"] is False and fix["steps"] == []


def test_one_live_fix_per_finding(conn):
    f = finding(conn)
    first = propose(conn, f)
    assert propose(conn, f) is None
    assert store.decide(conn, first, "rejected", NOW)
    assert propose(conn, f) is not None
    assert store.latest_for(conn, f)["id"] != first


def test_decide_only_once(conn):
    fid = propose(conn, finding(conn))
    assert [store.decide(conn, fid, "approved", NOW) for _ in range(2)] == [True, False]


def test_edit_prompt_only_while_proposed(conn):
    fid = propose(conn, finding(conn))
    assert store.edit_prompt(conn, fid, "new")
    fix = store.get(conn, fid)
    assert fix["prompt"] == "new" and fix["prompt_edited"] is True
    store.decide(conn, fid, "approved", NOW)
    assert not store.edit_prompt(conn, fid, "later")
    assert store.get(conn, fid)["prompt"] == "new"


def test_steps_are_ordered_and_cut(conn):
    fid = propose(conn, finding(conn))
    store.decide(conn, fid, "approved", NOW)
    assert store.start(conn, fid, NOW) and store.running_id(conn) == fid
    store.add_step(conn, fid, tool="a", input="i" * 400, output="o" * 3_000, ok=True, now=NOW)
    store.add_step(conn, fid, tool="b", input="i", output="o", ok=False, now=NOW)
    steps = store.get(conn, fid)["steps"]
    assert [s["tool"] for s in steps] == ["a", "b"] and [s["position"] for s in steps] == [1, 2]
    assert len(steps[0]["output"]) == 2_000 and len(steps[0]["input"]) == 300
    assert [s["ok"] for s in steps] == [True, False]
    store.finish(conn, fid, "done", "r" * 2_000, NOW)
    assert len(store.get(conn, fid)["report"]) == 1_200 and store.running_id(conn) is None


def test_interrupt_all(conn):
    ids = [propose(conn, finding(conn, k)) for k in "abc"]
    store.decide(conn, ids[0], "approved", NOW)
    store.decide(conn, ids[1], "approved", NOW)
    store.start(conn, ids[1], NOW)
    store.decide(conn, ids[2], "approved", NOW)
    store.start(conn, ids[2], NOW)
    store.finish(conn, ids[2], "done", "fine", NOW)
    assert store.interrupt_all(conn, NOW) == 2
    for i in ids[:2]:
        fix = store.get(conn, i)
        assert fix["status"] == "failed" and fix["report"] == store.INTERRUPTED
    assert store.get(conn, ids[2])["status"] == "done"


def test_finding_prune_keeps_the_fix(conn):
    f = finding(conn)
    fid = propose(conn, f)
    conn.execute("DELETE FROM findings WHERE id = ?", (f,))
    fix = store.get(conn, fid)
    assert fix["finding_id"] is None and fix["finding_title"] == "Web is down"


def test_bad_status_is_refused(conn):
    fid = propose(conn, finding(conn))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE fixes SET status = 'bogus' WHERE id = ?", (fid,))


def test_finish_does_not_overwrite_a_finished_fix(conn):
    fid = propose(conn, finding(conn))
    store.decide(conn, fid, "approved", NOW)
    store.start(conn, fid, NOW)
    store.finish(conn, fid, "stopped", "Stopped by the administrator.", NOW)
    store.finish(conn, fid, "done", "late", NOW)
    fix = store.get(conn, fid)
    assert (fix["status"], fix["report"]) == ("stopped", "Stopped by the administrator.")


def test_finish_does_not_touch_a_proposed_fix(conn):
    fid = propose(conn, finding(conn))
    store.finish(conn, fid, "done", "never", NOW)
    assert store.get(conn, fid)["status"] == "proposed"


def test_add_step_only_while_running(conn):
    fid = propose(conn, finding(conn))
    store.decide(conn, fid, "approved", NOW)
    store.add_step(conn, fid, tool="a", input="i", output="o", ok=True, now=NOW)
    store.start(conn, fid, NOW)
    store.finish(conn, fid, "stopped", "s", NOW)
    store.add_step(conn, fid, tool="b", input="i", output="o", ok=True, now=NOW)
    assert store.get(conn, fid)["steps"] == []


def test_current_container_id_is_the_live_one_by_name(conn):
    from tests.helpers import listing, obs

    t = datetime(2026, 12, 1, tzinfo=UTC)
    assert store.current_container_id(conn, "web") is None
    listing(conn, t, obs("c1", "web"))
    assert store.current_container_id(conn, "web") == "c1"
    listing(conn, t, obs("c2", "db"))  # web is gone from a complete listing
    assert store.current_container_id(conn, "web") is None


LATER = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)


def test_resolving_a_finding_closes_its_proposed_fix(conn):
    from vegapunk.watch.findings import resolve

    fix = propose(conn, finding(conn, key="a"))
    other = propose(conn, finding(conn, key="b"))  # another finding's fix is left alone
    resolve(conn, "a", LATER)
    closed = store.get(conn, fix)
    assert (closed["status"], closed["report"]) == (
        "rejected",
        "Closed: the finding was resolved.",
    )
    assert closed["decided_at"] == "2026-12-02T09:00:00Z"
    assert store.get(conn, other)["status"] == "proposed"


def test_reviewing_a_finding_closes_its_proposed_fix(conn):
    from vegapunk.watch.findings import review

    f = finding(conn)
    fix = propose(conn, f)
    assert review(conn, f, LATER)
    closed = store.get(conn, fix)
    assert (closed["status"], closed["report"]) == (
        "rejected",
        "Closed: the finding was reviewed.",
    )


@pytest.mark.parametrize("live", ["approved", "running"])
def test_closing_a_finding_leaves_an_approved_or_running_fix(conn, live):
    from vegapunk.watch.findings import resolve, review

    f = finding(conn)
    fix = propose(conn, f)
    store.decide(conn, fix, "approved", NOW)
    if live == "running":
        store.start(conn, fix, NOW)
    resolve(conn, "a", LATER)
    assert store.get(conn, fix)["status"] == live
    conn.execute("UPDATE findings SET status = 'open' WHERE id = ?", (f,))
    conn.commit()
    assert review(conn, f, LATER)
    assert store.get(conn, fix)["status"] == live and store.get(conn, fix)["report"] is None


def test_reviewing_a_closed_finding_touches_no_fix(conn):
    from vegapunk.watch.findings import resolve, review

    f = finding(conn)
    fix = propose(conn, f)
    resolve(conn, "a", LATER)
    assert not review(conn, f, LATER)
    assert store.get(conn, fix)["report"] == "Closed: the finding was resolved."


def test_new_fix_columns_start_empty(conn):
    fix = store.get(conn, propose(conn, finding(conn)))
    assert fix["verification"] == "not_applicable" and fix["verified_at"] is None
    assert fix["approved_by"] is None and fix["rollback_container"] is None
    assert fix["new_container_id"] is None


def test_set_verification_records_when_it_settled(conn):
    fid = propose(conn, finding(conn))
    assert store.set_verification(conn, fid, "pending", NOW)
    assert store.get(conn, fid)["verified_at"] is None
    assert store.set_verification(conn, fid, "not_verified", NOW)
    fix = store.get(conn, fid)
    assert fix["verification"] == "not_verified" and fix["verified_at"] == "2026-12-01T12:00:00Z"
    assert store.set_verification(conn, fid, "verified", NOW)
    assert store.get(conn, fid)["verification"] == "verified"
    assert not store.set_verification(conn, 999, "verified", NOW)
    with pytest.raises(ValueError):
        store.set_verification(conn, fid, "maybe", NOW)


def test_set_approved_by_and_rollback_container(conn):
    fid = propose(conn, finding(conn))
    assert store.set_approved_by(conn, fid, "auto-fix")
    assert store.get(conn, fid)["approved_by"] == "auto-fix"
    with pytest.raises(ValueError):
        store.set_approved_by(conn, fid, "someone")
    assert store.set_rollback_container(conn, fid, "web.vegapunk-rollback-1", "b" * 64)
    fix = store.get(conn, fid)
    assert fix["rollback_container"] == "web.vegapunk-rollback-1"
    assert fix["new_container_id"] == "b" * 64
    assert store.set_rollback_container(conn, fid, None)
    fix = store.get(conn, fid)
    assert fix["rollback_container"] is None and fix["new_container_id"] is None
    assert not store.set_approved_by(conn, 999, "you")
    assert not store.set_rollback_container(conn, 999, None)


def test_a_docker_fix_can_be_stored(conn):
    fid = store.propose(
        conn,
        finding(conn),
        FixDraft("docker", "Clean up", "Remove dangling images."),
        target_id=None,
        target_name="Docker",
        now=NOW,
    )
    assert store.get(conn, fid)["kind"] == "docker"


def test_the_original_restart_policy_is_kept_with_the_rollback(conn):
    fid = propose(conn, finding(conn))
    policy = {"Name": "unless-stopped", "MaximumRetryCount": 0}
    assert store.set_rollback_container(conn, fid, "web.vegapunk-rollback-1", "b" * 64, policy)
    assert store.get(conn, fid)["rollback_policy"] == policy
    store.set_rollback_container(conn, fid, None)
    assert store.get(conn, fid)["rollback_policy"] is None
    conn.execute("UPDATE fixes SET rollback_policy = 'not json' WHERE id = ?", (fid,))
    assert store.get(conn, fid)["rollback_policy"] is None


def test_approving_records_who_approved(conn):
    fid = propose(conn, finding(conn))
    assert store.decide(conn, fid, "approved", NOW, approved_by="you")
    assert store.get(conn, fid)["approved_by"] == "you"
    other = propose(conn, finding(conn, key="b"))
    assert store.decide(conn, other, "rejected", NOW, approved_by="you")
    assert store.get(conn, other)["approved_by"] is None
    with pytest.raises(ValueError):
        store.decide(conn, other, "approved", NOW, approved_by="someone")


def test_a_step_can_be_added_to_an_ended_fix_when_asked(conn):
    fid = propose(conn, finding(conn))
    store.add_step(conn, fid, tool="rollback", input="{}", output="Rolled back.", ok=True, now=NOW)
    assert store.get(conn, fid)["steps"] == []
    store.add_step(
        conn,
        fid,
        tool="rollback",
        input="{}",
        output="Rolled back.",
        ok=True,
        now=NOW,
        running_only=False,
    )
    assert [s["tool"] for s in store.get(conn, fid)["steps"]] == ["rollback"]
