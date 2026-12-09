from datetime import UTC, datetime, timedelta

from vegapunk.fixes import store, verify
from vegapunk.fixes.store import FixDraft
from vegapunk.fixes.verify import Verifier
from vegapunk.options import Options
from vegapunk.watch.findings import FindingDraft, upsert_finding
from vegapunk.watch.rules import Signal

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
OPTS = Options.defaults()  # verify_window 10 min, restart_window 15 min, sustain 10 min


def done_fix(conn, key="container_down:web", *, at=NOW):
    finding = upsert_finding(
        conn, FindingDraft("web", "Web is down", "d", "f", ()), key=key, trigger="watch", now=at
    )
    fid = store.propose(
        conn, finding, FixDraft("container", "s", "p"), target_id="c1", target_name="web", now=at
    )
    store.decide(conn, fid, "approved", at, approved_by="you")
    store.start(conn, fid, at)
    store.finish(conn, fid, "done", "Started web.", at)
    return fid


def signal(key="container_down:web", summary="web exited with code 1."):
    rule, subject = key.split(":", 1)
    return Signal(key, rule, subject, summary)  # type: ignore[arg-type]


def tick(v, conn, minutes, *signals):
    v.tick(conn, list(signals), NOW + timedelta(minutes=minutes), OPTS)


def test_begin_pending_for_a_rule_finding(conn):
    fid = done_fix(conn)
    assert verify.begin(conn, fid, NOW) == "pending"
    assert store.get(conn, fid)["verification"] == "pending"


def test_begin_pending_for_the_daily_checks_on_a_daily_check_finding(conn):
    fid = done_fix(conn, key="scheduled:web")
    assert verify.begin(conn, fid, NOW) == "pending"
    fix = store.get(conn, fid)
    assert (fix["verification"], fix["verify_checks"]) == ("pending", 0)
    rule = done_fix(conn, key="container_down:db")
    verify.begin(conn, rule, NOW)
    assert store.get(conn, rule)["verify_checks"] is None  # its signal is watched instead


def test_begin_not_applicable_for_a_closed_daily_check_finding(conn):
    fid = done_fix(conn, key="scheduled:web")
    conn.execute("UPDATE findings SET status = 'reviewed'")
    assert verify.begin(conn, fid, NOW) == "not_applicable"
    assert store.get(conn, fid)["verify_checks"] is None


def checked(conn, key="scheduled:web"):
    fid = done_fix(conn, key=key)
    verify.begin(conn, fid, NOW)
    return fid


def said(fid, verdict, reason="r"):
    return verify.CheckVerdict(fid, verdict, reason)


def verify_steps(conn, fid):
    return [(s["output"], s["ok"]) for s in store.get(conn, fid)["steps"] if s["tool"] == "verify"]


def test_the_verifier_leaves_a_daily_check_fix_to_the_checks(conn):
    fid = checked(conn)
    v = Verifier()
    tick(v, conn, 1)
    tick(v, conn, 60 * 24)
    assert store.get(conn, fid)["verification"] == "pending"


def test_a_daily_check_verifies_a_fix(conn):
    fid = checked(conn)
    verify.judge(conn, [fid], [said(fid, "verified", "Transcodes finished without errors.")], NOW)
    fix = store.get(conn, fid)
    assert fix["verification"] == "verified" and fix["verified_at"]
    assert verify_steps(conn, fid) == [
        ("Verified by the daily check: Transcodes finished without errors.", True)
    ]


def test_a_daily_check_sees_the_problem_again(conn):
    fid = checked(conn)
    verify.judge(conn, [fid], [said(fid, "not_verified", "ffmpeg exited 1 at 3:12 PM UTC.")], NOW)
    assert store.get(conn, fid)["verification"] == "not_verified"
    assert verify_steps(conn, fid) == [
        (
            "Not verified: the daily check saw the problem again. ffmpeg exited 1 at 3:12 PM UTC.",
            False,
        )
    ]


def test_three_checks_that_saw_nothing_end_it_not_seen(conn):
    fid = checked(conn)
    verify.judge(conn, [fid], [said(fid, "not_seen", "No transcodes ran.")], NOW)
    verify.judge(conn, [fid], [], NOW)  # no verdict at all counts the same
    fix = store.get(conn, fid)
    assert (fix["verification"], fix["verify_checks"]) == ("pending", 2)
    verify.judge(conn, [fid], [said(fid, "not_seen", "Still idle.")], NOW)
    fix = store.get(conn, fid)
    assert (fix["verification"], fix["verify_checks"]) == ("not_seen", 3)
    assert fix["verified_at"]
    assert verify_steps(conn, fid) == [
        ("Not seen in daily check 1 of 3: No transcodes ran.", True),
        ("Not seen in daily check 2 of 3: the check gave no verdict for it", True),
        ("Not seen: the problem didn't come up in 3 daily checks. Last: Still idle.", True),
    ]
    verify.judge(conn, [fid], [said(fid, "verified")], NOW)  # settled: nothing changes
    assert store.get(conn, fid)["verification"] == "not_seen"


def test_an_on_demand_check_settles_but_never_counts(conn):
    fid = checked(conn)
    verify.judge(conn, [fid], [said(fid, "not_seen")], NOW, counts=False)
    verify.judge(conn, [fid], [], NOW, counts=False)
    fix = store.get(conn, fid)
    assert (fix["verification"], fix["verify_checks"]) == ("pending", 0)
    assert verify_steps(conn, fid) == []
    verify.judge(conn, [fid], [said(fid, "verified")], NOW, counts=False)
    assert store.get(conn, fid)["verification"] == "verified"


def test_verdicts_on_fixes_not_offered_are_ignored(conn):
    fid = checked(conn)
    other = checked(conn, key="scheduled:db")
    verify.judge(conn, [fid], [said(other, "verified"), said(fid, "bogus")], NOW)
    assert store.get(conn, other)["verification"] == "pending"
    assert store.get(conn, fid)["verify_checks"] == 1  # an unknown verdict is none
    # The first verdict on a fix is the one kept.
    verify.judge(conn, [fid], [said(fid, "not_verified"), said(fid, "verified")], NOW)
    assert store.get(conn, fid)["verification"] == "not_verified"


def test_a_reviewed_finding_ends_its_pending_fix_not_applicable(conn):
    fid = checked(conn)
    conn.execute("UPDATE findings SET status = 'reviewed'")
    tick(Verifier(), conn, 1)
    fix = store.get(conn, fid)
    assert fix["verification"] == "not_applicable" and fix["verified_at"] is None
    assert verify_steps(conn, fid) == [(verify.CLOSED, True)]


def test_a_pruned_finding_ends_its_pending_fix_not_applicable(conn):
    fid = checked(conn)
    conn.execute("DELETE FROM findings")
    tick(Verifier(), conn, 1)
    assert store.get(conn, fid)["verification"] == "not_applicable"


def test_a_fix_no_check_judged_ends_not_seen_after_the_deadline(conn):
    fid = checked(conn)
    v = Verifier()
    tick(v, conn, int(verify.CHECKS_DEADLINE.total_seconds() // 60) - 1)
    assert store.get(conn, fid)["verification"] == "pending"
    tick(v, conn, int(verify.CHECKS_DEADLINE.total_seconds() // 60))
    assert store.get(conn, fid)["verification"] == "not_seen"
    assert verify_steps(conn, fid) == [(verify.OVERDUE, True)]


def test_a_not_seen_fix_lets_its_kept_copy_go_after_the_keep(conn):
    keep = timedelta(hours=24)
    fid = checked(conn)
    store.set_rollback_container(conn, fid, "web.vegapunk-rollback-1", "new1")
    assert store.expired_rollbacks(conn, NOW + timedelta(days=30), keep) == []  # pending keeps
    for _ in range(3):
        verify.judge(conn, [fid], [], NOW)
    assert store.expired_rollbacks(conn, NOW + keep - timedelta(seconds=1), keep) == []
    assert store.expired_rollbacks(conn, NOW + keep, keep) == [(fid, "web.vegapunk-rollback-1")]


def test_verified_after_the_window_clear(conn):
    fid = done_fix(conn)
    verify.begin(conn, fid, NOW)
    v = Verifier()
    tick(v, conn, 1)  # first clear tick starts the window
    tick(v, conn, 5)
    assert store.get(conn, fid)["verification"] == "pending"
    tick(v, conn, 6)
    fix = store.get(conn, fid)
    assert fix["verification"] == "verified" and fix["verified_at"]
    step = fix["steps"][-1]
    assert step["tool"] == "verify" and step["ok"] is True
    assert step["output"] == "Verified: the signal stayed clear for 5 minutes."


def test_not_verified_when_it_fires_again(conn):
    fid = done_fix(conn)
    verify.begin(conn, fid, NOW)
    v = Verifier()
    tick(v, conn, 1)
    tick(v, conn, 3, signal(summary="web exited with code 2."))
    fix = store.get(conn, fid)
    assert fix["verification"] == "not_verified"
    assert fix["steps"][-1]["output"] == (
        "Not verified: the signal fired again. web exited with code 2."
    )
    assert fix["steps"][-1]["ok"] is False


def test_a_signal_still_firing_from_before_waits_for_the_rule_lookback(conn):
    fid = done_fix(conn, key="restart_loop:web")
    verify.begin(conn, fid, NOW)
    v = Verifier()
    loop = signal("restart_loop:web", "web restarted 2 times in 5 minutes.")
    tick(v, conn, 1, loop)
    tick(v, conn, 9, loop)  # window 5 + restart_window 5: not yet
    assert store.get(conn, fid)["verification"] == "pending"
    tick(v, conn, 10, loop)
    fix = store.get(conn, fid)
    assert fix["verification"] == "not_verified"
    assert fix["steps"][-1]["output"].startswith(
        "Not verified: the signal was still firing 10 minutes after the fix."
    )


def test_a_signal_that_outlasts_the_fix_then_clears_is_verified(conn):
    fid = done_fix(conn, key="restart_loop:web")
    verify.begin(conn, fid, NOW)
    v = Verifier()
    tick(v, conn, 1, signal("restart_loop:web"))
    tick(v, conn, 14)  # the old restarts left the window
    tick(v, conn, 24)
    assert store.get(conn, fid)["verification"] == "verified"


def test_other_signals_do_not_count(conn):
    fid = done_fix(conn)
    verify.begin(conn, fid, NOW)
    v = Verifier()
    tick(v, conn, 1, signal("container_down:db"))
    tick(v, conn, 11, signal("container_down:db"))
    assert store.get(conn, fid)["verification"] == "verified"


def test_a_rollback_settles_it_first(conn):
    fid = done_fix(conn)
    verify.begin(conn, fid, NOW)
    v = Verifier()
    tick(v, conn, 1)
    assert store.settle_pending(conn, fid, "not_verified", NOW)
    tick(v, conn, 11)
    fix = store.get(conn, fid)
    assert fix["verification"] == "not_verified"
    assert [s for s in fix["steps"] if s["tool"] == "verify"] == []


def test_a_pruned_finding_makes_it_not_applicable(conn):
    fid = done_fix(conn)
    verify.begin(conn, fid, NOW)
    conn.execute("DELETE FROM findings")
    conn.commit()
    tick(Verifier(), conn, 1)
    assert store.get(conn, fid)["verification"] == "not_applicable"


def test_expired_rollbacks(conn):
    keep = timedelta(hours=24)
    verified = done_fix(conn, key="container_down:a")
    store.set_rollback_container(conn, verified, "a.vegapunk-rollback-1", "new1")
    store.set_verification(conn, verified, "verified", NOW)
    unverifiable = done_fix(conn, key="scheduled:b")
    store.set_rollback_container(conn, unverifiable, "b.vegapunk-rollback-2", "new2")
    store.set_verification(conn, unverifiable, "not_applicable", NOW)
    failed = done_fix(conn, key="container_down:c")
    store.set_rollback_container(conn, failed, "c.vegapunk-rollback-3", "new3")
    store.set_verification(conn, failed, "not_verified", NOW)
    assert store.expired_rollbacks(conn, NOW + keep - timedelta(seconds=1), keep) == []
    due = store.expired_rollbacks(conn, NOW + keep, keep)
    assert due == [(verified, "a.vegapunk-rollback-1"), (unverifiable, "b.vegapunk-rollback-2")]


def test_expiry_text():
    assert (
        verify.expiry_text(timedelta(hours=24)) == "Removed automatically 24 hours after the fix:"
    )
    assert verify.expiry_text(timedelta(hours=1)) == "Removed automatically 1 hour after the fix:"


def test_running_hot_looks_back_as_far_as_the_rule_holds():
    from vegapunk.fixes.verify import lookback
    from vegapunk.options import Options

    opts = Options.defaults()
    assert lookback("running_hot:host", opts) == opts.rules.sustain
