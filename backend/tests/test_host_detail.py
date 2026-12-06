"""The deeper host readings, from the collector to the API."""

from datetime import timedelta

import pytest

from tests.helpers import now
from tests.hostroot import GIB, host_files, stat_line, write
from tests.test_hosts import OTHER, add_host
from vegapunk.api import host as host_api
from vegapunk.api.payloads import host_detail_payload, host_series_payload
from vegapunk.capture.collectors import (
    DETAIL_SOURCE,
    SOURCES,
    HostDetailCollector,
    build_collectors,
)
from vegapunk.capture.ingest import ingest
from vegapunk.capture.records import (
    METRICS,
    FilesystemInfo,
    HostInventory,
    HostReadings,
    Reading,
)
from vegapunk.capture.rollup import prune, rollup
from vegapunk.config import Settings, load_settings
from vegapunk.host.files import HostFiles


def readings(records) -> dict[tuple[str, str], float]:
    (found,) = [r for r in records if isinstance(r, HostReadings)]
    return {(v.metric, v.instance): v.value for v in found.values}


def bump(root, *, cores, vda, eth0):
    """Move the host's counters on, as the kernel would between two readings."""
    write(
        root / "proc/stat", "".join(stat_line(str(i), b, idle) for i, (b, idle) in enumerate(cores))
    )
    write(root / "proc/diskstats", f" 254 0 vda 1 0 {vda[0]} 0 1 0 {vda[1]} 0 0 0 0\n")
    write(root / "sys/class/net/eth0/statistics/rx_bytes", f"{eth0[0]}\n")
    write(root / "sys/class/net/eth0/statistics/tx_bytes", f"{eth0[1]}\n")


# ---- the collector
def test_the_first_reading_has_levels_but_no_rates(tmp_path):
    collector = HostDetailCollector(host_files(tmp_path))
    inventory, _ = records = collector.collect(now())
    got = readings(records)
    assert inventory == HostInventory(
        "Intel(R) N100",
        (FilesystemInfo("/", "/dev/vda1", "ext4"), FilesystemInfo("/mnt/tank", "tank", "zfs")),
    )
    assert (got["load1", ""], got["load5", ""], got["load15", ""]) == (0.47, 0.40, 0.29)
    assert (got["swap_used", ""], got["swap_total", ""]) == (262144 * 1024, 1048576 * 1024)
    assert (got["fs_used", "/"], got["fs_total", "/"], got["fs_pct", "/"]) == (
        40 * GIB,
        100 * GIB,
        40.0,
    )
    assert got["fs_pct", "/mnt/tank"] == 95.0
    assert got["temp", "coretemp Package id 0"] == 45.0
    assert got["temp_high", "coretemp Package id 0"] == 80.0
    assert got["temp_crit", "coretemp Package id 0"] == 100.0
    assert ("temp_high", "coretemp 2") not in got and ("temp_crit", "coretemp 2") not in got
    assert not any(m in ("cpu_core", "disk_read", "disk_write", "net_rx", "net_tx") for m, _ in got)
    assert {m for m, _ in got} <= set(METRICS)


def test_counters_become_rates_from_the_second_reading(tmp_path):
    collector = HostDetailCollector(host_files(tmp_path))
    t = now()
    collector.collect(t)
    # 10 s later: core 0 was busy for 25 of 100 ticks, core 1 for all 100; the disk read
    # 100 more sectors and wrote 20 more; the interface received 5,000 bytes and sent 1,000.
    bump(tmp_path, cores=((125, 975), (600, 500)), vda=(2100, 1020), eth0=(13_000, 5_000))
    got = readings(collector.collect(t + timedelta(seconds=10)))
    assert (got["cpu_core", "0"], got["cpu_core", "1"]) == (25.0, 100.0)
    assert (got["disk_read", "vda"], got["disk_write", "vda"]) == (5120.0, 1024.0)
    assert (got["net_rx", "eth0"], got["net_tx", "eth0"]) == (500.0, 100.0)
    assert ("disk_read", "vdb") not in got  # it is gone from the second reading


def test_a_counter_that_went_backwards_gives_no_rate_for_that_reading(tmp_path):
    collector = HostDetailCollector(host_files(tmp_path))
    t = now()
    collector.collect(t)
    bump(tmp_path, cores=((5, 5), (600, 500)), vda=(10, 10), eth0=(100, 5_000))
    got = readings(collector.collect(t + timedelta(seconds=10)))
    assert ("cpu_core", "0") not in got and got["cpu_core", "1"] == 100.0
    assert ("disk_read", "vda") not in got and ("net_rx", "eth0") not in got
    # and the reading after that is measured from the new, lower counters
    bump(tmp_path, cores=((10, 10), (600, 600)), vda=(20, 10), eth0=(1_100, 5_000))
    got = readings(collector.collect(t + timedelta(seconds=20)))
    assert got["cpu_core", "0"] == 50.0 and got["cpu_core", "1"] == 0.0
    assert got["disk_read", "vda"] == 512.0 and got["net_rx", "eth0"] == 100.0


def test_two_readings_at_the_same_moment_give_no_rates(tmp_path):
    collector = HostDetailCollector(host_files(tmp_path))
    t = now()
    collector.collect(t)
    got = readings(collector.collect(t))
    assert not any(m in ("disk_read", "net_rx", "cpu_core") for m, _ in got)


def test_a_host_that_is_not_mounted_is_an_error_for_this_source_only(tmp_path):
    collector = HostDetailCollector(HostFiles(tmp_path / "absent"))
    with pytest.raises(RuntimeError, match="/proc is not mounted"):
        collector.collect(now())
    assert DETAIL_SOURCE == collector.name and DETAIL_SOURCE not in SOURCES


def test_the_collector_is_built_only_when_the_host_is_mounted(tmp_path):
    base = Settings(data_dir=tmp_path, static_dir=None, secure_cookies=False)
    assert [c.name for c in build_collectors(base)] == ["host", "docker"]
    mounted = Settings(data_dir=tmp_path, static_dir=None, secure_cookies=False, host_root=tmp_path)
    assert [c.name for c in build_collectors(mounted)] == ["host", "docker", "host_detail"]
    assert load_settings({}).host_root is None
    assert load_settings({"VEGAPUNK_HOST_ROOT": " /host "}).host_root == tmp_path.__class__("/host")


# ---- storing
def store(conn, at, *values, host_id=1):
    ingest(conn, at, [HostReadings(tuple(Reading(*v) for v in values))], host_id=host_id)


def test_readings_are_stored_once_and_an_unknown_metric_is_refused(conn):
    t = now()
    store(conn, t, ("load1", "", 0.5), ("fs_pct", "/", 40.0))
    store(conn, t, ("load1", "", 0.7), ("fs_pct", "/", 40.0))  # the same moment again
    rows = conn.execute("SELECT metric, instance, res, value FROM host_series ORDER BY metric")
    assert [tuple(r) for r in rows] == [("fs_pct", "/", 0, 40.0), ("load1", "", 0, 0.7)]
    with pytest.raises(ValueError, match="Unknown metric"):
        store(conn, t, ("load1", "", 0.9), ("made_up", "", 1.0))
    assert conn.execute("SELECT value FROM host_series WHERE metric = 'load1'").fetchone()[0] == 0.7


def test_the_inventory_replaces_the_filesystems_it_listed_before(conn):
    t = now()
    ingest(conn, t, [HostInventory("N100", (FilesystemInfo("/", "/dev/a", "ext4"),))])
    later = HostInventory(None, (FilesystemInfo("/mnt/x", "/dev/b", "xfs"),))
    ingest(conn, t + timedelta(seconds=15), [later])
    assert [r["mount"] for r in conn.execute("SELECT mount FROM host_filesystems")] == ["/mnt/x"]
    assert conn.execute("SELECT cpu_model FROM hosts WHERE id = 1").fetchone()[0] is None


def test_series_are_rolled_up_and_pruned_like_the_other_metrics(conn):
    t = now().replace(minute=7, second=0)
    for i, value in enumerate((10.0, 20.0, 30.0)):
        store(
            conn, t + timedelta(seconds=15 * i), ("temp", "cpu", value), ("load1", "", value / 10)
        )
    rollup(conn, t + timedelta(seconds=45))
    rolled = conn.execute(
        "SELECT metric, instance, value FROM host_series WHERE res = 300 ORDER BY metric"
    ).fetchall()
    assert [tuple(r) for r in rolled] == [("load1", "", 2.0), ("temp", "cpu", 20.0)]

    prune(conn, t + timedelta(days=2))
    assert conn.execute("SELECT count(*) FROM host_series WHERE res = 0").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM host_series WHERE res = 300").fetchone()[0] == 2
    prune(conn, t + timedelta(days=31))
    assert conn.execute("SELECT count(*) FROM host_series").fetchone()[0] == 0


# ---- the payloads
def detail(conn, t, **over):
    args = {"interval": 15, "now": t, "configured": True}
    return host_detail_payload(conn, **{**args, **over})


def test_detail_before_any_reading_is_empty_not_an_error(conn):
    got = detail(conn, now(), configured=False)
    assert (got["configured"], got["available"], got["error"]) == (False, False, None)
    assert got["load"] is None and got["swap"] is None and got["cpu_model"] is None
    for key in ("cores", "filesystems", "disks", "interfaces", "temperatures"):
        assert got[key] == []


def test_detail_shows_the_newest_reading(tmp_path, conn):
    collector = HostDetailCollector(host_files(tmp_path, cores=tuple((1, 9) for _ in range(11))))
    t = now()
    ingest(conn, t - timedelta(seconds=10), collector.collect(t - timedelta(seconds=10)))
    bump(
        tmp_path,
        cores=tuple((1 + i, 9 + (100 - i)) for i in range(11)),
        vda=(2100, 1020),
        eth0=(13_000, 5_000),
    )
    ingest(conn, t, collector.collect(t))
    got = detail(conn, t)
    assert (got["configured"], got["available"], got["error"]) == (True, True, None)
    assert got["observed_at"].endswith("Z") and got["cpu_model"] == "Intel(R) N100"
    assert got["load"] == {"1": 0.47, "5": 0.4, "15": 0.29}
    assert got["swap"] == {"used": 262144 * 1024, "total": 1048576 * 1024}
    assert [c["name"] for c in got["cores"]] == [str(i) for i in range(11)]  # 2 before 10
    assert got["cores"][3] == {"name": "3", "pct": 3.0}
    assert got["filesystems"] == [
        {
            "mount": "/",
            "device": "/dev/vda1",
            "fstype": "ext4",
            "used": 40 * GIB,
            "total": 100 * GIB,
        },
        {
            "mount": "/mnt/tank",
            "device": "tank",
            "fstype": "zfs",
            "used": 950 * GIB,
            "total": 1000 * GIB,
        },
    ]
    assert got["disks"] == [{"name": "vda", "disk_read": 5120.0, "disk_write": 1024.0}]
    assert got["interfaces"] == [{"name": "eth0", "net_rx": 500.0, "net_tx": 100.0}]
    assert {"name": "coretemp 2", "temp": 41.5, "temp_high": None, "temp_crit": None} in got[
        "temperatures"
    ]
    assert {
        "name": "coretemp Package id 0",
        "temp": 45.0,
        "temp_high": 80.0,
        "temp_crit": 100.0,
    } in got["temperatures"]


def test_old_readings_are_not_shown_as_current(conn):
    t = now()
    store(conn, t - timedelta(minutes=5), ("load1", "", 0.5))
    got = detail(conn, t)
    assert got["available"] is False and got["load"] is None and got["observed_at"] is None


def test_detail_reports_its_sources_error_and_is_per_host(conn):
    from vegapunk.db import transaction

    t = now()
    add_host(conn)
    store(conn, t, ("load1", "", 0.5), ("load5", "", 0.4), ("load15", "", 0.3))
    store(conn, t, ("load1", "", 9.0), ("load5", "", 9.0), ("load15", "", 9.0), host_id=OTHER)
    with transaction(conn):
        conn.execute(
            "INSERT INTO capture_status (host_id, source, last_attempt_at, last_error) "
            "VALUES (?, 'host_detail', 'x', 'The host''s /proc is not mounted.')",
            (OTHER,),
        )
    assert detail(conn, t)["load"]["1"] == 0.5 and detail(conn, t)["error"] is None
    other = detail(conn, t, host_id=OTHER)
    assert other["load"]["1"] == 9.0 and "not mounted" in other["error"]


def test_series_give_one_line_per_instance_and_cap_how_many(conn):
    t = now()
    for i in range(3):
        at = t - timedelta(seconds=15 * (2 - i))
        store(conn, at, *((("cpu_core", str(c), float(c + i))) for c in range(20)))
    got = host_series_payload(conn, metric="cpu_core", range_="1h", interval=15)
    assert (got["metric"], got["range"], got["resolution_seconds"]) == ("cpu_core", "1h", 15)
    names = [i["instance"] for i in got["instances"]]
    assert names == [str(c) for c in range(4, 20)]  # the 16 busiest, in numeric order
    assert [p["value"] for p in got["instances"][0]["points"]] == [4.0, 5.0, 6.0]
    assert got["instances"][0]["points"][0]["ts"].endswith("Z")


def test_series_with_no_data_and_for_another_host(conn):
    t = now()
    add_host(conn)
    assert host_series_payload(conn, metric="temp", range_="1h", interval=15)["instances"] == []
    store(conn, t, ("temp", "cpu", 50.0), host_id=OTHER)
    assert host_series_payload(conn, metric="temp", range_="1h", interval=15)["instances"] == []
    other = host_series_payload(conn, metric="temp", range_="1h", interval=15, host_id=OTHER)
    assert [i["instance"] for i in other["instances"]] == ["cpu"]


def test_long_ranges_read_the_rollups(conn):
    t = now()
    store(conn, t, ("load1", "", 1.0))
    rollup(conn, t)
    got = host_series_payload(conn, metric="load1", range_="24h", interval=15)
    assert got["resolution_seconds"] == 300 and len(got["instances"][0]["points"]) == 1


# ---- the routes
def test_the_metric_names_the_api_accepts_are_the_ones_capture_stores():
    from typing import get_args

    assert get_args(host_api.SeriesMetric) == METRICS


def test_detail_and_series_require_sign_in(client):
    assert client.get("/api/hosts/local/detail").status_code == 401
    assert client.get("/api/hosts/local/series?metric=load1").status_code == 401


def test_detail_and_series_routes(signed_in, conn):
    t = now()
    store(conn, t, ("load1", "", 0.5), ("load5", "", 0.4), ("load15", "", 0.3))
    body = signed_in.get("/api/hosts/local/detail").json()
    assert body["available"] is True and body["load"]["1"] == 0.5
    assert body["configured"] is False  # the test app has no host mounts
    series = signed_in.get("/api/hosts/local/series?metric=load1&range=1h").json()
    assert [i["instance"] for i in series["instances"]] == [""]


@pytest.mark.parametrize(
    "query", ["", "?metric=made_up", "?metric=load1&range=1y", "?metric=load1;DROP", "?metric="]
)
def test_a_bad_metric_or_range_is_rejected(signed_in, query):
    assert signed_in.get(f"/api/hosts/local/series{query}").status_code == 422


def test_detail_and_series_for_an_unknown_host_are_404(signed_in):
    assert signed_in.get("/api/hosts/nope/detail").status_code == 404
    assert signed_in.get("/api/hosts/nope/series?metric=load1").status_code == 404
