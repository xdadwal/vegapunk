import sqlite3
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StringConstraints

from vegapunk.api.security import AppHeader
from vegapunk.auth import admin as admin_store
from vegapunk.auth import sessions, setup_token
from vegapunk.auth.admin import MIN_PASSWORD_LENGTH, USERNAME_PATTERN, Admin
from vegapunk.auth.passwords import hash_password, verify_password
from vegapunk.auth.sessions import LOCKOUT, MAX_FAILURES
from vegapunk.db import get_db, transaction
from vegapunk.options import Options, app_options

router = APIRouter(prefix="/api")

Db = Annotated[sqlite3.Connection, Depends(get_db)]

# Verified against when the username is unknown, so both failures take similar time.
_DUMMY_HASH = hash_password("not-a-real-password")


def _now() -> datetime:
    return datetime.now(UTC)


def _set_session_cookie(response: Response, request: Request, token: str, opts: Options) -> None:
    # The same options the session was created with, so the cookie and the session end together.
    response.set_cookie(
        sessions.SESSION_COOKIE,
        token,
        max_age=int(opts.sign_in.session_lifetime.total_seconds()),
        httponly=True,
        samesite="lax",
        secure=request.app.state.settings.secure_cookies,
        path="/",
    )


def session_token(
    token: Annotated[str | None, Cookie(alias=sessions.SESSION_COOKIE)] = None,
) -> str | None:
    return token


def require_admin(
    conn: Db, request: Request, token: Annotated[str | None, Depends(session_token)]
) -> Admin:
    admin = admin_store.get_admin(conn)
    if admin is None or not token:
        raise HTTPException(401, "Not signed in.")
    if not sessions.session_is_valid(conn, token, _now(), app_options(request.app)):
        raise HTTPException(401, "Not signed in.")
    return admin


DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


class ProfileIn(BaseModel):
    username: str | None = Field(default=None, pattern=USERNAME_PATTERN)
    display_name: DisplayName | None = None


class PasswordIn(BaseModel):
    current_password: str
    new_password: str = Field(min_length=MIN_PASSWORD_LENGTH)


class SignInIn(BaseModel):
    username: str
    password: str


class AdminOut(BaseModel):
    username: str
    display_name: str
    created_at: datetime
    password_changed_at: datetime | None = None

    @classmethod
    def of(cls, admin: Admin) -> "AdminOut":
        return cls(
            username=admin.username,
            display_name=admin.display_name,
            created_at=admin.created_at,
            password_changed_at=admin.password_changed_at,
        )


class SetupIn(BaseModel):
    username: str = Field(pattern=USERNAME_PATTERN)
    password: str = Field(min_length=MIN_PASSWORD_LENGTH)
    display_name: str | None = Field(default=None, min_length=1, max_length=64)
    setup_token: str | None = Field(default=None, max_length=200)


WRONG_TOKEN = (
    "That setup token is not right. Vegapunk printed it when it started: "
    "run `docker logs vegapunk` on the host."
)


def _expected_token(request: Request) -> str | None:
    return getattr(request.app.state, "setup_token", None)


@router.get("/setup/status")
def setup_status(conn: Db, request: Request) -> dict[str, bool]:
    created = admin_store.get_admin(conn) is not None
    return {
        "admin_created": created,
        "token_required": not created and _expected_token(request) is not None,
    }


@router.post("/setup/admin", status_code=201)
def create_admin(body: SetupIn, conn: Db, request: Request, response: Response) -> AdminOut:
    now = _now()
    opts = app_options(request.app)
    expected = _expected_token(request)
    # An account that exists is the 409 below whatever the token; the token guards only the
    # first one.
    if expected is not None and admin_store.get_admin(conn) is None:
        if not setup_token.matches(expected, body.setup_token):
            raise HTTPException(403, WRONG_TOKEN)
    try:
        with transaction(conn):
            admin = admin_store.create_admin(
                conn,
                username=body.username,
                display_name=body.display_name or body.username,
                password=body.password,
                now=now,
            )
            token = sessions.create_session(conn, now, opts)
    except admin_store.AdminExists:
        raise HTTPException(409, "The admin account already exists.") from None
    request.app.state.setup_token = None  # used: it opens nothing any more
    _set_session_cookie(response, request, token, opts)
    return AdminOut.of(admin)


@router.post("/auth/sign-in", status_code=204)
def sign_in(body: SignInIn, conn: Db, request: Request) -> Response:
    now = _now()
    opts = app_options(request.app)  # read once: the lock, its message and the session agree
    until: datetime | None = None
    token: str | None = None
    # The whole check-verify-record sequence is one transaction, so a burst of parallel
    # guesses is handled one at a time and the lockout counts every one of them.
    with transaction(conn):
        until = sessions.locked_until(conn, now, opts)
        if until is None:
            admin = admin_store.get_admin(conn)
            if admin is not None and admin.username == body.username:
                ok = verify_password(body.password, admin.password_hash)
            else:
                verify_password(body.password, _DUMMY_HASH)
                ok = False
            if ok:
                sessions.clear_failures(conn)
                token = sessions.create_session(conn, now, opts)
            else:
                sessions.record_failure(conn, now, opts)
    if until is not None:
        seconds = max(1, int((until - now).total_seconds()))
        return JSONResponse(
            {
                "detail": f"Sign-in is paused after {MAX_FAILURES} failed tries.",
                "locked_until": until.isoformat(),
            },
            status_code=429,
            headers={"Retry-After": str(seconds)},
        )
    if token is None:
        raise HTTPException(401, "That username or password doesn't match.")
    response = Response(status_code=204)
    _set_session_cookie(response, request, token, opts)
    return response


@router.post("/auth/sign-out", status_code=204)
def sign_out(conn: Db, token: Annotated[str | None, Depends(session_token)]) -> Response:
    if token:
        with transaction(conn):
            sessions.delete_session(conn, token)
    response = Response(status_code=204)
    response.delete_cookie(sessions.SESSION_COOKIE, path="/")
    return response


@router.get("/me")
def me(admin: Annotated[Admin, Depends(require_admin)]) -> AdminOut:
    return AdminOut.of(admin)


@router.patch("/me")
def update_me(body: ProfileIn, conn: Db, _: Annotated[Admin, Depends(require_admin)]) -> AdminOut:
    admin = admin_store.update_admin(conn, username=body.username, display_name=body.display_name)
    return AdminOut.of(admin)


@router.post("/me/password", status_code=204)
def change_password(
    body: PasswordIn,
    conn: Db,
    admin: Annotated[Admin, Depends(require_admin)],
    token: Annotated[str | None, Depends(session_token)],
) -> Response:
    if not verify_password(body.current_password, admin.password_hash):
        raise HTTPException(400, "Your current password doesn't match.")
    with transaction(conn):
        admin_store.set_password(conn, body.new_password, _now())
        sessions.delete_all_sessions(conn, except_token=token)
    return Response(status_code=204)


@router.get("/me/sessions")
def my_sessions(
    conn: Db,
    request: Request,
    _: Annotated[Admin, Depends(require_admin)],
    token: Annotated[str | None, Depends(session_token)],
) -> dict:
    """This sign-in's end, the other sign-ins still open, and the sign-in limits."""
    opts = app_options(request.app)
    expires = sessions.expires_at(conn, token, opts) if token else None
    return {
        "expires_at": expires.isoformat() if expires else None,
        "others": sessions.count_others(conn, token, _now(), opts),
        "session_lifetime": int(opts.sign_in.session_lifetime.total_seconds()),
        "max_failures": MAX_FAILURES,
        "lockout": int(LOCKOUT.total_seconds()),
    }


@router.post("/me/sessions/sign-out-others", status_code=204, dependencies=[AppHeader])
def sign_out_others(
    conn: Db,
    _: Annotated[Admin, Depends(require_admin)],
    token: Annotated[str | None, Depends(session_token)],
) -> Response:
    """End every sign-in but this one."""
    with transaction(conn):
        sessions.delete_all_sessions(conn, except_token=token)
    return Response(status_code=204)
