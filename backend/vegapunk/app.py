import asyncio
import logging
import threading
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import docker as docker_sdk
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from vegapunk.access.server import Lockout, McpMiddleware, serving
from vegapunk.ai.operator import Operator
from vegapunk.ai.probes import Probes
from vegapunk.api.access import router as access_router
from vegapunk.api.agent import router as agent_router
from vegapunk.api.containers import router as containers_router
from vegapunk.api.findings import router as findings_router
from vegapunk.api.findings import settings_router as check_settings_router
from vegapunk.api.fixes import auto_approve
from vegapunk.api.fixes import findings_router as finding_fix_router
from vegapunk.api.fixes import router as fixes_router
from vegapunk.api.github import router as github_router
from vegapunk.api.host import router as host_router
from vegapunk.api.options import router as options_router
from vegapunk.api.prompts import router as prompts_router
from vegapunk.api.runs import router as runs_router
from vegapunk.api.security import AppHeaderMiddleware, SecurityHeadersMiddleware
from vegapunk.api.settings import router as settings_router
from vegapunk.api.tracing import router as tracing_router
from vegapunk.api.web import router as web_router
from vegapunk.auth import admin as admin_store
from vegapunk.auth import setup_token
from vegapunk.auth.routes import router as auth_router
from vegapunk.capture.collectors import Collector, build_collectors
from vegapunk.capture.scheduler import Scheduler
from vegapunk.config import Settings
from vegapunk.crypto import load_or_create_key
from vegapunk.db import connect, migrate, prepare_data_dir
from vegapunk.fixes import store as fixes_store
from vegapunk.fixes import verify
from vegapunk.fixes.decide import AllowAll
from vegapunk.fixes.execute import Executor
from vegapunk.github.access import RepoAccess
from vegapunk.github.client import GitHub
from vegapunk.github.refresh import Refresher
from vegapunk.host.actions import ContainerActions
from vegapunk.host.docker import DockerHost
from vegapunk.host.shell import HostShell
from vegapunk.options import OptionStore
from vegapunk.runs import store as runs_store
from vegapunk.trace.probe import post_empty
from vegapunk.trace.sender import TraceSender
from vegapunk.watch.runner import Runner
from vegapunk.web.client import WebClient

log = logging.getLogger(__name__)


def _default_provider(**kwargs):
    import logpose

    return logpose.resolve("openai-compat", **kwargs)


def _default_shell(settings: Settings, actions: ContainerActions) -> HostShell:
    """The host shell: helpers start from Vegapunk's own image, found through its own
    container."""
    holder: dict[str, Any] = {}
    lock = threading.Lock()  # probes, runs and the startup sweep call this from threads

    def client() -> Any:
        with lock:
            if "client" not in holder:
                holder["client"] = docker_sdk.DockerClient(
                    base_url=settings.docker_url, timeout=120
                )
            return holder["client"]

    def own_image() -> str | None:
        own = actions.own_id()
        return client().containers.get(own).image.id if own else None

    return HostShell(client, own_image, own_id=actions.own_id)


SWEEP_TIMEOUT = 10.0  # seconds startup waits for the leftover sweep when Docker hangs


def _remove_leftovers(shell: Any) -> None:
    try:
        shell.remove_leftovers()
    except Exception as exc:
        log.warning("Couldn't remove leftover host-command helpers (%s).", type(exc).__name__)


def create_app(
    settings: Settings,
    collectors: Sequence[Collector] | None = None,
    make_provider=None,
    docker: DockerHost | None = None,
    make_agent=None,
    make_github=None,
    make_web=None,
    make_actions=None,
    options: OptionStore | None = None,
    make_shell=None,
    make_decider=None,
    trace_send=None,
    trace_post=None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.started_at = datetime.now(UTC)
        prepare_data_dir(settings)
        # The settings file: every run reads it when it starts, so a change needs no restart.
        app.state.options = (
            options if options is not None else OptionStore(settings.data_dir / "vegapunk.toml")
        )
        app.state.crypto_key = load_or_create_key(settings.data_dir)
        host = docker or DockerHost(settings.docker_url)
        # What lets the agent read a container's linked repository, and only that.
        repos = RepoAccess(settings.db_path, app.state.crypto_key, app.state.make_github)
        app.state.operator = Operator(
            settings,
            host,
            app.state.crypto_key,
            app.state.started_at,
            make_agent,
            repos,
            app.state.options,
            make_web=app.state.make_web,
        )
        conn = connect(settings.db_path)
        try:
            migrate(conn)
            # A fix that was running (or about to) did not survive the restart.
            fixes_store.interrupt_all(conn, app.state.started_at)
            # A command that was running when it stopped: interrupted, and its fix settled.
            try:
                verify.settle_interrupted(conn, app.state.started_at)
            except Exception as exc:  # never stop startup for this
                log.error("Could not settle interrupted commands: %s", type(exc).__name__)
            # Likewise an agent run that was still going.
            runs_store.interrupt_all(conn, app.state.started_at)
            needs_admin = admin_store.get_admin(conn) is None
        finally:
            conn.close()
        # The one module that changes a container, used only for an approved fix.
        actions = make_actions(settings) if make_actions else ContainerActions(settings.docker_url)
        app.state.actions = actions  # also rolls an update back, on the administrator's word
        shell = make_shell(settings) if make_shell else _default_shell(settings, actions)
        app.state.executor = Executor(
            settings,
            host,
            actions,
            app.state.crypto_key,
            app.state.started_at,
            make_agent,
            repos,
            app.state.options,
            # The one module that runs a command on the host, used only for an approved
            # host fix, through a short-lived helper container. Whether it can is probed
            # once here.
            shell=shell,
            decider=make_decider(settings) if make_decider else AllowAll(),
        )
        app.state.executor.own_id = await asyncio.to_thread(actions.own_id)
        # Helpers a crash left behind; failures are logged by type only.
        try:  # before the probe makes a helper; a hung Docker can't hold startup up
            await asyncio.wait_for(asyncio.to_thread(_remove_leftovers, shell), SWEEP_TIMEOUT)
        except TimeoutError as exc:
            log.warning(
                "Removing leftover host-command helpers took over %g s (%s); going on.",
                SWEEP_TIMEOUT,
                type(exc).__name__,
            )
        if await app.state.executor.check_host(force=True) is None:
            await app.state.executor.probe_tools(force=True)  # what the host has; in memory only
        app.state.setup_token = None
        if settings.setup_token and needs_admin:
            app.state.setup_token = setup_token.new_token()
            setup_token.announce(app.state.setup_token)
        # Sends finished traces while trace export is on; its loop runs with capture.
        app.state.trace_sender = TraceSender(
            settings, app.state.crypto_key, options=app.state.options, send=trace_send
        )
        scheduler = None
        refresher = None
        app.state.runner = None
        if settings.capture:
            scheduler = Scheduler(
                settings.db_path,
                collectors if collectors is not None else build_collectors(settings),
                options=app.state.options,
            )
            scheduler.start()
            app.state.runner = Runner(
                settings,
                host,
                app.state.crypto_key,
                app.state.started_at,
                make_agent,
                repos=repos,
                options=app.state.options,
                maintain=app.state.executor.maintain,
                on_proposed=lambda fix_id: auto_approve(app, fix_id),
                host_line=app.state.executor.host_line,
                make_web=app.state.make_web,
            )
            app.state.runner.start()
            refresher = Refresher(
                settings.db_path,
                app.state.crypto_key,
                app.state.make_github,
                options=app.state.options,
            )
            refresher.start()
            app.state.trace_sender.start()
        try:
            # External agents read over MCP for as long as the app runs (`access/server.py`).
            async with serving(app):
                yield
        finally:
            # First: a running fix or answer still needs the databases and key for its cleanup.
            await app.state.executor.shutdown()
            await app.state.operator.shutdown()
            await app.state.probes.shutdown()
            stop_probes = getattr(shell, "stop_probes", None)
            if stop_probes is not None:  # a probe's helper isn't a fix's: `kill` leaves it
                await asyncio.to_thread(stop_probes)
            if app.state.runner is not None:
                await app.state.runner.stop()
            if refresher is not None:
                await refresher.stop()
            await app.state.trace_sender.stop()
            if scheduler is not None:
                scheduler.stop()

    app = FastAPI(title="Vegapunk", lifespan=lifespan)
    app.state.settings = settings
    app.state.make_provider = make_provider or _default_provider
    app.state.probes = Probes()  # thinking checks, at most one per server
    # Builds the one client that talks to GitHub, given the saved token (or None).
    app.state.make_github = make_github or GitHub
    app.state.make_web = make_web or WebClient
    # The Test button's one request to a trace destination.
    app.state.trace_post = trace_post or post_empty
    app.state.mcp_lockout = Lockout()  # wrong access tokens per address, in memory
    # /mcp is served ahead of the routes, with its own token check; no cookie, no app header.
    app.add_middleware(McpMiddleware)
    # Added last, so outermost: even a refused write carries the security headers.
    app.add_middleware(AppHeaderMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    app.include_router(auth_router)
    app.include_router(host_router)
    app.include_router(containers_router)
    app.include_router(settings_router)
    app.include_router(agent_router)
    app.include_router(findings_router)
    app.include_router(check_settings_router)
    app.include_router(finding_fix_router)
    app.include_router(fixes_router)
    app.include_router(github_router)
    app.include_router(web_router)
    app.include_router(tracing_router)
    app.include_router(options_router)
    app.include_router(prompts_router)
    app.include_router(runs_router)
    app.include_router(access_router)

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    if settings.static_dir is not None:
        _serve_frontend(app, settings.static_dir)

    return app


def _serve_frontend(app: FastAPI, static_dir: Path) -> None:
    """Serve the built frontend. Any other non-API path gets index.html, so refreshing
    a client-side route like /profile works."""
    assets = static_dir / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def frontend(path: str) -> FileResponse:
        if path in ("api", "mcp") or path.startswith(("api/", "mcp/")):
            raise HTTPException(404)
        return FileResponse(static_dir / "index.html")
