from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request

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
]


@router.get("/hosts/{key}/detail")
def one_host_detail(key: str, conn: Db, request: Request, _: Admin_) -> dict:
    settings = request.app.state.settings
    return host_detail_payload(
        conn,
        interval=settings.capture_interval,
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
        interval=request.app.state.settings.capture_interval,
        host_id=_host_id(conn, key),
    )
