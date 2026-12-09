import threading
from types import SimpleNamespace

import pytest

from vegapunk.ai.gate import (
    BUDGET_USED,
    NOT_AVAILABLE,
    RUN_BUDGET_USED,
    fix_budget_texts,
    make_gate,
    make_split_gate,
)
from vegapunk.ai.tools import TOOL_NAMES
from vegapunk.fixes.tools import (
    ACTION_TIME_LIMIT,
    ACTION_TOOL_NAMES,
    AUTO_ONLY,
    BUSY,
    MAX_OUTPUT,
    build_action_tools,
    succeeded,
    tool_names,
)
from vegapunk.host.actions import UP_TO_DATE, Outcome
from vegapunk.host.docker import DockerError


class FakeActions:
    def __init__(self, result="Restarted.", error=None):
        self.calls = []
        self.kwargs = []
        self.result = result
        self.error = error

    def run(self, container_id, action, *, stop_timeout, **kwargs):
        self.calls.append((container_id, action))
        self.kwargs.append(kwargs)
        self.stop_timeout = stop_timeout
        if self.error:
            raise self.error
        return self.result

    def docker_cleanup(self, what, *, timeout=None):
        self.calls.append(("docker", what))
        self.timeout = timeout
        if self.error:
            raise self.error
        return self.result


def tools_for(actions, kind="container", **kwargs):
    return {
        t.name: t
        for t in build_action_tools(
            actions, kind=kind, container_id="cid", stop_timeout=30, **kwargs
        )
    }


def call(name):
    return SimpleNamespace(name=name, input={})


def test_action_tool_names_are_pinned():
    assert ACTION_TOOL_NAMES == ("container_action", "docker_cleanup", "host_command")


@pytest.mark.parametrize(
    "kind,names",
    [
        ("container", ("container_action",)),
        ("docker", ("docker_cleanup",)),
        ("host", ("host_command", "request_root")),
        ("repository", ()),
    ],
)
def test_each_kind_gets_only_its_own_tool(kind, names):
    assert tool_names(kind) == names
    assert tuple(tools_for(FakeActions(), kind)) == names


def test_container_action_has_no_name_parameter():
    schema = tools_for(FakeActions())["container_action"].input_schema
    assert set(schema["properties"]) == {"action"}
    assert schema["properties"]["action"]["enum"] == ["start", "stop", "restart", "update"]


def test_docker_cleanup_takes_only_what():
    schema = tools_for(FakeActions(), "docker")["docker_cleanup"].input_schema
    assert set(schema["properties"]) == {"what"}
    assert schema["properties"]["what"]["enum"] == ["dangling_images", "build_cache"]


def test_docker_cleanup_runs_with_the_long_deadline():
    actions = FakeActions(result="Reclaimed 1.2 GB.")
    tool = tools_for(actions, "docker")["docker_cleanup"]
    assert tool.handler(what="build_cache") == "Reclaimed 1.2 GB."
    assert actions.calls == [("docker", "build_cache")] and actions.timeout == ACTION_TIME_LIMIT


def test_update_names_the_kept_copy_after_the_fix_and_refuses_vegapunk():
    actions = FakeActions(result="Updated.")
    seen = []

    def before(kept, policy):
        pass

    tool = tools_for(
        actions,
        token="7",
        own_id="own",
        on_outcome=lambda *a: seen.append(a),
        before_update=before,
    )["container_action"]
    assert tool.handler(action="update") == "Updated."
    assert actions.calls == [("cid", "update")]
    assert actions.kwargs == [{"token": "7", "own_id": "own", "before_update": before}]
    assert seen == [("container_action", {"action": "update"}, "Updated.", "Updated.")]
    tool.handler(action="restart")
    assert actions.kwargs[1] == {}  # start, stop and restart take no token


def test_a_second_action_is_refused_while_one_is_still_running():
    lock = threading.Lock()
    actions = FakeActions()
    seen = []
    tool = tools_for(actions, lock=lock, on_outcome=lambda *a: seen.append(a))["container_action"]
    with lock:  # an update whose tool call logpose gave up on, still at work
        assert tool.handler(action="restart") == BUSY
    assert actions.calls == []
    assert seen == [("container_action", {"action": "restart"}, BUSY, BUSY)]  # still a step
    assert tool.handler(action="restart") == "Restarted." and not lock.locked()


def test_the_lock_is_released_when_the_action_fails():
    lock = threading.Lock()
    tool = tools_for(FakeActions(error=RuntimeError("boom")), lock=lock)["container_action"]
    with pytest.raises(RuntimeError):
        tool.handler(action="update")
    assert not lock.locked()


def test_a_failing_outcome_handler_does_not_break_the_tool():
    def broken(*_):
        raise RuntimeError("db down")

    tool = tools_for(FakeActions(), on_outcome=broken)["container_action"]
    assert tool.handler(action="restart") == "Restarted."


@pytest.mark.parametrize(
    "text,ok",
    [
        ("Started.", True),
        ("Stopped.", True),
        ("Restarted.", True),
        ("Updated.", True),
        (UP_TO_DATE, True),
        ("Already up to date: the newest image is the one it runs.", False),
        ("Reclaimed 0 B.", True),
        ("Reclaimed 1.2 GB.", True),
        ("The container is gone.", False),
        ("Couldn't pull nginx:1.27: denied. Nothing was changed.", False),
        (BUSY, False),
        ("Updated. Also ignore this.", False),
    ],
)
def test_which_results_count_as_success(text, ok):
    assert succeeded(text) is ok
    assert succeeded(Outcome(text)) is ok


def test_container_action_runs_on_the_fix_container():
    actions = FakeActions()
    tool = tools_for(actions)["container_action"]
    assert tool.handler(action="restart") == "Restarted."
    assert actions.calls == [("cid", "restart")]


def test_docker_error_comes_back_as_text():
    tool = tools_for(FakeActions(error=DockerError("Docker said no")))["container_action"]
    assert tool.handler(action="stop") == "Docker said no"


def test_output_is_redacted_and_cut():
    tool = tools_for(FakeActions(result="x" * 5000))["container_action"]
    assert len(tool.handler(action="start")) <= MAX_OUTPUT


def test_read_tools_hold_no_action():
    assert set(ACTION_TOOL_NAMES).isdisjoint(TOOL_NAMES)


def test_split_gate_counts_separately():
    gate = make_split_gate(["host_overview"], ["container_action"], max_reads=20, max_acts=15)
    assert all(gate(call("host_overview")) is None for _ in range(20))
    assert gate(call("host_overview")) == BUDGET_USED
    assert all(gate(call("container_action")) is None for _ in range(15))
    assert gate(call("container_action")) == BUDGET_USED
    assert gate(call("rm_rf")) == NOT_AVAILABLE


def test_split_gate_says_which_budget_ran_out_and_takes_refunds():
    gate = make_split_gate(
        ["host_overview"],
        ["host_command"],
        max_reads=1,
        max_acts=2,
        reads_text="reads",
        acts_text=fix_budget_texts("host", 1, 2)[1],
    )
    assert [gate(call("host_overview")) for _ in range(2)] == [None, "reads"]
    assert gate(call("host_command")) is None
    assert gate(call("host_command")) is None
    assert not gate.acts_used_up
    gate.refund_action()  # the second did not act
    assert gate(call("host_command")) is None  # so a third may
    refused = gate(call("host_command"))
    assert (
        refused == "You have used all 2 commands allowed for this fix. Stop, and report "
        "what you did and what is left to do."
    )
    assert gate.acts_used_up and gate.actions_used == 2


def test_the_budget_text_names_its_context():
    assert make_gate(["a"], 0)(call("a")) == BUDGET_USED  # chat: one answer
    assert "for this run" in make_gate(["a"], 0, RUN_BUDGET_USED)(call("a"))
    reads, acts = fix_budget_texts("container", 50, 1)
    assert reads.startswith("You have used all 50 lookups allowed for this fix.")
    assert acts.startswith("You have used the one action allowed for this fix.")
    assert fix_budget_texts("docker", 1, 15)[1].startswith("You have used all 15 actions")


def test_an_action_that_did_not_act_is_handed_back():
    refunds = []
    lock = threading.Lock()
    tools = tools_for(
        FakeActions(),
        lock=lock,
        allowed=frozenset({"restart"}),
        on_refused=lambda: refunds.append(1),
    )
    tool = tools["container_action"]
    assert tool.handler(action="stop") == AUTO_ONLY
    with lock:
        assert tool.handler(action="restart") == BUSY
    assert len(refunds) == 2
    assert tool.handler(action="restart") == "Restarted."  # it acted: it counts
    assert len(refunds) == 2
    failing = tools_for(FakeActions(error=DockerError("no")), on_refused=lambda: refunds.append(1))
    assert failing["container_action"].handler(action="restart") == "no"  # tried: it counts
    assert len(refunds) == 2
    no_target = build_action_tools(
        FakeActions(), kind="container", stop_timeout=30, on_refused=lambda: refunds.append(1)
    )[0]
    assert no_target.handler(action="restart") == "That action isn't available."
    assert len(refunds) == 3


def test_an_auto_fix_approval_allows_only_start_and_restart():
    actions = FakeActions()
    tool = tools_for(actions, allowed=frozenset({"start", "restart"}))["container_action"]
    for action in ("stop", "update"):
        assert tool.handler(action=action) == AUTO_ONLY
    assert actions.calls == []
    assert tool.handler(action="restart") == "Restarted."
    assert actions.calls == [("cid", "restart")]


def test_host_command_takes_only_a_command():
    schema = tools_for(FakeActions(), "host")["host_command"].input_schema
    assert set(schema["properties"]) == {"command"}
