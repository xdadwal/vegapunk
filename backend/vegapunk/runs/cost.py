"""The cost of agent runs, from the prices on the AI provider tab: the one formula used by
the run list and page, the usage summary and a chat's details. Costs are computed when
viewed, from the current prices, in the currency they were typed in (nothing is
converted)."""

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

# ISO 4217 codes the administrator can pick; the first is the default.
CURRENCIES = ("USD", "INR", "EUR", "GBP", "JPY", "CNY", "CAD", "AUD", "CHF", "SGD")
DEFAULT_CURRENCY = CURRENCIES[0]


@dataclass(frozen=True)
class Prices:
    """Prices per million tokens. `since`: the totals start at this UTC time (a reset),
    None when never reset."""

    price_in: float | None = None
    price_out: float | None = None
    price_cached: float | None = None
    currency: str = DEFAULT_CURRENCY
    since: str | None = None

    @property
    def priced(self) -> bool:
        return self.price_in is not None and self.price_out is not None

    def counts(self, started_at: str) -> bool:
        """Whether a run started at `started_at` counts towards costs: never reset, or
        started at or after the reset. Compared as times, not text, so "…:00Z" and
        "…:00.000000Z" are the same instant."""
        if not self.since:
            return True
        return datetime.fromisoformat(started_at) >= datetime.fromisoformat(self.since)


def prices_of(conn: sqlite3.Connection) -> Prices:
    row = conn.execute(
        "SELECT price_in, price_out, price_cached, currency, costs_since "
        "FROM ai_settings WHERE id = 1"
    ).fetchone()
    if row is None:
        return Prices()
    currency = row["currency"] if row["currency"] in CURRENCIES else DEFAULT_CURRENCY
    return Prices(
        row["price_in"], row["price_out"], row["price_cached"], currency, row["costs_since"]
    )


def cost_of(input_tokens: int, cached_tokens: int, output_tokens: int, prices: Prices):
    """input x price_in + cached x (price_cached, else price_in) + output x price_out, per
    million tokens, to 4 places. `input_tokens` excludes the cached ones. None unless the
    input and output prices are set."""
    if not prices.priced:
        return None
    cached_price = prices.price_cached if prices.price_cached is not None else prices.price_in
    return round(
        (
            input_tokens * prices.price_in
            + cached_tokens * cached_price
            + output_tokens * prices.price_out
        )
        / 1e6,
        4,
    )


def run_cost(run: Mapping, prices: Prices) -> float | None:
    """One run's own cost: None for a run started before the last reset of cost metrics
    (its tokens are kept), else `cost_of` its tokens. The one place a run's cost is made."""
    if not prices.counts(run["started_at"]):
        return None
    return cost_of(
        run["input_tokens"] or 0, run["cached_tokens"] or 0, run["output_tokens"] or 0, prices
    )
