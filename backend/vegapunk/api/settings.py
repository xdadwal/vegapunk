import asyncio
import logging
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from logpose import AuthError, ProviderError
from pydantic import BaseModel, StrictBool, StrictFloat, StrictInt

from vegapunk.ai import reasoning, store
from vegapunk.ai.probes import Busy, Probe
from vegapunk.ai.redact import scrub_secret
from vegapunk.api.queries import z
from vegapunk.auth.admin import Admin
from vegapunk.auth.routes import Db, require_admin
from vegapunk.capture.hosts import LOCAL_HOST_ID
from vegapunk.db import connect, transaction
from vegapunk.fixes import permissions
from vegapunk.host.files import ZONE

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/settings")
Admin_ = Annotated[Admin, Depends(require_admin)]

DEFAULT_BASE_URL = "https://api.openai.com/v1"
TEST_TIMEOUT = 15  # seconds
MAX_MODELS = 200


class AiIn(BaseModel):
    base_url: str
    model: str
    # Deprecated: the host instructions are the `about_host` prompt now (Prompts page).
    # Still accepted, and ignored, so a page that sends it is not refused.
    instructions: str = ""
    api_key: str | None = None
    remove_key: bool = False
    # The agent's on/off switch. Left out, it stays as it is.
    active: StrictBool | None = None
    # Optional prices per million tokens. Left out, they stay as they are; null clears one.
    price_in: StrictInt | StrictFloat | None = None
    price_out: StrictInt | StrictFloat | None = None
    # Thinking and effort for every run. Left out, they stay as they are; null is the
    # model's default. Checked against the fixed values, so nothing else can be sent.
    thinking: str | None = None
    effort: str | None = None


class TestIn(BaseModel):
    base_url: str
    api_key: str | None = None


class ThinkingIn(BaseModel):
    base_url: str
    model: str
    api_key: str | None = None


def _payload(conn, loaded: store.LoadedAi | None) -> dict:
    """The settings as the API shows them. The key itself is never part of this."""
    if loaded is None:
        return {
            "configured": False,
            "active": False,
            "base_url": DEFAULT_BASE_URL,
            "model": "",
            "instructions": "",
            "key_saved": False,
            "key_hint": None,
            "key_rejected_at": None,
            "key_unreadable": False,
            "models": None,
            "models_fetched_at": None,
            "price_in": None,
            "price_out": None,
            "thinking": None,
            "effort": None,
            "thinking_refused_at": None,
            "capabilities": None,
        }
    kept = store.load_models(conn, loaded.config.base_url)
    measured = store.load_capabilities(conn, loaded.config.base_url, loaded.config.model)
    return {
        "configured": True,
        # Off: the provider's settings are kept, and nothing is asked of it.
        "active": loaded.active,
        "base_url": loaded.config.base_url,
        "model": loaded.config.model,
        "instructions": "",  # deprecated: see AiIn
        "key_saved": loaded.key_saved,
        "key_hint": loaded.key_hint,
        "key_rejected_at": z(loaded.key_rejected_at),
        "key_unreadable": loaded.key_unreadable,
        "models": kept[0] if kept else None,
        "models_fetched_at": z(kept[1]) if kept else None,
        "price_in": loaded.price_in,
        "price_out": loaded.price_out,
        "thinking": loaded.thinking,
        "effort": loaded.effort,
        "thinking_refused_at": z(loaded.thinking_refused_at),
        "capabilities": store.capabilities_payload(measured),
    }


@router.get("/ai")
def get_ai(conn: Db, request: Request, _: Admin_) -> dict:
    return _payload(conn, store.load_ai(conn, request.app.state.crypto_key))


@router.put("/ai")
def put_ai(body: AiIn, conn: Db, request: Request, _: Admin_) -> dict:
    if body.remove_key and body.api_key is not None:
        raise HTTPException(422, "Send a new API key or remove the saved one, not both.")
    key = None if body.remove_key else (store.KEEP if body.api_key is None else body.api_key)
    crypto_key = request.app.state.crypto_key
    try:
        store.save_ai(
            conn,
            crypto_key,
            base_url=body.base_url,
            model=body.model,
            api_key=key,
            now=datetime.now(UTC),
            active=body.active,
            price_in=body.price_in if "price_in" in body.model_fields_set else store.KEEP,
            price_out=body.price_out if "price_out" in body.model_fields_set else store.KEEP,
            thinking=body.thinking if "thinking" in body.model_fields_set else store.KEEP,  # type: ignore[arg-type]
            effort=body.effort if "effort" in body.model_fields_set else store.KEEP,  # type: ignore[arg-type]
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    return _payload(conn, store.load_ai(conn, crypto_key))


@router.delete("/ai", status_code=204)
def delete_ai(conn: Db, _: Admin_) -> Response:
    store.clear_ai(conn)
    return Response(status_code=204)


def _load_saved(request: Request) -> store.LoadedAi | None:
    conn = connect(request.app.state.settings.db_path)
    try:
        return store.load_ai(conn, request.app.state.crypto_key)
    finally:
        conn.close()


def _clear_rejected(request: Request) -> None:
    conn = connect(request.app.state.settings.db_path)
    try:
        store.clear_key_rejected(conn)
    finally:
        conn.close()


def _clean_models(models: object) -> list[str]:
    """Model names are the server's words: keep plain, short ones, sorted, and not too many."""
    stripped = (
        m.strip()
        for m in (models if isinstance(models, list | tuple | set) else ())
        if isinstance(m, str)
    )
    names = {m for m in stripped if 1 <= len(m) <= store.MAX_MODEL and m.isprintable()}
    return sorted(names)[:MAX_MODELS]


def _keep_models(request: Request, url: str, models: list[str], now: datetime) -> None:
    conn = connect(request.app.state.settings.db_path)
    try:
        store.save_models(conn, url, models, now)
    finally:
        conn.close()


@router.post("/ai/test")
async def test_ai(body: TestIn, request: Request, _: Admin_) -> dict:
    """Ask the server for its models. Always answers 200; `ok` says how it went."""
    try:
        url = store.normalise_base_url(body.base_url)
    except ValueError as exc:
        return {"ok": False, "code": "error", "message": str(exc)}

    saved = await run_in_threadpool(_load_saved, request)
    key, same_server, tests_saved = _key_for(saved, url, body.api_key)

    provider = request.app.state.make_provider(base_url=url, api_key=key or "")
    try:
        models = await asyncio.wait_for(provider.list_models(), TEST_TIMEOUT)
    except AuthError:
        return {"ok": False, "code": "key_rejected", "message": "The server rejected the API key."}
    except TimeoutError:
        return _unreachable(url)
    except ProviderError as exc:
        if exc.status_code is None:
            return _unreachable(url)
        hint = "Check the Base URL; it usually ends in /v1. " if exc.status_code == 404 else ""
        return {"ok": False, "code": "error", "message": hint + scrub_secret(exc.message, key)}
    except ValueError:  # a 200 that isn't JSON, such as a web page
        return {
            "ok": False,
            "code": "error",
            "message": (
                "That server didn't answer like an OpenAI-compatible API. Check the Base URL."
            ),
        }
    except Exception as exc:
        return {"ok": False, "code": "error", "message": scrub_secret(str(exc), key)}
    finally:
        await provider.aclose()

    if tests_saved:
        await run_in_threadpool(_clear_rejected, request)
    listed = _clean_models(models)
    now = datetime.now(UTC)
    # Keep the list for the saved server, or for the first one tested during setup. Looking
    # at another server without saving it must not replace the saved server's list.
    if saved is None or same_server:
        try:
            await run_in_threadpool(_keep_models, request, url, listed, now)
        except Exception as exc:  # the connection worked: say so, the list is only a convenience
            log.warning("Could not keep the model list (%s)", type(exc).__name__)
    return {"ok": True, "models": listed, "models_fetched_at": z(now)}


def _key_for(saved: store.LoadedAi | None, url: str, typed_key: str | None):
    """The key to use with `url`: the typed one, else the saved one, which is only ever
    used with the base URL it was saved for. Also: whether `url` is the saved server, and
    whether the saved key is the one being tried."""
    typed = typed_key.strip() if typed_key and typed_key.strip() else None
    same_server = saved is not None and saved.config.base_url == url
    key = typed
    if key is None and same_server:
        key = saved.config.api_key  # type: ignore[union-attr]
    tests_saved = same_server and (typed is None or typed == saved.config.api_key)  # type: ignore[union-attr]
    return key, same_server, tests_saved


def _check_model(model: str) -> str:
    model = model.strip()
    if not 1 <= len(model) <= store.MAX_MODEL or not model.isprintable():
        raise HTTPException(422, f"Enter a model name of 1 to {store.MAX_MODEL} characters.")
    return model


def _probe_reply(request: Request, url: str, model: str, probe: Probe | None) -> dict:
    conn = connect(request.app.state.settings.db_path)
    try:
        measured = store.load_capabilities(conn, url, model)
    finally:
        conn.close()
    status = (
        probe.payload()
        if probe
        else {
            "state": "idle",
            "model": model,
            "request": 0,
            "max_requests": reasoning.MAX_REQUESTS,
            "error": None,
        }
    )
    return {**status, "capabilities": store.capabilities_payload(measured)}


@router.post("/ai/thinking", status_code=202)
async def check_thinking(body: ThinkingIn, request: Request, _: Admin_) -> dict:
    """Start measuring what a model lets Vegapunk change about its thinking (a few short
    requests to the provider), or join the check already running. Poll the GET."""
    try:
        url = store.normalise_base_url(body.base_url)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    model = _check_model(body.model)
    saved = await run_in_threadpool(_load_saved, request)
    key, _same, _tests = _key_for(saved, url, body.api_key)
    app = request.app

    async def run(probe: Probe) -> None:
        provider = app.state.make_provider(base_url=url, api_key=key or "")

        def on_request(n: int) -> None:
            probe.request = n

        try:
            caps = await asyncio.wait_for(
                reasoning.measure(provider, model, on_request=on_request),
                reasoning.PROBE_TIMEOUT,
            )
        except reasoning.ProbeStopped as exc:
            probe.state = "failed"
            probe.error = f"Couldn't check what {model} supports: {scrub_secret(exc.reason, key)}."
            return
        except TimeoutError:
            probe.state = "failed"
            minutes = int(reasoning.PROBE_TIMEOUT // 60)
            probe.error = f"Couldn't check what {model} supports: it took over {minutes} minutes."
            return
        finally:
            await provider.aclose()
        await run_in_threadpool(_keep_capabilities, request, url, model, caps)
        probe.state = "done"

    try:
        probe = app.state.probes.start(url, model, run)
    except Busy as exc:
        raise HTTPException(
            409,
            f"Vegapunk is already checking {exc.probe.model} on this server. "
            "Try again when it ends.",
        ) from None
    return await run_in_threadpool(_probe_reply, request, url, model, probe)


@router.get("/ai/thinking")
def thinking_status(base_url: str, model: str, request: Request, _: Admin_) -> dict:
    try:
        url = store.normalise_base_url(base_url)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    model = _check_model(model)
    return _probe_reply(request, url, model, request.app.state.probes.get(url, model))


def _keep_capabilities(request: Request, url: str, model: str, caps) -> None:
    conn = connect(request.app.state.settings.db_path)
    try:
        store.save_capabilities(conn, url, model, caps, datetime.now(UTC))
    finally:
        conn.close()


def _unreachable(url: str) -> dict:
    return {"ok": False, "code": "unreachable", "message": f"Couldn't reach {url}."}


# ---- how the screens show things
FALLBACK_ZONE = "UTC"


class DisplayIn(BaseModel):
    # An IANA time zone name, or null for "the host's own".
    timezone: str | None = None


def _display(conn) -> dict:
    chosen = conn.execute("SELECT timezone FROM display_settings WHERE id = 1").fetchone()
    host = conn.execute("SELECT timezone FROM hosts WHERE id = ?", (LOCAL_HOST_ID,)).fetchone()
    timezone = chosen["timezone"] if chosen else None
    host_timezone = host["timezone"] if host else None
    return {
        "timezone": timezone,
        "host_timezone": host_timezone,
        # What the screens use: the choice, else the host's zone, else UTC.
        "effective": timezone or host_timezone or FALLBACK_ZONE,
    }


@router.get("/display")
def get_display(conn: Db, _: Admin_) -> dict:
    return _display(conn)


@router.put("/display")
def put_display(body: DisplayIn, conn: Db, _: Admin_) -> dict:
    """Choose the time zone the screens use. The name's shape is checked here; whether it
    is a zone the browser knows is the browser's to say, and it falls back to UTC if not."""
    timezone = (body.timezone or "").strip() or None
    if timezone is not None and not ZONE.match(timezone):
        raise HTTPException(422, "That isn't a time zone name, such as Europe/Berlin.")
    with transaction(conn):
        conn.execute(
            "INSERT INTO display_settings (id, timezone) VALUES (1, ?) "
            "ON CONFLICT (id) DO UPDATE SET timezone = excluded.timezone",
            (timezone,),
        )
    return _display(conn)


class AgentIn(BaseModel):
    permission_level: str


@router.get("/agent")
def get_agent(request: Request, conn: Db, _: Admin_) -> dict:
    executor = request.app.state.executor
    return {
        "permission_level": permissions.load_level(conn),
        "host_identity": executor.host_identity(),
        "host_reason": executor.host_reason,
        # Root-only mode: why commands can't run as the user (root requests still run).
        "host_root_only": getattr(executor, "root_only", None),
    }


@router.put("/agent")
def put_agent(body: AgentIn, conn: Db, _: Admin_) -> dict:
    """How much the agent may do without approval: observe_only, ask_first or auto_fix."""
    if body.permission_level not in permissions.LEVELS:
        raise HTTPException(422, "That isn't an agent permission level.")
    permissions.save_level(conn, body.permission_level)  # type: ignore[arg-type]
    return {"permission_level": permissions.load_level(conn)}
