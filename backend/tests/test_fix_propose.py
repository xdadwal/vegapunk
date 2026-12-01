"""Proposing a fix for a finding that has none: one short run, stored like a check's fix."""

import asyncio
import json
import logging
from datetime import UTC, datetime

import pytest
from logpose import AuthError

from tests.agent_helpers import (
    API_KEY,
    CRYPTO_KEY,
    FakeDocker,
    FakeProvider,
    Turn,
    agent_factory,
    save_config,
)
from tests.helpers import listing, obs
from vegapunk.ai import store as ai_store
from vegapunk.db import connect
from vegapunk.fixes import store
from vegapunk.fixes.propose import propose_fix
from vegapunk.fixes.store import FixDraft
from vegapunk.watch import findings
from vegapunk.watch.investigate import InvestigationError
from vegapunk.watch.runner import Runner

T = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def db(settings, fn):
    conn = connect(settings.db_path)
    try:
        return fn(conn)
    finally:
        conn.close()


@pytest.fixture
def world(settings, db_path):
    db(settings, lambda c: listing(c, T, obs("c1", "web")))
    save_config(settings)
    return settings


def add_finding(settings, subject="web"):
    draft = findings.FindingDraft(
        subject, "Web is stuck", "It stopped answering.", "Restart it.", ()
    )
    return db(
        settings,
        lambda c: findings.upsert_finding(c, draft, key=f"k:{subject}", trigger="watch", now=T),
    )


NOTES = Turn.text("The web container stopped answering; a restart should bring it back.")


def proposal(fix):
    """The end of a proposal run: the agent's notes, then the fix in the fixed shape."""
    return [NOTES, Turn.text(json.dumps({"fix": fix}))]


FIX = {"kind": "container", "summary": "Restart web.", "prompt": "Restart `web`, check it."}


def make_runner(settings, provider, calls=None):
    return Runner(
        settings,
        FakeDocker(),
        CRYPTO_KEY,
        T,
        make_agent=agent_factory(provider, calls),
        clock=lambda: T,
        start=False,
    )


async def propose_and_wait(r: Runner, finding_id: int) -> bool:
    started = await r.propose_fix_now(finding_id)
    if started:
        await asyncio.wait([r._propose_task])
    return started


def fixes_of(settings, finding_id):
    return db(settings, lambda c: store.latest_for(c, finding_id))


def test_propose_stores_a_fix(world):
    finding_id = add_finding(world)
    calls: list[dict] = []
    provider = FakeProvider([Turn.tool("container_details", {"name": "web"}), *proposal(FIX)])
    r = make_runner(world, provider, calls)
    assert asyncio.run(propose_and_wait(r, finding_id)) is True
    fix = fixes_of(world, finding_id)
    assert (fix["kind"], fix["status"], fix["target_id"], fix["target_name"]) == (
        "container",
        "proposed",
        "c1",
        "web",
    )
    assert fix["summary"] == "Restart web." and fix["prompt"] == "Restart `web`, check it."
    # the finding reached the model as data, between markers, with the request about it
    system = calls[0]["system"]
    assert "It stopped answering." in system and "starts ----" in system
    # not counted as an investigation: no cap, no cooldown
    assert db(world, lambda c: c.execute("SELECT COUNT(*) FROM investigations").fetchone()[0]) == 0
    assert not r._lock.locked()


def test_propose_none(world):
    finding_id = add_finding(world)
    r = make_runner(world, FakeProvider([*proposal(None)]))
    assert asyncio.run(propose_and_wait(r, finding_id)) is True
    assert fixes_of(world, finding_id) is None


def test_a_fix_the_drop_rules_refuse_is_not_stored(world):
    finding_id = add_finding(world, subject="host")
    r = make_runner(world, FakeProvider([*proposal(FIX)]))  # a container fix for the host
    asyncio.run(propose_and_wait(r, finding_id))
    assert fixes_of(world, finding_id) is None


def test_propose_is_refused_while_the_runner_is_busy(world):
    finding_id = add_finding(world)
    r = make_runner(world, FakeProvider([]))

    async def go():
        await r._lock.acquire()
        try:
            return await r.propose_fix_now(finding_id)
        finally:
            r._lock.release()

    assert asyncio.run(go()) is False


def test_propose_is_refused_with_the_agent_off(world):
    finding_id = add_finding(world)
    db(world, lambda c: ai_store.mark_key_rejected(c, T))
    r = make_runner(world, FakeProvider([]))
    assert asyncio.run(r.propose_fix_now(finding_id)) is False


def test_a_finding_that_closed_or_got_a_fix_meanwhile_is_left_alone(world):
    finding_id = add_finding(world)
    db(world, lambda c: findings.resolve(c, "k:web", T))
    provider = FakeProvider([])
    r = make_runner(world, provider)
    asyncio.run(propose_and_wait(r, finding_id))
    assert provider.requests == [] and fixes_of(world, finding_id) is None


def test_a_failure_is_logged_by_type_only_and_a_rejected_key_is_marked(world, caplog):
    finding_id = add_finding(world)
    r = make_runner(world, FakeProvider([Turn.fail(AuthError(f"bad {API_KEY}"))]))
    with caplog.at_level(logging.ERROR):
        asyncio.run(propose_and_wait(r, finding_id))
    assert fixes_of(world, finding_id) is None
    assert API_KEY not in caplog.text and "key_rejected" in caplog.text
    loaded = db(world, lambda c: ai_store.load_ai(c, CRYPTO_KEY))
    assert loaded.key_rejected_at is not None
    assert not r._lock.locked()


def test_an_unexpected_error_is_logged_by_type_only(world, caplog, monkeypatch):
    finding_id = add_finding(world)

    async def boom(*a, **k):
        raise RuntimeError("password=hunter2 from the logs")

    monkeypatch.setattr("vegapunk.watch.runner.propose_fix", boom)
    r = make_runner(world, FakeProvider([]))
    with caplog.at_level(logging.ERROR):
        asyncio.run(propose_and_wait(r, finding_id))
    assert "hunter2" not in caplog.text and "RuntimeError" in caplog.text
    assert not r._lock.locked()


# ---- propose_fix on its own
FINDING = {
    "id": 1,
    "subject": "web",
    "title": "Web is stuck",
    "diagnosis": "d",
    "suggested_fix": "Restart it.",
    "status": "open",
}


def scripted(provider):
    make = agent_factory(provider)

    def factory(db_path, **_):
        return make(model="m", db_path=str(db_path), tracing=None, max_iterations=4)

    return factory


def test_propose_fix_returns_a_draft():
    out = asyncio.run(propose_fix(scripted(FakeProvider([*proposal(FIX)])), FINDING, secret=None))
    assert out == FixDraft("container", "Restart web.", "Restart `web`, check it.")


@pytest.mark.parametrize(
    "fix",
    [
        None,
        {**FIX, "kind": "rocket"},
        {**FIX, "summary": "   "},
    ],
)
def test_propose_fix_drops_what_a_check_drops(fix):
    out = asyncio.run(propose_fix(scripted(FakeProvider([*proposal(fix)])), FINDING, secret=None))
    assert out is None


def test_propose_fix_maps_errors():
    provider = FakeProvider([Turn.fail(AuthError("no"))])
    with pytest.raises(InvestigationError) as caught:
        asyncio.run(propose_fix(scripted(provider), FINDING, secret=API_KEY))
    assert caught.value.code == "key_rejected"


def test_a_provider_without_structured_answers_stops_checks_until_it_changes(world):
    from logpose import StructuredOutputUnsupportedError

    finding_id = add_finding(world)
    error = StructuredOutputUnsupportedError("no schema", status_code=400)
    r = make_runner(world, FakeProvider([NOTES, Turn.fail(error)]))
    asyncio.run(propose_and_wait(r, finding_id))
    assert asyncio.run(r.status())["skipped"] == "unsupported"
    assert asyncio.run(r.propose_fix_now(finding_id)) is False


def test_a_proposal_investigates_before_it_answers():
    provider = FakeProvider([Turn.tool("container_details", {"name": "web"}), *proposal(FIX)])
    out = asyncio.run(propose_fix(scripted(provider), FINDING, secret=None))
    assert out == FixDraft("container", "Restart web.", "Restart `web`, check it.")
    assert len(provider.requests) == 3
    assert all("response_format" not in r.extra for r in provider.requests[:2])
    phase_two = provider.requests[2]
    assert "response_format" in phase_two.extra
    # the same conversation: the tool's result and the notes are there, then the follow-up
    kinds = [type(b).__name__ for m in phase_two.messages for b in m.content]
    assert "ToolResultBlock" in kinds
    assert any(NOTES.message.content[0].text in str(m.content) for m in phase_two.messages)
    assert "required shape" in str(phase_two.messages[-1].content)


def test_a_proposal_maps_errors_in_phase_two():
    provider = FakeProvider([NOTES, Turn.fail(AuthError("no"))])
    with pytest.raises(InvestigationError) as caught:
        asyncio.run(propose_fix(scripted(provider), FINDING, secret=API_KEY))
    assert caught.value.code == "key_rejected"
    assert len(provider.requests) == 2
