"""The agent's permission level: how much it may do without the administrator's approval.

One row in `agent_settings` (migration 0021). `observe_only`: fixes are proposed and read,
never approved. `ask_first`: every fix waits for approval. `auto_fix`: a container fix that
only starts or restarts runs on its own; everything else still asks.
"""

import json
import re
import sqlite3
from typing import Literal

from vegapunk.db import transaction

Level = Literal["observe_only", "ask_first", "auto_fix"]
LEVELS: tuple[Level, ...] = ("observe_only", "ask_first", "auto_fix")
DEFAULT: Level = "ask_first"


def load_level(conn: sqlite3.Connection) -> Level:
    row = conn.execute("SELECT permission_level FROM agent_settings WHERE id = 1").fetchone()
    level = row["permission_level"] if row else None
    return level if level in LEVELS else DEFAULT


def save_level(conn: sqlite3.Connection, level: Level) -> None:
    if level not in LEVELS:
        raise ValueError(f"Unknown permission level: {level!r}")
    with transaction(conn):
        conn.execute(
            "INSERT INTO agent_settings (id, permission_level) VALUES (1, ?) "
            "ON CONFLICT (id) DO UPDATE SET permission_level = excluded.permission_level",
            (level,),
        )


LABELS: dict[Level, str] = {
    "observe_only": "Observe only",
    "ask_first": "Ask first",
    "auto_fix": "Auto-fix",
}
# The actions an Auto-fix approval allows. Everything else always asks.
AUTO_ACTIONS = frozenset({"start", "restart"})
_ASKS_MORE = re.compile(
    r"\b(stop|stops|stopped|stopping|update|updates|updated|updating|upgrade|pull|recreate|"
    r"remove|delete|prune|clean|cleanup|roll ?back|kill)\b",
    re.IGNORECASE,
)
_RESTART = r"\brestart(?:s|ed|ing)?\b"
_START = r"\bstart(?:s|ed|ing)?\b"  # not "restart": \b cannot fall inside the word
_STARTS = re.compile(f"{_START}|{_RESTART}", re.IGNORECASE)  # start_restart_only: either


def start_restart_only(fix: dict) -> bool:
    """Whether a fix reads as only starting or restarting its container: the fixes Auto-fix
    approves on its own. A guess from the prompt that only decides whether to ask; the fix's
    tool refuses any other action, whatever the prompt says."""
    if fix.get("kind") != "container":
        return False
    text = f"{fix.get('summary') or ''}\n{fix.get('prompt') or ''}"
    return bool(_STARTS.search(text)) and not _ASKS_MORE.search(text)


_REPOSITORY = "Repository fixes can't be approved yet."
_APPROVABILITY: dict[Level, str] = {
    "observe_only": (
        "Agent permission level: Observe only. Nothing can be approved, so a fix you propose "
        "is only shown to the administrator. " + _REPOSITORY
    ),
    "ask_first": (
        "Agent permission level: Ask first. Every fix waits for the administrator's approval. "
        + _REPOSITORY
    ),
    "auto_fix": (
        "Agent permission level: Auto-fix. A container fix that only starts or restarts "
        "approves itself; stopping, updating, cleaning up and host fixes always wait for the "
        "administrator. " + _REPOSITORY
    ),
}
AUTO_APPROVED = "Approved by Auto-fix: only start and restart will run."


def approvability(level: Level) -> str:
    """One fixed line for the agent: what the permission level lets be approved, so it
    proposes only what can be."""
    return _APPROVABILITY.get(level, _APPROVABILITY[DEFAULT])


_ACTION_WORDS = {
    "restart": re.compile(_RESTART, re.IGNORECASE),
    "start": re.compile(_START, re.IGNORECASE),
    "stop": re.compile(r"\bstop(?:s|ped|ping)?\b", re.IGNORECASE),
    "update": re.compile(r"\b(?:updat|upgrad|pull|recreat)", re.IGNORECASE),
    "dangling_images": re.compile(r"\bdangling\b", re.IGNORECASE),
    "build_cache": re.compile(r"\bbuild[ -]cache\b", re.IGNORECASE),
}


# What an action tool answers when it refuses a call: the action was never tried.
BUSY = (
    "Another action is still running. Check the container with the read tools before trying again."
)
NOT_AVAILABLE = "That action isn't available."
AUTO_ONLY = (
    "This fix was approved by Auto-fix, which may only start or restart. Stopping and "
    "updating always ask: say so in your report."
)
REFUSALS = (BUSY, NOT_AVAILABLE, AUTO_ONLY)


def main_action(fix: dict) -> str | None:
    """The one action a fix is about: the first its summary names, else the first its prompt
    names. "Update web, then make sure it started" is an update, and "Restart web; if it is
    still stopped, say so" a restart. A guess that only informs (the repeat note, history)."""
    for text in (fix.get("summary") or "", fix.get("prompt") or ""):
        found = [(m.start(), name) for name, p in _ACTION_WORDS.items() if (m := p.search(text))]
        if found:
            return min(found)[1]
    return None


def ran_actions(steps) -> list[str]:
    """The actions a fix's steps tried, in order and once each: the `action` or `what` of a
    `container_action` or `docker_cleanup` step's JSON input. A call the tool refused (busy,
    not available, or beyond Auto-fix) was never tried and is left out."""
    out: list[str] = []
    for step in steps:
        if step["tool"] not in ("container_action", "docker_cleanup"):
            continue
        if any(str(step["output"] or "").startswith(r) for r in REFUSALS):
            continue
        try:
            args = json.loads(step["input"])
        except ValueError:
            continue
        word = args.get("action") or args.get("what") if isinstance(args, dict) else None
        if isinstance(word, str) and word in _ACTION_WORDS and word not in out:
            out.append(word)
    return out
