"""Every write needs the app header, and every response carries the security headers."""

import re

import pytest
from fastapi.testclient import TestClient

from tests.conftest import CREDENTIALS, NO_APP_HEADER
from vegapunk.api.security import SECURITY_HEADERS, needs_app_header
from vegapunk.app import create_app
from vegapunk.config import Settings

SIGN_OUT = "/api/auth/sign-out"


def _writes(app) -> list[tuple[str, str]]:
    """Every (method, path) of a route that writes, with "1" for each path parameter. Read
    from the OpenAPI schema, which lists every API route (only the frontend's catch-all GET
    is left out of it)."""
    found = []
    for path, operations in app.openapi()["paths"].items():
        for method in operations:
            if method.upper() not in {"GET", "HEAD", "OPTIONS"}:
                found.append((method.upper(), re.sub(r"\{[^}]+\}", "1", path)))
    return found


@pytest.fixture
def site(tmp_path) -> Settings:
    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<!doctype html><title>Vegapunk</title>")
    (static / "assets" / "app.js").write_text("console.log(1)")
    return Settings(data_dir=tmp_path / "data", static_dir=static, secure_cookies=False)


def test_every_write_under_api_needs_the_app_header(settings):
    app = create_app(settings)
    writes = _writes(app)
    # Health, setup and sign-in are writes like any other.
    assert ("POST", "/api/setup/admin") in writes and ("POST", "/api/auth/sign-in") in writes
    assert len(writes) > 30
    with TestClient(app) as anon:
        for method, path in writes:
            if path == SIGN_OUT:
                continue
            r = anon.request(method, path, headers=NO_APP_HEADER, json={})
            assert r.status_code == 403, (method, path, r.status_code)
            assert r.json() == {"detail": "Missing request header."}


def test_a_signed_in_admin_without_the_header_is_refused_too(signed_in):
    for method, path in _writes(signed_in.app):
        if path == SIGN_OUT:
            continue
        r = signed_in.request(method, path, headers=NO_APP_HEADER, json={})
        assert r.status_code == 403, (method, path)
    # Nothing was changed: still signed in.
    assert signed_in.get("/api/me").status_code == 200


def test_a_wrong_value_or_an_unknown_path_is_refused(client):
    r = client.post("/api/setup/admin", json=CREDENTIALS, headers={"X-Requested-With": "x"})
    assert r.status_code == 403
    assert client.post("/api/no-such-route", headers=NO_APP_HEADER).status_code == 403
    assert client.get("/api/setup/status", headers=NO_APP_HEADER).status_code == 200


def test_sign_out_needs_no_header(signed_in):
    assert signed_in.post(SIGN_OUT, headers=NO_APP_HEADER).status_code == 204
    assert signed_in.get("/api/me").status_code == 401


def test_setup_with_the_header_works(client):
    assert client.post("/api/setup/admin", json=CREDENTIALS).status_code == 201


@pytest.mark.parametrize(
    ("method", "path", "needed"),
    [
        ("GET", "/api/me", False),
        ("HEAD", "/api/me", False),
        ("OPTIONS", "/api/me", False),
        ("POST", "/api/auth/sign-out", False),
        ("POST", "/api/auth/sign-out/x", True),
        ("POST", "/api/health", True),
        ("DELETE", "/api", True),
        ("PATCH", "/api/x", True),
        ("POST", "/apis", False),
        ("POST", "/profile", False),
    ],
)
def test_which_requests_need_the_header(method, path, needed):
    assert needs_app_header(method, path) is needed


def _assert_security_headers(r) -> None:
    for name, value in SECURITY_HEADERS:
        assert r.headers.get_list(name.decode()) == [value.decode()], name


def test_every_response_carries_the_security_headers(site):
    with TestClient(create_app(site)) as c:
        _assert_security_headers(c.get("/api/health"))
        _assert_security_headers(c.get("/api/me"))  # 401
        _assert_security_headers(c.post("/api/setup/admin", headers=NO_APP_HEADER))  # 403
        _assert_security_headers(c.get("/"))  # the frontend
        _assert_security_headers(c.get("/settings"))
        _assert_security_headers(c.get("/assets/app.js"))
        _assert_security_headers(c.get("/assets/missing.js"))  # 404
        assert c.get("/").headers["x-frame-options"] == "DENY"
