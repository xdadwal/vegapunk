from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, StrictInt

from vegapunk.ai.redact import scrub_secret
from vegapunk.api.payloads import NAME
from vegapunk.api.queries import container_row_by_name, live_container_rows
from vegapunk.api.security import AppHeader
from vegapunk.auth.admin import Admin
from vegapunk.auth.routes import Db, require_admin
from vegapunk.github import store
from vegapunk.github.client import GitHubError
from vegapunk.github.refresh import check_repo

router = APIRouter(prefix="/api")
Admin_ = Annotated[Admin, Depends(require_admin)]


class TokenIn(BaseModel):
    # A GitHub token, or null to forget the saved one.
    token: str | None = None


class RepoIn(BaseModel):
    repo: str  # owner/name, or a github.com address


class LinkIn(BaseModel):
    mode: Literal["auto", "none", "manual"]
    repo_id: StrictInt | None = None


def _client(conn, request: Request):
    token = store.load_token(conn, request.app.state.crypto_key)
    return request.app.state.make_github(token), token


def _state(conn) -> dict:
    """The token's state (never the token) and the repositories, each with the containers
    it is linked to now."""
    repos = store.list_repos(conn)
    linked: dict[int, list[str]] = {r["id"]: [] for r in repos}
    for row in live_container_rows(conn):
        repo = store.link_for(conn, row["name"], row["image"], repos)["repo"]
        if repo is not None:
            linked[repo["id"]].append(row["name"])
    return {
        **store.token_state(conn),
        # What the token can read, as GitHub last listed it, to pick repositories from.
        **store.available(conn),
        "repos": [{**r, "containers": sorted(linked[r["id"]])} for r in repos],
    }


@router.get("/github")
def get_github(conn: Db, _: Admin_) -> dict:
    return _state(conn)


@router.put("/github/token")
def put_token(body: TokenIn, conn: Db, request: Request, _: Admin_) -> dict:
    """Save or forget the token. A new token is tried first, by listing what it can read:
    one GitHub rejects is not saved, and the list is kept to pick repositories from. The
    list belongs to its token, so it goes when the token does."""
    token = body.token.strip() if isinstance(body.token, str) else None
    listed = None
    if token:
        client = request.app.state.make_github(token)
        try:
            listed = client.my_repos()
        except GitHubError as exc:
            if "rejected the token" in str(exc):
                raise HTTPException(422, str(exc)) from None
            # GitHub could not be asked just now: keep the token, and list later.
        finally:
            client.close()
    try:
        store.save_token(conn, request.app.state.crypto_key, body.token)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    if listed is None:
        store.clear_available(conn)
    else:
        store.save_available(conn, listed, datetime.now(UTC))
    return _state(conn)


@router.post("/github/available")
def refresh_available(conn: Db, request: Request, _: Admin_, __: None = AppHeader) -> dict:
    """Ask GitHub again which repositories the saved token can read."""
    client, token = _client(conn, request)
    try:
        if token is None:
            raise HTTPException(422, "Save a GitHub token first.")
        try:
            listed = client.my_repos()
        except GitHubError as exc:
            raise HTTPException(422, scrub_secret(str(exc), token)) from None
    finally:
        client.close()
    store.save_available(conn, listed, datetime.now(UTC))
    return _state(conn)


@router.post("/github/repos", status_code=201)
def add_repo(body: RepoIn, conn: Db, request: Request, _: Admin_) -> dict:
    """Link a repository. GitHub is asked about it first, so a name that does not exist, or
    a private one the token cannot read, is refused here and not found out later."""
    try:
        owner, name = store.parse_repo(body.repo)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    client, token = _client(conn, request)
    now = datetime.now(UTC)
    try:
        info = client.repo(owner, name)
        try:
            repo = store.add_repo(conn, info, now)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        check_repo(conn, client, repo, now)
    except GitHubError as exc:
        raise HTTPException(422, scrub_secret(str(exc), token)) from None
    finally:
        client.close()
    return _state(conn)


@router.delete("/github/repos/{repo_id}", status_code=204)
def remove_repo(repo_id: int, conn: Db, _: Admin_) -> Response:
    store.remove_repo(conn, repo_id)
    return Response(status_code=204)


@router.post("/github/repos/{repo_id}/check")
def check_now(repo_id: int, conn: Db, request: Request, _: Admin_, __: None = AppHeader) -> dict:
    repo = store.get_repo(conn, repo_id)
    if repo is None:
        raise HTTPException(404, "That repository isn't linked.")
    client, _token = _client(conn, request)
    try:
        check_repo(conn, client, repo, datetime.now(UTC))
    finally:
        client.close()
    return _state(conn)


@router.put("/containers/{name}/repo")
def link_container(name: str, body: LinkIn, conn: Db, _: Admin_) -> dict:
    found = container_row_by_name(conn, name) if NAME.match(name) else None
    if found is None:
        raise HTTPException(404, f"No container named {name[:80]}")
    try:
        store.set_link(conn, found[0]["name"], body.mode, body.repo_id)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    return store.link_for(conn, found[0]["name"], found[0]["image"])
