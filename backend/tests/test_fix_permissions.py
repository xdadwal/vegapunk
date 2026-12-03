import pytest

from vegapunk.fixes.permissions import (
    approvability,
    fix_actions,
    load_level,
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
    ("text", "actions"),
    [
        ("Restart `web` and check it.", {"restart"}),
        ("Start `web` again.", {"start"}),
        ("Stop `web`.", {"stop"}),
        ("Pull the newest image and recreate `web`.", {"update"}),
        ("Stop it, then start it.", {"stop", "start"}),
        ("Look at the logs.", set()),
    ],
)
def test_fix_actions_read_the_text_keeping_restart_and_start_apart(text, actions):
    assert fix_actions({"kind": "container", "summary": "", "prompt": text}) == actions


def test_fix_actions_for_a_docker_cleanup():
    fix = {
        "kind": "docker",
        "summary": "Remove dangling images.",
        "prompt": "Clear the build cache.",
    }
    assert fix_actions(fix) == {"dangling_images", "build_cache"}
