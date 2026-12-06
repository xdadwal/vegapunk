from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from vegapunk.ai.store import conversation_for_host
from vegapunk.api.metrics import Range
from vegapunk.api.payloads import (
    host_detail_payload,
    host_metrics_payload,
    host_payload,
    host_series_payload,
    hosts_payload,
    utcnow,
)
from vegapunk.auth.admin import Admin
from vegapunk.auth.routes import Db, require_admin
from vegapunk.capture.hosts import clean_name, host_by_key, rename_host
from vegapunk.options import app_options, capture_interval

router = APIRouter(prefix="/api")
Admin_ = Annotated[Admin, Depends(require_admin)]


def _interval(request: Request) -> int:
    """The capture interval now, from the settings file: what "stale" is measured against."""
    return capture_interval(app_options(request.app))


@router.get("/host")
def host(conn: Db, request: Request, _: Admin_) -> dict:
    return host_payload(
        conn,
        interval=_interval(request),
        started_at=request.app.state.started_at,
        now=utcnow(),
    )


@router.get("/host/metrics")
def host_metrics(conn: Db, request: Request, _: Admin_, range: Range = "1h") -> dict:
    return host_metrics_payload(conn, range_=range, interval=_interval(request))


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


def _one_host(conn, request: Request, host_id: int) -> dict:
    payload = host_payload(
        conn,
        interval=_interval(request),
        started_at=request.app.state.started_at,
        now=utcnow(),
        host_id=host_id,
    )
    # The conversation with the agent about this host, if one was started. Added here and not
    # in the payload, which the agent's own tools also read.
    asked = conversation_for_host(conn, host_id)
    return {**payload, "conversation_id": asked["id"] if asked else None}


@router.get("/hosts/{key}")
def one_host(key: str, conn: Db, request: Request, _: Admin_) -> dict:
    return _one_host(conn, request, _host_id(conn, key))


class HostIn(BaseModel):
    # What to call the host on screen. Empty or null goes back to the host's own name.
    name: str | None = None


@router.put("/hosts/{key}")
def rename(key: str, body: HostIn, conn: Db, request: Request, _: Admin_) -> dict:
    host_id = _host_id(conn, key)
    try:
        name = clean_name(body.name)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    rename_host(conn, host_id, name)
    return _one_host(conn, request, host_id)


@router.get("/hosts/{key}/metrics")
def one_host_metrics(key: str, conn: Db, request: Request, _: Admin_, range: Range = "1h") -> dict:
    return host_metrics_payload(
        conn,
        range_=range,
        interval=_interval(request),
        host_id=_host_id(conn, key),
    )


# The same names as `capture.records.METRICS` (a test keeps them in step). A Literal, so
# anything else is refused before it reaches a query.
SeriesMetric = Literal[
    "load1",
    "load5",
    "load15",
    "cpu_core",
    "swap_used",
    "swap_total",
    "fs_used",
    "fs_total",
    "fs_pct",
    "disk_read",
    "disk_write",
    "net_rx",
    "net_tx",
    "temp",
    "temp_high",
    "temp_crit",
]


@router.get("/hosts/{key}/detail")
def one_host_detail(key: str, conn: Db, request: Request, _: Admin_) -> dict:
    settings = request.app.state.settings
    return host_detail_payload(
        conn,
        interval=_interval(request),
        now=utcnow(),
        configured=settings.host_root is not None,
        host_id=_host_id(conn, key),
    )


@router.get("/hosts/{key}/series")
def one_host_series(
    key: str, conn: Db, request: Request, _: Admin_, metric: SeriesMetric, range: Range = "1h"
) -> dict:
    return host_series_payload(
        conn,
        metric=metric,
        range_=range,
        interval=_interval(request),
        host_id=_host_id(conn, key),
    )
