"""The one module that changes Docker: start, stop, restart and update a container, roll an
update back, and clean up Docker's disk use.

`host/docker.py` stays read-only. Nothing else in Vegapunk may change Docker, and this module
is called only for an approved fix. The public methods are pinned by a test; adding one is a
deliberate, reviewed step.

An update recreates the container from its own inspected configuration; it never reads files
in the container. Environment values are copied in memory only: they are never logged, and
never put in a returned sentence (Docker's own error messages are scrubbed of them).
"""

import contextlib
import re
import socket
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

import docker
import docker.errors
from docker.utils import parse_repository_tag

from vegapunk.host.docker import DockerError, _describe

ContainerAction = Literal["start", "stop", "restart", "update"]
CleanupWhat = Literal["dangling_images", "build_cache"]

# Seconds the HTTP read timeout outlasts Docker's stop timeout, so a slow stop or restart does
# not look like an outage.
CLIENT_MARGIN = 10
# Seconds Docker waits for a container to stop before it kills it, on a stop or restart.
DOCKER_STOP_TIMEOUT = 30
# The read timeout of a client built before any fix (to find Vegapunk's own container): the
# default Docker stop timeout plus the margin, as the first fix at the defaults would use.
DEFAULT_CLIENT_TIMEOUT = DOCKER_STOP_TIMEOUT + CLIENT_MARGIN

PROC_SELF = Path("/proc/self")
# Docker bind-mounts these per-container files from its own directory for the container.
_MOUNT_ID = re.compile(r"/docker/containers/([0-9a-f]{64})/(?:hostname|resolv\.conf)(?:\s|$)")
_CGROUP_ID = re.compile(r"(?<![0-9a-f])([0-9a-f]{64})(?![0-9a-f])")
MAX_PROC_READ = 256_000


STARTED = "Started."
STOPPED = "Stopped."
RESTARTED = "Restarted."
UPDATED = "Updated."
UP_TO_DATE = "Already up to date: the newest image is the one it runs. Nothing was changed."
ROLLED_BACK = "Rolled back."
DISCARDED = "Discarded the kept copy."
SUCCESS_SENTENCES = (STARTED, STOPPED, RESTARTED, UPDATED)

GONE = "The container is gone."
OWN_CONTAINER = "Vegapunk can't change its own container."
NO_TAG = (
    "The container was created from an image id, not a name and tag, so there is nothing "
    "to pull. Nothing was changed."
)
AUTO_REMOVE = (
    "The container removes itself when it stops (--rm), so no copy could be kept for "
    "rollback. Nothing was changed."
)
KEPT_GONE = "The kept copy is gone, so there is nothing to roll back to."
KEPT_EXISTS = (
    "A copy of this container is already kept for rollback from this fix. Nothing was changed."
)
NOT_THE_UPDATED = (
    "The container is no longer the one the update made, so rolling back would remove "
    "something else. Nothing was changed."
)
NEVER = {"Name": "no", "MaximumRetryCount": 0}

ROLLBACK_MARK = ".vegapunk-rollback-"
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
_ROLLBACK_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*\.vegapunk-rollback-[A-Za-z0-9_.-]+")


def is_rollback_copy(name: str) -> bool:
    """Whether `name` is a stopped copy Vegapunk kept when it updated a container
    (`<name>.vegapunk-rollback-<token>`)."""
    return isinstance(name, str) and _ROLLBACK_NAME.fullmatch(name) is not None


_HELPER_NAME = re.compile(r"vegapunk-host-command-[0-9a-f]{12}")


def is_helper(name: str) -> bool:
    """Whether `name` is a short-lived host-command helper container (`host/shell.py`)."""
    return isinstance(name, str) and _HELPER_NAME.fullmatch(name) is not None


_IMAGE_ID = re.compile(r"(?:sha256:)?[0-9a-f]{12,64}")
MAX_MESSAGE = 300
# Config keys that, when the container's value is the old image's own, are left out so the
# new image's value applies (a newer image may change its command or working directory).
_IMAGE_DEFAULTS = ("Entrypoint", "WorkingDir", "User", "Healthcheck", "StopSignal", "Shell")


class Outcome(str):
    """The sentence an action reports, which is also what the agent is shown. `ok` says
    whether the action did what was asked; `rollback_container` names the stopped copy an
    update kept, `new_container_id` the container it made, and `restart_policy` the policy
    the original had (the kept copy's is set to "no"), for a rollback with nothing to remove."""

    ok: bool
    rollback_container: str | None
    new_container_id: str | None
    restart_policy: dict | None

    def __new__(
        cls,
        text: str,
        *,
        ok: bool = True,
        rollback_container: str | None = None,
        new_container_id: str | None = None,
        restart_policy: dict | None = None,
    ):
        self = super().__new__(cls, text)
        self.ok = ok
        self.rollback_container = rollback_container
        self.new_container_id = new_container_id
        self.restart_policy = restart_policy
        return self


class _PullFailed(Exception):
    pass


def human_size(n: int) -> str:
    """Bytes as Docker shows them: decimal units, one decimal place above bytes."""
    size = float(max(n, 0))
    for unit in ("B", "kB", "MB", "GB"):
        if size < 1000:
            return f"{int(size)} B" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1000
    return f"{size:.1f} TB"


def _env_values(env: list[str]) -> list[str]:
    """What must never appear in returned text: each whole `KEY=value`, and each value of
    three or more characters (shorter ones would blank out ordinary words)."""
    out = []
    for item in env:
        if not isinstance(item, str):
            continue
        out.append(item)
        value = item.partition("=")[2]
        if len(value) >= 3:
            out.append(value)
    return sorted(out, key=len, reverse=True)


def _pull_reference(ref: str, image_id: str | None) -> tuple[str, str] | None:
    """(repository, tag or digest) to pull for a container's `Config.Image`, or None when it
    was created from an image id."""
    if not ref or ref.startswith("sha256:"):
        return None
    if _IMAGE_ID.fullmatch(ref) and (image_id or "").removeprefix("sha256:").startswith(ref):
        return None
    repo, tag = parse_repository_tag(ref)
    return repo, tag or "latest"


def _full_reference(repo: str, tag: str) -> str:
    return f"{repo}@{tag}" if tag.startswith("sha256:") else f"{repo}:{tag}"


def _policy(policy: Any) -> dict | None:
    """A restart policy as Docker takes it back: its name and retry count only."""
    if not isinstance(policy, dict) or not isinstance(policy.get("Name"), str):
        return None
    count = policy.get("MaximumRetryCount")
    return {"Name": policy["Name"], "MaximumRetryCount": count if isinstance(count, int) else 0}


def _bind_target(bind: str) -> str | None:
    parts = bind.split(":")
    return parts[1] if len(parts) >= 2 else None


def _create_body(attrs: dict, ref: str, image: dict) -> dict:
    """The body of Docker's create call for a copy of the container: its own Config with the
    old image's defaults left out (when the old image could be read), its HostConfig as
    Docker reports it, its anonymous volumes mounted again, and its primary network."""
    config = dict(attrs.get("Config") or {})
    short_id = (attrs.get("Id") or "")[:12]
    mode = (attrs.get("HostConfig") or {}).get("NetworkMode") or ""
    if mode.startswith("container:"):
        # It shares the other container's names, and Docker refuses them with this mode.
        config.pop("Hostname", None)
        config.pop("Domainname", None)
    elif config.get("Hostname") == short_id:
        config.pop("Hostname")  # Docker's default: the new container gets its own
    config["Image"] = ref
    if image:
        image_env = set(image.get("Env") or [])
        config["Env"] = [e for e in config.get("Env") or [] if e not in image_env]
        image_labels = image.get("Labels") or {}
        config["Labels"] = {
            k: v
            for k, v in (config.get("Labels") or {}).items()
            if k not in image_labels or image_labels[k] != v
        }
        for key in _IMAGE_DEFAULTS:
            if key in config and config[key] == image.get(key):
                config.pop(key)
        # A command of the image's own is left to the new image, unless an entrypoint of the
        # container's own is kept: Docker then ignores the image's command.
        if "Entrypoint" not in config and config.get("Cmd") == image.get("Cmd"):
            config.pop("Cmd", None)
        for key in ("ExposedPorts", "Volumes"):
            own = {
                k: v for k, v in (config.get(key) or {}).items() if k not in (image.get(key) or {})
            }
            if own:
                config[key] = own
            else:
                config.pop(key, None)

    host = dict(attrs.get("HostConfig") or {})
    covered = {_bind_target(b) for b in host.get("Binds") or []}
    covered |= {m.get("Target") for m in host.get("Mounts") or []}
    extra = [
        {
            "Type": "volume",
            "Source": m["Name"],
            "Target": m["Destination"],
            "ReadOnly": not m.get("RW", True),
        }
        for m in attrs.get("Mounts") or []
        if m.get("Type") == "volume" and m.get("Name") and m.get("Destination") not in covered
    ]
    if extra:
        host["Mounts"] = list(host.get("Mounts") or []) + extra

    body = {**config, "HostConfig": host}
    primary, _ = _networks(attrs)
    if primary:
        body["NetworkingConfig"] = {"EndpointsConfig": {primary[0]: primary[1]}}
    return body


def _endpoint(name: str, settings: dict, short_id: str) -> dict:
    out: dict[str, Any] = {}
    aliases = [a for a in settings.get("Aliases") or [] if a != short_id]
    if aliases and name != "bridge":  # the default bridge has no aliases
        out["Aliases"] = aliases
    for key in ("IPAMConfig", "Links", "DriverOpts"):
        if settings.get(key):
            out[key] = settings[key]
    return out


def _networks(attrs: dict) -> tuple[tuple[str, dict] | None, list[tuple[str, dict]]]:
    """The network the container is created on and the ones connected after, with each
    endpoint's aliases, addresses and options."""
    mode = (attrs.get("HostConfig") or {}).get("NetworkMode") or "default"
    if mode in ("host", "none") or mode.startswith("container:"):
        return None, []
    networks = (attrs.get("NetworkSettings") or {}).get("Networks") or {}
    short_id = (attrs.get("Id") or "")[:12]
    wanted = "bridge" if mode == "default" else mode
    primary = None
    rest = []
    for name, settings in networks.items():
        endpoint = _endpoint(name, settings or {}, short_id)
        if primary is None and wanted in (name, (settings or {}).get("NetworkID")):
            primary = (name, endpoint)
        else:
            rest.append((name, endpoint))
    return primary, rest


class ContainerActions:
    def __init__(self, url: str, client: Any = None, proc_self: Path = PROC_SELF) -> None:
        self._url = url
        self._given = client  # a client given to us (tests) serves every timeout
        # One client per read timeout, never closed while Vegapunk runs: a fix and a rollback
        # may run at once with different timeouts, and closing one's client under it would
        # break its call. Timeouts take a handful of values (each stop timeout, a clean-up's).
        self._clients: dict[int, Any] = {}
        self._clients_lock = threading.Lock()
        self._proc_self = proc_self

    def _docker(self, timeout: int | None = None) -> Any:
        """The client with this read timeout, built the first time it is needed."""
        if self._given is not None:
            return self._given
        timeout = timeout or DEFAULT_CLIENT_TIMEOUT
        with self._clients_lock:
            client = self._clients.get(timeout)
            if client is None:
                client = docker.DockerClient(base_url=self._url, timeout=timeout)
                self._clients[timeout] = client
            return client

    def run(
        self,
        container_id: str,
        action: ContainerAction,
        *,
        stop_timeout: int,
        token: str | None = None,
        own_id: str | None = None,
        before_update: Callable[[str, dict | None], None] | None = None,
    ) -> str:
        """`stop_timeout` is how many seconds Docker waits for the container to stop before it
        kills it (`DOCKER_STOP_TIMEOUT`). An update needs `token` (the fix's id), which
        names the kept copy `<name>.vegapunk-rollback-<token>`, and returns an `Outcome`
        carrying that name. `own_id`, when known, is Vegapunk's own container, which an
        update refuses. `before_update(kept name, original restart policy)` is called just
        before the container is renamed, so a restart of Vegapunk in the middle of an update
        still knows where the original is; if it raises, nothing is changed."""
        if action not in ("start", "stop", "restart", "update"):
            raise ValueError(f"Unknown container action: {action!r}")
        if action == "update" and (token is None or not _TOKEN.fullmatch(str(token))):
            raise ValueError("An update needs a token of letters, digits, '_', '.' or '-'.")
        try:
            client = self._docker(stop_timeout + CLIENT_MARGIN)
            container = client.containers.get(container_id)
            if action == "start":
                container.start()
                return Outcome(STARTED)
            if action == "stop":
                container.stop(timeout=stop_timeout)
                return Outcome(STOPPED)
            if action == "restart":
                container.restart(timeout=stop_timeout)
                return Outcome(RESTARTED)
            return self._update(
                client,
                container,
                token=str(token),
                stop_timeout=stop_timeout,
                own_id=own_id,
                before_update=before_update,
            )
        except docker.errors.NotFound:
            return Outcome(GONE, ok=False)
        except DockerError:
            raise
        except Exception as exc:
            raise DockerError(_describe(exc, self._url)) from exc

    def _message(self, exc: BaseException, env: list[str]) -> str:
        """Docker's reason for a failure, without any environment value, cut short."""
        text = _describe(exc, self._url)
        for secret in _env_values(env):
            text = text.replace(secret, "[hidden]")
        text = text.strip().rstrip(".")
        return text[:MAX_MESSAGE] or type(exc).__name__

    def _pull(self, client: Any, repo: str, tag: str) -> str:
        """Pull the image and return its id. Docker reports some failures inside the stream."""
        for line in client.api.pull(repo, tag=tag, stream=True, decode=True):
            if isinstance(line, dict) and line.get("error"):
                raise _PullFailed(str(line["error"]))
        return client.api.inspect_image(_full_reference(repo, tag))["Id"]

    def _update(
        self,
        client: Any,
        old: Any,
        *,
        token: str,
        stop_timeout: int,
        own_id: str | None,
        before_update: Callable[[str, dict | None], None] | None = None,
    ) -> Outcome:
        if old.id == (own_id or self.own_id()):
            return Outcome(OWN_CONTAINER, ok=False)
        attrs = old.attrs
        name = (attrs.get("Name") or "").lstrip("/")
        config = attrs.get("Config") or {}
        env = list(config.get("Env") or [])
        if (attrs.get("HostConfig") or {}).get("AutoRemove"):
            return Outcome(AUTO_REMOVE, ok=False)
        ref = config.get("Image") or ""
        target = _pull_reference(ref, attrs.get("Image"))
        if target is None:
            return Outcome(NO_TAG, ok=False)

        try:
            new_image = self._pull(client, *target)
        except (docker.errors.APIError, _PullFailed) as exc:
            return Outcome(
                f"Couldn't pull {ref}: {self._message(exc, env)}. Nothing was changed.", ok=False
            )
        if new_image == attrs.get("Image"):
            return Outcome(UP_TO_DATE)
        try:
            old_image = client.api.inspect_image(attrs.get("Image")).get("Config") or {}
        except Exception:
            old_image = {}  # copy every setting as it is
        body = _create_body(attrs, ref, old_image)
        _, rest = _networks(attrs)
        was_running = bool((attrs.get("State") or {}).get("Running"))
        policy = (attrs.get("HostConfig") or {}).get("RestartPolicy")
        kept = f"{name}{ROLLBACK_MARK}{token}"
        try:
            client.containers.get(kept)
        except docker.errors.NotFound:
            pass
        else:
            return Outcome(KEPT_EXISTS, ok=False)
        if before_update is not None:
            try:
                before_update(kept, _policy(policy))
            except Exception:
                return Outcome(
                    "Vegapunk couldn't record where it would keep the old container. "
                    "Nothing was changed.",
                    ok=False,
                )

        try:
            old.rename(kept)
        except Exception as exc:
            return Outcome(
                f"Couldn't rename {name} to keep it: {self._message(exc, env)}. "
                "Nothing was changed.",
                ok=False,
            )
        new_id = None
        changed_policy = None  # the policy to put back, once it was set to "no"
        stage = "stopping the old container"
        try:
            old.stop(timeout=stop_timeout)
            # A kept copy that Docker restarted (after a reboot) would run beside the new
            # container on the same volumes.
            stage = "keeping the old container from starting again"
            client.api.update_container(old.id, restart_policy=NEVER)
            changed_policy = policy
            stage = "creating the new container"
            new_id = client.api.create_container_from_config(body, name=name)["Id"]
            stage = "connecting its networks"
            for network, endpoint in rest:
                ipam = endpoint.get("IPAMConfig") or {}
                client.api.connect_container_to_network(
                    new_id,
                    network,
                    aliases=endpoint.get("Aliases"),
                    ipv4_address=ipam.get("IPv4Address") or None,
                    ipv6_address=ipam.get("IPv6Address") or None,
                    link_local_ips=ipam.get("LinkLocalIPs") or None,
                    driver_opt=endpoint.get("DriverOpts"),
                )
            stage = "starting the new container"
            client.api.start(new_id)
        except Exception as exc:
            reason = self._message(exc, env)
            back, still_kept, left = self._restore(
                client, old, name, kept, new_id, was_running, changed_policy
            )
            # Where the old container could not get its name back, it is still the kept copy.
            return Outcome(
                f"The update failed while {stage}: {reason}. {back}",
                ok=False,
                rollback_container=kept if still_kept else None,
                new_container_id=left if still_kept else None,
                restart_policy=_policy(policy) if still_kept else None,
            )
        return Outcome(
            UPDATED,
            rollback_container=kept,
            new_container_id=new_id,
            restart_policy=_policy(policy),
        )

    @staticmethod
    def _restore(
        client: Any,
        old: Any,
        name: str,
        kept: str,
        new_id: str | None,
        was_running: bool,
        policy: dict | None,
    ) -> tuple[str, bool, str | None]:
        """Remove a half-made new container and put the old one back as it was: its restart
        policy, its name, running if it was. Returns the sentence that says where it is,
        whether the old one is still under the kept name, and the new container's id if it
        could not be removed."""
        left = new_id
        if new_id is not None:
            with contextlib.suppress(Exception):
                client.api.remove_container(new_id, force=True)
                left = None
        policy_back = True
        if policy:
            try:
                client.api.update_container(old.id, restart_policy=policy)
            except Exception:
                policy_back = False
        try:
            old.rename(name)
        except Exception:
            if was_running:
                try:
                    old.start()
                except Exception:
                    pass
                else:
                    return (
                        "Vegapunk couldn't give it back its name: the old container runs "
                        f"as {kept}.",
                        True,
                        left,
                    )
            return (
                f"Vegapunk couldn't put it back: the old container is {kept}, stopped.",
                True,
                left,
            )
        if was_running:
            try:
                old.start()
            except Exception:
                return (
                    f"{name} has its name back but didn't start again: nothing is running "
                    f"as {name} now.",
                    False,
                    None,
                )
        if not policy_back:
            return f"{name} is back, but its restart policy is now 'no'.", False, None
        return f"{name} is back as it was.", False, None

    def rollback(
        self,
        name: str,
        rollback_container: str,
        new_container_id: str | None,
        *,
        stop_timeout: int,
        own_id: str | None = None,
        restart_policy: dict | None = None,
    ) -> Outcome:
        """Put back the copy an update kept: stop and remove the container the update made
        (`new_container_id`, now called `name`), give the kept one its name and the restart
        policy the removed one had, and start it. When no container is called `name` any
        more, there is nothing to remove: the kept copy gets its name, `restart_policy` (the
        one the original had, which the update's Outcome carried) and starts. Refused once the
        kept copy is gone, so a second rollback does nothing, and refused when `name` is some
        other container."""
        if not rollback_container.startswith(name + ROLLBACK_MARK) or not _ROLLBACK_NAME.fullmatch(
            rollback_container
        ):
            raise ValueError("Not a copy kept for rollback of this container.")
        try:
            client = self._docker(stop_timeout + CLIENT_MARGIN)
            try:
                kept = client.containers.get(rollback_container)
            except docker.errors.NotFound:
                return Outcome(KEPT_GONE, ok=False)
            try:
                current = client.containers.get(name)
            except docker.errors.NotFound:
                current = None  # nothing to remove: the kept copy is simply put back
            if current is not None and current.id != new_container_id:
                return Outcome(NOT_THE_UPDATED, ok=False)
            mine = own_id or self.own_id()
            if mine is not None and mine in (kept.id, current.id if current else None):
                return Outcome(OWN_CONTAINER, ok=False)
            if current is None:
                policy = _policy(restart_policy)
            else:
                policy = (current.attrs.get("HostConfig") or {}).get("RestartPolicy")
                current.stop(timeout=stop_timeout)
                current.remove()  # its volumes stay: the kept copy uses them
        except Exception as exc:
            raise DockerError(_describe(exc, self._url)) from exc
        # The updated container is gone now: say so plainly if the kept one does not run.
        env = list(((kept.attrs or {}).get("Config") or {}).get("Env") or [])
        removed = f"Removed the updated {name}" if current is not None else f"No {name} was there"
        try:
            kept.rename(name)
        except Exception as exc:
            return Outcome(
                f"{removed}, but couldn't rename the kept copy back: "
                f"{self._message(exc, env)}. Nothing is running as {name} now; the old "
                f"container is {rollback_container}, stopped.",
                ok=False,
            )
        policy_back = bool(policy) or current is not None  # no policy known: it stays "no"
        if policy:
            try:
                client.api.update_container(kept.id, restart_policy=policy)
            except Exception:
                policy_back = False
        try:
            kept.start()
        except Exception as exc:
            return Outcome(
                f"{removed} and the old container has its name back, but it "
                f"didn't start: {self._message(exc, env)}. Nothing is running as {name} now.",
                ok=False,
            )
        if not policy_back:
            return Outcome(f"{ROLLED_BACK} Its restart policy is now 'no'.")
        return Outcome(ROLLED_BACK)

    def discard_rollback(
        self, rollback_container: str, *, stop_timeout: int, own_id: str | None = None
    ) -> Outcome:
        """Remove the copy an update kept. Its volumes stay."""
        if not _ROLLBACK_NAME.fullmatch(rollback_container):
            raise ValueError("Not a copy kept for rollback.")
        try:
            client = self._docker(stop_timeout + CLIENT_MARGIN)
            try:
                kept = client.containers.get(rollback_container)
            except docker.errors.NotFound:
                return Outcome("The kept copy is already gone.")
            if own_id and kept.id == own_id:
                return Outcome(OWN_CONTAINER, ok=False)
            kept.stop(timeout=stop_timeout)
            kept.remove(force=False)
            return Outcome(DISCARDED)
        except Exception as exc:
            raise DockerError(_describe(exc, self._url)) from exc

    def docker_cleanup(self, what: CleanupWhat, *, timeout: int | None = None) -> Outcome:
        """Docker's own prune: images no container or tag uses (`dangling_images`), or the
        build cache (`build_cache`). `timeout` is the HTTP read timeout, in seconds: a prune
        answers only when it is done."""
        if what not in ("dangling_images", "build_cache"):
            raise ValueError(f"Unknown clean-up: {what!r}")
        try:
            api = self._docker(timeout).api
            if what == "dangling_images":
                result = api.prune_images(filters={"dangling": True})
            else:
                result = api.prune_builds()
            reclaimed = (result or {}).get("SpaceReclaimed") or 0
            return Outcome(f"Reclaimed {human_size(int(reclaimed))}.")
        except Exception as exc:
            raise DockerError(_describe(exc, self._url)) from exc

    def own_id(self) -> str | None:
        """The full id of the container Vegapunk runs in, or None when it can't be found.

        Docker first, by the hostname (a container's default hostname is its short id); then
        the id in this process's mount table (Docker mounts the container's own `hostname`
        and `resolv.conf`), then in its cgroup path. Never raises.
        """
        try:
            return self._docker().containers.get(socket.gethostname()).id
        except Exception:
            pass
        for name, pattern in (("mountinfo", _MOUNT_ID), ("cgroup", _CGROUP_ID)):
            found = self._proc_id(name, pattern)
            if found is not None:
                return found
        return None

    def _proc_id(self, name: str, pattern: re.Pattern[str]) -> str | None:
        try:
            with open(self._proc_self / name, encoding="utf-8", errors="replace") as f:
                text = f.read(MAX_PROC_READ)
        except Exception:
            return None
        match = pattern.search(text)
        return match.group(1) if match else None
