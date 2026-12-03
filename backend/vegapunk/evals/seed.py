"""The provider and prompts an eval uses, and the throwaway data directory it runs in.

The real data directory is only read: its database is copied byte for byte into a scratch
folder and opened there, and its key file and settings file are read, never created or
changed. Each eval run then gets a fresh data directory of its own, seeded from the scenario
with times relative to now, and the provider's key is encrypted again with that directory's
own key.
"""

import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from vegapunk.ai.prompts_store import DEFAULT_PROMPTS, Prompts, load_prompts, save_prompts
from vegapunk.ai.reasoning import request_fields
from vegapunk.ai.store import AiConfig, LoadedAi, load_ai, load_capabilities, save_ai
from vegapunk.capture.ingest import ingest
from vegapunk.capture.records import (
    ContainerList,
    ContainerObservation,
    ContainerSample,
    HostFacts,
    HostReadings,
    HostSample,
    Reading,
)
from vegapunk.config import Settings
from vegapunk.crypto import KEY_FILE, load_or_create_key
from vegapunk.db import SchemaTooNew, connect, migrate, transaction
from vegapunk.evals.fake_docker import ScenarioDocker, container_id, finished_at, stamp, started_at
from vegapunk.evals.scenario import Container, Scenario
from vegapunk.options import Options, OptionStore

DB_FILE = "vegapunk.db"
OPTIONS_FILE = "vegapunk.toml"
HISTORY = timedelta(hours=2)  # how long before now the containers were first seen
EVAL_HOST = HostFacts("eval-host", "Debian GNU/Linux 12 (eval)", "6.1.0", "27.0.0", 4, 16 * 1024**3)


class SourceError(Exception):
    """The provider or settings could not be read. The message is safe to show."""


@dataclass(frozen=True)
class Source:
    """What every eval run uses: the provider, the prompts and the settings file's text."""

    config: AiConfig = field(repr=False)  # holds the API key
    prompts: Prompts
    options_text: str | None = None


def _read_only(db: Path) -> sqlite3.Connection:
    """A read-only connection to the real database. It never writes the database or its
    write-ahead log; like any reader in WAL mode it shares SQLite's lock and index file
    (`-shm`), which holds no data. With no write-ahead log on disk (Vegapunk is stopped, or
    the database is not in WAL mode) there is nothing outside the file, so it is opened as
    immutable, without locks, a log or an index file."""
    uri = db.resolve().as_uri()
    # Decided before opening: on some systems (Linux) a read-only open of a WAL database with
    # no log creates an empty log and index file in the data folder, which is a change to it.
    if not db.with_name(f"{db.name}-wal").exists():
        return sqlite3.connect(f"{uri}?mode=ro&immutable=1", uri=True)
    conn = sqlite3.connect(f"{uri}?mode=ro", uri=True, timeout=10)
    conn.execute("SELECT count(*) FROM sqlite_schema").fetchone()
    return conn


def _copy_db(data_dir: Path, scratch: Path) -> Path | None:
    """A consistent private copy of the real database, or None if there is none. SQLite's
    backup reads it through a read-only connection, so a write in progress (in its
    write-ahead log) is either wholly in the copy or wholly out of it."""
    db = data_dir / DB_FILE
    if not db.is_file():
        return None
    scratch.mkdir(parents=True, exist_ok=True)
    copy = scratch / DB_FILE
    source = _read_only(db)
    try:
        target = sqlite3.connect(copy)
        try:
            source.backup(target)
        finally:
            target.close()
    finally:
        source.close()
    return copy


def _saved(data_dir: Path, scratch: Path) -> tuple[LoadedAi | None, Prompts, dict]:
    try:
        copy = _copy_db(data_dir, scratch)
    except sqlite3.Error as exc:
        raise SourceError(f"The database in {data_dir} can't be read ({exc}).") from None
    if copy is None:
        return None, Prompts.defaults(), {}
    key_file = data_dir / KEY_FILE
    # Read the key, never create it: a missing key just means no saved key can be read.
    crypto_key = key_file.read_bytes().strip() if key_file.is_file() else b"-" * 44
    conn = None
    try:
        conn = connect(copy)
        migrate(conn)  # the copy, so this version's code can read it
        loaded = load_ai(conn, crypto_key)
        prompts = load_prompts(conn)
        # Every thinking measurement, looked up later by the server and model actually used.
        measured = {
            (r["base_url"], r["model"]): m.caps
            for r in conn.execute("SELECT base_url, model FROM ai_capabilities")
            if (m := load_capabilities(conn, r["base_url"], r["model"])) is not None
        }
    except SchemaTooNew as exc:
        raise SourceError(str(exc)) from None
    except sqlite3.DatabaseError as exc:
        raise SourceError(f"The database in {data_dir} can't be read ({exc}).") from None
    finally:
        if conn is not None:
            conn.close()
    return loaded, prompts, measured


def read_source(
    data_dir: Path,
    scratch: Path,
    *,
    base_url: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
) -> Source:
    """The provider and prompts saved in `data_dir`, with any of the provider's fields
    replaced. A saved key is only used with the base URL it was saved for. Raises
    SourceError when there is no usable provider."""
    loaded, prompts, measured = _saved(Path(data_dir), scratch)
    saved = loaded.config if loaded else None
    if saved is None and base_url is None:
        raise SourceError(
            f"No AI provider is saved in {data_dir}. Save one in Settings, or pass "
            "--base-url and --model."
        )
    url = base_url or (saved.base_url if saved else "")
    name = model or (saved.model if saved else "")
    if not name:
        raise SourceError("Name the model to use with --model.")
    key = api_key
    if key is None and saved is not None and saved.base_url == url:
        key = saved.api_key
    options = Path(data_dir) / OPTIONS_FILE
    text = options.read_text(encoding="utf-8") if options.is_file() else None
    # Thinking and effort as saved, sent only if this server and model were measured (a
    # --base-url or --model override may name one that was not).
    caps = measured.get((url, name))
    thinking = loaded.thinking if loaded else None
    effort = loaded.effort if loaded else None
    config = AiConfig(
        url,
        name,
        "",
        key,
        fields=request_fields(caps, thinking, effort),
        title_fields=request_fields(caps, thinking, effort, title=True),
    )
    return Source(config, prompts, text)


@dataclass(frozen=True)
class Seeded:
    settings: Settings
    crypto_key: bytes
    docker: ScenarioDocker
    options: Options
    now: datetime
    started_at: datetime  # when this "process" started, as the rules are told


def _observation(c: Container, now: datetime, final: bool, restarts: int) -> ContainerObservation:
    if not final:
        return ContainerObservation(
            container_id(c.name), c.name, c.image, "running", None, restarts, now - HISTORY
        )
    finished = finished_at(c, now)
    return ContainerObservation(
        container_id(c.name),
        c.name,
        c.image,
        c.state,
        c.health,
        restarts,
        started_at(c, now),
        oom_killed=c.oom_killed,
        exit_marker=stamp(finished) if finished else None,
        exit_code=c.exit_code,
    )


def _listings(conn: sqlite3.Connection, scenario: Scenario, now: datetime) -> None:
    """Complete listings from when the containers were first seen to now: one per restart
    step, so the restarts land in the history as capture would record them."""
    offsets = sorted(
        {r.offset_s for c in scenario.containers for r in c.restart_history}, reverse=True
    )
    times = [int(HISTORY.total_seconds()), *[o for o in offsets if o < HISTORY.total_seconds()]]
    for offset in times:
        at = now - timedelta(seconds=offset)
        items = tuple(
            _observation(
                c,
                now,
                False,
                sum(r.count for r in c.restart_history if r.offset_s >= offset),
            )
            for c in scenario.containers
        )
        ingest(conn, at, [ContainerList(items)])
    final = tuple(
        _observation(c, now, True, sum(r.count for r in c.restart_history))
        for c in scenario.containers
    )
    ingest(conn, now - timedelta(seconds=1), [ContainerList(final)])


def _metrics(conn: sqlite3.Connection, scenario: Scenario, now: datetime) -> None:
    m = scenario.metrics
    for p in m.host:
        at = now - timedelta(seconds=p.offset_s)
        sample = HostSample(
            p.cpu_pct, p.mem_used, p.mem_total, p.disk_used, p.disk_total, now - timedelta(days=3)
        )
        ingest(conn, at, [sample])
    for name, points in m.containers.items():
        for p in points:
            at = now - timedelta(seconds=p.offset_s)
            sample = ContainerSample(container_id(name), p.cpu_pct, p.mem_used, p.mem_limit)
            ingest(conn, at, [sample])
    for p in m.filesystems:
        at = now - timedelta(seconds=p.offset_s)
        readings = (
            Reading("fs_used", p.mount, p.used),
            Reading("fs_total", p.mount, p.total),
            Reading("fs_pct", p.mount, round(p.used * 100 / p.total, 2)),
        )
        ingest(conn, at, [HostReadings(readings)])


def _fresh(conn: sqlite3.Connection, now: datetime, sources: tuple[str, ...]) -> None:
    """Mark every source as captured just now, so the tools see the data as current."""
    at = now.isoformat()
    with transaction(conn):
        for source in sources:
            conn.execute(
                "INSERT INTO capture_status (source, last_attempt_at, last_success_at, last_error) "
                "VALUES (?, ?, ?, NULL)",
                (source, at, at),
            )


def seed(scenario: Scenario, data_dir: Path, source: Source, now: datetime) -> Seeded:
    """A new data directory at `data_dir` (which must not exist yet) holding the scenario,
    the provider and the prompts."""
    data_dir.mkdir(parents=True)
    mounted = bool(scenario.metrics.filesystems)
    settings = Settings(
        data_dir=data_dir,
        static_dir=None,
        secure_cookies=False,
        host_root=data_dir / "host" if mounted else None,
    )
    crypto_key = load_or_create_key(data_dir)
    if source.options_text is not None:
        (data_dir / OPTIONS_FILE).write_text(source.options_text, encoding="utf-8")
    options = OptionStore(data_dir / OPTIONS_FILE).current()
    conn = connect(settings.db_path)
    try:
        migrate(conn)
        ingest(conn, now - HISTORY, [EVAL_HOST])
        _listings(conn, scenario, now)
        _metrics(conn, scenario, now)
        _fresh(conn, now, ("host", "docker", "host_detail") if mounted else ("host", "docker"))
        cfg = source.config
        save_ai(
            conn,
            crypto_key,
            base_url=cfg.base_url,
            model=cfg.model,
            api_key=cfg.api_key,
            now=now,
        )
        changed = {
            k: getattr(source.prompts, k)
            for k in DEFAULT_PROMPTS
            if getattr(source.prompts, k) != DEFAULT_PROMPTS[k]
        }
        if changed:
            save_prompts(conn, changed, now)
    finally:
        conn.close()
    return Seeded(
        settings,
        crypto_key,
        ScenarioDocker(scenario, now),
        options,
        now,
        now - HISTORY,
    )
