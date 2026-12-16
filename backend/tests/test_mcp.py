"""Read access for external agents over MCP: the /mcp endpoint, its token check, its tools,
the use log, and that no secret ever comes out of a tool."""

import json
import time
from datetime import UTC, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from tests.agent_helpers import FakeProvider, Turn, agent_factory
from tests.conftest import CREDENTIALS, NO_APP_HEADER
from tests.helpers import add_request, host_sample, listing, now, obs, sample
from vegapunk.access import server, tokens
from vegapunk.access.server import MAX_ADDRESSES, MAX_BODY, Lockout
from vegapunk.access.tools import GONE, NO_SCOPE, TOOL_NAMES
from vegapunk.app import create_app
from vegapunk.auth.sessions import LOCKOUT, MAX_FAILURES
from vegapunk.capture.rollup import prune
from vegapunk.db import connect, migrate
from vegapunk.fixes import store as fixes_store
from vegapunk.fixes.store import FixDraft
from vegapunk.github import store as github_store
from vegapunk.github.store import save_token
from vegapunk.runs import store as runs_store
from vegapunk.runs.store import RunEvent, RunUsage
from vegapunk.timefmt import z
from vegapunk.trace.store import TraceSettings, record_pass, save_trace
from vegapunk.watch.findings import EvidenceLine, FindingDraft, upsert_finding

ACCEPT = {"Accept": "application/json, text/event-stream"}
AI_KEY = "sk-SECRETaiKEY-0123456789abcdef"
GITHUB_TOKEN = "ghp_SECRETgithubTOKEN0123456789abcdefXY"
SETUP_TOKEN = "SECRET-setup-token-0123456789"
COMMAND_SECRET = "c0mmandSECRETvalue0123456789"
PASSWORD = "hunter2hunter2hunter2"
PROMPT_SECRET = "pr0mptSECRETvalue0123456789"
SETTINGS_SECRET = "s3ttingsSECRETvalue0123456789"
TRACE_HEADER = "tr4ceHEADERvalue0123456789"
TRACE_SECRET = "sk-lf-tr4ceSECRETkey0123456789"
AI_BODY = {"base_url": "https://api.example.com/v1", "model": "test-model", "api_key": AI_KEY}


def rpc(method: str, params: dict | None = None, id_: int = 1) -> dict:
    body: dict = {"jsonrpc": "2.0", "id": id_, "method": method}
    if params is not None:
        body["params"] = params
    return body


def post(client, token: str | None, body: dict, **headers):
    sent = {**ACCEPT, **NO_APP_HEADER, **headers}
    if token is not None:
        sent["Authorization"] = f"Bearer {token}"
    return client.post("/mcp", json=body, headers=sent)


def call(client, token: str, name: str, arguments: dict | None = None) -> dict:
    r = post(client, token, rpc("tools/call", {"name": name, "arguments": arguments or {}}))
    assert r.status_code == 200, r.text
    return r.json()["result"]


def new_token(client, name="laptop", expires="30d") -> str:
    r = client.post("/api/access/tokens", json={"name": name, "expires": expires})
    assert r.status_code == 201, r.text
    return r.json()["token"]


@pytest.fixture
def env(settings):
    """A signed-in admin, an AI provider, and data for every tool to read."""
    provider = FakeProvider([Turn.text("All good, `web` is up.")], repeat_last=True)
    app = create_app(settings, make_agent=agent_factory(provider))
    with TestClient(app) as c:
        assert c.post("/api/setup/admin", json=CREDENTIALS).status_code == 201
        assert c.put("/api/settings/ai", json=AI_BODY).status_code == 200
        c.conn = connect(settings.db_path)
        c.seed = _seed(c)
        yield c
        c.conn.close()


def _seed(c) -> dict:
    conn, at = c.conn, now()
    listing(conn, at, obs("a1", "web"), obs("b2", "db", state="exited"))
    sample(conn, at, "a1")
    host_sample(conn, at)
    finding = upsert_finding(
        conn,
        FindingDraft(
            "web",
            "web keeps restarting",
            "It can't reach `db`.",
            "Start db.",
            (EvidenceLine("log", "connection refused", None),),
        ),
        key="restart_loop:web",
        trigger="watch",
        now=at,
    )
    fix = fixes_store.propose(
        conn,
        finding,
        FixDraft("container", "Start db", "Start the db container."),
        target_id="a1",
        target_name="web",
        now=at,
    )
    conn.execute("UPDATE fixes SET status = 'running' WHERE id = ?", (fix,))
    fixes_store.add_step(
        conn, fix, tool="container_action", input="start", output="Started.", ok=True, now=at
    )
    add_request(conn, fix, "systemctl status docker", "why", as_root=True, source="agent", now=at)
    done = "UPDATE fixes SET status = 'done', finished_at = ? WHERE id = ?"
    conn.execute(done, (at.isoformat(), fix))
    run = runs_store.start_run(conn, "investigation", model="m", finding_id=finding, now=at)
    runs_store.add_events(
        conn,
        run,
        [
            RunEvent("tool_call", '{"name": "web"}', at, name="container_details"),
            RunEvent("tool_result", "state: restarting", at, name="container_details"),
            RunEvent("notes", "db is down", at),
            RunEvent("answer", "web can't reach db", at),
        ],
    )
    runs_store.finish_run(conn, run, outcome="done", usage=RunUsage(2, 100, 20), now=at)
    events = [
        json.loads(line)
        for line in c.post("/api/agent/chat", json={"message": "Is web up?"}).text.splitlines()
        if line.strip()
    ]
    return {"finding": finding, "fix": fix, "run": run, "chat": events[0]["id"]}


# ---- the endpoint and its token check ----------------------------------------------------


def test_a_real_round_trip_initialize_list_and_call(env):
    token = new_token(env)
    env.cookies.clear()
    init = post(
        env,
        token,
        rpc(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        ),
    )
    assert init.status_code == 200
    assert init.json()["result"]["serverInfo"]["name"] == "vegapunk"
    listed = post(env, token, rpc("tools/list")).json()["result"]["tools"]
    assert tuple(t["name"] for t in listed) == TOOL_NAMES
    for t in listed:
        assert t["annotations"]["readOnlyHint"] is True, t["name"]
        assert t["description"] and t["inputSchema"]["type"] == "object"
    status = call(env, token, "vegapunk_status")
    assert status["isError"] is False
    assert status["structuredContent"]["open_findings"] == 1
    assert status["structuredContent"]["agent"]["model"] == "test-model"
    assert json.loads(status["content"][0]["text"]) == status["structuredContent"]


def test_no_token_a_wrong_one_or_a_cookie_is_refused(env):
    body = rpc("tools/list")
    # The admin's session cookie is never accepted here.
    r = post(env, None, body)
    assert r.status_code == 401 and r.headers["www-authenticate"].startswith("Bearer")
    assert post(env, "vp_not-a-real-token", body).status_code == 401
    assert post(env, "not even shaped", body).status_code == 401
    r = env.post("/mcp", json=body, headers={**ACCEPT, "Authorization": "Basic abc"})
    assert r.status_code == 401
    # The security headers are on its answers too.
    assert r.headers["x-frame-options"] == "DENY"


def test_expired_and_revoked_tokens_are_refused(env):
    expired = new_token(env, "old")
    revoked = new_token(env, "gone")
    body = rpc("tools/list")
    assert post(env, expired, body).status_code == 200
    env.conn.execute(
        "UPDATE access_tokens SET expires_at = '2020-01-01T00:00:00Z' WHERE name = 'old'"
    )
    assert post(env, expired, body).status_code == 401
    gone = next(t for t in env.get("/api/access").json()["tokens"] if t["name"] == "gone")
    assert env.post(f"/api/access/tokens/{gone['id']}/revoke").status_code == 204
    assert post(env, revoked, body).status_code == 401
    listed = env.get("/api/access").json()["tokens"]
    assert [(t["name"], t["expired"]) for t in listed] == [("old", True)]


def test_wrong_tokens_lock_the_address_out_for_wrong_tokens_only(env):
    good = new_token(env)
    for _ in range(MAX_FAILURES):
        assert post(env, "vp_wrong", rpc("tools/list")).status_code == 401
    r = post(env, "vp_wrong", rpc("tools/list"))
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
    # A working token from the same address (a shared proxy, say) is never held up, and
    # clears the count.
    assert post(env, good, rpc("tools/list")).status_code == 200
    assert post(env, "vp_wrong", rpc("tools/list")).status_code == 401


def test_wrong_tokens_while_locked_out_do_not_extend_it():
    lockout, at = Lockout(), datetime(2026, 12, 9, tzinfo=UTC)
    for i in range(MAX_FAILURES):
        lockout.fail("a", at + timedelta(seconds=i))
    assert lockout.locked_until("a", at + timedelta(minutes=1)) == at + LOCKOUT
    assert lockout.locked_until("a", at + LOCKOUT + timedelta(seconds=1)) is None


def test_the_lockout_forgets_stale_addresses_and_stays_bounded():
    lockout, at = Lockout(), datetime(2026, 12, 9, tzinfo=UTC)
    lockout.fail("old", at)
    lockout.fail("new", at + LOCKOUT + timedelta(seconds=1))
    assert len(lockout) == 1
    for i in range(MAX_ADDRESSES + 50):
        lockout.fail(f"10.0.{i // 256}.{i % 256}", at + LOCKOUT * 2)
    assert len(lockout) == MAX_ADDRESSES


def test_a_good_token_clears_earlier_failures(env):
    good = new_token(env)
    for _ in range(MAX_FAILURES - 1):
        post(env, "vp_wrong", rpc("tools/list"))
    assert post(env, good, rpc("tools/list")).status_code == 200
    for _ in range(MAX_FAILURES - 1):
        post(env, "vp_wrong", rpc("tools/list"))
    assert post(env, good, rpc("tools/list")).status_code == 200


def test_every_browser_request_is_refused(env):
    token = new_token(env)
    body = rpc("tools/list")
    assert post(env, token, body, Origin="https://evil.example").status_code == 403
    assert post(env, token, body, Origin="null").status_code == 403
    # DNS rebinding: the page's origin matches the Host it reached, and is still refused.
    r = post(env, token, body, Origin="http://vegapunk.home:8000", Host="vegapunk.home:8000")
    assert r.status_code == 403
    assert post(env, token, body, Origin="http://testserver").status_code == 403
    assert post(env, token, body, **{"Sec-Fetch-Site": "same-origin"}).status_code == 403
    assert post(env, token, body).status_code == 200


@pytest.mark.parametrize("method", ["GET", "HEAD", "DELETE", "PUT", "PATCH", "OPTIONS"])
def test_only_post_is_served_and_no_stream_is_opened(env, method):
    token = new_token(env)
    headers = {**ACCEPT, "Authorization": f"Bearer {token}"}
    r = env.request(method, "/mcp", headers=headers)
    assert r.status_code == 405 and r.headers["allow"] == "POST"
    assert r.headers["content-type"] == "application/json"


def test_a_body_over_the_cap_is_413(env):
    token = new_token(env)
    headers = {**ACCEPT, "Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    big = b'{"jsonrpc": "2.0", "id": 1, "method": "ping", "x": "' + b"a" * MAX_BODY + b'"}'
    assert env.post("/mcp", content=big, headers=headers).status_code == 413

    def chunks():  # no Content-Length: the body is counted as it comes
        yield big[: MAX_BODY // 2]
        yield big[MAX_BODY // 2 :]

    assert env.post("/mcp", content=chunks(), headers=headers).status_code == 413
    small = json.dumps(rpc("tools/list")).encode()
    assert env.post("/mcp", content=small, headers=headers).status_code == 200


def test_a_token_expires_at_its_expiry_time_exactly(env):
    new_token(env)
    at = datetime(2030, 1, 1, tzinfo=UTC)
    token = tokens.PREFIX + "boundary"
    env.conn.execute(
        "UPDATE access_tokens SET token_hash = ?, expires_at = ?", (tokens.digest(token), z(at))
    )
    assert tokens.lookup(env.conn, token, at - timedelta(microseconds=1)) is not None
    assert tokens.lookup(env.conn, token, at) is None


def test_a_token_revoked_after_the_check_reads_nothing(env, monkeypatch):
    token = new_token(env)
    found = tokens.lookup(env.conn, token, datetime.now(UTC))
    env.conn.execute("UPDATE access_tokens SET revoked_at = ?", (z(datetime.now(UTC)),))
    # The endpoint's check passed just before the revoke landed.
    monkeypatch.setattr(server, "_lookup", lambda *a: found)
    result = call(env, token, "list_findings")
    assert result["isError"] is True and GONE in result["content"][0]["text"]
    assert env.conn.execute("SELECT count(*) FROM access_token_uses").fetchone()[0] == 0


def test_a_busy_database_never_fails_or_holds_up_a_call(env, settings):
    token = new_token(env)
    blocker = connect(settings.db_path)
    blocker.execute("BEGIN IMMEDIATE")  # holds the write lock
    try:
        started = time.monotonic()
        result = call(env, token, "list_findings")
        assert result["isError"] is False
        assert time.monotonic() - started < 3
    finally:
        blocker.execute("ROLLBACK")
        blocker.close()
    assert env.conn.execute("SELECT count(*) FROM access_token_uses").fetchone()[0] == 0


def test_since_takes_a_zone_offset(env):
    token = new_token(env)
    seen = datetime.fromisoformat(
        call(env, token, "list_findings")["structuredContent"]["items"][0]["last_seen_at"]
    )
    india = timezone(timedelta(hours=5, minutes=30))
    before = (seen - timedelta(minutes=1)).astimezone(india).isoformat()
    after = (seen + timedelta(minutes=1)).astimezone(india).isoformat()
    assert "+05:30" in before
    assert call(env, token, "list_findings", {"since": before})["structuredContent"]["total"] == 1
    assert call(env, token, "list_findings", {"since": after})["structuredContent"]["total"] == 0


def test_each_start_of_the_app_serves_mcp_with_a_new_session_manager(settings):
    app = create_app(settings)
    managers = []
    for _ in range(2):
        with TestClient(app) as c:
            if not managers:
                assert c.post("/api/setup/admin", json=CREDENTIALS).status_code == 201
            else:
                assert c.post("/api/auth/sign-in", json=CREDENTIALS).status_code == 204
            managers.append(app.state.mcp_manager)
            token = new_token(c, f"run {len(managers)}")
            c.cookies.clear()
            assert post(c, token, rpc("tools/list")).status_code == 200
        assert app.state.mcp_manager is None
    assert managers[0] is not managers[1]


def test_no_app_header_is_needed_and_paths_below_mcp_are_404(env):
    token = new_token(env)
    assert post(env, token, rpc("tools/list"), **NO_APP_HEADER).status_code == 200
    assert env.post("/mcp/other", json={}, headers=ACCEPT).status_code == 404


def test_a_token_without_the_read_scope_cannot_call_a_tool(env):
    token = new_token(env)
    env.conn.execute("UPDATE access_tokens SET scopes = ''")
    result = call(env, token, "list_findings")
    assert result["isError"] is True and NO_SCOPE in result["content"][0]["text"]


def test_bad_arguments_and_unknown_ids_are_tool_errors(env):
    token = new_token(env)
    assert call(env, token, "get_fix", {"fix_id": 999})["isError"] is True
    assert "No fix 999." in call(env, token, "get_fix", {"fix_id": 999})["content"][0]["text"]
    bad = call(env, token, "list_findings", {"limit": 0, "status": "nope", "since": "soon"})
    assert bad["isError"] is True
    assert sorted(bad["content"][0]["text"].split("\n")) == [
        "limit: a whole number from 1 to 100.",
        "since: a time in ISO 8601, such as 2026-12-09T08:00:00Z.",
        "status: one of open, resolved, reviewed.",
    ]
    missing = call(env, token, "get_fix", {})["content"][0]["text"]
    assert missing == "fix_id: required, a whole number, at least 1."
    long = call(env, token, "get_container", {"name": "x" * 300})["content"][0]["text"]
    assert long == "name: text of 1 to 255 characters."
    for text in (bad["content"][0]["text"], missing, long):
        assert "pydantic" not in text and "http" not in text and "nope" not in text
    assert call(env, token, "get_container", {"name": "nope"})["isError"] is True
    bad = call(env, token, "metric_history", {"subject": "web", "metric": "load1"})
    assert bad["isError"] is True


def test_each_call_is_logged_and_marks_the_token_used(env):
    token = new_token(env)
    call(env, token, "list_findings")
    call(env, token, "get_usage")
    state = env.get("/api/access").json()
    assert [u["tool"] for u in state["uses"]] == ["get_usage", "list_findings"]
    assert state["uses"][0]["token_name"] == "laptop"
    assert state["tokens"][0]["last_used_at"] is not None


def test_last_used_is_written_once_a_minute_and_the_log_is_capped():
    conn = connect(":memory:")  # type: ignore[arg-type]
    migrate(conn)
    at = datetime(2026, 12, 9, tzinfo=UTC)
    _, token_id = tokens.create(conn, "a", "none", at)
    used = "SELECT last_used_at FROM access_tokens"
    tokens.record_use(conn, token_id, "t", at)
    tokens.record_use(conn, token_id, "t", at + timedelta(seconds=30))
    assert conn.execute(used).fetchone()[0] == z(at)
    tokens.record_use(conn, token_id, "t", at + timedelta(seconds=61))
    assert conn.execute(used).fetchone()[0] == z(at + timedelta(seconds=61))
    for _ in range(tokens.USES_PER_MINUTE + 10):
        tokens.record_use(conn, token_id, "t", at + timedelta(minutes=5))
    count = "SELECT count(*) FROM access_token_uses WHERE at >= ?"
    later = z(at + timedelta(minutes=5))
    assert conn.execute(count, (later,)).fetchone()[0] == tokens.USES_PER_MINUTE


def test_the_use_log_and_dead_tokens_are_pruned_with_agent_runs(env):
    new_token(env, "kept")
    new_token(env, "revoked")
    long_ago = "2020-01-01T00:00:00Z"
    env.conn.execute("UPDATE access_tokens SET revoked_at = ? WHERE name = 'revoked'", (long_ago,))
    env.conn.execute(
        "INSERT INTO access_token_uses (token_id, tool, at) VALUES (1, 'old', ?), (1, 'new', ?)",
        (long_ago, now().isoformat()),
    )
    prune(env.conn, datetime.now(UTC))
    names = [r[0] for r in env.conn.execute("SELECT name FROM access_tokens")]
    assert names == ["kept"]
    uses = [r[0] for r in env.conn.execute("SELECT tool FROM access_token_uses")]
    assert uses == ["new"]


# ---- the tools ---------------------------------------------------------------------------


def test_findings_runs_fixes_and_chats_read_what_the_ui_shows(env):
    token = new_token(env)
    s = env.seed
    found = call(env, token, "list_findings", {"status": "open"})["structuredContent"]
    assert [f["title"] for f in found["items"]] == ["web keeps restarting"]
    assert call(env, token, "list_findings", {"subject": "db"})["structuredContent"]["total"] == 0
    later = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    assert call(env, token, "list_findings", {"since": later})["structuredContent"]["total"] == 0

    finding = call(env, token, "get_finding", {"finding_id": s["finding"]})["structuredContent"]
    assert finding["evidence"][0]["text"] == "connection refused"
    assert finding["fix"]["id"] == s["fix"] and finding["fix"]["steps"][0]["tool"] == (
        "container_action"
    )
    assert finding["runs"][0]["id"] == s["run"]

    fix = call(env, token, "get_fix", {"fix_id": s["fix"]})["structuredContent"]
    assert fix["prompt"] == "Start the db container."
    assert fix["requests"][0]["command"] == "systemctl status docker"
    assert fix["requests"][0]["position"] == 1
    fixes = call(env, token, "list_fixes", {"status": "done"})["structuredContent"]["items"]
    assert [f["id"] for f in fixes] == [s["fix"]] and fixes[0]["step_count"] == 1
    assert call(env, token, "list_fixes", {"kind": "host"})["structuredContent"]["items"] == []

    run = call(env, token, "get_run", {"run_id": s["run"]})["structuredContent"]
    assert (run["result"], run["notes"]) == ("web can't reach db", "db is down")
    assert run["steps"] == [{"subject": "web", "calls": 1, "read": ["details"]}]
    assert "events" not in run
    raw = call(env, token, "get_run", {"run_id": s["run"], "include_events": True})
    assert [e["kind"] for e in raw["structuredContent"]["events"]][:2] == [
        "tool_call",
        "tool_result",
    ]
    runs = call(env, token, "list_runs", {"kind": "chat"})["structuredContent"]["items"]
    assert len(runs) == 1 and runs[0]["chat_id"] == s["chat"]
    assert call(env, token, "list_runs", {"outcome": "running"})["structuredContent"]["items"] == []

    chats = call(env, token, "list_chats")["structuredContent"]["items"]
    assert [c["id"] for c in chats] == [s["chat"]]
    chat = call(env, token, "get_chat", {"chat_id": s["chat"]})["structuredContent"]
    assert [(m["role"], m["text"]) for m in chat["messages"]] == [
        ("user", "Is web up?"),
        ("assistant", "All good, `web` is up."),
    ]
    assert chat["details"]["answers"] == 1
    assert call(env, token, "get_chat", {"chat_id": "nope"})["isError"] is True


def test_lists_are_paged(env):
    token = new_token(env)
    first = call(env, token, "list_containers", {"limit": 1})["structuredContent"]
    assert first["total"] == 2 and len(first["items"]) == 1 and first["next_offset"] == 1
    second = call(env, token, "list_containers", {"limit": 1, "offset": 1})["structuredContent"]
    assert second["next_offset"] is None and second["items"][0] != first["items"][0]


@pytest.mark.parametrize(
    ("tool", "total"),
    [
        ("list_findings", 1),
        ("list_runs", 2),
        ("list_fixes", 1),
        ("list_chats", 1),
        ("list_containers", 2),
    ],
)
def test_every_list_gives_its_total(env, tool, total):
    token = new_token(env)
    got = call(env, token, tool, {"limit": 1})["structuredContent"]
    assert got["total"] == total and len(got["items"]) == 1
    assert got["next_offset"] == (1 if total > 1 else None)


def test_answers_are_compact_json_beside_the_structured_content(env):
    token = new_token(env)
    r = post(env, token, rpc("tools/call", {"name": "host_summary", "arguments": {}}))
    result = r.json()["result"]
    text = result["content"][0]["text"]
    assert "\n" not in text and ": " not in text[:200]
    assert json.loads(text) == result["structuredContent"]
    listed = post(env, token, rpc("tools/list"))
    assert len(listed.content) < 20_000


def test_host_containers_metrics_and_configuration(env):
    token = new_token(env)
    host = call(env, token, "host_summary")["structuredContent"]
    assert host["latest"]["cpu_pct"] == 10.0 and "detail" in host
    web = call(env, token, "get_container", {"name": "web"})["structuredContent"]
    assert web["status"] == "online" and "metrics" not in web
    assert [f["title"] for f in web["open_findings"]] == ["web keeps restarting"]
    metrics = call(env, token, "metric_history", {"subject": "web"})["structuredContent"]
    assert metrics["points"][0]["cpu_pct"] == 5.0
    host_metrics = call(env, token, "metric_history", {"subject": "host", "range": "6h"})
    assert host_metrics["isError"] is False
    series = call(env, token, "metric_history", {"subject": "host", "metric": "load1"})
    assert series["structuredContent"]["metric"] == "load1"

    got = call(env, token, "get_settings")["structuredContent"]
    assert got["ai"]["model"] == "test-model" and got["permission_level"] == "ask_first"
    assert got["ai"]["currency"] == "USD" and got["ai"]["price_cached"] is None
    assert got["ai"]["costs_since"] is None
    assert got["limits"]["values"]["capture.interval"] == "30s"
    assert got["web"] == {"enabled": False, "searxng_url": None, "trusted_sites": []}
    assert got["tracing"] == {
        "enabled": False,
        "destination": "langfuse",
        "host": None,
        "content": True,
        "interval_minutes": 5,
        "last_pass": None,
    }
    assert got["limits"]["locked"] == [] and "options" not in got["limits"]
    capture = call(env, token, "get_settings", {"group": "capture", "detail": True})
    limits = capture["structuredContent"]["limits"]
    assert all(k.startswith("capture.") for k in limits["values"])
    assert {o["key"] for o in limits["options"]} == set(limits["values"])
    assert all("hint" in o and "default" in o for o in limits["options"])
    listed = call(env, token, "get_prompts")["structuredContent"]["items"]
    assert {"key": "web", "edited": False} == {k: listed[1][k] for k in ("key", "edited")}
    assert "text" not in listed[1] and listed[1]["chars"] > 0
    chat = call(env, token, "get_prompts", {"key": "chat"})["structuredContent"]
    assert chat["key"] == "chat" and len(chat["text"]) == listed[2]["chars"]
    assert "default" not in chat
    assert call(env, token, "get_prompts", {"key": "nope"})["isError"] is True
    usage = call(env, token, "get_usage")["structuredContent"]
    assert usage["days_in"] == "UTC" and usage["today"]["runs"] >= 2
    assert usage["currency"] == "USD" and usage["since"] is None
    run = call(env, token, "get_run", {"run_id": env.seed["run"]})["structuredContent"]
    assert run["currency"] == "USD"
    runs = call(env, token, "list_runs")["structuredContent"]["items"]
    assert all(r["currency"] == "USD" for r in runs)


ARGUMENTS = {
    "get_finding": lambda s: {"finding_id": s["finding"]},
    "get_run": lambda s: {"run_id": s["run"], "include_events": True},
    "get_fix": lambda s: {"fix_id": s["fix"]},
    "get_chat": lambda s: {"chat_id": s["chat"]},
    "get_container": lambda s: {"name": "web"},
    "metric_history": lambda s: {"subject": "web"},
    "get_prompts": lambda s: {"key": "chat", "include_default": True},
}


def test_no_tool_ever_returns_a_secret(env, settings):
    """Every tool, run against a database holding every kind of secret Vegapunk keeps: none
    of them, nor their stored forms, appears in any output."""
    env.app.state.setup_token = SETUP_TOKEN
    save_token(env.conn, env.app.state.crypto_key, GITHUB_TOKEN)
    session = env.cookies.get("vegapunk_session")
    assert session
    token = new_token(env)
    other = new_token(env, "other")
    conn = env.conn
    # Text stored exactly as given: a root command, an edited prompt, a reject reason, a
    # finding's review reason, a settings-file error, and the AI key by value in a title.
    add_request(
        conn,
        env.seed["fix"],
        f"curl -H 'Authorization: Bearer {COMMAND_SECRET}' https://x; PASSWORD={PASSWORD} cmd",
        f"needs token={COMMAND_SECRET}",
        as_root=True,
        source="agent",
        now=now(),
    )
    conn.execute(
        "UPDATE fixes SET prompt = ?, reject_reason = ?",
        (f"Use api_key={PROMPT_SECRET} and {GITHUB_TOKEN}", f"password: {PASSWORD}"),
    )
    conn.execute("UPDATE findings SET review_reason = ?, title = ?", (f"secret={PASSWORD}", AI_KEY))
    # Trace export to an OTLP endpoint with a secret header, a Langfuse secret key, and a
    # last send whose error quotes the header.
    save_trace(
        conn,
        env.app.state.crypto_key,
        TraceSettings(
            enabled=True,
            destination="otlp",
            otlp_url="https://otel.example.org/v1/traces",
            otlp_headers=(("Authorization", f"Bearer {TRACE_HEADER}"),),
            secret_key=TRACE_SECRET,
        ),
    )
    record_pass(conn, now(), sent=1, dropped=0, caught_up=False, error=f"bad {TRACE_HEADER}")
    trace_row = conn.execute("SELECT secret_key, otlp_headers FROM trace_settings").fetchone()
    store = env.app.state.options
    store.status()
    store._error = f"Line 2: token = {SETTINGS_SECRET}"
    store._warnings = [f"Unknown key api_key={SETTINGS_SECRET}"]
    admin = conn.execute("SELECT password_hash FROM admin").fetchone()[0]
    ai = conn.execute("SELECT api_key_encrypted, key_hint FROM ai_settings").fetchone()
    github = conn.execute("SELECT token_encrypted FROM github_settings").fetchone()[0]
    sessions = [r[0] for r in conn.execute("SELECT token_hash FROM sessions")]
    hashes = [r[0] for r in conn.execute("SELECT token_hash FROM access_tokens")]
    secrets = {
        "AI key": AI_KEY,
        "AI key, stored": ai["api_key_encrypted"],
        "AI key hint": ai["key_hint"],
        "GitHub token": GITHUB_TOKEN,
        "GitHub token, stored": github,
        "password hash": admin,
        "session": session,
        "setup token": SETUP_TOKEN,
        "secret.key": (settings.data_dir / "secret.key").read_text().strip(),
        "access token": token,
        "other access token": other,
        "command secret": COMMAND_SECRET,
        "password": PASSWORD,
        "prompt secret": PROMPT_SECRET,
        "settings secret": SETTINGS_SECRET,
        "trace header": TRACE_HEADER,
        "trace secret key": TRACE_SECRET,
        "trace secret key, stored": trace_row["secret_key"],
        "trace headers, stored": trace_row["otlp_headers"],
        **{f"session hash {i}": h for i, h in enumerate(sessions)},
        **{f"access token hash {i}": h for i, h in enumerate(hashes)},
    }
    assert all(len(v) >= 8 for v in secrets.values())
    env.cookies.clear()
    for name in TOOL_NAMES:
        args = ARGUMENTS.get(name, lambda s: {})(env.seed)
        r = post(env, token, rpc("tools/call", {"name": name, "arguments": args}))
        assert r.status_code == 200 and r.json()["result"]["isError"] is False, (name, r.text)
        for what, value in secrets.items():
            assert value not in r.text, (name, what)


# ---- the Access tab's routes -------------------------------------------------------------


def test_making_listing_and_revoking_tokens(env):
    r = env.post("/api/access/tokens", json={"name": "  laptop  ", "expires": "none"})
    assert r.status_code == 201
    made = r.json()
    assert made["token"].startswith("vp_") and len(made["token"]) > 40
    assert made["tokens"][0]["name"] == "laptop" and made["tokens"][0]["expires_at"] is None
    listed = env.get("/api/access").json()
    assert listed["max_tokens"] == tokens.MAX_TOKENS
    assert set(listed["tokens"][0]) == {
        "id",
        "name",
        "scopes",
        "created_at",
        "expires_at",
        "expired",
        "last_used_at",
    }
    # The token is never shown again, and only its hash is kept.
    assert made["token"] not in json.dumps(listed)
    stored = env.conn.execute("SELECT token_hash FROM access_tokens").fetchone()[0]
    assert stored == tokens.digest(made["token"]) and made["token"] not in stored
    assert env.post(f"/api/access/tokens/{made['id']}/revoke").status_code == 204
    assert env.post(f"/api/access/tokens/{made['id']}/revoke").status_code == 404
    assert env.post("/api/access/tokens/x1/revoke").status_code == 404
    assert env.get("/api/access").json()["tokens"] == []


def test_thirty_days_and_ninety_days_expire(env):
    made = env.post("/api/access/tokens", json={"name": "a", "expires": "90d"}).json()
    item = made["tokens"][0]
    lasts = datetime.fromisoformat(item["expires_at"]) - datetime.fromisoformat(item["created_at"])
    assert lasts == timedelta(days=90)


@pytest.mark.parametrize(
    "body",
    [
        {"name": "", "expires": "30d"},
        {"name": "x" * 61, "expires": "30d"},
        {"name": "two\nlines", "expires": "30d"},
        {"name": "a", "expires": "7d"},
        {"name": 5, "expires": "30d"},
    ],
)
def test_a_bad_name_or_expiry_is_422(env, body):
    assert env.post("/api/access/tokens", json=body).status_code == 422


def test_at_most_ten_working_tokens(env):
    for i in range(tokens.MAX_TOKENS):
        new_token(env, f"t{i}")
    r = env.post("/api/access/tokens", json={"name": "one more", "expires": "30d"})
    assert r.status_code == 409 and "Revoke one first" in r.json()["detail"]


def test_access_routes_need_the_admin(client):
    assert client.get("/api/access").status_code == 401
    r = client.post("/api/access/tokens", json={"name": "a", "expires": "30d"})
    assert r.status_code == 401


def test_containers_carry_their_repository_link_from_what_is_stored(env):
    token = new_token(env)
    at = now()
    web = github_store.add_repo(env.conn, {"owner": "Acme", "name": "web"}, at)
    other = github_store.add_repo(env.conn, {"owner": "Acme", "name": "other"}, at)
    url = "https://github.com/Acme/web/releases/v2.0"
    release = {"tag": "v2.0", "name": "Two", "published_at": at, "url": url}
    github_store.save_check(env.conn, web["id"], at, release=release)
    save_token(env.conn, env.app.state.crypto_key, GITHUB_TOKEN)

    keys = ("repo", "repo_choice", "latest_release", "update")

    def links():
        items = call(env, token, "list_containers")["structuredContent"]["items"]
        return {i["name"]: {k: i[k] for k in keys} for i in items}

    # Matched by the container's name; the running tag (1) against the latest release.
    auto = dict(zip(keys, ("Acme/web", "auto", "v2.0", "available"), strict=True))
    nothing = dict(zip(keys, (None, "auto", None, None), strict=True))
    assert links() == {"web": auto, "db": nothing}
    got = call(env, token, "get_container", {"name": "web"})["structuredContent"]
    assert {k: got[k] for k in keys} == auto

    github_store.set_link(env.conn, "db", "manual", other["id"])
    manual = call(env, token, "get_container", {"name": "db"})["structuredContent"]
    assert {k: manual[k] for k in keys} == dict(
        zip(keys, ("Acme/other", "manual", None, "unknown"), strict=True)
    )

    github_store.set_link(env.conn, "web", "none")
    assert links()["web"] == dict(zip(keys, (None, "none", None, None), strict=True))
    text = json.dumps(call(env, token, "list_containers"))
    text += json.dumps(call(env, token, "get_container", {"name": "web"}))
    assert GITHUB_TOKEN not in text


def test_after_a_reset_earlier_runs_have_no_cost_but_keep_their_tokens(env):
    token = new_token(env)
    assert (
        env.put("/api/settings/ai", json={**AI_BODY, "price_in": 2, "price_out": 10}).status_code
        == 200
    )
    run = env.seed["run"]
    assert call(env, token, "get_run", {"run_id": run})["structuredContent"]["cost"] is not None
    assert env.post("/api/settings/ai/reset-costs").status_code == 200
    later = datetime.now(UTC) + timedelta(seconds=1)
    after = runs_store.start_run(env.conn, "check", model="m", now=later)
    runs_store.finish_run(env.conn, after, outcome="done", usage=RunUsage(1, 100, 10), now=later)
    got = call(env, token, "get_run", {"run_id": run})["structuredContent"]
    assert got["cost"] is None and got["input_tokens"] == 100 and got["output_tokens"] == 20
    items = {r["id"]: r for r in call(env, token, "list_runs")["structuredContent"]["items"]}
    assert items[run]["cost"] is None and items[run]["input_tokens"] == 100
    assert items[after]["cost"] == round(100 * 2 / 1e6 + 10 * 10 / 1e6, 4)
