"""Thinking and effort reach every run, are recorded with it, and a refusal is remembered."""

import asyncio
from datetime import UTC, datetime

import pytest
from logpose import ProviderError

from tests.agent_helpers import (
    CRYPTO_KEY,
    FakeProvider,
    Turn,
    agent_factory,
    collect,
    make_operator,
    save_config,
)
from tests.helpers import listing, now, obs
from vegapunk.ai import store
from vegapunk.ai.operator import build_agent
from vegapunk.ai.reasoning import Capabilities
from vegapunk.ai.store import AiConfig, load_ai
from vegapunk.db import connect
from vegapunk.runs import store as runs_store

URL = "https://api.example.com/v1"
GLM = Capabilities(switch="thinking", effort=False, reasoned=True)
WHEN = datetime(2026, 12, 2, tzinfo=UTC)


def measure(settings, caps=GLM, model="test-model"):
    conn = connect(settings.db_path)
    try:
        store.save_capabilities(conn, URL, model, caps, WHEN)
    finally:
        conn.close()


def loaded(settings):
    conn = connect(settings.db_path)
    try:
        return load_ai(conn, CRYPTO_KEY)
    finally:
        conn.close()


@pytest.fixture
def ready(settings, db_path):
    save_config(settings, thinking="off")
    conn = connect(db_path)
    listing(conn, now(), obs("a", "web"))
    conn.close()
    return settings


def test_the_saved_setting_becomes_the_runs_fields(ready):
    assert loaded(ready).config.fields == {}  # not measured: nothing is sent
    measure(ready)
    config = loaded(ready).config
    assert config.fields == {"thinking": {"type": "disabled"}}
    assert config.title_fields == {"thinking": {"type": "disabled"}}


def test_a_measurement_of_another_model_sends_nothing(ready):
    measure(ready, model="another-model")
    assert loaded(ready).config.fields == {}


def test_build_agent_sends_the_fields_only_when_there_are_some():
    calls = []

    def make(**kwargs):
        calls.append(kwargs)

    plain = AiConfig(URL, "m", "", None)
    think = AiConfig(URL, "m", "", None, fields={"reasoning_effort": "high"}, title_fields={"x": 1})
    common = dict(
        system="s",
        tools=[],
        on_tool_call=lambda call: None,
        max_iterations=1,
        max_tokens=10,
        run_timeout=1,
        db_path="x.db",
        session_ttl=None,
    )
    build_agent(make, config=plain, **common)
    build_agent(make, config=think, **common)
    build_agent(make, config=think, title=True, **common)
    assert "extra_body" not in calls[0]
    assert calls[1]["extra_body"] == {"reasoning_effort": "high"}
    assert calls[2]["extra_body"] == {"x": 1}


CONTEXT_KW = (
    "context_window",
    "context_budget",
    "compaction_threshold",
    "compaction_target",
    "pointer_min_chars",
)


def test_build_agent_passes_the_context_options():
    from vegapunk.options import Options

    calls = []

    def make(**kwargs):
        calls.append(kwargs)

    common = dict(
        config=AiConfig(URL, "m", "", None),
        system="s",
        tools=[],
        on_tool_call=lambda call: None,
        max_iterations=1,
        max_tokens=10,
        run_timeout=1,
        db_path="x.db",
        session_ttl=None,
    )
    build_agent(make, context=Options.defaults().context, **common)
    build_agent(make, **common)
    assert {k: calls[0][k] for k in CONTEXT_KW} == {
        "context_window": 128000,
        "context_budget": 64000,
        "compaction_threshold": 0.85,
        "compaction_target": 0.6,
        "pointer_min_chars": 1000,
    }
    assert not set(CONTEXT_KW) & set(calls[1])


def test_fields_do_not_change_config_equality():
    assert AiConfig(URL, "m", "", "k", fields={"a": 1}) == AiConfig(URL, "m", "", "k")


def test_chat_sends_the_fields_and_records_them(ready):
    measure(ready)
    calls: list[dict] = []
    provider = FakeProvider([Turn.text("Hello.")])
    operator = make_operator(ready, provider, calls=calls)
    asyncio.run(collect(operator, "hi"))
    assert calls[0]["extra_body"] == {"thinking": {"type": "disabled"}}
    conn = connect(ready.db_path)
    try:
        run = runs_store.list_runs(conn, kind="chat")[0]
    finally:
        conn.close()
    assert (run["thinking"], run["effort"]) == ("off", None)


def test_a_refused_field_in_chat_is_remembered_and_said(ready):
    measure(ready)
    provider = FakeProvider([Turn.fail(ProviderError("unknown field thinking", status_code=400))])
    events = asyncio.run(collect(make_operator(ready, provider), "hi"))
    assert events[-1]["type"] == "error"
    assert events[-1]["message"].startswith(
        "Your AI provider refused the thinking setting for test-model."
    )
    assert loaded(ready).thinking_refused_at is not None


def test_a_400_without_fields_is_an_ordinary_provider_error(ready):
    provider = FakeProvider([Turn.fail(ProviderError("bad", status_code=400))])
    events = asyncio.run(collect(make_operator(ready, provider), "hi"))
    assert events[-1]["message"].startswith("The AI provider couldn't answer: ")
    assert loaded(ready).thinking_refused_at is None


def test_runs_record_and_return_what_they_sent(db_path, settings):
    conn = connect(db_path)
    try:
        run_id = runs_store.start_run(
            conn, "fix", model="m", now=WHEN, thinking="on", effort="high"
        )
        bogus = runs_store.start_run(conn, "fix", model="m", now=WHEN, thinking="x", effort="y")
        assert runs_store.get_run(conn, run_id)["thinking"] == "on"
        assert runs_store.get_run(conn, run_id)["effort"] == "high"
        assert runs_store.get_run(conn, bogus)["thinking"] is None
    finally:
        conn.close()


def test_a_refused_field_in_an_investigation_has_its_own_code(settings, db_path):
    from tests.agent_helpers import FakeDocker
    from vegapunk.watch.investigate import (
        InvestigationError,
        investigate,
        investigation_agent_factory,
    )

    connect(db_path).close()
    provider = FakeProvider([Turn.fail(ProviderError("unknown field", status_code=422))])
    calls: list[dict] = []
    config = AiConfig(URL, "glm", "", "k", fields={"thinking": {"type": "disabled"}})
    factory = investigation_agent_factory(
        config=config,
        settings=settings,
        docker=FakeDocker(),
        started_at=now(),
        host={"hostname": "h"},
        make_agent=agent_factory(provider, calls),
    )
    with pytest.raises(InvestigationError) as caught:
        asyncio.run(investigate(factory, focus=None, open_findings=[], subjects=("host",)))
    assert caught.value.code == "thinking_refused"
    assert "refused the thinking setting for glm" in caught.value.message
    assert calls[0]["extra_body"] == {"thinking": {"type": "disabled"}}


def test_a_refused_field_in_a_fix_is_remembered(settings, db_path):
    from tests.test_fix_execute import executor, make_fix, read_fix

    save_config(settings, thinking="off")
    measure(settings)
    config = loaded(settings).config
    fid = make_fix(db_path)
    provider = FakeProvider([Turn.fail(ProviderError("unknown field", status_code=400))])
    ex = executor(settings, provider)

    async def go():
        await ex.start(fid, config)
        await run_to_end_wait(ex)

    async def run_to_end_wait(ex):
        for _ in range(200):
            if read_fix(db_path, fid)["status"] not in ("approved", "running"):
                return
            await asyncio.sleep(0.01)

    asyncio.run(go())
    fix = read_fix(db_path, fid)
    assert fix["status"] == "failed"
    assert fix["report"].startswith("Your AI provider refused the thinking setting for test-model")
    assert loaded(settings).thinking_refused_at is not None


def thinking_turn(thinking: list[str], answer: str) -> Turn:
    from logpose import Message, ProviderTextDelta, ProviderThinkingDelta, TextBlock, ThinkingBlock

    return Turn(
        message=Message(
            role="assistant",
            content=[ThinkingBlock(thinking="".join(thinking)), TextBlock(text=answer)],
        ),
        deltas=(
            *(ProviderThinkingDelta(text=t) for t in thinking),
            ProviderTextDelta(text=answer),
        ),
    )


def test_chat_streams_thinking_and_keeps_it_in_history(ready):
    secret = "password=hunter2secret"
    provider = FakeProvider(
        [thinking_turn(["Exit code 1, ", f"so check {secret}."], "It crashed.")]
    )
    operator = make_operator(ready, provider)
    events = asyncio.run(collect(operator, "why?"))
    thinking = [e["text"] for e in events if e["type"] == "thinking"]
    assert "".join(thinking) == f"Exit code 1, so check {secret}."
    cid = next(e["id"] for e in events if e["type"] == "conversation")
    history = asyncio.run(operator.history(cid))
    answer = history[-1]
    assert answer["text"] == "It crashed."
    assert answer["thinking"].startswith("Exit code 1, so check ")
    assert "hunter2secret" not in answer["thinking"]  # redacted, as a whole text
    assert "thinking" not in history[0]  # the question


def test_recorded_thinking_is_merged_for_late_readers():
    from vegapunk.ai.operator import Answer

    answer = Answer("q")
    answer._publish({"type": "thinking", "text": "a"})
    answer._publish({"type": "thinking", "text": "b"})
    answer._publish({"type": "text", "text": "c"})
    assert answer.events == [{"type": "thinking", "text": "ab"}, {"type": "text", "text": "c"}]


def test_history_thinking_is_cut(ready, monkeypatch):
    from logpose import Message, TextBlock, ThinkingBlock

    from vegapunk.ai import operator as operator_module

    monkeypatch.setattr(operator_module, "THINKING_CAP", 100)
    messages = [
        Message(role="user", content=[TextBlock(text="q")]),
        Message(role="assistant", content=[ThinkingBlock(thinking="x" * 500), TextBlock(text="a")]),
    ]
    folded = operator_module._fold(messages)
    assert len(folded[1]["thinking"]) == 100 and "omitted" in folded[1]["thinking"]
