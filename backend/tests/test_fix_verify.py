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


def test_begin_not_applicable_for_a_daily_check_finding(conn):
    fid = done_fix(conn, key="scheduled:web")
    assert verify.begin(conn, fid, NOW) == "not_applicable"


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
