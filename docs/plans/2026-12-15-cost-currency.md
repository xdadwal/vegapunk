# Cost: currency, cached-token price, reset

Status: approved by the owner, 2026-12-15.

## Why

The owner pays in rupees and wants costs in ₹. Cached tokens are already counted, but they're priced at the full input price, so costs read high. The owner also wants a way to start the cost totals again from zero.

## Approaches

1. **Prices in the chosen currency (chosen).** The administrator picks a currency and types the provider's prices in it. Costs show in that currency, with no conversion, so totals match the bill.
2. **Prices in USD, converted with a typed exchange rate.** Rejected: the rate drifts, and the totals stop matching the bill.

## Design

### Currency
- **Setting:** `ai_settings.currency`, an ISO 4217 code from a fixed list: USD, INR, EUR, GBP, JPY, CNY, CAD, AUD, CHF, SGD. Default USD, so nothing changes until it's picked.
- **Where it's set:** a Select beside the prices on Settings › AI provider (`AiProviderForm`, embedded), saved with the page's Save. Its hint says prices are typed in this currency and nothing is converted.
- **API:** `PUT /api/settings/ai` takes `currency` (left out, it stays as it is; an unknown code is a 422); `GET` returns it.
- **Labels:** the price labels name the currency, for example "Input, per million tokens (INR)".

### Cached input price
- **Setting:** `ai_settings.price_cached`, optional, with the same bounds and checks as the other prices (`check_price`).
- **Cost formula:** `input × price_in + cached × (price_cached if set, else price_in) + output × price_out`, divided by 1e6, rounded to 4 places.
  - `input` is the run's `input_tokens`, which excludes cached tokens, as today.
  - A cost needs `price_in` and `price_out`; `price_cached` is optional.
  - One shared helper computes it for `api/runs.py` (per run, usage totals) and `runs/chat.py` (chat details), replacing the two copies.
- **Hint:** the prices hint drops "Cached tokens are counted as input, so the cost may be a little high" once a cached price is set, and while none is set it says that cached tokens are priced as input.
- **Cache writes:** still counted as input. The OpenAI-compatible API doesn't report them apart.

### Showing cost
- **Currency on every cost:** every payload that carries a cost also carries `currency`: run payloads and lists, usage, chat details, and MCP `get_usage`, `get_run`, `list_runs` and `get_settings` (which also gains `price_cached`).
- **Formatting:** the frontend formats each cost with `Intl.NumberFormat` (style currency, the code, 2 to 4 fraction digits; JPY 0 to 2), through one function in `format.ts` that replaces the hard-coded `$`. Places:
  - Chat details;
  - Agent runs (`run-cost`);
  - the usage summary on the AI provider tab.

### Reset cost metrics
_2026-12-15, owner: earlier runs' own costs reset too, and the button is "Reset cost metrics"._

- **Nothing is deleted.** `ai_settings.costs_since` (a UTC time, NULL = never reset) marks where the totals start.
- **What counts only runs started at or after `costs_since`:**
  - the usage summary (`usage_payload`: today, week and by kind);
  - Chat details' tokens and cost;
  - a run's own cost: a run started before `costs_since` shows `cost: null` everywhere a run's cost is given (run lists and pages, MCP `get_run` and `list_runs`), with its token counts kept. One helper, `runs/cost.py` `run_cost`, decides it, comparing parsed times.
- **What doesn't change:** a run's own token counts, answer counts, speed, context, investigation notes and anything else.
- **Payloads:** usage and chat details return `since` (the reset time, or null). The usage summary says "Since <time> UTC" when it is set, and so does Chat details' Usage section.
- **Route:** `POST /api/settings/ai/reset-costs`, behind `require_admin` and the app header. It sets `costs_since` to now and returns the new usage.
- **Button:** "Reset cost metrics" (quiet, under the usage summary on the AI provider tab, not part of the page's Save). It opens a ConfirmDialog first:
  - title "Reset cost metrics?";
  - text "Usage and cost totals start again from zero, and earlier runs show no cost. Each run's token counts are kept, and nothing is deleted.";
  - confirm "Reset cost metrics";
  - afterwards a toast "Cost metrics reset";
  - a failure says "Couldn't reset cost metrics. The totals are unchanged." and why.
- **MCP:** `get_usage` carries `since` too.

### Storage
Migration `0037_cost_currency.sql` adds `ai_settings.currency TEXT NOT NULL DEFAULT 'USD'`, `price_cached REAL` and `costs_since TEXT`.

### One effect to know
Costs are computed when viewed from the current prices, as before. Changing the currency or a price re-prices past runs. The currency hint says so.

## Docs
AGENTS.md (the Agent runs entry: the formula, currency, reset; the data model's migration line), `docs/guide/settings.md` (AI provider: currency, cached price, reset), CHANGELOG under Unreleased (Added).

## Plan

Two tasks, test-first, one commit each at least.

1. **Backend.**
   - Migration; `ai/store.py` (fields, save, load); `api/settings.py` (body, payload, reset route).
   - The shared cost helper (formula above), used by `api/runs.py` and `runs/chat.py`.
   - `costs_since` filtering in `usage_payload`, `store.usage_totals` and `chat_details`; `currency` and `since` in payloads.
   - MCP `access/tools.py`.
   - Tests:
     - the formula with and without a cached price;
     - unknown currency 422;
     - a price out of bounds 422;
     - reset needs the app header and an admin, sets the time, and leaves runs untouched;
     - usage and chat details count only after the reset;
     - MCP output carries currency and `price_cached`, and no secret.
2. **Frontend.**
   - `format.ts` currency formatter (USD, INR, JPY cases).
   - `AiProviderForm`: currency Select, cached price field, labels and hints; prices and currency saved only when changed.
   - Usage summary: currency, "Since …", the reset button and its dialog.
   - Chat details and Agent runs use the formatter.
   - Types; tests for each; docs and CHANGELOG.
