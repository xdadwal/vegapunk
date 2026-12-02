"""Every agent run reads its limits from the settings file when it starts: a changed option
takes effect on the next run, without a restart."""

import asyncio
import dataclasses
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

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
from tests.fake_openai import FakeOpenAI, serve
from tests.fake_openai import create_app as fake_app
from tests.helpers import listing, now, obs
from vegapunk.ai.gate import BUDGET_USED
from vegapunk.ai.prompt import TITLE_RULES
from vegapunk.ai.store import AiConfig
from vegapunk.ai.tools import build_tools
from vegapunk.app import create_app
from vegapunk.db import connect
from vegapunk.fixes import store as fixes_store
from vegapunk.fixes.execute import Executor
from vegapunk.fixes.propose import propose_fix
from vegapunk.fixes.store import FixDraft
from vegapunk.options import Options, OptionStore
from vegapunk.watch.findings import FindingDraft, upsert_finding
from vegapunk.watch.investigate import (
    InvestigationError,
    investigate,
    investigation_agent_factory,
)
from vegapunk.watch.runner import Runner

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
KEY = "sk-options-key-000111222333"
CONFIG = AiConfig(base_url="https://x.example/v1", model="m", instructions="", api_key=KEY)
T1 = "2026-11-27T10:00:01.000000000Z"


@pytest.fixture
def options(tmp_path):
    return OptionStore(tmp_path / "vegapunk.toml", env={})


@pytest.fixture
def world(settings, db_path):
    save_config(settings)
    conn = connect(db_path)
    listing(conn, now(), obs("a", "web"), obs("b", "db"))
    conn.close()
    return settings


def call(name):
    return SimpleNamespace(name=name, input={})


def gate_allows(gate, name, n):
    return [gate(call(name)) for _ in range(n)]


# ---- the store
def test_the_app_keeps_its_store_in_the_data_dir(settings):
    app = create_app(settings)
    with TestClient(app):
        store = app.state.options
        assert store.path == settings.data_dir / "vegapunk.toml"
        assert store.path.exists()
        assert app.state.operator._options is store
        assert app.state.executor._options is store


def test_an_injected_store_is_used(settings, options):
    app = create_app(settings, options=options)
    with TestClient(app):
        assert app.state.options is options
        assert app.state.operator._options is options
    assert not (settings.data_dir / "vegapunk.toml").exists()


# ---- chat
def test_chat_limits_take_effect_on_the_next_answer(world, options):
    calls: list[dict] = []
    provider = FakeProvider([Turn.text("Fine."), Turn.text("Still fine.")])
    op = make_operator(world, provider, calls=calls, options=options)
    asyncio.run(collect(op, "first"))
    options.save(
        {
            "chat.max_lookups": 2,
            "chat.max_steps": 3,
            "chat.max_tokens": 1000,
            "chat.time_limit": 42,
        },
        None,
    )
    asyncio.run(collect(op, "second"))
    first, second = calls
    assert (first["max_iterations"], first["max_tokens"], first["run_timeout"]) == (8, 4096, 180)
    assert (second["max_iterations"], second["max_tokens"], second["run_timeout"]) == (3, 1000, 42)
    assert gate_allows(second["on_tool_call"], "host_overview", 3) == [None, None, BUDGET_USED]


def test_the_log_label_follows_the_line_cap(world, options):
    options.save({"tools.max_log_lines": 20}, None)
    provider = FakeProvider(
        [Turn.tool("container_logs", {"name": "web", "lines": 99}), Turn.text("ok")]
    )
    op = make_operator(world, provider, options=options)
    events = asyncio.run(collect(op, "logs?"))
    steps = [e for e in events if e["type"] == "step"]
    assert steps[0]["label"] == "Read the last 20 log lines of `web`"


# ---- titles
def test_titles_switched_off_ask_for_no_title(world, options):
    options.save({"titles.enabled": False}, None)
    provider = FakeProvider([Turn.text("An answer.")], repeat_last=True)
    op = make_operator(dataclasses.replace(world, agent_titles=True), provider, options=options)

    async def go():
        await collect(op, "why?")
        assert not op._titling

    asyncio.run(go())
    assert len(provider.requests) == 1


def test_title_limits_come_from_the_options(world, options):
    options.save({"titles.max_tokens": 99, "titles.time_limit": 7}, None)
    calls: list[dict] = []
    provider = FakeProvider([Turn.text("An answer."), Turn.text("A title")])
    op = make_operator(
        dataclasses.replace(world, agent_titles=True), provider, calls=calls, options=options
    )

    async def go():
        await collect(op, "why?")
        if op._titling:
            await asyncio.wait(list(op._titling))

    asyncio.run(go())
    (naming,) = [c for c in calls if c["system"] == TITLE_RULES]
    assert (naming["max_tokens"], naming["run_timeout"]) == (99, 7)


def test_the_test_switch_still_turns_titles_off(world, options):
    provider = FakeProvider([Turn.text("An answer.")], repeat_last=True)
    op = make_operator(world, provider, options=options)  # agent_titles is False in tests
    asyncio.run(collect(op, "why?"))
    assert len(provider.requests) == 1


# ---- checks and investigations
def test_the_check_factory_takes_the_check_limits(world, tmp_path, options):
    options.save(
        {
            "checks.max_steps": 4,
            "checks.max_tokens": 2000,
            "checks.time_limit": 60,
            "checks.max_lookups": 1,
        },
        None,
    )
    calls: list[dict] = []
    factory = investigation_agent_factory(
        config=CONFIG,
        settings=world,
        docker=FakeDocker(),
        started_at=now(),
        host=None,
        make_agent=lambda **kw: calls.append(kw) or object(),
        options=options.current(),
    )
    factory(tmp_path / "scratch.db")
    kw = calls[0]
    assert (kw["max_iterations"], kw["max_tokens"], kw["run_timeout"]) == (4, 2000, 60)
    assert gate_allows(kw["on_tool_call"], "host_overview", 2) == [None, BUDGET_USED]


def logs_call(name, id):
    return {"tool_calls": [{"id": id, "name": "container_logs", "arguments": {"name": name}}]}


def finding(subject, line):
    return {
        "subject": subject,
        "title": f"{subject} is in trouble",
        "diagnosis": "d",
        "log_lines": [line],
        "suggested_fix": "f",
    }


def run_check(settings, opts, docker, script, subjects):
    fake = FakeOpenAI(script=script)
    with serve(fake_app(fake)) as url:
        config = AiConfig(base_url=f"{url}/v1", model="m", instructions="", api_key=KEY)
        factory = investigation_agent_factory(
            config=config,
            settings=settings,
            docker=docker,
            started_at=now(),
            host=None,
            options=opts,
        )
        return asyncio.run(investigate(factory, focus=None, open_findings=[], subjects=subjects))


def test_max_findings_and_the_shortest_evidence_line_come_from_the_options(world, options):
    docker = FakeDocker({"a": [f"{T1} web broke"], "b": [f"{T1} db broke"]})
    script = [
        logs_call("web", "c1"),
        logs_call("db", "c2"),
        {"text": ["Both broke."]},
        {
            "text": [
                json.dumps({"findings": [finding("web", "web broke"), finding("db", "db broke")]})
            ]
        },
    ]
    subjects = ("web", "db", "host")
    # "web broke" is 9 characters: shorter than the default 12, so it is not evidence.
    assert run_check(world, Options.defaults(), docker, script, subjects) == []
    options.save({"checks.max_findings": 1, "checks.min_evidence_line": 5}, None)
    drafts = run_check(world, options.current(), docker, script, subjects)
    assert [d.subject for d in drafts] == ["web"]
    assert docker.max_bytes and set(docker.max_bytes) == {1_000_000}


def test_a_check_time_limit_spans_both_phases(world, options):
    # Below the page's lowest value (10 s), to keep the test short.
    slow = Turn(message=Turn.text("Looked.").message, delay=0.6)
    provider = FakeProvider([slow, slow])
    factory = investigation_agent_factory(
        config=CONFIG,
        settings=world,
        docker=FakeDocker(),
        started_at=now(),
        host=None,
        make_agent=agent_factory(provider),
        options=options.current().replace({"checks.time_limit": timedelta(seconds=1)}),
    )
    with pytest.raises(InvestigationError) as caught:
        asyncio.run(investigate(factory, focus=None, open_findings=[], subjects=("web",)))
    assert caught.value.code == "timeout"


def test_propose_uses_the_check_limits(world, tmp_path, options):
    options.save({"checks.max_steps": 2, "checks.max_lookups": 1}, None)
    calls: list[dict] = []
    provider = FakeProvider([Turn.text("Restart it."), Turn.text(json.dumps({"fix": None}))])
    make = agent_factory(provider, calls)
    factory = investigation_agent_factory(
        config=CONFIG,
        settings=world,
        docker=FakeDocker(),
        started_at=now(),
        host=None,
        make_agent=make,
        options=options.current(),
    )
    assert asyncio.run(propose_fix(factory, {"subject": "web", "title": "t"})) is None
    assert calls[0]["max_iterations"] == 2
    assert gate_allows(calls[0]["on_tool_call"], "host_overview", 2) == [None, BUDGET_USED]


def test_the_runner_builds_each_factory_from_the_current_options(world, options):
    runner = Runner(world, FakeDocker(), CRYPTO_KEY, NOW, start=False, options=options)

    async def go():
        return await runner._factory(CONFIG)

    assert asyncio.run(go()).options == Options.defaults()
    options.save({"checks.max_findings": 2}, None)
    assert asyncio.run(go()).options.checks.max_findings == 2


# ---- fixes
class FakeActions:
    def __init__(self):
        self.calls: list[tuple[str, str, int]] = []

    def run(self, container_id, action, *, stop_timeout):
        self.calls.append((container_id, action, stop_timeout))
        return "Restarted."

    def own_id(self):
        return "own"


def make_fix(db_path) -> int:
    conn = connect(db_path)
    try:
        found = upsert_finding(
            conn,
            FindingDraft("web", "Web is stuck", "d", "f", ()),
            key="web",
            trigger="watch",
            now=NOW,
        )
        fid = fixes_store.propose(
            conn,
            found,
            FixDraft("container", "Restart web.", "Restart web."),
            target_id="c1",
            target_name="web",
            now=NOW,
        )
        fixes_store.decide(conn, fid, "approved", NOW)
        return fid
    finally:
        conn.close()


def run_fix(settings, options, provider, actions, calls):
    ex = Executor(
        settings, FakeDocker(), actions, b"k", NOW, agent_factory(provider, calls), None, options
    )

    async def go():
        await ex.start(make_fix(settings.db_path), CONFIG)
        await asyncio.wait([ex._task])

    asyncio.run(go())


def test_fix_limits_take_effect_on_the_next_fix(settings, db_path, options):
    actions = FakeActions()
    calls: list[dict] = []
    act = Turn.tool("container_action", {"action": "restart"})
    run_fix(settings, options, FakeProvider([act, Turn.text("Done.")]), actions, calls)
    options.save(
        {
            "fixes.max_steps": 5,
            "fixes.max_actions": 1,
            "fixes.max_reads": 2,
            "fixes.max_tokens": 1500,
            "fixes.time_limit": 120,
            "fixes.docker_stop_timeout": 12,
        },
        None,
    )
    run_fix(settings, options, FakeProvider([act, Turn.text("Done.")]), actions, calls)
    first, second = calls
    assert (first["max_iterations"], first["max_tokens"], first["run_timeout"]) == (30, 4096, 600)
    assert first["tool_timeout"] == 80  # the default, above 2 x 30 s + 20 s: no clamp
    assert (second["max_iterations"], second["max_tokens"], second["run_timeout"]) == (5, 1500, 120)
    gate = second["on_tool_call"]
    # The run used its one action already: another is refused.
    assert gate_allows(gate, "container_action", 1) == [BUDGET_USED]
    assert gate_allows(gate, "host_overview", 3) == [None, None, BUDGET_USED]
    assert [c[2] for c in actions.calls] == [30, 12]


def test_a_tool_time_limit_above_the_clamp_is_kept(settings, db_path, options):
    options.save({"fixes.tool_time_limit": 300, "fixes.docker_stop_timeout": 60}, None)
    calls: list[dict] = []
    run_fix(settings, options, FakeProvider([Turn.text("Nothing to do.")]), FakeActions(), calls)
    assert calls[0]["tool_timeout"] == 300


def test_the_tool_time_limit_outlasts_a_docker_stop(settings, db_path, options):
    options.save({"fixes.tool_time_limit": 10, "fixes.docker_stop_timeout": 60}, None)
    calls: list[dict] = []
    provider = FakeProvider([Turn.text("Nothing to do.")])
    run_fix(settings, options, provider, FakeActions(), calls)
    # Docker may wait the stop timeout, then the client its own timeout (stop + 10 s) on top.
    assert calls[0]["tool_timeout"] == 2 * 60 + 20


# ---- tools
def test_tool_caps_come_from_the_options(db_path, world):
    docker = FakeDocker({"a": [f"{T1} line {i:04d}" for i in range(500)]})
    opts = Options.defaults().replace(
        {"tools.max_log_lines": 20, "tools.max_log_bytes": 20_000, "tools.max_chars": 1000}
    )
    tools = {
        t.name: t for t in build_tools(db_path, docker, interval=15, started_at=now(), options=opts)
    }
    text = tools["container_logs"]("web", lines=300)
    assert docker.calls == [("a", 20)] and docker.max_bytes == [20_000]
    assert len(text) <= 1000
    opts = Options.defaults().replace({"tools.max_containers": 1})
    tools = {
        t.name: t for t in build_tools(db_path, docker, interval=15, started_at=now(), options=opts)
    }
    listed = tools["list_containers"]()
    assert (listed["total"], listed["shown"]) == (2, 1)
