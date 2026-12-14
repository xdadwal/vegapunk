"""Every prompt and request the agent is given, byte for byte as it was before prompts could
be edited (captured in `golden_prompts.json`, with the markers' random values numbered), for
representative inputs. With the default prompts nothing the agent is told changes, except
one thing on purpose: in the `propose` and `fix` prompts the rules used to follow the finding,
and now the whole editable prompt comes first and the data the code adds follows it.

Regenerated on purpose on 2026-12-02 for the seven cases built from the `check`, `propose` and
`fix` defaults (check_bare, check_daily, check_focus, propose, propose_bare, fix, fix_bare),
when those defaults gained the update action and `docker` clean-up fixes, and again on
2026-12-03 for the same seven, when they gained host fixes (`host_command`). Every other case
is as it was.

Regenerated on purpose on 2026-12-04 for `propose` and `fix` alone, in their current form (rules
first), because a proposal and the executor now show the finding's evidence; the bare cases have
none and are as before.

Regenerated on purpose on 2026-12-04, in their current form, for the fourteen cases built from the
`chat`, `check`, `propose` and `fix` defaults (chat_bare, chat_host, chat_renamed_instructions,
chat_finding, chat_container, chat_about_host, chat_about_host_bare, check_bare, check_daily,
check_focus, propose, propose_bare, fix, fix_bare), when those defaults learned about earlier
fixes and history (the rules-first reordering is now part of the golden text, so the old
transform is gone). Every other case is as it was.

Regenerated on purpose on 2026-12-04 for `propose`, `propose_bare`, `fix` and `fix_bare`, when the
`fix` default told the agent to use `request_root` and never `sudo`, and the `propose` default
stopped saying host fixes run as root.

Regenerated on purpose on 2026-12-04 (host commands as the configured user) for check_bare,
check_daily and check_focus, when the `check` default stopped saying host fixes run as root.

Regenerated on purpose on 2026-12-05 for check_bare, check_daily, check_focus, propose and
propose_bare, when the `check` and `propose` defaults said that host commands run as root when
Vegapunk itself does (what needs root is asked for only otherwise).

Regenerated on purpose on 2026-12-06 for the fourteen cases built from the `chat`, `check`,
`propose` and `fix` defaults, when every time became UTC: they say tools give UTC, that text
inside a log line may be in another zone, and (for `fix`) that host commands print UTC.

Regenerated on purpose on 2026-12-09 for the seven cases built from the `chat` default (chat_bare,
chat_host, chat_renamed_instructions, chat_finding, chat_container, chat_about_host,
chat_about_host_bare), when it told the agent that a stored pointer is unread output to recall,
never to fill in.

Regenerated on purpose on 2026-12-10 for check_bare, check_daily, check_focus, propose,
propose_bare, fix and fix_bare, when the `fix` default said that approving a fix approves the
changes it describes (carry them out, never ask again; only root asks, through `request_root`),
and the `check` and `propose` defaults said to write a fix's prompt as instructions to carry out.

Regenerated on purpose on 2026-12-10 for check_bare, check_daily and check_focus, when the `check`
default told the agent to judge the fixes awaiting a verdict listed in its instructions and answer
in `verdicts`.

Regenerated on purpose on 2026-12-14 for the fourteen cases built from the `chat`, `check`,
`propose` and `fix` defaults, when the lines on what a linked repository offers and what is data
added pull requests.
"""

import dataclasses
import json
from itertools import count
from pathlib import Path

from vegapunk.ai import prompt as prompt_module
from vegapunk.ai.prompt import (
    build_fix_prompt,
    build_investigation_prompt,
    build_proposal_prompt,
    build_system_prompt,
    build_title_request,
)
from vegapunk.ai.prompts_store import Prompts
from vegapunk.watch import investigate
from vegapunk.watch.rules import Signal

GOLDEN = Path(__file__).with_name("golden_prompts.json")

HOST = {"hostname": "nas-01", "os": "TrueNAS SCALE"}
RENAMED = {"name": "Mac mini", "hostname": "docker-desktop", "os": "Docker Desktop"}
INSTRUCTIONS = "  Media lives on `tank`.\nBackups run at 2 AM.\n"
FINDING = {
    "id": 7,
    "key": "container:web:restarts",
    "subject": "web",
    "title": "Web keeps restarting",
    "diagnosis": "It runs out of memory and is killed.",
    "suggested_fix": "Raise its memory limit.",
    "status": "open",
    "trigger": "watch",
    "first_seen_at": "2026-11-27T13:44:00Z",
    "last_seen_at": "2026-11-27T15:12:00Z",
    "resolved_at": None,
    "reviewed_at": None,
    "evidence": [
        {"source": "log", "text": "FATAL: out of memory", "at": "2026-11-27T15:11:58Z"},
        {"source": "metric", "text": "Memory at 99% for 10 min", "at": None},
    ],
}
CONTAINER = {
    "name": "web",
    "image": "nginx:1.27",
    "state": "running",
    "health": "unhealthy",
    "restart_count": 3,
    "started_at": "2026-11-27T13:00:00Z",
    "removed": False,
}
FIX = {"target_name": "web", "prompt": "Restart `web`, then check it stays up for a minute."}
SIGNAL = Signal("container:web:restarts", "restart_loop", "web", "Restarted 4 times in 12 min.")


def _cases(instructions_of):
    """name -> a function that builds it. `instructions_of(text)` turns the administrator's
    host instructions into what the builders take."""
    none, some = instructions_of(""), instructions_of(INSTRUCTIONS)
    return {
        "chat_bare": lambda: build_system_prompt(None, none),
        "chat_host": lambda: build_system_prompt(HOST, none),
        "chat_renamed_instructions": lambda: build_system_prompt(RENAMED, some),
        "chat_finding": lambda: build_system_prompt(HOST, some, FINDING),
        "chat_container": lambda: build_system_prompt(HOST, some, None, CONTAINER),
        "chat_about_host": lambda: build_system_prompt(HOST, some, None, None, True),
        "chat_about_host_bare": lambda: build_system_prompt(None, none, None, None, True),
        "check_bare": lambda: build_investigation_prompt(None, none),
        "check_daily": lambda: build_investigation_prompt(HOST, some, open_subjects=["db", "host"]),
        "check_focus": lambda: build_investigation_prompt(
            HOST, some, focus_summary=" Restarted 4 times in 12 min. ", open_subjects=["web"]
        ),
        "propose": lambda: build_proposal_prompt(HOST, some, FINDING),
        "propose_bare": lambda: build_proposal_prompt(None, none, {"title": "T"}),
        "fix": lambda: build_fix_prompt(HOST, some, FINDING, FIX),
        "fix_bare": lambda: build_fix_prompt(None, none, {"title": "T"}, {}),
        "title_rules": lambda: none.title,
        "title_request": lambda: build_title_request("Why is `web` slow?", "Its CPU was 99%."),
        "check_request_daily": lambda: investigate.request_for(None, none),
        "check_request_focus": lambda: investigate.request_for(SIGNAL, none),
        "check_answer": lambda: none.check_answer,
        "propose_request": lambda: none.propose_request,
        "propose_answer": lambda: none.propose_answer,
        "fix_request": lambda: none.fix_request,
    }


def _instructions(text: str) -> Prompts:
    """The default prompts, with the host instructions as the `about_host` prompt."""
    return dataclasses.replace(Prompts.defaults(), about_host=text)


def _render(monkeypatch=None) -> dict[str, str]:
    numbers = count(1)

    def token_hex(n: int) -> str:
        return f"{next(numbers):0{2 * n}x}"

    if monkeypatch is not None:
        monkeypatch.setattr(prompt_module.secrets, "token_hex", token_hex)
    return {name: build() for name, build in _cases(_instructions).items()}


def test_every_prompt_is_unchanged_with_the_defaults(monkeypatch):
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    rendered = _render(monkeypatch)
    assert rendered.keys() == golden.keys()
    for name, text in golden.items():
        assert rendered[name] == text, name
