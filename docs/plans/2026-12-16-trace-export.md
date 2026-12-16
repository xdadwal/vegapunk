# Trace export (OpenTelemetry) — design

Decided 2026-12-16 by the owner: send the agent's traces to an evaluation platform, Langfuse for now, through logpose 0.3.0's `send_traces`, on a schedule set in Settings, **with prompts and answers**. The solution must work with other platforms that take OTLP/HTTP.

## Why

The owner wants to watch and evaluate the agent's runs (chats, checks, investigations, fix proposals, fixes) in Langfuse: inputs, outputs, tool calls, tokens, cost and latency, so prompts and models can be compared and judged.

## Goals

- Every agent run but chat titles records OpenTelemetry GenAI traces while trace export is on, with content (prompts, answers, reasoning, tool arguments and results) unless the administrator turns content off.
- A background task sends finished traces to one destination on a schedule (every 1, 5, 15 or 60 minutes), and on demand ("Send now").
- One destination at a time: **Langfuse** (a preset) or **Other OTLP endpoint** (any OTLP/HTTP traces URL with headers).
- A trace can be matched to the Vegapunk run it came from.

## Non-goals

- More than one destination at once; metrics or logs export; OTLP/gRPC or protobuf (logpose sends OTLP/HTTP JSON only).
- Importing scores or evaluations back from Langfuse.
- Tracing evals (`python -m vegapunk eval`) and chat titles.
- A Collector or any image shipped with Vegapunk.

## Anti-goals

- A secret (Langfuse secret key, header values, the AI key, the GitHub token) ever returned by an API, shown in full, logged, put in a URL or in MCP output.
- Traces carrying text Vegapunk would not send to the AI provider: content is only what the agent was given or wrote, which Vegapunk already redacts.
- Tracing slowing a run or failing it: recording and sending must never break a run.

## Approaches considered

1. **Use logpose's tracing and `send_traces` (chosen).** logpose records spans in its SQLite store and sends them with a stored cursor, retries and batching. Vegapunk only turns tracing on, keeps traces somewhere lasting, schedules sends and holds the settings.
2. Use the OpenTelemetry SDK with an OTLP exporter. New major dependencies, and a second tracing system beside logpose's. Rejected.
3. Write Langfuse's own ingestion API. Langfuse-only, so other platforms need another path. Rejected.

## What logpose does and what Vegapunk does

- **logpose** (`Tracing`, `send_traces`, `SqliteStore.purge_spans`): records spans per run (`capture_content` adds prompts, outputs, reasoning, tool arguments and results; the configured API key is scrubbed); stores them; encodes OTLP JSON; batches (50 traces, about 4 MiB), retries, holds back refused traces, keeps a cursor and a lock per `name` in the same database.
- **Vegapunk**: turns tracing on per agent; gives the runs that use a throwaway database today a lasting one; links traces to `agent_runs`; schedules sends; settings, secrets and status; deletes old traces; the endpoint and header checks.

## Design

### Recording

- `Tracing(capture_content=<setting>, service_name="vegapunk")` is passed to `build_agent` for chat, the daily and on-demand checks, investigations, "Propose a fix" and the fix executor while trace export is enabled; otherwise `tracing=None` as today. Titles and evals never trace. Read fresh at the start of each run (like `load_web_run`), never kept.
- **Where traces live.** Chat already uses `conversations.db`: its spans stay there. Checks, investigations, proposals and fixes use a throwaway database deleted after the run (the `TemporaryDirectory` scratch in `watch/investigate.py`, `fixes/execute.py`, `ai/operator.py`); while tracing is on they use `<data dir>/traces.db` instead (no session is stored: they run without one, so only run records and spans are written). With tracing off they keep the scratch database exactly as today.
- **Link to Vegapunk runs.** Each traced run passes its `agent_runs` id to logpose as the run id if logpose's `run`/`stream` accept one (check `run_id=`); otherwise put it in the run's request metadata or a span attribute logpose supports. The trace in Langfuse then names the Vegapunk run. Document what was possible.
- **Retention.** Traces older than `capture.run_keep` (default 7 days) are deleted from both databases with logpose's `purge_spans`, by the sender task once an hour. Session deletion (deleting a chat) already deletes its spans in logpose.

### Sending

- `trace/sender.py`, one background task started with capture (like `github/refresh.py` `Refresher`), stopped at shutdown. It wakes every 30 s; when enabled and `interval` has passed since the last pass, or "Send now" was asked, it calls `send_traces` for `conversations.db` and then `traces.db` (if it exists), with the destination's endpoint and headers and `name` = `"vp-" + sha256(endpoint)[:16]`, so a new destination starts its own cursor (and gets the traces still kept) while the old cursor stays. While a call reports neither `caught_up`, `skipped` nor `error`, it calls again at once, at most 5 calls per database per pass.
- Each pass records its outcome: time, traces sent and dropped, caught up or not, and the first error (one line, scrubbed of every secret, never a header). Shown in Settings and in MCP.
- A pass never runs twice at once; logpose's lock also guards each database.

### Destination

- **Langfuse**: region EU (`https://cloud.langfuse.com`), US (`https://us.cloud.langfuse.com`) or self-hosted (a base URL the administrator types, such as `http://langfuse:3000`); endpoint `<base>/api/public/otel/v1/traces`; header `Authorization: Basic base64(<public key>:<secret key>)`.
- **Other OTLP endpoint**: the full traces URL (for example `…/v1/traces`) and up to 10 headers (name and value).
- **Checks**: URL `http` or `https` only, no user info, no query or fragment, printable, at most 2,000 characters; `http` is allowed for a self-hosted platform on the LAN (its hint says the traces then cross the network unencrypted). Header names `[A-Za-z0-9-]{1,64}`, not `Content-Type`, `Content-Length` or `Host`; values one printable line of at most 4,096 characters. Public key and secret key one printable line of at most 200 characters.
- **Test**: `POST /api/settings/tracing/test` sends one empty OTLP request (`{"resourceSpans": []}`) to the endpoint with the headers (the saved secret, or the one typed) and says: works (2xx), key or header rejected (401/403), not found (404: wrong URL or path), other status, or can't be reached. Ten-second timeout. Sends no trace.

### Storage and API

- Migration `0038_trace_settings.sql`: one row `trace_settings` (id 1): `enabled` (0), `destination` (`langfuse` | `otlp`), `langfuse_region` (`eu` | `us` | `self`), `langfuse_url`, `public_key`, `secret_key` (encrypted with `crypto.py`), `otlp_url`, `otlp_headers` (JSON object of name to value, encrypted as a whole), `capture_content` (1), `interval_minutes` (5; 1, 5, 15 or 60), and the last pass: `last_at`, `last_sent`, `last_dropped`, `last_caught_up`, `last_error`.
- `GET /api/settings/tracing`: everything but secrets; the secret key and each header value as a hint (`key_hint`'s rule) and `secret_set`; the last pass. `PUT`: the fields; a secret left out keeps the saved one, an empty string clears it; a header sent with value `null` keeps its saved value. Behind `require_admin` and the app header like every write. `POST /api/settings/tracing/send` asks for a pass now (202; 409 when disabled or not configured).
- MCP `get_settings` gains `tracing`: enabled, destination, the endpoint's host only, content on or off, interval, last pass. Never a key, header name's value or the full URL path's secrets (there are none in the path by the checks above).

### Settings tab

"Tracing", after "Web search", saved with the page's Save like the others (`SectionHandle`). Every control has a hint (AGENTS.md: say what a setting does, at the setting).

- **Enabled** — "Records each agent run as a trace and sends it to the platform below. Chat titles are not traced."
- **Destination** — Langfuse / Other OTLP endpoint.
- Langfuse: **Region** (EU, US, Self-hosted), **Langfuse address** when self-hosted, **Public key**, **Secret key** (masked hint once saved, with Remove behind a ConfirmDialog as for the API key).
- Other: **Traces URL**, **Headers** (rows of name and value, add and remove; saved values shown as hints).
- **Include prompts and answers** (on by default) — "Traces carry what the agent was given and wrote: prompts, answers, reasoning, tool inputs and results, including container log lines (redacted as for the AI provider). Off, traces keep timings, tokens, models, tool names and errors only."
- **Send every** — 1, 5, 15 or 60 minutes.
- **Test** (button), and the last pass: "Last sent 10:42 AM UTC: 12 traces." or the error, with **Send now** (quiet).

### Docs

- `docs/tracing.md` (user guide): turning it on with Langfuse (cloud and self-hosted), what is sent, other platforms with the URL and header each expects (Arize Phoenix, LangSmith, Braintrust, Honeycomb, Grafana Tempo or an OpenTelemetry Collector; say these are from their documentation and not tried), how much each shows (Langfuse reads the GenAI conventions; others vary).
- `docs/guide/settings.md` section, `docs/README.md` index, SECURITY.md (a new outbound path; content leaves the host; secrets encrypted), AGENTS.md (scope line, a "Trace export" convention, data model, Settings page tabs), CHANGELOG Added.

## Left to the builder

The module layout under `backend/vegapunk/trace/`, the exact test list, how the sender learns "Send now" (an `asyncio.Event`), and how `traces.db` is created and passed. Tests make no real network call (inject the sender's HTTP and `send_traces` as `create_app(make_*)` does elsewhere).
