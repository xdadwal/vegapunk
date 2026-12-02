from pathlib import Path

import docker.errors
import pytest

from vegapunk.host.actions import CLIENT_MARGIN, ContainerActions, Outcome
from vegapunk.host.docker import DockerError


class FakeContainer:
    def __init__(self, calls, cid, missing=False):
        self.id, self._calls, self._missing = cid, calls, missing

    def _do(self, name, **kwargs):
        self._calls.append((name, kwargs))
        if self._missing:
            raise docker.errors.NotFound("gone")

    def start(self, **kwargs):
        self._do("start", **kwargs)

    def stop(self, **kwargs):
        self._do("stop", **kwargs)

    def restart(self, **kwargs):
        self._do("restart", **kwargs)


class FakeContainers:
    def __init__(self, calls, missing=False, error=None):
        self._calls, self._missing, self._error = calls, missing, error

    def get(self, ref):
        self._calls.append(("get", ref))
        if self._error:
            raise self._error
        if self._missing:
            raise docker.errors.NotFound("gone")
        return FakeContainer(self._calls, "abc123" + "f" * 58)


class FakeClient:
    def __init__(self, missing=False, error=None):
        self.calls = []
        self.containers = FakeContainers(self.calls, missing, error)


def test_public_methods_are_pinned():
    assert {n for n in dir(ContainerActions) if not n.startswith("_")} == {
        "run",
        "own_id",
        "rollback",
        "discard_rollback",
        "docker_cleanup",
    }


@pytest.mark.parametrize(
    "action,call,text",
    [
        ("restart", ("restart", {"timeout": 30}), "Restarted."),
        ("stop", ("stop", {"timeout": 30}), "Stopped."),
        ("start", ("start", {}), "Started."),
    ],
)
def test_each_action_calls_docker(action, call, text):
    client = FakeClient()
    out = ContainerActions("u", client).run("abc", action, stop_timeout=30)
    assert out == text and isinstance(out, Outcome) and out.ok
    assert client.calls == [("get", "abc"), call]


def test_unknown_action_is_refused():
    client = FakeClient()
    with pytest.raises(ValueError):
        ContainerActions("u", client).run("abc", "kill", stop_timeout=30)
    assert client.calls == []


def test_gone_container():
    assert ContainerActions("u", FakeClient(missing=True)).run("abc", "start", stop_timeout=30) == (
        "The container is gone."
    )


def test_docker_failure_is_wrapped():
    client = FakeClient(error=ConnectionError("boom"))
    with pytest.raises(DockerError, match="Can't reach Docker at u"):
        ContainerActions("u", client).run("abc", "start", stop_timeout=30)


def test_own_id(monkeypatch, tmp_path):
    monkeypatch.setattr("socket.gethostname", lambda: "abc123")
    client = FakeClient()
    assert ContainerActions("u", client, tmp_path).own_id() == "abc123" + "f" * 58
    assert client.calls == [("get", "abc123")]
    assert ContainerActions("u", FakeClient(missing=True), tmp_path).own_id() is None
    assert ContainerActions("u", FakeClient(error=RuntimeError("x")), tmp_path).own_id() is None


OWN = "0123456789abcdef" * 4
OTHER = "fedcba9876543210" * 4
MOUNTINFO = (
    "612 520 0:52 / / rw,relatime master:1 - overlay overlay rw,lowerdir=/x\n"
    f"630 612 254:1 /docker/containers/{OWN}/resolv.conf /etc/resolv.conf rw - ext4 /dev/vda1 rw\n"
    f"631 612 254:1 /docker/containers/{OWN}/hostname /etc/hostname rw - ext4 /dev/vda1 rw\n"
    f"632 612 254:1 /docker/volumes/{OTHER}/_data /data rw - ext4 /dev/vda1 rw\n"
)


def test_own_id_falls_back_to_the_mount_table(tmp_path):
    (tmp_path / "mountinfo").write_text(MOUNTINFO)
    (tmp_path / "cgroup").write_text(f"0::/docker/{OTHER}\n")
    actions = ContainerActions("u", FakeClient(missing=True), tmp_path)
    assert actions.own_id() == OWN


def test_own_id_falls_back_to_the_cgroup(tmp_path):
    (tmp_path / "mountinfo").write_text("612 520 0:52 / / rw - overlay overlay rw\n")
    (tmp_path / "cgroup").write_text(
        f"12:memory:/docker/{OWN}\n0::/system.slice/docker-{OWN}.scope\n"
    )
    actions = ContainerActions("u", FakeClient(error=RuntimeError("down")), tmp_path)
    assert actions.own_id() == OWN


def test_own_id_ignores_ids_that_are_not_64_hex(tmp_path):
    (tmp_path / "mountinfo").write_text(f"1 2 0:1 /docker/containers/{OWN}0/hostname /x rw\n")
    (tmp_path / "cgroup").write_text(f"0::/docker/{OWN[:63]}\n0::/docker/{OWN}a\n")
    assert ContainerActions("u", FakeClient(missing=True), tmp_path).own_id() is None


def test_own_id_never_raises_on_unreadable_proc(tmp_path):
    (tmp_path / "mountinfo").mkdir()  # reading a directory fails
    assert ContainerActions("u", FakeClient(missing=True), tmp_path / "nowhere").own_id() is None
    assert ContainerActions("u", FakeClient(missing=True), tmp_path).own_id() is None


def test_client_timeout_outlasts_the_stop_timeout_and_follows_it(monkeypatch):
    built = []

    def fake(**kwargs):
        built.append(kwargs)
        return FakeClient()

    monkeypatch.setattr("docker.DockerClient", fake)
    actions = ContainerActions("unix://x")
    actions.run("abc", "start", stop_timeout=30)
    actions.run("abc", "stop", stop_timeout=30)  # same timeout: the client is kept
    actions.run("abc", "restart", stop_timeout=5)  # a new timeout: a new client
    assert built == [
        {"base_url": "unix://x", "timeout": 30 + CLIENT_MARGIN},
        {"base_url": "unix://x", "timeout": 5 + CLIENT_MARGIN},
    ]


def test_the_stop_timeout_reaches_docker():
    client = FakeClient()
    ContainerActions("u", client).run("abc", "restart", stop_timeout=7)
    assert ("restart", {"timeout": 7}) in client.calls


def test_a_client_that_was_given_is_kept_whatever_the_timeout():
    client = FakeClient()
    actions = ContainerActions("u", client)
    actions.run("abc", "start", stop_timeout=30)
    actions.run("abc", "start", stop_timeout=5)
    assert actions._docker() is client


def test_a_client_built_before_any_fix_waits_as_long_as_a_default_stop(monkeypatch):
    built = []

    def fake(**kwargs):
        built.append(kwargs)
        return FakeClient(missing=True)

    monkeypatch.setattr("docker.DockerClient", fake)
    ContainerActions("unix://x", proc_self=Path("/nowhere")).own_id()
    assert built == [{"base_url": "unix://x", "timeout": 30 + CLIENT_MARGIN}]


def test_a_client_another_call_uses_is_never_closed(monkeypatch):
    # A fix and a rollback may run at once with different read timeouts: neither may close
    # the client under the other.
    clients = []

    class Closing(FakeClient):
        closed = False

        def __init__(self):
            super().__init__()
            self.api = self

        def prune_builds(self):
            return {"SpaceReclaimed": 0}

        def close(self):
            self.closed = True

    def fake(**kwargs):
        clients.append(Closing())
        return clients[-1]

    monkeypatch.setattr("docker.DockerClient", fake)
    actions = ContainerActions("unix://x")
    actions.run("abc", "start", stop_timeout=30)
    first = actions._docker(30 + CLIENT_MARGIN)
    actions.run("abc", "start", stop_timeout=5)
    actions.docker_cleanup("build_cache", timeout=900)
    assert [c.closed for c in clients] == [False, False, False]
    assert actions._docker(30 + CLIENT_MARGIN) is first  # each timeout keeps its own client
    actions.run("abc", "start", stop_timeout=30)
    assert len(clients) == 3
