"""Run, edit and skip a fix's command requests from the API (a fake shell, never a real one)."""

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from tests.conftest import CREDENTIALS
from tests.helpers import add_request
from vegapunk.app import create_app
from vegapunk.db import connect
from vegapunk.fixes import permissions, store
from vegapunk.fixes.decide import Verdict
from vegapunk.fixes.store import FixDraft
from vegapunk.host.shell import HostTools, ShellResult
from vegapunk.watch.findings import FindingDraft, upsert_finding

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


class FakeShell:
    def __init__(self):
        self.calls = []
        self.result = ShellResult(0, "done")
        self.results = {}  # command -> its result, else `result`

    def run(self, command, timeout, **kwargs):
        self.calls.append((command, timeout, kwargs))
        return self.results.get(command, self.result)

    def clear_stop(self):
        pass

    def kill(self):
        pass

    def available(self):
        return None


class FakeDecider:
    def __init__(self):
        self.verdict = Verdict("allow")
        self.checks = []

    def decide(self, check):
        self.checks.append(check)
        return self.verdict


@pytest.fixture
def env(settings):
    shell, decider = FakeShell(), FakeDecider()
    app = create_app(settings, make_shell=lambda s: shell, make_decider=lambda s: decider)
    with TestClient(app) as c:
        assert c.post("/api/setup/admin", json=CREDENTIALS).status_code == 201
        c.headers["X-Requested-With"] = "vegapunk"
        c.shell, c.decider = shell, decider
        c.conn = connect(settings.db_path)
        yield c
        c.conn.close()


def waiting(env, *, as_root=True, n=1, key="disk"):
    conn = env.conn
    finding = upsert_finding(
        conn, FindingDraft(key, "t", "d", "f", ()), key=key, trigger="watch", now=NOW
    )
    fix = store.propose(
        conn, finding, FixDraft("host", "s", "p"), target_id=None, target_name="Host", now=NOW
    )
    ids = [
        add_request(conn, fix, f"cmd{i}", "why", as_root=as_root, source="agent", now=NOW)
        for i in range(n)
    ]
    conn.execute("UPDATE fixes SET status = 'waiting', report = 'Waiting.' WHERE id = ?", (fix,))
    return fix, ids


def url(fix, rid, verb):
    return f"/api/fixes/{fix}/requests/{rid}/{verb}"


def req(env, fix, rid):
    return next(r for r in store.requests(env.conn, fix) if r["id"] == rid)


def test_routes_need_sign_in_and_the_header(client):
    assert client.post("/api/fixes/1/requests/1/run").status_code == 401
    assert client.post("/api/fixes/1/requests/1/skip").status_code == 401
    assert client.post("/api/fixes/1/requests/skip-rest").status_code == 401
    assert client.post("/api/fixes/1/requests/run-all").status_code == 401


def test_the_header_is_required(env):
    fix, [rid] = waiting(env)
    del env.headers["X-Requested-With"]
    assert env.post(url(fix, rid, "run")).status_code == 403
    assert env.post(url(fix, rid, "skip")).status_code == 403
    assert req(env, fix, rid)["state"] == "pending"


def test_run_as_root_with_its_fixed_limit(env):
    fix, [rid] = waiting(env)
    r = env.post(url(fix, rid, "run"))
    assert r.status_code == 200 and r.json()["id"] == fix
    assert env.shell.calls[0][:2] == ("cmd0", 600)
    assert env.shell.calls[0][2]["as_root"] is True
    assert env.decider.checks[0].asked_by == "admin" and env.decider.checks[0].as_root is True
    got = req(env, fix, rid)
    assert got["state"] == "ran" and got["decided_command"] == "cmd0" and got["timeout"] == 600
    [step] = store.get(env.conn, fix)["steps"]
    assert step["tool"] == "root_command" and step["ok"] is True
    assert got["step_position"] == step["position"]
    assert r.json()["status"] == "done"  # nothing left pending: settled


@pytest.mark.parametrize("timeout", [60, 900, 0, "x"])
def test_a_time_limit_sent_by_an_old_page_is_ignored(env, timeout):
    fix, [rid] = waiting(env)
    assert env.post(url(fix, rid, "run"), json={"timeout": timeout}).status_code == 200
    assert env.shell.calls[0][1] == 600 and req(env, fix, rid)["timeout"] == 600


def test_an_edited_command_is_stored_and_run(env):
    fix, [rid] = waiting(env)
    assert env.post(url(fix, rid, "run"), json={"command": "cmd0 --safe"}).status_code == 200
    assert env.shell.calls[0][0] == "cmd0 --safe"
    got = req(env, fix, rid)
    assert got["command"] == "cmd0" and got["decided_command"] == "cmd0 --safe"


def test_a_user_request_runs_as_the_user_for_60_seconds(env):
    fix, [rid] = waiting(env, as_root=False)
    assert env.post(url(fix, rid, "run"), json={"timeout": 120}).status_code == 200
    assert env.shell.calls[0][1] == 60 and req(env, fix, rid)["timeout"] == 60
    assert env.shell.calls[0][2]["as_root"] is False
    assert store.get(env.conn, fix)["steps"][0]["tool"] == "host_command"


@pytest.mark.parametrize("body", [{"command": "  "}, {"command": "a\x00b"}, {"command": 5}])
def test_bad_input_is_422_and_the_request_stays_pending(env, body):
    fix, [rid] = waiting(env)
    assert env.post(url(fix, rid, "run"), json=body).status_code == 422
    assert req(env, fix, rid)["state"] == "pending" and env.shell.calls == []


def test_a_decided_request_is_409(env):
    fix, [a, b] = waiting(env, n=2)
    assert env.post(url(fix, a, "run")).status_code == 200
    assert env.post(url(fix, a, "run")).status_code == 409
    assert env.post(url(fix, a, "skip")).status_code == 409
    assert len(env.shell.calls) == 1


def test_a_fix_that_is_not_waiting_is_409(env):
    fix, [rid] = waiting(env)
    env.conn.execute("UPDATE fixes SET status = 'failed' WHERE id = ?", (fix,))
    assert env.post(url(fix, rid, "run")).status_code == 409
    assert env.post(url(fix, rid, "skip")).status_code == 409


def test_unknown_fix_or_request_is_404(env):
    fix, [rid] = waiting(env)
    assert env.post(url(fix, rid + 99, "run")).status_code == 404
    assert env.post(url(fix + 99, rid, "skip")).status_code == 404


def test_observe_only_is_403(env):
    fix, [rid] = waiting(env)
    permissions.save_level(env.conn, "observe_only")
    r = env.post(url(fix, rid, "run"))
    assert r.status_code == 403 and r.json()["detail"] == "Agent permission level is Observe only."
    assert req(env, fix, rid)["state"] == "pending" and env.shell.calls == []


def test_a_refused_verdict_records_the_reason_and_runs_nothing(env):
    fix, [rid] = waiting(env)
    env.decider.verdict = Verdict("refuse", "Not on this host.")
    r = env.post(url(fix, rid, "run"))
    assert r.status_code == 200 and env.shell.calls == []
    assert req(env, fix, rid)["state"] == "ran"
    [step] = r.json()["steps"]
    assert step["ok"] is False and step["output"] == "Refused: Not on this host."
    assert r.json()["status"] == "failed"


def test_an_ask_verdict_from_the_admin_is_refused_too(env):
    fix, [rid] = waiting(env)
    env.decider.verdict = Verdict("ask", "hm")
    r = env.post(url(fix, rid, "run"))
    assert env.shell.calls == [] and r.json()["steps"][0]["output"] == "Refused: unknown decision."


def test_a_failing_command_fails_the_fix_and_output_is_redacted(env):
    fix, [rid] = waiting(env)
    env.shell.result = ShellResult(1, "boom password=hunter2hunter2")
    r = env.post(url(fix, rid, "run"))
    assert r.json()["status"] == "failed"
    out = r.json()["steps"][0]["output"]
    assert out.startswith("Exit code 1.") and "hunter2hunter2" not in out


def test_the_fix_waits_while_requests_remain(env):
    fix, [a, b] = waiting(env, n=2)
    assert env.post(url(fix, a, "run")).json()["status"] == "waiting"
    r = env.post(url(fix, b, "skip"))
    assert r.json()["status"] == "done" and req(env, fix, b)["state"] == "skipped"


def test_skip_runs_nothing_and_settles(env):
    fix, [rid] = waiting(env)
    r = env.post(url(fix, rid, "skip"))
    assert r.status_code == 200 and r.json()["status"] == "failed"
    assert env.shell.calls == []


def test_run_is_409_while_an_action_runs(env):
    fix, [rid] = waiting(env)
    with env.app.state.executor.hold_action():
        r = env.post(url(fix, rid, "run"))
    assert r.status_code == 409 and r.json()["detail"] == "Another action is running."
    assert req(env, fix, rid)["state"] == "pending"


class FlagShell(FakeShell):
    """Honours the stop flag as HostShell does; can hold a command until killed."""

    def __init__(self):
        super().__init__()
        self.flag = False
        self.hold = None
        self.started = None

    def clear_stop(self):
        self.flag = False

    def kill(self):
        self.flag = True
        if self.hold is not None:
            self.hold.set()

    def run(self, command, timeout, **kwargs):
        self.calls.append((command, timeout, kwargs))
        if self.flag:
            return ShellResult(None, "", stopped=True)
        if self.hold is not None:
            self.started.set()
            self.hold.wait(10)
            return ShellResult(None, "", stopped=True)
        return self.result


@pytest.fixture
def flagged(settings):
    shell = FlagShell()
    app = create_app(settings, make_shell=lambda s: shell, make_decider=lambda s: FakeDecider())
    with TestClient(app) as c:
        assert c.post("/api/setup/admin", json=CREDENTIALS).status_code == 201
        c.headers["X-Requested-With"] = "vegapunk"
        c.shell = shell
        c.conn = connect(settings.db_path)
        yield c
        c.conn.close()


def test_an_earlier_stop_does_not_end_a_later_run(flagged):
    fix, [rid] = waiting(flagged)
    flagged.shell.kill()  # the administrator stopped some other fix
    r = flagged.post(url(fix, rid, "run"))
    assert r.status_code == 200 and r.json()["status"] == "done"
    assert r.json()["steps"][0]["output"].startswith("Exit code 0.")


def test_stop_ends_a_running_request_and_the_fix_settles(flagged):
    import threading

    shell = flagged.shell
    shell.hold, shell.started = threading.Event(), threading.Event()
    fix, [rid] = waiting(flagged)
    out = {}
    t = threading.Thread(target=lambda: out.update(r=flagged.post(url(fix, rid, "run"))))
    t.start()
    assert shell.started.wait(5)
    assert flagged.post(f"/api/fixes/{fix}/stop").status_code == 204
    t.join(10)
    r = out["r"]
    assert r.status_code == 200 and r.json()["status"] == "failed"
    assert r.json()["steps"][0]["output"] == "Stopped by the administrator."
    assert req(flagged, fix, rid)["state"] == "ran"


def test_shutdown_kills_a_running_request(flagged):
    import asyncio
    import threading

    shell = flagged.shell
    shell.hold, shell.started = threading.Event(), threading.Event()
    fix, [rid] = waiting(flagged)
    t = threading.Thread(target=lambda: flagged.post(url(fix, rid, "run")))
    t.start()
    assert shell.started.wait(5)
    asyncio.run(flagged.app.state.executor.shutdown())
    assert shell.flag is True
    t.join(10)
    assert not t.is_alive()


def test_requests_are_in_the_payload_exactly_as_stored(env):
    fix, [rid] = waiting(env)
    secret = "curl -H password=hunter2hunter2 x"
    env.conn.execute("UPDATE command_requests SET command = ? WHERE id = ?", (secret, rid))
    got = env.post(url(fix, rid, "run"), json={"command": "ls -l"}).json()["requests"]
    [r] = got
    assert set(r) == {
        "id", "command", "decided_command", "edited", "reason", "as_root", "source", "state",
        "created_at", "decided_at", "timeout", "step_position", "folder", "skipped_by",
        "position", "total", "waits_for", "after_failure",
    }  # fmt: skip
    assert r["edited"] is True and r["decided_command"] == "ls -l" and r["state"] == "ran"
    # The administrator sees what was asked, secret and all: redaction is for the provider.
    assert r["command"] == secret and r["skipped_by"] is None
    fix2, [rid2] = waiting(env, key="other")
    skipped = env.post(url(fix2, rid2, "skip")).json()["requests"][0]
    assert skipped["state"] == "skipped" and skipped["edited"] is False
    assert skipped["skipped_by"] == "admin"
    finding = store.get(env.conn, fix2)["finding_id"]
    assert env.get(f"/api/findings/{finding}").json()["fix"]["requests"][0]["state"] == "skipped"


def test_a_shown_secret_runs_as_shown_but_its_step_is_redacted(env):
    fix, [rid] = waiting(env)
    secret = "curl -H password=hunter2hunter2 x"
    env.conn.execute("UPDATE command_requests SET command = ? WHERE id = ?", (secret, rid))
    assert env.post(url(fix, rid, "run")).status_code == 200
    assert env.shell.calls[-1][0] == secret
    [step] = [s for s in store.get(env.conn, fix)["steps"] if s["tool"] == "root_command"]
    assert "hunter2hunter2" not in step["input"]


def test_a_failed_step_write_still_settles_the_fix(env, monkeypatch):
    fix, [rid] = waiting(env)

    def boom(*a, **k):
        raise RuntimeError("disk")

    monkeypatch.setattr(store, "add_step", boom)
    r = env.post(url(fix, rid, "run"))
    assert r.status_code == 200
    assert req(env, fix, rid)["state"] == "ran"
    assert store.get(env.conn, fix)["status"] != "waiting"


def test_a_database_error_after_the_claim_still_finishes_the_request(env, monkeypatch):
    fix, [rid] = waiting(env)

    def boom(*a, **k):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(env.app.state.executor, "fix_folder", boom)
    with pytest.raises(RuntimeError):
        env.post(url(fix, rid, "run"))
    assert env.shell.calls == []
    assert req(env, fix, rid)["state"] == "ran"
    assert store.get(env.conn, fix)["status"] != "waiting"


def test_a_typed_redaction_marker_is_run_as_typed(env):
    fix, [rid] = waiting(env)
    r = env.post(url(fix, rid, "run"), json={"command": "echo [redacted]"})
    assert r.status_code == 200
    assert env.shell.calls[-1][0] == "echo [redacted]"


def test_settings_say_who_host_commands_run_as(env):
    executor = env.app.state.executor
    executor._tools = HostTools("x", False, "alice", (), (), False, "/home/alice")
    executor._host_reason = None
    executor._shell.identity = (1000, 1000)
    got = env.get("/api/settings/agent").json()
    assert got["host_identity"] == {
        "user": "alice",
        "uid": 1000,
        "gid": 1000,
        "home": "/home/alice",
    }
    assert got["host_reason"] is None


def test_a_long_command_is_shown_in_full(env):
    fix, [rid] = waiting(env)
    long = "echo " + "x" * 3_900
    env.conn.execute("UPDATE command_requests SET command = ? WHERE id = ?", (long, rid))
    got = env.get(f"/api/findings/{store.get(env.conn, fix)['finding_id']}").json()
    view = got["fix"]["requests"][0]
    assert view["command"] == long
    assert env.post(url(fix, rid, "run"), json={"command": view["command"]}).status_code == 200
    assert env.shell.calls[-1][0] == long


class CountingDocker:
    """Records every call; answers like a container named web in /srv/web."""

    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        def call(*args, **kwargs):
            self.calls.append(name)
            if name == "inspect_container":
                return {"Name": "/web", "Config": {"Labels": {}}}
            return []

        return call


def _subject(env, fix, subject="web"):
    env.conn.execute(
        "UPDATE findings SET subject = ? WHERE id = (SELECT finding_id FROM fixes WHERE id = ?)",
        (subject, fix),
    )


def test_an_ended_fix_payload_makes_no_docker_call(env):
    fix, [rid] = waiting(env)
    _subject(env, fix)
    env.post(url(fix, rid, "skip"))  # settles the fix
    assert store.get(env.conn, fix)["status"] in ("done", "failed")
    docker = CountingDocker()
    env.app.state.executor._docker = docker
    finding = store.get(env.conn, fix)["finding_id"]
    for _ in range(3):
        assert env.get(f"/api/findings/{finding}").json()["fix"]["requests"]
    assert docker.calls == []


def test_a_waiting_fix_payload_reads_its_one_container(env):
    fix, _ = waiting(env)
    _subject(env, fix)
    docker = CountingDocker()
    env.app.state.executor._docker = docker
    finding = store.get(env.conn, fix)["finding_id"]
    env.get(f"/api/findings/{finding}")
    assert docker.calls == ["inspect_container"]


def test_a_value_error_from_a_run_is_not_a_409(env, monkeypatch):
    from vegapunk.fixes.execute import RequestConflict

    fix, [rid] = waiting(env)
    ex = env.app.state.executor

    async def conflict(*a):
        raise RequestConflict("Nope.")

    async def bug(*a):
        raise ValueError("a bug")

    monkeypatch.setattr(ex, "run_request", conflict)
    r = env.post(url(fix, rid, "run"))
    assert r.status_code == 409 and r.json()["detail"] == "Nope."
    monkeypatch.setattr(ex, "run_request", bug)
    with pytest.raises(ValueError):
        env.post(url(fix, rid, "run"))


def test_skipping_the_rest_while_a_command_runs_leaves_the_fix_waiting(env):
    fix, [a, b] = waiting(env, n=2)
    assert store.start_request(env.conn, a, command="cmd0", timeout=60, now=NOW)
    r = env.post(f"/api/fixes/{fix}/requests/skip-rest")
    assert r.status_code == 200 and r.json()["status"] == "waiting"
    assert req(env, fix, b)["state"] == "skipped" and req(env, fix, b)["skipped_by"] == "admin"
    store.finish_request(env.conn, a, None)
    assert env.app.state.executor._settle_write(env.conn, fix, None, NOW) == "failed"


def test_the_api_key_is_scrubbed_by_value_from_a_runs_output(env):
    from vegapunk.ai.store import save_ai

    key = "zzqq-plain-secret-value-1234"  # nothing a pattern would catch
    save_ai(
        env.conn,
        env.app.state.crypto_key,
        base_url="https://api.example.com/v1",
        model="m",
        instructions="",
        api_key=key,
        now=NOW,
    )
    env.shell.result = ShellResult(0, f"token is {key} ok")
    fix, [rid] = waiting(env)
    r = env.post(url(fix, rid, "run"))
    assert key not in str(r.json())
    assert "[redacted]" in r.json()["steps"][0]["output"]


def test_extra_body_fields_are_ignored(env):
    fix, [rid] = waiting(env, as_root=False)
    r = env.post(url(fix, rid, "run"), json={"as_root": True, "source": "agent"})
    assert r.status_code == 200
    assert env.shell.calls[0][2]["as_root"] is False


# Requests in sequence: only the first one not decided yet can be run or skipped.


def test_a_later_request_is_409_until_the_earlier_one_is_decided(env):
    fix, [a, b, c] = waiting(env, n=3)
    r = env.post(url(fix, b, "run"))
    assert r.status_code == 409 and r.json()["detail"] == "Run or skip command 1 first."
    assert env.shell.calls == [] and req(env, fix, b)["state"] == "pending"
    # Out of turn is a conflict before bad input or the permission level is looked at.
    assert env.post(url(fix, c, "run"), json={"command": " "}).status_code == 409
    assert env.post(url(fix, a, "skip")).status_code == 200
    r = env.post(url(fix, c, "run"))
    assert r.status_code == 409 and r.json()["detail"] == "Run or skip command 2 first."
    assert env.post(url(fix, b, "run")).status_code == 200
    assert env.post(url(fix, c, "run")).json()["status"] == "done"
    assert [x[0] for x in env.shell.calls] == ["cmd1", "cmd2"]


def test_a_later_request_can_be_skipped_before_an_earlier_one_runs(env):
    # Skipping runs nothing, so it needn't wait its turn: the administrator can take a
    # command out of the list before running the rest.
    fix, [a, b, c] = waiting(env, n=3)
    r = env.post(url(fix, b, "skip"))
    assert r.status_code == 200 and r.json()["status"] == "waiting"
    assert req(env, fix, b)["state"] == "skipped" and req(env, fix, b)["skipped_by"] == "admin"
    assert env.post(url(fix, a, "run")).status_code == 200
    assert env.post(url(fix, c, "run")).json()["status"] == "done"
    assert [x[0] for x in env.shell.calls] == ["cmd0", "cmd2"]


def test_the_store_claims_only_in_turn(env):
    fix, [a, b] = waiting(env, n=2)
    assert store.start_request(env.conn, b, command="cmd1", timeout=60, now=NOW) is None
    assert store.blocker(env.conn, b) == (1, "pending") and store.blocker(env.conn, a) is None
    assert store.start_request(env.conn, a, command="cmd0", timeout=60, now=NOW)
    assert store.blocker(env.conn, b) == (1, "running")
    store.finish_request(env.conn, a, None)
    assert store.claim_request(env.conn, b, state="skipped", command=None, timeout=None, now=NOW)


def test_the_store_skips_out_of_turn(env):
    fix, [a, b] = waiting(env, n=2)
    assert store.claim_request(env.conn, b, state="skipped", command=None, timeout=None, now=NOW)
    assert store.start_request(env.conn, a, command="cmd0", timeout=600, now=NOW)


def test_the_executor_refuses_a_request_out_of_turn(env):
    from vegapunk.fixes.execute import RequestConflict

    fix, [a, b] = waiting(env, n=2)
    with pytest.raises(RequestConflict, match="Run or skip command 1 first."):
        env.app.state.executor._run_locked(env.conn, fix, b, None)
    assert env.shell.calls == [] and req(env, fix, b)["state"] == "pending"


def test_a_decision_request_takes_its_place_in_the_order(env):
    fix, [a] = waiting(env)
    conn = env.conn
    conn.execute("UPDATE fixes SET status = 'running' WHERE id = ?", (fix,))
    d = add_request(conn, fix, "ls /", "decide", as_root=False, source="decision", now=NOW)
    c = add_request(conn, fix, "cmd2", "why", as_root=True, source="agent", now=NOW)
    conn.execute("UPDATE fixes SET status = 'waiting' WHERE id = ?", (fix,))
    assert env.post(url(fix, a, "run")).status_code == 200
    r = env.post(url(fix, c, "run"))
    assert r.status_code == 409 and r.json()["detail"] == "Run or skip command 2 first."
    views = env.post(url(fix, d, "run")).json()["requests"]
    assert [v["source"] for v in views] == ["agent", "decision", "agent"]
    assert env.shell.calls[1][2]["as_root"] is False
    assert env.post(url(fix, c, "run")).status_code == 200


def test_skip_rest_skips_every_pending_request_and_settles(env):
    fix, [a, b, c] = waiting(env, n=3)
    assert env.post(url(fix, a, "run")).status_code == 200
    r = env.post(f"/api/fixes/{fix}/requests/skip-rest")
    assert r.status_code == 200 and r.json()["status"] == "done"
    assert [req(env, fix, x)["state"] for x in (a, b, c)] == ["ran", "skipped", "skipped"]
    assert {req(env, fix, x)["skipped_by"] for x in (b, c)} == {"admin"}
    assert len(env.shell.calls) == 1
    r = env.post(f"/api/fixes/{fix}/requests/skip-rest")
    assert r.status_code == 409 and r.json()["detail"] == "This fix isn't waiting for a decision."


def test_skip_rest_needs_the_header_a_fix_and_something_pending(env):
    fix, [rid] = waiting(env)
    assert env.post("/api/fixes/999/requests/skip-rest").status_code == 404
    del env.headers["X-Requested-With"]
    assert env.post(f"/api/fixes/{fix}/requests/skip-rest").status_code == 403
    env.headers["X-Requested-With"] = "vegapunk"
    assert store.start_request(env.conn, rid, command="cmd0", timeout=60, now=NOW)
    r = env.post(f"/api/fixes/{fix}/requests/skip-rest")
    assert r.status_code == 409 and r.json()["detail"] == "No command is waiting for a decision."


def test_the_payload_numbers_requests_and_says_what_waits(env):
    fix, [a, b, c] = waiting(env, n=3)
    views = env.get(f"/api/findings/{store.get(env.conn, fix)['finding_id']}").json()["fix"][
        "requests"
    ]
    assert [(v["position"], v["total"], v["waits_for"]) for v in views] == [
        (1, 3, None),
        (2, 3, 1),
        (3, 3, 1),
    ]
    assert all(v["after_failure"] is None for v in views)
    env.shell.result = ShellResult(2, "no such file")
    views = env.post(url(fix, a, "run")).json()["requests"]
    assert views[0]["state"] == "ran" and views[0]["after_failure"] is None
    assert views[1]["waits_for"] is None
    assert views[1]["after_failure"] == {"position": 1, "outcome": "exit", "exit_code": 2}
    assert views[2]["waits_for"] == 2 and views[2]["after_failure"] is None
    env.shell.result = ShellResult(0, "fine")
    views = env.post(url(fix, b, "run")).json()["requests"]
    assert views[2]["after_failure"] is None and views[2]["waits_for"] is None


@pytest.mark.parametrize(
    ("verdict", "outcome"), [(Verdict("refuse", "no"), "refused"), (Verdict("ask"), "refused")]
)
def test_a_refused_command_is_a_failure_for_the_next(env, verdict, outcome):
    fix, [a, b] = waiting(env, n=2)
    env.decider.verdict = verdict
    views = env.post(url(fix, a, "run")).json()["requests"]
    assert views[1]["after_failure"] == {"position": 1, "outcome": outcome, "exit_code": None}


def test_an_interrupted_or_stopped_command_is_a_failure_for_the_next(env):
    fix, [a, b, c] = waiting(env, n=3)
    assert store.start_request(env.conn, a, command="cmd0", timeout=60, now=NOW)
    store.interrupt_requests(env.conn, NOW)
    finding = store.get(env.conn, fix)["finding_id"]
    views = env.get(f"/api/findings/{finding}").json()["fix"]["requests"]
    assert views[1]["after_failure"]["outcome"] == "interrupted"
    env.shell.result = ShellResult(None, "", stopped=True)
    views = env.post(url(fix, b, "run")).json()["requests"]
    assert views[2]["after_failure"]["outcome"] == "stopped"


def test_a_skipped_request_before_is_not_a_failure(env):
    fix, [a, b] = waiting(env, n=2)
    views = env.post(url(fix, a, "skip")).json()["requests"]
    assert views[1]["after_failure"] is None and views[1]["waits_for"] is None


# Run all: the fix's pending requests, in order, in the background, stopping at a failure.


def run_all(env, fix, commands=None):
    body = {} if commands is None else {"commands": {str(k): v for k, v in commands.items()}}
    return env.post(f"/api/fixes/{fix}/requests/run-all", json=body)


def batch_done(env, fix):
    import time

    ex = env.app.state.executor
    for _ in range(1000):
        # The thread lets go of the lock last: wait for both, so busy() is false after.
        if not ex.batch_running(fix) and not ex.busy():
            return
        time.sleep(0.01)
    raise AssertionError("the batch never ended")


def payload(env, fix):
    finding = store.get(env.conn, fix)["finding_id"]
    return env.get(f"/api/findings/{finding}").json()["fix"]


def test_run_all_runs_every_pending_request_in_order_and_settles(env):
    fix, [a, b, c] = waiting(env, n=3)
    r = run_all(env, fix)
    assert r.status_code == 202 and r.json()["id"] == fix
    batch_done(env, fix)
    assert [x[0] for x in env.shell.calls] == ["cmd0", "cmd1", "cmd2"]
    assert all(x[2]["as_root"] is True for x in env.shell.calls)
    assert [req(env, fix, x)["state"] for x in (a, b, c)] == ["ran"] * 3
    assert all(ch.asked_by == "admin" for ch in env.decider.checks)
    got = payload(env, fix)
    assert got["status"] == "done" and got["batch_running"] is False
    assert [s["tool"] for s in got["steps"]] == ["root_command"] * 3


def test_run_all_with_no_body_runs_the_stored_commands(env):
    fix, [a] = waiting(env)
    assert env.post(f"/api/fixes/{fix}/requests/run-all").status_code == 202
    batch_done(env, fix)
    assert [x[0] for x in env.shell.calls] == ["cmd0"]


def test_run_all_runs_the_edits_exactly(env):
    fix, [a, b] = waiting(env, n=2)
    assert run_all(env, fix, {b: "cmd1 --safe"}).status_code == 202
    batch_done(env, fix)
    assert [x[0] for x in env.shell.calls] == ["cmd0", "cmd1 --safe"]
    assert req(env, fix, a)["decided_command"] == "cmd0"
    got = req(env, fix, b)
    assert got["command"] == "cmd1" and got["decided_command"] == "cmd1 --safe"


def test_run_all_gives_root_600_seconds_and_the_user_60(env):
    fix, [a, b] = waiting(env, n=2)
    env.conn.execute("UPDATE command_requests SET as_root = 0 WHERE id = ?", (b,))
    assert run_all(env, fix).status_code == 202
    batch_done(env, fix)
    assert [(x[1], x[2]["as_root"]) for x in env.shell.calls] == [(600, True), (60, False)]
    assert (req(env, fix, a)["timeout"], req(env, fix, b)["timeout"]) == (600, 60)


def test_run_all_stops_at_the_first_failure_and_leaves_the_rest_pending(env):
    fix, [a, b, c] = waiting(env, n=3)
    env.shell.results["cmd1"] = ShellResult(2, "no such file")
    assert run_all(env, fix).status_code == 202
    batch_done(env, fix)
    assert [x[0] for x in env.shell.calls] == ["cmd0", "cmd1"]
    got = payload(env, fix)
    assert got["status"] == "waiting" and got["batch_running"] is False
    assert [r["state"] for r in got["requests"]] == ["ran", "ran", "pending"]
    assert got["requests"][2]["after_failure"] == {"position": 2, "outcome": "exit", "exit_code": 2}
    # Running again runs the rest.
    assert run_all(env, fix).status_code == 202
    batch_done(env, fix)
    assert [x[0] for x in env.shell.calls] == ["cmd0", "cmd1", "cmd2"]
    assert payload(env, fix)["status"] == "done"


def test_a_refused_command_stops_the_batch(env):
    fix, [a, b] = waiting(env, n=2)
    env.decider.verdict = Verdict("refuse", "no")
    assert run_all(env, fix).status_code == 202
    batch_done(env, fix)
    assert env.shell.calls == [] and len(env.decider.checks) == 1
    assert [req(env, fix, x)["state"] for x in (a, b)] == ["ran", "pending"]


def test_an_edit_that_check_command_refuses_in_the_run_stops_the_batch(env, monkeypatch):
    from vegapunk.fixes import execute
    from vegapunk.host.shell import CommandRefused

    calls = []

    def refuse(command):
        calls.append(command)
        if command == "cmd0":
            raise CommandRefused("No.")

    monkeypatch.setattr(execute, "check_command", refuse)
    fix, [a, b] = waiting(env, n=2)
    assert run_all(env, fix).status_code == 202
    batch_done(env, fix)
    assert env.shell.calls == [] and calls == ["cmd0"]
    assert req(env, fix, b)["state"] == "pending"


def test_run_all_leaves_skipped_requests_alone(env):
    fix, [a, b, c] = waiting(env, n=3)
    assert env.post(url(fix, b, "skip")).status_code == 200
    assert run_all(env, fix).status_code == 202
    batch_done(env, fix)
    assert [x[0] for x in env.shell.calls] == ["cmd0", "cmd2"]
    assert req(env, fix, b)["state"] == "skipped"
    assert payload(env, fix)["status"] == "done"


@pytest.mark.parametrize(
    "commands",
    [
        {"x": "ls"},
        {"0": "ls"},
        {"99999": "ls"},
        {"1": 5},
        {"1": "  "},
        {"1": "a\x00b"},
    ],
)
def test_bad_edits_are_422_and_nothing_runs(env, commands):
    fix, [rid] = waiting(env)
    body = {"commands": {(str(rid) if k == "1" else k): v for k, v in commands.items()}}
    r = env.post(f"/api/fixes/{fix}/requests/run-all", json=body)
    assert r.status_code == 422
    assert env.shell.calls == [] and req(env, fix, rid)["state"] == "pending"


def test_an_edit_for_another_fix_or_a_decided_request_is_422(env):
    fix, [a, b] = waiting(env, n=2)
    other, [o] = waiting(env, key="other")
    assert run_all(env, fix, {o: "ls"}).status_code == 422
    assert env.post(url(fix, a, "skip")).status_code == 200
    assert run_all(env, fix, {a: "ls"}).status_code == 422
    assert env.shell.calls == []


def test_run_all_404_409_and_403(env):
    assert run_all(env, 999).status_code == 404
    assert env.post("/api/fixes/abc/requests/run-all").status_code == 404
    fix, [rid] = waiting(env)
    permissions.save_level(env.conn, "observe_only")
    r = run_all(env, fix)
    assert r.status_code == 403 and r.json()["detail"] == "Agent permission level is Observe only."
    permissions.save_level(env.conn, "ask_first")
    with env.app.state.executor.hold_action():
        r = run_all(env, fix)
    assert r.status_code == 409 and r.json()["detail"] == "Another action is running."
    env.conn.execute("UPDATE fixes SET status = 'failed' WHERE id = ?", (fix,))
    r = run_all(env, fix)
    assert r.status_code == 409 and r.json()["detail"] == "This fix isn't waiting for a decision."
    fix2, [rid2] = waiting(env, key="other")
    assert store.start_request(env.conn, rid2, command="cmd0", timeout=600, now=NOW)
    r = run_all(env, fix2)
    assert r.status_code == 409 and r.json()["detail"] == "No command is waiting for a decision."
    assert env.shell.calls == []


def test_run_all_needs_the_header(env):
    fix, [rid] = waiting(env)
    del env.headers["X-Requested-With"]
    assert run_all(env, fix).status_code == 403
    assert req(env, fix, rid)["state"] == "pending" and env.shell.calls == []


def held(flagged, n=3):
    import threading

    shell = flagged.shell
    shell.hold, shell.started = threading.Event(), threading.Event()
    fix, ids = waiting(flagged, n=n)
    assert run_all(flagged, fix).status_code == 202
    assert shell.started.wait(5)
    return fix, ids


def test_one_batch_at_a_time_and_nothing_else_meanwhile(flagged):
    fix, [a, b, c] = held(flagged)
    assert payload(flagged, fix)["batch_running"] is True
    r = run_all(flagged, fix)
    assert r.status_code == 409 and r.json()["detail"] == "Another action is running."
    r = flagged.post(url(fix, b, "run"))
    assert r.status_code == 409
    assert flagged.post(f"/api/fixes/{fix}/stop").status_code == 204
    batch_done(flagged, fix)


def test_stop_ends_the_command_at_work_and_the_batch(flagged):
    fix, [a, b, c] = held(flagged)
    assert flagged.post(f"/api/fixes/{fix}/stop").status_code == 204
    batch_done(flagged, fix)
    assert [x[0] for x in flagged.shell.calls] == ["cmd0"]
    got = payload(flagged, fix)
    assert [r["state"] for r in got["requests"]] == ["ran", "pending", "pending"]
    assert got["steps"][0]["output"] == "Stopped by the administrator."
    assert got["status"] == "waiting" and got["batch_running"] is False
    # A new batch starts afresh: the Stop does not hold for it.
    flagged.shell.hold = None
    assert run_all(flagged, fix).status_code == 202
    batch_done(flagged, fix)
    assert [x[0] for x in flagged.shell.calls] == ["cmd0", "cmd1", "cmd2"]
    assert payload(flagged, fix)["status"] == "done"


def test_shutdown_ends_the_batch(flagged):
    import asyncio

    fix, [a, b] = held(flagged, n=2)
    asyncio.run(flagged.app.state.executor.shutdown())
    assert flagged.shell.flag is True
    batch_done(flagged, fix)
    assert [x[0] for x in flagged.shell.calls] == ["cmd0"]
    assert req(flagged, fix, b)["state"] == "pending"


def test_a_fix_can_not_start_while_a_batch_runs(flagged):
    fix, _ = held(flagged, n=1)
    assert flagged.app.state.executor.busy() is True
    assert flagged.post(f"/api/fixes/{fix}/stop").status_code == 204
    batch_done(flagged, fix)
    assert flagged.app.state.executor.busy() is False


def test_the_batch_runs_on_its_own_thread_that_nothing_can_cancel(env):
    import threading

    fix, [a] = waiting(env)
    seen = []
    real = env.shell.run

    def run(command, timeout, **kwargs):
        seen.append(threading.current_thread().name)
        return real(command, timeout, **kwargs)

    env.shell.run = run
    assert run_all(env, fix).status_code == 202
    batch_done(env, fix)
    assert seen == ["vegapunk-run-all"]


def test_a_batch_thread_that_cannot_start_lets_go_of_the_lock(env, monkeypatch):
    import asyncio

    from vegapunk.fixes import execute

    class NoStart:
        def __init__(self, *a, **k):
            pass

        def start(self):
            raise RuntimeError("can't start a thread")

    monkeypatch.setattr(execute.threading, "Thread", NoStart)
    fix, [a] = waiting(env)
    ex = env.app.state.executor
    with pytest.raises(RuntimeError):
        asyncio.run(ex.run_all(fix, {}))
    assert not ex.busy() and not ex.batch_running(fix)
    assert req(env, fix, a)["state"] == "pending"
