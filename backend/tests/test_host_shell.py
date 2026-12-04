"""HostShell against a fake Docker client: no real container is ever started."""

import inspect
import re
import threading
import time

import pytest

from vegapunk.host import shell as shell_module
from vegapunk.host.actions import is_helper
from vegapunk.host.shell import CommandRefused, HostShell, check_command

UID, GID = 501, 20


class APIError(Exception):
    def __init__(self, status):
        super().__init__(f"api error {status}")
        self.status_code = status


class FakeContainer:
    def __init__(self, client, kwargs, exit_code, output, block, name=None):
        self.client, self.kwargs = client, kwargs
        self.exit_code, self.output = exit_code, output
        self.name = name or kwargs.get("name")
        self.release = threading.Event()
        if not block:
            self.release.set()
        self.killed = False
        self.removed = False
        self.started = False

    def start(self):
        self.started = True

    def wait(self, timeout=None, condition=None):
        if not self.release.wait(timeout):
            raise TimeoutError("read timeout")
        return {"StatusCode": 137 if self.killed else self.exit_code}

    def logs(self, stdout=True, stderr=True, **kw):
        self.client.log_calls.append({"stdout": stdout, "stderr": stderr})
        return self.output

    def kill(self):
        self.killed = True
        self.release.set()

    def remove(self, force=False, **kw):
        self.removed = True
        self.client.removed.append((self.name, force))


class FakeContainers:
    def __init__(self, client):
        self.client = client
        self.listed: list[FakeContainer] = []

    def create(self, image, command, **kwargs):
        if self.client.create_error:
            raise self.client.create_error
        kwargs = {"image": image, "command": command, **kwargs}
        c = FakeContainer(
            self.client, kwargs, self.client.exit_code, self.client.output, self.client.block
        )
        self.client.created.append(c)
        return c

    def list(self, all=False, filters=None):
        self.client.list_calls.append({"all": all, "filters": filters})
        return list(self.listed)


class FakeClient:
    def __init__(self, exit_code=0, output=b"", block=False, create_error=None):
        self.exit_code, self.output, self.block = exit_code, output, block
        self.create_error = create_error
        self.created: list[FakeContainer] = []
        self.removed: list = []
        self.log_calls: list = []
        self.list_calls: list = []
        self.containers = FakeContainers(self)


def make(client=None, image="sha256:abc123", uid=UID, gid=GID):
    client = client or FakeClient()
    shell = HostShell(lambda: client, lambda: image, uid=uid, gid=gid)
    return shell, client


def test_public_methods_are_pinned():
    public = {
        n for n, _ in inspect.getmembers(HostShell, inspect.isfunction) if not n.startswith("_")
    }
    assert public == {"run", "kill", "available", "remove_leftovers"}


def test_helper_config_is_fixed():
    shell, client = make()
    shell.run("echo hi", 10)
    (c,) = client.created
    kw = c.kwargs
    assert kw["image"] == "sha256:abc123"
    assert kw["privileged"] is True and kw["pid_mode"] == "host"
    assert kw["network_mode"] == "none" and kw["userns_mode"] == "host"
    assert kw["user"] == "0"
    assert re.fullmatch(r"vegapunk-host-command-[0-9a-f]{12}", kw["name"])
    assert kw["labels"]["vegapunk.role"] == "host-command" and "vegapunk.fix" in kw["labels"]
    assert not kw.get("volumes") and not kw.get("environment")
    assert not kw.get("stdin_open") and not kw.get("tty")
    assert kw["command"] == [
        "python",
        "-m",
        "vegapunk.host.enter",
        "--uid",
        "501",
        "--gid",
        "20",
        "--",
        "echo hi",
    ]


def test_root_and_cwd_flags():
    shell, client = make()
    shell.run("id", 10, as_root=True, cwd="/srv/app")
    cmd = client.created[0].kwargs["command"]
    assert cmd[-1] == "id" and cmd[-2] == "--"
    assert "--root" in cmd and cmd[cmd.index("--cwd") + 1] == "/srv/app"


def test_output_and_exit_code():
    shell, client = make(FakeClient(exit_code=3, output=b"hello\noops\n"))
    result = shell.run("x", 10)
    assert result.exit_code == 3 and result.output == "hello\noops\n"
    assert not result.timed_out and not result.stopped
    assert client.log_calls == [{"stdout": True, "stderr": True}]


def test_helper_is_always_removed():
    shell, client = make()
    shell.run("x", 10)
    assert client.removed == [(client.created[0].name, True)]


def test_long_output_keeps_the_newest_part(monkeypatch):
    monkeypatch.setattr(shell_module, "MAX_OUTPUT_BYTES", 1000)
    data = b"".join(b"line%d\n" % i for i in range(400))
    shell, _ = make(FakeClient(output=data))
    out = shell.run("x", 10).output
    assert "line399" in out and "line0\n" not in out and len(out.encode()) <= 1000


def test_a_timeout_kills_and_removes_the_helper():
    shell, client = make(FakeClient(block=True))
    started = time.monotonic()
    result = shell.run("sleep 99", 0.3)
    assert result.timed_out and result.exit_code is None and not result.stopped
    assert time.monotonic() - started < 5
    c = client.created[0]
    assert c.killed and c.removed and client.removed == [(c.name, True)]


def test_kill_stops_a_running_command():
    shell, client = make(FakeClient(block=True))
    out = []
    t = threading.Thread(target=lambda: out.append(shell.run("sleep 99", 30)))
    t.start()
    while not client.created or not client.created[0].started:
        time.sleep(0.01)
    shell.kill()
    t.join(5)
    assert out[0].stopped and out[0].exit_code is None and not out[0].timed_out
    assert client.created[0].removed


def test_kill_with_nothing_running_is_harmless():
    shell, _ = make()
    shell.kill()


def test_unknown_uid_is_not_available_and_never_retried_as_root():
    line = "uid 501 doesn't exist on the host"
    shell, client = make(FakeClient(exit_code=125, output=line.encode() + b"\n"))
    assert shell.available() == line
    assert len(client.created) == 1 and "--root" not in client.created[0].kwargs["command"]
    result = shell.run("x", 10)
    assert result.exit_code == 125 and line in result.output
    assert all("--root" not in c.kwargs["command"] for c in client.created)


def test_available_runs_true_as_the_user():
    shell, client = make()
    assert shell.available() is None
    cmd = client.created[0].kwargs["command"]
    assert cmd[-1] == "true" and "--root" not in cmd
    assert client.removed


def test_privileged_refused_by_the_proxy(monkeypatch):
    monkeypatch.setattr(shell_module, "APIError", APIError)
    shell, _ = make(FakeClient(create_error=APIError(403)))
    reason = shell.available()
    assert reason and "socket proxy" in reason


def test_no_image_and_no_identity(monkeypatch):
    shell, client = make(image=None)
    assert shell.available() == shell_module.NO_IMAGE
    assert not client.created
    shell, client = make(uid=10001)
    assert shell.available() == shell_module.NO_IDENTITY
    assert not client.created
    assert "VEGAPUNK_UID" in shell_module.NO_IDENTITY


def test_run_without_an_image_reports_the_reason():
    shell, _ = make(image=None)
    result = shell.run("x", 10)
    assert result.exit_code is None and shell_module.NO_IMAGE in result.output


def test_docker_failure_is_a_reason_not_a_crash():
    shell, _ = make(FakeClient(create_error=OSError("boom")))
    assert shell.available()


def test_remove_leftovers():
    client = FakeClient()
    a = FakeContainer(client, {}, 0, b"", False, name="vegapunk-host-command-aaaaaaaaaaaa")
    b = FakeContainer(client, {}, 0, b"", False, name="vegapunk-host-command-bbbbbbbbbbbb")
    client.containers.listed = [a, b]
    shell, _ = make(client)
    assert shell.remove_leftovers() == 2
    assert client.list_calls == [{"all": True, "filters": {"label": "vegapunk.role=host-command"}}]
    assert a.removed and b.removed


def test_is_helper():
    assert is_helper("vegapunk-host-command-0123456789ab")
    assert not is_helper("vegapunk-host-command-xyz")
    assert not is_helper("vegapunk")
    assert not is_helper("web.vegapunk-rollback-1")


def test_check_command():
    assert check_command("ls") == "ls"
    with pytest.raises(CommandRefused):
        check_command("")


def test_the_app_removes_leftover_helpers_at_startup(settings):
    from fastapi.testclient import TestClient

    from vegapunk.app import create_app

    called = threading.Event()
    where: list = []

    class Shell:
        def remove_leftovers(self):
            where.append(threading.current_thread() is threading.main_thread())
            called.set()
            return 0

        def available(self):
            return None

        def kill(self):
            pass

    with TestClient(create_app(settings, make_shell=lambda s: Shell())):
        assert called.wait(5)
    assert where == [False]  # a thread, not the event loop's
