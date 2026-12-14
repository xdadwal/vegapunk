"""Linked GitHub repositories: the client, what is stored, matching, and the API."""

import inspect
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from tests.conftest import CREDENTIALS, NO_APP_HEADER
from tests.helpers import listing, now, obs
from vegapunk.app import create_app
from vegapunk.github import store
from vegapunk.github.client import API, GitHub, GitHubError
from vegapunk.github.refresh import Refresher, check_due, check_repo

TOKEN = "github_pat_SECRETSECRETSECRET1234"
T = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)


class FakeHub:
    """A stand-in for api.github.com: repositories by "owner/name", and every request."""

    def __init__(self, repos=None):
        self.repos = (
            repos
            if repos is not None
            else {
                "Acme/Web": {"description": "The web app", "release": "v2.1.0"},
                "acme/api": {"description": None, "release": None},
                "acme/secret": {"private": True, "release": "v0.3.0"},
            }
        )
        self.requests: list[httpx.Request] = []
        self.fail: httpx.Response | Exception | None = None
        self.more: list[dict] = []  # extra rows for the list of what the token can read
        # Public repositories a fine-grained token was given. None: every one of them.
        self.granted: set[str] | None = None

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def make(self, token):
        return GitHub(token, transport=self.transport())

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if isinstance(self.fail, Exception):
            raise self.fail
        if self.fail is not None:
            return self.fail
        authed = request.headers.get("authorization") == f"Bearer {TOKEN}"
        if request.url.path == "/user/repos":
            if not authed:
                return httpx.Response(401, json={"message": "Bad credentials"})
            page = int(request.url.params.get("page", "1"))
            rows = [
                {
                    "name": k.split("/")[1],
                    "owner": {"login": k.split("/")[0]},
                    "private": bool(v.get("private")),
                }
                for k, v in sorted(self.repos.items())
            ] + self.more
            return httpx.Response(200, json=rows[(page - 1) * 100 : page * 100])
        parts = request.url.path.strip("/").split("/")
        if parts[3:] == ["collaborators"]:
            full = "/".join(parts[1:3]).lower()
            given = self.granted is None or full in self.granted
            return httpx.Response(200 if authed and given else 403, json=[])
        key = next((k for k in self.repos if k.lower() == "/".join(parts[1:3]).lower()), None)
        repo = self.repos.get(key) if key else None
        if repo is None or (repo.get("private") and not authed):
            return httpx.Response(404, json={"message": "Not Found"})
        owner, name = key.split("/")
        if parts[3:] == []:
            return httpx.Response(
                200,
                json={
                    "name": name,
                    "owner": {"login": owner},
                    "description": repo.get("description"),
                    "default_branch": "main",
                    "private": bool(repo.get("private")),
                },
            )
        if parts[3:] == ["releases", "latest"]:
            if not repo.get("release"):
                return httpx.Response(404, json={"message": "Not Found"})
            return httpx.Response(
                200,
                json={
                    "tag_name": repo["release"],
                    "name": f"Release {repo['release']}",
                    "published_at": "2026-11-20T10:00:00Z",
                    "html_url": f"https://github.com/{key}/releases/tag/{repo['release']}",
                },
            )
        return httpx.Response(404, json={"message": "Not Found"})


@pytest.fixture
def hub():
    return FakeHub()


# ---- the client
def test_public_surface_is_exactly_the_read_methods():
    public = {n for n in vars(GitHub) if not n.startswith("_")}
    assert public == {
        "close",
        "repo",
        "latest_release",
        "releases",
        "issues",
        "directory",
        "file",
        "search_code",
        "my_repos",
        "pulls",
        "pull",
        "pull_files",
    }


def test_the_host_is_fixed_and_every_request_is_a_get(hub):
    client = hub.make(TOKEN)
    client.repo("acme", "web")
    client.latest_release("acme", "web")
    assert API == "https://api.github.com"
    assert {r.method for r in hub.requests} == {"GET"}
    assert {r.url.host for r in hub.requests} == {"api.github.com"}
    assert all(r.headers["authorization"] == f"Bearer {TOKEN}" for r in hub.requests)
    assert "base_url" not in inspect.signature(GitHub.__init__).parameters


def test_no_token_sends_no_authorization(hub):
    hub.make(None).repo("acme", "web")
    assert "authorization" not in hub.requests[0].headers


def test_repo_and_latest_release(hub):
    client = hub.make(None)
    assert client.repo("acme", "web") == {
        "owner": "Acme",
        "name": "Web",
        "description": "The web app",
        "default_branch": "main",
        "private": False,
    }
    assert client.latest_release("acme", "web") == {
        "tag": "v2.1.0",
        "name": "Release v2.1.0",
        "published_at": "2026-11-20T10:00:00Z",
        "url": "https://github.com/Acme/Web/releases/tag/v2.1.0",
    }
    assert client.latest_release("acme", "api") is None


@pytest.mark.parametrize(
    "owner,name",
    [
        ("../x", "web"),
        ("acme", ".."),
        ("acme", "a/b"),
        ("a b", "web"),
        ("", "web"),
        ("acme", ""),
        ("acme", "web?x=1"),
        ("-acme", "web"),
        ("a" * 40, "web"),
        (7, "web"),
    ],
)
def test_names_that_are_not_githubs_never_reach_a_request(hub, owner, name):
    with pytest.raises(GitHubError):
        hub.make(None).repo(owner, name)
    assert hub.requests == []


@pytest.mark.parametrize(
    "response,text",
    [
        (httpx.Response(401, json={}), "GitHub rejected the token."),
        (httpx.Response(404, json={}), "GitHub has no such repository, or it can't be read."),
        (httpx.Response(301, headers={"location": "https://evil.example/"}), "moved"),
        (httpx.Response(500, json={}), "GitHub answered with an error (500)."),
        (httpx.Response(200, content=b"<html>"), "could not be read"),
        (httpx.ConnectError("boom " + TOKEN), "Couldn't reach GitHub."),
        (
            httpx.Response(
                403, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1795953600"}
            ),
            "GitHub's request limit is used up until",
        ),
    ],
)
def test_errors_are_short_sentences_without_the_token(hub, response, text):
    hub.fail = response
    with pytest.raises(GitHubError) as caught:
        hub.make(TOKEN).repo("acme", "web")
    assert text in str(caught.value) and TOKEN not in str(caught.value)
    assert len(hub.requests) == 1  # a redirect is not followed


def test_without_a_token_errors_say_a_token_would_help(hub):
    with pytest.raises(GitHubError, match="A private repository needs a GitHub token."):
        hub.make(None).repo("acme", "secret")
    hub.fail = httpx.Response(429, headers={"x-ratelimit-remaining": "0"})
    with pytest.raises(GitHubError, match="A GitHub token raises the limit."):
        hub.make(None).repo("acme", "web")


# ---- parsing, matching and versions
@pytest.mark.parametrize(
    "text,pair",
    [
        ("acme/web", ("acme", "web")),
        ("  Acme/Web.js ", ("Acme", "Web.js")),
        ("https://github.com/acme/web", ("acme", "web")),
        ("github.com/acme/web.git", ("acme", "web")),
        ("https://www.github.com/acme/web/", ("acme", "web")),
    ],
)
def test_parse_repo(text, pair):
    assert store.parse_repo(text) == pair


@pytest.mark.parametrize(
    "text",
    [
        "",
        "acme",
        "acme/",
        "/web",
        "acme/web/extra",
        "https://gitlab.com/acme/web",
        "https://github.com/acme",
        "acme/..",
        "a b/web",
        "https://github.com.evil.example/a/b",
    ],
)
def test_parse_repo_refuses_what_is_not_a_repository(text):
    with pytest.raises(ValueError):
        store.parse_repo(text)


@pytest.mark.parametrize(
    "image,parts",
    [
        ("nginx", ("nginx", None)),
        ("nginx:1.25", ("nginx", "1.25")),
        ("ghcr.io/Acme/Web:v2", ("acme/web", "v2")),
        ("localhost:5000/team/app:3", ("team/app", "3")),
        ("registry.example.com:443/app", ("app", None)),
        ("library/redis@sha256:abc", ("library/redis", None)),
        ("acme/web:1.0@sha256:abc", ("acme/web", "1.0")),
    ],
)
def test_image_parts(image, parts):
    assert store.image_parts(image) == parts


REPOS = [
    {"id": 1, "owner": "acme", "name": "web"},
    {"id": 2, "owner": "other", "name": "web"},
    {"id": 3, "owner": "acme", "name": "media-server"},
]


@pytest.mark.parametrize(
    "container,image,repo_id",
    [
        ("anything", "ghcr.io/other/web:1", 2),  # the image names the owner too
        ("anything", "docker.io/someone/web:1", 1),  # the image's own name
        ("media_server-1", "python:3.12", 3),  # the container's name, replica number aside
        ("MediaServer", "python:3.12", 3),
        ("web", "nginx:1", 1),
        ("db", "postgres:16", None),
        ("webserver", "nginx:1", None),  # close is not a match
    ],
)
def test_match_repo(container, image, repo_id):
    found = store.match_repo(container, image, REPOS)
    assert (found["id"] if found else None) == repo_id


@pytest.mark.parametrize(
    "running,latest,state",
    [
        ("1.2.0", "v1.2.1", "available"),
        ("v2", "2.0.1", "available"),
        ("1.10", "1.9.9", "current"),
        ("1.2.3", "v1.2.3", "current"),
        ("1.2.3-alpine", "v1.3.0", "available"),
        ("3", "v2.9", "current"),
        ("latest", "v1.0.0", "unknown"),
        (None, "v1.0.0", "unknown"),
        ("1.2.3", None, "unknown"),
        ("1.2.3", "nightly", "unknown"),
        ("sha-abc123", "v1.0.0", "unknown"),
    ],
)
def test_update_state(running, latest, state):
    assert store.update_state(running, latest) == state


# ---- what is stored
def add(conn, hub, owner="acme", name="web", at=T):
    client = hub.make(None)
    repo = store.add_repo(conn, client.repo(owner, name), at)
    check_repo(conn, client, repo, at)
    return store.get_repo(conn, repo["id"])


def test_a_repo_is_added_once_under_githubs_own_spelling(conn, hub):
    repo = add(conn, hub)
    assert (repo["owner"], repo["name"], repo["url"]) == (
        "Acme",
        "Web",
        "https://github.com/Acme/Web",
    )
    assert repo["latest"]["tag"] == "v2.1.0" and repo["error"] is None
    assert repo["latest"]["published_at"] == "2026-11-20T10:00:00Z"
    with pytest.raises(ValueError, match="already linked"):
        store.add_repo(conn, {"owner": "ACME", "name": "web"}, T)
    assert len(store.list_repos(conn)) == 1


def test_the_list_is_capped(conn):
    for i in range(store.MAX_REPOS):
        store.add_repo(conn, {"owner": "acme", "name": f"r{i}"}, T)
    with pytest.raises(ValueError, match="up to 50"):
        store.add_repo(conn, {"owner": "acme", "name": "one-more"}, T)


def test_a_failed_check_keeps_what_was_known_and_says_why(conn, hub):
    repo = add(conn, hub)
    hub.fail = httpx.Response(500, json={})
    check_repo(conn, hub.make(None), repo, T + timedelta(hours=7))
    again = store.get_repo(conn, repo["id"])
    assert again["latest"]["tag"] == "v2.1.0" and "error (500)" in again["error"]
    hub.fail = None
    check_repo(conn, hub.make(None), repo, T + timedelta(hours=8))
    assert store.get_repo(conn, repo["id"])["error"] is None


def test_text_and_links_from_github_are_kept_plain_and_short(conn):
    repo = store.add_repo(conn, {"owner": "acme", "name": "web", "description": "x" * 900}, T)
    assert len(repo["description"]) == 300
    store.save_check(
        conn,
        repo["id"],
        T,
        info={"description": "line one\nline\x1b[31m two"},
        release={
            "tag": "v1\n.0",
            "name": None,
            "published_at": "not a time",
            "url": "javascript:alert(1)",
        },
    )
    got = store.get_repo(conn, repo["id"])
    assert got["description"] == "line one line[31m two"
    assert got["latest"] == {"tag": "v1 .0", "name": None, "published_at": None, "url": None}


def test_the_token_is_stored_encrypted_and_only_its_hint_is_shown(conn):
    from cryptography.fernet import Fernet

    key = Fernet.generate_key()
    assert store.token_state(conn) == {"token_saved": False, "token_hint": None}
    store.save_token(conn, key, f"  {TOKEN} ")
    raw = conn.execute("SELECT * FROM github_settings").fetchone()
    assert TOKEN not in "".join(str(v) for v in tuple(raw))
    assert store.load_token(conn, key) == TOKEN
    assert store.token_state(conn) == {"token_saved": True, "token_hint": "git…1234"}
    assert store.load_token(conn, Fernet.generate_key()) is None  # unreadable: as if none
    store.save_token(conn, key, None)
    assert store.load_token(conn, key) is None and store.token_state(conn)["token_saved"] is False


@pytest.mark.parametrize("bad", ["", "   ", "a b", "x" * 301, "tok\nen"])
def test_a_token_that_cannot_be_one_is_refused(conn, bad):
    from cryptography.fernet import Fernet

    with pytest.raises(ValueError):
        store.save_token(conn, Fernet.generate_key(), bad)


def test_links_are_automatic_until_chosen_and_follow_the_container_name(conn, hub):
    web = add(conn, hub)
    api = add(conn, hub, name="api")
    auto = store.link_for(conn, "web", "nginx:2.0.0")
    assert (auto["mode"], auto["repo"]["id"]) == ("auto", web["id"])
    assert (auto["repo"]["running"], auto["repo"]["update"]) == ("2.0.0", "available")
    assert store.link_for(conn, "db", "postgres:16") == {"mode": "auto", "repo": None}

    store.set_link(conn, "web", "manual", api["id"])
    chosen = store.link_for(conn, "web", "nginx:2.0.0")
    assert (chosen["mode"], chosen["repo"]["id"], chosen["repo"]["update"]) == (
        "manual",
        api["id"],
        "unknown",
    )
    store.set_link(conn, "web", "none")
    assert store.link_for(conn, "web", "nginx:2.0.0") == {"mode": "none", "repo": None}
    store.set_link(conn, "web", "auto")
    assert store.link_for(conn, "web", "nginx:2.0.0")["mode"] == "auto"


def test_a_link_to_an_unknown_repo_or_mode_is_refused(conn):
    for mode, repo_id in (("manual", 99), ("manual", None), ("sideways", None)):
        with pytest.raises(ValueError):
            store.set_link(conn, "web", mode, repo_id)
    assert conn.execute("SELECT COUNT(*) FROM container_repos").fetchone()[0] == 0


def test_removing_a_repo_returns_its_containers_to_automatic(conn, hub):
    web = add(conn, hub)
    api = add(conn, hub, name="api")
    store.set_link(conn, "web", "manual", api["id"])
    assert store.remove_repo(conn, api["id"]) is True
    back = store.link_for(conn, "web", "nginx:1")
    assert (back["mode"], back["repo"]["id"]) == ("auto", web["id"])
    assert store.remove_repo(conn, api["id"]) is False


# ---- keeping them fresh
def test_only_repos_not_checked_lately_are_checked_again(settings, conn, hub):
    from cryptography.fernet import Fernet

    key = Fernet.generate_key()
    add(conn, hub)
    add(conn, hub, name="api", at=T - timedelta(hours=12, minutes=1))
    hub.requests.clear()
    assert check_due(settings.db_path, key, hub.make, T) == 1
    assert {r.url.path for r in hub.requests} == {
        "/repos/acme/api",
        "/repos/acme/api/releases/latest",
    }
    assert check_due(settings.db_path, key, hub.make, T) == 0
    assert len(hub.requests) == 2


def test_the_saved_token_is_used_for_checks(settings, conn, hub):
    from cryptography.fernet import Fernet

    key = Fernet.generate_key()
    store.save_token(conn, key, TOKEN)
    store.add_repo(conn, {"owner": "acme", "name": "secret", "private": True}, T)
    assert check_due(settings.db_path, key, hub.make, T) == 1
    assert hub.requests[0].headers["authorization"] == f"Bearer {TOKEN}"
    assert store.list_repos(conn)[0]["latest"]["tag"] == "v0.3.0"


def test_the_refresher_checks_in_the_background_and_stops(settings, conn, hub):
    import asyncio

    from cryptography.fernet import Fernet

    store.add_repo(conn, {"owner": "acme", "name": "web"}, T)

    async def go():
        refresher = Refresher(settings.db_path, Fernet.generate_key(), hub.make)
        refresher.start()
        for _ in range(100):
            if store.list_repos(conn)[0]["checked_at"]:
                break
            await asyncio.sleep(0.02)
        await asyncio.wait_for(refresher.stop(), 5)

    asyncio.run(go())
    assert store.list_repos(conn)[0]["latest"]["tag"] == "v2.1.0"


# ---- the API
@pytest.fixture
def api(settings, hub):
    with TestClient(create_app(settings, make_github=hub.make)) as client:
        assert client.post("/api/setup/admin", json=CREDENTIALS).status_code == 201
        yield client


def test_github_routes_require_sign_in(client):
    assert client.get("/api/github").status_code == 401
    assert client.put("/api/github/token", json={"token": "x"}).status_code == 401
    assert client.post("/api/github/repos", json={"repo": "a/b"}).status_code == 401
    assert client.delete("/api/github/repos/1").status_code == 401
    assert client.put("/api/containers/web/repo", json={"mode": "auto"}).status_code == 401


def test_nothing_linked_at_first(api):
    assert api.get("/api/github").json() == {
        "token_saved": False,
        "token_hint": None,
        "available": None,
        "available_fetched_at": None,
        "repos": [],
    }


def test_adding_a_repo_asks_github_first_and_reads_its_release(api, hub):
    r = api.post("/api/github/repos", json={"repo": "https://github.com/acme/web"})
    assert r.status_code == 201
    (repo,) = r.json()["repos"]
    assert (repo["owner"], repo["name"], repo["description"]) == ("Acme", "Web", "The web app")
    assert repo["latest"]["tag"] == "v2.1.0" and repo["containers"] == []
    assert [q.url.path for q in hub.requests] == [
        "/repos/acme/web",
        "/repos/Acme/Web",
        "/repos/Acme/Web/releases/latest",
    ]


@pytest.mark.parametrize(
    "repo,text",
    [
        ("nope", "owner/name"),
        ("acme/missing", "no such repository"),
        ("acme/secret", "A private repository needs a GitHub token."),
    ],
)
def test_a_repo_that_cannot_be_read_is_not_added(api, repo, text):
    r = api.post("/api/github/repos", json={"repo": repo})
    assert r.status_code == 422 and text in r.json()["detail"]
    assert api.get("/api/github").json()["repos"] == []


def test_the_same_repo_twice_is_refused(api):
    api.post("/api/github/repos", json={"repo": "acme/web"})
    r = api.post("/api/github/repos", json={"repo": "ACME/WEB"})
    assert r.status_code == 422 and "already linked" in r.json()["detail"]


def test_a_token_is_never_returned_and_opens_private_repos(api, hub):
    saved = api.put("/api/github/token", json={"token": TOKEN})
    assert saved.status_code == 200 and TOKEN not in saved.text
    assert saved.json()["token_saved"] is True and saved.json()["token_hint"] == "git…1234"
    r = api.post("/api/github/repos", json={"repo": "acme/secret"})
    assert r.status_code == 201 and r.json()["repos"][0]["private"] is True
    assert TOKEN not in r.text and TOKEN not in api.get("/api/github").text
    cleared = api.put("/api/github/token", json={"token": None})
    assert cleared.json()["token_saved"] is False
    assert api.put("/api/github/token", json={"token": "a b"}).status_code == 422


def test_a_github_error_never_echoes_the_token(api, hub):
    api.put("/api/github/token", json={"token": TOKEN})
    hub.fail = httpx.ConnectError(f"failed with {TOKEN}")
    r = api.post("/api/github/repos", json={"repo": "acme/web"})
    assert r.status_code == 422 and r.json()["detail"] == "Couldn't reach GitHub."


def test_containers_show_their_repo_and_can_be_overridden(api, hub, settings):
    from vegapunk.db import connect

    conn = connect(settings.db_path)
    listing(conn, now(), obs("a", "web"), obs("b", "db"))
    conn.execute("UPDATE containers SET image = 'ghcr.io/acme/web:2.0.0' WHERE id = 'a'")
    conn.commit()
    assert api.get("/api/containers/web").json()["repo_link"] == {"mode": "auto", "repo": None}
    assert "repo" not in api.get("/api/containers").json()["items"][0]

    web = api.post("/api/github/repos", json={"repo": "acme/web"}).json()["repos"][0]
    both = api.post("/api/github/repos", json={"repo": "acme/api"}).json()["repos"]
    api_repo = next(r for r in both if r["name"] == "api")
    assert next(r for r in both if r["name"] == "Web")["containers"] == ["web"]

    link = api.get("/api/containers/web").json()["repo_link"]
    assert (link["mode"], link["repo"]["id"], link["repo"]["running"], link["repo"]["update"]) == (
        "auto",
        web["id"],
        "2.0.0",
        "available",
    )
    items = {i["name"]: i for i in api.get("/api/containers").json()["items"]}
    assert items["web"]["repo"] == {
        "owner": "Acme",
        "name": "Web",
        "url": "https://github.com/Acme/Web",
        "update": "available",
    }
    assert "repo" not in items["db"]

    chosen = api.put("/api/containers/db/repo", json={"mode": "manual", "repo_id": api_repo["id"]})
    assert chosen.status_code == 200 and chosen.json()["repo"]["name"] == "api"
    none = api.put("/api/containers/web/repo", json={"mode": "none"})
    assert none.json() == {"mode": "none", "repo": None}
    linked = {r["name"]: r["containers"] for r in api.get("/api/github").json()["repos"]}
    assert linked == {"Web": [], "api": ["db"]}

    assert api.delete(f"/api/github/repos/{api_repo['id']}").status_code == 204
    assert api.get("/api/containers/db").json()["repo_link"] == {"mode": "auto", "repo": None}
    conn.close()


def test_bad_links_are_refused(api, settings):
    from vegapunk.db import connect

    conn = connect(settings.db_path)
    listing(conn, now(), obs("a", "web"))
    conn.close()
    assert api.put("/api/containers/nope/repo", json={"mode": "auto"}).status_code == 404
    assert api.put("/api/containers/web/repo", json={"mode": "sideways"}).status_code == 422
    assert (
        api.put("/api/containers/web/repo", json={"mode": "manual", "repo_id": 9}).status_code
        == 422
    )
    assert api.put("/api/containers/web/repo", json={"mode": "manual"}).status_code == 422


def test_checking_a_repo_now_needs_the_app_header(api, hub):
    repo = api.post("/api/github/repos", json={"repo": "acme/web"}).json()["repos"][0]
    assert (
        api.post(f"/api/github/repos/{repo['id']}/check", headers=NO_APP_HEADER).status_code == 403
    )
    hub.repos["Acme/Web"]["release"] = "v3.0.0"
    api.headers["X-Requested-With"] = "vegapunk"
    checked = api.post(f"/api/github/repos/{repo['id']}/check")
    assert checked.status_code == 200 and checked.json()["repos"][0]["latest"]["tag"] == "v3.0.0"
    assert api.post("/api/github/repos/999/check").status_code == 404


# ---- what the token can read
def test_my_repos_needs_a_token_and_reads_every_page(hub):
    with pytest.raises(GitHubError, match="needs a GitHub token"):
        hub.make(None).my_repos()
    assert hub.requests == []
    hub.more = [{"name": f"r{i:03d}", "owner": {"login": "acme"}} for i in range(150)]
    hub.more += [{"name": "../bad", "owner": {"login": "acme"}}, {"name": "x"}, "junk"]
    listed = hub.make(TOKEN).my_repos()
    assert len(listed) == 153 and listed[0] == {"owner": "Acme", "name": "Web", "private": False}
    assert {"owner": "acme", "name": "secret", "private": True} in listed
    assert not any(r["name"] == "../bad" for r in listed)  # a name that is not GitHub's is dropped
    pages = [r.url.params["page"] for r in hub.requests if r.url.path == "/user/repos"]
    assert pages == ["1", "2"]
    assert len(hub.make(TOKEN).my_repos(limit=100)) == 100


def test_saving_a_token_lists_what_it_can_read(api, hub):
    saved = api.put("/api/github/token", json={"token": TOKEN}).json()
    assert saved["available"] == [
        {"owner": "Acme", "name": "Web", "private": False},
        {"owner": "acme", "name": "api", "private": False},
        {"owner": "acme", "name": "secret", "private": True},
    ]
    assert saved["available_fetched_at"].endswith("Z")
    assert api.get("/api/github").json()["available"] == saved["available"]


def test_a_token_github_rejects_is_not_saved(api):
    r = api.put("/api/github/token", json={"token": "github_pat_wrong"})
    assert r.status_code == 422 and r.json()["detail"] == "GitHub rejected the token."
    assert api.get("/api/github").json()["token_saved"] is False


def test_a_token_is_still_saved_when_github_cannot_be_asked(api, hub):
    hub.fail = httpx.ConnectError("down")
    saved = api.put("/api/github/token", json={"token": TOKEN})
    assert saved.status_code == 200 and saved.json()["token_saved"] is True
    assert saved.json()["available"] is None


def test_the_list_is_refreshed_on_demand_and_goes_with_the_token(api, hub):
    assert api.post("/api/github/available", headers=NO_APP_HEADER).status_code == 403
    api.headers["X-Requested-With"] = "vegapunk"
    none = api.post("/api/github/available")
    assert none.status_code == 422 and none.json()["detail"] == "Save a GitHub token first."
    api.put("/api/github/token", json={"token": TOKEN})
    hub.repos["acme/new"] = {"release": None}
    again = api.post("/api/github/available").json()
    assert {"owner": "acme", "name": "new", "private": False} in again["available"]
    hub.fail = httpx.ConnectError(f"down {TOKEN}")
    failed = api.post("/api/github/available")
    assert failed.status_code == 422 and failed.json()["detail"] == "Couldn't reach GitHub."
    assert len(api.get("/api/github").json()["available"]) == 4  # the last list is kept
    hub.fail = None
    cleared = api.put("/api/github/token", json={"token": None}).json()
    assert cleared["available"] is None and cleared["available_fetched_at"] is None


def test_a_fine_grained_token_lists_only_the_repositories_it_was_given(hub):
    # GitHub lists every public repository of the token's owner; only two were selected.
    hub.more = [{"name": f"r{i:02d}", "owner": {"login": "acme"}} for i in range(20)]
    hub.granted = {"acme/web", "acme/r07"}
    listed = hub.make(TOKEN).my_repos()
    assert [(r["owner"], r["name"], r["private"]) for r in listed] == [
        ("Acme", "Web", False),
        ("acme", "secret", True),  # a private one is only listed when it was given
        ("acme", "r07", False),
    ]
    probes = [r for r in hub.requests if r.url.path.endswith("/collaborators")]
    assert len(probes) == 22 and all(r.method == "GET" for r in probes)
    assert not any("secret" in r.url.path for r in probes)  # private ones are not asked


def test_a_classic_token_is_not_probed(hub):
    classic = "ghp_classicclassicclassic1234"
    client = GitHub(
        classic,
        transport=httpx.MockTransport(
            lambda request: (
                httpx.Response(
                    200, json=[{"name": "web", "owner": {"login": "acme"}, "private": False}]
                )
                if request.url.path == "/user/repos"
                else httpx.Response(500)
            )
        ),
    )
    assert client.my_repos() == [{"owner": "acme", "name": "web", "private": False}]


@pytest.mark.parametrize(
    "response,text",
    [
        (httpx.Response(403, headers={"x-ratelimit-remaining": "0"}), "request limit is used up"),
        (httpx.Response(401), "GitHub rejected the token."),
    ],
)
def test_a_probe_that_cannot_be_trusted_fails_the_listing(response, text):
    def handle(request):
        if request.url.path == "/user/repos":
            return httpx.Response(200, json=[{"name": "web", "owner": {"login": "acme"}}])
        return response

    with pytest.raises(GitHubError, match=text):
        GitHub(TOKEN, transport=httpx.MockTransport(handle)).my_repos()
