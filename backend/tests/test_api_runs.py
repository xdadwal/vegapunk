"""The agent run API: list, detail, usage, cost, and the token prices in the AI settings."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from vegapunk.db import connect
from vegapunk.runs import store
from vegapunk.runs.store import RunEvent, RunUsage
from vegapunk.watch.findings import FindingDraft, upsert_finding

SECRET = "sk-SECRETSECRET1234"
URL = "https://api.example.com/v1"
NOW = datetime.now(UTC)


@pytest.fixture
def db(settings, signed_in):
    c = connect(settings.db_path)
    yield c
    c.close()


def make(db, kind="investigation", at=NOW, usage=None, **kw):
    usage = usage or RunUsage(2, 1000, 200, 500, 5)
    rid = store.start_run(db, kind, model="m", now=at, **kw)
    store.add_events(db, rid, [RunEvent("tool_call", "a", at, "t"), RunEvent("answer", "b", at)])
    store.finish_run(db, rid, outcome="done", usage=usage, now=at + timedelta(seconds=5))
    return rid


def set_prices(client, pin=2, pout=10):
    r = client.put(
        "/api/settings/ai",
        json={"base_url": URL, "model": "x", "api_key": SECRET, "price_in": pin, "price_out": pout},
    )
    assert r.status_code == 200, r.text


def test_routes_need_sign_in(client):
    for path in ("/api/agent-runs", "/api/agent-runs/1", "/api/agent-runs/usage"):
        assert client.get(path).status_code == 401


def test_list_is_newest_first_without_events_and_filters(db, signed_in):
    old = make(db, "check", NOW - timedelta(hours=3))
    mid = make(db, "investigation", NOW - timedelta(hours=2), subject="web")
    new = make(db, "proposal", NOW - timedelta(hours=1))
    runs = signed_in.get("/api/agent-runs").json()["runs"]
    assert [r["id"] for r in runs] == [new, mid, old]
    assert "events" not in runs[0]
    first = runs[1]
    assert first["event_count"] == 2 and first["subject"] == "web" and first["cost"] is None
    assert first["input_tokens"] == 1000 and first["cached_tokens"] == 500
    assert "findings_raised" not in first and "findings_raised" in runs[2]
    got = signed_in.get("/api/agent-runs?kind=check").json()["runs"]
    assert [r["id"] for r in got] == [old]
    assert len(signed_in.get("/api/agent-runs?limit=2").json()["runs"]) == 2


def test_filter_by_finding_and_fix(db, signed_in):
    fid = upsert_finding(
        db, FindingDraft("web", "t", "d", "f", []), key="k", trigger="watch", now=NOW
    )
    a = make(db, finding_id=fid)
    make(db)
    assert [r["id"] for r in signed_in.get(f"/api/agent-runs?finding_id={fid}").json()["runs"]] == [
        a
    ]
    assert signed_in.get("/api/agent-runs?fix_id=999").json()["runs"] == []


@pytest.mark.parametrize("q", ["limit=0", "limit=101", "limit=x", "kind=bogus", "finding_id=0"])
def test_bad_query_is_422(signed_in, q):
    assert signed_in.get(f"/api/agent-runs?{q}").status_code == 422


def test_detail_has_events_and_404s(db, signed_in):
    rid = make(db)
    run = signed_in.get(f"/api/agent-runs/{rid}").json()
    assert [(e["position"], e["kind"], e["name"], e["text"]) for e in run["events"]] == [
        (0, "tool_call", "t", "a"),
        (1, "answer", None, "b"),
    ]
    assert run["event_count"] == 2
    # A tool call carries what it did in plain words; other events don't.
    assert [e.get("label") for e in run["events"]] == ["Ran t", None]


def test_a_tool_call_is_labelled_in_plain_words_even_when_its_arguments_were_cut(db, signed_in):
    rid = store.start_run(db, "check", model="m", now=NOW)
    store.add_events(
        db,
        rid,
        [
            RunEvent("tool_call", '{"name":"web"}', name="container_details", at=NOW),
            RunEvent("tool_call", '{"name":"we', name="container_logs", at=NOW),
        ],
    )
    events = signed_in.get(f"/api/agent-runs/{rid}").json()["events"]
    assert [e["label"] for e in events] == ["Read the details of `web`", "Ran container_logs"]
    assert [(e["subject"], e["short"]) for e in events] == [
        ("web", "details"),
        (None, "100 log lines"),
    ]
    for bad in ("999", "0", "abc", "-1", "9" * 30):
        r = signed_in.get(f"/api/agent-runs/{bad}")
        assert r.status_code == 404 and r.json()["detail"] == "No such run."


def test_check_findings_raised_counts_scheduled_findings_in_its_window(db, signed_in):
    rid = make(db, "check", NOW - timedelta(hours=1))
    upsert_finding(
        db,
        FindingDraft("web", "t", "d", "f", []),
        key="a",
        trigger="scheduled",
        now=NOW - timedelta(hours=1) + timedelta(seconds=3),
    )
    upsert_finding(db, FindingDraft("db", "t", "d", "f", []), key="b", trigger="scheduled", now=NOW)
    assert signed_in.get(f"/api/agent-runs/{rid}").json()["findings_raised"] == 1


def test_usage_totals_and_cost(db, signed_in):
    make(db, "check", NOW)
    make(db, "chat", NOW, usage=RunUsage(1, 100, 50, 0, 0))
    make(db, "chat", NOW - timedelta(days=3), usage=RunUsage(1, 100, 50, 0, 0))
    make(db, "chat", NOW - timedelta(days=30))
    body = signed_in.get("/api/agent-runs/usage").json()
    assert body["days_in"] == "UTC"
    # A run from earlier today is not guaranteed if the test runs just after midnight UTC.
    assert body["week"]["runs"] == 3 and body["week"]["cost"] is None
    assert body["by_kind"]["chat"] == {"runs": 2, "input_tokens": 200, "output_tokens": 100}
    assert body["today"]["runs"] in (2, 0)
    set_prices(signed_in)
    week = signed_in.get("/api/agent-runs/usage").json()["week"]
    # (1000+500+100+100) * 2/1e6 + (200+50+50) * 10/1e6 = 0.0034 + 0.003
    assert week["cost"] == 0.0064
    item = signed_in.get("/api/agent-runs?limit=1").json()["runs"][0]
    assert item["cost"] is not None


def test_cost_needs_both_prices(db, signed_in):
    rid = make(db)
    set_prices(signed_in, 2, None)
    assert signed_in.get(f"/api/agent-runs/{rid}").json()["cost"] is None
    set_prices(signed_in, 2, 10)
    # (1000+500)*2/1e6 + 200*10/1e6
    assert signed_in.get(f"/api/agent-runs/{rid}").json()["cost"] == 0.005


def test_prices_save_keep_clear_and_validate(signed_in):
    base = {"base_url": URL, "model": "x", "api_key": SECRET}
    assert signed_in.get("/api/settings/ai").json()["price_in"] is None
    r = signed_in.put("/api/settings/ai", json={**base, "price_in": 0.5, "price_out": 3})
    assert (r.json()["price_in"], r.json()["price_out"]) == (0.5, 3)
    kept = signed_in.put("/api/settings/ai", json={"base_url": URL, "model": "y"})
    assert (kept.json()["price_in"], kept.json()["price_out"]) == (0.5, 3)
    cleared = signed_in.put("/api/settings/ai", json={**base, "price_in": None})
    assert (cleared.json()["price_in"], cleared.json()["price_out"]) == (None, 3)
    for bad in (-1, 1000.01, "5", True):
        r = signed_in.put("/api/settings/ai", json={**base, "price_in": bad})
        assert r.status_code == 422, bad
    huge = signed_in.put(
        "/api/settings/ai",
        content=json.dumps({**base}).replace("}", ', "price_in": 1e999}'),
        headers={"content-type": "application/json"},
    )
    assert huge.status_code == 422
    assert signed_in.get("/api/settings/ai").json()["price_in"] is None


def test_responses_never_include_the_key(db, signed_in):
    set_prices(signed_in)
    make(db)
    for path in (
        "/api/agent-runs",
        "/api/agent-runs/1",
        "/api/agent-runs/usage",
        "/api/settings/ai",
    ):
        assert SECRET not in signed_in.get(path).text


def test_list_carries_tool_calls_and_filters_by_conversation(db, signed_in):
    a = make(db, "chat", NOW - timedelta(hours=2), conversation_id="conv-a")
    make(db, "chat", NOW - timedelta(hours=1), conversation_id="conv-b")
    runs = signed_in.get("/api/agent-runs?conversation_id=conv-a").json()["runs"]
    assert [r["id"] for r in runs] == [a]
    assert runs[0]["tool_calls"] == 1
    assert signed_in.get(f"/api/agent-runs/{a}").json()["tool_calls"] == 1
