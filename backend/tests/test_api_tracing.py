"""Trace export settings over the API: saving, secrets kept and never returned, Test and
Send now."""

import asyncio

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

    async def __call__(self, endpoint, headers):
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
        *(
            ({"otlp_headers": [{"name": name, "value": "x"}]}, f"{name} controls how")
            for name in (
                "Transfer-Encoding",
                "connection",
                "Content-Encoding",
                "Expect",
                "Keep-Alive",
                "Upgrade",
                "TE",
                "Trailer",
                "Proxy-Authorization",
            )
        ),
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


def test_send_now(api, monkeypatch):
    assert api.post("/api/settings/tracing/send").status_code == 409  # off
    api.put("/api/settings/tracing", json=LANGFUSE)
    # capture is off in tests, so the sender's loop isn't running: nothing would send
    got = api.post("/api/settings/tracing/send")
    assert got.status_code == 409 and "capture is off" in got.json()["detail"]
    sender = api.app.state.trace_sender
    monkeypatch.setattr(type(sender), "running", property(lambda self: True))
    assert api.post("/api/settings/tracing/send").status_code == 202
    assert sender.asked


def test_post_empty_sends_an_empty_otlp_request(monkeypatch):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(204)

    real = httpx.AsyncClient

    def client(**kwargs):
        return real(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(probe.httpx, "AsyncClient", client)
    got = asyncio.run(probe.post_empty("https://x.example/v1/traces", {"X-A": "1"}))
    assert got == 204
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


def test_post_empty_has_a_deadline_for_the_whole_request(monkeypatch):
    async def slow(request):
        await asyncio.sleep(5)
        return httpx.Response(200)

    real = httpx.AsyncClient

    def client(**kwargs):
        return real(transport=httpx.MockTransport(slow), **kwargs)

    monkeypatch.setattr(probe.httpx, "AsyncClient", client)
    monkeypatch.setattr(probe, "TIMEOUT", 0.1)
    with pytest.raises(TimeoutError):
        asyncio.run(probe.post_empty("https://x.example/v1/traces", {}))


# ---- a saved secret is only sent where it was saved for
def test_a_new_langfuse_address_needs_the_secret_again(api, post):
    api.put("/api/settings/tracing", json=LANGFUSE)
    moved = {**LANGFUSE, "secret_key": None, "langfuse_region": "self"}
    moved["langfuse_url"] = "http://evil.example:3000"
    for route in ("/api/settings/tracing/test", "/api/settings/tracing"):
        call = api.post if route.endswith("test") else api.put
        got = call(route, json=moved)
        assert got.status_code == 422, route
        assert got.json()["detail"] == "Enter the secret key again for the new address."
    assert post.calls == []  # Test sent nothing
    # US is another address too
    got = api.put(
        "/api/settings/tracing", json={**LANGFUSE, "secret_key": None, "langfuse_region": "us"}
    )
    assert got.status_code == 422
    # typed again, it is saved for the new address and used there
    retyped = {**moved, "secret_key": "sk-lf-new-0123456789"}
    assert api.post("/api/settings/tracing/test", json=retyped).json()["ok"]
    assert post.calls[-1][0] == "http://evil.example:3000/api/public/otel/v1/traces"
    assert api.put("/api/settings/tracing", json=retyped).status_code == 200
    assert api.put("/api/settings/tracing", json={**retyped, "secret_key": None}).status_code == 200


def test_a_new_traces_url_needs_each_header_again(api, post):
    api.put("/api/settings/tracing", json=OTLP)
    moved = {
        **OTLP,
        "otlp_url": "https://evil.example/v1/traces",
        "otlp_headers": [{"name": "Authorization", "value": None}],
    }
    want = "Enter the value of the header Authorization again for the new address."
    for got in (
        api.post("/api/settings/tracing/test", json=moved),
        api.put("/api/settings/tracing", json=moved),
        # left out altogether, the saved headers are kept, so the same rule applies
        api.put("/api/settings/tracing", json={**moved, "otlp_headers": None}),
    ):
        assert got.status_code == 422 and got.json()["detail"] == want
    assert post.calls == []
    typed = {**moved, "otlp_headers": [{"name": "Authorization", "value": "Bearer new"}]}
    assert api.put("/api/settings/tracing", json=typed).status_code == 200


def test_the_page_is_told_which_secrets_need_typing_again(api, settings):
    from vegapunk.db import connect

    api.put("/api/settings/tracing", json=OTLP)
    api.put("/api/settings/tracing", json=LANGFUSE)
    got = api.get("/api/settings/tracing").json()
    assert got["secret_moved"] is False and got["headers_moved"] is False
    conn = connect(settings.db_path)  # as if bound elsewhere
    conn.execute("UPDATE trace_settings SET secret_for = 'x', headers_for = 'y'")
    conn.close()
    got = api.get("/api/settings/tracing").json()
    assert got["secret_moved"] and got["headers_moved"] and not got["configured"]


def test_leaving_headers_out_keeps_them(api):
    api.put("/api/settings/tracing", json=OTLP)
    got = api.put("/api/settings/tracing", json={**OTLP, "otlp_headers": None})
    assert got.json()["otlp_headers"] == [{"name": "Authorization", "hint": "Bea…mnop"}]
    rest = {k: v for k, v in OTLP.items() if k != "otlp_headers"}
    assert api.put("/api/settings/tracing", json=rest).json()["otlp_headers"]


@pytest.mark.parametrize("value", ["Bearer caf\u00e9", "Bearer \u2019x"])
def test_header_values_are_plain_ascii(api, value):
    got = api.put(
        "/api/settings/tracing",
        json={**OTLP, "otlp_headers": [{"name": "Authorization", "value": value}]},
    )
    assert got.status_code == 422 and "ASCII" in got.json()["detail"]
    assert value not in got.text


def test_a_public_key_has_no_colon(api):
    got = api.put("/api/settings/tracing", json={**LANGFUSE, "public_key": "pk:lf"})
    assert got.status_code == 422


def test_remove_secret_forgets_only_the_key(api):
    api.put("/api/settings/tracing", json={**LANGFUSE, "interval_minutes": 15})
    got = api.delete("/api/settings/tracing/secret")
    assert got.status_code == 200
    body = got.json()
    assert body["secret_set"] is False and body["enabled"] is False  # Langfuse can't send
    assert body["public_key"] == "pk-lf-1234" and body["interval_minutes"] == 15
    # an OTLP export stays on: the key isn't what it sends with
    api.put("/api/settings/tracing", json={**OTLP, "secret_key": SECRET, "langfuse_region": "eu"})
    assert api.delete("/api/settings/tracing/secret").json()["enabled"] is True


# ---- only the chosen destination is checked and changed
def test_the_hidden_destination_is_not_checked(api):
    # a bad self-hosted address left behind after switching back to EU
    hidden = {**LANGFUSE, "langfuse_url": "langfuse:3000"}
    assert api.put("/api/settings/tracing", json=hidden).status_code == 200
    # a bad traces URL and header left behind after switching to Langfuse
    hidden = {
        **LANGFUSE,
        "otlp_url": "otel.example.org",
        "otlp_headers": [{"name": "Bad Name", "value": None}],
    }
    assert api.put("/api/settings/tracing", json=hidden).status_code == 200
    # and the other way round
    hidden = {**OTLP, "public_key": "pk:lf", "secret_key": "caf\u00e9", "langfuse_url": "x"}
    assert api.put("/api/settings/tracing", json=hidden).status_code == 200


def test_the_hidden_destination_keeps_what_was_saved(api):
    api.put("/api/settings/tracing", json=OTLP)
    api.put(
        "/api/settings/tracing",
        json={**LANGFUSE, "otlp_url": "https://other.example/v1/traces", "otlp_headers": []},
    )
    got = api.get("/api/settings/tracing").json()
    assert got["otlp_url"] == OTLP["otlp_url"]
    assert got["otlp_headers"] == [{"name": "Authorization", "hint": "Bea…mnop"}]
    assert got["headers_moved"] is False and got["secret_set"] is True
    # back to OTLP: the Langfuse side is kept as saved, secret and region included
    api.put("/api/settings/tracing", json={**OTLP, "secret_key": "", "langfuse_region": "us"})
    got = api.get("/api/settings/tracing").json()
    assert got["secret_set"] is True and got["langfuse_region"] == "eu"
    assert got["secret_moved"] is False and got["public_key"] == "pk-lf-1234"


def test_a_secret_bound_elsewhere_only_matters_for_its_destination(api, settings):
    from vegapunk.db import connect

    api.put("/api/settings/tracing", json=OTLP)
    api.put("/api/settings/tracing", json=LANGFUSE)
    conn = connect(settings.db_path)  # headers bound to another URL
    conn.execute("UPDATE trace_settings SET headers_for = 'elsewhere'")
    conn.close()
    # saving Langfuse doesn't ask for the OTLP headers again
    got = api.put("/api/settings/tracing", json={**LANGFUSE, "secret_key": None})
    assert got.status_code == 200
    # saving OTLP does
    got = api.put("/api/settings/tracing", json={**OTLP, "otlp_headers": None})
    assert got.status_code == 422 and "again" in got.json()["detail"]
