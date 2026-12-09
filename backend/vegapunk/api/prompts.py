"""The agent's prompts as the Prompts page edits them, and a preview of what the agent gets."""

from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from vegapunk.ai import history
from vegapunk.ai.history import Section
from vegapunk.ai.prompt import (
    build_fix_prompt,
    build_investigation_prompt,
    build_proposal_prompt,
    build_system_prompt,
    build_title_request,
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
from vegapunk.auth.admin import Admin
from vegapunk.auth.routes import Db, require_admin
from vegapunk.fixes.permissions import approvability

router = APIRouter(prefix="/api/prompts")
Admin_ = Annotated[Admin, Depends(require_admin)]

EXAMPLE_HOST = {"name": "homelab", "hostname": "homelab", "os": "Ubuntu 24.04"}
EXAMPLE_CONTAINER = {
    "name": "web",
    "image": "nginx:1.27",
    "state": "running",
    "health": None,
    "restart_count": 4,
    "started_at": "2026-12-02T09:00:00+00:00",
    "removed": False,
}
EXAMPLE_FINDING = {
    "title": "web keeps restarting",
    "subject": "web",
    "status": "open",
    "trigger": "watch",
    "diagnosis": "`web` restarted 4 times in the last hour; its log shows `worker exited`.",
    "suggested_fix": "Restart `web` and check that it stays up.",
    "evidence": [
        {"source": "metric", "text": "Restarted 4 times in the last hour.", "at": None},
        {"source": "log", "text": "worker exited with code 1", "at": "2026-12-02T09:58:12Z"},
    ],
}
# What the history sections look like, with made-up example lines in their real shape.
EXAMPLE_FIX_HISTORY = Section(
    "Fix history",
    history.FINDING_CAP,
    (
        "- container fix: Restart web. (failed, approved by you, ended 1 Dec)\n"
        "  Report: web started, then exited again after 4 seconds with code 1.\n"
        '  Step: container_action {"action":"restart"} -> worked: Restarted web.',
    ),
    "The log shows `worker exited` on every start since the image was updated on 1 Dec.",
)
EXAMPLE_CONTAINER_HISTORY = Section(
    "Container history",
    history.CONTAINER_CAP,
    (
        "- Finding: restart_loop, resolved, first seen 25 Nov, resolved 25 Nov",
        "- Fix: container restart, done, verified, 25 Nov",
    ),
)

EXAMPLE_FIX = {
    "kind": "container",
    "target_name": "web",
    "prompt": "Restart the container `web`, then check that it stays running.",
}
Task = Literal["chat", "check", "propose", "fix", "title"]


class PromptsIn(BaseModel):
    changes: dict[str, str | None]


class PreviewIn(BaseModel):
    task: Task
    texts: dict[str, str] = {}


def prompts_payload(conn) -> dict:
    prompts = load_prompts(conn)
    edited = edited_keys(conn)
    return {
        "items": [
            {
                "key": k,
                "text": getattr(prompts, k),
                "default": DEFAULT_PROMPTS[k],
                "edited": k in edited,
                "hint": PROMPT_HINTS[k],
                "max_length": MAX_PROMPT,
            }
            for k in PROMPT_KEYS
        ]
    }


@router.get("")
def get_prompts(conn: Db, _: Admin_) -> dict:
    return prompts_payload(conn)


@router.put("")
def put_prompts(body: PromptsIn, conn: Db, _: Admin_) -> dict:
    try:
        save_prompts(conn, body.changes, datetime.now(UTC))
    except ValueError as e:
        raise HTTPException(422, detail=str(e)) from None
    return prompts_payload(conn)


def _example(section: Section) -> str:
    return history.render_section(section, secret=None)


@router.post("/preview")
def preview(body: PreviewIn, conn: Db, _: Admin_) -> dict:
    """The prompt the agent would get for a task, built from the saved prompts with `texts`
    laid over them (nothing is saved) and fixed example data."""
    for key, text in body.texts.items():
        if key not in DEFAULT_PROMPTS:
            raise HTTPException(422, detail=f"There is no prompt called {key!r}.")
        if len(text) > MAX_PROMPT:
            raise HTTPException(422, detail=f"A prompt can be up to {MAX_PROMPT:,} characters.")
    saved = load_prompts(conn)
    p = Prompts(**{k: body.texts.get(k, getattr(saved, k)) for k in PROMPT_KEYS})
    host = EXAMPLE_HOST
    request: str | None = None
    match body.task:
        case "chat":
            system = build_system_prompt(
                host,
                p,
                finding=EXAMPLE_FINDING,
                container=EXAMPLE_CONTAINER,
                about_host=True,
                fixes=_example(EXAMPLE_FIX_HISTORY),
            )
        case "check":
            system = build_investigation_prompt(host, p, open_subjects=("web",))
            request = p.check_request_daily + "\n\n" + p.check_answer
        case "propose":
            system = build_proposal_prompt(
                host,
                p,
                EXAMPLE_FINDING,
                history=_example(EXAMPLE_CONTAINER_HISTORY),
                fixes=_example(EXAMPLE_FIX_HISTORY),
                approvable=approvability("ask_first"),
            )
            request = p.propose_request + "\n\n" + p.propose_answer
        case "fix":
            system = build_fix_prompt(
                host,
                p,
                EXAMPLE_FINDING,
                EXAMPLE_FIX,
                history=_example(EXAMPLE_CONTAINER_HISTORY),
                fixes=_example(EXAMPLE_FIX_HISTORY),
            )
            request = p.fix_request
        case _:
            system = p.title
            request = build_title_request(
                "Why does web keep restarting?", "Its log shows `worker exited` every few minutes."
            )
    return {"system": system, "request": request}
