"""A run's steps as a subject and a short phrase, to group them on the screen."""

import pytest

from vegapunk.ai.operator import step_parts


@pytest.mark.parametrize(
    ("name", "args", "parts"),
    [
        ("host_overview", {}, ("Host", "overview")),
        ("list_containers", {}, ("Host", "container list")),
        ("host_metrics", {"range": "24h"}, ("Host", "24 h metrics")),
        ("host_history", {"metric": "fs_pct", "range": "7d"}, ("Host", "7 d of filesystem use")),
        ("host_history", {"metric": "bogus"}, ("Host", "1 h of a reading")),
        ("container_details", {"name": "web"}, ("web", "details")),
        ("container_metrics", {"name": "web", "range": "30d"}, ("web", "30 d metrics")),
        ("container_logs", {"name": "web", "lines": 200}, ("web", "200 log lines")),
        ("repo_info", {"name": "web"}, ("web", "repository")),
        ("repo_pulls", {"name": "web"}, ("web", "pull requests")),
        ("repo_pull", {"name": "web", "number": 93}, ("web", "a pull request")),
        ("recall_tool_output", {"id": "x"}, (None, "earlier output")),
        ("container_action", {"action": "restart"}, (None, "restart")),
        ("something_new", {}, (None, "something_new")),
        ("container_logs", "not a dict", (None, "100 log lines")),
        (None, None, (None, "a tool")),
    ],
)
def test_step_parts(name, args, parts):
    assert step_parts(name, args) == parts
