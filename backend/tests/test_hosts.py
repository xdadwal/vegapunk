"""Captured data belongs to a host. There is one today, but nothing may assume so."""

from datetime import timedelta

import pytest

from tests.helpers import facts, host_sample, listing, now, obs, set_status
from tests.test_db import _at
from vegapunk.api.payloads import (
    container_payload,
    containers_payload,
    host_metrics_payload,
    host_payload,
)
from vegapunk.capture.hosts import LOCAL_HOST_ID, LOCAL_HOST_KEY, host_by_key, list_hosts
from vegapunk.capture.ingest import ingest
from vegapunk.capture.records import ContainerList, ContainerSample, HostFacts, HostSample
from vegapunk.capture.rollup import rollup
from vegapunk.db import connect, migrate, transaction

OTHER = 2


def add_host(conn, key="other", id=OTHER):
    with transaction(conn):
        conn.execute("INSERT INTO hosts (id, key) VALUES (?, ?)", (id, key))
    return id


# ---- the migration
def test_0009_keeps_everything_under_the_local_host(tmp_path):
    conn = connect(tmp_path / "v.db")
    _at(conn, 8)
    conn.execute(
        "INSERT INTO host (id, hostname, os, kernel, docker_version, cpu_count, mem_total, "
        "boot_time) VALUES (1, 'nas', 'TrueNAS', '6.1', '29.0', 8, 16000, "
        "'2026-11-01T00:00:00+00:00')"
    )
    conn.execute(
        "INSERT INTO host_metrics (res, ts, cpu_pct, mem_used, mem_total, disk_used, disk_total) "
        "VALUES (0, 100, 1.5, 2, 3, 4, 5), (300, 0, 2.5, 6, 7, 8, 9)"
    )
    conn.execute(
        "INSERT INTO capture_status VALUES ('host', 'a', 'b', NULL), ('docker', 'c', NULL, 'boom')"
    )
    conn.execute(
        "INSERT INTO containers (id, name, image, state, restart_count, first_seen_at, "
        "last_seen_at) VALUES ('a', 'web', 'img', 'running', 0, 'x', 'y')"
    )
    migrate(conn)

    (host,) = list_hosts(conn)
    assert (host["id"], host["key"]) == (LOCAL_HOST_ID, LOCAL_HOST_KEY)
    assert (host["hostname"], host["os"], host["cpu_count"], host["mem_total"]) == (
        "nas",
        "TrueNAS",
        8,
        16000,
    )
    assert host["boot_time"] == "2026-11-01T00:00:00+00:00" and host["cpu_model"] is None
    metrics = [tuple(r) for r in conn.execute("SELECT * FROM host_metrics ORDER BY res")]
    assert metrics == [(1, 0, 100, 1.5, 2, 3, 4, 5), (1, 300, 0, 2.5, 6, 7, 8, 9)]
    status = [tuple(r) for r in conn.execute("SELECT * FROM capture_status ORDER BY source")]
    assert status == [(1, "docker", "c", None, "boom"), (1, "host", "a", "b", None)]
    assert conn.execute("SELECT host_id FROM containers").fetchone()[0] == 1
    names = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "host" not in names and not any(n.endswith("_new") for n in names)


def test_0009_on_a_database_that_never_captured_still_has_the_local_host(tmp_path):
    conn = connect(tmp_path / "v.db")
    _at(conn, 8)
    migrate(conn)
    (host,) = list_hosts(conn)
    assert (host["id"], host["key"], host["hostname"]) == (1, "local", None)


# ---- finding a host
@pytest.mark.parametrize("key", ["", "Local", "a/b", "../x", "-x", "x" * 64, "lo cal", "local\n"])
def test_a_malformed_key_finds_no_host(conn, key):
    assert host_by_key(conn, key) is None


def test_host_by_key(conn):
    assert host_by_key(conn, "local")["id"] == LOCAL_HOST_ID
    assert host_by_key(conn, "nope") is None


# ---- one host's data never shows as another's
def test_ingest_refuses_a_host_that_does_not_exist(conn):
    with pytest.raises(ValueError, match="Unknown host"):
        ingest(conn, now(), [HostFacts("x", "y", "z", "1", 1, 1)], host_id=99)
    assert conn.execute("SELECT count(*) FROM hosts").fetchone()[0] == 1


def test_two_hosts_keep_their_own_facts_samples_and_containers(conn):
    t = now()
    add_host(conn)
    facts(conn, t)
    host_sample(conn, t, cpu=10.0)
    listing(conn, t, obs("a", "web"))
    ingest(
        conn,
        t,
        [
            HostFacts("pi", "Debian", "6.6", "27.0", 4, 8_000),
            HostSample(77.0, 900, 1_000, 50, 100, t - timedelta(days=1)),
            ContainerList((obs("z", "web", state="exited"), obs("y", "cache"))),
            ContainerSample("y", 3.0, 10, 100),
        ],
        host_id=OTHER,
    )
    kwargs = {"interval": 15, "started_at": t, "now": t}
    local, other = host_payload(conn, **kwargs), host_payload(conn, **kwargs, host_id=OTHER)
    assert (local["key"], local["hostname"], local["latest"]["cpu_pct"]) == ("local", "nas", 10.0)
    assert (other["key"], other["hostname"], other["latest"]["cpu_pct"]) == ("other", "pi", 77.0)
    assert local["containers"] == {"total": 1, "running": 1, "needs_attention": 0}
    assert other["containers"] == {"total": 2, "running": 1, "needs_attention": 1}
    # the same container name on both hosts: each host sees its own
    assert [i["id"] for i in containers_payload(conn, interval=15, now=t)["items"]] == ["a"]
    assert container_payload(conn, "web", range_="1h", interval=15, now=t)["id"] == "a"
    assert container_payload(conn, "cache", range_="1h", interval=15, now=t) is None


def test_a_listing_from_one_host_does_not_remove_anothers_containers(conn):
    t = now()
    add_host(conn)
    listing(conn, t, obs("a", "web"))
    ingest(conn, t, [ContainerList((obs("z", "db"),))], host_id=OTHER)
    listing(conn, t + timedelta(seconds=15), obs("a", "web"))
    removed = dict(conn.execute("SELECT id, removed_at FROM containers").fetchall())
    assert removed == {"a": None, "z": None}
    ingest(conn, t + timedelta(seconds=30), [ContainerList(())], host_id=OTHER)
    removed = dict(conn.execute("SELECT id, removed_at FROM containers").fetchall())
    assert removed["a"] is None and removed["z"] is not None


def test_metrics_history_and_rollups_are_per_host(conn):
    t = now()
    add_host(conn)
    host_sample(conn, t, cpu=10.0)
    ingest(conn, t, [HostSample(90.0, 1, 2, 3, 4, t)], host_id=OTHER)
    rollup(conn, t)
    rolled = conn.execute(
        "SELECT host_id, cpu_pct FROM host_metrics WHERE res = 300 ORDER BY host_id"
    ).fetchall()
    assert [tuple(r) for r in rolled] == [(1, 10.0), (2, 90.0)]
    local = host_metrics_payload(conn, range_="1h", interval=15)
    other = host_metrics_payload(conn, range_="1h", interval=15, host_id=OTHER)
    assert [p["cpu_pct"] for p in local["points"]] == [10.0]
    assert [p["cpu_pct"] for p in other["points"]] == [90.0]


def test_capture_status_is_per_host(conn):
    t = now()
    add_host(conn)
    set_status(conn, "docker", t, error="Can't reach Docker")
    kwargs = {"interval": 15, "started_at": t, "now": t}
    assert host_payload(conn, **kwargs)["capture"]["sources"]["docker"]["error"] is not None
    other = host_payload(conn, **kwargs, host_id=OTHER)["capture"]["sources"]["docker"]
    assert other == {"ok": False, "stale": False, "last_success_at": None, "error": None}


# ---- the API
def test_hosts_routes_require_sign_in(client):
    for path in ("/api/hosts", "/api/hosts/local", "/api/hosts/local/metrics"):
        assert client.get(path).status_code == 401


def test_the_hosts_list_has_the_local_host(signed_in, conn):
    assert signed_in.get("/api/hosts").json() == {
        "items": [{"key": "local", "name": None, "hostname": None, "os": None}]
    }
    facts(conn, now())
    assert signed_in.get("/api/hosts").json() == {
        "items": [{"key": "local", "name": None, "hostname": "nas", "os": "TrueNAS"}]
    }


def test_a_host_by_key_is_the_same_as_the_local_host_routes(signed_in, conn):
    t = now()
    facts(conn, t)
    host_sample(conn, t, cpu=42.5)
    by_key, local = signed_in.get("/api/hosts/local").json(), signed_in.get("/api/host").json()
    by_key.pop("now"), local.pop("now")
    assert by_key.pop("conversation_id") is None  # only the by-key route links the chat
    assert by_key == local and by_key["key"] == "local"
    assert (
        signed_in.get("/api/hosts/local/metrics?range=1h").json()
        == signed_in.get("/api/host/metrics?range=1h").json()
    )


@pytest.mark.parametrize("key", ["nope", "Local", "x" * 64, "a%2Fb", "..", "local%0A"])
def test_an_unknown_or_malformed_host_is_404(signed_in, key):
    for path in (f"/api/hosts/{key}", f"/api/hosts/{key}/metrics"):
        r = signed_in.get(path)
        assert r.status_code == 404, path
        assert "nope" not in r.text and key not in r.json().get("detail", "")


def test_an_unknown_range_is_rejected_for_a_host(signed_in):
    assert signed_in.get("/api/hosts/local/metrics?range=1y").status_code == 422


def test_another_hosts_data_is_served_under_its_own_key_only(signed_in, conn):
    t = now()
    add_host(conn)
    ingest(conn, t, [HostFacts("pi", "Debian", "6.6", "27.0", 4, 8_000)], host_id=OTHER)
    assert signed_in.get("/api/hosts/other").json()["hostname"] == "pi"
    assert signed_in.get("/api/hosts/local").json()["hostname"] is None
    assert signed_in.get("/api/host").json()["hostname"] is None
