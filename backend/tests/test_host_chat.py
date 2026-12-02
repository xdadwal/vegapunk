"""A host's own name on screen, and asking the agent about a host."""

import asyncio
import json

import pytest

from tests.agent_helpers import FakeProvider, Turn, collect, make_operator, save_config
from tests.fake_openai import FakeOpenAI
from tests.helpers import facts, now, told
from tests.test_agent_e2e import stack
from vegapunk.ai.operator import UnknownHost
from vegapunk.ai.prompt import build_system_prompt
from vegapunk.api.payloads import host_payload, utcnow
from vegapunk.capture.hosts import clean_name
from vegapunk.db import connect

SECTION = "This conversation is about the host itself."


def system_of(request) -> str:
    return request["body"]["messages"][0]["content"]


def ask(client, message="How is it doing?", **over):
    r = client.post("/api/agent/chat", json={"message": message, **over})
    assert r.status_code == 200, r.text
    return [json.loads(line) for line in r.text.splitlines() if line.strip()]


# ---- the name
@pytest.mark.parametrize(
    "typed,name",
    [
        ("Mac mini", "Mac mini"),
        ("  my   nas \n", "my nas"),
        ("", None),
        ("   ", None),
        (None, None),
    ],
)
def test_clean_name(typed, name):
    assert clean_name(typed) == name


@pytest.mark.parametrize("typed", ["x" * 61, "bad\x1b[31mname", "a\x00b"])
def test_a_name_that_is_too_long_or_not_plain_text_is_refused(typed):
    with pytest.raises(ValueError):
        clean_name(typed)


def test_renaming_requires_sign_in(client):
    assert client.put("/api/hosts/local", json={"name": "x"}).status_code == 401


def test_a_host_can_be_named_and_the_name_cleared(signed_in, conn):
    facts(conn, now())
    assert signed_in.get("/api/hosts/local").json()["name"] is None
    named = signed_in.put("/api/hosts/local", json={"name": "  Mac  mini "})
    assert named.status_code == 200
    assert (named.json()["name"], named.json()["hostname"]) == ("Mac mini", "nas")
    assert signed_in.get("/api/host").json()["name"] == "Mac mini"
    assert signed_in.get("/api/hosts").json()["items"][0]["name"] == "Mac mini"
    facts(conn, now())  # the next capture does not undo it
    assert signed_in.get("/api/hosts/local").json()["name"] == "Mac mini"
    for cleared in ({"name": ""}, {"name": None}, {}):
        signed_in.put("/api/hosts/local", json={"name": "again"})
        assert signed_in.put("/api/hosts/local", json=cleared).json()["name"] is None


@pytest.mark.parametrize("bad", ["x" * 61, "bad\x1bname", 7, ["a"]])
def test_a_bad_name_is_422_and_changes_nothing(signed_in, bad):
    signed_in.put("/api/hosts/local", json={"name": "kept"})
    assert signed_in.put("/api/hosts/local", json={"name": bad}).status_code == 422
    assert signed_in.get("/api/hosts/local").json()["name"] == "kept"


def test_renaming_an_unknown_host_is_404(signed_in):
    assert signed_in.put("/api/hosts/nope", json={"name": "x"}).status_code == 404


def test_the_agent_is_told_the_given_name_and_the_reported_one():
    given = build_system_prompt(
        {"name": "Mac mini", "hostname": "docker-desktop", "os": "X"}, told()
    )
    assert "Host: Mac mini (it reports its name as docker-desktop; X)" in given
    plain = build_system_prompt({"name": None, "hostname": "nas", "os": "TrueNAS"}, told())
    assert "Host: nas (TrueNAS)" in plain
    same = build_system_prompt({"name": "nas", "hostname": "nas", "os": None}, told())
    assert "Host: nas" in same and "reports its name" not in same
    only = build_system_prompt({"name": "Mac mini", "hostname": None, "os": None}, told())
    assert "Host: Mac mini" in only


def test_the_tools_payload_carries_no_conversation_link(conn):
    t = utcnow()
    assert "conversation_id" not in host_payload(conn, interval=15, started_at=t, now=t)


# ---- asking about a host: the operator alone
@pytest.fixture
def ready(settings, db_path):
    save_config(settings)
    conn = connect(db_path)
    facts(conn, now())
    conn.close()
    return settings


@pytest.mark.parametrize("key", ["nope", "Local", "a/b", "", "x" * 64])
def test_an_unknown_host_raises_before_any_event(ready, key):
    provider = FakeProvider([Turn.text("x")])
    op = make_operator(ready, provider)

    async def go():
        gen = op.chat("hello", None, None, None, key)
        with pytest.raises(UnknownHost):
            await gen.__anext__()

    asyncio.run(go())
    assert provider.requests == [] and not op._lock.locked()


def test_the_conversation_event_names_its_host(ready):
    op = make_operator(ready, FakeProvider([Turn.text("one"), Turn.text("two")]))
    linked = asyncio.run(collect(op, "Why?", host="local"))[0]
    plain = asyncio.run(collect(op, "Anything wrong?"))[0]
    assert linked == {
        "type": "conversation",
        "id": linked["id"],
        "title": "About: nas",
        "finding_id": None,
        "container_name": None,
        "host_key": "local",
        "host_name": "nas",
    }
    assert (plain["host_key"], plain["host_name"]) == (None, None)


def test_a_host_that_has_reported_nothing_yet_is_still_named(settings, db_path):
    save_config(settings)
    op = make_operator(settings, FakeProvider([Turn.text("one")]))
    first = asyncio.run(collect(op, "Why?", host="local"))[0]
    assert (first["title"], first["host_name"]) == ("About: the host", None)


# ---- the whole stack
def test_asking_about_the_host_resumes_its_conversation_and_tells_the_agent(settings):
    fake = FakeOpenAI(script=[{"text": ["One."]}, {"text": ["Two."]}, {"text": ["Three."]}])
    with stack(settings, fake) as (client, _):
        assert client.get("/api/hosts/local").json()["conversation_id"] is None
        client.put("/api/hosts/local", json={"name": "Mac mini"})
        a = ask(client, "First look", host="local")[0]
        assert (a["host_key"], a["host_name"], a["title"]) == (
            "local",
            "Mac mini",
            "About: Mac mini",
        )
        b = ask(client, "Second look", host="local")[0]
        plain = ask(client, "Unrelated")[0]
        assert a["id"] == b["id"] != plain["id"]
        assert client.get("/api/hosts/local").json()["conversation_id"] == a["id"]

        listed = {i["id"]: i for i in client.get("/api/agent/conversations").json()["items"]}
        assert (listed[a["id"]]["host_key"], listed[a["id"]]["host_name"]) == ("local", "Mac mini")
        assert listed[plain["id"]]["host_key"] is None
        detail = client.get(f"/api/agent/conversations/{a['id']}").json()
        assert detail["host_key"] == "local" and len(detail["messages"]) == 4

        # deleting it lets the next question start a fresh one
        assert client.delete(f"/api/agent/conversations/{a['id']}").status_code == 204
        assert client.get("/api/hosts/local").json()["conversation_id"] is None

    about_host, again, unrelated = (system_of(r) for r in fake.requests)
    assert SECTION in about_host and SECTION in again and SECTION not in unrelated
    assert "Host: Mac mini" in about_host


def test_an_unknown_host_is_404_and_a_malformed_key_is_422(settings):
    with stack(settings, FakeOpenAI(script=[{"text": ["x"]}])) as (client, _):
        r = client.post("/api/agent/chat", json={"message": "hi", "host": "nope"})
        assert (r.status_code, r.json()) == (404, {"detail": "That host no longer exists."})
        for bad in ("Local", "a/b", "", "x" * 64, 7):
            r = client.post("/api/agent/chat", json={"message": "hi", "host": bad})
            assert r.status_code == 422, bad
        assert client.get("/api/agent/conversations").json() == {"items": []}


def test_a_finding_or_a_container_wins_over_a_host_in_the_same_request(settings):
    fake = FakeOpenAI(script=[{"text": ["One."]}])
    with stack(settings, fake) as (client, _):
        first = ask(client, "Why?", container="web", host="local")[0]
        assert (first["container_name"], first["host_key"]) == ("web", None)
