"""The fix routes: a finding's fix, approving, rejecting, editing, stopping and proposing."""

import asyncio
import contextlib
import json
import sqlite3
import threading
import time
from datetime import UTC, datetime

import pytest

from tests.conftest import CREDENTIALS
from tests.helpers import listing, obs
from vegapunk.ai import store as ai_store
from vegapunk.api.fixes import auto_approve
from vegapunk.db import connect
from vegapunk.fixes import store
from vegapunk.fixes.execute import ExecutorBusy
from vegapunk.fixes.store import FixDraft
from vegapunk.host.actions import KEPT_GONE, Outcome
from vegapunk.host.docker import DockerError
from vegapunk.watch import findings

T = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
KEY = "sk-fixes-api-key-000111222333"
OFF = "The agent is off. Connect an AI provider, or switch it on, in Settings."
DECIDED = "This fix has already been decided."
NOT_OPEN = "This finding is no longer open."
RUNNING = "Another fix is running."
OWN = "Vegapunk can't stop or restart its own container."


class FakeExecutor:
    def __init__(self, own_id=None):
        self.own_id = own_id
        self.started: list[int] = []
        self.stopped: list[int] = []
        self.live = False
        self.race = False
        self.stop_result = True
        self.late_own_id = None  # what a second look at Docker would find
        self.refreshed = 0
        self.lock = threading.Lock()  # the one action lock, as the real executor has
        self.host_reason = "Vegapunk isn't running as root. See docs/host-fixes.md."
        self.host_checks = 0
        self.probe_takes_lock = False
        self.race_once_probe = False

    def host_identity(self):
        return None

    async def check_host(self, *, force=False):
        self.host_checks += 1
        if self.probe_takes_lock:  # the daily probe starts while approval is in its awaits
            self.lock.acquire()
            threading.Timer(0.2, self.lock.release).start()
            self.probe_takes_lock = False
        return self.host_reason

    async def wait_for_action(self, timeout=20.0):
        end = time.monotonic() + timeout
        while not self.live and self.lock.locked() and time.monotonic() < end:
            await asyncio.sleep(0.02)

    async def refresh_own_id(self):
        self.refreshed += 1
        if self.own_id is None:
            self.own_id = self.late_own_id
        return self.own_id

    def busy(self):
        return self.live or self.lock.locked()

    def running(self):
        return self.live

    @contextlib.contextmanager
    def hold_action(self):
        if not self.lock.acquire(blocking=False):
            raise ExecutorBusy
        try:
            yield
        finally:
            self.lock.release()

    async def start(self, fix_id, config):
        if self.race:
            raise ExecutorBusy
        if self.race_once_probe:  # the probe took the lock just before start
            self.race_once_probe = False
            self.lock.acquire()
            threading.Timer(0.2, self.lock.release).start()
            raise ExecutorBusy
        assert config.api_key == KEY
        self.started.append(fix_id)

    async def stop(self, fix_id):
        self.stopped.append(fix_id)
        return self.stop_result


class KeptActions:
    """Rolls back and discards with a scripted result, recording each call."""

    def __init__(self):
        self.calls = []
        self.result = Outcome("Rolled back.")
        self.discarded = Outcome("Discarded the kept copy.")
        self.error = None

    def rollback(self, name, kept, new_id, *, stop_timeout, own_id=None, restart_policy=None):
        self.calls.append(("rollback", name, kept, new_id, stop_timeout, own_id, restart_policy))
        if self.error:
            raise self.error
        return self.result

    def discard_rollback(self, kept, *, stop_timeout, own_id=None):
        self.calls.append(("discard", kept, stop_timeout, own_id))
        if self.error:
            raise self.error
        return self.discarded


class FakeRunner:
    def __init__(self, skipped=None, running=False, started=True):
        self.skipped, self.running, self.started = skipped, running, started
        self.proposed: list[int] = []

    async def status(self):
        return {
            "running": self.running,
            "last_run_at": None,
            "last_error": None,
            "skipped": self.skipped,
        }

    async def propose_fix_now(self, finding_id):
        if not self.started:
            return False
        self.proposed.append(finding_id)
        return True


@pytest.fixture
def api(client, settings):
    assert client.post("/api/setup/admin", json=CREDENTIALS).status_code == 201
    client.headers["X-Requested-With"] = "vegapunk"
    body = {"base_url": "https://api.example.com/v1", "model": "m", "api_key": KEY}
    assert client.put("/api/settings/ai", json=body).status_code == 200
    real_executor = client.app.state.executor
    real_actions = client.app.state.actions
    client.executor = FakeExecutor()
    client.app.state.executor = client.executor
    client.actions = KeptActions()
    client.app.state.actions = client.actions
    client.runner = FakeRunner()
    client.app.state.runner = client.runner
    conn = connect(settings.db_path)
    listing(conn, T, obs("c1", "web"), obs("c2", "db"))
    client.conn = conn
    yield client
    client.app.state.runner = None
    client.app.state.executor = real_executor
    client.app.state.actions = real_actions
    conn.close()


def add_finding(api, subject="web", key="k1"):
    draft = findings.FindingDraft(subject, "Web is stuck", "It stopped.", "Restart it.", ())
    return findings.upsert_finding(api.conn, draft, key=key, trigger="watch", now=T)


def add_fix(api, kind="container", target_id="c1", target_name="web", key="k1"):
    fid = add_finding(api, subject=target_name, key=key)
    return store.propose(
        api.conn,
        fid,
        FixDraft(kind, "Restart web.", "Restart `web` and check it is up."),
        target_id=target_id,
        target_name=target_name,
        now=T,
    )


def status(api, fix_id):
    return store.get(api.conn, fix_id)["status"]


def test_routes_require_sign_in(client):
    for method, url in [
        ("post", "/api/findings/1/fix"),
        ("put", "/api/fixes/1"),
        ("post", "/api/fixes/1/approve"),
        ("post", "/api/fixes/1/reject"),
        ("post", "/api/fixes/1/stop"),
        ("post", "/api/fixes/1/rollback"),
        ("post", "/api/fixes/1/discard-rollback"),
    ]:
        assert getattr(client, method)(url).status_code == 401


def test_finding_detail_has_its_fix(api):
    bare = add_finding(api, subject="db", key="k2")
    assert api.get(f"/api/findings/{bare}").json()["fix"] is None
    fix_id = add_fix(api)
    finding_id = store.get(api.conn, fix_id)["finding_id"]
    fix = api.get(f"/api/findings/{finding_id}").json()["fix"]
    assert set(fix) == {
        "id",
        "finding_id",
        "finding_title",
        "kind",
        "target_id",
        "target_name",
        "summary",
        "prompt",
        "prompt_edited",
        "status",
        "report",
        "created_at",
        "decided_at",
        "started_at",
        "finished_at",
        "steps",
        "can_approve",
        "cannot_approve",
        "verification",
        "verified_at",
        "approved_by",
        "rollback_container",
        "can_rollback",
        "can_discard_rollback",
        "approval_reason",
        "verify_minutes",
        "verify_max_checks",
        "verify_checks",
        "verify_note",
        "command_limit_seconds",
        "batch_running",
        "max_actions",
        "rollback_keep_hours",
        "repeats",
        "reject_reason",
        "agent_outcome",
        "agent_reason",
        "requests",
    }
    assert "new_container_id" not in fix and "rollback_policy" not in fix
    assert (fix["verify_minutes"], fix["rollback_keep_hours"]) == (5, 24)
    assert fix["id"] == fix_id and fix["status"] == "proposed"
    assert fix["can_approve"] is True and fix["cannot_approve"] is None
    assert fix["steps"] == [] and fix["prompt_edited"] is False


def test_finding_detail_says_why_it_cannot_be_approved(api):
    fix_id = add_fix(api)
    api.executor.live = True
    fix = api.get(f"/api/findings/{store.get(api.conn, fix_id)['finding_id']}").json()["fix"]
    assert fix["can_approve"] is False and fix["cannot_approve"] == RUNNING


def test_a_decided_fix_has_nothing_to_approve(api):
    fix_id = add_fix(api)
    assert api.post(f"/api/fixes/{fix_id}/reject").status_code == 204
    fix = api.get(f"/api/findings/{store.get(api.conn, fix_id)['finding_id']}").json()["fix"]
    assert fix["can_approve"] is False and fix["cannot_approve"] is None


def test_approve_starts_once(api):
    fix_id = add_fix(api)
    r = api.post(f"/api/fixes/{fix_id}/approve")
    assert r.status_code == 202 and r.json() == {"started": True}
    assert api.executor.started == [fix_id]
    assert status(api, fix_id) == "approved"
    assert store.get(api.conn, fix_id)["approved_by"] == "you"
    r = api.post(f"/api/fixes/{fix_id}/approve")
    assert r.status_code == 409 and r.json()["detail"] == DECIDED
    assert api.executor.started == [fix_id]


def test_a_host_fix_can_be_approved_when_the_host_can_run_commands(api):
    fix_id = add_fix(api)
    _host(api, fix_id)
    fix = api.get(f"/api/findings/{finding_of(api, fix_id)}").json()["fix"]
    assert fix["can_approve"] is False
    assert fix["cannot_approve"].startswith("Vegapunk isn't running as root.")
    assert fix["approval_reason"].startswith(
        "Host fixes run commands on the host as the user Vegapunk runs as"
    )
    assert (
        "anything that needs root asks you again: you see every command, and confirm the list, "
        "before it runs." in fix["approval_reason"]
    )
    assert "one command at a time" not in fix["approval_reason"]
    assert fix["command_limit_seconds"] == 60 and fix["max_actions"] == 15
    api.executor.host_reason = None
    assert api.get(f"/api/findings/{finding_of(api, fix_id)}").json()["fix"]["can_approve"]
    r = api.post(f"/api/fixes/{fix_id}/approve")
    assert r.status_code == 202 and api.executor.started == [fix_id]
    assert api.executor.host_checks >= 1


def test_observe_only_refuses_a_host_fix_too(api):
    fix_id = add_fix(api)
    _host(api, fix_id)
    api.executor.host_reason = None
    api.put("/api/settings/agent", json={"permission_level": "observe_only"})
    r = api.post(f"/api/fixes/{fix_id}/approve")
    assert r.status_code == 409 and r.json()["detail"] == "Agent permission level is Observe only."


def finding_of(api, fix_id):
    return store.get(api.conn, fix_id)["finding_id"]


def _resolve(api, fix_id):
    # Closed without touching its fix (resolving now rejects a proposed fix: see below).
    api.conn.execute("UPDATE findings SET status = 'resolved' WHERE key = 'k1'")
    api.conn.commit()


def _remove(api, fix_id):
    listing(api.conn, T, obs("c2", "db"))


def _recreate(api, fix_id):
    listing(api.conn, T, obs("c9", "web"), obs("c2", "db"))


def _own(api, fix_id):
    api.executor.own_id = "c1"


def _host(api, fix_id):
    api.conn.execute("UPDATE fixes SET kind = 'host', target_id = NULL WHERE id = ?", (fix_id,))
    api.conn.commit()


def _repository(api, fix_id):
    api.conn.execute("UPDATE fixes SET kind = 'repository' WHERE id = ?", (fix_id,))
    api.conn.commit()


def _off(api, fix_id):
    assert (
        api.put(
            "/api/settings/ai",
            json={"base_url": "https://api.example.com/v1", "model": "m", "active": False},
        ).status_code
        == 200
    )


def _rejected(api, fix_id):
    ai_store.mark_key_rejected(api.conn, T)


def _running(api, fix_id):
    api.executor.live = True


def _running_in_db(api, fix_id):
    other = add_fix(api, target_name="db", target_id="c2", key="k2")
    store.decide(api.conn, other, "approved", T)
    store.start(api.conn, other, T)


@pytest.mark.parametrize(
    "change,message",
    [
        (_resolve, NOT_OPEN),
        (_remove, "The container has changed since this fix was proposed."),
        (_recreate, "The container has changed since this fix was proposed."),
        (_own, "Vegapunk can't stop or restart its own container."),
        (_host, "Vegapunk isn't running as root. See docs/host-fixes.md."),
        (_repository, "Repository fixes come in a later version."),
        (_off, OFF),
        (_rejected, "Your AI provider rejected the API key."),
        (_running, RUNNING),
        (_running_in_db, RUNNING),
    ],
)
def test_approve_refuses(api, change, message):
    fix_id = add_fix(api)
    change(api, fix_id)
    r = api.post(f"/api/fixes/{fix_id}/approve")
    assert r.status_code == 409 and r.json()["detail"] == message
    assert status(api, fix_id) == "proposed"
    assert api.executor.started == []
    fix = api.get(f"/api/findings/{store.get(api.conn, fix_id)['finding_id']}").json()["fix"]
    assert fix["can_approve"] is False and fix["cannot_approve"] == message


def test_approve_reads_the_own_container_again_when_unknown(api):
    fix_id = add_fix(api)
    api.executor.late_own_id = "c1"  # unknown at startup; the fix's own target
    r = api.post(f"/api/fixes/{fix_id}/approve")
    assert r.status_code == 409 and r.json()["detail"] == OWN
    assert api.executor.refreshed == 1 and api.executor.started == []
    assert status(api, fix_id) == "proposed"


def test_approve_goes_on_when_the_own_container_stays_unknown(api):
    fix_id = add_fix(api)
    assert api.post(f"/api/fixes/{fix_id}/approve").status_code == 202
    assert api.executor.refreshed == 1 and api.executor.started == [fix_id]


def test_approve_with_the_finding_gone_is_refused(api):
    fix_id = add_fix(api)
    api.conn.execute("PRAGMA foreign_keys = ON")
    api.conn.execute("DELETE FROM findings")
    api.conn.commit()
    r = api.post(f"/api/fixes/{fix_id}/approve")
    assert r.status_code == 409 and r.json()["detail"] == NOT_OPEN


def test_approve_that_loses_a_race_to_another_fix_fails_it(api):
    fix_id = add_fix(api)
    api.executor.race = True
    r = api.post(f"/api/fixes/{fix_id}/approve")
    assert r.status_code == 409 and r.json()["detail"] == RUNNING
    fix = store.get(api.conn, fix_id)
    assert fix["status"] == "failed" and fix["report"] == "Another fix was running."


def test_approve_waits_for_the_host_probe_instead_of_failing_the_fix(api):
    fix_id = add_fix(api)
    api.executor.probe_takes_lock = True  # the probe holds the action lock during approval
    r = api.post(f"/api/fixes/{fix_id}/approve")
    assert r.status_code == 202 and api.executor.started == [fix_id]
    assert store.get(api.conn, fix_id)["status"] == "approved"


def test_approve_whose_start_loses_the_lock_to_the_probe_retries_once_it_is_free(api):
    fix_id = add_fix(api)
    api.executor.race_once_probe = True
    r = api.post(f"/api/fixes/{fix_id}/approve")
    assert r.status_code == 202 and api.executor.started == [fix_id]
    assert store.get(api.conn, fix_id)["report"] != "Another fix was running."


def test_edit_prompt_marks_it_edited(api):
    fix_id = add_fix(api)
    r = api.put(f"/api/fixes/{fix_id}", json={"prompt": "  Restart `web` once.  "})
    assert r.status_code == 200
    body = r.json()
    assert body["prompt"] == "Restart `web` once." and body["prompt_edited"] is True
    assert body["can_approve"] is True
    for bad in ({"prompt": "   "}, {"prompt": "x" * 4001}, {}, {"prompt": 3}):
        assert api.put(f"/api/fixes/{fix_id}", json=bad).status_code == 422
    assert api.post(f"/api/fixes/{fix_id}/reject").status_code == 204
    r = api.put(f"/api/fixes/{fix_id}", json={"prompt": "Again."})
    assert r.status_code == 409 and r.json()["detail"] == DECIDED


def test_reject_then_propose_again(api):
    fix_id = add_fix(api)
    finding_id = store.get(api.conn, fix_id)["finding_id"]
    r = api.post(f"/api/findings/{finding_id}/fix")
    assert r.status_code == 409 and r.json()["detail"] == "This finding already has a fix."
    assert api.post(f"/api/fixes/{fix_id}/reject").status_code == 204
    assert status(api, fix_id) == "rejected"
    r = api.post(f"/api/fixes/{fix_id}/reject")
    assert r.status_code == 409 and r.json()["detail"] == DECIDED
    r = api.post(f"/api/findings/{finding_id}/fix")
    assert r.status_code == 202 and r.json() == {"started": True}
    assert api.runner.proposed == [finding_id]


@pytest.mark.parametrize(
    "setup,message",
    [
        (lambda api, f: findings.resolve(api.conn, "k1", T), NOT_OPEN),
        (
            lambda api, f: ai_store.mark_key_rejected(api.conn, T),
            "Your AI provider rejected the API key.",
        ),
        (
            lambda api, f: setattr(api.runner, "started", False),
            "Another check is running. Try again in a moment.",
        ),
        (
            lambda api, f: setattr(api.runner, "running", True),
            "Another check is running. Try again in a moment.",
        ),
        (
            lambda api, f: setattr(api.runner, "skipped", "unsupported"),
            "Your AI provider can't give structured answers, so checks can't run.",
        ),
        (
            lambda api, f: setattr(api.app.state, "runner", None),
            "Checks aren't running on this server.",
        ),
    ],
)
def test_propose_conflicts(api, setup, message):
    finding_id = add_finding(api)
    setup(api, finding_id)
    r = api.post(f"/api/findings/{finding_id}/fix")
    assert r.status_code == 409 and r.json()["detail"] == message
    assert api.runner.proposed == []


def test_propose_unknown_finding_is_404(api):
    for bad in ("999", "abc", "9" * 40):
        r = api.post(f"/api/findings/{bad}/fix")
        assert r.status_code == 404 and r.json()["detail"] == "No such finding."


def test_stop(api):
    fix_id = add_fix(api)
    assert api.post(f"/api/fixes/{fix_id}/stop").status_code == 204
    assert api.executor.stopped == [fix_id]
    api.executor.stop_result = False
    r = api.post(f"/api/fixes/{fix_id}/stop")
    assert r.status_code == 409 and r.json()["detail"] == "This fix isn't running."


@pytest.mark.parametrize("bad", ["999", "abc", "0", "-1", "9" * 40, "١"])
def test_unknown_or_bad_fix_ids_are_404(api, bad):
    for method, suffix, kw in [
        ("put", "", {"json": {"prompt": "x"}}),
        ("post", "/approve", {}),
        ("post", "/reject", {}),
        ("post", "/stop", {}),
        ("post", "/rollback", {}),
        ("post", "/discard-rollback", {}),
    ]:
        r = getattr(api, method)(f"/api/fixes/{bad}{suffix}", **kw)
        assert r.status_code == 404 and r.json()["detail"] == "No such fix."


@pytest.mark.parametrize(
    "suffix", ["approve", "reject", "stop", "fix", "rollback", "discard-rollback"]
)
def test_body_less_posts_need_the_header(api, suffix):
    fix_id = add_fix(api)
    url = (
        f"/api/findings/{store.get(api.conn, fix_id)['finding_id']}/fix"
        if suffix == "fix"
        else f"/api/fixes/{fix_id}/{suffix}"
    )
    del api.headers["X-Requested-With"]
    r = api.post(url)
    assert r.status_code == 403 and r.json() == {"detail": "Missing request header."}
    assert status(api, fix_id) == "proposed"
    assert api.executor.started == [] and api.executor.stopped == []


def test_responses_never_carry_the_key(api):
    hint = api.get("/api/settings/ai").json()["key_hint"]
    fix_id = add_fix(api)
    finding_id = store.get(api.conn, fix_id)["finding_id"]
    texts = [
        api.get(f"/api/findings/{finding_id}").text,
        api.put(f"/api/fixes/{fix_id}", json={"prompt": "Restart it."}).text,
        api.post(f"/api/findings/{finding_id}/fix").text,
        api.post(f"/api/fixes/{fix_id}/approve").text,
        api.post(f"/api/fixes/{fix_id}/stop").text,
    ]
    for t in texts:
        assert KEY not in t and hint not in t


def test_a_fix_that_cannot_start_fails_and_frees_the_finding(api, monkeypatch, caplog):
    fix_id = add_fix(api)
    finding_id = store.get(api.conn, fix_id)["finding_id"]

    async def broken(fix_id, config):
        raise sqlite3.OperationalError("database is locked: password=hunter2")

    monkeypatch.setattr(api.executor, "start", broken)
    r = api.post(f"/api/fixes/{fix_id}/approve")
    assert r.status_code == 500 and r.json() == {"detail": "The fix couldn't start."}
    assert "hunter2" not in caplog.text and "OperationalError" in caplog.text
    fix = store.get(api.conn, fix_id)
    assert fix["status"] == "failed" and fix["report"] == "The fix couldn't start."
    r = api.post(f"/api/findings/{finding_id}/fix")
    assert r.status_code == 202 and api.runner.proposed == [finding_id]


# ---- approving a Docker fix
def add_docker_fix(api, key="k1"):
    fid = add_finding(api, subject="host", key=key)
    return store.propose(
        api.conn,
        fid,
        FixDraft("docker", "Remove the build cache.", "Remove Docker's build cache."),
        target_id=None,
        target_name="Docker",
        now=T,
    )


def test_a_docker_fix_can_be_approved_whatever_vegapunks_own_container(api):
    fix_id = add_docker_fix(api)
    api.executor.own_id = "c1"
    r = api.post(f"/api/fixes/{fix_id}/approve")
    assert r.status_code == 202 and api.executor.started == [fix_id]
    fix = store.get(api.conn, fix_id)
    assert fix["status"] == "approved" and fix["approved_by"] == "you"


def test_a_docker_fix_still_waits_for_another_fix(api):
    fix_id = add_docker_fix(api)
    api.executor.live = True
    r = api.post(f"/api/fixes/{fix_id}/approve")
    assert r.status_code == 409 and r.json()["detail"] == RUNNING


# ---- roll back and discard
KEPT = "web.vegapunk-rollback-1"
NEW_ID = "n" * 64
POLICY = {"Name": "unless-stopped", "MaximumRetryCount": 0}
NO_ROLLBACK = "This fix kept no copy to roll back to."


def updated_fix(api, verification="pending"):
    fix_id = add_fix(api)
    store.decide(api.conn, fix_id, "approved", T, approved_by="you")
    store.start(api.conn, fix_id, T)
    store.finish(api.conn, fix_id, "done", "I updated web.", T)
    store.set_rollback_container(api.conn, fix_id, KEPT, NEW_ID, POLICY)
    store.set_verification(api.conn, fix_id, verification, T)
    return fix_id


def payload(api, fix_id):
    return api.get(f"/api/findings/{store.get(api.conn, fix_id)['finding_id']}").json()["fix"]


def test_an_updated_fix_offers_rollback_and_discard(api):
    fix_id = updated_fix(api)
    fix = payload(api, fix_id)
    assert fix["rollback_container"] == KEPT
    assert fix["can_rollback"] is True and fix["can_discard_rollback"] is True
    assert fix["verification"] == "pending" and fix["approved_by"] == "you"
    api.executor.live = True  # nothing is rolled back while a fix runs
    fix = payload(api, fix_id)
    assert fix["can_rollback"] is False and fix["can_discard_rollback"] is False


def test_rollback_restores_and_records_a_step(api):
    fix_id = updated_fix(api)
    api.executor.own_id = "own"
    r = api.post(f"/api/fixes/{fix_id}/rollback")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and body["message"] == "Rolled back."
    assert api.actions.calls == [("rollback", "web", KEPT, NEW_ID, 30, "own", POLICY)]
    fix = body["fix"]
    assert fix["rollback_container"] is None and fix["can_rollback"] is False
    assert fix["verification"] == "not_verified" and fix["verified_at"]
    (step,) = fix["steps"]
    assert (step["tool"], step["output"], step["ok"]) == ("rollback", "Rolled back.", True)
    assert json.loads(step["input"]) == {"container": KEPT}
    assert store.get(api.conn, fix_id)["new_container_id"] is None
    # A second rollback is refused: nothing is kept any more.
    r = api.post(f"/api/fixes/{fix_id}/rollback")
    assert r.status_code == 409 and r.json()["detail"] == NO_ROLLBACK
    assert len(api.actions.calls) == 1


def test_rollback_leaves_a_settled_verification_alone(api):
    fix_id = updated_fix(api, verification="verified")
    assert api.post(f"/api/fixes/{fix_id}/rollback").json()["fix"]["verification"] == "verified"


def test_a_failed_rollback_keeps_the_copy_and_says_why(api):
    fix_id = updated_fix(api)
    api.actions.result = Outcome("The container is no longer the one the update made.", ok=False)
    body = api.post(f"/api/fixes/{fix_id}/rollback").json()
    assert body["ok"] is False and body["message"].startswith("The container is no longer")
    fix = body["fix"]
    assert fix["rollback_container"] == KEPT and fix["verification"] == "pending"
    assert fix["steps"][0]["ok"] is False


def test_a_docker_error_on_rollback_is_a_failed_step(api):
    fix_id = updated_fix(api)
    api.actions.error = DockerError("Docker can't be reached.")
    body = api.post(f"/api/fixes/{fix_id}/rollback").json()
    assert body["ok"] is False and body["message"] == "Docker can't be reached."
    assert body["fix"]["rollback_container"] == KEPT


def test_a_kept_copy_already_gone_is_forgotten(api):
    fix_id = updated_fix(api)
    api.actions.result = Outcome(KEPT_GONE, ok=False)
    body = api.post(f"/api/fixes/{fix_id}/rollback").json()
    assert body["ok"] is False and body["fix"]["rollback_container"] is None


def test_discard_removes_the_kept_copy(api):
    fix_id = updated_fix(api)
    body = api.post(f"/api/fixes/{fix_id}/discard-rollback").json()
    assert body["ok"] is True and body["message"] == "Discarded the kept copy."
    assert api.actions.calls == [("discard", KEPT, 30, None)]
    fix = body["fix"]
    assert fix["rollback_container"] is None and fix["verification"] == "pending"
    assert [s["tool"] for s in fix["steps"]] == ["discard_rollback"]
    r = api.post(f"/api/fixes/{fix_id}/discard-rollback")
    assert r.status_code == 409 and r.json()["detail"] == NO_ROLLBACK


def _no_copy(api, fix_id):
    store.set_rollback_container(api.conn, fix_id, None)


def _docker_kind(api, fix_id):
    api.conn.execute("UPDATE fixes SET kind = 'docker' WHERE id = ?", (fix_id,))
    api.conn.commit()


def _busy(api, fix_id):
    api.executor.live = True


def _live(api, fix_id):
    api.conn.execute("UPDATE fixes SET status = 'running' WHERE id = ?", (fix_id,))
    api.conn.commit()


@pytest.mark.parametrize(
    "change,message",
    [(_no_copy, NO_ROLLBACK), (_docker_kind, NO_ROLLBACK), (_busy, RUNNING), (_live, RUNNING)],
)
@pytest.mark.parametrize("suffix", ["rollback", "discard-rollback"])
def test_rollback_and_discard_refuse(api, change, message, suffix):
    fix_id = updated_fix(api)
    change(api, fix_id)
    r = api.post(f"/api/fixes/{fix_id}/{suffix}")
    assert r.status_code == 409 and r.json()["detail"] == message
    assert api.actions.calls == []
    assert store.get(api.conn, fix_id)["steps"] == []


def test_a_fix_that_never_updated_has_nothing_to_roll_back(api):
    fix_id = add_fix(api)
    fix = payload(api, fix_id)
    assert fix["can_rollback"] is False and fix["can_discard_rollback"] is False
    assert fix["rollback_container"] is None and fix["verification"] == "not_applicable"
    r = api.post(f"/api/fixes/{fix_id}/rollback")
    assert r.status_code == 409 and r.json()["detail"] == NO_ROLLBACK


def test_one_rollback_at_a_time(api):
    fix_id = updated_fix(api)
    with api.executor.lock:  # another rollback, or a fix's action, holds the action lock
        r = api.post(f"/api/fixes/{fix_id}/rollback")
    assert r.status_code == 409 and r.json()["detail"] == RUNNING
    assert api.actions.calls == []
    assert api.post(f"/api/fixes/{fix_id}/rollback").json()["ok"] is True


def test_approve_during_a_rollback_is_refused(api):
    fix_id = updated_fix(api)
    other = add_fix(api, target_name="db", target_id="c2", key="k2")
    seen = {}

    def rollback_then_approve(*args, **kwargs):
        seen["busy"] = api.executor.busy()
        seen["approve"] = api.post(f"/api/fixes/{other}/approve")
        return Outcome("Rolled back.")

    api.actions.rollback = rollback_then_approve
    assert api.post(f"/api/fixes/{fix_id}/rollback").json()["ok"] is True
    assert seen["busy"] is True
    r = seen["approve"]
    assert r.status_code == 409 and r.json()["detail"] == RUNNING
    assert api.executor.started == [] and status(api, other) == "proposed"


def test_a_kept_copy_from_an_interrupted_update_can_be_rolled_back(api):
    # Recorded just before the rename; Vegapunk restarted before the update could say more.
    fix_id = updated_fix(api)
    store.set_rollback_container(api.conn, fix_id, KEPT, None, POLICY)
    fix = payload(api, fix_id)
    assert fix["can_rollback"] is True
    body = api.post(f"/api/fixes/{fix_id}/rollback").json()
    assert body["ok"] is True
    assert api.actions.calls == [("rollback", "web", KEPT, None, 30, None, POLICY)]


# ---- the agent's permission level
OBSERVE = "Agent permission level is Observe only."
ALWAYS = "Stopping, updating and cleaning up always ask, at every agent permission level."


def fix_json(api, fix_id):
    return api.get(f"/api/findings/{store.get(api.conn, fix_id)['finding_id']}").json()["fix"]


def set_level(api, level):
    r = api.put("/api/settings/agent", json={"permission_level": level})
    assert r.status_code == 200 and r.json() == {"permission_level": level}


def test_the_level_setting(api):
    got = api.get("/api/settings/agent").json()
    assert got["permission_level"] == "ask_first"
    assert got["host_identity"] is None and isinstance(got["host_reason"], str)
    set_level(api, "auto_fix")
    assert api.get("/api/settings/agent").json()["permission_level"] == "auto_fix"
    r = api.put("/api/settings/agent", json={"permission_level": "anything"})
    assert r.status_code == 422


def test_the_level_setting_needs_sign_in(client):
    assert client.get("/api/settings/agent").status_code == 401
    assert (
        client.put("/api/settings/agent", json={"permission_level": "ask_first"}).status_code == 401
    )


def test_observe_only_refuses_approval(api):
    fix_id = add_fix(api)
    set_level(api, "observe_only")
    fix = fix_json(api, fix_id)
    assert fix["can_approve"] is False and fix["cannot_approve"] == OBSERVE
    r = api.post(f"/api/fixes/{fix_id}/approve")
    assert r.status_code == 409 and r.json()["detail"] == OBSERVE
    assert api.executor.started == [] and status(api, fix_id) == "proposed"


def test_the_approval_reason_names_the_level_or_says_it_always_asks(api):
    restart = add_fix(api)
    assert fix_json(api, restart)["approval_reason"] == "Agent permission level is Ask first."
    set_level(api, "auto_fix")
    assert fix_json(api, restart)["approval_reason"] == "Agent permission level is Auto-fix."
    finding = add_finding(api, subject="db", key="k2")
    stop = store.propose(
        api.conn,
        finding,
        FixDraft("container", "Stop db.", "Stop `db` until its disk is replaced."),
        target_id="c2",
        target_name="db",
        now=T,
    )
    assert fix_json(api, stop)["approval_reason"] == ALWAYS


def run_auto(api, fix_id):
    return asyncio.run(auto_approve(api.app, fix_id))


def test_auto_fix_approves_and_starts_a_restart(api):
    fix_id = add_fix(api)
    set_level(api, "auto_fix")
    assert run_auto(api, fix_id) is True
    assert api.executor.started == [fix_id]
    fix = store.get(api.conn, fix_id)
    assert fix["status"] == "approved" and fix["approved_by"] == "auto-fix"


def test_auto_fix_waits_for_a_probe_that_took_the_lock_before_start(api):
    fix_id = add_fix(api)
    set_level(api, "auto_fix")
    api.executor.race_once_probe = True
    assert run_auto(api, fix_id) is True
    assert api.executor.started == [fix_id]
    assert store.get(api.conn, fix_id)["status"] == "approved"


@pytest.mark.parametrize("level", ["observe_only", "ask_first"])
def test_other_levels_leave_it_for_you(api, level):
    fix_id = add_fix(api)
    set_level(api, level)
    assert run_auto(api, fix_id) is False
    assert api.executor.started == [] and status(api, fix_id) == "proposed"


def test_auto_fix_never_approves_a_stop_an_update_or_a_docker_fix(api):
    set_level(api, "auto_fix")
    finding = add_finding(api, subject="web", key="k1")
    for _i, (kind, prompt) in enumerate(
        [
            ("container", "Stop `web`."),
            ("container", "Update `web` to the newest image, then restart it."),
            ("docker", "Restart Docker's clean-up of the build cache."),
        ]
    ):
        fix_id = store.propose(
            api.conn,
            finding,
            FixDraft(kind, "s", prompt),
            target_id=None if kind == "docker" else "c1",
            target_name="Docker" if kind == "docker" else "web",
            now=T,
        )
        assert run_auto(api, fix_id) is False
        store.decide(api.conn, fix_id, "rejected", T)
    assert api.executor.started == []


def test_auto_fix_leaves_a_fix_it_could_not_approve_by_hand(api):
    fix_id = add_fix(api)
    set_level(api, "auto_fix")
    api.executor.live = True  # another fix is running
    assert run_auto(api, fix_id) is False
    assert status(api, fix_id) == "proposed"


def test_an_auto_fix_that_cannot_start_is_failed(api):
    fix_id = add_fix(api)
    set_level(api, "auto_fix")
    api.executor.race = True
    assert run_auto(api, fix_id) is False
    assert status(api, fix_id) == "failed"


def test_auto_approve_of_a_missing_fix_does_nothing(api):
    set_level(api, "auto_fix")
    assert run_auto(api, 999) is False


def test_a_proposed_fix_carries_repeats_and_a_decided_one_does_not(api):
    fix_id = add_fix(api)
    finding_id = store.get(api.conn, fix_id)["finding_id"]
    assert api.get(f"/api/findings/{finding_id}").json()["fix"]["repeats"] is None
    store.decide(api.conn, fix_id, "approved", T)
    store.start(api.conn, fix_id, T)
    store.add_step(
        api.conn,
        fix_id,
        tool="container_action",
        input='{"action":"restart"}',
        output="x",
        ok=False,
        now=T,
    )
    store.finish(api.conn, fix_id, "failed", "no", T)
    again = store.propose(
        api.conn,
        finding_id,
        FixDraft("container", "Check web.", "Look at `web`."),
        target_id="c1",
        target_name="web",
        now=T,
    )
    detail = lambda: api.get(f"/api/findings/{finding_id}").json()["fix"]  # noqa: E731
    assert detail()["id"] == again and detail()["repeats"] is None
    api.put(f"/api/fixes/{again}", json={"prompt": "Restart `web`."})  # follows edits
    body = detail()
    assert body["repeats"] == {"fix_id": fix_id, "outcome": "failed", "at": "2026-12-01T09:00:00Z"}
    assert body["can_approve"] is True  # approval is never blocked by it
    store.decide(api.conn, again, "rejected", T)
    assert detail()["repeats"] is None  # only a proposed fix carries it


BAD_REASONS = ["x" * 201, "two\nlines", "bell\x07", "tab\there"]


def test_reject_with_no_body_stores_no_reason(api):
    fix_id = add_fix(api)
    assert api.post(f"/api/fixes/{fix_id}/reject").status_code == 204
    assert store.get(api.conn, fix_id)["reject_reason"] is None


def test_reject_stores_and_returns_the_reason(api):
    fix_id = add_fix(api)
    finding_id = store.get(api.conn, fix_id)["finding_id"]
    r = api.post(f"/api/fixes/{fix_id}/reject", json={"reason": "  nightly backup job "})
    assert r.status_code == 204
    assert store.get(api.conn, fix_id)["reject_reason"] == "nightly backup job"
    assert (
        api.get(f"/api/findings/{finding_id}").json()["fix"]["reject_reason"]
        == "nightly backup job"
    )


@pytest.mark.parametrize("reason", [None, "", "   "])
def test_an_empty_reason_is_no_reason(api, reason):
    fix_id = add_fix(api)
    assert api.post(f"/api/fixes/{fix_id}/reject", json={"reason": reason}).status_code == 204
    assert store.get(api.conn, fix_id)["reject_reason"] is None


@pytest.mark.parametrize("reason", BAD_REASONS)
def test_a_long_or_multiline_reason_is_refused(api, reason):
    fix_id = add_fix(api)
    r = api.post(f"/api/fixes/{fix_id}/reject", json={"reason": reason})
    assert r.status_code == 422
    assert status(api, fix_id) == "proposed"  # nothing was decided


def test_a_fix_closed_by_its_finding_keeps_its_closing_report_and_no_reason(api):
    fix_id = add_fix(api)
    finding_id = store.get(api.conn, fix_id)["finding_id"]
    assert (
        api.post(f"/api/findings/{finding_id}/review", json={"reason": "fine"}).status_code == 204
    )
    fix = store.get(api.conn, fix_id)
    assert fix["report"] == "Closed: the finding was reviewed." and fix["reject_reason"] is None
