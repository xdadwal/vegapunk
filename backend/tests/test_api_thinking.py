import time

import pytest
from fastapi.testclient import TestClient
from logpose import ProviderError

from tests.conftest import CREDENTIALS
from tests.test_reasoning import Scripted, reply
from vegapunk.ai import store
from vegapunk.app import create_app

URL = "https://api.example.com/v1"
OTHER = "https://other.example.com/v1"
SECRET = "sk-SECRETSECRET1234"


class Provider(Scripted):
    def __init__(self, answer, built, kwargs):
        super().__init__(answer)
        self.closed = False
        built.append((kwargs, self))

    async def list_models(self):
        return ["glm"]

    async def aclose(self):
        self.closed = True


def glm_like(extra):
    """Thinks unless `thinking` is disabled; ignores effort."""
    if extra.get("thinking") == {"type": "disabled"}:
        return reply()
    return reply(thinking=900)


@pytest.fixture
def script():
    return {"answer": glm_like}


@pytest.fixture
def built():
    return []


@pytest.fixture
def api(settings, script, built):
    def make_provider(**kwargs):
        return Provider(lambda extra: script["answer"](extra), built, kwargs)

    with TestClient(create_app(settings, make_provider=make_provider)) as client:
        assert client.post("/api/setup/admin", json=CREDENTIALS).status_code == 201
        yield client


def save(api, **over):
    data = {"base_url": URL, "model": "glm", "api_key": SECRET}
    data.update(over)
    r = api.put("/api/settings/ai", json=data)
    assert r.status_code == 200, r.text
    return r.json()


def wait(api, base_url=URL, model="glm"):
    for _ in range(200):
        r = api.get("/api/settings/ai/thinking", params={"base_url": base_url, "model": model})
        assert r.status_code == 200
        if r.json()["state"] != "running":
            return r.json()
        time.sleep(0.02)
    raise AssertionError("the check never ended")


def check(api, **over):
    data = {"base_url": URL, "model": "glm"}
    data.update(over)
    return api.post(
        "/api/settings/ai/thinking", json=data, headers={"X-Requested-With": "vegapunk"}
    )


def test_requires_sign_in(client):
    assert check(client).status_code == 401
    r = client.get("/api/settings/ai/thinking", params={"base_url": URL, "model": "glm"})
    assert r.status_code == 401


def test_idle_before_any_check(api):
    status = wait(api)
    assert status["state"] == "idle" and status["capabilities"] is None


def test_check_measures_keeps_and_shows_it_with_the_settings(api, built):
    save(api)
    assert check(api).status_code == 202
    status = wait(api)
    assert status["state"] == "done" and status["request"] == 4
    caps = status["capabilities"]
    assert caps["reasoned"] and caps["switch"] and not caps["effort"]
    assert caps["measured_at"].endswith("Z")
    assert api.get("/api/settings/ai").json()["capabilities"] == caps
    kwargs, provider = built[-1]
    assert kwargs["api_key"] == SECRET and provider.closed
    assert SECRET not in str(status)


def test_saved_key_only_for_its_own_server(api, built):
    save(api)
    check(api, base_url=OTHER)
    wait(api, base_url=OTHER)
    assert built[-1][0]["api_key"] == ""
    check(api, base_url=OTHER, api_key="sk-typedtyped9999")
    wait(api, base_url=OTHER)
    assert built[-1][0]["api_key"] == "sk-typedtyped9999"


def test_a_measurement_of_another_server_is_kept_for_when_it_is_saved(api):
    save(api)
    check(api, base_url=OTHER, model="m2")
    assert wait(api, base_url=OTHER, model="m2")["state"] == "done"
    data = save(api, base_url=OTHER, model="m2", api_key="sk-otherother1234")
    assert data["capabilities"]["switch"] is True


def test_a_stopped_check_says_why_without_the_key(api, script):
    save(api)
    script["answer"] = lambda extra: (
        ProviderError(f"rate limited for {SECRET}", status_code=429)
        if extra
        else reply(thinking=500)
    )
    check(api)
    status = wait(api)
    assert status["state"] == "failed"
    assert status["error"] == (
        "Couldn't check what glm supports: the server is rate limiting requests; try again later."
    )
    assert status["capabilities"] is None


def test_a_failed_check_keeps_the_earlier_measurement(api, script):
    save(api)
    check(api)
    wait(api)
    script["answer"] = lambda extra: ProviderError("down", status_code=503)
    check(api)
    status = wait(api)
    assert status["state"] == "failed" and status["capabilities"]["switch"] is True


def test_bad_input_is_422(api):
    assert check(api, base_url="ftp://x").status_code == 422
    assert check(api, model="").status_code == 422
    r = api.get("/api/settings/ai/thinking", params={"base_url": URL, "model": "x" * 300})
    assert r.status_code == 422


def test_a_second_check_while_one_runs(api, settings):
    probes = api.app.state.probes
    from vegapunk.ai.probes import Probe

    probes._by_url[URL] = Probe(URL, "glm")  # a check that is still running
    assert check(api).json()["state"] == "running"
    r = check(api, model="other")
    assert r.status_code == 409 and "already checking glm" in r.json()["detail"]


def test_thinking_and_effort_save_keep_and_validate(api):
    data = save(api, thinking="off", effort="high")
    assert (data["thinking"], data["effort"]) == ("off", "high")
    data = save(api)  # left out: kept
    assert (data["thinking"], data["effort"]) == ("off", "high")
    data = save(api, thinking=None)
    assert (data["thinking"], data["effort"]) == (None, "high")
    for bad in ({"thinking": "maybe"}, {"effort": "max"}, {"thinking": True}):
        assert (
            api.put("/api/settings/ai", json={"base_url": URL, "model": "glm", **bad}).status_code
            == 422
        )


def test_a_refusal_is_shown_and_cleared(api, conn, script):
    save(api, thinking="off")
    store.mark_thinking_refused(conn, _now())
    assert api.get("/api/settings/ai").json()["thinking_refused_at"] is not None
    data = save(api, thinking="off")  # nothing changed: still refused
    assert data["thinking_refused_at"] is not None
    check(api)
    wait(api)
    assert api.get("/api/settings/ai").json()["thinking_refused_at"] is None
    store.mark_thinking_refused(conn, _now())
    assert save(api, thinking="on")["thinking_refused_at"] is None


def test_measurements_are_capped(conn):
    from vegapunk.ai.reasoning import Capabilities

    for i in range(store.MAX_CAPABILITIES + 5):
        store.save_capabilities(conn, URL, f"m{i}", Capabilities(None, False, False), _now(i))
    count = conn.execute("SELECT count(*) FROM ai_capabilities").fetchone()[0]
    assert count == store.MAX_CAPABILITIES
    assert store.load_capabilities(conn, URL, "m0") is None
    assert store.load_capabilities(conn, URL, f"m{store.MAX_CAPABILITIES + 4}") is not None


def test_deleting_the_settings_forgets_measurements(api, conn):
    save(api)
    check(api)
    wait(api)
    assert api.delete("/api/settings/ai").status_code == 204
    assert conn.execute("SELECT count(*) FROM ai_capabilities").fetchone()[0] == 0


def _now(offset=0):
    from datetime import UTC, datetime, timedelta

    return datetime(2026, 12, 2, tzinfo=UTC) + timedelta(seconds=offset)
