# Read access for external agents over MCP (2026-12-09)

A coding agent (Claude Code, Codex, …), usually on another machine than the homelab, should be
able to read everything Vegapunk knows (findings, agent runs, fixes, chats, host and container
data, settings, prompts, usage) to understand how it works, find what goes wrong in its runs and
fixes, and build evals. Read only in this version; built so write access can be added later.
Branch `mcp-read-access`.

## Decisions (owner, 2026-12-09)

- **D1. MCP, not a REST token API, for now.** An endpoint at `/mcp` serving read-only tools.
  Writing (notes on findings, steering investigations, re-runs), bearer tokens on the REST API,
  an export command and live log reads are later and must not be designed out.
- **D2. The official `mcp` Python package** (MIT, 2.3.0 on 2026-12-09), mounted in the FastAPI
  app, Streamable HTTP transport, stateless (each call stands alone; a restart breaks nothing).
  New major dependency, approved by the owner; record it in AGENTS.md (Tech stack) and
  THIRD_PARTY_NOTICES.md.
- **D3. Access tokens with scopes.** Made on a new Settings tab, **Access**: a name, an expiry
  (30 days, 90 days, none), shown once (`vp_` + random), stored only as a hash (SHA-256 of a
  high-entropy secret; no salt needed), at most 10, listed with created, last used, expires and
  scopes, revocable behind a ConfirmDialog. The only scope now is `read`; the column holds a set
  of scopes so `findings:write` and the like add writing without a redesign. Tokens work only on
  `/mcp` in this version, never on `/api`.
- **D4. Never exposed through MCP:** the AI provider key, the GitHub token, password hashes,
  sessions, the setup token, `secret.key`, access tokens or their hashes. No Docker or host call:
  tools read only what Vegapunk stored (already redacted where it came from a container). A test
  walks every tool's output for secrets.

## Request lifecycle

1. `POST /mcp` with `Authorization: Bearer vp_…` and a JSON-RPC 2.0 body (`initialize`,
   `tools/list`, `tools/call`).
2. Before the MCP layer: any method but POST is 405 (no stream is ever opened); any request
   carrying `Origin` or `Sec-Fetch-Site` is refused, whatever it names (no browser is a client,
   and DNS rebinding can make an origin look like Vegapunk's own); a body over 1 MiB is 413; the
   token is hashed and looked up (unknown, revoked or expired: 401). A working token always
   passes and clears its address's count; wrong ones count, and 5 within 15 minutes (sign-in's
   constants) give that address 429 for wrong tokens only. The tool then checks the token still
   works and that its scopes allow the tool (all need `read`). The app-header CSRF rule does not apply
   to `/mcp` (a bearer token is never sent by a browser on its own); the session cookie is never
   accepted there.
3. The MCP layer validates the tool name and arguments against each tool's input schema.
4. The tool opens the database and calls the same read functions the web UI uses, shaping the
   result for a model: summary first, long text cut, lists paged. Results carry
   `structuredContent` (matching an output schema) and text.
5. The token's `last_used_at` is updated and one use-log row (token, tool, time) is written; the
   log is pruned with agent runs (`capture.run_keep`).
6. Tool errors ("No fix 42.") are results with `isError: true`; protocol errors are JSON-RPC
   errors.

## Tools (read only)

| Area | Tools |
|---|---|
| Overview | `vegapunk_status`: version, host, capture health, agent on/off, model, permission level, today's usage |
| Findings | `list_findings` (status, subject, since, paging), `get_finding` (diagnosis, evidence, agent state, review reason, its fix) |
| Agent runs | `list_runs` (kind, finding, fix, outcome, since), `get_run` (result, notes, steps by subject, tokens, cost; raw events on request) |
| Fixes | `list_fixes` (status, kind, subject, since; new query across findings), `get_fix` (prompt, steps, root requests in order, verification, rollback, report) |
| Chats | `list_chats`, `get_chat` (messages, steps, details) |
| Host and containers | `host_summary`, `list_containers`, `get_container`, `metric_history` |
| Configuration | `get_settings` (limits in effect, checks, permission level, provider base URL and model, never the key), `get_prompts` (with "edited"), `get_usage` |

Descriptions say what each returns, in the UI's words, and that times are UTC.

## Use cases

Explaining a fix or finding; debugging the agent itself (lost evidence, runs that hit limits);
prompt and limit tuning; cost and usage; building eval scenarios from real findings; health
reports; a second opinion on a diagnosis; checking real data while developing Vegapunk.

## Tasks

1. Dependency: `uv add mcp`; THIRD_PARTY_NOTICES.md; Dockerfile still builds.
2. Migration `0032_access_tokens.sql`: `access_tokens` (id, name, token_hash unique, scopes,
   created_at, expires_at, last_used_at, revoked_at) and `access_token_uses` (token_id, tool, at).
   Store module, prune in `capture/rollup.py`.
3. Routes for the Access tab, signed-in admin and app header: list, create (returns the token
   once), revoke. Settings > Access tab (design-system components, hints at every field), guide
   page section.
4. `/mcp`: mount, Origin check, token auth with lockout, scope check, use log; excluded from the
   app-header middleware and from cookie auth.
5. The tools, reusing `api/payloads.py`, `api/queries.py`, `runs/store.py`, `fixes/store.py` and
   the conversation readers; `list_fixes` and `since` filters added to the stores.
6. Tests: every tool (via the SDK's in-process client), auth (missing, wrong, expired, revoked
   token, lockout, cookie refused, Origin refused), scopes, secrets never in any output, use log.
7. Docs: `docs/mcp.md` (connect from Claude Code and Codex, tool list, security), SECURITY.md
   (a second way in), `docs/install.md` (HTTPS outside the home network), guide Settings page,
   AGENTS.md (decisions, conventions), CHANGELOG.

Checks: `make check`; smoke test.
