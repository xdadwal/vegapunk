import pytest
from fastapi.testclient import TestClient

from tests.conftest import CREDENTIALS, NO_APP_HEADER
from vegapunk.app import create_app
from vegapunk.options import OptionStore

H = {"X-Requested-With": "vegapunk"}
SECRET = "sk-SECRETSECRET1234"


@pytest.fixture
def api(settings):
    with TestClient(create_app(settings)) as client:
        assert client.post("/api/setup/admin", json=CREDENTIALS).status_code == 201
        yield client


def option(payload, name):
    for g in payload["groups"]:
        for o in g["options"]:
            if o["key"] == name:
                return o
    raise KeyError(name)


def some_option(payload, type_):
    for g in payload["groups"]:
        for o in g["options"]:
            if o["type"] == type_ and not o["locked_by_env"]:
                return o
    raise KeyError(type_)


def test_require_sign_in_and_header(client, api):
    anon = TestClient(api.app)
    assert anon.get("/api/options").status_code == 401
    assert anon.put("/api/options", json={"changes": {}}).status_code == 401
    assert anon.post("/api/options/overwrite", headers=H).status_code == 401
    assert anon.get("/api/prompts").status_code == 401
    assert anon.put("/api/prompts", json={"changes": {}}).status_code == 401
    assert anon.post("/api/prompts/preview", json={"task": "chat"}).status_code == 401
    assert api.post("/api/options/overwrite", headers=NO_APP_HEADER).status_code == 403


def test_get_options_shape(api):
    r = api.get("/api/options")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"path", "version", "error", "warnings", "groups"}
    assert body["error"] is None
    g = body["groups"][0]
    assert set(g) == {"key", "title", "options"}
    assert set(g["options"][0]) == {
        "key",
        "name",
        "type",
        "value",
        "default",
        "min",
        "max",
        "unit",
        "hint",
        "locked_by_env",
        "env",
        "logpose",
    }
    by_key = {o["key"]: o for g in body["groups"] for o in g["options"]}
    assert by_key["chat.max_steps"]["logpose"] == "max_iterations"
    assert by_key["chat.max_lookups"]["logpose"] is None
    assert [g["title"] for g in body["groups"]][6] == "Model context (logpose)"
    d = some_option(body, "duration")
    assert isinstance(d["value"], str) and d["value"][-1] in "smhd"
    assert isinstance(d["min"], str)
    assert SECRET not in r.text


def test_save_valid_and_invalid_and_stale(api):
    body = api.get("/api/options").json()
    d = some_option(body, "duration")
    r = api.put("/api/options", json={"changes": {d["key"]: d["max"]}, "version": body["version"]})
    assert r.status_code == 200
    assert option(r.json(), d["key"])["value"] == d["max"]
    # the old version is now stale
    r = api.put("/api/options", json={"changes": {d["key"]: d["min"]}, "version": body["version"]})
    assert r.status_code == 409
    assert r.json()["detail"] == (
        "The settings file changed since you opened this page. Reload to see it."
    )
    # invalid
    cur = api.get("/api/options").json()
    r = api.put(
        "/api/options", json={"changes": {d["key"]: "banana", "x.y": 1}, "version": cur["version"]}
    )
    assert r.status_code == 422
    assert set(r.json()["detail"]) == {d["key"], "x.y"}


def test_broken_file_and_overwrite(api, settings):
    api.get("/api/options")
    path = settings.data_dir / "vegapunk.toml"
    path.write_text("this is = = not toml\n")
    state = api.get("/api/options").json()
    assert state["error"]
    d = some_option(state, "duration")
    r = api.put("/api/options", json={"changes": {d["key"]: d["max"]}, "version": state["version"]})
    assert r.status_code == 409
    assert "error" in r.json()["detail"]
    r = api.post("/api/options/overwrite", headers=H)
    assert r.status_code == 200
    assert r.json()["error"] is None


def test_env_locked_refused(settings, monkeypatch):
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    store = OptionStore(
        settings.data_dir / "vegapunk.toml", env={"VEGAPUNK_CAPTURE_INTERVAL": "20"}
    )
    with TestClient(create_app(settings, options=store)) as client:
        assert client.post("/api/setup/admin", json=CREDENTIALS).status_code == 201
        body = client.get("/api/options").json()
        locked = [o for g in body["groups"] for o in g["options"] if o["locked_by_env"]]
        assert locked
        assert locked[0]["env"] == "VEGAPUNK_CAPTURE_INTERVAL"
        assert all(
            o["env"] is None
            for g in body["groups"]
            for o in g["options"]
            if not o["locked_by_env"] and o["key"] != "capture.interval"
        )
        r = client.put(
            "/api/options", json={"changes": {locked[0]["key"]: "1h"}, "version": body["version"]}
        )
        assert r.status_code == 422
        assert locked[0]["key"] in r.json()["detail"]


def test_prompts_get_save_reset(api):
    items = api.get("/api/prompts").json()["items"]
    assert [i["key"] for i in items][:3] == ["about_host", "web", "chat"]
    assert set(items[0]) == {"key", "text", "default", "edited", "hint", "max_length"}
    assert not any(i["edited"] for i in items)
    text = '  "quotes" \\ unicode é\n'
    r = api.put("/api/prompts", json={"changes": {"about_host": text}})
    assert r.status_code == 200
    item = r.json()["items"][0]
    assert item["text"] == text and item["edited"] is True
    r = api.put("/api/prompts", json={"changes": {"about_host": None}})
    assert r.json()["items"][0]["edited"] is False


def test_prompts_unknown_and_too_long(api):
    assert api.put("/api/prompts", json={"changes": {"nope": "x"}}).status_code == 422
    r = api.put("/api/prompts", json={"changes": {"chat": "x" * 20_001}})
    assert r.status_code == 422 and "20,000" in r.json()["detail"]


def test_preview_overrides_without_saving(api):
    r = api.post(
        "/api/prompts/preview",
        json={"task": "chat", "texts": {"chat": "CUSTOM CHAT", "about_host": "Runs Plex."}},
    )
    s = r.json()["system"]
    assert "CUSTOM CHAT" in s and "Runs Plex." in s and "homelab" in s
    assert "web keeps restarting" in s and r.json()["request"] is None
    assert not any(i["edited"] for i in api.get("/api/prompts").json()["items"])
    assert SECRET not in r.text


def test_preview_tasks(api):
    for task in ("propose", "fix"):
        r = api.post("/api/prompts/preview", json={"task": task}).json()
        assert "web keeps restarting" in r["system"] and r["request"]
    check = api.post("/api/prompts/preview", json={"task": "check"}).json()
    assert "Run the daily check" in check["request"] and "\n\n" in check["request"]
    title = api.post("/api/prompts/preview", json={"task": "title"}).json()
    assert title["system"] and title["request"]
    assert api.post("/api/prompts/preview", json={"task": "bad"}).status_code == 422
    r = api.post("/api/prompts/preview", json={"task": "chat", "texts": {"zz": "x"}})
    assert r.status_code == 422


def test_version_is_required(api):
    d = some_option(api.get("/api/options").json(), "duration")
    assert api.put("/api/options", json={"changes": {d["key"]: d["max"]}}).status_code == 422


def _int_option(payload):
    return some_option(payload, "int")


@pytest.mark.parametrize("bad", ["5", True, 1.5, [1], None])
def test_wrong_typed_int_is_422(api, bad):
    body = api.get("/api/options").json()
    o = _int_option(body)
    r = api.put("/api/options", json={"changes": {o["key"]: bad}, "version": body["version"]})
    assert r.status_code == 422
    assert o["key"] in r.json()["detail"]


def test_malformed_duration_is_422(api):
    body = api.get("/api/options").json()
    d = some_option(body, "duration")
    r = api.put("/api/options", json={"changes": {d["key"]: "6x"}, "version": body["version"]})
    assert r.status_code == 422


def test_preview_shows_the_history_sections_with_example_data(api):
    propose = api.post("/api/prompts/preview", json={"task": "propose"}).json()["system"]
    fix = api.post("/api/prompts/preview", json={"task": "fix"}).json()["system"]
    for system in (propose, fix):
        assert "Evidence:" in system and "worker exited" in system
        assert "The earlier fixes for this finding" in system
        assert "What Vegapunk already knows about this container" in system
    assert "Agent permission level:" in propose
    chat = api.post("/api/prompts/preview", json={"task": "chat"}).json()["system"]
    assert "The earlier fixes for this finding" in chat
