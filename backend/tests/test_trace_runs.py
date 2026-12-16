"""Tracing agent runs: which runs record spans, where they go, and how they name their run."""

import asyncio
import dataclasses
import json
import sqlite3
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from logpose import Tracing

from tests.agent_helpers import (
    API_KEY,
    FakeDocker,
    FakeProvider,
    Turn,
    agent_factory,
    collect,
    make_operator,
    save_config,
)
from tests.helpers import listing, now, obs
from tests.test_fix_execute import CONFIG as FIX_CONFIG
from tests.test_fix_execute import FakeActions, make_fix, outcome, run_to_end
from vegapunk.ai.store import AiConfig
from vegapunk.db import connect
from vegapunk.fixes.execute import Executor
from vegapunk.fixes.propose import propose_fix
from vegapunk.runs.recorder import RunRecorder
from vegapunk.trace.runs import run_database, run_labels
from vegapunk.trace.store import TraceSettings, save_trace
from vegapunk.watch.investigate import investigate, investigation_agent_factory

KEY = Fernet.generate_key()
CONFIG = AiConfig(base_url="https://x.example/v1", model="m", instructions="", api_key=API_KEY)
TRACING = Tracing(capture_content=True, service_name="vegapunk")


def turn_on(db_path: Path, **over) -> None:
    conn = connect(db_path)
    try:
        save_trace(conn, KEY, TraceSettings(enabled=True, **over))
    finally:
        conn.close()


def spans(path: Path) -> list[dict]:
    if not path.exists():
        return []
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        has = conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'logpose_spans'").fetchone()
        if not has:
            return []
        rows = conn.execute("SELECT * FROM logpose_spans ORDER BY start_ns").fetchall()
        return [dict(r) | {"attributes": json.loads(r["attributes"])} for r in rows]
    finally:
        conn.close()


def roots(found: list[dict]) -> list[dict]:
    return [s for s in found if s["parent_span_id"] is None]


def run_ids(db_path: Path, kind: str) -> list[int]:
    conn = connect(db_path)
    try:
        rows = conn.execute("SELECT id FROM agent_runs WHERE kind = ? ORDER BY id", (kind,))
        return [r["id"] for r in rows]
    finally:
        conn.close()


@pytest.fixture
def world(settings, db_path):
    save_config(settings)
    conn = connect(db_path)
    listing(conn, now(), obs("a", "web"))
    conn.close()
    return settings


# ---- the labels
def test_labels_name_the_run_only_while_traced():
    assert run_labels(None, 7, "chat") == {}
    got = run_labels(TRACING, 7, "check", 2)
    assert got["run_id"].startswith("vegapunk-run-7-2-")
    assert got["metadata"] == {"vegapunk.kind": "check", "vegapunk.run_id": "7"}
    assert run_labels(TRACING, 7, "check")["run_id"] != got["run_id"]
    assert run_labels(TRACING, None, "fix") == {"metadata": {"vegapunk.kind": "fix"}}


def test_run_database_is_scratch_unless_traced(settings):
    with run_database(None, settings, "vegapunk-check-") as scratch:
        assert scratch.name == "logpose.db" and scratch.parent != settings.data_dir
        kept = scratch.parent
    assert not kept.exists()
    with run_database(TRACING, settings, "vegapunk-check-") as path:
        assert path == settings.traces_path


# ---- chat: spans in conversations.db
def test_a_traced_chat_keeps_its_spans_beside_the_chat(world):
    turn_on(world.db_path)
    provider = FakeProvider([Turn.tool("list_containers"), Turn.text("All fine.")])
    asyncio.run(collect(make_operator(world, provider), "How is web?"))
    found = spans(world.conversations_path)
    assert found and not world.traces_path.exists()
    (root,) = roots(found)
    (rid,) = run_ids(world.db_path, "chat")
    assert root["run_id"].startswith(f"vegapunk-run-{rid}-1-")
    assert root["session_id"]
    attrs = root["attributes"]
    assert attrs["logpose.metadata.vegapunk.run_id"] == str(rid)
    assert attrs["logpose.metadata.vegapunk.kind"] == "chat"
    # content is on: the question is in the trace, and the API key never is
    text = json.dumps(found)
    assert "How is web?" in text and API_KEY not in text


def test_content_off_keeps_prompts_out(world):
    turn_on(world.db_path, capture_content=False)
    provider = FakeProvider([Turn.text("All fine.")])
    asyncio.run(collect(make_operator(world, provider), "How is web?"))
    found = spans(world.conversations_path)
    assert found and "How is web?" not in json.dumps(found)


def test_an_untraced_chat_records_no_spans(world):
    calls: list[dict] = []
    provider = FakeProvider([Turn.text("All fine.")])
    asyncio.run(collect(make_operator(world, provider, calls=calls), "How is web?"))
    assert spans(world.conversations_path) == []
    assert calls[0]["tracing"] is None


# ---- checks, investigations and proposals: spans in traces.db
def factory(settings, provider, tracing, calls=None):
    return investigation_agent_factory(
        config=CONFIG,
        settings=settings,
        docker=FakeDocker({"a": ["2026-11-27T10:00:01Z started"]}),
        started_at=now(),
        host=None,
        make_agent=agent_factory(provider, calls),
        tracing=tracing,
    )


def check(settings, tracing, kind="check", calls=None):
    provider = FakeProvider(
        [
            Turn.tool("container_logs", {"name": "web"}),
            Turn.text("Notes: nothing wrong."),
            Turn.text(json.dumps({"findings": []})),
        ]
    )

    async def go():
        async with RunRecorder(settings.db_path, kind, model="m") as rec:
            await investigate(
                factory(settings, provider, tracing, calls),
                focus=None,
                open_findings=[],
                subjects=["web"],
                recorder=rec,
            )
            return rec.run_id

    return asyncio.run(go())


def test_a_traced_check_writes_both_phases_to_traces_db(world):
    rid = check(world, TRACING)
    found = spans(world.traces_path)
    phases = roots(found)
    assert [r["run_id"].rsplit("-", 1)[0] for r in phases] == [
        f"vegapunk-run-{rid}-1",
        f"vegapunk-run-{rid}-2",
    ]
    assert all(r["attributes"]["logpose.metadata.vegapunk.kind"] == "check" for r in phases)
    assert spans(world.conversations_path) == []
    # no session is kept there: only spans and run records
    conn = sqlite3.connect(world.traces_path)
    try:
        assert conn.execute("SELECT COUNT(*) FROM logpose_sessions").fetchone()[0] == 0
    finally:
        conn.close()


def test_an_untraced_check_keeps_its_scratch_database(world):
    calls: list[dict] = []
    check(world, None, calls=calls)
    assert not world.traces_path.exists()
    assert calls[0]["tracing"] is None
    assert not Path(calls[0]["db_path"]).exists()  # the scratch folder is gone


def test_a_traced_proposal_is_labelled_a_proposal(world):
    provider = FakeProvider([Turn.text("Notes."), Turn.text(json.dumps({"fix": None}))])
    finding = {"id": 1, "subject": "web", "title": "t", "diagnosis": "d", "status": "open"}

    async def go():
        async with RunRecorder(world.db_path, "proposal", model="m") as rec:
            await propose_fix(factory(world, provider, TRACING), finding, recorder=rec)
            return rec.run_id

    rid = asyncio.run(go())
    phases = roots(spans(world.traces_path))
    assert len(phases) == 2
    assert {r["attributes"]["logpose.metadata.vegapunk.kind"] for r in phases} == {"proposal"}
    assert {r["attributes"]["logpose.metadata.vegapunk.run_id"] for r in phases} == {str(rid)}


def test_the_runner_reads_tracing_fresh_for_each_check(world):
    from tests.test_fix_propose import make_runner

    runner = make_runner(world, FakeProvider([]))

    async def tracing_now():
        return (await runner._factory(CONFIG)).tracing

    assert asyncio.run(tracing_now()) is None
    turn_on(world.db_path, capture_content=False)
    got = asyncio.run(tracing_now())
    assert got == Tracing(capture_content=False, service_name="vegapunk")


# ---- fixes: spans in traces.db
def run_fix(settings, calls=None):
    fid = make_fix(settings.db_path)
    provider = FakeProvider(
        [
            Turn.tool("container_action", {"action": "restart"}),
            Turn.text("Restarted web."),
            outcome("applied"),
        ]
    )
    ex = Executor(
        settings,
        FakeDocker(),
        FakeActions(),
        b"unused",
        now(),
        agent_factory(provider, calls),
        None,
    )
    asyncio.run(run_to_end(ex, fid))


def test_a_traced_fix_writes_its_run_and_outcome_question_to_traces_db(settings, db_path):
    turn_on(db_path)
    run_fix(settings)
    (rid,) = run_ids(db_path, "fix")
    phases = roots(spans(settings.traces_path))
    assert [r["run_id"].rsplit("-", 1)[0] for r in phases] == [
        f"vegapunk-run-{rid}-1",
        f"vegapunk-run-{rid}-2",
    ]
    assert {r["attributes"]["logpose.metadata.vegapunk.kind"] for r in phases} == {"fix"}
    assert FIX_CONFIG.api_key not in json.dumps(spans(settings.traces_path))


def test_an_untraced_fix_keeps_its_scratch_database(settings, db_path):
    calls: list[dict] = []
    run_fix(settings, calls)
    assert calls[0]["tracing"] is None and not settings.traces_path.exists()


# ---- never traced
def test_titles_never_trace(world):
    turn_on(world.db_path)
    calls: list[dict] = []
    titled = dataclasses.replace(world, agent_titles=True)
    provider = FakeProvider([Turn.text("All fine."), Turn.text("Web health")])
    op = make_operator(titled, provider, calls=calls)

    async def go():
        await collect(op, "How is web?")
        if op._titling:
            await asyncio.wait(list(op._titling))

    asyncio.run(go())
    assert len(calls) == 2
    assert calls[0]["tracing"] is not None  # the answer
    assert calls[1]["tracing"] is None  # the title
    assert len(roots(spans(world.conversations_path))) == 1


def test_evals_never_trace(tmp_path):
    """An eval builds its factory without tracing: its run never records a span."""
    from tests.test_evals import by_name, correct_missing_config, source
    from vegapunk.evals.run import run_once

    calls: list[dict] = []
    provider = FakeProvider(correct_missing_config())
    attempt = asyncio.run(
        run_once(
            by_name("missing-config"),
            source(),
            tmp_path / "run",
            make_agent=agent_factory(provider, calls),
        )
    )
    assert attempt.error is None
    assert calls[0]["tracing"] is None
    assert not (tmp_path / "run" / "traces.db").exists()
