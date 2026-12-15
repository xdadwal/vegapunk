"""Cost of agent runs: the currency, the cached-token price, and resetting the totals
(`runs/cost.py`, `PUT /api/settings/ai`, `POST /api/settings/ai/reset-costs`)."""

from datetime import UTC, datetime, timedelta

import pytest

from tests.conftest import NO_APP_HEADER
from vegapunk.db import connect
from vegapunk.runs import store
from vegapunk.runs.cost import CURRENCIES, Prices, cost_of
from vegapunk.runs.store import RunUsage

SECRET = "sk-SECRETSECRET1234"
URL = "https://api.example.com/v1"
NOW = datetime.now(UTC)
BASE = {"base_url": URL, "model": "x", "api_key": SECRET}


@pytest.fixture
def db(settings, signed_in):
    c = connect(settings.db_path)
    c.execute(
        "INSERT INTO conversations (id, title, created_at, updated_at) "
        "VALUES ('c1', 'Why?', '2026-12-05T11:00:00Z', '2026-12-05T12:00:00Z')"
    )
    c.commit()
    yield c
    c.close()


def make(db, kind="chat", at=NOW, usage=None, **kw):
    rid = store.start_run(db, kind, model="m", now=at, **kw)
    store.finish_run(
        db,
        rid,
        outcome="done",
        usage=usage or RunUsage(1, 1000, 100, 500, 0),
        now=at + timedelta(seconds=2),
    )
    return rid


def put(client, **fields):
    return client.put("/api/settings/ai", json={**BASE, **fields})


# ---- the formula ------------------------------------------------------------------------


def test_cached_tokens_are_priced_as_input_while_no_cached_price_is_set():
    prices = Prices(price_in=2, price_out=10)
    assert cost_of(1000, 500, 100, prices) == round((1000 + 500) * 2 / 1e6 + 100 * 10 / 1e6, 4)


def test_a_cached_price_prices_cached_tokens_on_their_own():
    prices = Prices(price_in=2, price_out=10, price_cached=0.5)
    # 1000 x 2 + 600 x 0.5 + 100 x 10 = 3300 per million
    assert cost_of(1000, 600, 100, prices) == 0.0033


def test_a_cost_needs_the_input_and_output_prices():
    assert cost_of(1, 1, 1, Prices(price_in=2, price_out=None, price_cached=1)) is None
    assert cost_of(1, 1, 1, Prices(price_in=None, price_out=2, price_cached=1)) is None
    assert cost_of(1, 1, 1, Prices()) is None


def test_the_currencies_are_a_fixed_list_starting_with_usd():
    assert CURRENCIES == ("USD", "INR", "EUR", "GBP", "JPY", "CNY", "CAD", "AUD", "CHF", "SGD")


# ---- settings ---------------------------------------------------------------------------


def test_currency_and_cached_price_save_keep_and_clear(signed_in):
    got = signed_in.get("/api/settings/ai").json()
    assert (got["currency"], got["price_cached"], got["costs_since"]) == ("USD", None, None)
    r = put(signed_in, currency="INR", price_cached=0.25, price_in=1, price_out=4)
    assert r.status_code == 200, r.text
    assert (r.json()["currency"], r.json()["price_cached"]) == ("INR", 0.25)
    kept = signed_in.put("/api/settings/ai", json={"base_url": URL, "model": "y"}).json()
    assert (kept["currency"], kept["price_cached"]) == ("INR", 0.25)
    cleared = put(signed_in, price_cached=None).json()
    assert (cleared["currency"], cleared["price_cached"]) == ("INR", None)


@pytest.mark.parametrize("bad", ["usd", "XYZ", "", None, 5, "INR "])
def test_an_unknown_currency_is_422(signed_in, bad):
    r = put(signed_in, currency=bad)
    assert r.status_code == 422, bad


@pytest.mark.parametrize("bad", [-1, 1000.01, "5", True])
def test_a_cached_price_out_of_bounds_is_422(signed_in, bad):
    r = put(signed_in, price_cached=bad)
    assert r.status_code == 422, bad
    assert signed_in.get("/api/settings/ai").json()["price_cached"] is None


# ---- currency on every cost -------------------------------------------------------------


def test_runs_usage_and_chat_details_carry_the_currency(db, signed_in):
    rid = make(db, conversation_id="c1")
    put(signed_in, currency="JPY", price_in=2, price_out=10, price_cached=0)
    listed = signed_in.get("/api/agent-runs").json()["runs"][0]
    one = signed_in.get(f"/api/agent-runs/{rid}").json()
    usage = signed_in.get("/api/agent-runs/usage").json()
    chat = signed_in.get("/api/agent/conversations/c1/details").json()
    for body in (listed, one, usage, chat):
        assert body["currency"] == "JPY"
    expected = round(1000 * 2 / 1e6 + 100 * 10 / 1e6, 4)
    assert listed["cost"] == one["cost"] == chat["cost"] == expected
    assert usage["week"]["cost"] == expected
    assert usage["since"] is None and chat["since"] is None


# ---- reset ------------------------------------------------------------------------------


def test_reset_needs_the_admin_and_the_app_header(client, signed_in):
    put(signed_in)
    r = signed_in.post("/api/settings/ai/reset-costs", headers=NO_APP_HEADER)
    assert r.status_code == 403
    signed_in.cookies.clear()
    assert signed_in.post("/api/settings/ai/reset-costs").status_code == 401


def test_reset_before_the_provider_is_saved_is_409(signed_in):
    r = signed_in.post("/api/settings/ai/reset-costs")
    assert r.status_code == 409


def test_reset_sets_the_time_and_deletes_nothing(db, signed_in):
    put(signed_in, price_in=2, price_out=10)
    rid = make(db, "check", NOW - timedelta(minutes=5))
    before = signed_in.get(f"/api/agent-runs/{rid}").json()
    r = signed_in.post("/api/settings/ai/reset-costs")
    assert r.status_code == 200, r.text
    usage = r.json()
    assert usage["since"] is not None and usage["since"].endswith("Z")
    assert usage["week"]["runs"] == 0 and usage["week"]["cost"] == 0
    assert usage["today"]["runs"] == 0 and usage["by_kind"] == {}
    assert signed_in.get("/api/settings/ai").json()["costs_since"] == usage["since"]
    after = signed_in.get(f"/api/agent-runs/{rid}").json()
    # Only the earlier run's own cost goes; its tokens and everything else stay.
    assert before["cost"] is not None and after["cost"] is None
    assert {**after, "cost": before["cost"]} == before
    assert db.execute("SELECT count(*) FROM agent_runs").fetchone()[0] == 1


def test_usage_counts_only_runs_after_the_reset(db, signed_in):
    put(signed_in, price_in=2, price_out=10)
    make(db, "check", NOW - timedelta(minutes=5))
    signed_in.post("/api/settings/ai/reset-costs")
    make(db, "check", datetime.now(UTC) + timedelta(seconds=1), usage=RunUsage(1, 100, 10, 0, 0))
    usage = signed_in.get("/api/agent-runs/usage").json()
    assert usage["week"]["runs"] == 1 and usage["week"]["input_tokens"] == 100
    assert usage["by_kind"]["check"]["runs"] == 1
    assert usage["week"]["cost"] == round(100 * 2 / 1e6 + 10 * 10 / 1e6, 4)


def test_chat_details_count_tokens_and_cost_only_after_the_reset(db, signed_in):
    put(signed_in, price_in=2, price_out=10)
    make(db, at=NOW - timedelta(minutes=5), conversation_id="c1")
    signed_in.post("/api/settings/ai/reset-costs")
    later = datetime.now(UTC) + timedelta(seconds=1)
    make(db, at=later, conversation_id="c1", usage=RunUsage(1, 100, 10, 0, 0))
    d = signed_in.get("/api/agent/conversations/c1/details").json()
    assert d["since"] is not None
    # Tokens and cost start again; the answers, the time and the speed don't.
    assert d["tokens"] == {"input": 100, "cached": 0, "output": 10, "reasoning": 0}
    assert d["cost"] == round(100 * 2 / 1e6 + 10 * 10 / 1e6, 4)
    assert d["answers"] == 2
    assert d["first_at"] is not None and d["first_at"] < d["last_at"]


def test_saving_the_settings_keeps_the_reset_time(db, signed_in):
    put(signed_in)
    since = signed_in.post("/api/settings/ai/reset-costs").json()["since"]
    assert put(signed_in, currency="EUR").json()["costs_since"] == since


def test_a_reset_on_a_whole_second_still_counts_runs_later_in_that_second(db, signed_in):
    """Times are compared as text: a reset written without microseconds ("…:00Z") would sort
    after a run at "…:00.500000Z" in the same second and leave it out."""
    from vegapunk.ai.store import reset_costs

    put(signed_in, price_in=2, price_out=10)
    whole = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=1)
    assert reset_costs(db, whole)
    stored = db.execute("SELECT costs_since FROM ai_settings").fetchone()[0]
    assert stored.endswith(".000000Z")
    make(db, "check", whole + timedelta(microseconds=500_000), usage=RunUsage(1, 100, 10, 0, 0))
    make(db, "check", whole - timedelta(microseconds=1), usage=RunUsage(1, 7, 7, 0, 0))
    usage = signed_in.get("/api/agent-runs/usage").json()
    assert usage["week"]["runs"] == 1 and usage["week"]["input_tokens"] == 100
    since = signed_in.get("/api/settings/ai").json()["costs_since"]
    assert since is not None and since.endswith("Z")


# ---- a reset clears earlier runs' own cost ----------------------------------------------


def test_a_run_before_the_reset_has_no_cost_and_keeps_its_tokens(db, signed_in):
    put(signed_in, price_in=2, price_out=10)
    old = make(db, "check", NOW - timedelta(minutes=5))
    assert signed_in.get(f"/api/agent-runs/{old}").json()["cost"] is not None
    signed_in.post("/api/settings/ai/reset-costs")
    new = make(db, "check", datetime.now(UTC) + timedelta(seconds=1))
    listed = {r["id"]: r for r in signed_in.get("/api/agent-runs").json()["runs"]}
    for got in (listed[old], signed_in.get(f"/api/agent-runs/{old}").json()):
        assert got["cost"] is None
        assert (got["input_tokens"], got["cached_tokens"], got["output_tokens"]) == (1000, 500, 100)
    expected = round((1000 + 500) * 2 / 1e6 + 100 * 10 / 1e6, 4)
    assert listed[new]["cost"] == expected
    assert signed_in.get(f"/api/agent-runs/{new}").json()["cost"] == expected


def test_run_cost_compares_times_right_on_a_whole_second():
    from vegapunk.runs.cost import run_cost

    since = "2026-12-15T10:00:00.000000Z"
    prices = Prices(price_in=1, price_out=1, since=since)

    def at(started):
        return run_cost(
            {
                "started_at": started,
                "input_tokens": 1000000,
                "cached_tokens": 0,
                "output_tokens": 0,
            },
            prices,
        )

    assert at("2026-12-15T10:00:00Z") == 1.0  # the same instant, written without microseconds
    assert at("2026-12-15T10:00:00.500000Z") == 1.0
    assert at("2026-12-15T09:59:59.999999Z") is None
    assert at("2026-12-15T09:59:59Z") is None
    # A reset on a whole second written by an older z() ("…:00Z") reads the same.
    old_style = Prices(price_in=1, price_out=1, since="2026-12-15T10:00:00Z")
    assert (
        run_cost(
            {
                "started_at": "2026-12-15T10:00:00.5Z",
                "input_tokens": 1000000,
                "cached_tokens": 0,
                "output_tokens": 0,
            },
            old_style,
        )
        == 1.0
    )
    # Never reset: every run is priced; a run's missing counts read as 0.
    never = Prices(price_in=1, price_out=1)
    assert (
        run_cost(
            {
                "started_at": "2020-01-01T00:00:00Z",
                "input_tokens": None,
                "cached_tokens": None,
                "output_tokens": None,
            },
            never,
        )
        == 0.0
    )
