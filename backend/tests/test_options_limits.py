"""Investigations, rules, retention, capture, GitHub refresh and sign-in read their limits
from the settings file each time they run: a changed option changes what they do, with no
restart."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from tests.agent_helpers import FixedOptions, save_config
from tests.conftest import CREDENTIALS
from tests.helpers import listing, obs, set_status
from tests.helpers import now as utc_now
from tests.test_github import FakeHub, add
from tests.test_watch_rules import NOW, container, see
from tests.test_watch_runner import (
    RESTART,
    T0,
    Clock,
    Investigator,
    Signals,
    db,
    open_findings,
    runner,
    set_check,
)
from vegapunk.capture.ingest import ingest
from vegapunk.capture.records import ContainerList, ContainerObservation, HostSample
from vegapunk.capture.rollup import prune
from vegapunk.capture.scheduler import Scheduler
from vegapunk.github.refresh import check_due
from vegapunk.options import Options, capture_interval
from vegapunk.watch.findings import record_investigation, review
from vegapunk.watch.rules import evaluate
from vegapunk.watch.runner import capped


@pytest.fixture
def world(settings, db_path):
    """Two containers, a saved provider, and the daily check switched off."""
    db(settings, lambda c: listing(c, T0, obs("a", "web"), obs("b", "db")))
    save_config(settings)
    set_check(settings, enabled=False)
    return settings


@pytest.fixture
def signals(monkeypatch) -> Signals:
    return Signals(monkeypatch)


def opts(**changes) -> Options:
    return Options.defaults().replace({k.replace("__", "."): v for k, v in changes.items()})


# ---- investigations
def test_the_cap_text_names_the_configured_number():
    assert capped(20) == (
        "The agent will look into this when the daily limit of 20 investigations allows."
    )
    assert capped(1) == (
        "The agent will look into this when the daily limit of 1 investigation allows."
    )
    assert capped(0) == (
        "The agent will look into this when the daily limit of 0 investigations allows."
    )


def test_a_daily_cap_of_one_holds_back_the_second_signal(world, signals):
    db(
        world,
        lambda c: record_investigation(c, "other", "watch", T0 - timedelta(hours=1), "nothing"),
    )
    inv = Investigator([])
    signals.now = [RESTART]
    store = FixedOptions({"investigations.daily_cap": 1})
    run = runner(world, inv, Clock(), options=store)
    asyncio.run(run.tick())
    assert inv.calls == []
    (finding,) = open_findings(world)
    assert (finding["agent_state"], finding["diagnosis"]) == ("waiting", capped(1))
    # Raised in the file: the next tick investigates, no restart needed.
    store.options = opts(investigations__daily_cap=2)
    asyncio.run(run.tick())
    assert len(inv.calls) == 1


def test_the_cooldown_comes_from_the_options(world, signals):
    clock, inv = Clock(), Investigator([])
    signals.now = [RESTART]
    store = FixedOptions({"investigations.cooldown": timedelta(minutes=5)})

    async def go():
        r = runner(world, inv, clock, options=store)
        await r.tick()
        # The rule finding is settled once looked at; reopen it as waiting for another look.
        db(world, lambda c: c.execute("UPDATE findings SET agent_state = 'waiting'"))
        clock.advance(minutes=4)
        await r.tick()
        assert len(inv.calls) == 1
        clock.advance(minutes=2)
        await r.tick()

    asyncio.run(go())
    assert len(inv.calls) == 2


def test_the_back_off_comes_from_the_options(world, signals):
    from vegapunk.watch.investigate import InvestigationError

    clock = Clock()
    inv = Investigator(InvestigationError("error", "down"), [])
    signals.now = [RESTART]
    store = FixedOptions({"investigations.backoff": timedelta(minutes=2)})

    async def go():
        r = runner(world, inv, clock, options=store)
        await r.tick()
        db(world, lambda c: c.execute("UPDATE findings SET agent_state = 'waiting'"))
        clock.advance(minutes=1)
        await r.tick()
        assert len(inv.calls) == 1
        clock.advance(minutes=2)
        await r.tick()

    asyncio.run(go())
    assert len(inv.calls) == 2


def test_clear_after_comes_from_the_options(world, signals):
    clock, inv = Clock(), Investigator([])
    store = FixedOptions({"investigations.clear_after": timedelta(minutes=2)})
    signals.now = [RESTART]

    async def go():
        r = runner(world, inv, clock, options=store)
        await r.tick()
        signals.now = []
        clock.advance(seconds=15)
        await r.tick()  # first seen gone
        clock.advance(minutes=1)
        await r.tick()
        assert len(open_findings(world)) == 1
        clock.advance(minutes=1)
        await r.tick()

    asyncio.run(go())
    assert open_findings(world) == []


def test_review_quiet_comes_from_the_options(world, signals):
    clock, inv = Clock(), Investigator([])
    store = FixedOptions(
        {
            "investigations.review_quiet": timedelta(hours=1),
            "investigations.clear_after": timedelta(minutes=1),
        }
    )
    signals.now = [RESTART]

    async def go():
        r = runner(world, inv, clock, options=store)
        await r.tick()
        (finding,) = open_findings(world)
        db(world, lambda c: review(c, finding["id"], clock()))
        # It clears, then comes back after the quiet hour: a new finding.
        signals.now = []
        for _ in range(3):
            clock.advance(minutes=1)
            await r.tick()
        clock.advance(hours=1)
        signals.now = [RESTART]
        await r.tick()

    asyncio.run(go())
    assert len(open_findings(world)) == 1


def test_the_runner_passes_its_options_and_interval_to_the_rules(world, monkeypatch):
    from vegapunk.watch import rules

    seen = []

    def fake(conn, now, interval=15, started_at=None, options=None):
        seen.append((interval, options))
        return []

    monkeypatch.setattr(rules, "evaluate", fake)
    store = FixedOptions({"capture.interval": timedelta(seconds=30), "rules.restarts": 7})
    asyncio.run(runner(world, Investigator([]), Clock(), options=store).tick())
    assert seen == [(30, store.options)]


def test_the_runner_waits_one_capture_interval_between_ticks(world, signals, monkeypatch):
    from vegapunk.watch import runner as runner_module

    slept = []

    async def sleep(seconds):
        slept.append(seconds)
        raise asyncio.CancelledError

    monkeypatch.setattr(runner_module.asyncio, "sleep", sleep)
    store = FixedOptions({"capture.interval": timedelta(seconds=30)})
    set_check(world, enabled=False)
    r = runner(world, Investigator([]), Clock(), options=store)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(r._loop())
    assert slept == [30]


# ---- rules
def test_the_restart_count_comes_from_the_options(conn):
    for ago, count in [(14, 0), (8, 1), (3, 2)]:
        see(conn, ago, count)
    assert evaluate(conn, NOW) == []
    (s,) = evaluate(conn, NOW, options=opts(rules__restarts=2))
    assert s.key == "restart_loop:web"
    short = opts(rules__restarts=2, rules__restart_window=timedelta(minutes=5))
    assert evaluate(conn, NOW, options=short) == []


def test_high_use_limits_come_from_the_options(conn):
    t = int(NOW.timestamp())
    for i in range(21):
        conn.execute(
            "INSERT INTO host_metrics (res, ts, cpu_pct) VALUES (0, ?, 80)", (t - 300 + 15 * i,)
        )
    conn.commit()
    assert evaluate(conn, NOW) == []
    loose = opts(rules__high_percent=75, rules__sustain=timedelta(minutes=5))
    (s,) = evaluate(conn, NOW, options=loose)
    assert s.summary == "CPU at 80% for 5 min."
    # Coverage: 21 samples are not 80% of a 10-minute window (40) but are 50% of it.
    ten = opts(rules__high_percent=75)
    assert evaluate(conn, NOW, options=ten) == []


def test_coverage_comes_from_the_options(conn):
    t = int(NOW.timestamp())
    # 32 samples 19 s apart: 80% of the 40 a 10-minute window expects at 15 s.
    for i in range(32):
        conn.execute(
            "INSERT INTO host_metrics (res, ts, cpu_pct) VALUES (0, ?, 95)", (t - 19 * 31 + 19 * i,)
        )
    conn.commit()
    assert [s.key for s in evaluate(conn, NOW, 15)] == ["high_cpu:host"]
    assert evaluate(conn, NOW, 15, options=opts(rules__coverage=0.9)) == []


def test_disk_high_percent_comes_from_the_options(conn):
    conn.execute(
        "INSERT INTO host_metrics (res, ts, disk_used, disk_total) VALUES (0, ?, 85, 100)",
        (int(NOW.timestamp()),),
    )
    conn.commit()
    assert evaluate(conn, NOW) == []
    (s,) = evaluate(conn, NOW, options=opts(rules__disk_high_percent=80))
    assert s.summary == "Storage at 85% used."


def test_the_disk_trend_limits_come_from_the_options(conn):
    t = int(NOW.timestamp())
    # 50% to 60% over three hours: 3.3 points an hour, full in about 12 h.
    for i in range(7):
        conn.execute(
            "INSERT INTO host_metrics (res, ts, disk_used, disk_total) VALUES (300, ?, ?, 600)",
            (t - 3 * 3600 + 1800 * i, 300 + 10 * i),
        )
    conn.commit()
    assert [s.key for s in evaluate(conn, NOW)] == ["disk_filling:host"]
    assert evaluate(conn, NOW, options=opts(rules__disk_horizon=timedelta(hours=6))) == []
    assert evaluate(conn, NOW, options=opts(rules__disk_min_slope=5.0)) == []
    assert evaluate(conn, NOW, options=opts(rules__disk_min_history=timedelta(hours=4))) == []
    assert evaluate(conn, NOW, options=opts(rules__disk_trend_window=timedelta(hours=1))) == []


def test_clean_exit_codes_come_from_the_options(conn):
    container(conn, state="exited", code=1, marker="2026-01-01T11:50:00Z")
    assert [s.key for s in evaluate(conn, NOW)] == ["container_down:web"]
    assert evaluate(conn, NOW, options=opts(rules__clean_exit_codes=(0, 1))) == []


# ---- retention
def test_raw_keep_comes_from_the_options(conn):
    t = datetime(2026, 1, 1, 12, tzinfo=UTC)
    for hours in (2, 0.5):
        at = t - timedelta(hours=hours)
        ingest(conn, at, [HostSample(1.0, 1, 2, 3, 4, at)])
    prune(conn, t)
    assert conn.execute("SELECT count(*) FROM host_metrics WHERE res = 0").fetchone()[0] == 2
    prune(conn, t, opts(capture__raw_keep=timedelta(hours=1)))
    assert conn.execute("SELECT count(*) FROM host_metrics WHERE res = 0").fetchone()[0] == 1


def test_the_other_retention_limits_come_from_the_options(conn):
    t = datetime(2026, 3, 1, 12, tzinfo=UTC)
    old = t - timedelta(days=3)
    conn.execute(
        "INSERT INTO host_metrics (res, ts, cpu_pct) VALUES (300, ?, 1)", (int(old.timestamp()),)
    )
    obs = ContainerObservation("c1", "web", "img", "running", None, 0, old)
    ingest(conn, old, [ContainerList((obs,))])
    conn.execute(
        "INSERT INTO container_restarts (container_id, ts, restart_count, previous_count) "
        "VALUES ('c1', ?, 1, 0)",
        (int(old.timestamp()),),
    )
    record_investigation(conn, "k", "watch", old, "nothing")
    conn.execute(
        "INSERT INTO findings (key, subject, title, diagnosis, suggested_fix, status, trigger, "
        "first_seen_at, last_seen_at, resolved_at) VALUES ('k', 'web', 't', 'd', '', "
        "'resolved', 'watch', ?, ?, ?)",
        (old.isoformat(),) * 3,
    )
    conn.commit()

    def counts():
        return [
            conn.execute(sql).fetchone()[0]
            for sql in (
                "SELECT count(*) FROM host_metrics WHERE res = 300",
                "SELECT count(*) FROM container_restarts",
                "SELECT count(*) FROM investigations",
                "SELECT count(*) FROM findings",
            )
        ]

    prune(conn, t)
    assert counts() == [1, 1, 1, 1]
    two = timedelta(days=2)
    prune(conn, t, opts(capture__rollup_keep=two, capture__restart_keep=two))
    assert counts() == [0, 0, 1, 1]
    prune(conn, t, opts(capture__investigation_keep=two, capture__finding_keep=two))
    assert counts() == [0, 0, 0, 0]


def test_fix_keep_comes_from_the_options(conn):
    t = datetime(2026, 3, 1, 12, tzinfo=UTC)
    old = (t - timedelta(days=3)).isoformat()
    conn.execute(
        "INSERT INTO fixes (finding_id, finding_title, kind, target_name, summary, prompt, "
        "status, created_at, finished_at) VALUES (NULL, 't', 'container', 'web', 's', 'p', "
        "'done', ?, ?)",
        (old, old),
    )
    conn.commit()
    prune(conn, t)
    assert conn.execute("SELECT count(*) FROM fixes").fetchone()[0] == 1
    prune(conn, t, opts(capture__fix_keep=timedelta(days=2)))
    assert conn.execute("SELECT count(*) FROM fixes").fetchone()[0] == 0


def test_the_scheduler_prunes_with_the_current_options(db_path):
    from vegapunk.db import connect

    t = datetime(2026, 1, 1, 12, tzinfo=UTC)
    c = connect(db_path)
    at = t - timedelta(hours=2)
    ingest(c, at, [HostSample(1.0, 1, 2, 3, 4, at)])
    c.close()
    store = FixedOptions({"capture.raw_keep": timedelta(hours=1)})
    Scheduler(db_path, [], clock=lambda: t, options=store).run_once()
    c = connect(db_path)
    try:
        assert c.execute("SELECT count(*) FROM host_metrics WHERE res = 0").fetchone()[0] == 0
    finally:
        c.close()


# ---- the capture interval
def test_capture_interval_is_whole_seconds():
    assert capture_interval(Options.defaults()) == 15
    assert capture_interval(opts(capture__interval=timedelta(seconds=30))) == 30


def test_the_scheduler_waits_the_interval_read_at_each_cycle(db_path):
    store = FixedOptions({"capture.interval": timedelta(seconds=30)})
    s = Scheduler(db_path, [], options=store)
    waits = []

    class Stop:
        def is_set(self):
            return len(waits) >= 2

        def wait(self, seconds):
            waits.append(seconds)
            store.options = opts(capture__interval=timedelta(seconds=45))
            return len(waits) >= 2

    s._stop = Stop()
    s._loop()
    assert 29 < waits[0] <= 30 and 44 < waits[1] <= 45


def test_the_api_uses_the_current_capture_interval(signed_in, conn):
    set_status(conn, "host", utc_now() - timedelta(seconds=60))
    body = signed_in.get("/api/host").json()["capture"]
    assert body["interval_seconds"] == 15 and body["sources"]["host"]["stale"] is True
    signed_in.app.state.options = FixedOptions({"capture.interval": timedelta(seconds=30)})
    body = signed_in.get("/api/host").json()["capture"]
    assert body["interval_seconds"] == 30 and body["sources"]["host"]["stale"] is False
    metrics = signed_in.get("/api/host/metrics?range=1h").json()
    assert metrics["resolution_seconds"] == 30


# ---- GitHub refresh
def test_refresh_every_and_per_tick_come_from_the_options(settings, conn):
    from cryptography.fernet import Fernet

    hub = FakeHub({f"acme/{n}": {"release": "v1.0.0"} for n in "abc"})
    key = Fernet.generate_key()
    t = datetime(2026, 1, 1, 12, tzinfo=UTC)
    for name in ("a", "b", "c"):
        add(conn, hub, name=name, at=t - timedelta(hours=2))
    assert check_due(settings.db_path, key, hub.make, t) == 0  # 6 h by default
    hourly = opts(github__refresh_every=timedelta(hours=1), github__per_tick=2)
    assert check_due(settings.db_path, key, hub.make, t, hourly) == 2
    assert check_due(settings.db_path, key, hub.make, t, hourly) == 1


# ---- sign-in
BAD = {"username": "admin", "password": "wrong"}


def test_max_failures_and_lockout_come_from_the_options(admin_client):
    admin_client.app.state.options = FixedOptions({"sign_in.max_failures": 2})
    for _ in range(2):
        assert admin_client.post("/api/auth/sign-in", json=BAD).status_code == 401
    r = admin_client.post("/api/auth/sign-in", json=CREDENTIALS)
    assert r.status_code == 429
    assert r.json()["detail"] == "Sign-in is paused after 2 failed tries."
    assert 0 < int(r.headers["retry-after"]) <= 15 * 60
    admin_client.app.state.options = FixedOptions(
        {"sign_in.max_failures": 2, "sign_in.lockout": timedelta(hours=1)}
    )
    r = admin_client.post("/api/auth/sign-in", json=CREDENTIALS)
    assert 15 * 60 < int(r.headers["retry-after"]) <= 3600


def test_the_session_lifetime_sets_the_cookie_and_the_expiry(admin_client, conn):
    admin_client.app.state.options = FixedOptions({"sign_in.session_lifetime": timedelta(days=1)})
    r = admin_client.post("/api/auth/sign-in", json=CREDENTIALS)
    assert "max-age=86400" in r.headers["set-cookie"].lower()
    row = conn.execute(
        "SELECT created_at, expires_at FROM sessions ORDER BY expires_at LIMIT 1"
    ).fetchone()
    life = datetime.fromisoformat(row["expires_at"]) - datetime.fromisoformat(row["created_at"])
    assert life == timedelta(days=1)


def test_the_default_session_lifetime_is_thirty_days(admin_client):
    r = admin_client.post("/api/auth/sign-in", json=CREDENTIALS)
    assert f"max-age={30 * 86400}" in r.headers["set-cookie"].lower()


# ---- fix round 1
def test_a_tick_uses_one_set_of_options_even_if_the_file_changes_mid_tick(
    world, signals, monkeypatch
):
    from vegapunk.watch import runner as runner_module

    used = []

    async def fake_investigate(factory, **kw):
        used.append(factory.options)
        return []

    monkeypatch.setattr(runner_module, "investigate", fake_investigate)
    signals.now = [RESTART]
    store = FixedOptions({"checks.max_steps": 3})
    r = runner_module.Runner(world, None, b"k" * 44, T0, clock=Clock(), start=False, options=store)
    monkeypatch.setattr(
        runner_module, "_provider", lambda c, k: runner_module._Provider(object(), None, None)
    )
    original = r._still_due

    def still_due(*args):
        fresh = original(*args)
        store.options = opts(checks__max_steps=7)  # the file changes before the run
        return fresh

    r._still_due = still_due
    asyncio.run(r.tick())
    assert [o.checks.max_steps for o in used] == [3]


def test_a_daily_cap_of_zero_says_investigations_are_off(world, signals):
    inv = Investigator([])
    signals.now = [RESTART]
    store = FixedOptions({"investigations.daily_cap": 0})
    clock = Clock()
    r = runner(world, inv, clock, options=store)
    asyncio.run(r.tick())
    assert inv.calls == []
    (finding,) = open_findings(world)
    assert (finding["agent_state"], finding["diagnosis"]) == (
        "off",
        "The daily limit of investigations is set to 0 in Settings, so nothing has looked "
        "into this yet.",
    )
    # Raised again: the finding is waiting, then investigated.
    store.options = opts(investigations__daily_cap=20)
    clock.advance(seconds=15)
    asyncio.run(r.tick())
    assert len(inv.calls) == 1


def test_a_shorter_session_lifetime_ends_existing_sign_ins(admin_client, conn):
    assert admin_client.post("/api/auth/sign-in", json=CREDENTIALS).status_code == 204
    assert admin_client.get("/api/me").status_code == 200
    old = (datetime.now(UTC) - timedelta(days=10)).isoformat()
    conn.execute("UPDATE sessions SET created_at = ?", (old,))
    conn.commit()
    assert admin_client.get("/api/me").status_code == 200  # 30 days by default
    admin_client.app.state.options = FixedOptions({"sign_in.session_lifetime": timedelta(days=1)})
    assert admin_client.get("/api/me").status_code == 401


def test_session_validity_takes_the_lifetime(conn):
    from vegapunk.auth.sessions import create_session, session_is_valid

    t = datetime(2026, 1, 1, tzinfo=UTC)
    token = create_session(conn, t)
    later = t + timedelta(days=10)
    assert session_is_valid(conn, token, later)
    assert not session_is_valid(
        conn, token, later, opts(sign_in__session_lifetime=timedelta(days=1))
    )


def test_the_refresher_reads_the_options_in_its_worker_thread(settings, monkeypatch):
    import threading

    from vegapunk.github import refresh

    seen = []

    class Store:
        def current(self):
            seen.append(threading.current_thread() is threading.main_thread())
            return Options.defaults()

    def fake_check_due(*args):
        seen.append(("checked", args[-1] == Options.defaults()))
        return 0

    monkeypatch.setattr(refresh, "check_due", fake_check_due)

    async def go():
        r = refresh.Refresher(settings.db_path, b"k", lambda t: None, options=Store())
        r.start()
        for _ in range(100):
            if len(seen) >= 2:
                break
            await asyncio.sleep(0.01)
        await r.stop()

    asyncio.run(go())
    assert seen[:2] == [False, ("checked", True)]
