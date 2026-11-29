from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request

from vegapunk.api.metrics import Range
from vegapunk.api.payloads import host_metrics_payload, host_payload, hosts_payload, utcnow
from vegapunk.auth.admin import Admin
from vegapunk.auth.routes import Db, require_admin
from vegapunk.capture.hosts import host_by_key

router = APIRouter(prefix="/api")
Admin_ = Annotated[Admin, Depends(require_admin)]


@router.get("/host")
def host(conn: Db, request: Request, _: Admin_) -> dict:
    return host_payload(
        conn,
        interval=request.app.state.settings.capture_interval,
        started_at=request.app.state.started_at,
        now=utcnow(),
    )


@router.get("/host/metrics")
def host_metrics(conn: Db, request: Request, _: Admin_, range: Range = "1h") -> dict:
    return host_metrics_payload(
        conn, range_=range, interval=request.app.state.settings.capture_interval
    )


# ---- by host. `/api/host` above is the host Vegapunk runs on; these name the host, so the
# same routes serve any other host there may be later.
def _host_id(conn, key: str) -> int:
    row = host_by_key(conn, key)
    if row is None:
        raise HTTPException(404, "No such host.")
    return row["id"]


@router.get("/hosts")
def hosts(conn: Db, _: Admin_) -> dict:
    return hosts_payload(conn)


@router.get("/hosts/{key}")
def one_host(key: str, conn: Db, request: Request, _: Admin_) -> dict:
    return host_payload(
        conn,
        interval=request.app.state.settings.capture_interval,
        started_at=request.app.state.started_at,
        now=utcnow(),
        host_id=_host_id(conn, key),
    )


@router.get("/hosts/{key}/metrics")
def one_host_metrics(key: str, conn: Db, request: Request, _: Admin_, range: Range = "1h") -> dict:
    return host_metrics_payload(
        conn,
        range_=range,
        interval=request.app.state.settings.capture_interval,
        host_id=_host_id(conn, key),
    )
