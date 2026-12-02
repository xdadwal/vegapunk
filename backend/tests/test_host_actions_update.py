"""Update, rollback, discard and clean-up against a fake Docker that keeps state."""

import copy
from pathlib import Path

import docker.errors
import pytest

from vegapunk.host.actions import (
    AUTO_REMOVE,
    KEPT_EXISTS,
    KEPT_GONE,
    NEVER,
    NO_TAG,
    NOT_THE_UPDATED,
    OWN_CONTAINER,
    SUCCESS_SENTENCES,
    UP_TO_DATE,
    ContainerActions,
    Outcome,
    human_size,
)
from vegapunk.host.docker import DockerError

OLD_IMAGE = "sha256:" + "1" * 64
NEW_IMAGE = "sha256:" + "2" * 64
OLD_ID = "a" * 64
SECRET = "s3cret-database-password"
ENV = ["PATH=/usr/bin", "NGINX_VERSION=1.27.0", f"DB_PASSWORD={SECRET}", "MODE=prod"]


class Fake:
    """A Docker with containers by id and name, images, and named failures (`fail`)."""

    def __init__(self, attrs, fail=(), pull_stream=None, new_image=NEW_IMAGE, images=None):
        self.calls = []
        self.fail = set(fail)
        self.pull_stream = pull_stream or [{"status": "Downloaded newer image"}]
        self.new_image = new_image
        self.images = images if images is not None else {OLD_IMAGE: IMAGE_CONFIG}
        self.store = {}
        self.created = []
        self.connected = []
        self.containers = self
        self.api = self
        self._add(FakeContainer(self, attrs))

    def _add(self, c):
        self.store[c.id] = c

    def _check(self, op):
        self.calls.append(op)
        if op in self.fail:
            raise docker.errors.APIError(f"{op} broke for {SECRET} and MODE=prod")

    def by_name(self, name):
        return [c for c in self.store.values() if c.name == name]

    # containers.get
    def get(self, ref):
        self.calls.append(("get", ref))
        if ref in self.store:
            return self.store[ref]
        found = self.by_name(ref)
        if not found:
            raise docker.errors.NotFound("No such container")
        return found[0]

    # api
    def pull(self, repo, tag=None, stream=False, decode=False):
        self._check("pull")
        self.pulled = (repo, tag)
        return iter(self.pull_stream)

    def inspect_image(self, ref):
        self.calls.append(("inspect_image", ref))
        if ref == OLD_IMAGE:
            if ref not in self.images:
                raise docker.errors.NotFound("No such image")
            return {"Id": OLD_IMAGE, "Config": self.images[OLD_IMAGE]}
        return {"Id": self.new_image, "Config": {}}

    def create_container_from_config(self, body, name=None):
        self._check("create")
        if self.by_name(name):
            raise docker.errors.APIError("Conflict: name in use")
        self.created.append(copy.deepcopy(body))
        attrs = {
            "Id": "b" * 64,
            "Name": "/" + name,
            "HostConfig": copy.deepcopy(body["HostConfig"]),
        }
        c = FakeContainer(self, attrs, running=False)
        self._add(c)
        return {"Id": c.id}

    def update_container(self, cid, restart_policy=None):
        self._check(("update_container", self.store[cid].name))
        self.store[cid].policy = restart_policy

    def connect_container_to_network(self, cid, net, **kwargs):
        self._check("connect")
        self.connected.append((cid, net, kwargs))

    def start(self, cid):
        self._check("start_new")
        self.store[cid].running = True

    def remove_container(self, cid, force=False):
        self._check("remove_new")
        del self.store[cid]

    def prune_images(self, filters=None):
        self.calls.append(("prune_images", filters))
        return {"ImagesDeleted": [], "SpaceReclaimed": 1_234_567_890}

    def prune_builds(self):
        self.calls.append(("prune_builds",))
        return {"SpaceReclaimed": 0}


class FakeContainer:
    def __init__(self, docker_, attrs, running=None):
        self.d = docker_
        self.attrs = attrs
        self.id = attrs["Id"]
        self.name = attrs["Name"].lstrip("/")
        self.policy = (attrs.get("HostConfig") or {}).get("RestartPolicy")
        self.running = (
            running if running is not None else (attrs.get("State") or {}).get("Running", False)
        )

    def rename(self, name):
        self.d._check(("rename", self.name, name))
        if self.d.by_name(name):
            raise docker.errors.APIError("Conflict: name in use")
        self.name = name

    def stop(self, timeout=None):
        self.d._check(("stop", self.name))
        self.running = False

    def start(self):
        self.d._check(("start", self.name))
        self.running = True

    def remove(self, force=False):
        self.d._check(("remove", self.name))
        assert not self.running or force
        del self.d.store[self.id]


IMAGE_CONFIG = {
    "Env": ["PATH=/usr/bin", "NGINX_VERSION=1.27.0"],
    "Cmd": ["nginx", "-g", "daemon off;"],
    "Entrypoint": ["/docker-entrypoint.sh"],
    "WorkingDir": "",
    "User": "",
    "StopSignal": "SIGQUIT",
    "Labels": {"maintainer": "NGINX"},
    "ExposedPorts": {"80/tcp": {}},
    "Volumes": {"/var/cache/nginx": {}},
}

HOST_CONFIG = {
    "Binds": ["web-data:/usr/share/nginx/html:ro", "/srv/conf:/etc/nginx/conf.d"],
    "Mounts": [{"Type": "volume", "Source": "logs", "Target": "/var/log/nginx"}],
    "PortBindings": {"80/tcp": [{"HostIp": "", "HostPort": "8080"}]},
    "RestartPolicy": {"Name": "unless-stopped", "MaximumRetryCount": 0},
    "NetworkMode": "proj_default",
    "Memory": 536870912,
    "NanoCpus": 1_000_000_000,
    "CapAdd": ["NET_ADMIN"],
    "CapDrop": ["MKNOD"],
    "Devices": [
        {"PathOnHost": "/dev/dri", "PathInContainer": "/dev/dri", "CgroupPermissions": "rwm"}
    ],
    "LogConfig": {"Type": "json-file", "Config": {"max-size": "10m"}},
    "ExtraHosts": ["db.local:10.0.0.5"],
    "AutoRemove": False,
}


def web_attrs(**over):
    attrs = {
        "Id": OLD_ID,
        "Name": "/web",
        "Image": OLD_IMAGE,
        "State": {"Running": True},
        "Config": {
            "Hostname": OLD_ID[:12],
            "Image": "nginx:1.27",
            "Env": list(ENV),
            "Cmd": ["nginx", "-g", "daemon off;"],
            "Entrypoint": ["/docker-entrypoint.sh"],
            "WorkingDir": "",
            "User": "",
            "StopSignal": "SIGQUIT",
            "Labels": {
                "maintainer": "NGINX",
                "com.docker.compose.project": "proj",
                "com.docker.compose.service": "web",
            },
            "ExposedPorts": {"80/tcp": {}, "443/tcp": {}},
            "Volumes": {"/var/cache/nginx": {}},
            "Healthcheck": {
                "Test": ["CMD", "curl", "-f", "http://localhost"],
                "Interval": 30_000_000_000,
            },
        },
        "HostConfig": copy.deepcopy(HOST_CONFIG),
        "Mounts": [
            {
                "Type": "volume",
                "Name": "web-data",
                "Destination": "/usr/share/nginx/html",
                "RW": False,
            },
            {"Type": "bind", "Source": "/srv/conf", "Destination": "/etc/nginx/conf.d", "RW": True},
            {"Type": "volume", "Name": "logs", "Destination": "/var/log/nginx", "RW": True},
            {"Type": "volume", "Name": "c" * 64, "Destination": "/var/cache/nginx", "RW": True},
        ],
        "NetworkSettings": {
            "Networks": {
                "proj_default": {
                    "NetworkID": "n1",
                    "Aliases": ["web", "proj-web-1", OLD_ID[:12]],
                    "IPAMConfig": None,
                    "Links": None,
                },
                "proj_backend": {
                    "NetworkID": "n2",
                    "Aliases": ["frontend"],
                    "IPAMConfig": {"IPv4Address": "172.30.0.10"},
                },
            }
        },
    }
    attrs.update(over)
    return attrs


NO_PROC = Path("/nonexistent-proc")
POLICY = HOST_CONFIG["RestartPolicy"]
KEPT = "web.vegapunk-rollback-7"


def acts(fake):
    """Actions on the fake; Vegapunk's own id is never found (no hostname match, no /proc)."""
    return ContainerActions("u", fake, NO_PROC)


def update(fake, **kwargs):
    return acts(fake).run(OLD_ID, "update", stop_timeout=30, token="7", **kwargs)


def web(fake):
    [c] = fake.by_name("web")
    return c


def assert_original_running(fake, text):
    c = web(fake)
    assert c.id == OLD_ID and c.running
    assert not fake.by_name("web.vegapunk-rollback-7")
    assert [c.id for c in fake.store.values()] == [OLD_ID]
    assert SECRET not in text and "MODE=prod" not in text


def test_update_recreates_with_the_same_settings_and_keeps_the_old_one():
    fake = Fake(web_attrs())
    out = update(fake)
    assert out == "Updated." and out in SUCCESS_SENTENCES
    assert isinstance(out, Outcome) and out.ok
    assert out.rollback_container == "web.vegapunk-rollback-7"
    assert fake.pulled == ("nginx", "1.27")

    kept = fake.store[OLD_ID]
    assert kept.name == "web.vegapunk-rollback-7" and not kept.running
    assert kept.policy == NEVER  # a reboot never starts it beside the new one
    new = web(fake)
    assert new.id != OLD_ID and new.running and out.new_container_id == new.id
    assert new.policy == POLICY

    [body] = fake.created
    assert body["Image"] == "nginx:1.27"
    assert "Hostname" not in body  # Docker's default hostname is the old id
    # Env is passed (the image's own defaults are left to the new image).
    assert body["Env"] == [f"DB_PASSWORD={SECRET}", "MODE=prod"]
    assert body["Labels"] == {
        "com.docker.compose.project": "proj",
        "com.docker.compose.service": "web",
    }
    assert body["ExposedPorts"] == {"443/tcp": {}}
    assert body["Healthcheck"]["Test"] == ["CMD", "curl", "-f", "http://localhost"]
    for key in ("Cmd", "Entrypoint", "StopSignal", "WorkingDir", "User", "Volumes"):
        assert key not in body  # the image's own: the new image's apply
    host = body["HostConfig"]
    for key, value in HOST_CONFIG.items():
        if key != "Mounts":
            assert host[key] == value, key
    assert host["Mounts"] == [
        {"Type": "volume", "Source": "logs", "Target": "/var/log/nginx"},
        # the anonymous volume is mounted again, so its data is not lost
        {"Type": "volume", "Source": "c" * 64, "Target": "/var/cache/nginx", "ReadOnly": False},
    ]
    assert body["NetworkingConfig"] == {
        "EndpointsConfig": {"proj_default": {"Aliases": ["web", "proj-web-1"]}}
    }
    assert fake.connected == [
        (
            new.id,
            "proj_backend",
            {
                "aliases": ["frontend"],
                "ipv4_address": "172.30.0.10",
                "ipv6_address": None,
                "link_local_ips": None,
                "driver_opt": None,
            },
        )
    ]
    # Order: pull before anything changes; the old one is renamed and stopped before the new
    # one is created, and the new one is started last.
    ops = [c for c in fake.calls if isinstance(c, str | tuple) and c[0] != "get"]
    assert ops.index("pull") < ops.index(("rename", "web", "web.vegapunk-rollback-7"))
    assert ops[-1] == "start_new"
    assert SECRET not in out


def test_update_copies_everything_when_the_old_image_is_unreadable():
    fake = Fake(web_attrs(), images={})
    assert update(fake) == "Updated."
    [body] = fake.created
    assert body["Env"] == ENV
    assert body["Cmd"] == ["nginx", "-g", "daemon off;"]
    assert body["Entrypoint"] == ["/docker-entrypoint.sh"]
    assert body["ExposedPorts"] == {"80/tcp": {}, "443/tcp": {}}


def test_a_command_of_its_own_is_kept_with_an_entrypoint_of_its_own():
    attrs = web_attrs()
    attrs["Config"]["Entrypoint"] = ["/bin/sh", "-c"]
    attrs["Config"]["Hostname"] = "my-web"
    fake = Fake(attrs)
    update(fake)
    [body] = fake.created
    assert body["Entrypoint"] == ["/bin/sh", "-c"]
    assert body["Cmd"] == ["nginx", "-g", "daemon off;"]
    assert body["Hostname"] == "my-web"


def test_default_bridge_network_has_no_aliases():
    attrs = web_attrs()
    attrs["HostConfig"]["NetworkMode"] = "default"
    attrs["NetworkSettings"]["Networks"] = {"bridge": {"NetworkID": "b", "Aliases": ["x"]}}
    fake = Fake(attrs)
    update(fake)
    assert fake.created[0]["NetworkingConfig"] == {"EndpointsConfig": {"bridge": {}}}
    assert fake.connected == []


@pytest.mark.parametrize("mode", ["host", "none", "container:" + "d" * 64])
def test_shared_network_modes_get_no_endpoints(mode):
    attrs = web_attrs()
    attrs["HostConfig"]["NetworkMode"] = mode
    fake = Fake(attrs)
    update(fake)
    assert "NetworkingConfig" not in fake.created[0]
    assert fake.created[0]["HostConfig"]["NetworkMode"] == mode
    assert fake.connected == []


def test_a_failed_pull_changes_nothing():
    fake = Fake(web_attrs(), fail={"pull"})
    out = update(fake)
    assert not out.ok and out.startswith("Couldn't pull nginx:1.27: ")
    assert out.endswith("Nothing was changed.")
    assert_original_running(fake, out)
    assert not any(isinstance(c, tuple) and c[0] in ("rename", "stop") for c in fake.calls)


def test_a_pull_error_inside_the_stream_changes_nothing():
    fake = Fake(web_attrs(), pull_stream=[{"status": "x"}, {"error": "manifest unknown"}])
    out = update(fake)
    assert out == "Couldn't pull nginx:1.27: manifest unknown. Nothing was changed."
    assert fake.created == []
    assert_original_running(fake, out)


def test_a_failed_rename_changes_nothing():
    fake = Fake(web_attrs(), fail={("rename", "web", "web.vegapunk-rollback-7")})
    out = update(fake)
    assert not out.ok and out.endswith("Nothing was changed.")
    assert_original_running(fake, out)


def test_a_stopped_container_stays_stopped_when_an_update_fails():
    attrs = web_attrs(State={"Running": False})
    fake = Fake(attrs, fail={"create"})
    out = update(fake)
    assert out.endswith("web is back as it was.")
    assert not web(fake).running and web(fake).id == OLD_ID


def test_already_up_to_date_recreates_nothing():
    fake = Fake(web_attrs(), new_image=OLD_IMAGE)
    out = update(fake)
    assert out == UP_TO_DATE and out.ok and out.rollback_container is None
    assert fake.created == [] and web(fake).id == OLD_ID


@pytest.mark.parametrize(
    "ref,pulled",
    [
        ("nginx", ("nginx", "latest")),
        ("registry.local:5000/team/app:2.1", ("registry.local:5000/team/app", "2.1")),
        ("nginx@sha256:" + "e" * 64, ("nginx", "sha256:" + "e" * 64)),
    ],
)
def test_the_image_reference_is_pulled_as_written(ref, pulled):
    attrs = web_attrs()
    attrs["Config"]["Image"] = ref
    fake = Fake(attrs)
    update(fake)
    assert fake.pulled == pulled
    assert fake.created[0]["Image"] == ref


@pytest.mark.parametrize("ref", [OLD_IMAGE, "1" * 12, ""])
def test_an_image_id_is_refused(ref):
    attrs = web_attrs()
    attrs["Config"]["Image"] = ref
    fake = Fake(attrs)
    assert update(fake) == NO_TAG
    assert "pull" not in fake.calls


def test_auto_remove_is_refused():
    attrs = web_attrs()
    attrs["HostConfig"]["AutoRemove"] = True
    fake = Fake(attrs)
    out = update(fake)
    assert out == AUTO_REMOVE and not out.ok
    assert "pull" not in fake.calls


@pytest.mark.parametrize("token", [None, "", "../x", "a b", "-x", "x" * 65])
def test_update_needs_a_safe_token(token):
    fake = Fake(web_attrs())
    with pytest.raises(ValueError):
        acts(fake).run(OLD_ID, "update", stop_timeout=30, token=token)
    assert fake.calls == []


def test_update_of_a_gone_container():
    fake = Fake(web_attrs())
    out = acts(fake).run("nope", "update", stop_timeout=30, token="7")
    assert out == "The container is gone." and not out.ok


def test_docker_unreachable_is_wrapped():
    class Down(Fake):
        def get(self, ref):
            raise ConnectionError("down")

    with pytest.raises(DockerError, match="Can't reach Docker at u"):
        update(Down(web_attrs()))


# Rollback and discard


def test_discard_removes_the_kept_copy():
    fake, _ = updated()
    actions = acts(fake)
    out = actions.discard_rollback("web.vegapunk-rollback-7", stop_timeout=30)
    assert out == "Discarded the kept copy." and out.ok
    assert OLD_ID not in fake.store and web(fake).running
    assert actions.discard_rollback("web.vegapunk-rollback-7", stop_timeout=30) == (
        "The kept copy is already gone."
    )
    with pytest.raises(ValueError):
        actions.discard_rollback("web", stop_timeout=30)


def test_discard_refuses_vegapunk_itself_and_wraps_failures():
    fake, _ = updated()
    actions = acts(fake)
    assert (
        actions.discard_rollback("web.vegapunk-rollback-7", stop_timeout=30, own_id=OLD_ID)
        == OWN_CONTAINER
    )
    fake.fail.add(("remove", "web.vegapunk-rollback-7"))
    with pytest.raises(DockerError):
        actions.discard_rollback("web.vegapunk-rollback-7", stop_timeout=30)


# Clean-up


def test_cleanup_dangling_images():
    fake = Fake(web_attrs())
    out = acts(fake).docker_cleanup("dangling_images")
    assert out == "Reclaimed 1.2 GB." and out.ok
    assert ("prune_images", {"dangling": True}) in fake.calls


def test_cleanup_build_cache():
    fake = Fake(web_attrs())
    assert acts(fake).docker_cleanup("build_cache") == "Reclaimed 0 B."
    assert ("prune_builds",) in fake.calls


def test_cleanup_refuses_anything_else_and_wraps_failures():
    fake = Fake(web_attrs())
    with pytest.raises(ValueError):
        acts(fake).docker_cleanup("volumes")

    class Down(Fake):
        def prune_builds(self):
            raise ConnectionError("down")

    with pytest.raises(DockerError, match="Can't reach Docker"):
        acts(Down(web_attrs())).docker_cleanup("build_cache")


@pytest.mark.parametrize(
    "n,text",
    [
        (0, "0 B"),
        (999, "999 B"),
        (1000, "1.0 kB"),
        (1_500_000, "1.5 MB"),
        (2_000_000_000_000, "2.0 TB"),
        (-5, "0 B"),
    ],
)
def test_human_size(n, text):
    assert human_size(n) == text


# Fix round 1: restart policy, recovery sentences, own container, rollback guard.


def test_sharing_another_containers_network_drops_its_names():
    attrs = web_attrs()
    attrs["HostConfig"]["NetworkMode"] = "container:" + "d" * 64
    attrs["Config"]["Hostname"] = "d" * 12  # Docker reports the other container's names
    attrs["Config"]["Domainname"] = "example.lan"
    fake = Fake(attrs)
    assert update(fake) == "Updated."
    assert "Hostname" not in fake.created[0] and "Domainname" not in fake.created[0]


def test_link_local_addresses_are_kept_on_extra_networks():
    attrs = web_attrs()
    ipam = attrs["NetworkSettings"]["Networks"]["proj_backend"]["IPAMConfig"]
    ipam["LinkLocalIPs"] = ["169.254.1.5"]
    fake = Fake(attrs)
    update(fake)
    assert fake.connected[0][2]["link_local_ips"] == ["169.254.1.5"]


@pytest.mark.parametrize(
    "fail",
    ["create", "connect", "start_new", ("stop", KEPT), ("update_container", KEPT)],
)
def test_a_failed_update_leaves_the_original_running_under_its_name(fail):
    fake = Fake(web_attrs(), fail={fail})
    out = update(fake)
    assert not out.ok and out not in SUCCESS_SENTENCES
    assert out.startswith("The update failed while ") and out.endswith("web is back as it was.")
    assert "[hidden]" in out
    assert_original_running(fake, out)
    assert web(fake).policy == POLICY  # its restart policy is put back too


def test_when_the_name_cannot_be_given_back_the_old_one_still_runs_under_the_kept_name():
    # The new container can't be removed, so it still holds the name.
    fake = Fake(web_attrs(), fail={"start_new", "remove_new"})
    out = update(fake)
    assert not out.ok
    assert out.endswith("the old container runs as web.vegapunk-rollback-7.")
    old = fake.store[OLD_ID]
    assert old.name == KEPT and old.running and old.policy == POLICY

    fake = Fake(web_attrs(), fail={"create", ("rename", KEPT, "web")})
    assert update(fake).endswith("the old container runs as web.vegapunk-rollback-7.")
    assert fake.store[OLD_ID].running


def test_when_the_old_one_can_be_neither_renamed_nor_started_the_sentence_says_stopped():
    fake = Fake(web_attrs(), fail={"create", ("rename", KEPT, "web"), ("start", KEPT)})
    out = update(fake)
    assert out.endswith("the old container is web.vegapunk-rollback-7, stopped.")
    stopped = Fake(web_attrs(State={"Running": False}), fail={"create", ("rename", KEPT, "web")})
    assert update(stopped).endswith("the old container is web.vegapunk-rollback-7, stopped.")
    assert not stopped.store[OLD_ID].running


def test_when_the_old_one_has_its_name_but_does_not_start():
    fake = Fake(web_attrs(), fail={"create", ("start", "web")})
    out = update(fake)
    assert out.endswith(
        "web has its name back but didn't start again: nothing is running as web now."
    )


def test_when_its_restart_policy_cannot_be_put_back():
    class PolicyStuck(Fake):
        def update_container(self, cid, restart_policy=None):
            if restart_policy != NEVER:
                raise docker.errors.APIError("no")
            super().update_container(cid, restart_policy)

    fake = PolicyStuck(web_attrs(), fail={"create"})
    out = update(fake)
    assert out.endswith("web is back, but its restart policy is now 'no'.")
    assert web(fake).running and web(fake).id == OLD_ID


def test_own_container_is_refused():
    fake = Fake(web_attrs())
    out = update(fake, own_id=OLD_ID)
    assert out == OWN_CONTAINER and not out.ok
    assert "pull" not in fake.calls
    assert update(fake, own_id="z" * 64) == "Updated."


def test_own_container_is_found_when_not_given(monkeypatch):
    fake = Fake(web_attrs())
    actions = acts(fake)
    monkeypatch.setattr(actions, "own_id", lambda: OLD_ID)
    out = actions.run(OLD_ID, "update", stop_timeout=30, token="7")
    assert out == OWN_CONTAINER and "pull" not in fake.calls


def updated():
    fake = Fake(web_attrs())
    out = update(fake)
    assert out == "Updated."
    return fake, out.new_container_id


def rollback(fake, new_id, **kwargs):
    return acts(fake).rollback("web", KEPT, new_id, stop_timeout=30, **kwargs)


def test_rollback_restores_the_old_container_and_a_second_is_refused():
    fake, new_id = updated()
    out = rollback(fake, new_id)
    assert out == "Rolled back." and out.ok
    c = web(fake)
    assert c.id == OLD_ID and c.running and c.attrs == web_attrs()
    assert c.policy == POLICY  # the restart policy it had before the update
    assert new_id not in fake.store and list(fake.store) == [OLD_ID]

    again = rollback(fake, new_id)
    assert again == KEPT_GONE and not again.ok
    assert web(fake).id == OLD_ID and web(fake).running


def test_rollback_gives_the_kept_copy_the_current_restart_policy():
    fake, new_id = updated()
    fake.store[new_id].attrs["HostConfig"]["RestartPolicy"] = {"Name": "always"}
    rollback(fake, new_id)
    assert web(fake).policy == {"Name": "always"}


def test_rollback_refuses_a_container_the_update_did_not_make():
    fake, new_id = updated()
    out = rollback(fake, "e" * 64)
    assert out == NOT_THE_UPDATED and not out.ok
    assert web(fake).id == new_id and web(fake).running and fake.store[OLD_ID].name == KEPT


def test_an_update_carries_the_original_restart_policy():
    _, out = updated_outcome()
    assert out.restart_policy == POLICY


def updated_outcome():
    fake = Fake(web_attrs())
    return fake, update(fake)


def test_rollback_with_nothing_under_the_name_restores_the_kept_copy():
    # Ruling R1: the updated container is gone (removed by hand): nothing to remove.
    fake, out = updated_outcome()
    del fake.store[out.new_container_id]
    back = rollback(fake, out.new_container_id, restart_policy=out.restart_policy)
    assert back == "Rolled back." and back.ok
    c = web(fake)
    assert c.id == OLD_ID and c.running and c.policy == POLICY
    assert not any(op == ("stop", "web") for op in fake.calls)
    assert rollback(fake, out.new_container_id) == KEPT_GONE


def test_rollback_with_nothing_under_the_name_and_no_known_policy_leaves_it_no():
    fake, out = updated_outcome()
    del fake.store[out.new_container_id]
    back = rollback(fake, out.new_container_id)
    assert back == "Rolled back. Its restart policy is now 'no'." and back.ok
    assert web(fake).policy == NEVER


def test_rollback_with_nothing_under_the_name_says_so_when_the_rename_fails():
    fake, out = updated_outcome()
    del fake.store[out.new_container_id]
    fake.fail.add(("rename", KEPT, "web"))
    back = rollback(fake, out.new_container_id)
    assert not back.ok and back.startswith("No web was there, but couldn't rename")


def test_rollback_with_nothing_under_the_name_still_refuses_vegapunk_itself():
    fake, out = updated_outcome()
    del fake.store[out.new_container_id]
    assert rollback(fake, out.new_container_id, own_id=OLD_ID) == OWN_CONTAINER
    assert fake.store[OLD_ID].name == KEPT


@pytest.mark.parametrize(
    "name,kept",
    [("web", "other.vegapunk-rollback-7"), ("web", "web"), ("web", "web.vegapunk-rollback-")],
)
def test_rollback_refuses_a_name_that_is_not_a_kept_copy(name, kept):
    fake, new_id = updated()
    with pytest.raises(ValueError):
        acts(fake).rollback(name, kept, new_id, stop_timeout=30)


def test_rollback_says_nothing_runs_when_the_kept_copy_does_not_start():
    fake, new_id = updated()
    fake.fail.add(("start", "web"))
    out = rollback(fake, new_id)
    assert not out.ok and out.endswith("Nothing is running as web now.")
    assert "didn't start" in out


def test_rollback_says_nothing_runs_when_the_kept_copy_cannot_be_renamed():
    fake, new_id = updated()
    fake.fail.add(("rename", KEPT, "web"))
    out = rollback(fake, new_id)
    assert not out.ok and "Nothing is running as web now" in out
    assert out.endswith("the old container is web.vegapunk-rollback-7, stopped.")
    assert SECRET not in out and "[hidden]" in out


def test_rollback_when_the_restart_policy_cannot_be_put_back():
    fake, new_id = updated()
    fake.fail.add(("update_container", "web"))
    out = rollback(fake, new_id)
    assert out == "Rolled back. Its restart policy is now 'no'." and out.ok
    assert web(fake).running


def test_rollback_refuses_vegapunk_itself(monkeypatch):
    fake, new_id = updated()
    out = rollback(fake, new_id, own_id=OLD_ID)
    assert out == OWN_CONTAINER and not out.ok
    assert rollback(fake, new_id, own_id=new_id) == OWN_CONTAINER
    actions = acts(fake)
    monkeypatch.setattr(actions, "own_id", lambda: new_id)  # found when not given
    assert actions.rollback("web", KEPT, new_id, stop_timeout=30) == OWN_CONTAINER
    assert web(fake).id == new_id and web(fake).running


def test_rollback_failure_before_anything_changed_is_wrapped():
    fake, new_id = updated()
    fake.fail.add(("stop", "web"))
    with pytest.raises(DockerError, match="broke"):
        rollback(fake, new_id)
    assert web(fake).id == new_id


# Fix round 2 (Task 2 review): record the kept copy before renaming.


def test_before_update_is_told_the_kept_name_and_policy_just_before_the_rename():
    fake = Fake(web_attrs())
    seen = []

    def before(kept, policy):
        seen.append((kept, policy, list(fake.calls)))

    out = update(fake, before_update=before)
    assert out == "Updated."
    ((kept, policy, calls_then),) = seen
    assert kept == KEPT and policy == POLICY
    assert "pull" in calls_then
    assert ("rename", "web", KEPT) not in calls_then


def test_an_update_that_cannot_record_first_changes_nothing():
    fake = Fake(web_attrs())

    def broken(kept, policy):
        raise RuntimeError("database is locked")

    out = update(fake, before_update=broken)
    assert not out.ok and out.endswith("Nothing was changed.")
    assert web(fake).id == OLD_ID and web(fake).running
    assert not any(isinstance(op, tuple) and op[0] == "rename" for op in fake.calls)


def test_an_update_refuses_when_a_copy_is_already_kept():
    fake, _ = updated_outcome()
    seen = []
    out = update(fake, before_update=lambda *a: seen.append(a))
    assert out == KEPT_EXISTS and not out.ok and seen == []


def test_up_to_date_says_nothing_was_changed():
    assert UP_TO_DATE.endswith("Nothing was changed.")


def test_a_failed_update_that_restores_keeps_nothing():
    fake = Fake(web_attrs(), fail={"create"})
    out = update(fake)
    assert out.rollback_container is None and out.new_container_id is None


def test_a_failed_update_that_cannot_rename_back_still_names_the_kept_copy():
    fake = Fake(web_attrs(), fail={"start_new", "remove_new"})
    out = update(fake)
    assert not out.ok and out.rollback_container == KEPT
    assert out.new_container_id == "b" * 64 and out.restart_policy == POLICY
    fake = Fake(web_attrs(), fail={"create", ("rename", KEPT, "web")})
    out = update(fake)
    assert out.rollback_container == KEPT and out.new_container_id is None
