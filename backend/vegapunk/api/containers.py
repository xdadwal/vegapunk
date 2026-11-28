from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request

from vegapunk.ai.store import conversation_for_container
from vegapunk.api.metrics import Range
from vegapunk.api.payloads import NAME, container_payload, containers_payload, utcnow
from vegapunk.api.queries import container_row_by_name
from vegapunk.auth.admin import Admin
from vegapunk.auth.routes import Db, require_admin

router = APIRouter(prefix="/api")
Admin_ = Annotated[Admin, Depends(require_admin)]


@router.get("/containers")
def containers(conn: Db, request: Request, _: Admin_) -> dict:
    return containers_payload(
        conn, interval=request.app.state.settings.capture_interval, now=utcnow()
    )


@router.get("/containers/{name}")
def container(conn: Db, request: Request, name: str, _: Admin_, range: Range = "1h") -> dict:
    payload = container_payload(
        conn,
        name,
        range_=range,
        interval=request.app.state.settings.capture_interval,
        now=utcnow(),
    )
    if payload is None:
        raise HTTPException(404, f"No container named {name}")
    # The conversation with the agent about this container, if one was started. Added here and
    # not in the payload, which the agent's own tools also read.
    found = container_row_by_name(conn, name) if NAME.match(name) else None
    asked = conversation_for_container(conn, found[0]["id"]) if found else None
    return {**payload, "conversation_id": asked["id"] if asked else None}
