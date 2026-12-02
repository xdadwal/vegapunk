from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request

from vegapunk.ai.store import conversation_for_container
from vegapunk.api.metrics import Range
from vegapunk.api.payloads import NAME, container_payload, containers_payload, utcnow
from vegapunk.api.queries import container_row_by_name
from vegapunk.auth.admin import Admin
from vegapunk.auth.routes import Db, require_admin
from vegapunk.github import store as github
from vegapunk.options import app_options, capture_interval

router = APIRouter(prefix="/api")
Admin_ = Annotated[Admin, Depends(require_admin)]


def _interval(request: Request) -> int:
    """The capture interval now, from the settings file: what "stale" is measured against."""
    return capture_interval(app_options(request.app))


@router.get("/containers")
def containers(conn: Db, request: Request, _: Admin_) -> dict:
    payload = containers_payload(conn, interval=_interval(request), now=utcnow())
    # Each container's linked repository, added here and not in the payload, which the
    # agent's own tools also read.
    repos = github.list_repos(conn)
    if not repos:
        return payload
    for item in payload["items"]:
        repo = github.link_for(conn, item["name"], item["image"], repos)["repo"]
        if repo is not None:
            item["repo"] = {k: repo[k] for k in ("owner", "name", "url", "update")}
    return payload


@router.get("/containers/{name}")
def container(conn: Db, request: Request, name: str, _: Admin_, range: Range = "1h") -> dict:
    payload = container_payload(
        conn,
        name,
        range_=range,
        interval=_interval(request),
        now=utcnow(),
    )
    if payload is None:
        raise HTTPException(404, f"No container named {name}")
    # The conversation with the agent about this container, if one was started. Added here and
    # not in the payload, which the agent's own tools also read.
    found = container_row_by_name(conn, name) if NAME.match(name) else None
    asked = conversation_for_container(conn, found[0]["id"]) if found else None
    return {
        **payload,
        "conversation_id": asked["id"] if asked else None,
        # The GitHub repository this container goes with, and how that was chosen.
        "repo_link": github.link_for(conn, payload["name"], payload["image"]),
    }
