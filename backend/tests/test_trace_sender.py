"""The trace sender: when it sends, what it sends, what it records, and deleting old traces."""

import asyncio
import dataclasses
import sqlite3
from datetime import timedelta

import pytest
from cryptography.fernet import Fernet
from logpose import LogposeError, SendResult

from tests.agent_helpers import FixedOptions
from vegapunk.db import connect
from vegapunk.trace import sender as sender_module
from vegapunk.trace.sender import CALLS_PER_DB, PURGE_EVERY, TraceSender, purge_traces
from vegapunk.trace.store import TraceSettings, last_pass, save_trace

KEY = Fernet.generate_key()
SECRET = "sk-lf-0123456789abcdef"


def result(sent=0, dropped=0, caught_up=True, skipped=False, error=None) -> SendResult:
    return SendResult(sent, 0, dropped, skipped, caught_up, None, error)


class FakeSend:
    def __init__(self, *results: SendResult, repeat: SendResult | None = None) -> None:
        self.results = list(results)
        self.repeat = repeat or result()
        self.calls: list[dict] = []

    async def __call__(self, endpoint, **kwargs):
        self.calls.append({"endpoint": endpoint, **kwargs})
        return self.results.pop(0) if self.results else self.repeat


class FakePurge:
    def __init__(self) -> None:
        self.calls: list[tuple[str, timedelta]] = []

    async def __call__(self, path, older_than):
        self.calls.append((path.name, older_than))
        return 0


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def world(settings, db_path):
    settings.conversations_path.touch()
    settings.traces_path.touch()
    return settings


def turn_on(db_path, **over) -> None:
    conn = connect(db_path)
    try:
        base = dict(enabled=True, public_key="pk-lf-1", secret_key=SECRET)
        s = TraceSettings(**(base | over))
        save_trace(conn, KEY, dataclasses.replace(s, secret_for=s.langfuse_endpoint()))
    finally:
        conn.close()


def passed(db_path) -> dict | None:
    conn = connect(db_path)
    try:
        return last_pass(conn)
    finally:
        conn.close()


def make(settings, send, purge=None, clock=None, options=None):
    return TraceSender(
        settings,
        KEY,
        options=options,
        send=send,
        purge=purge or FakePurge(),
        clock=clock or Clock(),
    )


def test_nothing_is_sent_while_off(world):
    send = FakeSend()
    asyncio.run(make(world, send).tick(asked=True))
    assert send.calls == [] and passed(world.db_path) is None


def test_a_pass_sends_both_databases_with_the_destination(world):
    turn_on(world.db_path)
    send = FakeSend(result(sent=3), result(sent=2, dropped=1))
    out = asyncio.run(make(world, send).tick())
    assert out.sent == 5 and out.dropped == 1 and out.caught_up and out.error is None
    assert [c["db_path"] for c in send.calls] == [
        str(world.conversations_path),
        str(world.traces_path),
    ]
    call = send.calls[0]
    assert call["endpoint"] == "https://cloud.langfuse.com/api/public/otel/v1/traces"
    assert call["headers"]["Authorization"].startswith("Basic ")
    assert call["name"].startswith("vp-")
    got = passed(world.db_path)
    assert (got["sent"], got["dropped"], got["caught_up"], got["error"]) == (5, 1, True, None)


def test_a_missing_database_is_skipped_never_created(settings, db_path):
    turn_on(db_path)
    send = FakeSend()
    asyncio.run(make(settings, send).tick())
    assert send.calls == []
    assert not settings.conversations_path.exists() and not settings.traces_path.exists()
    assert passed(db_path)["caught_up"] is True


def test_more_to_send_calls_again_up_to_the_limit(world):
    turn_on(world.db_path)
    send = FakeSend(result(sent=50, caught_up=False), result(sent=1))
    out = asyncio.run(make(world, send).tick())
    assert [c["db_path"] for c in send.calls].count(str(world.conversations_path)) == 2
    assert out.sent == 51 and out.caught_up

    send = FakeSend(repeat=result(sent=50, caught_up=False))
    out = asyncio.run(make(world, send).tick())
    assert len(send.calls) == 2 * CALLS_PER_DB and not out.caught_up


def test_an_error_stops_that_database_only_and_is_recorded_scrubbed(world):
    turn_on(world.db_path)
    send = FakeSend(result(caught_up=False, error=f"HTTP 401: bad key {SECRET}"), result(sent=4))
    out = asyncio.run(make(world, send).tick())
    # conversations.db stopped at its error; traces.db still sent
    assert [c["db_path"] for c in send.calls] == [
        str(world.conversations_path),
        str(world.traces_path),
    ]
    assert out.sent == 4 and not out.caught_up
    assert SECRET not in out.error and out.error.startswith("HTTP 401")
    assert passed(world.db_path)["error"] == out.error


def test_an_exception_is_recorded_as_an_error(world):
    turn_on(world.db_path)

    async def boom(endpoint, **kwargs):
        raise LogposeError("store error")

    out = asyncio.run(make(world, boom).tick())
    assert out.error == "LogposeError: store error" and not out.caught_up


def test_skipped_is_not_caught_up(world):
    turn_on(world.db_path)
    out = asyncio.run(make(world, FakeSend(result(skipped=True, caught_up=False))).tick())
    assert not out.caught_up and out.error is None


def test_the_interval_and_send_now(world):
    turn_on(world.db_path, interval_minutes=15)
    send, clock = FakeSend(), Clock()
    s = make(world, send, clock=clock)

    async def go():
        assert await s.tick() is not None  # the first wake sends
        clock.now += 14 * 60
        assert await s.tick() is None  # not yet
        assert await s.tick(asked=True) is not None  # Send now
        clock.now += 15 * 60
        assert await s.tick() is not None

    asyncio.run(go())


def test_a_new_destination_gets_its_own_cursor(world):
    turn_on(world.db_path)
    send = FakeSend()
    s = make(world, send)
    asyncio.run(s.tick(asked=True))
    turn_on(world.db_path, langfuse_region="us")
    asyncio.run(s.tick(asked=True))
    assert send.calls[0]["name"] != send.calls[-1]["name"]


def test_a_pass_never_runs_twice_at_once(world):
    turn_on(world.db_path)
    gate = asyncio.Event()
    calls = []

    async def slow(endpoint, **kwargs):
        calls.append(kwargs["db_path"])
        await gate.wait()
        return result()

    s = make(world, slow)

    async def go():
        first = asyncio.create_task(s.tick(asked=True))
        await asyncio.sleep(0.05)
        assert await s.tick(asked=True) is None
        gate.set()
        assert await first is not None

    asyncio.run(go())
    assert len(calls) == 2  # one per database, from the first pass only


def test_old_traces_are_purged_hourly_with_run_keep(world):
    purge, clock = FakePurge(), Clock()
    options = FixedOptions({"capture.run_keep": timedelta(days=3)})
    s = make(world, FakeSend(), purge=purge, clock=clock, options=options)

    async def go():
        await s.tick()
        clock.now += PURGE_EVERY - 1
        await s.tick()
        clock.now += 1
        await s.tick()

    asyncio.run(go())  # purged while off too: traces may remain from before
    assert (
        purge.calls
        == [
            ("conversations.db", timedelta(days=3)),
            ("traces.db", timedelta(days=3)),
        ]
        * 2
    )


def test_the_loop_wakes_for_send_now(world, monkeypatch):
    turn_on(world.db_path)
    monkeypatch.setattr(sender_module, "TICK", 3600)
    send = FakeSend()
    s = make(world, send)

    async def go():
        s.start()
        s._last_pass = s._clock()  # as if it just sent
        s.send_now()
        for _ in range(100):
            if send.calls:
                break
            await asyncio.sleep(0.01)
        await s.stop()

    asyncio.run(go())
    assert send.calls


def test_send_now_from_another_thread_starts_a_pass_at_once(world, monkeypatch):
    """The route may run in a worker thread: the wake reaches the sender's loop at once,
    not at its next tick."""
    import threading

    turn_on(world.db_path)
    monkeypatch.setattr(sender_module, "TICK", 3600)
    send = FakeSend()
    s = make(world, send)

    async def go():
        s.start()
        s._last_pass = s._clock()
        await asyncio.sleep(0.05)  # the loop is waiting on its event
        began = asyncio.get_running_loop().time()
        threading.Thread(target=s.send_now).start()
        while not send.calls and asyncio.get_running_loop().time() - began < 2:
            await asyncio.sleep(0.01)
        await s.stop()
        return asyncio.get_running_loop().time() - began

    took = asyncio.run(go())
    assert send.calls and took < 1


def test_running_follows_the_task(world):
    s = make(world, FakeSend())

    async def go():
        assert not s.running
        s.start()
        assert s.running
        await s.stop()
        assert not s.running

    asyncio.run(go())


def test_a_run_ending_mid_send_cannot_close_the_store(settings, db_path, monkeypatch):
    """A traced run's agent closes its store when it is the last owner. The sender holds
    each database's store for its own life, so a run ending while a batch is on its way
    leaves the send able to commit its cursor."""
    import json

    import httpx

    from tests.agent_helpers import save_config
    from tests.helpers import listing, now, obs
    from tests.test_trace_runs import TRACING, check

    save_config(settings)
    conn = connect(db_path)
    listing(conn, now(), obs("a", "web"))
    conn.close()
    check(settings, TRACING)  # traces in traces.db, before the sender's loop exists
    turn_on(db_path)
    posts: list[dict] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        posts.append(json.loads(request.content))
        # A run ends meanwhile: its agent takes the store and lets it go again.
        agent = sender_module.Agent(
            sender_module._NoProvider(), model="none", db_path=str(settings.traces_path)
        )
        await agent.purge_traces(timedelta(days=3650))
        await agent.aclose()
        return httpx.Response(200, json={})

    def client(timeout):
        return httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=timeout)

    monkeypatch.setattr("logpose.tracing.send._make_client", client)
    s = make(settings, sender_module.send_traces)

    async def go():
        first = await s.tick()
        again = await s.tick(asked=True)
        await s.stop()
        return first, again

    first, again = asyncio.run(go())
    assert first.error is None and first.sent == 2 and first.caught_up
    # the cursor was committed: nothing is sent twice
    assert again.sent == 0 and again.error is None and len(posts) == 1


def test_purge_traces_deletes_old_spans(settings, db_path):
    """The real purge: spans that started before the cutoff go, newer ones stay."""
    from logpose.store.sqlite import SQLiteStore

    async def seed():
        store = SQLiteStore(settings.traces_path)
        await store.open()
        await store.close()

    asyncio.run(seed())
    conn = sqlite3.connect(settings.traces_path)
    old_ns = 1_000_000_000  # 1970
    for tid, start in (("a" * 32, old_ns), ("b" * 32, 2**62)):
        conn.execute(
            "INSERT INTO logpose_spans (trace_id, span_id, parent_span_id, run_id, session_id, "
            "name, kind, start_ns, end_ns, status_code, status_message, attributes, events, "
            "export_seq) VALUES (?, ?, NULL, 'r', NULL, 'invoke_agent', 1, ?, ?, 0, NULL, "
            "'{}', '[]', 1)",
            (tid, "1" * 16, start, start + 1),
        )
    conn.commit()
    conn.close()
    assert asyncio.run(purge_traces(settings.traces_path, timedelta(days=7))) == 1
    conn = sqlite3.connect(settings.traces_path)
    assert [r[0] for r in conn.execute("SELECT trace_id FROM logpose_spans")] == ["b" * 32]
    conn.close()


def test_a_traced_check_reaches_the_endpoint_with_its_run_id(settings, db_path, monkeypatch):
    """End to end with logpose's own send_traces, its HTTP client swapped for a fake one."""
    import json

    import httpx

    from tests.test_trace_runs import TRACING, check

    got: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        got.append({"headers": dict(request.headers), "body": json.loads(request.content)})
        return httpx.Response(200, json={})

    def client(timeout):
        return httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=timeout)

    monkeypatch.setattr("logpose.tracing.send._make_client", client)
    from tests.agent_helpers import save_config
    from tests.helpers import listing, now, obs

    save_config(settings)
    conn = connect(db_path)
    listing(conn, now(), obs("a", "web"))
    conn.close()
    rid = check(settings, TRACING)
    turn_on(db_path)
    out = asyncio.run(make(settings, sender_module.send_traces).tick())
    assert out.sent == 2 and out.caught_up and out.error is None
    assert got and got[0]["headers"]["authorization"].startswith("Basic ")
    text = json.dumps([g["body"] for g in got])
    assert '"vegapunk"' in text  # service.name
    assert f"vegapunk-run-{rid}-1-" in text and "vegapunk.run_id" in text
