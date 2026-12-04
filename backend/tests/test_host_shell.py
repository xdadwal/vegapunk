"""HostShell against a fake Docker client: no real container is ever started."""

import inspect
import re
import threading
import time

import pytest

from vegapunk.host import shell as shell_module
from vegapunk.host.actions import is_helper
from vegapunk.host.shell import (
    PROBE_SCRIPT,
    TOOL_NAMES,
    CommandRefused,
    HostShell,
    HostTools,
    check_command,
    parse_probe,
)

UID, GID = 501, 20
HELPER = "vegapunk-host-command-cccccccccccc"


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
        if self.client.on_start:
            self.client.on_start(self)
        if self.killed:
            raise APIError(409)
        self.started = True

    def wait(self, timeout=None, condition=None):
        if not self.release.wait(timeout):
            raise TimeoutError("read timeout")
        return {"StatusCode": 137 if self.killed else self.exit_code}

    def logs(self, stdout=True, stderr=True, stream=False, follow=None, **kw):
        self.client.log_calls.append(
            {"stdout": stdout, "stderr": stderr, "stream": stream, "follow": follow}
        )
        if not stream:
            return self.output

        def chunks():
            for i in range(0, len(self.output), 1000):
                self.client.chunks_read += 1
                yield self.output[i : i + 1000]

        return chunks()

    def kill(self):
        self.killed = True
        self.release.set()

    def remove(self, force=False, v=False, **kw):
        self.removed = True
        self.client.removed.append((self.name, force))
        self.client.remove_kwargs.append({"force": force, "v": v})


class FakeContainers:
    def __init__(self, client):
        self.client = client
        self.listed: list[FakeContainer] = []

    def create(self, image, command, **kwargs):
        if self.client.on_create:
            self.client.on_create()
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

    def get(self, container_id):
        if container_id != "own123":
            raise APIError(404)
        return type("Own", (), {"name": "vegapunk"})()


class FakeClient:
    def __init__(self, exit_code=0, output=b"", block=False, create_error=None):
        self.exit_code, self.output, self.block = exit_code, output, block
        self.create_error = create_error
        self.created: list[FakeContainer] = []
        self.removed: list = []
        self.remove_kwargs: list = []
        self.chunks_read = 0
        self.on_create = None
        self.on_start = None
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
    assert public == {"run", "kill", "available", "remove_leftovers", "clear_stop", "probe"}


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
    assert client.log_calls == [{"stdout": True, "stderr": True, "stream": True, "follow": False}]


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
    assert shell.available() == line  # root refused too: not root-only mode
    user, root = (c.kwargs["command"] for c in client.created)
    assert "--root" not in user and root[-3:] == ["--root", "--", "true"]  # the fixed probe
    result = shell.run("x", 10)
    assert result.exit_code == 125 and line in result.output
    assert "--root" not in client.created[-1].kwargs["command"]  # never retried as root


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


def test_every_removal_also_removes_the_volume():
    # normal
    shell, client = make()
    shell.run("x", 10)
    assert client.remove_kwargs == [{"force": True, "v": True}]
    # timeout
    shell, client = make(FakeClient(block=True))
    shell.run("x", 0.2)
    assert client.remove_kwargs == [{"force": True, "v": True}]
    # kill
    shell, client = make(FakeClient(block=True))
    t = threading.Thread(target=lambda: shell.run("x", 30))
    t.start()
    while not client.created or not client.created[0].started:
        time.sleep(0.01)
    shell.kill()
    t.join(5)
    assert client.remove_kwargs == [{"force": True, "v": True}]
    # start failure
    shell, client = make()
    client.on_start = lambda c: (_ for _ in ()).throw(OSError("no"))
    shell.run("x", 10)
    assert client.remove_kwargs == [{"force": True, "v": True}]
    # leftovers
    client = FakeClient()
    client.containers.listed = [FakeContainer(client, {}, 0, b"", False, name=HELPER)]
    make(client)[0].remove_leftovers()
    assert client.remove_kwargs == [{"force": True, "v": True}]


def test_kill_during_create_is_not_lost():
    client = FakeClient()
    shell, _ = make(client)
    client.on_create = shell.kill  # the Stop arrives while Docker is creating
    result = shell.run("x", 10)
    assert result.stopped and result.exit_code is None
    (c,) = client.created
    assert not c.started and c.removed


def test_kill_between_create_and_start_means_the_command_never_runs():
    client = FakeClient()
    shell, _ = make(client)
    client.on_start = lambda c: shell.kill()
    result = shell.run("x", 10)
    assert result.stopped and result.exit_code is None
    assert not client.created[0].started and client.created[0].removed


def test_a_stop_before_run_starts_is_not_lost():
    shell, client = make()
    shell.kill()
    result = shell.run("x", 10)
    assert result.stopped and result.exit_code is None
    assert not client.created


def test_clear_stop_lets_the_next_fix_run():
    shell, client = make()
    shell.kill()
    shell.clear_stop()
    assert shell.run("x", 10).exit_code == 0 and len(client.created) == 1


def test_available_ignores_an_old_stop():
    shell, client = make()
    shell.kill()
    assert shell.available() is None
    assert len(client.created) == 1
    shell.kill()  # and a kill never touches the probe's helper
    assert not client.created[0].killed


def test_output_is_read_as_a_stream_and_bounded():
    data = b"".join(b"%07d\n" % i for i in range(100_000))  # 800 KB
    client = FakeClient(output=data)
    shell, _ = make(client)
    out = shell.run("x", 10).output
    assert out.encode() == data[-shell_module.MAX_OUTPUT_BYTES :]
    assert client.chunks_read == 800
    assert client.log_calls[0]["stream"] is True


def test_the_helper_log_is_capped():
    shell, client = make()
    shell.run("x", 10)
    cfg = client.created[0].kwargs["log_config"]
    assert cfg["Type"] == "json-file" and cfg["Config"] == {"max-size": "1m", "max-file": "1"}


def test_the_app_sweeps_leftovers_before_the_probe(settings):
    from fastapi.testclient import TestClient

    from vegapunk.app import create_app

    order: list[str] = []

    class Shell:
        def remove_leftovers(self):
            time.sleep(0.3)
            order.append("swept")
            return 0

        def available(self):
            order.append("probe")
            return None

        def kill(self):
            pass

    with TestClient(create_app(settings, make_shell=lambda s: Shell())):
        pass
    assert order[:2] == ["swept", "probe"]


PROBE_OUT = (
    "os=Ubuntu 24.04.1 LTS\nuser=alice\nbusybox=0\n"
    "have= docker systemctl apt perl evil-tool curl\nrootless=1\n"
)


@pytest.mark.parametrize(
    ("line", "home"),
    [
        ("home=/home/alice\n", "/home/alice"),
        ("home=relative/dir\n", ""),
        ("home=/home/a\x01b\n", ""),
        ("home=/home/with space\n", ""),
        ("", ""),
    ],
)
def test_probe_home_is_an_absolute_printable_path_or_empty(line, home):
    tools = parse_probe(PROBE_OUT + line)
    assert tools is not None and tools.home == home


def test_probe_parses_only_names_in_the_list():
    tools = parse_probe(PROBE_OUT)
    assert tools == HostTools(
        os="Ubuntu 24.04.1 LTS",
        busybox=False,
        user="alice",
        available=("docker", "systemctl", "apt", "perl", "curl"),
        missing=tuple(
            t for t in TOOL_NAMES if t not in ("docker", "systemctl", "apt", "perl", "curl")
        ),
        rootless_docker=True,
    )
    assert "evil-tool" not in tools.available + tools.missing


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "hello",
        "os=x\nuser=a\nbusybox=0\nhave=\n",  # rootless missing
        "os=x\nuser=a b\nbusybox=0\nhave=\nrootless=0\n",  # not a user name
        "os=x\nuser=a\nbusybox=2\nhave=\nrootless=0\n",
        "os=x\x07\nuser=a\nbusybox=0\nhave=\nrootless=0\n",
    ],
)
def test_probe_output_that_does_not_parse_is_unknown(bad):
    assert parse_probe(bad) is None


def test_probe_runs_one_fixed_script_as_the_user_and_ignores_stop():
    shell, client = make(FakeClient(output=PROBE_OUT.encode()))
    shell.kill()  # a Stop held for the next fix does not stop a probe
    tools = shell.probe()
    assert tools.user == "alice" and tools.rootless_docker
    (c,) = client.created
    argv = c.kwargs["command"]
    assert "--root" not in argv and argv[-1] == PROBE_SCRIPT and "--cwd" not in argv
    assert c.removed
    assert shell._running is None


def test_probe_script_names_exactly_the_listed_tools():
    for name in TOOL_NAMES:
        assert f" {name}" in PROBE_SCRIPT
    assert len(TOOL_NAMES) == 19


def test_probe_that_cannot_run_raises_and_unparseable_is_none():
    shell, _ = make(FakeClient(exit_code=1))
    with pytest.raises(RuntimeError):
        shell.probe()
    shell, _ = make(FakeClient(output=b"garbage"))
    assert shell.probe() is None
    shell, _ = make(uid=10001)
    with pytest.raises(RuntimeError):
        shell.probe()


def test_helpers_are_labelled_with_their_owner_and_only_its_own_are_swept(caplog):
    client = FakeClient()
    shell = HostShell(
        lambda: client, lambda: "sha256:abc", uid=UID, gid=GID, own_id=lambda: "own123"
    )
    shell.run("echo hi", 10)
    assert client.created[0].kwargs["labels"]["vegapunk.owner"] == "vegapunk"
    mine = FakeContainer(client, {}, 0, b"", False, name="vegapunk-host-command-aaaaaaaaaaaa")
    other = FakeContainer(client, {}, 0, b"", False, name="someone-else")
    client.containers.listed = [mine, other]
    client.list_calls.clear()
    assert shell.remove_leftovers() == 1
    assert client.list_calls == [
        {
            "all": True,
            "filters": {"label": ["vegapunk.role=host-command", "vegapunk.owner=vegapunk"]},
        }
    ]
    assert mine.removed and not other.removed


def test_without_its_own_container_the_sweep_falls_back_to_name_and_role(caplog):
    client = FakeClient()
    shell = HostShell(lambda: client, lambda: "sha256:abc", uid=UID, gid=GID, own_id=lambda: None)
    other = FakeContainer(client, {}, 0, b"", False, name="not-a-helper")
    mine = FakeContainer(client, {}, 0, b"", False, name="vegapunk-host-command-bbbbbbbbbbbb")
    client.containers.listed = [other, mine]
    with caplog.at_level("WARNING"):
        assert shell.remove_leftovers() == 1
        shell.remove_leftovers()
    assert not other.removed
    assert sum("own container" in r.getMessage() for r in caplog.records) == 1
