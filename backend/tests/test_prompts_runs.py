"""Every agent run reads the prompts from the database once, when it starts: an edited prompt
is used from the next run on, and a run keeps the prompts it started with."""

import asyncio
import dataclasses
import json

import pytest

from tests.agent_helpers import (
    CRYPTO_KEY,
    FakeDocker,
    FakeProvider,
    Turn,
    agent_factory,
    collect,
    make_operator,
    save_config,
)
from tests.helpers import listing, now, obs
from tests.test_options_runs import CONFIG, NOW, FakeActions, make_fix
from vegapunk.ai import operator as operator_module
from vegapunk.ai.prompts_store import DEFAULT_PROMPTS, save_prompts
from vegapunk.db import connect
from vegapunk.fixes import execute as execute_module
from vegapunk.fixes.execute import Executor
from vegapunk.fixes.propose import propose_fix
from vegapunk.watch import runner as runner_module
from vegapunk.watch.investigate import investigate
from vegapunk.watch.rules import Signal
from vegapunk.watch.runner import Runner


@pytest.fixture
def world(settings, db_path):
    save_config(settings)
    conn = connect(db_path)
    listing(conn, now(), obs("a", "web"), obs("b", "db"))
    conn.close()
    return settings


def edit(db_path, **changes):
    conn = connect(db_path)
    try:
        save_prompts(conn, changes, NOW)
    finally:
        conn.close()


def counting(monkeypatch, module):
    """Count the calls of `module.load_prompts`."""
    seen: list[int] = []
    real = module.load_prompts

    def load(conn):
        seen.append(1)
        return real(conn)

    monkeypatch.setattr(module, "load_prompts", load)
    return seen


def user_texts(request) -> list[str]:
    return [
        b.text for m in request.messages if m.role == "user" for b in m.content if b.type == "text"
    ]


# ---- chat and titles
def test_chat_uses_the_saved_prompts_read_once_per_answer(world, db_path, monkeypatch):
    seen = counting(monkeypatch, operator_module)
    calls: list[dict] = []
    provider = FakeProvider(
        [Turn.text("One."), Turn.text("A title"), Turn.text("Two.")], repeat_last=True
    )
    op = make_operator(dataclasses.replace(world, agent_titles=True), provider, calls=calls)

    async def answer(question):
        await collect(op, question)
        if op._titling:
            await asyncio.wait(list(op._titling))

    asyncio.run(answer("first"))
    assert len(seen) == 1  # the answer and its title share one read
    assert calls[0]["system"] == DEFAULT_PROMPTS["chat"]
    assert calls[1]["system"] == DEFAULT_PROMPTS["title"]

    edit(db_path, chat="CHAT {x} \\ é", about_host="  On tank.\n", title="NAME IT")
    asyncio.run(answer("second"))
    assert len(seen) == 2
    assert calls[2]["system"] == (
        "CHAT {x} \\ é\n\nInstructions from the administrator about this host:\nOn tank."
    )
    assert calls[3]["system"] == "NAME IT"


def test_an_empty_chat_prompt_still_answers(world, db_path):
    edit(db_path, chat="")
    calls: list[dict] = []
    events = asyncio.run(
        collect(make_operator(world, FakeProvider([Turn.text("ok")]), calls=calls), "hi")
    )
    assert events[-1]["type"] == "done" and calls[0]["system"] == ""


# ---- checks, investigations and proposals
def test_the_runner_reads_the_prompts_for_each_run(world, db_path, monkeypatch):
    seen = counting(monkeypatch, runner_module)
    runner = Runner(world, FakeDocker(), CRYPTO_KEY, NOW, start=False)

    async def factory():
        return await runner._factory(CONFIG)

    assert asyncio.run(factory()).prompts.check == DEFAULT_PROMPTS["check"]
    edit(db_path, check="CHECK")
    assert asyncio.run(factory()).prompts.check == "CHECK"
    assert len(seen) == 2


def run_check(world, focus, provider):
    runner = Runner(
        world, FakeDocker(), CRYPTO_KEY, NOW, make_agent=agent_factory(provider), start=False
    )

    async def go():
        factory = await runner._factory(CONFIG)
        return await investigate(
            factory, focus=focus, open_findings=[], subjects=("web", "db", "host")
        )

    return asyncio.run(go())


def test_a_check_uses_the_edited_prompts(world, db_path):
    edit(
        db_path,
        check="CHECK RULES",
        check_request_daily="DAILY",
        check_request_focus="FOCUS {subject} {other}",
        check_answer="SHAPE",
    )
    provider = FakeProvider([Turn.text("Fine."), Turn.text(json.dumps({"findings": []}))])
    assert run_check(world, None, provider) == []
    first, second = provider.requests
    assert first.system == "CHECK RULES" and second.system == "CHECK RULES"
    assert user_texts(first) == ["DAILY"] and user_texts(second) == ["DAILY", "SHAPE"]

    provider = FakeProvider([Turn.text("Fine."), Turn.text(json.dumps({"findings": []}))])
    signal = Signal("container:web:restarts", "restart_loop", "web", "Restarted 4 times.")
    run_check(world, signal, provider)
    system = provider.requests[0].system
    assert system.startswith("CHECK RULES\n\n") and "Restarted 4 times." in system
    assert user_texts(provider.requests[0]) == ["FOCUS web {other}"]


def test_propose_uses_the_edited_prompts(world, db_path):
    edit(db_path, propose="PROPOSE RULES", propose_request="GO", propose_answer="SHAPE")
    provider = FakeProvider([Turn.text("Restart it."), Turn.text(json.dumps({"fix": None}))])
    runner = Runner(
        world, FakeDocker(), CRYPTO_KEY, NOW, make_agent=agent_factory(provider), start=False
    )

    async def go():
        factory = await runner._factory(CONFIG)
        return await propose_fix(factory, {"subject": "web", "title": "Web is stuck"})

    assert asyncio.run(go()) is None
    first, second = provider.requests
    assert first.system.startswith("PROPOSE RULES\n\n") and "Web is stuck" in first.system
    assert user_texts(second) == ["GO", "SHAPE"]


# ---- fixes
def test_a_fix_uses_the_edited_prompts_read_once(settings, db_path, monkeypatch):
    seen = counting(monkeypatch, execute_module)
    edit(db_path, fix="FIX RULES", fix_request="DO IT", about_host="Careful.")
    calls: list[dict] = []
    provider = FakeProvider([Turn.text("Nothing to do.")])
    ex = Executor(
        settings, FakeDocker(), FakeActions(), b"k", NOW, agent_factory(provider, calls), None
    )

    async def go():
        await ex.start(make_fix(db_path), CONFIG)
        await asyncio.wait([ex._task])

    asyncio.run(go())
    system = calls[0]["system"]
    assert system.startswith(
        "FIX RULES\n\nInstructions from the administrator about this host:\nCareful.\n\n"
    )
    assert system.endswith("Restart web.")
    assert user_texts(provider.requests[0]) == ["DO IT"]
    assert len(seen) == 1
