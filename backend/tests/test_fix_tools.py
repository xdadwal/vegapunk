from types import SimpleNamespace

from vegapunk.ai.gate import BUDGET_USED, NOT_AVAILABLE, make_split_gate
from vegapunk.ai.tools import TOOL_NAMES
from vegapunk.fixes.tools import ACTION_TOOL_NAMES, MAX_OUTPUT, build_action_tools
from vegapunk.host.docker import DockerError


class FakeActions:
    def __init__(self, result="Restarted.", error=None):
        self.calls = []
        self.result = result
        self.error = error

    def run(self, container_id, action, *, stop_timeout):
        self.calls.append((container_id, action))
        self.stop_timeout = stop_timeout
        if self.error:
            raise self.error
        return self.result


def tools_for(actions):
    return {t.name: t for t in build_action_tools(actions, container_id="cid", stop_timeout=30)}


def call(name):
    return SimpleNamespace(name=name, input={})


def test_action_tool_names_are_pinned():
    assert ACTION_TOOL_NAMES == ("container_action",)
    assert tuple(tools_for(FakeActions())) == ACTION_TOOL_NAMES


def test_container_action_has_no_name_parameter():
    schema = tools_for(FakeActions())["container_action"].input_schema
    assert set(schema["properties"]) == {"action"}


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
