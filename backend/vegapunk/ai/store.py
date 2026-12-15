"""AI provider settings and the conversation list, in SQLite."""

import json
import sqlite3
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urlsplit

from vegapunk.ai.reasoning import (
    EFFORTS,
    THINKING,
    Capabilities,
    Effort,
    Thinking,
    request_fields,
)
from vegapunk.api.queries import z
from vegapunk.crypto import CryptoError, decrypt, encrypt, key_hint
from vegapunk.db import transaction
from vegapunk.runs.cost import CURRENCIES, DEFAULT_CURRENCY
from vegapunk.timefmt import z_fixed

MAX_URL = 2_048
MAX_MODEL = 200
MAX_INSTRUCTIONS = 4_000
MAX_KEY = 500
TITLE_LENGTH = 60
MAX_CAPABILITIES = 50  # measured server and model pairs kept


class _Keep:
    def __repr__(self) -> str:
        return "KEEP"


KEEP = _Keep()  # "leave the stored API key as it is"


@dataclass(frozen=True)
class AiConfig:
    base_url: str
    model: str
    instructions: str
    api_key: str | None = field(repr=False)  # never in a repr, log or assertion diff
    # Thinking and effort: the extra request fields of a run and of a title, from the
    # measured shapes only (`ai/reasoning.py`). Empty: the model's default.
    fields: dict = field(default_factory=dict, compare=False)
    title_fields: dict = field(default_factory=dict, compare=False)


@dataclass(frozen=True)
class LoadedAi:
    config: AiConfig
    key_saved: bool
    key_hint: str | None
    key_rejected_at: datetime | None
    key_unreadable: bool
    # Off: the settings are kept, but the agent answers nothing and nothing is sent.
    active: bool = True
    # Optional prices per million tokens (not secret), for the cost of runs.
    price_in: float | None = None
    price_out: float | None = None
    # Cached input tokens, priced as input while None; the currency the prices are typed
    # in (nothing is converted); and when the cost totals were last started again.
    price_cached: float | None = None
    currency: str = DEFAULT_CURRENCY
    costs_since: datetime | None = None
    # Thinking and effort, one setting for every run; None is the model's default.
    thinking: Thinking | None = None
    effort: Effort | None = None
    thinking_refused_at: datetime | None = None


MAX_PRICE = 1000


def check_price(value: float | None) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float) or not 0 <= value <= MAX_PRICE:
        raise ValueError(f"A price per million tokens is a number from 0 to {MAX_PRICE:,}.")
    return float(value)


def check_currency(value: object) -> str:
    if not isinstance(value, str) or value not in CURRENCIES:
        raise ValueError(f"Currency is one of {', '.join(CURRENCIES)}.")
    return value


def normalise_base_url(value: str) -> str:
    url = value.strip()
    if len(url) > MAX_URL:
        raise ValueError(f"Base URL can be up to {MAX_URL:,} characters.")
    if any(c.isspace() for c in url):
        raise ValueError("Base URL can't contain spaces.")
    if any(unicodedata.category(c) in ("Cc", "Cf", "Zs", "Zl", "Zp") for c in url):
        raise ValueError("Base URL can't contain control or invisible characters.")
    scheme, sep, rest = url.partition("://")
    if scheme not in ("http", "https") or not sep or not rest.strip("/"):
        raise ValueError("Base URL must start with http:// or https:// and name a server.")
    try:
        parts = urlsplit(url)
        parts.port  # noqa: B018  (raises for a port outside 0-65535)
    except ValueError:
        raise ValueError("Base URL isn't a valid address.") from None
    if not parts.hostname:
        raise ValueError("Base URL must name a server.")
    if "@" in parts.netloc:
        raise ValueError("Base URL can't contain a username or password. Use the API key field.")
    if "?" in url or "#" in url:
        raise ValueError("Base URL can't contain a query or fragment.")
    return url.rstrip("/")


def _check_key(api_key: str) -> str:
    key = api_key.strip()
    if not key:
        raise ValueError("The API key can't be empty. Remove it instead.")
    if len(key) > MAX_KEY:
        raise ValueError(f"The API key can be up to {MAX_KEY} characters.")
    if any(c.isspace() or ord(c) < 32 for c in key):
        raise ValueError("The API key can't contain spaces or line breaks.")
    return key


def load_ai(conn: sqlite3.Connection, crypto_key: bytes) -> LoadedAi | None:
    row = conn.execute("SELECT * FROM ai_settings WHERE id = 1").fetchone()
    if row is None:
        return None
    api_key = None
    unreadable = False
    hint = row["key_hint"]
    if row["api_key_encrypted"] is not None:
        try:
            api_key = decrypt(crypto_key, row["api_key_encrypted"])
            hint = key_hint(api_key)  # a key saved by an older version stored a shorter hint
        except CryptoError:
            unreadable = True
    rejected = row["key_rejected_at"]
    refused = row["thinking_refused_at"]
    since = row["costs_since"]
    thinking = row["thinking"] if row["thinking"] in THINKING else None
    effort = row["effort"] if row["effort"] in EFFORTS else None
    measured = load_capabilities(conn, row["base_url"], row["model"])
    caps = measured.caps if measured else None
    return LoadedAi(
        config=AiConfig(
            row["base_url"],
            row["model"],
            row["instructions"],
            api_key,
            fields=request_fields(caps, thinking, effort),
            title_fields=request_fields(caps, thinking, effort, title=True),
        ),
        key_saved=row["api_key_encrypted"] is not None,
        key_hint=hint,
        key_rejected_at=datetime.fromisoformat(rejected) if rejected else None,
        key_unreadable=unreadable,
        active=bool(row["active"]),
        price_in=row["price_in"],
        price_out=row["price_out"],
        price_cached=row["price_cached"],
        currency=row["currency"] if row["currency"] in CURRENCIES else DEFAULT_CURRENCY,
        costs_since=datetime.fromisoformat(since) if since else None,
        thinking=thinking,
        effort=effort,
        thinking_refused_at=datetime.fromisoformat(refused) if refused else None,
    )


def check_thinking(thinking: object, effort: object) -> None:
    if thinking is not None and thinking not in THINKING:
        raise ValueError("Thinking is on, off, or the model's default.")
    if effort is not None and effort not in EFFORTS:
        raise ValueError("Effort is low, medium, high, or the model's default.")


def save_ai(
    conn: sqlite3.Connection,
    crypto_key: bytes,
    *,
    base_url: str,
    model: str,
    api_key: "str | None | _Keep",
    now: datetime,
    active: bool | None = None,
    instructions: str | None = None,
    price_in: "float | None | _Keep" = KEEP,
    price_out: "float | None | _Keep" = KEEP,
    price_cached: "float | None | _Keep" = KEEP,
    currency: "str | _Keep" = KEEP,
    thinking: "Thinking | None | _Keep" = KEEP,
    effort: "Effort | None | _Keep" = KEEP,
) -> None:
    """Save the settings. `api_key`: KEEP leaves the stored key, None removes it, a string
    replaces it. A stored key is only kept for the base URL it was saved with. `active`:
    None leaves the switch as it is (on, for settings saved for the first time).
    `instructions`: no longer read by the agent (the `about_host` prompt took their place,
    migration 0019); None leaves the stored column as it is."""
    url = normalise_base_url(base_url)
    model = model.strip()
    if not 1 <= len(model) <= MAX_MODEL:
        raise ValueError(f"Enter a model name of 1 to {MAX_MODEL} characters.")
    if instructions is not None and len(instructions) > MAX_INSTRUCTIONS:
        raise ValueError(f"Instructions can be up to {MAX_INSTRUCTIONS:,} characters.")
    prices = [
        p if isinstance(p, _Keep) else check_price(p) for p in (price_in, price_out, price_cached)
    ]
    if not isinstance(currency, _Keep):
        check_currency(currency)
    check_thinking(
        None if isinstance(thinking, _Keep) else thinking,
        None if isinstance(effort, _Keep) else effort,
    )
    checked_key = _check_key(api_key) if isinstance(api_key, str) else api_key

    with transaction(conn):
        existing = conn.execute("SELECT * FROM ai_settings WHERE id = 1").fetchone()
        if isinstance(checked_key, _Keep):
            encrypted = existing["api_key_encrypted"] if existing else None
            hint = existing["key_hint"] if existing else None
            if encrypted is not None and existing["base_url"] != url:
                raise ValueError(
                    "You changed the Base URL, so enter the API key again, or remove the saved key."
                )
        elif checked_key is None:
            encrypted, hint = None, None
        else:
            encrypted, hint = encrypt(crypto_key, checked_key), key_hint(checked_key)
        switch = active if active is not None else (bool(existing["active"]) if existing else True)
        kept = existing["instructions"] if existing else ""
        prices = [
            (existing[col] if existing else None) if isinstance(p, _Keep) else p
            for p, col in zip(prices, ("price_in", "price_out", "price_cached"), strict=True)
        ]
        money = (
            (existing["currency"] if existing else DEFAULT_CURRENCY)
            if isinstance(currency, _Keep)
            else currency
        )
        think = [
            (existing[col] if existing else None) if isinstance(v, _Keep) else v
            for v, col in zip((thinking, effort), ("thinking", "effort"), strict=True)
        ]
        # A refusal was about the fields sent for a server, model and setting: a change to
        # any of them is a new try.
        refused = existing["thinking_refused_at"] if existing else None
        if existing is None or (
            (existing["base_url"], existing["model"], existing["thinking"], existing["effort"])
            != (url, model, *think)
        ):
            refused = None
        conn.execute(
            "INSERT INTO ai_settings (id, base_url, model, instructions, api_key_encrypted, "
            "key_hint, key_rejected_at, updated_at, active, price_in, price_out, price_cached, "
            "currency, thinking, effort, thinking_refused_at) "
            "VALUES (1, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (id) DO UPDATE SET base_url = excluded.base_url, model = excluded.model, "
            "instructions = excluded.instructions, api_key_encrypted = excluded.api_key_encrypted, "
            "key_hint = excluded.key_hint, key_rejected_at = NULL, "
            "updated_at = excluded.updated_at, active = excluded.active, "
            "price_in = excluded.price_in, price_out = excluded.price_out, "
            "price_cached = excluded.price_cached, currency = excluded.currency, "
            "thinking = excluded.thinking, effort = excluded.effort, "
            "thinking_refused_at = excluded.thinking_refused_at",
            (
                url,
                model,
                kept if instructions is None else instructions,
                encrypted,
                hint,
                now.isoformat(),
                int(switch),
                *prices,
                money,
                *think,
                refused,
            ),
        )


def reset_costs(conn: sqlite3.Connection, now: datetime) -> bool:
    """Start the cost totals again from `now`. Nothing is deleted: the totals count only
    runs started from then. False when the provider was never saved."""
    with transaction(conn):
        cur = conn.execute("UPDATE ai_settings SET costs_since = ? WHERE id = 1", (z_fixed(now),))
    return cur.rowcount == 1


def clear_ai(conn: sqlite3.Connection) -> None:
    with transaction(conn):
        conn.execute("DELETE FROM ai_settings")
        conn.execute("DELETE FROM ai_models")
        conn.execute("DELETE FROM ai_capabilities")


def save_models(conn: sqlite3.Connection, base_url: str, models: list[str], now: datetime) -> None:
    """Keep the models a server listed, replacing any earlier list."""
    with transaction(conn):
        conn.execute(
            "INSERT INTO ai_models (id, base_url, models, fetched_at) VALUES (1, ?, ?, ?) "
            "ON CONFLICT (id) DO UPDATE SET base_url = excluded.base_url, "
            "models = excluded.models, fetched_at = excluded.fetched_at",
            (normalise_base_url(base_url), json.dumps(models), now.isoformat()),
        )


def load_models(conn: sqlite3.Connection, base_url: str) -> tuple[list[str], datetime] | None:
    """The kept list, but only if it came from this base URL."""
    row = conn.execute("SELECT * FROM ai_models WHERE id = 1").fetchone()
    if row is None or row["base_url"] != base_url:
        return None
    return json.loads(row["models"]), datetime.fromisoformat(row["fetched_at"])


def mark_key_rejected(conn: sqlite3.Connection, now: datetime) -> None:
    with transaction(conn):
        conn.execute("UPDATE ai_settings SET key_rejected_at = ? WHERE id = 1", (now.isoformat(),))


def clear_key_rejected(conn: sqlite3.Connection) -> None:
    with transaction(conn):
        conn.execute("UPDATE ai_settings SET key_rejected_at = NULL WHERE id = 1")


# ---- thinking and effort
def mark_thinking_refused(conn: sqlite3.Connection, now: datetime) -> None:
    with transaction(conn):
        conn.execute(
            "UPDATE ai_settings SET thinking_refused_at = ? WHERE id = 1", (now.isoformat(),)
        )


@dataclass(frozen=True)
class Measured:
    caps: Capabilities
    measured_at: datetime


def save_capabilities(
    conn: sqlite3.Connection, base_url: str, model: str, caps: Capabilities, now: datetime
) -> None:
    """Keep a measurement for this server and model (every one, not only the saved server's:
    it holds no secret), keeping the newest MAX_CAPABILITIES. A new measurement of the saved
    server and model clears an earlier refusal."""
    url = normalise_base_url(base_url)
    with transaction(conn):
        conn.execute(
            "INSERT INTO ai_capabilities (base_url, model, switch, effort, reasoned, measured_at) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (base_url, model) DO UPDATE SET "
            "switch = excluded.switch, effort = excluded.effort, reasoned = excluded.reasoned, "
            "measured_at = excluded.measured_at",
            (url, model, caps.switch, int(caps.effort), int(caps.reasoned), now.isoformat()),
        )
        conn.execute(
            "DELETE FROM ai_capabilities WHERE rowid NOT IN (SELECT rowid FROM ai_capabilities "
            "ORDER BY measured_at DESC LIMIT ?)",
            (MAX_CAPABILITIES,),
        )
        conn.execute(
            "UPDATE ai_settings SET thinking_refused_at = NULL "
            "WHERE id = 1 AND base_url = ? AND model = ?",
            (url, model),
        )


def load_capabilities(conn: sqlite3.Connection, base_url: str, model: str) -> Measured | None:
    row = conn.execute(
        "SELECT * FROM ai_capabilities WHERE base_url = ? AND model = ?", (base_url, model)
    ).fetchone()
    if row is None:
        return None
    switch = row["switch"] if row["switch"] in ("thinking", "template") else None
    return Measured(
        Capabilities(switch=switch, effort=bool(row["effort"]), reasoned=bool(row["reasoned"])),
        datetime.fromisoformat(row["measured_at"]),
    )


def capabilities_payload(measured: Measured | None) -> dict | None:
    if measured is None:
        return None
    caps = measured.caps
    return {
        "reasoned": caps.reasoned,
        "switch": caps.switch is not None,
        "effort": caps.effort,
        "measured_at": z(measured.measured_at),
    }


# ---- conversations
def make_title(message: str) -> str:
    title = " ".join(message.split())
    if not title:
        return "New chat"
    if len(title) > TITLE_LENGTH:
        return title[: TITLE_LENGTH - 1].rstrip() + "…"
    return title


_TITLE_EDGES = " \t\"'`*#_“”‘’«»"


def clean_title(text: str) -> str | None:
    """A title a model wrote, as one plain line of at most TITLE_LENGTH characters, or None
    if nothing usable is left. The model's words are data: only its first non-empty line is
    kept, without the quotes, markdown or "Title:" label models like to add."""
    for line in text.splitlines():
        title = " ".join(line.split()).strip(_TITLE_EDGES)
        if title.lower().startswith("title:"):
            title = title[6:].strip(_TITLE_EDGES)
        title = "".join(c for c in title if c.isprintable()).rstrip(".").strip(_TITLE_EDGES)
        if title:
            return make_title(title)
    return None


def retitle_conversation(conn: sqlite3.Connection, id: str, title: str, was: str) -> bool:
    """Give a conversation a new title, if it still exists with the title `was`. Its place
    in History (`updated_at`) does not change."""
    with transaction(conn):
        done = conn.execute(
            "UPDATE conversations SET title = ? WHERE id = ? AND title = ?", (title, id, was)
        )
    return done.rowcount == 1


def add_conversation(
    conn: sqlite3.Connection,
    id: str,
    title: str,
    now: datetime,
    finding_id: int | None = None,
    container_id: str | None = None,
    host_id: int | None = None,
) -> None:
    """Add a conversation, linked to a finding when `finding_id` is given, to a container
    when `container_id` (its Docker id) is, or to a host when `host_id` is. Each of those
    has at most one conversation: a second one raises `sqlite3.IntegrityError`."""
    with transaction(conn):
        conn.execute(
            "INSERT INTO conversations (id, title, created_at, updated_at, finding_id, "
            "container_id, host_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (id, title, now.isoformat(), now.isoformat(), finding_id, container_id, host_id),
        )


def touch_conversation(conn: sqlite3.Connection, id: str, now: datetime) -> None:
    with transaction(conn):
        conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now.isoformat(), id))


_SELECT = (
    "SELECT c.id, c.title, c.updated_at, c.finding_id, f.title AS finding_title, "
    "k.name AS container_name, h.key AS host_key, COALESCE(h.name, h.hostname) AS host_name "
    "FROM conversations c LEFT JOIN findings f ON f.id = c.finding_id "
    "LEFT JOIN containers k ON k.id = c.container_id LEFT JOIN hosts h ON h.id = c.host_id"
)


def _item(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "title": row["title"],
        "updated_at": z(row["updated_at"]),
        "finding_id": row["finding_id"],
        "finding_title": row["finding_title"],
        # The container the conversation is about, by name (None once its row is pruned).
        "container_name": row["container_name"],
        # The host the conversation is about: its key for links, and what it is called.
        "host_key": row["host_key"],
        "host_name": row["host_name"],
    }


def list_conversations(conn: sqlite3.Connection, limit: int = 200) -> list[dict]:
    rows = conn.execute(f"{_SELECT} ORDER BY c.updated_at DESC, c.id LIMIT ?", (limit,))
    return [_item(r) for r in rows]


def count_conversations(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT count(*) FROM conversations").fetchone()[0]


def get_conversation(conn: sqlite3.Connection, id: str) -> dict | None:
    row = conn.execute(f"{_SELECT} WHERE c.id = ?", (id,)).fetchone()
    return _item(row) if row else None


def conversation_for_finding(conn: sqlite3.Connection, finding_id: int) -> dict | None:
    """The conversation linked to this finding, if there is one."""
    row = conn.execute(f"{_SELECT} WHERE c.finding_id = ?", (finding_id,)).fetchone()
    return _item(row) if row else None


def conversation_for_container(conn: sqlite3.Connection, container_id: str) -> dict | None:
    """The conversation linked to this container (by Docker id), if there is one."""
    row = conn.execute(f"{_SELECT} WHERE c.container_id = ?", (container_id,)).fetchone()
    return _item(row) if row else None


def conversation_for_host(conn: sqlite3.Connection, host_id: int) -> dict | None:
    """The conversation linked to this host, if there is one."""
    row = conn.execute(f"{_SELECT} WHERE c.host_id = ?", (host_id,)).fetchone()
    return _item(row) if row else None


def conversation_ids_by_finding(conn: sqlite3.Connection) -> dict[int, str]:
    """Every linked finding's conversation id, in one query (for the findings list)."""
    rows = conn.execute(
        "SELECT finding_id, id FROM conversations WHERE finding_id IS NOT NULL"
    ).fetchall()
    return {r["finding_id"]: r["id"] for r in rows}


def delete_conversation(conn: sqlite3.Connection, id: str) -> None:
    with transaction(conn):
        conn.execute("DELETE FROM conversations WHERE id = ?", (id,))
