import json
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


@pytest.mark.parametrize("status", ["resolved", "reviewed"])
def test_no_fix_is_stored_for_a_finding_that_is_not_open(conn, status):
    f = finding(conn)
    conn.execute("UPDATE findings SET status = ? WHERE id = ?", (status, f))
    assert propose(conn, f) is None
    assert conn.execute("SELECT COUNT(*) FROM fixes").fetchone()[0] == 0
    assert propose(conn, 9_999) is None  # gone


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


# ---- repeats: does a proposed fix do what an earlier one of this finding did
def end(conn, fid, status, *, steps=(), report="r", verification=None, rolled_back=False):
    store.decide(conn, fid, "approved", NOW)
    store.start(conn, fid, NOW)
    for tool, inp in steps:
        store.add_step(conn, fid, tool=tool, input=inp, output="o", ok=True, now=NOW)
    store.finish(conn, fid, status, report, NOW)
    if verification:
        store.set_verification(conn, fid, verification, NOW)
    if rolled_back:
        store.add_step(
            conn, fid, tool="rollback", input="{}", output="o", ok=True, now=NOW, running_only=False
        )


def act(action):
    return [("container_action", json.dumps({"action": action}))]


def next_fix(conn, f, summary, prompt=""):
    return store.get(conn, propose(conn, f, summary=summary, prompt=prompt or summary))


def repeated_by(conn, f, summary):
    """What `repeats` says of a new fix with this summary, which is then taken away so
    that the next question can be asked of the same finding."""
    new = next_fix(conn, f, summary)
    found = store.repeats(conn, new)
    conn.execute("DELETE FROM fixes WHERE id = ?", (new["id"],))
    conn.commit()
    return found


def test_a_restart_after_a_failed_restart_repeats_it(conn):
    f = finding(conn)
    first = propose(conn, f, summary="Restart web", prompt="restart")
    end(conn, first, "failed", steps=act("restart"))
    again = next_fix(conn, f, "Restart web")
    found = store.repeats(conn, again)
    assert found == {"fix_id": first, "outcome": "failed", "at": found["at"]}
    assert found["at"].startswith("2026-12-01")


def test_each_kind_of_bad_end_is_reported_as_its_own_outcome(conn):
    cases = [
        ("rolled_back", dict(status="done", steps=act("update"), rolled_back=True), "Update web"),
        (
            "not_verified",
            dict(status="done", steps=act("restart"), verification="not_verified"),
            "Restart web",
        ),
        ("failed", dict(status="stopped", steps=act("restart")), "Restart web"),
    ]
    for outcome, kw, summary in cases:
        f = finding(conn, key=outcome)
        first = propose(conn, f, summary=summary)
        end(conn, first, **kw)
        found = store.repeats(conn, next_fix(conn, f, summary))
        assert found["fix_id"] == first and found["outcome"] == outcome


def test_a_restart_after_a_rejected_restart_repeats_it(conn):
    f = finding(conn)
    first = propose(conn, f, summary="Restart web")
    store.decide(conn, first, "rejected", NOW)
    found = store.repeats(conn, next_fix(conn, f, "Restart web"))
    assert found["fix_id"] == first and found["outcome"] == "rejected"


def test_a_fix_closed_by_the_finding_is_not_a_rejection(conn):
    f = finding(conn)
    first = propose(conn, f, summary="Restart web")
    store.decide(conn, first, "rejected", NOW)
    conn.execute(
        "UPDATE fixes SET report = 'Closed: the finding was reviewed.' WHERE id = ?", (first,)
    )
    conn.commit()
    assert store.repeats(conn, next_fix(conn, f, "Restart web")) is None


def test_a_done_and_verified_restart_is_not_repeated(conn):
    f = finding(conn)
    first = propose(conn, f, summary="Restart web")
    end(conn, first, "done", steps=act("restart"), verification="verified")
    assert store.repeats(conn, next_fix(conn, f, "Restart web")) is None


def test_a_different_action_is_not_a_repeat(conn):
    f = finding(conn)
    first = propose(conn, f, summary="Restart web")
    end(conn, first, "failed", steps=act("restart"))
    assert repeated_by(conn, f, "Stop web") is None
    assert repeated_by(conn, f, "Start web") is None  # start is not restart


def test_another_findings_failed_restart_is_not_a_repeat(conn):
    other = finding(conn, key="other")
    first = propose(conn, other, summary="Restart web")
    end(conn, first, "failed", steps=act("restart"))
    assert store.repeats(conn, next_fix(conn, finding(conn, key="mine"), "Restart web")) is None


def test_the_earlier_actions_come_from_its_text_when_it_ran_none(conn):
    f = finding(conn)
    first = propose(conn, f, summary="Restart web", prompt="restart it")
    end(conn, first, "failed")  # no steps
    assert store.repeats(conn, next_fix(conn, f, "Restart web"))["fix_id"] == first


def test_the_actions_it_ran_win_over_its_text(conn):
    f = finding(conn)
    first = propose(conn, f, summary="Restart web", prompt="restart it")
    end(conn, first, "failed", steps=act("stop"))
    assert repeated_by(conn, f, "Restart web") is None
    assert repeated_by(conn, f, "Stop web")["fix_id"] == first


def test_a_cleanup_is_compared_by_what_it_cleaned(conn):
    f = finding(conn)
    first = store.propose(
        conn,
        f,
        FixDraft("docker", "Clean up", "remove dangling images"),
        target_id=None,
        target_name="Docker",
        now=NOW,
    )
    end(conn, first, "failed", steps=[("docker_cleanup", '{"what":"dangling_images"}')])
    again = store.get(
        conn,
        store.propose(
            conn,
            f,
            FixDraft("docker", "Clean up", "remove dangling images"),
            target_id=None,
            target_name="Docker",
            now=NOW,
        ),
    )
    assert store.repeats(conn, again)["fix_id"] == first


def test_decide_records_a_reason_only_for_a_rejection(conn):
    a = propose(conn, finding(conn, key="a"))
    assert store.decide(conn, a, "rejected", NOW, reason="backup job")
    assert store.get(conn, a)["reject_reason"] == "backup job"
    b = propose(conn, finding(conn, key="b"))
    assert store.decide(conn, b, "approved", NOW, reason="ignored")
    assert store.get(conn, b)["reject_reason"] is None


@pytest.mark.parametrize("text", ["x" * 201, "a\nb", "a\x07b"])
def test_clean_reason_refuses(text):
    with pytest.raises(ValueError):
        store.clean_reason(text)


def test_clean_reason_trims_and_empty_is_none():
    assert store.clean_reason("  why  ") == "why"
    assert store.clean_reason("   ") is None and store.clean_reason(None) is None


def test_an_update_after_a_failed_start_is_not_a_repeat(conn):
    # The new fix's text also says "started", but what it does is update.
    f = finding(conn)
    first = propose(conn, f, summary="Start web", prompt="start it")
    end(conn, first, "failed", steps=act("start"))
    new = next_fix(
        conn, f, "Update web to the latest image", "Pull the new image, then make sure it started"
    )
    assert store.repeats(conn, new) is None


def test_a_restart_that_mentions_stopped_is_still_a_restart(conn):
    f = finding(conn)
    first = propose(conn, f, summary="Stop web", prompt="stop it")
    end(conn, first, "failed", steps=act("stop"))
    new = next_fix(conn, f, "Restart web. If it is still stopped afterwards, report it")
    assert store.repeats(conn, new) is None


def test_a_refused_action_was_not_tried(conn):
    from vegapunk.fixes.tools import AUTO_ONLY

    f = finding(conn)
    first = propose(conn, f, summary="Restart web", prompt="restart it")
    store.decide(conn, first, "approved", NOW)
    store.start(conn, first, NOW)
    store.add_step(
        conn,
        first,
        tool="container_action",
        input='{"action":"restart"}',
        output="o",
        ok=True,
        now=NOW,
    )
    store.add_step(
        conn,
        first,
        tool="container_action",
        input='{"action":"stop"}',
        output=AUTO_ONLY,
        ok=False,
        now=NOW,
    )
    store.finish(conn, first, "failed", "r", NOW)
    assert repeated_by(conn, f, "Stop web") is None
    assert repeated_by(conn, f, "Restart web")["fix_id"] == first
