"""Root-only host fixes: the user has no account on the host (Docker Desktop's VM), but the
helper can enter it as root. Everything goes through request_root; nothing the agent runs on
its own ever runs as root. Fakes only: no real helper is ever started."""

import asyncio
from datetime import UTC, datetime

from fastapi.testclient import TestClient

from tests.agent_helpers import FakeProvider, Turn
from tests.conftest import CREDENTIALS
from tests.test_fix_execute import read_fix
from tests.test_fix_host import ASK_ROOT, FakeShell, make_executor, make_host_fix, run_to_end, steps
from tests.test_host_shell import FakeClient, make
from vegapunk.ai.prompt import host_line
from vegapunk.api.findings import _CONFLICTS
from vegapunk.api.fixes import approval
from vegapunk.app import create_app
from vegapunk.db import connect
from vegapunk.fixes import store
from vegapunk.fixes.store import FixDraft
from vegapunk.host.shell import parse_probe
from vegapunk.watch.findings import FindingDraft, upsert_finding

LINE = "uid 501 doesn't exist on the host"
ROOT_PROBE = "os=Docker Desktop\nuser=root\nbusybox=1\nhave= docker df du find\nrootless=0\n"


def unknown_user_client(root_works=True):
    """A Docker whose helpers refuse the user (125, the unknown-uid line) and, as root,
    exit 0 (or 125 too)."""
    client = FakeClient(exit_code=125, output=LINE.encode() + b"\n")

    def on_create():
        last = client.containers.last_command
        if "--root" in last and root_works:
            client.exit_code, client.output = 0, ROOT_PROBE.encode()
        else:
            client.exit_code, client.output = 125, LINE.encode() + b"\n"

    client.on_create = on_create
    return client


def patch_last_command(client):
    original = client.containers.create

    def create(image, command, **kwargs):
        client.containers.last_command = command
        return original(image, command, **kwargs)

    client.containers.create = create
    return client


# ---- the shell
def test_unknown_user_but_root_works_is_root_only():
    client = patch_last_command(unknown_user_client())
    shell, _ = make(client)
    assert shell.available() is None
    assert shell.root_only == LINE
    user, root = (c.kwargs["command"] for c in client.created)
    assert "--root" not in user and user[-1] == "true"
    assert "--root" in root and root[-1] == "true"


def test_unknown_user_and_root_refused_is_unavailable():
    client = patch_last_command(unknown_user_client(root_works=False))
    shell, _ = make(client)
    assert shell.available() == LINE and shell.root_only is None


def test_another_refusal_never_tries_root():
    client = patch_last_command(FakeClient(exit_code=125, output=b"Couldn't enter the host: x\n"))
    shell, _ = make(client)
    assert shell.available() == "Couldn't enter the host: x"
    assert len(client.created) == 1 and shell.root_only is None


def test_root_only_never_runs_a_user_command_and_never_as_root():
    client = patch_last_command(unknown_user_client())
    shell, _ = make(client)
    shell.available()
    made = len(client.created)
    result = shell.run("rm -rf /tmp/x", 10)
    assert result.exit_code is None and LINE in result.output
    assert len(client.created) == made  # no helper at all
    ok = shell.run("rm -rf /tmp/x", 10, as_root=True)  # an approved root request
    assert ok.exit_code == 0 and "--root" in client.created[-1].kwargs["command"]


def test_root_only_probes_the_tools_as_root():
    client = patch_last_command(unknown_user_client())
    shell, _ = make(client)
    shell.available()
    tools = shell.probe()
    assert tools.user == "root" and "--root" in client.created[-1].kwargs["command"]


# ---- the executor
class RootOnlyShell(FakeShell):
    root_only = LINE


def test_root_only_fix_gets_request_root_only(settings, db_path):
    fid = make_host_fix(db_path)
    shell = RootOnlyShell()
    calls: list[dict] = []
    provider = FakeProvider(
        [
            Turn.tool("host_command", {"command": "rm -rf /tmp/x"}),
            Turn.tool("request_root", ASK_ROOT),
            Turn.text("Asked for root."),
        ]
    )
    ex = make_executor(settings, provider, shell, calls)
    asyncio.run(run_to_end(ex, fid))
    assert ex.host_reason is None and ex.root_only == LINE
    names = [t.name for t in calls[0]["tools"]]
    assert "request_root" in names and "host_command" not in names
    assert shell.commands == []  # the agent's own command never ran, as anyone
    assert all(s["tool"] != "root_command" for s in steps(db_path, fid))
    assert read_fix(db_path, fid)["status"] == "waiting"
    conn = connect(db_path)
    try:
        [req] = store.requests(conn, fid)
    finally:
        conn.close()
    assert req["as_root"] is True and req["command"] == ASK_ROOT["command"]


def test_root_only_host_line_names_the_reason_and_request_root():
    tools = parse_probe(ROOT_PROBE)
    line = host_line(tools, None, root_only=LINE)
    assert f"Commands can't run as the user ({LINE})" in line
    assert "request_root" in line and "Commands run as root" not in line


# ---- the API
def test_root_only_fix_passes_the_host_check_and_settings_say_why(settings):
    shell = RootOnlyShell()
    app = create_app(settings, make_shell=lambda s: shell)
    with TestClient(app) as c:
        assert c.post("/api/setup/admin", json=CREDENTIALS).status_code == 201
        agent = c.get("/api/settings/agent").json()
        assert agent["host_reason"] is None and agent["host_identity"] is None
        assert agent["host_root_only"] == LINE
        now = datetime.now(UTC)
        conn = connect(settings.db_path)
        try:
            finding = upsert_finding(
                conn, FindingDraft("host", "Disk", "d", "f", ()), key="k", trigger="watch", now=now
            )
            fix = store.propose(
                conn, finding, FixDraft("host", "s", "p"), target_id=None,
                target_name=store.HOST_TARGET, now=now,
            )  # fmt: skip
            problem, _ = approval(
                conn,
                store.get(conn, fix),
                own_id=None,
                crypto_key=app.state.crypto_key,
                busy=False,
                host_reason=app.state.executor.host_reason,
            )
        finally:
            conn.close()
        # Past the host check: only the missing AI provider holds it back.
        assert problem == _CONFLICTS["off"] or problem in _CONFLICTS.values()


def test_root_only_approval_reason_says_every_command_asks():
    from vegapunk.api.fixes import HOST_ROOT_ONLY, approval_reason

    fix = {"kind": "host"}
    assert approval_reason(None, fix, root_only=LINE) == HOST_ROOT_ONLY
    assert "approve each command" in HOST_ROOT_ONLY and "as root" in HOST_ROOT_ONLY
    assert approval_reason(None, fix) != HOST_ROOT_ONLY
