"""The runner: when signals and the daily check call the model, and what is stored.

Most tests drive `tick` with a fake clock, fake signals and a fake investigator. The limits
(cooldown, cap, back-off) are read from the `investigations` table, so a new Runner on the
same database (a restart) keeps them.
"""

import asyncio
import json
import logging
import os
import tempfile
import threading
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from tests.agent_helpers import (
    CRYPTO_KEY,
    FakeDocker,
    FakeProvider,
    FixedOptions,
    Turn,
    agent_factory,
    save_config,
)
from tests.fake_openai import FakeOpenAI, create_app, serve
from tests.helpers import listing, obs, seed_history
from vegapunk.ai import store
from vegapunk.app import create_app as create_vegapunk
from vegapunk.config import Settings
from vegapunk.db import connect
from vegapunk.fixes import store as fixes_store
from vegapunk.fixes import verify
from vegapunk.fixes.store import FixDraft
from vegapunk.watch import findings as findings_module
from vegapunk.watch import rules
from vegapunk.watch.findings import (
    EvidenceLine,
    FindingDraft,
    get_finding,
    list_findings,
    record_investigation,
    resolve,
    review,
    save_check_settings,
)
from vegapunk.watch.investigate import InvestigationError
from vegapunk.watch.rules import Signal
from vegapunk.watch.runner import (
    AGENT_OFF,
    FAILED,
    FOUND_NOTHING,
    WAITING,
    WATCH_OFF,
    Runner,
    capped,
    held,
)

T0 = datetime(2026, 11, 27, 10, 0, tzinfo=UTC)
RESTART = Signal("restart_loop:web", "restart_loop", "web", "Restarted 4 times in 12 min.")
DB_MEM = Signal("high_memory:db", "high_memory", "db", "Memory at 95% of its 512 MiB limit.")
WEB_LINE = EvidenceLine("log", "database is locked", "2026-11-27T09:59:00Z")


class Clock:
    def __init__(self, at: datetime = T0) -> None:
        self.at = at

    def __call__(self) -> datetime:
        return self.at

    def advance(self, **kw) -> datetime:
        self.at += timedelta(**kw)
        return self.at


def draft(subject="web", title="The database is locked", evidence=(WEB_LINE,)):
    return FindingDraft(subject, title, "diagnosis", "fix", tuple(evidence))


class Investigator:
    """Stands in for `investigate`. `answers` is a list of results or exceptions, used in
    order (the last one repeats); `gate` makes every call wait until it is set."""

    def __init__(self, *answers) -> None:
        self.answers = list(answers) or [[]]
        self.calls: list[dict] = []
        self.active = 0
        self.most_active = 0
        self.gate: asyncio.Event | None = None
        self.entered: asyncio.Event | None = None

    async def __call__(self, config, focus, open_findings, subjects):
        self.calls.append(
            {"config": config, "focus": focus, "open": open_findings, "subjects": subjects}
        )
        self.active += 1
        self.most_active = max(self.most_active, self.active)
        try:
            if self.entered is not None:
                self.entered.set()
            await asyncio.sleep(0)
            if self.gate is not None:
                await self.gate.wait()
            answer = self.answers[min(len(self.calls) - 1, len(self.answers) - 1)]
            if isinstance(answer, BaseException):
                raise answer
            return list(answer)
        finally:
            self.active -= 1


class Signals:
    """What the rules see; tests change `now` between ticks."""

    def __init__(self, monkeypatch) -> None:
        self.now: list[Signal] = []
        monkeypatch.setattr(rules, "evaluate", lambda conn, now, interval=15, **kw: list(self.now))


@pytest.fixture
def signals(monkeypatch) -> Signals:
    return Signals(monkeypatch)


def db(settings, fn):
    conn = connect(settings.db_path)
    try:
        return fn(conn)
    finally:
        conn.close()


def rows(settings, sql, args=()):
    return db(settings, lambda c: [dict(r) for r in c.execute(sql, args)])


def check_row(settings) -> dict:
    return rows(settings, "SELECT * FROM check_settings WHERE id = 1")[0]


def set_check(settings, *, enabled=True, hour=2, last_run_at=None, watch=True, minute=0):
    def write(c):
        save_check_settings(c, enabled, hour, watch_enabled=watch, minute=minute)
        c.execute(
            "UPDATE check_settings SET last_run_at = ? WHERE id = 1",
            (last_run_at.isoformat() if last_run_at else None,),
        )

    db(settings, write)


@pytest.fixture
def world(settings, db_path):
    """Two containers, a saved provider, and the daily check switched off."""
    db(settings, lambda c: listing(c, T0, obs("a", "web"), obs("b", "db")))
    save_config(settings)
    set_check(settings, enabled=False)
    return settings


def runner(settings, investigator, clock, **kw) -> Runner:
    # These cases were written for a daily cap of 20 (the default is 100).
    kw.setdefault("options", FixedOptions({"investigations.daily_cap": 20}))
    return Runner(
        settings,
        FakeDocker(),
        CRYPTO_KEY,
        T0,
        clock=clock,
        investigator=investigator,
        start=False,
        **kw,
    )


def run(coro):
    return asyncio.run(coro)


def outcomes(settings):
    return [
        (r["key"], r["trigger"], r["outcome"])
        for r in rows(settings, "SELECT * FROM investigations ORDER BY id")
    ]


def open_findings(settings):
    return db(settings, lambda c: list_findings(c, status="open", query=None))


# ---- signals start investigations, at most once per key
def test_a_firing_rule_investigates_once_and_not_on_the_next_100_ticks(world, signals):
    clock, inv = Clock(), Investigator([])
    signals.now = [RESTART]

    async def go():
        r = runner(world, inv, clock)
        for _ in range(101):
            await r.tick()
            clock.advance(seconds=15)

    run(go())
    assert len(inv.calls) == 1
    call = inv.calls[0]
    assert call["focus"] == RESTART
    assert call["config"].api_key is not None
    assert set(call["subjects"]) == {"web", "db", "host"}
    assert outcomes(world) == [("restart_loop:web", "watch", "nothing")]


def test_a_key_with_an_open_finding_never_starts_a_run(world, signals):
    clock, inv = Clock(), Investigator([draft()])
    signals.now = [RESTART]

    async def go():
        r = runner(world, inv, clock)
        await r.tick()
        clock.advance(hours=7)  # past the cooldown, but the finding is still open
        await r.tick()

    run(go())
    assert len(inv.calls) == 1
    assert [f["key"] for f in open_findings(world)] == ["restart_loop:web"]


def test_two_keys_in_one_tick_run_one_after_another(world, signals):
    clock, inv = Clock(), Investigator([])
    signals.now = [RESTART, DB_MEM]
    run(runner(world, inv, clock).tick())
    assert [c["focus"].key for c in inv.calls] == ["restart_loop:web", "high_memory:db"]
    assert inv.most_active == 1


def test_the_21st_watch_investigation_in_24_hours_is_skipped(world, signals):
    clock, inv = Clock(), Investigator([])
    signals.now = [Signal(f"high_memory:c{i}", "high_memory", f"c{i}", "high") for i in range(21)]

    async def go():
        r = runner(world, inv, clock)
        await r.tick()
        clock.advance(hours=7)  # cooldowns over, but the 20 are still inside 24 hours
        await r.tick()

    run(go())
    assert len(inv.calls) == 20
    assert "high_memory:c20" not in {c["focus"].key for c in inv.calls}


def test_the_cap_counts_only_watch_runs_across_all_keys(world, signals):
    def seed(c):
        for i in range(19):
            record_investigation(c, f"other:{i}", "watch", T0 - timedelta(hours=1), "nothing")
        for _ in range(5):
            record_investigation(c, "scheduled:check", "scheduled", T0, "nothing")

    db(world, seed)
    clock, inv = Clock(), Investigator([])
    signals.now = [RESTART, DB_MEM]
    run(runner(world, inv, clock).tick())
    assert [c["focus"].key for c in inv.calls] == ["restart_loop:web"]


def test_a_failed_investigation_backs_off_30_minutes_and_counts_toward_the_cap(world, signals):
    def seed(c):
        for i in range(18):
            record_investigation(c, f"other:{i}", "watch", T0 - timedelta(hours=1), "nothing")

    db(world, seed)
    clock = Clock()
    inv = Investigator(InvestigationError("provider_error", "The AI provider couldn't answer: 500"))
    signals.now = [RESTART]

    async def go():
        r = runner(world, inv, clock)
        await r.tick()
        clock.advance(minutes=29)
        await r.tick()
        assert len(inv.calls) == 1
        clock.advance(minutes=1)
        await r.tick()  # 30 minutes on: retried, and that is attempt 20
        assert len(inv.calls) == 2
        signals.now = [RESTART, DB_MEM]
        clock.advance(minutes=30)
        await r.tick()  # the cap is reached: neither runs
        return await r.status()

    status = run(go())
    assert len(inv.calls) == 2
    assert [o for o in outcomes(world) if o[0] == "restart_loop:web"] == [
        ("restart_loop:web", "watch", "failed")
    ] * 2
    errors = rows(world, "SELECT error FROM investigations WHERE key = 'restart_loop:web'")
    assert errors[0]["error"] == "The AI provider couldn't answer: 500"
    assert status["last_error"] == "The AI provider couldn't answer: 500"


def test_after_an_answer_the_key_waits_6_hours(world, signals):
    clock, inv = Clock(), Investigator([])
    inv.gate = asyncio.Event()
    signals.now = [RESTART]

    async def go():
        r = runner(world, inv, clock)
        task = asyncio.create_task(r.tick())
        while not inv.calls:
            await asyncio.sleep(0.01)
        # It clears while the agent looks, so the agent's answer never reaches the finding.
        db(world, lambda c: resolve(c, RESTART.key, clock()))
        inv.gate.set()
        await task
        assert open_findings(world) == []
        clock.advance(hours=5, minutes=58)
        await r.tick()  # it returns: the finding reopens, but the key waits, and says till when
        assert len(inv.calls) == 1
        assert [f["diagnosis"] for f in open_findings(world)] == [held(T0 + timedelta(hours=6))]
        clock.advance(minutes=2)  # 6 hours after the first run
        await r.tick()

    run(go())
    assert len(inv.calls) == 2


def test_a_restart_keeps_the_cooldown_and_back_off(world, signals):
    clock = Clock()
    signals.now = [RESTART, DB_MEM]
    inv = Investigator([], InvestigationError("timeout", "The check took too long."))
    run(runner(world, inv, clock).tick())
    assert len(inv.calls) == 2

    clock.advance(minutes=10)
    again = Investigator([])
    run(runner(world, again, clock).tick())  # a new process on the same database
    assert again.calls == []
    clock.advance(minutes=20)
    run(runner(world, again, clock).tick())
    assert [c["focus"].key for c in again.calls] == ["high_memory:db"]  # only the failed one


def test_an_interrupted_run_counts_as_failed_after_a_crash(world, signals):
    """The attempt is recorded before the model is called, so a crash loop cannot call it
    every 15 seconds."""
    clock, inv = Clock(), Investigator([])
    inv.gate = asyncio.Event()  # never set: the "process" dies mid-run
    signals.now = [RESTART]

    async def go():
        r = runner(world, inv, clock)
        task = asyncio.create_task(r.tick())
        while not inv.calls:
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    run(go())
    assert outcomes(world) == [("restart_loop:web", "watch", "failed")]
    clock.advance(minutes=1)
    again = Investigator([])
    run(runner(world, again, clock).tick())
    assert again.calls == []


# ---- what is stored
def test_the_signal_subjects_finding_has_the_rule_key_and_fact_line_first(world, signals):
    clock = Clock()
    other = draft("db", "The database is slow", (EvidenceLine("log", "slow query 9s", None),))
    inv = Investigator([draft(), other])
    signals.now = [RESTART]
    run(runner(world, inv, clock).tick())

    found = {f["key"]: f for f in open_findings(world)}
    assert set(found) == {"restart_loop:web", "scheduled:db"}
    web = db(world, lambda c: get_finding(c, found["restart_loop:web"]["id"]))
    assert web["trigger"] == "watch"
    assert [(e["source"], e["text"]) for e in web["evidence"]] == [
        ("metric", "Restarted 4 times in 12 min."),
        ("log", "database is locked"),
    ]
    dbf = db(world, lambda c: get_finding(c, found["scheduled:db"]["id"]))
    assert [e["source"] for e in dbf["evidence"]] == ["log"]
    assert outcomes(world) == [("restart_loop:web", "watch", "finding")]


def test_the_signal_subject_keeps_its_finding_with_only_the_fact_line(world, signals):
    clock, inv = Clock(), Investigator([draft(evidence=())])
    signals.now = [RESTART]
    run(runner(world, inv, clock).tick())
    (finding,) = open_findings(world)
    full = db(world, lambda c: get_finding(c, finding["id"]))
    assert [e["source"] for e in full["evidence"]] == ["metric"]


def test_drafts_with_no_evidence_left_are_discarded(world, signals):
    clock, inv = Clock(), Investigator([draft("db", evidence=())])
    signals.now = [RESTART]
    run(runner(world, inv, clock).tick())
    assert [(f["key"], f["agent_state"]) for f in open_findings(world)] == [
        ("restart_loop:web", "none")
    ]
    assert outcomes(world) == [("restart_loop:web", "watch", "discarded")]


def test_an_oom_signal_records_its_marker(world, signals):
    oom = Signal("oom_kill:web", "oom_kill", "web", "Killed for running out of memory.", "m1")
    clock, inv = Clock(), Investigator([])
    signals.now = [oom]
    run(runner(world, inv, clock).tick())
    assert rows(world, "SELECT marker FROM investigations") == [{"marker": "m1"}]


def test_open_findings_are_passed_to_the_investigation(world, signals):
    clock, inv = Clock(), Investigator([draft()], [])
    signals.now = [RESTART]

    async def go():
        r = runner(world, inv, clock)
        await r.tick()
        signals.now = [DB_MEM]
        await r.tick()

    run(go())
    # Not its own placeholder finding: that one is what the run is about.
    assert [f["key"] for f in inv.calls[0]["open"]] == []
    assert [f["key"] for f in inv.calls[1]["open"]] == ["restart_loop:web"]


# ---- resolution
OOM = Signal("oom_kill:web", "oom_kill", "web", "Killed for running out of memory.", "m1")


def set_oom(settings, flag):
    def write(c):
        c.execute(
            "UPDATE containers SET oom_killed = ?, exit_marker = 'm1' WHERE id = 'a'", (int(flag),)
        )
        c.commit()

    db(settings, write)


def test_a_second_oom_kill_in_the_cooldown_says_when_the_agent_will_look(world, signals):
    clock, inv = Clock(), Investigator([], [])
    signals.now = [OOM]

    async def go():
        r = runner(world, inv, clock)
        await r.tick()
        assert len(inv.calls) == 1
        db(world, lambda c: findings_module.resolve(c, "oom_kill:web", clock()))
        clock.advance(minutes=30)
        signals.now = [replace(OOM, marker="m2")]  # killed again: a new finding
        await r.tick()
        assert len(inv.calls) == 1  # held by the cooldown
        [f] = open_findings(world)
        assert f["agent_state"] == "waiting"
        assert f["diagnosis"] == (
            "The agent will look into this after 4:00 PM UTC on 27 Nov 2026, when the wait "
            "after its last look at the same problem ends."
        )
        clock.advance(hours=6)
        await r.tick()
        assert len(inv.calls) == 2

    run(go())


def test_an_oom_finding_stays_open_while_the_container_is_still_oom_killed(world, signals):
    set_oom(world, True)
    clock, inv = Clock(), Investigator([draft()])
    signals.now = [OOM]

    async def go():
        r = runner(world, inv, clock)
        await r.tick()
        signals.now = []  # the marker is used: the rule stops firing
        for _ in range(8):  # two hours, the container still dead
            clock.advance(minutes=15)
            await r.tick()
        assert [f["key"] for f in open_findings(world)] == ["oom_kill:web"]
        set_oom(world, False)  # restarted
        clock.advance(seconds=15)
        await r.tick()
        clock.advance(minutes=29)
        await r.tick()
        assert len(open_findings(world)) == 1
        clock.advance(minutes=1)
        await r.tick()

    run(go())
    assert open_findings(world) == []
    assert len(inv.calls) == 1


def test_a_signal_absent_for_30_minutes_of_ticks_resolves_its_finding(world, signals):
    clock, inv = Clock(), Investigator([draft()])
    signals.now = [RESTART]

    async def go():
        r = runner(world, inv, clock)
        await r.tick()
        signals.now = []
        clock.advance(seconds=15)
        await r.tick()  # the first tick that sees it gone
        clock.advance(minutes=10)
        await r.tick()
        assert len(open_findings(world)) == 1  # 10 minutes is not enough
        clock.advance(minutes=19, seconds=45)
        await r.tick()
        assert len(open_findings(world)) == 1  # 29 min 45 s of observed absence
        clock.advance(seconds=15)
        await r.tick()

    run(go())
    assert open_findings(world) == []
    assert rows(world, "SELECT status FROM findings") == [{"status": "resolved"}]


def test_a_long_batch_of_investigations_does_not_count_as_absence(world, signals):
    """Ticks stop while a batch runs; a signal still firing when the batch began must not
    be resolved just because the next tick comes 50 minutes later."""
    clock = Clock()
    signals.now = [RESTART]
    inv = Investigator([draft()])

    async def go():
        r = runner(world, inv, clock)
        await r.tick()  # restart_loop:web now has an open finding
        signals.now = [RESTART, DB_MEM]
        clock.advance(seconds=15)

        async def slow(config, focus, open_findings, subjects):
            clock.advance(minutes=50)  # one long investigation
            return []

        r._investigator = slow
        await r.tick()  # web still fires; the db run takes 50 min
        signals.now = []
        clock.advance(seconds=15)
        await r.tick()  # 50 min since web last fired, but the first tick that sees it gone
        assert len(open_findings(world)) == 2  # web's and db's
        clock.advance(minutes=30)
        await r.tick()

    run(go())
    assert open_findings(world) == []


def test_a_signal_gone_after_an_earlier_run_in_the_tick_is_skipped(world, signals):
    clock = Clock()
    signals.now = [RESTART, DB_MEM]
    calls = []

    async def first_run_clears_db(config, focus, open_findings, subjects):
        calls.append(focus.key)
        signals.now = [RESTART]  # the db's memory came down while web was looked at
        return []

    run(runner(world, first_run_clears_db, clock).tick())
    assert calls == ["restart_loop:web"]
    assert outcomes(world) == [("restart_loop:web", "watch", "nothing")]


def test_a_signal_that_keeps_firing_keeps_its_finding_open(world, signals):
    clock, inv = Clock(), Investigator([draft()])
    signals.now = [RESTART]

    async def go():
        r = runner(world, inv, clock)
        for _ in range(5):
            await r.tick()
            clock.advance(minutes=20)

    run(go())
    assert len(open_findings(world)) == 1


def test_a_restart_neither_resolves_at_once_nor_forgets_open_findings(world, signals):
    clock, inv = Clock(), Investigator([draft()])
    signals.now = [RESTART]
    run(runner(world, inv, clock).tick())

    signals.now = []
    clock.advance(hours=2)
    r = runner(world, Investigator([]), clock)
    run(r.tick())  # first tick of a new process: the clock starts now
    assert len(open_findings(world)) == 1
    clock.advance(minutes=30)
    run(r.tick())
    assert open_findings(world) == []


def test_scheduled_findings_are_never_resolved_by_the_runner(world, signals):
    clock = Clock()
    set_check(world, enabled=True, last_run_at=T0 - timedelta(hours=30))
    inv = Investigator([draft()])

    async def go():
        r = runner(world, inv, clock)
        await r.tick()
        clock.advance(hours=3)
        await r.tick()

    run(go())
    assert [f["key"] for f in open_findings(world)] == ["scheduled:web"]


def test_a_reviewed_findings_key_stays_quiet_until_the_cooldown_ends(world, signals):
    clock, inv = Clock(), Investigator([draft()], [])
    signals.now = [RESTART]

    async def go():
        r = runner(world, inv, clock)
        await r.tick()
        (finding,) = open_findings(world)
        db(world, lambda c: review(c, finding["id"], clock()))
        for _ in range(12):  # firing all along, past 24 hours
            clock.advance(hours=2, minutes=1)
            await r.tick()
            assert open_findings(world) == []  # no new finding while it is quiet
        assert len(inv.calls) == 1
        signals.now = []  # it clears once ...
        clock.advance(minutes=1)
        await r.tick()
        clock.advance(minutes=30)
        await r.tick()
        signals.now = [RESTART]  # ... and returns
        clock.advance(minutes=1)
        await r.tick()

    run(go())
    assert len(inv.calls) == 2


def test_a_reviewed_key_that_clears_and_returns_within_24_hours_stays_quiet(world, signals):
    clock, inv = Clock(), Investigator([draft()], [])
    signals.now = [RESTART]

    async def go():
        r = runner(world, inv, clock)
        await r.tick()
        (finding,) = open_findings(world)
        db(world, lambda c: review(c, finding["id"], clock()))
        signals.now = []
        clock.advance(hours=1)
        await r.tick()
        signals.now = [RESTART]
        clock.advance(hours=6)  # past the 6 h cooldown, inside the 24 h after review
        await r.tick()
        assert open_findings(world) == []

    run(go())
    assert len(inv.calls) == 1


def test_the_daily_check_does_not_bring_back_a_finding_reviewed_within_24_hours(world, signals):
    set_check(world, enabled=True, last_run_at=T0 - timedelta(hours=30))
    clock, inv = Clock(), Investigator([draft()])

    async def go():
        r = runner(world, inv, clock)
        await r.tick()
        (finding,) = open_findings(world)
        db(world, lambda c: review(c, finding["id"], clock()))
        clock.advance(hours=1)
        assert await r.run_check_now() is True
        await r._check_task
        assert open_findings(world) == []
        clock.advance(hours=24)
        assert await r.run_check_now() is True
        await r._check_task

    run(go())
    assert [f["key"] for f in open_findings(world)] == ["scheduled:web"]
    assert [o[2] for o in outcomes(world)] == ["finding", "nothing", "finding"]


def test_a_signal_run_does_not_bring_back_a_reviewed_scheduled_finding(world, signals):
    set_check(world, enabled=True, last_run_at=T0 - timedelta(hours=30))
    clock, inv = Clock(), Investigator([draft(subject="db")], [draft(subject="db")])

    async def go():
        r = runner(world, inv, clock)
        await r.tick()
        (finding,) = open_findings(world)
        db(world, lambda c: review(c, finding["id"], clock()))
        clock.advance(hours=1)
        signals.now = [RESTART]  # its run also reports db, under its scheduled key
        await r.tick()

    run(go())
    assert [f["key"] for f in open_findings(world)] == ["restart_loop:web"]
    assert outcomes(world)[-1] == ("restart_loop:web", "watch", "nothing")


# ---- the daily check
def test_on_a_fresh_install_the_first_tick_records_the_time_and_runs_nothing(world, signals):
    set_check(world, enabled=True, hour=10)
    clock, inv = Clock(T0 + timedelta(minutes=5)), Investigator([])
    run(runner(world, inv, clock).tick())
    assert inv.calls == []
    assert datetime.fromisoformat(check_row(world)["last_run_at"]) == clock()


def test_the_daily_check_can_start_on_the_half_hour(world, signals):
    set_check(world, hour=2, minute=30, last_run_at=T0 - timedelta(hours=10))
    clock, inv = Clock(T0.replace(hour=2, minute=0, second=5)), Investigator([])

    async def go():
        r = runner(world, inv, clock)
        await r.tick()
        assert inv.calls == []  # 02:00 is not its time
        clock.at = T0.replace(hour=2, minute=29, second=55)
        await r.tick()
        assert inv.calls == []
        clock.at = T0.replace(hour=2, minute=30, second=5)
        await r.tick()
        assert len(inv.calls) == 1

    run(go())


def test_the_daily_check_runs_at_the_first_tick_at_or_after_the_hour_once_a_day(world, signals):
    set_check(world, enabled=True, hour=2, last_run_at=T0 - timedelta(hours=10))  # 00:00
    clock, inv = Clock(T0.replace(hour=1, minute=59, second=50)), Investigator([])

    async def go():
        r = runner(world, inv, clock)
        await r.tick()
        assert inv.calls == []
        clock.at = T0.replace(hour=2, minute=0, second=5)
        await r.tick()
        assert len(inv.calls) == 1 and inv.calls[0]["focus"] is None
        for _ in range(10):
            clock.advance(minutes=15)
            await r.tick()
        assert len(inv.calls) == 1
        clock.at = T0.replace(hour=2, minute=0, second=10) + timedelta(days=1)
        await r.tick()

    run(go())
    assert len(inv.calls) == 2
    assert outcomes(world) == [("scheduled:check", "scheduled", "nothing")] * 2


def test_the_daily_check_stores_scheduled_findings_without_a_fact_line(world, signals):
    set_check(world, enabled=True, last_run_at=T0 - timedelta(hours=30))
    clock, inv = Clock(), Investigator([draft()])
    run(runner(world, inv, clock).tick())
    (finding,) = open_findings(world)
    full = db(world, lambda c: get_finding(c, finding["id"]))
    assert (full["key"], full["trigger"]) == ("scheduled:web", "scheduled")
    assert [e["source"] for e in full["evidence"]] == ["log"]


@pytest.mark.parametrize("age_hours,runs", [(25, 1), (5, 0)])
def test_a_server_started_after_the_hour_catches_up_only_after_24_hours(
    world, signals, age_hours, runs
):
    start = T0.replace(hour=5)  # 3 hours after the 02:00 check
    set_check(world, enabled=True, hour=2, last_run_at=start - timedelta(hours=age_hours))
    clock, inv = Clock(start), Investigator([])

    async def go():
        r = runner(world, inv, clock)
        await r.tick()
        clock.advance(minutes=15)
        await r.tick()

    run(go())
    assert len(inv.calls) == runs


def test_last_run_at_is_written_when_the_check_starts(world, signals):
    set_check(world, enabled=True, last_run_at=T0 - timedelta(hours=30))
    clock, inv = Clock(), Investigator([])
    inv.gate = asyncio.Event()
    seen = {}

    async def go():
        r = runner(world, inv, clock)
        task = asyncio.create_task(r.tick())
        while not inv.calls:
            await asyncio.sleep(0.01)
        seen["at"] = check_row(world)["last_run_at"]
        await r.stop()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    run(go())
    assert datetime.fromisoformat(seen["at"]) == T0


def test_an_interrupted_daily_check_leaves_an_error(world, signals):
    set_check(world, enabled=True, last_run_at=T0 - timedelta(hours=30))
    clock, inv = Clock(), Investigator([])
    inv.gate = asyncio.Event()

    async def go():
        r = Runner(world, FakeDocker(), CRYPTO_KEY, T0, clock=clock, investigator=inv, start=True)
        r.start()
        while not inv.calls:
            await asyncio.sleep(0.01)
        await r.stop()
        return await r.status()

    status = run(go())
    assert check_row(world)["last_error"] == "The check was interrupted."
    assert status["last_error"] == "The check was interrupted."


def test_a_check_run_now_during_a_tick_is_not_run_again_by_that_tick(world, signals, monkeypatch):
    clock, inv = Clock(), Investigator([draft()], [])
    signals.now = [RESTART]
    run(runner(world, inv, clock).tick())  # an open finding to resolve later
    entered, release = threading.Event(), threading.Event()
    real = findings_module.resolve

    def slow_resolve(conn, key, now):
        entered.set()
        release.wait(5)
        real(conn, key, now)

    monkeypatch.setattr(findings_module, "resolve", slow_resolve)

    async def go():
        r = runner(world, inv, clock)
        signals.now = []
        await r.tick()  # absence starts
        set_check(world, enabled=True, last_run_at=T0 - timedelta(hours=30))  # now due
        clock.advance(minutes=30)
        task = asyncio.create_task(r.tick())  # resolves, so it waits in its first hops
        while not entered.is_set():
            await asyncio.sleep(0.01)
        assert await r.run_check_now() is True
        while (await r.status())["running"]:
            await asyncio.sleep(0.01)
        release.set()
        await task

    run(go())
    assert [o for o in outcomes(world) if o[0] == "scheduled:check"] == [
        ("scheduled:check", "scheduled", "nothing")
    ]


def test_a_failed_daily_check_stores_its_error_until_the_next_success(world, signals):
    set_check(world, enabled=True, last_run_at=T0 - timedelta(hours=30))
    clock = Clock()
    inv = Investigator(InvestigationError("timeout", "The check took too long."), [])

    async def go():
        r = runner(world, inv, clock)
        await r.tick()
        assert check_row(world)["last_error"] == "The check took too long."
        assert (await r.status())["last_error"] == "The check took too long."
        clock.advance(days=1)
        await r.tick()
        return await r.status()

    status = run(go())
    assert check_row(world)["last_error"] is None and status["last_error"] is None
    assert len(inv.calls) == 2


def test_disabled_checks_do_not_run_but_rules_still_do(world, signals):
    set_check(world, enabled=False, last_run_at=T0 - timedelta(hours=30))
    clock, inv = Clock(), Investigator([])
    signals.now = [RESTART]
    run(runner(world, inv, clock).tick())
    assert [c["focus"] for c in inv.calls] == [RESTART]


def set_watch(settings, on: bool) -> None:
    db(
        settings,
        lambda c: c.execute("UPDATE check_settings SET watch_enabled = ? WHERE id = 1", (int(on),)),
    )


def test_with_the_watch_off_a_firing_signal_starts_nothing_until_it_is_on(world, signals):
    set_watch(world, False)
    clock, inv = Clock(), Investigator([])
    db(
        world,
        lambda c: findings_module.upsert_finding(
            c, draft(subject="db"), key=DB_MEM.key, trigger="watch", now=T0 - timedelta(hours=1)
        ),
    )
    signals.now = [RESTART]

    async def go():
        r = runner(world, inv, clock)
        for _ in range(130):  # 32.5 minutes of ticks
            await r.tick()
            clock.advance(seconds=15)
        assert inv.calls == []
        # Its rule stopped firing, so the open finding resolved though the watch is off.
        assert [(f["key"], f["agent_state"], f["diagnosis"]) for f in open_findings(world)] == [
            (RESTART.key, "off", WATCH_OFF)
        ]
        set_watch(world, True)  # read fresh on the next tick
        for _ in range(100):
            await r.tick()
            clock.advance(seconds=15)

    run(go())
    assert [c["focus"] for c in inv.calls] == [RESTART]  # once, then the cooldown holds
    assert rows(world, "SELECT key, status, agent_state FROM findings ORDER BY id") == [
        {"key": DB_MEM.key, "status": "resolved", "agent_state": "done"},
        {"key": RESTART.key, "status": "open", "agent_state": "none"},
    ]


def test_with_the_watch_off_the_daily_check_still_runs(world, signals):
    set_check(world, enabled=True, last_run_at=T0 - timedelta(hours=30), watch=False)
    clock, inv = Clock(), Investigator([])
    signals.now = [RESTART]
    run(runner(world, inv, clock).tick())
    assert [c["focus"] for c in inv.calls] == [None]


def test_reading_the_watch_switch_adds_no_database_hop(world, signals, monkeypatch):
    opened = []
    real = Runner._with_db
    monkeypatch.setattr(Runner, "_with_db", lambda self, fn: opened.append(1) or real(self, fn))
    clock = Clock()
    run(runner(world, Investigator([]), clock).tick())  # nothing firing
    quiet = len(opened)
    opened.clear()
    set_watch(world, False)
    signals.now = [RESTART]
    run(runner(world, Investigator([]), clock).tick())
    assert len(opened) == quiet


# ---- the provider
def test_no_provider_means_skipped_off_and_nothing_called(settings, db_path, signals):
    db(settings, lambda c: listing(c, T0, obs("a", "web")))
    set_check(settings, enabled=True, last_run_at=T0 - timedelta(hours=30))
    clock, inv = Clock(), Investigator([])
    signals.now = [RESTART]

    async def go():
        r = runner(settings, inv, clock)
        await r.tick()
        return await r.status()

    status = run(go())
    assert inv.calls == [] and status["skipped"] == "off" and status["running"] is False
    assert outcomes(settings) == []


def test_a_switched_off_agent_is_skipped_like_no_provider_and_resumes_when_on(world, signals):
    save_config(world, active=False)
    clock, inv = Clock(), Investigator([])
    signals.now = [RESTART]

    async def go():
        r = runner(world, inv, clock)
        await r.tick()
        off = await r.status()
        assert inv.calls == [] and off["skipped"] == "off"
        save_config(world, active=True)
        await r.tick()
        return await r.status()

    status = run(go())
    assert len(inv.calls) == 1 and status["skipped"] is None


def test_a_key_rejected_during_a_run_is_marked_and_skips_until_a_key_is_saved(world, signals):
    clock = Clock()
    inv = Investigator(InvestigationError("key_rejected", "Your AI provider rejected the API key."))
    signals.now = [RESTART, DB_MEM]

    async def go():
        r = runner(world, inv, clock)
        await r.tick()
        assert len(inv.calls) == 1  # the second key is not tried with a rejected key
        loaded = db(world, lambda c: store.load_ai(c, CRYPTO_KEY))
        assert loaded.key_rejected_at is not None
        assert (await r.status())["skipped"] == "key_rejected"
        clock.advance(hours=7)
        await r.tick()
        assert len(inv.calls) == 1
        save_config(world, api_key="sk-a-new-key-0987654321")
        inv.answers = [[]]
        clock.advance(minutes=1)
        await r.tick()
        return await r.status()

    status = run(go())
    assert status["skipped"] is None
    assert len(inv.calls) == 3


def test_an_unsupported_provider_is_skipped_until_its_settings_change(world, signals):
    clock = Clock()
    inv = Investigator(InvestigationError("unsupported", "No structured answers."))
    signals.now = [RESTART]

    async def go():
        r = runner(world, inv, clock)
        await r.tick()
        clock.advance(hours=7)
        await r.tick()
        status = await r.status()
        assert len(inv.calls) == 1
        assert status["skipped"] == "unsupported" and status["last_error"]
        save_config(world, model="another-model", now=T0 + timedelta(hours=8))
        inv.answers = [[]]
        await r.tick()
        return await r.status()

    status = run(go())
    assert len(inv.calls) == 2 and status["skipped"] is None


def test_a_watch_error_is_cleared_by_the_next_success(world, signals):
    clock = Clock()
    inv = Investigator(InvestigationError("provider_error", "down"), [])
    signals.now = [RESTART]

    async def go():
        r = runner(world, inv, clock)
        await r.tick()
        assert (await r.status())["last_error"] == "down"
        clock.advance(minutes=30)
        await r.tick()
        return await r.status()

    assert run(go())["last_error"] is None


def test_an_unexpected_investigator_error_is_a_failed_attempt(world, signals, caplog):
    clock, inv = Clock(), Investigator(RuntimeError("boom: a line from the container logs"))
    signals.now = [RESTART]
    with caplog.at_level(logging.ERROR):
        run(runner(world, inv, clock).tick())
    assert outcomes(world) == [("restart_loop:web", "watch", "failed")]
    assert rows(world, "SELECT error FROM investigations")[0]["error"] == (
        "The check hit a problem."
    )
    # Logged by type only: an exception's text or traceback may hold container log text.
    (record,) = [r for r in caplog.records if r.name == "vegapunk.watch.runner"]
    assert "RuntimeError" in record.getMessage() and record.exc_info is None
    assert "container logs" not in caplog.text


# ---- run now, concurrency, stopping
def test_run_check_now_runs_regardless_of_the_hour_and_refuses_while_busy(world, signals):
    set_check(world, enabled=True, hour=2, last_run_at=T0 - timedelta(hours=1))
    clock, inv = Clock(), Investigator([draft()])
    inv.gate = asyncio.Event()

    async def go():
        r = runner(world, inv, clock)
        assert await r.run_check_now() is True
        while not inv.calls:
            await asyncio.sleep(0.01)
        assert (await r.status())["running"] is True
        assert await r.run_check_now() is False
        signals.now = [RESTART]
        await r.tick()  # an investigation is running: the tick does not start another
        assert len(inv.calls) == 1
        inv.gate.set()
        while (await r.status())["running"]:
            await asyncio.sleep(0.01)
        await r.stop()

    run(go())
    assert datetime.fromisoformat(check_row(world)["last_run_at"]) == T0
    assert outcomes(world) == [("scheduled:check", "scheduled", "finding")]
    # The rule's finding was made at once, though the busy tick started no run for it.
    assert {f["key"]: f["agent_state"] for f in open_findings(world)} == {
        "scheduled:web": "done",
        "restart_loop:web": "waiting",
    }


def test_run_check_now_during_a_watch_run_returns_false(world, signals):
    clock, inv = Clock(), Investigator([])
    inv.gate = asyncio.Event()
    signals.now = [RESTART]

    async def go():
        r = runner(world, inv, clock)
        task = asyncio.create_task(r.tick())
        while not inv.calls:
            await asyncio.sleep(0.01)
        refused = await r.run_check_now()
        inv.gate.set()
        await task
        return refused

    assert run(go()) is False


def test_run_check_now_without_a_provider_returns_false(settings, db_path, signals):
    inv = Investigator([])
    assert run(runner(settings, inv, Clock()).run_check_now()) is False
    assert inv.calls == []


def test_stop_during_an_investigation_ends_it_and_writes_no_half_finding(world, signals):
    clock, inv = Clock(), Investigator([draft()])
    inv.gate = asyncio.Event()
    signals.now = [RESTART]

    async def go():
        r = Runner(world, FakeDocker(), CRYPTO_KEY, T0, clock=clock, investigator=inv, start=True)
        r.start()
        while not inv.calls:
            await asyncio.sleep(0.01)
        await asyncio.wait_for(r.stop(), 5)
        await r.stop()  # twice is fine
        inv.gate.set()
        await asyncio.sleep(0.05)

    run(go())
    # Only the rule's own finding, still waiting: nothing half-written by the run.
    assert rows(world, "SELECT key, agent_state, diagnosis FROM findings") == [
        {"key": RESTART.key, "agent_state": "waiting", "diagnosis": WAITING}
    ]
    assert outcomes(world) == [("restart_loop:web", "watch", "failed")]


def test_a_crash_inside_tick_is_logged_and_the_loop_continues(world, signals, caplog):
    fast = FixedOptions({"capture.interval": timedelta(0)})  # below the page's lowest
    calls = []

    async def go():
        r = Runner(
            world,
            FakeDocker(),
            CRYPTO_KEY,
            T0,
            investigator=Investigator([]),
            start=True,
            options=fast,
        )

        async def tick():
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("tick exploded")

        r.tick = tick
        r.start()
        while len(calls) < 3:
            await asyncio.sleep(0.01)
        await r.stop()

    with caplog.at_level(logging.ERROR):
        run(asyncio.wait_for(go(), 5))
    assert len(calls) >= 3
    assert "tick exploded" in caplog.text


def old_scratch_dirs(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    made = {}
    for name, age in [
        ("vegapunk-check-old", 11 * 60),
        ("vegapunk-check-new", 5 * 60),
        ("other-old", 11 * 60),
    ]:
        d = tmp_path / name
        d.mkdir()
        (d / "logpose.db").write_text("redacted log lines")
        stamp = time.time() - age
        os.utime(d, (stamp, stamp))
        made[name] = d
    return made


def test_start_sweeps_old_check_scratch_directories(world, tmp_path, monkeypatch):
    made = old_scratch_dirs(tmp_path, monkeypatch)

    async def go():
        r = Runner(world, FakeDocker(), CRYPTO_KEY, T0, investigator=Investigator([]))
        r.start()
        await r.stop()

    run(go())
    assert not made["vegapunk-check-old"].exists()
    assert made["vegapunk-check-new"].exists() and made["other-old"].exists()


def test_sweep_temp_works_without_starting(world, tmp_path, monkeypatch):
    made = old_scratch_dirs(tmp_path, monkeypatch)
    runner(world, Investigator([]), Clock()).sweep_temp()
    assert not made["vegapunk-check-old"].exists()
    assert made["vegapunk-check-new"].exists() and made["other-old"].exists()


def test_start_does_nothing_when_built_with_start_false(world):
    async def go():
        r = runner(world, Investigator([]), Clock())
        r.start()
        await asyncio.sleep(0.05)
        await r.stop()
        return r

    run(go())
    assert outcomes(world) == []


# ---- through the real investigation, against a fake OpenAI server
T1 = "2026-11-27T09:59:01.000000000Z"


def logs_call(name):
    return {
        "tool_calls": [
            {"id": "call_1", "name": "container_logs", "arguments": {"name": name, "lines": 50}}
        ]
    }


NOTES = {"text": ["The logs say the database is locked."]}


def answer(*findings):
    """The end of a check: its notes in plain text, then its report in the fixed shape."""
    return [NOTES, {"text": [json.dumps({"findings": list(findings)})]}]


def reported(subject, lines):
    return {
        "subject": subject,
        "title": "The database is locked",
        "diagnosis": "It keeps crashing.",
        "log_lines": lines,
        "suggested_fix": "Check the volume.",
    }


def test_a_signal_run_through_the_real_investigation_stores_verified_evidence(world, signals):
    fake = FakeOpenAI(
        script=[logs_call("web"), *answer(reported("web", ["database is locked", "made up line"]))]
    )
    docker = FakeDocker({"a": [f"{T1} database is locked"]})
    signals.now = [RESTART]
    with serve(create_app(fake)) as url:
        save_config(world, base_url=f"{url}/v1")
        r = Runner(world, docker, CRYPTO_KEY, T0, clock=Clock(), start=False)
        run(r.tick())
    (finding,) = open_findings(world)
    full = db(world, lambda c: get_finding(c, finding["id"]))
    assert full["key"] == "restart_loop:web"
    assert [(e["source"], e["text"]) for e in full["evidence"]] == [
        ("metric", "Restarted 4 times in 12 min."),
        ("log", "database is locked"),
    ]
    assert outcomes(world) == [("restart_loop:web", "watch", "finding")]


def test_a_key_rejected_by_the_real_provider_is_marked(world, signals):
    fake = FakeOpenAI(script=[*answer()], required_key="sk-some-other-key-999")
    signals.now = [RESTART]
    with serve(create_app(fake)) as url:
        save_config(world, base_url=f"{url}/v1")
        r = Runner(world, FakeDocker(), CRYPTO_KEY, T0, clock=Clock(), start=False)
        run(r.tick())
        status = run(r.status())
    assert status["skipped"] == "key_rejected"
    assert db(world, lambda c: store.load_ai(c, CRYPTO_KEY)).key_rejected_at is not None
    error = rows(world, "SELECT error FROM investigations")[0]["error"]
    assert "sk-" not in error


# ---- the app
def test_the_app_has_no_runner_without_capture(settings):
    app = create_vegapunk(settings)
    with TestClient(app):
        assert app.state.runner is None


def test_the_app_starts_and_stops_the_runner_with_capture(tmp_path):
    settings = Settings(
        data_dir=tmp_path / "data",
        static_dir=None,
        secure_cookies=False,
        capture=True,
    )
    app = create_vegapunk(settings, collectors=[], docker=FakeDocker())
    with TestClient(app):
        runner_ = app.state.runner
        assert isinstance(runner_, Runner)
        assert runner_.loop_running
    assert not runner_.loop_running


# ---- fixes
def fixed(subject, kind="container"):
    d = draft(subject)
    return replace(d, fix=FixDraft(kind, "Restart it.", "Restart it and check it is up."))


def fix_rows(settings):
    return rows(settings, "SELECT * FROM fixes ORDER BY id")


def test_a_finding_with_a_fix_stores_it(world, signals):
    clock, inv = Clock(), Investigator([fixed("web")])
    signals.now = [RESTART]
    r = runner(world, inv, clock)
    run(r.tick())
    (fix,) = fix_rows(world)
    (finding,) = open_findings(world)
    assert (fix["finding_id"], fix["kind"], fix["status"]) == (
        finding["id"],
        "container",
        "proposed",
    )
    assert (fix["target_id"], fix["target_name"]) == ("a", "web")
    # the same open finding again does not add another
    clock.advance(hours=7)
    run(r.tick())
    assert len(fix_rows(world)) == 1


def test_a_host_fix_targets_the_host(world, signals):
    clock = Clock()
    inv = Investigator([fixed("host", "host")])
    signals.now = [Signal("disk_filling:host", "disk_filling", "host", "Storage at 93%.")]
    run(runner(world, inv, clock).tick())
    (fix,) = fix_rows(world)
    assert (fix["kind"], fix["target_id"], fix["target_name"]) == ("host", None, "Host")


@pytest.mark.parametrize("subject", ["host", "web", "ghost"])
def test_a_docker_fix_targets_docker_itself(world, signals, subject):
    clock = Clock()
    inv = Investigator([fixed(subject, "docker")])
    signals.now = [Signal(f"disk_filling:{subject}", "disk_filling", subject, "Storage at 93%.")]
    run(runner(world, inv, clock).tick())
    (fix,) = fix_rows(world)
    assert (fix["kind"], fix["target_id"], fix["target_name"]) == ("docker", None, "Docker")


def test_a_container_fix_for_a_missing_container_is_skipped(world, signals):
    clock = Clock()
    inv = Investigator([fixed("ghost")])
    signals.now = [RESTART]
    run(runner(world, inv, clock).tick())
    assert fix_rows(world) == []


def test_a_fix_that_cannot_be_stored_keeps_the_finding_and_finishes_the_run(
    world, signals, monkeypatch
):
    def boom(*a, **k):
        raise RuntimeError("secret container text")

    monkeypatch.setattr("vegapunk.watch.runner.fixes.propose", boom)
    clock, inv = Clock(), Investigator([fixed("web")])
    signals.now = [RESTART]
    run(runner(world, inv, clock).tick())
    assert len(open_findings(world)) == 1
    assert fix_rows(world) == []
    assert outcomes(world) == [("restart_loop:web", "watch", "finding")]


def test_a_rejected_fix_is_not_proposed_again_by_a_new_investigation(world, signals):
    from tests.agent_helpers import FakeProvider, Turn, agent_factory
    from vegapunk.fixes import store as fixes_store

    clock, inv = Clock(), Investigator([fixed("web")])
    asked = FakeProvider(
        [
            Turn.text("A restart should help."),
            Turn.text(json.dumps({"fix": {"kind": "container", "summary": "S.", "prompt": "P."}})),
        ]
    )
    r = runner(world, inv, clock, make_agent=agent_factory(asked))

    async def check():
        assert await r.run_check_now() is True
        await r._check_task

    run(check())
    (fix,) = fix_rows(world)
    db(world, lambda c: fixes_store.decide(c, fix["id"], "rejected", T0))
    # the daily check finds the same open finding and drafts a fix for it again
    clock.advance(hours=1)
    run(check())
    assert len(inv.calls) == 2 and len(open_findings(world)) == 1
    assert [f["status"] for f in fix_rows(world)] == ["rejected"]

    # another fix comes only when the administrator asks for one
    async def ask():
        assert await r.propose_fix_now(fix["finding_id"]) is True
        await asyncio.wait([r._propose_task])

    run(ask())
    assert [(f["status"], f["summary"]) for f in fix_rows(world)] == [
        ("rejected", "Restart it."),
        ("proposed", "S."),
    ]


# ---- a rule's finding comes first, then the agent fills it in
def test_the_placeholder_texts_are_exact():
    assert WAITING == "The agent will look into this shortly."
    assert AGENT_OFF == (
        "The agent is off or has no AI provider, so nothing has looked into this yet."
    )
    assert WATCH_OFF == (
        "Investigations are switched off in Settings, so nothing has looked into this yet."
    )
    assert FOUND_NOTHING == "The agent looked into this and found no cause."
    assert FAILED == "The agent couldn't look into this: "
    assert capped(20) == (
        "The agent will look into this when the daily limit of 20 investigations allows."
    )


def full(settings, finding_id):
    return db(settings, lambda c: get_finding(c, finding_id))


def test_with_no_provider_a_rule_still_creates_its_finding_and_calls_nothing(
    settings, db_path, signals
):
    db(settings, lambda c: listing(c, T0, obs("a", "web")))
    clock, inv = Clock(), Investigator([draft()])
    signals.now = [RESTART]

    async def go():
        r = runner(settings, inv, clock)
        for _ in range(40):  # ten minutes of ticks
            await r.tick()
            clock.advance(seconds=15)

    run(go())
    assert inv.calls == [] and outcomes(settings) == []
    (finding,) = open_findings(settings)
    f = full(settings, finding["id"])
    assert (f["key"], f["subject"], f["title"], f["trigger"]) == (
        "restart_loop:web",
        "web",
        "web keeps restarting",
        "watch",
    )
    assert (f["agent_state"], f["diagnosis"], f["suggested_fix"]) == ("off", AGENT_OFF, "")
    assert [(e["source"], e["text"]) for e in f["evidence"]] == [
        ("metric", "Restarted 4 times in 12 min.")
    ]


def test_the_placeholder_is_not_rewritten_on_every_tick(settings, db_path, signals):
    db(settings, lambda c: listing(c, T0, obs("a", "web")))
    clock = Clock()
    signals.now = [RESTART]

    async def go():
        r = runner(settings, Investigator([]), clock)
        for _ in range(10):
            await r.tick()
            clock.advance(seconds=15)

    run(go())
    (finding,) = open_findings(settings)
    assert finding["last_seen_at"] == finding["first_seen_at"]


def test_a_host_signal_gets_the_host_title(settings, db_path, signals):
    signals.now = [Signal("high_memory:host", "high_memory", "host", "Memory at 95% for 10 min.")]
    run(runner(settings, Investigator([]), Clock()).tick())
    assert [f["title"] for f in open_findings(settings)] == ["Host memory has been high"]


def test_the_investigation_replaces_the_placeholder_and_keeps_the_fact_first(world, signals):
    clock, inv = Clock(), Investigator([draft()])
    inv.gate = asyncio.Event()
    signals.now = [RESTART]

    async def go():
        r = runner(world, inv, clock)
        task = asyncio.create_task(r.tick())
        while not inv.calls:
            await asyncio.sleep(0.01)
        (waiting,) = open_findings(world)  # there while the agent looks
        assert (waiting["agent_state"], waiting["diagnosis"]) == ("waiting", WAITING)
        inv.gate.set()
        await task
        return waiting["id"]

    first_id = run(go())
    (finding,) = open_findings(world)
    assert finding["id"] == first_id
    f = full(world, finding["id"])
    assert (f["title"], f["diagnosis"], f["suggested_fix"], f["agent_state"]) == (
        "The database is locked",
        "diagnosis",
        "fix",
        "done",
    )
    assert [(e["source"], e["text"]) for e in f["evidence"]] == [
        ("metric", "Restarted 4 times in 12 min."),
        ("log", "database is locked"),
    ]


def test_when_the_agent_finds_nothing_the_finding_stays_open_and_is_not_looked_at_again(
    world, signals
):
    clock, inv = Clock(), Investigator([])
    signals.now = [RESTART]

    async def go():
        r = runner(world, inv, clock)
        for _ in range(4 * 24):  # a day of ticks, 15 minutes apart: well past the cooldown
            await r.tick()
            clock.advance(minutes=15)

    run(go())
    assert len(inv.calls) == 1
    (finding,) = open_findings(world)
    assert (finding["agent_state"], finding["diagnosis"]) == ("none", FOUND_NOTHING)
    assert finding["title"] == "web keeps restarting"


def test_a_failed_investigation_says_why_and_is_tried_again_after_the_back_off(world, signals):
    clock = Clock()
    inv = Investigator(InvestigationError("timeout", "The check took too long."), [draft()])
    signals.now = [RESTART]

    async def go():
        r = runner(world, inv, clock)
        await r.tick()
        (finding,) = open_findings(world)
        assert (finding["agent_state"], finding["diagnosis"]) == (
            "failed",
            "The agent couldn't look into this: The check took too long.",
        )
        clock.advance(minutes=15)
        await r.tick()  # the failure text stays while it backs off
        assert open_findings(world)[0]["diagnosis"] == FAILED + "The check took too long."
        clock.advance(minutes=15)
        await r.tick()

    run(go())
    assert len(inv.calls) == 2
    assert open_findings(world)[0]["agent_state"] == "done"


def test_an_unexpected_error_says_the_check_hit_a_problem(world, signals):
    inv = Investigator(RuntimeError("a line from the container logs"))
    signals.now = [RESTART]
    run(runner(world, inv, Clock()).tick())
    (finding,) = open_findings(world)
    assert finding["diagnosis"] == "The agent couldn't look into this: The check hit a problem."
    assert "container logs" not in finding["diagnosis"]


def test_a_key_rejected_during_a_run_marks_its_finding_off(world, signals):
    inv = Investigator(InvestigationError("key_rejected", "Your AI provider rejected the API key."))
    signals.now = [RESTART, DB_MEM]
    run(runner(world, inv, Clock()).tick())
    states = {f["key"]: (f["agent_state"], f["diagnosis"]) for f in open_findings(world)}
    assert states == {RESTART.key: ("off", AGENT_OFF), DB_MEM.key: ("waiting", WAITING)}
    # The next tick sees the rejected key and says so on the other one too.
    run(runner(world, inv, Clock(T0 + timedelta(seconds=15))).tick())
    assert {f["diagnosis"] for f in open_findings(world)} == {AGENT_OFF}


def test_an_unsupported_provider_marks_its_finding_off(world, signals):
    inv = Investigator(InvestigationError("unsupported", "No structured answers."))
    signals.now = [RESTART]
    clock = Clock()

    async def go():
        r = runner(world, inv, clock)
        await r.tick()
        clock.advance(seconds=15)
        await r.tick()

    run(go())
    (finding,) = open_findings(world)
    assert (finding["agent_state"], finding["diagnosis"]) == ("off", AGENT_OFF)


def test_when_the_daily_limit_is_reached_the_finding_says_so(world, signals):
    def seed(c):
        for i in range(20):
            record_investigation(c, f"other:{i}", "watch", T0 - timedelta(hours=1), "nothing")

    db(world, seed)
    clock, inv = Clock(), Investigator([draft()])
    signals.now = [RESTART]

    async def go():
        r = runner(world, inv, clock)
        await r.tick()
        (finding,) = open_findings(world)
        assert (finding["agent_state"], finding["diagnosis"]) == ("waiting", capped(20))
        clock.advance(seconds=15)
        await r.tick()
        assert open_findings(world)[0]["diagnosis"] == capped(20)  # not flipped back
        clock.advance(hours=23)  # the 20 fall out of the last 24 hours
        await r.tick()

    run(go())
    assert len(inv.calls) == 1
    assert open_findings(world)[0]["agent_state"] == "done"


def test_with_investigations_switched_off_the_finding_says_so_and_is_looked_at_when_on(
    world, signals
):
    set_watch(world, False)
    clock, inv = Clock(), Investigator([draft()])
    signals.now = [RESTART]

    async def go():
        r = runner(world, inv, clock)
        await r.tick()
        (finding,) = open_findings(world)
        assert (finding["agent_state"], finding["diagnosis"]) == ("off", WATCH_OFF)
        assert inv.calls == []
        set_watch(world, True)
        clock.advance(seconds=15)
        await r.tick()

    run(go())
    assert len(inv.calls) == 1
    assert open_findings(world)[0]["agent_state"] == "done"


def test_the_agent_turned_off_and_on_again_updates_the_placeholder(world, signals):
    save_config(world, active=False)
    clock, inv = Clock(), Investigator([draft()])
    inv.gate = asyncio.Event()
    signals.now = [RESTART]

    async def go():
        r = runner(world, inv, clock)
        await r.tick()
        assert open_findings(world)[0]["diagnosis"] == AGENT_OFF
        set_watch(world, False)  # the agent off wins over the switch
        clock.advance(seconds=15)
        await r.tick()
        assert open_findings(world)[0]["diagnosis"] == AGENT_OFF
        save_config(world, active=True)
        clock.advance(seconds=15)
        await r.tick()
        assert open_findings(world)[0]["diagnosis"] == WATCH_OFF
        set_watch(world, True)
        clock.advance(seconds=15)
        task = asyncio.create_task(r.tick())
        while not inv.calls:
            await asyncio.sleep(0.01)
        finding = open_findings(world)[0]
        assert (finding["agent_state"], finding["diagnosis"]) == ("waiting", WAITING)
        inv.gate.set()
        await task

    run(go())
    assert len(inv.calls) == 1
    assert open_findings(world)[0]["agent_state"] == "done"


def test_a_placeholder_finding_is_investigated_when_a_provider_is_saved(settings, db_path, signals):
    db(settings, lambda c: listing(c, T0, obs("a", "web")))
    set_check(settings, enabled=False)
    clock, inv = Clock(), Investigator([draft()])
    signals.now = [RESTART]

    async def go():
        r = runner(settings, inv, clock)
        await r.tick()
        assert open_findings(settings)[0]["diagnosis"] == AGENT_OFF
        save_config(settings)
        clock.advance(seconds=15)
        await r.tick()

    run(go())
    assert len(inv.calls) == 1
    (finding,) = open_findings(settings)
    assert (finding["agent_state"], finding["title"]) == ("done", "The database is locked")


def test_a_placeholder_finding_resolves_after_30_minutes_of_absence(settings, db_path, signals):
    clock = Clock()
    signals.now = [RESTART]

    async def go():
        r = runner(settings, Investigator([]), clock)
        await r.tick()
        signals.now = []
        clock.advance(seconds=15)
        await r.tick()
        clock.advance(minutes=29)
        await r.tick()
        assert len(open_findings(settings)) == 1
        clock.advance(minutes=1)
        await r.tick()

    run(go())
    assert open_findings(settings) == []
    assert rows(settings, "SELECT status, agent_state FROM findings") == [
        {"status": "resolved", "agent_state": "off"}
    ]


def test_a_rule_firing_during_review_quiet_makes_no_finding_until_it_clears_and_returns(
    settings, db_path, signals
):
    clock = Clock()
    signals.now = [RESTART]

    async def go():
        r = runner(settings, Investigator([]), clock)
        await r.tick()
        (finding,) = open_findings(settings)
        db(settings, lambda c: review(c, finding["id"], clock()))
        for _ in range(30):  # firing all along, past 24 hours
            clock.advance(hours=1)
            await r.tick()
            assert open_findings(settings) == []
        signals.now = []
        clock.advance(minutes=1)
        await r.tick()
        clock.advance(minutes=30)
        await r.tick()
        signals.now = [RESTART]
        clock.advance(minutes=1)
        await r.tick()

    run(go())
    assert [f["agent_state"] for f in open_findings(settings)] == ["off"]


def test_the_daily_check_still_stores_scheduled_findings_beside_rule_ones(world, signals):
    set_check(world, enabled=True, last_run_at=T0 - timedelta(hours=30), watch=False)
    clock, inv = Clock(), Investigator([draft("db", evidence=(WEB_LINE,))])
    signals.now = [RESTART]
    run(runner(world, inv, clock).tick())
    assert [c["focus"] for c in inv.calls] == [None]
    assert [f["key"] for f in inv.calls[0]["open"]] == [RESTART.key]
    assert {f["key"]: f["agent_state"] for f in open_findings(world)} == {
        RESTART.key: "off",
        "scheduled:db": "done",
    }


def test_an_open_rule_finding_is_investigated_after_a_restart_though_its_key_was_reviewed(
    settings, db_path, signals
):
    db(settings, lambda c: listing(c, T0, obs("a", "web")))
    set_check(settings, enabled=False)
    clock = Clock()
    signals.now = [RESTART]

    async def first_process():
        r = runner(settings, Investigator([]), clock)
        await r.tick()
        (finding,) = open_findings(settings)
        db(settings, lambda c: review(c, finding["id"], clock()))
        signals.now = []
        clock.advance(hours=24)
        await r.tick()
        clock.advance(minutes=30)
        await r.tick()
        signals.now = [RESTART]  # it clears and returns after the quiet
        clock.advance(minutes=1)
        await r.tick()

    run(first_process())
    assert [f["agent_state"] for f in open_findings(settings)] == ["off"]

    save_config(settings)
    clock.advance(seconds=15)
    inv = Investigator([draft()])
    run(runner(settings, inv, clock).tick())  # a new process: nothing in memory
    assert len(inv.calls) == 1
    assert open_findings(settings)[0]["agent_state"] == "done"


def test_a_focus_run_is_told_only_of_findings_the_agent_has_diagnosed(world, signals):
    db(
        world,
        lambda c: findings_module.upsert_finding(
            c, draft(subject="db"), key="scheduled:db", trigger="scheduled", now=T0
        ),
    )
    clock, inv = Clock(), Investigator([])
    signals.now = [RESTART, DB_MEM]  # both get placeholders before either run
    run(runner(world, inv, clock).tick())
    assert [[f["key"] for f in c["open"]] for c in inv.calls] == [
        ["scheduled:db"],
        ["scheduled:db"],
    ]


def test_a_finding_reviewed_while_its_run_goes_on_is_not_reopened(world, signals):
    clock, inv = Clock(), Investigator([draft()])
    inv.gate = asyncio.Event()
    signals.now = [RESTART]

    async def go():
        r = runner(world, inv, clock)
        task = asyncio.create_task(r.tick())
        while not inv.calls:
            await asyncio.sleep(0.01)
        (finding,) = open_findings(world)
        db(world, lambda c: review(c, finding["id"], clock()))
        inv.gate.set()
        await task

    run(go())
    assert open_findings(world) == []
    assert rows(world, "SELECT status, agent_state, diagnosis FROM findings") == [
        {
            "status": "reviewed",
            "agent_state": "off",
            "diagnosis": "Reviewed before the agent looked into it.",
        }
    ]


def test_a_flapping_signal_keeps_one_finding_and_is_looked_at_once_per_cooldown(world, signals):
    """Firing 15 minutes out of every 50 for 5 hours: each return within 6 hours of the
    last clear reopens the same finding, and the agent's answer is kept."""
    clock, inv = Clock(), Investigator([draft()])

    async def go():
        r = runner(world, inv, clock)
        for minute in range(5 * 60):
            signals.now = [RESTART] if minute % 50 < 15 else []
            await r.tick()
            clock.advance(minutes=1)

    run(go())
    every = rows(world, "SELECT id, status, agent_state, diagnosis FROM findings")
    assert len(every) == 1
    assert (every[0]["agent_state"], every[0]["diagnosis"]) == ("done", "diagnosis")
    assert len(inv.calls) == 1
    assert outcomes(world) == [("restart_loop:web", "watch", "finding")]
    f = full(world, every[0]["id"])
    assert [e["text"] for e in f["evidence"]] == [
        "Restarted 4 times in 12 min.",
        "database is locked",
    ]


def test_a_flapping_signal_never_leaves_a_resolved_finding_waiting(world, signals):
    """The agent is busy with the cap all day: every episode clears before it looks."""
    clock, inv = Clock(), Investigator([draft()])
    for i in range(20):
        db(world, lambda c, i=i: record_investigation(c, f"k{i}", "watch", T0, "nothing"))

    async def go():
        r = runner(world, inv, clock)
        for minute in range(5 * 60):
            signals.now = [RESTART] if minute % 50 < 15 else []
            await r.tick()
            clock.advance(minutes=1)

    run(go())  # the last episode ends at 4 h 25 min and has cleared by 4 h 55 min
    assert inv.calls == []
    (f,) = rows(world, "SELECT status, agent_state, diagnosis FROM findings")
    assert (f["status"], f["agent_state"], f["diagnosis"]) == (
        "resolved",
        "off",
        "It cleared before the agent looked into it.",
    )


def test_the_runner_gives_the_rules_its_start_time(world, monkeypatch):
    seen = []
    monkeypatch.setattr(
        rules, "evaluate", lambda conn, now, interval=15, **kw: seen.append(kw) or []
    )
    run(runner(world, Investigator([]), Clock()).tick())
    assert seen and all(kw.get("started_at") == T0 for kw in seen)


# ---- after a fix: whether it held, and the copies updates kept
def done_fix_for(settings, key: str) -> int:
    def write(c):
        finding = findings_module.upsert_finding(
            c,
            FindingDraft("web", "Web keeps restarting", "d", "f", ()),
            key=key,
            trigger="watch",
            now=T0,
        )
        fid = fixes_store.propose(
            c, finding, FixDraft("container", "s", "p"), target_id="a", target_name="web", now=T0
        )
        fixes_store.decide(c, fid, "approved", T0, approved_by="you")
        fixes_store.start(c, fid, T0)
        fixes_store.finish(c, fid, "done", "Restarted web.", T0)
        verify.begin(c, fid, T0)
        return fid

    return db(settings, write)


def test_a_tick_verifies_a_fix_whose_signal_stays_clear(world, signals):
    clock, inv = Clock(), Investigator([])
    fid = done_fix_for(world, RESTART.key)
    signals.now = []

    async def go():
        r = runner(world, inv, clock)
        for _ in range(42):  # 10 minutes and a little more, at 15-second ticks
            await r.tick()
            clock.advance(seconds=15)

    run(go())
    fix = db(world, lambda c: fixes_store.get(c, fid))
    assert fix["verification"] == "verified"
    assert inv.calls == []


def test_a_tick_runs_the_maintenance_hook(world, signals):
    clock, inv = Clock(), Investigator([])
    seen = []

    async def maintain(now, opts):
        seen.append(now)

    async def go():
        r = runner(world, inv, clock, maintain=maintain)
        await r.tick()

    run(go())
    assert seen == [clock()]


def test_a_failing_maintenance_hook_does_not_stop_the_tick(world, signals, caplog):
    clock, inv = Clock(), Investigator([])
    signals.now = [RESTART]

    async def maintain(now, opts):
        raise RuntimeError("Docker went away")

    async def go():
        r = runner(world, inv, clock, maintain=maintain)
        await r.tick()

    run(go())
    assert len(inv.calls) == 1
    assert "Clean-up after fixes hit a problem: RuntimeError" in caplog.text


def test_each_stored_fix_is_passed_to_on_proposed(world, signals):
    from tests.agent_helpers import FakeProvider, Turn, agent_factory

    clock, inv = Clock(), Investigator([fixed("web")])
    signals.now = [RESTART]
    told: list[int] = []

    async def on_proposed(fix_id):
        told.append(fix_id)
        if len(told) == 1:
            raise RuntimeError("Auto-fix went wrong")  # never fails the run

    asked = FakeProvider(
        [
            Turn.text("A restart should help."),
            Turn.text(json.dumps({"fix": {"kind": "container", "summary": "S.", "prompt": "P."}})),
        ]
    )
    r = runner(world, inv, clock, on_proposed=on_proposed, make_agent=agent_factory(asked))
    run(r.tick())
    (first,) = fix_rows(world)
    assert told == [first["id"]]
    db(world, lambda c: fixes_store.decide(c, first["id"], "rejected", T0))

    async def ask():
        assert await r.propose_fix_now(first["finding_id"]) is True
        await asyncio.wait([r._propose_task])

    run(ask())
    assert told == [first["id"], fix_rows(world)[-1]["id"]]


# ---- what a rule investigation is shown of the past
NOTHING = [Turn.text("I found nothing."), Turn.text(json.dumps({"findings": []}))]


def real_runner(settings, provider, calls, clock) -> Runner:
    return Runner(
        settings,
        FakeDocker(),
        CRYPTO_KEY,
        T0,
        make_agent=agent_factory(provider, calls),
        clock=clock,
        start=False,
        options=FixedOptions({"investigations.daily_cap": 20}),
    )


def old_web_history(settings):
    """A resolved finding on web, with a failed fix and the agent's notes."""

    def seed(c):
        old = findings_module.upsert_finding(
            c, draft(), key="dns:web", trigger="watch", now=T0 - timedelta(days=5)
        )
        seed_history(c, old, T0 - timedelta(days=4))  # its fix, proposed while it was open
        findings_module.resolve(c, "dns:web", T0 - timedelta(days=4))

    db(settings, seed)


def test_a_first_investigation_gets_the_container_history_and_what_can_be_approved(world, signals):
    old_web_history(world)
    signals.now = [RESTART]
    calls: list[dict] = []
    clock = Clock()
    run(real_runner(world, FakeProvider(NOTHING), calls, clock).tick())
    system = calls[0]["system"]
    assert "Finding: dns, resolved" in system and "Finding: oom_kill, resolved" in system
    assert "Fix: container restart, failed" in system
    assert "Finding: restart_loop" not in system  # its own finding is excluded
    assert "Agent permission level: Ask first" in system
    # first run: nothing of a failed investigation, and no model text from the past
    assert "NOTES-X" not in system and "Old title" not in system and "Evidence" not in system


def test_an_investigation_retried_after_a_failure_gets_its_evidence_and_notes(world, signals):
    signals.now = [RESTART]
    clock = Clock()
    run(runner(world, Investigator(InvestigationError("error", "boom")), clock).tick())
    (finding,) = open_findings(world)
    assert finding["agent_state"] == "failed"

    def keep(c):
        c.execute(
            "INSERT INTO finding_evidence (finding_id, position, source, text, at) "
            "VALUES (?, 9, 'log', 'database is locked', '2026-11-27T09:59:00Z')",
            (finding["id"],),
        )
        c.execute(
            "INSERT INTO agent_runs (kind, finding_id, model, started_at) "
            "VALUES ('investigation', ?, 'm', '2026-11-27T10:00:00Z')",
            (finding["id"],),
        )
        c.execute(
            "INSERT INTO agent_run_events (run_id, position, at, kind, text) "
            "VALUES (1, 1, '2026-11-27T10:00:01Z', 'notes', 'NOTES-X the logs show a lock')"
        )
        c.commit()

    db(world, keep)
    clock.advance(hours=7)
    calls: list[dict] = []
    run(real_runner(world, FakeProvider(NOTHING), calls, clock).tick())
    system = calls[0]["system"]
    assert "database is locked" in system and "NOTES-X the logs show a lock" in system


def test_a_host_investigation_gets_the_permission_line_and_no_container_history(world, signals):
    signals.now = [Signal("disk_filling:host", "disk_filling", "host", "Disk 95% full.")]
    calls: list[dict] = []
    run(real_runner(world, FakeProvider(NOTHING), calls, Clock()).tick())
    system = calls[0]["system"]
    assert "Agent permission level: Ask first" in system and "Container history" not in system


# ---- the daily check knows what was decided
def seed_decisions(settings):
    def seed(c):
        def finding(key, subject, at):
            return findings_module.upsert_finding(
                c, draft(subject=subject, title="SECRET-TITLE"), key=key, trigger="watch", now=at
            )

        for i in range(12):  # twelve reviewed in the last week: ten are listed
            at = T0 - timedelta(hours=i + 1)
            f = finding(f"r{i}:web{i}", f"web{i}", at)
            review(c, f, at, reason="backup job" if i == 0 else None)
        old = finding("old:db", "db", T0 - timedelta(days=9))
        review(c, old, T0 - timedelta(days=8))  # older than a week: left out
        host = finding("disk:host", "host", T0 - timedelta(hours=1))
        review(c, host, T0 - timedelta(hours=1), reason="HOST-REASON")
        done = finding("fix:web", "web", T0 - timedelta(days=3))
        for status, summary in (("failed", "Restart web"), ("rejected", "Stop web")):
            x = fixes_store.propose(
                c,
                done,
                FixDraft("container", summary, summary),
                target_id="a",
                target_name="web",
                now=T0 - timedelta(days=2),
            )
            if status == "rejected":
                fixes_store.decide(c, x, "rejected", T0 - timedelta(days=2), reason="not now")
            else:
                fixes_store.decide(c, x, "approved", T0 - timedelta(days=2))
                fixes_store.start(c, x, T0 - timedelta(days=2))
                fixes_store.add_step(
                    c,
                    x,
                    tool="container_action",
                    input='{"action":"restart"}',
                    output="SECRET-OUT",
                    ok=False,
                    now=T0 - timedelta(days=2),
                )
                fixes_store.finish(c, x, "failed", "SECRET-REPORT", T0 - timedelta(days=2))

    db(settings, seed)


def run_daily_check(settings, calls):
    r = real_runner(settings, FakeProvider(NOTHING), calls, Clock())

    async def go():
        assert await r.run_check_now()
        await asyncio.wait([r._check_task])

    run(go())


def test_the_daily_check_lists_what_was_reviewed_and_which_fixes_failed(world):
    seed_decisions(world)
    calls: list[dict] = []
    run_daily_check(world, calls)
    system = calls[0]["system"]
    assert "web0, r0, 27 Nov 2026" in system and 'reason: "backup job"' in system
    assert system.count(", r") >= 10 and "web9" in system and "web10" not in system
    assert "[cut: 2 more]" in system
    assert "db, old" not in system and "HOST-REASON" not in system
    assert "web, container restart, failed, 25 Nov 2026" in system
    assert "web, container stop, rejected" in system and 'reason: "not now"' in system
    for model_text in ("SECRET-TITLE", "SECRET-OUT", "SECRET-REPORT"):
        assert model_text not in system
    assert "Agent permission level: Ask first" in system


def test_an_investigation_has_neither_list(world, signals):
    seed_decisions(world)
    signals.now = [RESTART]
    calls: list[dict] = []
    run(real_runner(world, FakeProvider(NOTHING), calls, Clock()).tick())
    system = calls[0]["system"]
    assert "Recent decisions" not in system and "backup job" not in system


def test_helpers_are_not_subjects(world, signals):
    helper = "vegapunk-host-command-abc123def456"
    db(world, lambda c: listing(c, T0, obs("a", "web"), obs("h", helper)))
    inv = Investigator([])
    signals.now = [RESTART]
    run(runner(world, inv, Clock()).tick())
    assert helper not in inv.calls[0]["subjects"]
    assert "web" in inv.calls[0]["subjects"]


def test_a_rollback_copy_is_not_a_subject_a_finding_may_be_about(world, signals):
    db(world, lambda c: listing(c, T0, obs("a", "web"), obs("r", "web.vegapunk-rollback-a1b2")))
    inv = Investigator([])
    signals.now = [RESTART]
    run(runner(world, inv, Clock()).tick())
    assert "web.vegapunk-rollback-a1b2" not in inv.calls[0]["subjects"]
    assert "web" in inv.calls[0]["subjects"]


# ---- a check or investigation that may propose a fix is told what the host has


def test_investigations_and_checks_are_given_the_host_line(world, signals):
    seen: list = []
    sections: list = []

    class Looking(Investigator):
        async def __call__(self, config, focus, open_findings, subjects):
            sections.append(dict(r._run_sections))
            return await super().__call__(config, focus, open_findings, subjects)

    def line(cwd):
        seen.append(cwd)
        return "Host: Test. Commands run as alice."

    clock, inv = Clock(), Looking([])
    signals.now = [RESTART]

    async def go():
        global r
        r = runner(world, inv, clock, host_line=line)
        await r.tick()
        assert await r.run_check_now() is True
        await r._check_task

    run(go())
    assert [s.get("host_tools") for s in sections] == ["Host: Test. Commands run as alice."] * 2
    assert seen[0] is None  # FakeDocker can't list containers: no folder


def test_the_docker_folder_lookup_runs_outside_the_database_closure(world, signals, monkeypatch):
    import inspect

    from vegapunk.watch import runner as runner_module

    inside: list[bool] = []

    def looking(docker, subject):
        # `begin` is the closure that runs on the database thread with the connection open
        inside.append(any(f.function in ("begin", "_with_db") for f in inspect.stack()))
        return None

    monkeypatch.setattr(runner_module, "folder_for", looking)
    signals.now = [RESTART]

    async def go():
        global r
        r = runner(world, Investigator([]), Clock(), host_line=lambda cwd: "")
        await r.tick()

    run(go())
    assert inside and not any(inside)


def test_no_host_line_when_host_commands_cannot_run(world, signals):
    sections: list = []

    class Looking(Investigator):
        async def __call__(self, config, focus, open_findings, subjects):
            sections.append(dict(r._run_sections))
            return await super().__call__(config, focus, open_findings, subjects)

    clock = Clock()
    signals.now = [RESTART]

    async def go():
        global r
        r = runner(world, Looking([]), clock, host_line=lambda cwd: "")
        await r.tick()

    run(go())
    assert "host_tools" not in sections[0]


def test_an_investigation_is_never_shown_its_own_finding_as_another(world, signals, monkeypatch):
    """Seen on a demo: the container_history tool listed the finding being investigated, and
    the agent wrote "an open restart_loop finding already exists" about itself."""
    # the tool reads the real clock, and its history only goes back 30 days
    monkeypatch.setattr("vegapunk.ai.tools.utcnow", lambda: T0)
    old_web_history(world)
    signals.now = [RESTART]
    calls: list[dict] = []
    provider = FakeProvider(
        [
            Turn.tool("container_history", {"name": "web"}),
            Turn.text("Nothing new."),
            Turn.text(json.dumps({"findings": []})),
        ]
    )
    run(real_runner(world, provider, calls, Clock()).tick())
    (own,) = open_findings(world)
    assert own["key"] == "restart_loop:web"
    results = [
        block.content
        for req in provider.requests
        for message in req.messages
        for block in message.content
        if type(block).__name__ == "ToolResultBlock"
    ]
    rules_told = [f["rule"] for f in json.loads(results[0])["findings"]]
    assert "dns" in rules_told and "restart_loop" not in rules_told  # never its own
    assert "already have an open finding" not in calls[0]["system"]


# ---- daily checks judge fixes on daily-check findings
class Judging(Investigator):
    """An investigator that records what the run offered and answers with `say(offered)`."""

    def __init__(self, say=lambda offered: [], *answers) -> None:
        super().__init__(*answers)
        self.say = say
        self.runner: Runner | None = None
        self.seen: list[tuple[list[int], str]] = []

    async def __call__(self, config, focus, open_findings, subjects):
        r = self.runner
        assert r is not None
        self.seen.append((list(r._run_offered), r._run_sections.get("awaiting", "")))
        r._run_verdicts.extend(self.say(list(r._run_offered)))
        return await super().__call__(config, focus, open_findings, subjects)


def judging_runner(world, inv: Judging, clock) -> Runner:
    r = runner(world, inv, clock)
    inv.runner = r
    return r


def test_a_daily_check_is_offered_a_pending_fix_and_its_verdict_settles_it(world, signals):
    fid = done_fix_for(world, "scheduled:web")
    rule_fix = done_fix_for(world, "restart_loop:db")
    set_check(world, enabled=True, last_run_at=T0 - timedelta(hours=30))
    inv = Judging(
        lambda offered: [verify.CheckVerdict(x, "verified", "No errors.") for x in offered]
    )
    run(judging_runner(world, inv, Clock()).tick())
    ((offered, awaiting),) = inv.seen
    assert offered == [fid] and f"fix_id {fid}," in awaiting
    fix = db(world, lambda c: fixes_store.get(c, fid))
    assert fix["verification"] == "verified"
    assert fix["steps"][-1]["output"] == "Verified by the daily check: No errors."
    assert db(world, lambda c: fixes_store.get(c, rule_fix))["verify_checks"] is None


def test_scheduled_checks_count_and_the_third_ends_it_not_seen(world, signals):
    fid = done_fix_for(world, "scheduled:web")
    clock = Clock()
    inv = Judging()

    async def go():
        r = judging_runner(world, inv, clock)
        for day in range(3):
            set_check(world, enabled=True, last_run_at=clock() - timedelta(hours=30))
            await r.tick()
            if day < 2:
                fix = db(world, lambda c: fixes_store.get(c, fid))
                assert (fix["verification"], fix["verify_checks"]) == ("pending", day + 1)
            clock.advance(hours=1)

    run(go())
    fix = db(world, lambda c: fixes_store.get(c, fid))
    assert (fix["verification"], fix["verify_checks"]) == ("not_seen", 3)
    assert [o for o, _ in inv.seen] == [[fid]] * 3


def test_a_check_run_now_settles_but_never_counts(world, signals):
    fid = done_fix_for(world, "scheduled:web")
    set_check(world, enabled=True, hour=2, last_run_at=T0 - timedelta(hours=1))
    inv = Judging()

    async def go():
        r = judging_runner(world, inv, Clock())
        assert await r.run_check_now() is True
        while not inv.calls or (await r.status())["running"]:
            await asyncio.sleep(0.01)
        await r.stop()

    run(go())
    assert [o for o, _ in inv.seen] == [[fid]]
    fix = db(world, lambda c: fixes_store.get(c, fid))
    assert (fix["verification"], fix["verify_checks"]) == ("pending", 0)


def test_a_failed_daily_check_judges_nothing(world, signals):
    fid = done_fix_for(world, "scheduled:web")
    set_check(world, enabled=True, last_run_at=T0 - timedelta(hours=30))
    inv = Judging(
        lambda offered: [verify.CheckVerdict(x, "verified", "r") for x in offered],
        InvestigationError("timeout", "The check took too long."),
    )
    run(judging_runner(world, inv, Clock()).tick())
    fix = db(world, lambda c: fixes_store.get(c, fid))
    assert (fix["verification"], fix["verify_checks"]) == ("pending", 0)


def test_an_investigation_is_never_offered_fixes(world, signals):
    done_fix_for(world, "scheduled:web")
    signals.now = [DB_MEM]
    inv = Judging()
    run(judging_runner(world, inv, Clock()).tick())
    assert inv.seen == [([], "")]
