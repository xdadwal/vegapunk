"""Trace export settings over the API: saving, secrets kept and never returned, Test and
Send now."""

import httpx
import pytest
from fastapi.testclient import TestClient

from tests.conftest import CREDENTIALS, NO_APP_HEADER
from vegapunk.app import create_app
from vegapunk.trace import probe

SECRET = "sk-lf-0123456789abcdef"
HEADER = "Bearer tok-abcdefghijklmnop"


class FakePost:
    def __init__(self, status: int | Exception = 200) -> None:
        self.status = status
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, endpoint, headers):
        self.calls.append((endpoint, dict(headers)))
        if isinstance(self.status, Exception):
            raise self.status
        return self.status


@pytest.fixture
def post():
    return FakePost()


@pytest.fixture
def api(settings, post):
    with TestClient(create_app(settings, trace_post=post)) as client:
        assert client.post("/api/setup/admin", json=CREDENTIALS).status_code == 201
        yield client


LANGFUSE = {
    "enabled": True,
    "destination": "langfuse",
    "langfuse_region": "eu",
    "public_key": "pk-lf-1234",
    "secret_key": SECRET,
}
OTLP = {
    "enabled": True,
    "destination": "otlp",
    "otlp_url": "https://otel.example.org/v1/traces",
    "otlp_headers": [{"name": "Authorization", "value": HEADER}],
}


def no_secrets(response) -> None:
    text = response.text
    assert SECRET not in text and HEADER not in text and "tok-abcdefghijklmnop" not in text


def test_defaults(api):
    got = api.get("/api/settings/tracing").json()
    assert got["enabled"] is False and got["destination"] == "langfuse"
    assert got["capture_content"] is True and got["interval_minutes"] == 5
    assert got["secret_set"] is False and got["last_pass"] is None and not got["configured"]


def test_needs_sign_in_and_the_app_header(settings):
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/settings/tracing").status_code == 401
        assert client.post("/api/setup/admin", json=CREDENTIALS).status_code == 201
        got = client.put("/api/settings/tracing", json=LANGFUSE, headers=NO_APP_HEADER)
        assert got.status_code == 403


def test_save_langfuse_and_keep_the_secret(api):
    got = api.put("/api/settings/tracing", json=LANGFUSE)
    assert got.status_code == 200
    no_secrets(got)
    body = got.json()
    assert body["secret_set"] and body["secret_hint"] == "sk-…cdef" and body["configured"]
    # left out: kept
    kept = api.put("/api/settings/tracing", json={**LANGFUSE, "secret_key": None})
    assert kept.json()["secret_set"]
    # empty: cleared, and then it can't stay on
    cleared = api.put("/api/settings/tracing", json={**LANGFUSE, "secret_key": ""})
    assert cleared.status_code == 422
    assert (
        cleared.json()["detail"]
        == "Enter the public key and the secret key to turn trace export on."
    )
    off = api.put("/api/settings/tracing", json={**LANGFUSE, "enabled": False, "secret_key": ""})
    assert off.json()["secret_set"] is False


def test_self_hosted_needs_an_address(api):
    got = api.put("/api/settings/tracing", json={**LANGFUSE, "langfuse_region": "self"})
    assert got.status_code == 422
    assert "Langfuse address" in got.json()["detail"]
    ok = api.put(
        "/api/settings/tracing",
        json={**LANGFUSE, "langfuse_region": "self", "langfuse_url": "http://langfuse:3000"},
    )
    assert ok.status_code == 200 and ok.json()["langfuse_url"] == "http://langfuse:3000"


def test_otlp_headers_hinted_and_kept_by_name(api):
    got = api.put("/api/settings/tracing", json=OTLP)
    no_secrets(got)
    assert got.json()["otlp_headers"] == [{"name": "Authorization", "hint": "Bea…mnop"}]
    again = {
        **OTLP,
        "otlp_headers": [{"name": "authorization", "value": None}, {"name": "X-A", "value": "b"}],
    }
    got = api.put("/api/settings/tracing", json=again)
    assert got.status_code == 200
    assert [h["name"] for h in got.json()["otlp_headers"]] == ["authorization", "X-A"]
    # a header left out is removed
    got = api.put("/api/settings/tracing", json={**OTLP, "otlp_headers": []})
    assert got.json()["otlp_headers"] == []


@pytest.mark.parametrize(
    ("change", "detail"),
    [
        ({"otlp_url": "https://u:p@x.example/v1/traces"}, "The traces URL must"),
        ({"otlp_url": "https://x.example/v1/traces?k=1"}, "The traces URL must"),
        ({"otlp_url": None}, "Enter the traces URL to turn trace export on."),
        ({"otlp_headers": [{"name": "Content-Type", "value": "x"}]}, "Vegapunk sets"),
        ({"otlp_headers": [{"name": "Bad Name", "value": "x"}]}, "A header name"),
        ({"otlp_headers": [{"name": "X-A", "value": "a\nb"}]}, "A header value"),
        ({"otlp_headers": [{"name": "X-A", "value": None}]}, "Enter a value for the header X-A."),
        (
            {"otlp_headers": [{"name": "X-A", "value": "1"}, {"name": "x-a", "value": "2"}]},
            "Each header",
        ),
        ({"otlp_headers": [{"name": f"X-{i}", "value": "1"} for i in range(11)]}, "At most 10"),
    ],
)
def test_bad_otlp_settings(api, change, detail):
    got = api.put("/api/settings/tracing", json={**OTLP, **change})
    assert got.status_code == 422 and got.json()["detail"].startswith(detail)


def test_interval_and_region_are_checked(api):
    assert (
        api.put("/api/settings/tracing", json={**LANGFUSE, "interval_minutes": 2}).status_code
        == 422
    )
    assert (
        api.put("/api/settings/tracing", json={**LANGFUSE, "langfuse_region": "ap"}).status_code
        == 422
    )


@pytest.mark.parametrize(
    ("status", "ok", "says"),
    [
        (200, True, "cloud.langfuse.com accepted the request (HTTP 200)."),
        (401, False, "cloud.langfuse.com refused the key or headers (HTTP 401)."),
        (
            404,
            False,
            "Nothing answers at that path on cloud.langfuse.com (HTTP 404): check the URL.",
        ),
        (500, False, "cloud.langfuse.com answered with HTTP 500."),
        (
            httpx.ConnectError(f"no {SECRET}"),
            False,
            "Couldn't reach cloud.langfuse.com (ConnectError).",
        ),
    ],
)
def test_test_says_what_happened(api, post, status, ok, says):
    post.status = status
    got = api.post("/api/settings/tracing/test", json=LANGFUSE)
    assert got.json() == {"ok": ok, "message": says}
    no_secrets(got)
    endpoint, headers = post.calls[0]
    assert endpoint == "https://cloud.langfuse.com/api/public/otel/v1/traces"
    assert headers["Authorization"].startswith("Basic ")


def test_test_uses_the_saved_secret(api, post):
    api.put("/api/settings/tracing", json=OTLP)
    got = api.post(
        "/api/settings/tracing/test", json={**OTLP, "otlp_headers": [{"name": "Authorization"}]}
    )
    assert got.json()["ok"]
    assert post.calls[0][1] == {"Authorization": HEADER}


def test_test_needs_a_destination(api, post):
    got = api.post("/api/settings/tracing/test", json={"destination": "otlp"})
    assert got.status_code == 422 and post.calls == []


def test_send_now(api):
    assert api.post("/api/settings/tracing/send").status_code == 409
    api.put("/api/settings/tracing", json=LANGFUSE)
    assert api.post("/api/settings/tracing/send").status_code == 202
    assert api.app.state.trace_sender.asked


def test_post_empty_sends_an_empty_otlp_request(monkeypatch):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(204)

    real = httpx.Client

    def client(**kwargs):
        return real(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(probe.httpx, "Client", client)
    assert probe.post_empty("https://x.example/v1/traces", {"X-A": "1"}) == 204
    (request,) = seen
    assert request.content == b'{"resourceSpans":[]}'
    assert request.headers["content-type"] == "application/json" and request.headers["x-a"] == "1"


def test_the_last_error_never_shows_a_secret(api, settings):
    from tests.helpers import now
    from vegapunk.db import connect
    from vegapunk.trace.store import record_pass

    api.put("/api/settings/tracing", json=OTLP)
    conn = connect(settings.db_path)
    try:
        record_pass(
            conn,
            now(),
            sent=0,
            dropped=0,
            caught_up=False,
            error=f"HTTP 401: {HEADER}",
        )
    finally:
        conn.close()
    got = api.get("/api/settings/tracing")
    no_secrets(got)
    assert got.json()["last_pass"]["error"].startswith("HTTP 401")
