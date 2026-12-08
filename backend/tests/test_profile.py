import pytest
from fastapi.testclient import TestClient

from tests.conftest import NO_APP_HEADER
from vegapunk.app import create_app

OK = {"username": "admin", "password": "correct horse"}


def test_update_display_name_and_username(signed_in):
    r = signed_in.patch("/api/me", json={"display_name": "Akira", "username": "akira"})
    assert r.status_code == 200
    assert r.json()["display_name"] == "Akira"
    assert signed_in.get("/api/me").json()["username"] == "akira"


def test_display_name_is_trimmed(signed_in):
    r = signed_in.patch("/api/me", json={"display_name": "  Akira  "})
    assert r.json()["display_name"] == "Akira"


@pytest.mark.parametrize(
    "body", [{"username": "Bad Name"}, {"display_name": "  "}, {"display_name": "x" * 65}]
)
def test_update_rejects_invalid(signed_in, body):
    assert signed_in.patch("/api/me", json=body).status_code == 422


def test_change_password(signed_in):
    r = signed_in.post(
        "/api/me/password",
        json={"current_password": "correct horse", "new_password": "battery staple"},
    )
    assert r.status_code == 204
    assert signed_in.get("/api/me").status_code == 200
    signed_in.post("/api/auth/sign-out")
    r = signed_in.post(
        "/api/auth/sign-in", json={"username": "admin", "password": "battery staple"}
    )
    assert r.status_code == 204


def test_change_password_needs_the_current_one(signed_in):
    r = signed_in.post(
        "/api/me/password", json={"current_password": "wrong", "new_password": "battery staple"}
    )
    assert r.status_code == 400
    assert r.json() == {"detail": "Your current password doesn't match."}


def test_change_password_rejects_a_short_new_one(signed_in):
    r = signed_in.post(
        "/api/me/password", json={"current_password": "correct horse", "new_password": "short"}
    )
    assert r.status_code == 422


def test_change_password_signs_out_other_sessions(signed_in, settings):
    with TestClient(create_app(settings)) as other:
        assert other.post("/api/auth/sign-in", json=OK).status_code == 204
        assert other.get("/api/me").status_code == 200
        signed_in.post(
            "/api/me/password",
            json={"current_password": "correct horse", "new_password": "battery staple"},
        )
        assert other.get("/api/me").status_code == 401
    assert signed_in.get("/api/me").status_code == 200


def test_profile_routes_require_sign_in(client):
    assert client.patch("/api/me", json={}).status_code == 401
    body = {"current_password": "a", "new_password": "b" * 10}
    assert client.post("/api/me/password", json=body).status_code == 401
    assert client.get("/api/me/sessions").status_code == 401
    r = client.post("/api/me/sessions/sign-out-others", headers={"X-Requested-With": "vegapunk"})
    assert r.status_code == 401


def test_me_says_when_the_password_was_last_changed(signed_in):
    assert signed_in.get("/api/me").json()["password_changed_at"] is None  # never since setup
    signed_in.post(
        "/api/me/password",
        json={"current_password": "correct horse", "new_password": "battery staple"},
    )
    assert signed_in.get("/api/me").json()["password_changed_at"] is not None


def test_sessions_counts_other_sign_ins_and_gives_the_limits(signed_in, settings):
    body = signed_in.get("/api/me/sessions").json()
    assert body["others"] == 0
    assert body["expires_at"] is not None
    assert (body["session_lifetime"], body["max_failures"], body["lockout"]) == (
        30 * 86400,
        5,
        900,
    )
    with TestClient(create_app(settings)) as other:
        assert other.post("/api/auth/sign-in", json=OK).status_code == 204
        assert signed_in.get("/api/me/sessions").json()["others"] == 1


def test_sign_out_others_keeps_this_sign_in(signed_in, settings):
    with TestClient(create_app(settings)) as other:
        assert other.post("/api/auth/sign-in", json=OK).status_code == 204
        r = signed_in.post(
            "/api/me/sessions/sign-out-others", headers={"X-Requested-With": "vegapunk"}
        )
        assert r.status_code == 204
        assert other.get("/api/me").status_code == 401
    assert signed_in.get("/api/me").status_code == 200
    assert signed_in.get("/api/me/sessions").json()["others"] == 0


def test_sign_out_others_needs_the_request_header(signed_in):
    assert (
        signed_in.post("/api/me/sessions/sign-out-others", headers=NO_APP_HEADER).status_code == 403
    )


def test_sessions_leaves_out_sign_ins_older_than_a_shortened_lifetime(signed_in, settings):
    from datetime import UTC, datetime, timedelta

    from vegapunk.auth.sessions import count_others
    from vegapunk.db import connect
    from vegapunk.options import Options

    with TestClient(create_app(settings)) as other:
        assert other.post("/api/auth/sign-in", json=OK).status_code == 204
    conn = connect(settings.db_path)
    try:
        later = datetime.now(UTC) + timedelta(hours=2)
        opts = Options.defaults()
        assert count_others(conn, None, later, opts) == 2  # both still valid at 30 days
        short = opts.replace({"sign_in.session_lifetime": timedelta(hours=1)})
        assert count_others(conn, None, later, short) == 0  # both now too old to be used
    finally:
        conn.close()
