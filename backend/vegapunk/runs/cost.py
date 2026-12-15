"""The cost of agent runs, from the prices on the AI provider tab: the one formula used by
the run list and page, the usage summary and a chat's details. Costs are computed when
viewed, from the current prices, in the currency they were typed in (nothing is
converted)."""

import sqlite3
from dataclasses import dataclass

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
