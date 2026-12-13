"""Web search settings: storage, the API and the limits."""

import pytest
from fastapi.testclient import TestClient

from tests.conftest import CREDENTIALS, NO_APP_HEADER
from vegapunk.app import create_app
from vegapunk.options.schema import OPTIONS, Options
from vegapunk.web.client import JSON_OFF
from vegapunk.web.store import identity_names, image_name


class FakeWeb:
    def __init__(self, reason=None):
        self.reason = reason
        self.tested: list[str] = []

    def test(self, base_url):
        self.tested.append(base_url)
        return self.reason


@pytest.fixture
def web():
    return FakeWeb()


@pytest.fixture
def api(settings, web):
    with TestClient(create_app(settings, make_web=lambda: web)) as client:
        assert client.post("/api/setup/admin", json=CREDENTIALS).status_code == 201
        yield client


def put(api, **body):
    body = {"enabled": False, "searxng_url": None, "trusted_sites": [], **body}
    return api.put("/api/settings/web", json=body)


def test_get_web_defaults(api):
    assert api.get("/api/settings/web").json() == {
        "enabled": False,
        "searxng_url": None,
        "trusted_sites": [],
    }


def test_put_web_saves(api):
    sites = ["Docs.Example.org", "docs.example.org ", "example.com"]
    got = put(api, enabled=True, searxng_url=" http://searx.lan:8080 ", trusted_sites=sites)
    assert got.status_code == 200
    expected = {
        "enabled": True,
        "searxng_url": "http://searx.lan:8080",
        "trusted_sites": ["docs.example.org", "example.com"],
    }
    assert got.json() == expected
    assert api.get("/api/settings/web").json() == expected


def test_put_web_at_most_fifty_sites(api):
    assert put(api, trusted_sites=[f"s{i}.example.org" for i in range(50)]).status_code == 200
    assert put(api, trusted_sites=[f"s{i}.example.org" for i in range(51)]).status_code == 422


def test_put_web_on_needs_address(api):
    got = put(api, enabled=True)
    assert got.status_code == 422
    assert got.json()["detail"] == "Enter the SearXNG address to turn web search on."
    assert put(api, enabled=True, searxng_url="  ").status_code == 422


@pytest.mark.parametrize(
    "url",
    [
        "ftp://searx.lan",
        "searx.lan:8080",
        "http://",
        "http://user:pw@searx.lan",
        "http://user@searx.lan",
        "http://searx.lan/#top",
        "http://searx.lan:99999",
        "http://searx lan",
    ],
)
def test_put_web_bad_url(api, url):
    assert put(api, searxng_url=url).status_code == 422


@pytest.mark.parametrize("url", ["http://192.168.1.5:8080", "https://searx.example.org/path"])
def test_put_web_private_address_accepted(api, url):
    assert put(api, enabled=True, searxng_url=url).status_code == 200


def test_put_web_bad_site(api):
    got = put(api, trusted_sites=["example.com", "http://nope"])
    assert got.status_code == 422
    assert "http://nope" in got.json()["detail"]
    assert put(api, trusted_sites=["localhost"]).status_code == 422


def test_web_test_route(settings, web):
    with TestClient(create_app(settings, make_web=lambda: web)) as api:
        api.post("/api/setup/admin", json=CREDENTIALS)
        url = {"searxng_url": "http://searx.lan:8080"}
        ok = api.post("/api/settings/web/test", json=url).json()
        assert ok["ok"] is True and web.tested == ["http://searx.lan:8080"]
        web.reason = "SearXNG could not be reached."
        assert api.post("/api/settings/web/test", json=url).json() == {
            "ok": False,
            "message": "SearXNG could not be reached.",
        }
        web.reason = JSON_OFF
        assert api.post("/api/settings/web/test", json=url).json() == {
            "ok": False,
            "message": JSON_OFF,
        }
        assert api.post("/api/settings/web/test", json={"searxng_url": "x"}).status_code == 422


def test_web_routes_need_admin_and_header(client, signed_in):
    anon = TestClient(client.app)
    assert anon.get("/api/settings/web").status_code == 401
    assert anon.put("/api/settings/web", json={"enabled": False}).status_code == 401
    assert anon.post("/api/settings/web/test", json={"searxng_url": "http://a"}).status_code == 401
    assert (
        signed_in.put(
            "/api/settings/web", json={"enabled": False}, headers=NO_APP_HEADER
        ).status_code
        == 403
    )
    test = signed_in.post(
        "/api/settings/web/test", json={"searxng_url": "http://a"}, headers=NO_APP_HEADER
    )
    assert test.status_code == 403


def test_web_options_defaults():
    web = Options.defaults().web
    assert (web.max_searches, web.max_pages, web.max_page_chars) == (5, 5, 12000)
    bounds = {o.name: (o.min, o.max) for o in OPTIONS if o.group == "web"}
    assert bounds == {
        "web.max_searches": (0, 20),
        "web.max_pages": (0, 20),
        "web.max_page_chars": (2000, 50_000),
    }


def test_identity_names(api, conn):
    assert identity_names(conn) == ()
    conn.execute("UPDATE hosts SET hostname = 'ohara.lan', name = 'Ohara' WHERE id = 1")
    conn.commit()
    assert identity_names(conn) == ("ohara.lan", "ohara", "Ohara")
    conn.execute("UPDATE hosts SET hostname = 'ohara', name = '' WHERE id = 1")
    conn.commit()
    assert identity_names(conn) == ("ohara",)


def add_container(conn, cid, name, image, removed=None):
    conn.execute(
        "INSERT INTO containers (id, name, image, state, restart_count, first_seen_at, "
        "last_seen_at, removed_at) VALUES (?, ?, ?, 'running', 0, '2026-12-13T00:00:00Z', "
        "'2026-12-13T00:00:00Z', ?)",
        (cid, name, image, removed),
    )
    conn.commit()


def test_image_name():
    assert image_name("ghcr.io/searxng/searxng:2024.1.1") == "searxng"
    assert image_name("jellyfin/jellyfin") == "jellyfin"
    assert image_name("nginx@sha256:abc") == "nginx"
    assert image_name("registry:5000/team/app:1") == "app"


def test_identity_names_keep_the_software_out(api, conn):
    # A display name that isn't a host name gives no first label.
    conn.execute("UPDATE hosts SET hostname = 'nas', name = 'My server v1.2' WHERE id = 1")
    conn.commit()
    assert identity_names(conn) == ("nas", "My server v1.2")
    # A dotted display name gives its first label.
    conn.execute("UPDATE hosts SET name = 'Ohara.home.arpa' WHERE id = 1")
    conn.commit()
    assert identity_names(conn) == ("nas", "Ohara.home.arpa", "Ohara")
    # The SearXNG host only when dotted.
    assert identity_names(conn, "searxng") == ("nas", "Ohara.home.arpa", "Ohara")
    assert identity_names(conn, "SearXNG.lan")[-1] == "searxng.lan"
    # Common default host names name the OS, not this host.
    for generic in ("ubuntu", "RaspberryPi", "docker-desktop", "truenas", "localhost"):
        conn.execute("UPDATE hosts SET hostname = ?, name = '' WHERE id = 1", (generic,))
        conn.commit()
        assert identity_names(conn) == ()
    conn.execute("UPDATE hosts SET hostname = 'raspberrypi.local' WHERE id = 1")
    conn.commit()
    assert identity_names(conn) == ("raspberrypi.local",)
    # A current container's name or its image's name is the software's.
    conn.execute("UPDATE hosts SET hostname = 'jellyfin', name = 'Nextcloud' WHERE id = 1")
    conn.commit()
    assert identity_names(conn) == ("jellyfin", "Nextcloud")
    add_container(conn, "a" * 64, "media", "jellyfin/jellyfin:10.10")
    add_container(conn, "b" * 64, "nextcloud", "nextcloud:29")
    assert identity_names(conn) == ()
    add_container(conn, "c" * 64, "searxng.lan", "searxng/searxng", removed="2026-12-13T01:00Z")
    assert identity_names(conn, "searxng.lan") == ("searxng.lan",)  # removed: still a name
