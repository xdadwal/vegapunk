"""A chat's details for the Agent page's side panel (`runs/chat.py`,
`GET /api/agent/conversations/{id}/details`)."""

from datetime import UTC, datetime, timedelta

import pytest

from vegapunk.db import connect
from vegapunk.runs import store
from vegapunk.runs.store import RunUsage

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
URL = "https://api.example.com/v1"


@pytest.fixture
def db(settings, signed_in):
    c = connect(settings.db_path)
    c.execute(
        "INSERT INTO conversations (id, title, created_at, updated_at) "
        "VALUES ('c1', 'Why?', '2026-12-05T11:00:00Z', '2026-12-05T12:00:00Z')"
    )
    c.commit()
    yield c
    c.close()


def answer(db, at, *, model="m", seconds=4, usage=None, context=None, outcome="done", cid="c1"):
    rid = store.start_run(db, "chat", model=model, now=at, conversation_id=cid)
    store.finish_run(
        db,
        rid,
        outcome=outcome,
        usage=usage or RunUsage(1, 1000, 100, 500, 20),
        now=at + timedelta(seconds=seconds),
        context_tokens=context,
    )


def details(client, cid="c1"):
    r = client.get(f"/api/agent/conversations/{cid}/details")
    assert r.status_code == 200, r.text
    return r.json()


def test_totals_the_chats_answers_and_names_the_newest_model(db, signed_in):
    answer(db, NOW - timedelta(minutes=30), model="old-model", seconds=2, context=3000)
    answer(db, NOW, model="new-model", seconds=6, context=None)  # this one reported nothing
    answer(db, NOW, cid=None)  # another chat's, or none's, is not counted
    d = details(signed_in)
    assert d["answers"] == 2 and d["failed"] == 0
    assert d["model"] == "new-model"
    assert d["tokens"] == {"input": 2000, "cached": 1000, "output": 200, "reasoning": 40}
    assert d["average_seconds"] == 4.0
    assert d["tokens_per_second"] == 25.0  # 200 tokens out over 8 seconds of answers
    assert d["context"] == {"used": 3000, "budget": 64000, "compact_at": 0.85}
    assert d["first_at"].startswith("2026-12-05T11:30") and d["last_at"].startswith(
        "2026-12-05T12:00"
    )
    assert d["cost"] is None and d["priced"] is False
    assert d["keep_days"] == 7
    assert d["title"] == "Why?"  # the chat's title, read again after every answer


def test_cost_once_both_prices_are_set(db, signed_in):
    r = signed_in.put(
        "/api/settings/ai",
        json={
            "base_url": URL,
            "model": "x",
            "api_key": "sk-SECRETSECRET1234",
            "price_in": 2,
            "price_out": 10,
        },
    )
    assert r.status_code == 200, r.text
    answer(db, NOW)
    d = details(signed_in)
    assert d["priced"] is True
    assert d["cost"] == round((1000 + 500) * 2 / 1e6 + 100 * 10 / 1e6, 4)


def test_a_failed_answer_counts_but_not_in_the_average_time(db, signed_in):
    answer(db, NOW, seconds=10, outcome="failed")
    answer(db, NOW + timedelta(minutes=1), seconds=3)
    d = details(signed_in)
    assert d["answers"] == 2 and d["failed"] == 1 and d["average_seconds"] == 3.0
    assert d["tokens_per_second"] == 33.3  # the failed answer's time and tokens are left out


def test_an_empty_chat_has_no_numbers(db, signed_in):
    d = details(signed_in)
    assert d["answers"] == 0 and d["model"] is None and d["context"]["used"] is None
    assert d["average_seconds"] is None and d["first_at"] is None
    assert d["tokens_per_second"] is None


def test_an_unknown_chat_is_gone(db, signed_in):
    r = signed_in.get("/api/agent/conversations/nope/details")
    assert r.status_code == 404 and r.json()["detail"] == "That chat no longer exists."


def test_signing_in_is_needed(client):
    assert client.get("/api/agent/conversations/c1/details").status_code == 401
