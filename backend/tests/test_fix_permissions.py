import pytest

from vegapunk.fixes.permissions import (
    AUTO_ONLY,
    BUSY,
    approvability,
    load_level,
    main_action,
    ran_actions,
    save_level,
    start_restart_only,
)


def test_default_is_ask_first(conn):
    assert load_level(conn) == "ask_first"


@pytest.mark.parametrize("level", ["observe_only", "ask_first", "auto_fix"])
def test_save_and_load(conn, level):
    save_level(conn, level)
    assert load_level(conn) == level


def test_unknown_level_is_refused(conn):
    with pytest.raises(ValueError):
        save_level(conn, "anything")
    assert load_level(conn) == "ask_first"


def test_a_missing_row_reads_as_the_default_and_is_written_back(conn):
    conn.execute("DELETE FROM agent_settings")
    conn.commit()
    assert load_level(conn) == "ask_first"
    save_level(conn, "auto_fix")
    assert load_level(conn) == "auto_fix"


@pytest.mark.parametrize(
    "prompt",
    [
        "Restart `web` and check it answers.",
        "Start `web` again; it exited.",
        "Restarting web should clear the stuck worker.",
    ],
)
def test_start_and_restart_read_as_auto_fixable(prompt):
    assert start_restart_only({"kind": "container", "summary": "", "prompt": prompt})


@pytest.mark.parametrize(
    "prompt",
    [
        "Stop `web`.",
        "Restart `web`, and if it fails stop it.",
        "Update `web` to the newest image.",
        "Pull the image and recreate `web`.",
        "Check `web` and report.",
    ],
)
def test_anything_more_or_less_asks(prompt):
    assert not start_restart_only({"kind": "container", "summary": "", "prompt": prompt})


def test_only_container_fixes_are_auto_fixable():
    fix = {"kind": "docker", "summary": "", "prompt": "Restart the clean-up."}
    assert not start_restart_only(fix)


@pytest.mark.parametrize(
    ("level", "words"),
    [
        ("observe_only", "Observe only"),
        ("ask_first", "Ask first"),
        ("auto_fix", "Auto-fix"),
    ],
)
def test_approvability_says_what_the_level_allows(level, words):
    text = approvability(level)
    assert words in text and "\n" not in text
    assert text.endswith("Repository fixes can't be approved yet.")


def test_approvability_differs_by_level():
    texts = {approvability(lv) for lv in ("observe_only", "ask_first", "auto_fix")}
    assert len(texts) == 3
    assert "starts or restarts" in approvability("auto_fix")


@pytest.mark.parametrize(
    ("summary", "prompt", "action"),
    [
        ("Restart `web` and check it.", "", "restart"),
        ("Start `web` again.", "", "start"),
        ("Stop `web`.", "", "stop"),
        ("Pull the newest image and recreate `web`.", "", "update"),
        ("Stop it, then start it.", "", "stop"),
        ("Update web to the latest image", "Pull it, then make sure it started", "update"),
        ("Restart web. If it is still stopped afterwards, report it", "", "restart"),
        ("Fix web", "Restart it.", "restart"),
        ("Remove dangling images.", "Clear the build cache.", "dangling_images"),
        ("Look at the logs.", "", None),
    ],
)
def test_main_action_is_the_first_the_summary_names_else_the_prompt(summary, prompt, action):
    assert main_action({"kind": "container", "summary": summary, "prompt": prompt}) == action


def test_ran_actions_skip_refused_calls_and_other_tools():
    steps = [
        {"tool": "container_details", "input": "{}", "output": "x"},
        {"tool": "container_action", "input": '{"action":"restart"}', "output": "ok"},
        {"tool": "container_action", "input": '{"action":"stop"}', "output": AUTO_ONLY},
        {"tool": "container_action", "input": '{"action":"update"}', "output": BUSY + " more"},
        {"tool": "container_action", "input": '{"action":"restart"}', "output": "again"},
        {"tool": "docker_cleanup", "input": '{"what":"build_cache"}', "output": "Reclaimed 1 GB."},
        {"tool": "container_action", "input": "not json", "output": "x"},
    ]
    assert ran_actions(steps) == ["restart", "build_cache"]
