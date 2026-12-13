"""The agent's prompts: stored only when edited, used exactly as written, with the data the
code adds still after them."""

import dataclasses
from datetime import UTC, datetime

import pytest

from vegapunk.ai.prompt import (
    build_fix_prompt,
    build_investigation_prompt,
    build_proposal_prompt,
    build_system_prompt,
)
from vegapunk.ai.prompts_store import (
    DEFAULT_PROMPTS,
    MAX_PROMPT,
    PROMPT_HINTS,
    PROMPT_KEYS,
    Prompts,
    edited_keys,
    load_prompts,
    save_prompts,
)
from vegapunk.db import connect, migrate
from vegapunk.fixes import propose
from vegapunk.watch import investigate
from vegapunk.watch.rules import Signal

NOW = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
DEFAULTS = Prompts.defaults()
HOST = {"hostname": "nas-01", "os": "Debian"}
FINDING = {"title": "Web is stuck", "subject": "web", "diagnosis": "It hangs."}
FIX = {"target_name": "web", "prompt": "Restart web."}
ODD = "\n  \"quotes\" 'single' \\back\\slash {subject} {0} {} %s café ✓ 😀\r\n\ttabs  \n"


@pytest.fixture
def db(tmp_path):
    conn = connect(tmp_path / "v.db")
    migrate(conn)
    yield conn
    conn.close()


def test_the_keys_hints_and_defaults():
    assert PROMPT_KEYS == (
        "about_host",
        "web",
        "chat",
        "check",
        "check_request_daily",
        "check_request_focus",
        "check_answer",
        "propose",
        "propose_request",
        "propose_answer",
        "fix",
        "fix_request",
        "title",
    )
    assert set(PROMPT_HINTS) == set(DEFAULT_PROMPTS) == set(PROMPT_KEYS)
    assert all(PROMPT_HINTS[k].strip() for k in PROMPT_KEYS)
    assert DEFAULT_PROMPTS["about_host"] == ""
    assert all(DEFAULT_PROMPTS[k] for k in PROMPT_KEYS if k != "about_host")
    assert "{subject}" in DEFAULT_PROMPTS["check_request_focus"]
    assert all(len(DEFAULT_PROMPTS[k]) <= MAX_PROMPT for k in PROMPT_KEYS)


def test_nothing_stored_means_the_defaults(db):
    assert load_prompts(db) == DEFAULTS
    assert edited_keys(db) == set()


def test_save_keeps_only_what_differs_from_the_default(db):
    prompts = save_prompts(db, {"chat": "Be terse.", "fix": DEFAULT_PROMPTS["fix"]}, NOW)
    assert prompts.chat == "Be terse." and prompts.fix == DEFAULT_PROMPTS["fix"]
    assert edited_keys(db) == {"chat"}
    row = db.execute("SELECT * FROM agent_prompts").fetchone()
    assert (row["key"], row["updated_at"]) == ("chat", NOW.isoformat())

    prompts = save_prompts(db, {"chat": DEFAULT_PROMPTS["chat"]}, NOW)  # the default: reset
    assert prompts == DEFAULTS and edited_keys(db) == set()
    save_prompts(db, {"title": "Name it."}, NOW)
    assert save_prompts(db, {"title": None}, NOW) == DEFAULTS  # None resets too


@pytest.mark.parametrize("text", [ODD, "", "x" * MAX_PROMPT, "é" * MAX_PROMPT])
def test_any_text_is_stored_and_read_back_exactly(db, text):
    save_prompts(db, {"check": text, "about_host": text}, NOW)
    loaded = load_prompts(db)
    assert loaded.check == text and loaded.about_host == text


def test_too_long_or_unknown_is_refused_and_nothing_is_written(db):
    with pytest.raises(ValueError, match="20,000 characters"):
        save_prompts(db, {"chat": "ok", "check": "x" * (MAX_PROMPT + 1)}, NOW)
    with pytest.raises(ValueError, match="no prompt called"):
        save_prompts(db, {"chat": "ok", "secret": "x"}, NOW)
    with pytest.raises(ValueError, match="must be text"):
        save_prompts(db, {"chat": 3}, NOW)  # type: ignore[dict-item]
    assert edited_keys(db) == set()


def test_an_unknown_stored_key_is_ignored(db):
    db.execute("INSERT INTO agent_prompts VALUES ('old_key', 'x', 'now')")
    db.commit()
    assert load_prompts(db) == DEFAULTS and edited_keys(db) == set()


def with_(**changes) -> Prompts:
    return dataclasses.replace(DEFAULTS, **changes)


# ---- each prompt changes its own output, and the data still follows it
def test_the_chat_prompt(monkeypatch):
    edited = build_system_prompt(HOST, with_(chat="CHAT RULES"), FINDING)
    assert edited.startswith("CHAT RULES\n\nHost: nas-01 (Debian)\n\n")
    assert "Web is stuck" in edited and DEFAULT_PROMPTS["chat"] not in edited


def test_the_check_prompt():
    edited = build_investigation_prompt(
        HOST, with_(check="CHECK RULES"), focus_summary="CPU high.", open_subjects=["db"]
    )
    assert edited.startswith("CHECK RULES\n\nHost: nas-01 (Debian)\n\n")
    assert "CPU high." in edited and "`db`" in edited and "How to do this check" not in edited


def test_the_propose_prompt():
    edited = build_proposal_prompt(HOST, with_(propose="PROPOSE RULES"), FINDING)
    assert edited.startswith("PROPOSE RULES\n\nHost: nas-01 (Debian)\n\n")
    assert "Web is stuck" in edited and "How to propose this fix" not in edited


def test_the_fix_prompt():
    edited = build_fix_prompt(HOST, with_(fix="FIX RULES"), FINDING, FIX)
    assert edited.startswith("FIX RULES\n\nHost: nas-01 (Debian)\n\n")
    assert edited.endswith("Restart web.")
    assert "Web is stuck" in edited and "How to carry out this fix" not in edited


def test_about_host_goes_into_every_task():
    prompts = with_(about_host="  Media lives on tank.\n")
    told = "Instructions from the administrator about this host:\nMedia lives on tank."
    assert told in build_system_prompt(None, prompts)
    assert told in build_investigation_prompt(None, prompts)
    assert told in build_proposal_prompt(None, prompts, FINDING)
    assert told in build_fix_prompt(None, prompts, FINDING, FIX)
    assert "Instructions from" not in build_system_prompt(None, with_(about_host=" \n "))


def test_web_prompt_only_when_on():
    text = DEFAULTS.web
    assert "Searching the web" in text
    assert "Searching the web" not in build_system_prompt(None, DEFAULTS)
    assert "Searching the web" not in build_investigation_prompt(None, DEFAULTS)
    assert "Searching the web" not in build_proposal_prompt(None, DEFAULTS, FINDING)
    assert text in build_system_prompt(None, DEFAULTS, web=True)
    assert text in build_investigation_prompt(None, DEFAULTS, web=True)
    assert text in build_proposal_prompt(None, DEFAULTS, FINDING, web=True)
    assert text not in build_fix_prompt(None, DEFAULTS, FINDING, FIX)
    # after the main text and the about-host section
    told = build_system_prompt(None, with_(about_host="Media."), web=True)
    assert told.index("Instructions from") < told.index("Searching the web")


def test_web_prompt_editable():
    assert "WEB RULES" in build_system_prompt(None, with_(web="WEB RULES"), web=True)
    assert "Searching the web" not in build_system_prompt(None, with_(web="WEB RULES"), web=True)
    empty = with_(chat="", check="", propose="", web=" \n ")
    assert build_system_prompt(None, empty, web=True) == ""
    assert build_investigation_prompt(None, empty, web=True) == ""


def test_an_empty_prompt_leaves_only_the_data():
    empty = with_(chat="", check="", propose="", fix="")
    assert build_system_prompt(None, empty) == ""
    assert build_system_prompt(HOST, empty) == "Host: nas-01 (Debian)"
    assert build_investigation_prompt(HOST, empty) == "Host: nas-01 (Debian)"
    assert build_proposal_prompt(None, empty, FINDING).startswith("The administrator asked")
    assert build_fix_prompt(None, empty, FINDING, FIX).startswith("The administrator approved")


def test_unusual_text_is_used_exactly():
    assert build_system_prompt(None, with_(chat=ODD)) == ODD
    assert build_investigation_prompt(None, with_(check=ODD)) == ODD
    long = "y" * MAX_PROMPT
    assert build_system_prompt(None, with_(chat=long)) == long


def test_the_requests():
    signal = Signal("container:db:restarts", "restart_loop", "db", "Restarted.")
    prompts = with_(
        check_request_daily="DAILY",
        check_request_focus="FOCUS on {subject}, {subject}! {0} {} \\n",
        check_answer="ANSWER",
        propose_request="PROPOSE",
        propose_answer="SHAPE",
    )
    assert investigate.request_for(None, prompts) == "DAILY"
    assert investigate.request_for(signal, prompts) == "FOCUS on db, db! {0} {} \\n"
    assert investigate.request_for(signal, with_(check_request_focus="")) == ""
    assert (
        investigate.request_for(signal, DEFAULTS)
        == "Look into what the rule saw (subject `db`) now."
    )
    assert propose.REQUEST == DEFAULTS.propose_request
    assert propose.ANSWER_REQUEST == DEFAULTS.propose_answer
    assert investigate.ANSWER_REQUEST == DEFAULTS.check_answer


def test_the_chat_default_says_a_stored_pointer_is_unread():
    from vegapunk.ai.prompts_store import DEFAULT_PROMPTS

    chat = " ".join(DEFAULT_PROMPTS["chat"].split())
    assert "Call recall_tool_output with its id before you quote or describe it" in chat
    assert "never fill in what it said" in chat
