"""Recording agent runs as they happen: every run ends with an outcome, usage is summed across
phases, secrets never reach the record, and a failure to record never breaks a run."""

import asyncio
import dataclasses
import json
import logging
import threading
import time

import pytest
from logpose import AuthError, RunEnd, RunTimeoutError, ToolCall, ToolResult, TurnEnd
from logpose.events import RunResult
from logpose.messages import Usage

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
from tests.test_fix_execute import CONFIG as FIX_CONFIG
from tests.test_fix_execute import FakeActions, make_fix
from tests.test_fix_execute import executor as fix_executor
from tests.test_watch_runner import RESTART, Clock
from vegapunk.ai.store import AiConfig
from vegapunk.db import connect
from vegapunk.runs import recorder as recorder_module
from vegapunk.runs import store
from vegapunk.runs.recorder import (
    BUFFER_CAP,
    CANCELLED,
    PROBLEM,
    TIMED_OUT,
    RunRecorder,
    context_of,
    usage_of,
)
from vegapunk.watch import findings, rules
from vegapunk.watch.investigate import (
    InvestigationError,
    investigate,
    investigation_agent_factory,
)
from vegapunk.watch.runner import Runner

SECRET = "sk-abcdefghijklmnopqrstuvwxyz0123"
CONFIG = AiConfig(base_url="https://x.example/v1", model="gpt-test", instructions="", api_key="k")
U1 = Usage(input_tokens=100, output_tokens=10, cache_read_input_tokens=40, reasoning_tokens=3)
U2 = Usage(input_tokens=200, output_tokens=20, cache_creation_input_tokens=5)
U3 = Usage(input_tokens=300, output_tokens=30)


def runs(db_path) -> list[dict]:
    conn = connect(db_path)
    try:
        return [store.get_run(conn, r["id"]) for r in store.list_runs(conn, limit=500)]
    finally:
        conn.close()


def only_run(db_path) -> dict:
    (run,) = runs(db_path)
    return run


def kinds(run) -> list[str]:
    return [e["kind"] for e in run["events"]]


def with_usage(turn: Turn, usage: Usage) -> Turn:
    return dataclasses.replace(turn, usage=usage)


# ---- the recorder on its own
def test_a_run_that_ends_normally_is_done(db_path):
    async def go():
        async with RunRecorder(db_path, "check", model="m") as rec:
            rec.add("notes", "Looked at web.")
        return rec

    rec = asyncio.run(go())
    run = only_run(db_path)
    assert run["id"] == rec.run_id
    assert (run["outcome"], run["error"], run["model"]) == ("done", None, "m")
    assert run["finished_at"] and kinds(run) == ["notes"]


def test_a_run_cancelled_while_saving_keeps_its_events_in_order(db_path, monkeypatch):
    """A save under way when the run is cancelled finishes first; the events after it and the
    end of the run come after it, in order."""
    real, real_finish = store.add_events, store.finish_run
    entered = threading.Event()
    order: list[str] = []

    def slow(conn, run_id, events, **kwargs):
        if not entered.is_set():
            entered.set()
            time.sleep(0.3)  # the run is cancelled while this write is in its thread
        real(conn, run_id, events, **kwargs)
        order.append("events")

    def finish(*args, **kwargs):
        real_finish(*args, **kwargs)
        order.append("finish")

    monkeypatch.setattr(recorder_module.store, "add_events", slow)
    monkeypatch.setattr(recorder_module.store, "finish_run", finish)

    async def go():
        rec = RunRecorder(db_path, "check", model="m")

        async def run():
            async with rec:
                rec.add("request", "first")
                await rec.flush()
                rec.add("notes", "never reached")

        task = asyncio.create_task(run())
        while not entered.is_set():
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())
    run = only_run(db_path)
    assert run["outcome"] == "cancelled"
    assert [(e["position"], e["text"]) for e in run["events"]] == [(0, "first")]
    assert order == ["events", "finish"]


@pytest.mark.parametrize(
    "error,outcome,message",
    [
        (TimeoutError(), "timeout", TIMED_OUT),
        (RunTimeoutError("slow", [], 1), "timeout", TIMED_OUT),
        (RuntimeError(f"log text {SECRET}"), "failed", PROBLEM),
    ],
)
def test_a_run_that_raises_still_ends(db_path, error, outcome, message):
    async def go():
        async with RunRecorder(db_path, "investigation", model="m") as rec:
            rec.add("tool_call", "{}", "container_logs")
            raise error

    with pytest.raises(type(error)):
        asyncio.run(go())
    run = only_run(db_path)
    assert (run["outcome"], run["error"]) == (outcome, message)
    assert run["finished_at"] and kinds(run) == ["tool_call"]  # flushed at the end


def test_a_cancelled_run_still_ends(db_path):
    async def go():
        started = asyncio.Event()

        async def work():
            async with RunRecorder(db_path, "fix", model="m") as rec:
                rec.add("tool_call", "{}", "container_details")
                started.set()
                await asyncio.sleep(3600)

        task = asyncio.create_task(work())
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())
    run = only_run(db_path)
    assert (run["outcome"], run["error"]) == ("cancelled", CANCELLED)
    assert run["finished_at"] and kinds(run) == ["tool_call"]


def test_a_set_outcome_wins_even_when_cancelled(db_path):
    async def go():
        async with RunRecorder(db_path, "fix", model="m") as rec:
            rec.set_outcome("stopped", "Stopped by the administrator.")
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(go())
    assert only_run(db_path)["outcome"] == "stopped"


def test_finish_counts_once(db_path):
    async def go():
        rec = RunRecorder(db_path, "check", model="m")
        await rec.start()
        await rec.finish("failed", "first")
        await rec.finish("done")

    asyncio.run(go())
    assert (only_run(db_path)["outcome"], only_run(db_path)["error"]) == ("failed", "first")


def slow_events(monkeypatch, entered):
    real = store.add_events

    def slow(conn, run_id, events, **kw):
        entered.set()
        time.sleep(0.3)
        real(conn, run_id, events, **kw)

    monkeypatch.setattr(store, "add_events", slow)


@pytest.mark.parametrize("cancels", [1, 3])
def test_a_cancellation_during_the_last_flush_still_ends_the_run(db_path, monkeypatch, cancels):
    entered = threading.Event()
    slow_events(monkeypatch, entered)

    async def go():
        async def work():
            async with RunRecorder(db_path, "fix", model="m") as rec:
                rec.add("tool_call", "{}", "container_details")

        task = asyncio.create_task(work())
        while not entered.is_set():
            await asyncio.sleep(0.01)
        for _ in range(cancels):  # cancelled while the final flush writes, maybe repeatedly
            task.cancel()
            await asyncio.sleep(0.02)
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())
    run = only_run(db_path)
    assert run["finished_at"] and run["outcome"] == "done"
    assert kinds(run) == ["tool_call"]


def test_a_cancellation_during_the_start_insert_still_ends_the_run(db_path, monkeypatch):
    entered = threading.Event()
    real = store.start_run

    def slow(*a, **kw):
        entered.set()
        time.sleep(0.3)
        return real(*a, **kw)

    monkeypatch.setattr(store, "start_run", slow)

    async def go():
        async def work():
            async with RunRecorder(db_path, "fix", model="m"):
                pass

        task = asyncio.create_task(work())
        while not entered.is_set():
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())
    run = only_run(db_path)
    assert run["finished_at"] and run["outcome"] == "cancelled"


def test_events_past_the_cap_are_counted_not_buffered(db_path):
    async def go():
        async with RunRecorder(db_path, "check", model="m") as rec:
            for i in range(store.MAX_EVENTS + 50):
                rec.add("tool_call", str(i), "x")
            assert len(rec._buffer) == store.STEPS_CAP
            await rec.flush()
            for _ in range(25):
                rec.add("tool_call", "more", "x")
            assert rec._buffer == []
            rec.add("notes", "what I found")  # room is kept for how the run ended
            rec.add("answer", "the answer")

    asyncio.run(go())
    events = only_run(db_path)["events"]
    assert len(events) == store.STEPS_CAP + 3
    assert [e["kind"] for e in events[-3:-1]] == ["notes", "answer"]
    assert events[-1]["text"] == "… 85 more events not kept"


def test_a_huge_text_is_held_at_64_kb_and_a_key_inside_is_still_redacted(db_path):
    key = "-----BEGIN PRIVATE KEY-----\n" + "A" * 30_000 + "\n-----END PRIVATE KEY-----"

    async def go():
        async with RunRecorder(db_path, "check", model="m") as rec:
            rec.add("tool_result", "x" * 1_000_000, "container_logs")
            rec.add("tool_result", f"start\n{key}\nend", "container_logs")
            assert len(rec._buffer[0].text) == BUFFER_CAP == 65_536

    asyncio.run(go())
    big, secret = only_run(db_path)["events"]
    assert len(big["text"]) <= store.RESULT_CAP
    assert "AAAA" not in secret["text"] and secret["text"].endswith("end")


def test_usage_sums_turns_and_takes_each_phases_own_total(db_path):
    rec = RunRecorder(db_path, "check", model="m")
    rec.observe(TurnEnd(stop_reason="tool_use", usage=U1))
    rec.observe(TurnEnd(stop_reason="end_turn", usage=U2))
    # The phase's own total (here larger: it also counts what was not a turn) replaces its turns.
    total = U1 + U2 + Usage(input_tokens=7)
    rec.observe(RunEnd(result=RunResult(text="", messages=[], usage=total, stop_reason="end_turn")))
    rec.observe(TurnEnd(stop_reason="end_turn", usage=U3))  # a second phase, cut short
    usage = rec.usage
    assert usage.requests == 3
    assert usage.input_tokens == 100 + 200 + 5 + 7 + 300  # cache writes count as input
    assert usage.output_tokens == 60
    assert usage.cached_tokens == 40 and usage.reasoning_tokens == 3


def test_usage_of_nothing():
    assert usage_of(None, 2).requests == 2 and usage_of(None).input_tokens == 0


def test_a_result_is_named_by_its_call_and_a_failed_one_says_so(db_path):
    async def go():
        async with RunRecorder(db_path, "check", model="m") as rec:
            rec.observe(ToolCall(id="1", name="container_logs", input={"name": "web", "n": 1}))
            rec.observe(ToolResult(id="1", name="", content="no such container", is_error=True))

    asyncio.run(go())
    call, result = only_run(db_path)["events"]
    assert (call["name"], json.loads(call["text"])) == ("container_logs", {"n": 1, "name": "web"})
    assert (result["kind"], result["name"]) == ("tool_result", "container_logs")
    assert result["text"] == "Failed: no such container"


def test_usage_only_runs_keep_no_events(db_path):
    async def go():
        async with RunRecorder(db_path, "chat", model="m", keep_events=False) as rec:
            rec.observe(ToolCall(id="1", name="container_logs", input={}))
            rec.observe(TurnEnd(stop_reason="end_turn", usage=U3))

    asyncio.run(go())
    run = only_run(db_path)
    assert run["events"] == [] and run["input_tokens"] == 300 and run["requests"] == 1


def test_a_recorder_that_cannot_write_never_breaks_the_run(tmp_path, caplog):
    async def go():
        async with RunRecorder(tmp_path / "missing" / "v.db", "check", model="m") as rec:
            rec.add("notes", "x")
            await rec.flush()
            return "the run's own result"

    with caplog.at_level(logging.WARNING):
        assert asyncio.run(go()) == "the run's own result"
    assert "Could not record an agent run (start: OperationalError)" in caplog.text


def test_a_failed_batch_is_logged_by_type_and_the_run_still_ends(db_path, monkeypatch, caplog):
    def broken(conn, run_id, events, **kw):
        raise RuntimeError(f"text with {SECRET}")

    monkeypatch.setattr(store, "add_events", broken)

    async def go():
        async with RunRecorder(db_path, "check", model="m") as rec:
            rec.add("notes", "x")

    with caplog.at_level(logging.WARNING):
        asyncio.run(go())
    assert only_run(db_path)["outcome"] == "done"
    assert "events: RuntimeError" in caplog.text and SECRET not in caplog.text


def test_a_bad_event_is_logged_not_raised(db_path, monkeypatch, caplog):
    def broken(*args, **kwargs):
        raise TypeError("not JSON")

    monkeypatch.setattr(recorder_module.json, "dumps", broken)
    rec = RunRecorder(db_path, "check", model="m")
    with caplog.at_level(logging.WARNING):
        rec.observe(ToolCall(id="1", name="x", input={}))
    assert "Could not record an agent run event (TypeError)" in caplog.text


# ---- investigations: both phases in one record
def report(*items) -> Turn:
    return Turn.text(json.dumps({"findings": list(items)}))


def factory(settings, provider, opts=None):
    return investigation_agent_factory(
        config=CONFIG,
        settings=settings,
        docker=FakeDocker({"a": ["2026-11-27T10:00:01Z password=" + SECRET]}),
        started_at=now(),
        host=None,
        make_agent=agent_factory(provider),
        options=opts,
    )


@pytest.fixture
def world(settings, db_path):
    conn = connect(db_path)
    listing(conn, now(), obs("a", "web"))
    conn.close()
    save_config(settings, model="gpt-test")
    return settings


def test_both_phases_are_recorded_with_their_usage_summed(world):
    provider = FakeProvider(
        [
            with_usage(Turn.tool("container_logs", {"name": "web"}), U1),
            with_usage(Turn.text(f"Notes: web logged a key {SECRET}."), U2),
            with_usage(report(), U3),
        ]
    )

    async def go():
        async with RunRecorder(world.db_path, "check", model="gpt-test") as rec:
            return await investigate(
                factory(world, provider),
                focus=None,
                open_findings=[],
                subjects=["web"],
                recorder=rec,
            )

    assert asyncio.run(go()) == []
    run = only_run(world.db_path)
    assert kinds(run) == ["request", "tool_call", "tool_result", "notes", "request", "answer"]
    assert run["tool_calls"] == 1
    text = json.dumps(run["events"])
    assert SECRET not in text and "[redacted]" in text
    assert run["events"][3]["text"].startswith("Notes: web logged a key")
    assert json.loads(run["events"][5]["text"]) == {"findings": []}
    assert run["requests"] == 3
    assert run["input_tokens"] == 100 + 205 + 300 and run["output_tokens"] == 60
    assert run["cached_tokens"] == 40 and run["outcome"] == "done"


def test_a_check_saves_its_events_while_it_runs(world):
    """The page shows a running check's steps: they are in the database before it ends."""
    seen: list[list[str]] = []

    class Peeking(FakeProvider):
        async def stream(self, req):
            # Before each request after the first: what a reader would see now.
            if self.requests:
                seen.append(kinds(only_run(world.db_path)))
            async for event in super().stream(req):
                yield event

    provider = Peeking(
        [Turn.tool("container_logs", {"name": "web"}), Turn.text("Notes."), report()]
    )

    async def go():
        async with RunRecorder(world.db_path, "check", model="gpt-test") as rec:
            await investigate(
                factory(world, provider),
                focus=None,
                open_findings=[],
                subjects=["web"],
                recorder=rec,
            )

    asyncio.run(go())
    assert seen[0] == ["request", "tool_call", "tool_result"]
    assert only_run(world.db_path)["outcome"] == "done"


def test_an_investigation_error_is_recorded_as_an_event(world):
    provider = FakeProvider([Turn.fail(AuthError("no"))])

    async def go():
        async with RunRecorder(world.db_path, "check", model="gpt-test") as rec:
            with pytest.raises(InvestigationError):
                await investigate(
                    factory(world, provider),
                    focus=None,
                    open_findings=[],
                    subjects=["web"],
                    recorder=rec,
                )

    asyncio.run(go())
    run = only_run(world.db_path)
    assert kinds(run) == ["request", "error"]
    assert run["events"][1]["text"] == "Your AI provider rejected the API key."


def test_hundreds_of_tool_calls_stay_within_the_cap(world):
    calls = [Turn.tool("list_containers", {}) for _ in range(150)]
    provider = FakeProvider([*calls, Turn.text("done"), report()])
    opts = factory(world, provider).options.replace(
        {"checks.max_steps": 200, "checks.max_lookups": 200}
    )

    async def go():
        async with RunRecorder(world.db_path, "check", model="gpt-test") as rec:
            await investigate(
                factory(world, provider, opts),
                focus=None,
                open_findings=[],
                subjects=["web"],
                recorder=rec,
            )

    asyncio.run(go())
    run = only_run(world.db_path)
    # 304 in all: 190 steps, then the notes and the answer in the room kept for them.
    assert len(run["events"]) == store.STEPS_CAP + 3
    assert [e["kind"] for e in run["events"][-3:-1]] == ["notes", "answer"]
    assert run["events"][-1]["text"] == "… 112 more events not kept"
    assert run["requests"] == 152


# ---- each kind of run, recorded where it belongs
def finding_report(subject="web"):
    item = {
        "subject": subject,
        "title": "Web restarts",
        "diagnosis": "It keeps crashing.",
        "log_lines": [],
        "suggested_fix": "Look at its config.",
    }
    return report(item)


def make_runner(settings, provider, clock=None):
    return Runner(
        settings,
        FakeDocker(),
        CRYPTO_KEY,
        now(),
        make_agent=agent_factory(provider),
        clock=clock or Clock(),
        start=False,
    )


def test_an_investigation_is_linked_to_its_finding(world, monkeypatch):
    monkeypatch.setattr(rules, "evaluate", lambda conn, now, interval=15, **kw: [RESTART])
    provider = FakeProvider([with_usage(Turn.text("Notes."), U1), with_usage(finding_report(), U2)])
    asyncio.run(make_runner(world, provider).tick())
    run = only_run(world.db_path)
    conn = connect(world.db_path)
    try:
        (finding,) = findings.list_findings(conn, status="open", query=None)
    finally:
        conn.close()
    assert (run["kind"], run["subject"], run["model"]) == ("investigation", "web", "gpt-test")
    assert run["finding_id"] == finding["id"] and run["outcome"] == "done"
    assert run["requests"] == 2 and run["input_tokens"] == 305


def test_a_failed_investigation_ends_failed(world, monkeypatch):
    monkeypatch.setattr(rules, "evaluate", lambda conn, now, interval=15, **kw: [RESTART])
    provider = FakeProvider([Turn.fail(RunTimeoutError("slow", [], 1))])
    asyncio.run(make_runner(world, provider).tick())
    run = only_run(world.db_path)
    assert (run["kind"], run["outcome"]) == ("investigation", "timeout")
    assert run["error"] == "The check took too long."
    assert kinds(run) == ["request", "error"]


def test_a_check_started_now_is_a_check_run_marked_on_demand(world):
    provider = FakeProvider([Turn.text("Nothing wrong."), report()])

    async def go():
        r = make_runner(world, provider)
        assert await r.run_check_now()
        await asyncio.wait([r._check_task])

    asyncio.run(go())
    run = only_run(world.db_path)
    assert (run["kind"], run["finding_id"], run["subject"], run["outcome"]) == (
        "check",
        None,
        None,
        "done",
    )
    # "Run check now", not the daily schedule: the Findings page names them apart.
    assert run["on_demand"] is True


def add_finding(settings):
    draft = findings.FindingDraft("web", "Web is stuck", "It stopped answering.", "Restart.", ())
    conn = connect(settings.db_path)
    try:
        return findings.upsert_finding(conn, draft, key="k:web", trigger="watch", now=now())
    finally:
        conn.close()


def test_a_proposal_is_recorded_for_its_finding(world):
    finding_id = add_finding(world)
    fix = {"kind": "container", "summary": "Restart web.", "prompt": "Restart `web`."}
    provider = FakeProvider([Turn.text("Notes."), Turn.text(json.dumps({"fix": fix}))])

    async def go():
        r = make_runner(world, provider)
        assert await r.propose_fix_now(finding_id)
        await asyncio.wait([r._propose_task])

    asyncio.run(go())
    run = only_run(world.db_path)
    assert (run["kind"], run["finding_id"], run["subject"], run["outcome"]) == (
        "proposal",
        finding_id,
        "web",
        "done",
    )
    assert kinds(run) == ["request", "notes", "request", "answer"]


def test_a_failed_proposal_is_recorded_failed(world):
    finding_id = add_finding(world)
    provider = FakeProvider([Turn.fail(AuthError("no"))])

    async def go():
        r = make_runner(world, provider)
        assert await r.propose_fix_now(finding_id)
        await asyncio.wait([r._propose_task])

    asyncio.run(go())
    run = only_run(world.db_path)
    assert (run["kind"], run["outcome"]) == ("proposal", "failed")
    assert run["error"] == "Your AI provider rejected the API key."


def fix_run(settings, db_path, turns, actions=None):
    fid = make_fix(db_path)

    async def go():
        ex = fix_executor(settings, FakeProvider(turns), actions or FakeActions())
        await ex.start(fid, FIX_CONFIG)
        await asyncio.wait([ex._task])

    asyncio.run(go())
    return fid


def test_a_fix_saves_its_events_while_it_runs(settings, db_path):
    """The Fix panel's run shows each step as the executor takes it."""
    seen: list[list[str]] = []

    class Peeking(FakeProvider):
        async def stream(self, req):
            if self.requests:
                seen.append(kinds(only_run(db_path)))
            async for event in super().stream(req):
                yield event

    fid = make_fix(db_path)
    turns = [Turn.tool("container_action", {"action": "restart"}), Turn.text("Restarted web.")]

    async def go():
        ex = fix_executor(settings, Peeking(turns), FakeActions())
        await ex.start(fid, FIX_CONFIG)
        await asyncio.wait([ex._task])

    asyncio.run(go())
    assert seen[0] == ["request", "tool_call", "tool_result"]
    assert only_run(db_path)["outcome"] == "done"


def test_a_fix_is_recorded_with_its_fix_and_finding(settings, db_path):
    turns = [
        with_usage(Turn.tool("container_action", {"action": "restart"}), U1),
        with_usage(Turn.text("Restarted web."), U2),
        Turn.text(json.dumps({"outcome": "applied", "reason": "It runs."})),
    ]
    fid = fix_run(settings, db_path, turns)
    run = only_run(db_path)
    conn = connect(db_path)
    try:
        finding_id = conn.execute("SELECT finding_id FROM fixes WHERE id = ?", (fid,)).fetchone()[0]
    finally:
        conn.close()
    assert (run["kind"], run["fix_id"], run["finding_id"], run["subject"]) == (
        "fix",
        fid,
        finding_id,
        "web",
    )
    assert (run["outcome"], run["error"], run["model"]) == ("done", None, "m")
    # the report, then the outcome asked for after it
    assert kinds(run) == ["request", "tool_call", "tool_result", "answer", "request", "answer"]
    assert run["requests"] == 3


def test_a_fix_with_no_action_is_recorded_failed(settings, db_path):
    fix_run(settings, db_path, [Turn.text("All good, nothing to do.")])
    run = only_run(db_path)
    assert run["outcome"] == "failed" and run["error"].startswith("No action was carried out.")


def test_a_fix_that_times_out_is_recorded_as_a_timeout(settings, db_path):
    fix_run(settings, db_path, [Turn.fail(RunTimeoutError("slow", [], 600))])
    assert only_run(db_path)["outcome"] == "timeout"


def test_a_stopped_fix_is_recorded_stopped(settings, db_path):
    fid = make_fix(db_path)
    provider = FakeProvider([Turn.hang()])

    async def go():
        ex = fix_executor(settings, provider)
        await ex.start(fid, FIX_CONFIG)
        while not provider.requests:
            await asyncio.sleep(0.01)
        assert await ex.stop(fid)

    asyncio.run(go())
    run = only_run(db_path)
    assert run["outcome"] == "stopped" and run["finished_at"]


def test_a_fix_cancelled_at_shutdown_is_recorded_cancelled(settings, db_path):
    fid = make_fix(db_path)
    provider = FakeProvider([Turn.hang()])

    async def go():
        ex = fix_executor(settings, provider)
        await ex.start(fid, FIX_CONFIG)
        while not provider.requests:
            await asyncio.sleep(0.01)
        await ex.shutdown()

    asyncio.run(go())
    assert only_run(db_path)["outcome"] == "cancelled"


@pytest.fixture
def chat_world(settings, db_path):
    save_config(settings, model="chat-model")
    return dataclasses.replace(settings, agent_titles=True)


def test_a_chat_answer_and_its_title_record_usage_only(chat_world):
    provider = FakeProvider(
        [
            with_usage(Turn.tool("list_containers", {}), U1),
            with_usage(Turn.text("Two containers run."), U2),
            with_usage(Turn.text("Running containers"), U3),  # the title
        ]
    )
    op = make_operator(chat_world, provider)

    async def go():
        events = await collect(op, "what runs here?")
        if op._titling:
            await asyncio.wait(list(op._titling))
        return events

    events = asyncio.run(go())
    cid = events[0]["id"]
    chat, title = sorted(runs(chat_world.db_path), key=lambda r: r["id"])
    assert (chat["kind"], chat["conversation_id"], chat["model"]) == ("chat", cid, "chat-model")
    assert chat["events"] == [] and chat["outcome"] == "done"
    assert chat["requests"] == 2 and chat["input_tokens"] == 305
    assert (title["kind"], title["conversation_id"], title["outcome"]) == ("title", cid, "done")
    assert title["events"] == [] and title["requests"] == 1 and title["input_tokens"] == 300


def test_a_failed_chat_answer_ends_failed(chat_world):
    op = make_operator(chat_world, FakeProvider([Turn.fail(RunTimeoutError("slow", [], 1))]))
    asyncio.run(collect(op, "what runs here?"))
    run = only_run(chat_world.db_path)
    assert (run["kind"], run["outcome"], run["error"]) == (
        "chat",
        "timeout",
        "The agent took too long to answer.",
    )


def test_a_stopped_chat_answer_ends_cancelled(chat_world):
    provider = FakeProvider([Turn.hang()])
    op = make_operator(chat_world, provider)

    async def go():
        answer = await op.start_answer("what runs here?", None)
        while not provider.requests:
            await asyncio.sleep(0.01)
        assert await op.stop(answer.conversation_id)

    asyncio.run(go())
    run = only_run(chat_world.db_path)
    assert run["outcome"] == "cancelled" and run["finished_at"]


def test_the_context_is_the_last_requests_input_and_output(db_path):
    async def go():
        async with RunRecorder(db_path, "chat", model="m", keep_events=False) as rec:
            rec.observe(TurnEnd(stop_reason="tool_use", usage=U1))
            rec.observe(TurnEnd(stop_reason="end_turn", usage=U2))
            rec.observe(TurnEnd(stop_reason="end_turn", usage=None))  # reported nothing

    asyncio.run(go())
    conn = connect(db_path)
    try:
        row = conn.execute("SELECT context_tokens FROM agent_runs").fetchone()
    finally:
        conn.close()
    assert row["context_tokens"] == 200 + 5 + 20  # the last turn that reported usage
    assert context_of(None) is None and context_of(Usage()) is None
