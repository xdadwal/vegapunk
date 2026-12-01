import pytest
from fastapi.testclient import TestClient

from vegapunk.app import create_app
from vegapunk.config import Settings

OK = {"username": "admin", "password": "correct horse"}
BAD = {"username": "admin", "password": "wrong"}


def test_me_requires_sign_in(admin_client):
    assert admin_client.get("/api/me").status_code == 401


def test_sign_in_then_me_then_sign_out(admin_client):
    r = admin_client.post("/api/auth/sign-in", json=OK)
    assert r.status_code == 204
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "samesite=lax" in cookie
    assert admin_client.get("/api/me").json()["username"] == "admin"
    assert admin_client.post("/api/auth/sign-out").status_code == 204
    assert admin_client.get("/api/me").status_code == 401


def test_sign_out_without_a_session_still_succeeds(admin_client):
    assert admin_client.post("/api/auth/sign-out").status_code == 204


def test_wrong_password_and_unknown_user_look_the_same(admin_client):
    a = admin_client.post("/api/auth/sign-in", json=BAD)
    b = admin_client.post("/api/auth/sign-in", json={"username": "nobody", "password": "wrong"})
    assert a.status_code == b.status_code == 401
    assert a.json() == b.json()


def test_sixth_try_is_paused_even_with_the_right_password(admin_client):
    for _ in range(5):
        admin_client.post("/api/auth/sign-in", json=BAD)
    r = admin_client.post("/api/auth/sign-in", json=OK)
    assert r.status_code == 429
    assert int(r.headers["retry-after"]) > 0
    assert "locked_until" in r.json()


def test_paused_attempts_do_not_extend_the_pause(admin_client, conn):
    for _ in range(5):
        admin_client.post("/api/auth/sign-in", json=BAD)
    admin_client.post("/api/auth/sign-in", json=OK)
    assert conn.execute("SELECT count(*) FROM sign_in_failures").fetchone()[0] == 5


def test_success_clears_earlier_failures(admin_client, conn):
    admin_client.post("/api/auth/sign-in", json=BAD)
    admin_client.post("/api/auth/sign-in", json=OK)
    assert conn.execute("SELECT count(*) FROM sign_in_failures").fetchone()[0] == 0


def test_garbage_cookie_is_401(admin_client):
    admin_client.cookies.set("vegapunk_session", "garbage")
    assert admin_client.get("/api/me").status_code == 401


def test_setup_signs_you_in(client):
    client.post("/api/setup/admin", json=OK)
    assert client.get("/api/me").status_code == 200


def test_secure_flag_follows_setting(tmp_path):
    settings = Settings(data_dir=tmp_path / "d", static_dir=None, secure_cookies=True)
    with TestClient(create_app(settings), base_url="https://testserver") as c:
        r = c.post("/api/setup/admin", json=OK)
    assert "secure" in r.headers["set-cookie"].lower()


# ---- the setup token


@pytest.fixture
def guarded(tmp_path, capsys):
    """An app that asks for the setup token, and the token it printed."""
    settings = Settings(
        data_dir=tmp_path / "g", static_dir=None, secure_cookies=False, setup_token=True
    )
    app = create_app(settings)
    with TestClient(app) as c:
        printed = capsys.readouterr().err
        c.token = printed.split("Setup token: ")[1].split()[0]
        c.printed = printed
        yield c


def test_no_token_is_asked_for_unless_the_setting_is_on(client, capsys):
    assert "Setup token" not in capsys.readouterr().err
    assert client.get("/api/setup/status").json() == {
        "admin_created": False,
        "token_required": False,
    }


def test_the_token_is_printed_once_and_is_long(guarded):
    assert guarded.printed.count("Setup token: ") == 1
    assert len(guarded.token) >= 24
    assert guarded.app.state.setup_token == guarded.token
    assert guarded.get("/api/setup/status").json() == {
        "admin_created": False,
        "token_required": True,
    }


@pytest.mark.parametrize("given", [None, "", "wrong", "x" * 24])
def test_the_account_is_not_created_without_the_right_token(guarded, given):
    body = OK if given is None else {**OK, "setup_token": given}
    r = guarded.post("/api/setup/admin", json=body)
    assert r.status_code == 403 and "docker logs vegapunk" in r.json()["detail"]
    assert guarded.token not in r.text
    assert guarded.get("/api/setup/status").json()["admin_created"] is False


def test_a_token_that_is_too_long_is_422(guarded):
    r = guarded.post("/api/setup/admin", json={**OK, "setup_token": "x" * 201})
    assert r.status_code == 422


def test_the_right_token_creates_the_account_and_is_then_dropped(guarded):
    r = guarded.post("/api/setup/admin", json={**OK, "setup_token": f" {guarded.token}\n"})
    assert r.status_code == 201 and guarded.get("/api/me").status_code == 200
    assert guarded.app.state.setup_token is None
    assert guarded.get("/api/setup/status").json() == {
        "admin_created": True,
        "token_required": False,
    }
    # a second account is the usual 409, whatever token comes with it
    for extra in ({}, {"setup_token": guarded.token}, {"setup_token": "wrong"}):
        assert guarded.post("/api/setup/admin", json={**OK, **extra}).status_code == 409


def test_no_token_is_printed_once_the_account_exists(tmp_path, capsys):
    settings = Settings(
        data_dir=tmp_path / "g", static_dir=None, secure_cookies=False, setup_token=True
    )
    with TestClient(create_app(settings)) as c:
        first = capsys.readouterr().err.split("Setup token: ")[1].split()[0]
        assert c.post("/api/setup/admin", json={**OK, "setup_token": first}).status_code == 201
    with TestClient(create_app(settings)) as c:
        assert "Setup token" not in capsys.readouterr().err
        assert c.app.state.setup_token is None
        assert c.get("/api/setup/status").json()["token_required"] is False


def test_a_restart_before_setup_prints_a_new_token(tmp_path, capsys):
    settings = Settings(
        data_dir=tmp_path / "g", static_dir=None, secure_cookies=False, setup_token=True
    )
    tokens = []
    for _ in range(2):
        with TestClient(create_app(settings)) as c:
            tokens.append(capsys.readouterr().err.split("Setup token: ")[1].split()[0])
            assert c.post("/api/setup/admin", json=OK).status_code == 403
    assert tokens[0] != tokens[1]
    with TestClient(create_app(settings)) as c:
        capsys.readouterr()
        assert c.post("/api/setup/admin", json={**OK, "setup_token": tokens[0]}).status_code == 403
