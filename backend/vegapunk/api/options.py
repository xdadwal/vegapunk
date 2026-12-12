"""The settings file as the Settings page edits it: every option with its value and bounds."""

from datetime import timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from vegapunk.api.security import AppHeader
from vegapunk.auth.admin import Admin
from vegapunk.auth.routes import require_admin
from vegapunk.options.schema import format_duration
from vegapunk.options.store import InvalidOptions, OptionStore, StaleFile

router = APIRouter(prefix="/api/options")
Admin_ = Annotated[Admin, Depends(require_admin)]

GROUP_TITLES = {
    "rules": "Problems",
    "investigations": "Investigations",
    "chat": "Chat",
    "checks": "Checks and investigations",
    "fixes": "Fixes",
    "tools": "Agent tools",
    "context": "Model context (logpose)",
    "titles": "Chat titles",
    "capture": "Data kept",
    "github": "GitHub",
    "web": "Web search",
    "sign_in": "Sign-in",
}


class OptionsIn(BaseModel):
    changes: dict[str, Any]
    version: str


def _shown(type_: str, value: Any) -> Any:
    """A duration in the file's own form ("6h"); the store gives whole seconds."""
    if type_ == "duration" and isinstance(value, int | float):
        return format_duration(timedelta(seconds=int(value)))
    return value


def options_payload(store: OptionStore) -> dict:
    status = store.status()
    groups: dict[str, dict] = {}
    for o in status["options"]:
        t = o["type"]
        group = groups.setdefault(
            o["group"],
            {"key": o["group"], "title": GROUP_TITLES.get(o["group"], o["group"]), "options": []},
        )
        group["options"].append(
            {
                "key": o["key"],
                "name": o["key"].split(".", 1)[1],
                "type": t,
                "value": _shown(t, o["value"]),
                "default": _shown(t, o["default"]),
                "min": _shown(t, o["min"]),
                "max": _shown(t, o["max"]),
                "unit": o["unit"],
                "hint": o["hint"],
                "locked_by_env": o["locked"],
                "env": o["env"],
                "logpose": o["logpose"],
            }
        )
    return {
        "path": status["path"],
        "version": status["version"],
        "error": status["error"],
        "warnings": status["warnings"],
        "groups": list(groups.values()),
    }


def _store(request: Request) -> OptionStore:
    return request.app.state.options


@router.get("")
def get_options(request: Request, _: Admin_) -> dict:
    return options_payload(_store(request))


@router.put("")
def put_options(body: OptionsIn, request: Request, _: Admin_) -> dict:
    store = _store(request)
    try:
        store.save(body.changes, body.version)
    except InvalidOptions as e:
        raise HTTPException(422, detail=e.errors) from None
    except StaleFile as e:  # includes BrokenFile
        raise HTTPException(409, detail=str(e)) from None
    return options_payload(store)


@router.post("/overwrite", dependencies=[AppHeader])
def overwrite_options(request: Request, _: Admin_) -> dict:
    store = _store(request)
    store.overwrite()
    return options_payload(store)
