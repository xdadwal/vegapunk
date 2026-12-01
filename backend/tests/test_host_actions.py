import docker.errors
import pytest

from vegapunk.host.actions import CLIENT_TIMEOUT, TIMEOUT, ContainerActions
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
    assert {n for n in dir(ContainerActions) if not n.startswith("_")} == {"run", "own_id"}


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
    assert ContainerActions("u", client).run("abc", action) == text
    assert client.calls == [("get", "abc"), call]


def test_unknown_action_is_refused():
    client = FakeClient()
    with pytest.raises(ValueError):
        ContainerActions("u", client).run("abc", "kill")
    assert client.calls == []


def test_gone_container():
    assert ContainerActions("u", FakeClient(missing=True)).run("abc", "start") == (
        "The container is gone."
    )


def test_docker_failure_is_wrapped():
    client = FakeClient(error=ConnectionError("boom"))
    with pytest.raises(DockerError, match="Can't reach Docker at u"):
        ContainerActions("u", client).run("abc", "start")


def test_own_id(monkeypatch):
    monkeypatch.setattr("socket.gethostname", lambda: "abc123")
    client = FakeClient()
    assert ContainerActions("u", client).own_id() == "abc123" + "f" * 58
    assert client.calls == [("get", "abc123")]
    assert ContainerActions("u", FakeClient(missing=True)).own_id() is None
    assert ContainerActions("u", FakeClient(error=RuntimeError("x"))).own_id() is None


def test_client_timeout_outlasts_the_action(monkeypatch):
    seen = {}

    def fake(**kwargs):
        seen.update(kwargs)
        return FakeClient()

    monkeypatch.setattr("docker.DockerClient", fake)
    ContainerActions("unix://x").run("abc", "start")
    assert seen == {"base_url": "unix://x", "timeout": CLIENT_TIMEOUT}
    assert CLIENT_TIMEOUT > TIMEOUT
