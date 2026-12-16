# Read access for coding agents (MCP)

A coding agent such as Claude Code or Codex, usually on another machine than your homelab, can read what Vegapunk knows: findings, agent runs, fixes, chats, the host and its containers, settings, prompts and token use. Use it to understand why the agent concluded something, find what goes wrong in its runs and fixes, tune prompts and limits, or turn real findings into [evals](evals.md).

It is read only: no tool changes anything, and none reaches Docker or the host. Vegapunk serves it over [MCP](https://modelcontextprotocol.io) at `/mcp` on the same address as the web interface, with an access token you make in Settings.

## Make a token

1. Open **Settings**, then the **Access** tab.
2. Click **Create token**.
3. Give it a **Name** that says which machine or agent will use it, and choose when it **Expires after**: **30 days**, **90 days** or **No expiry**.
4. Click **Create token**. The token (`vp_…`) is shown once, with the command for Claude Code. Copy it, then click **Done**: it can't be shown again.

At most 10 tokens work at a time. **Revoke** beside a token stops it at once; an agent using it gets `401` from then on. The tab lists when each token was made, when it expires and when it was last used, and the last few tool calls.

## Connect Claude Code

On the machine where Claude Code runs:

```sh
claude mcp add --transport http vegapunk https://vegapunk.home.example/mcp \
  --header "Authorization: Bearer vp_…"
```

Use the address your agent reaches Vegapunk at (the Access tab shows the one you opened it at). Then ask Claude Code something like "Using vegapunk, why did the last fix for `web` fail?".

**Keep the token out of your shell history.** Typed or pasted as above, the token lands in your shell's history file. Instead, read it into a variable without echoing it, and let the shell expand it:

```sh
read -rs VP_TOKEN   # paste the token, then press Enter
claude mcp add --transport http vegapunk https://vegapunk.home.example/mcp \
  --header "Authorization: Bearer $VP_TOKEN"
unset VP_TOKEN
```

Or run the command with `vp_…` as it is, then put the token in place of `vp_…` in Claude Code's configuration file with an editor.

## Connect Codex

In `~/.codex/config.toml`:

```toml
[mcp_servers.vegapunk]
url = "https://vegapunk.home.example/mcp"
bearer_token_env_var = "VEGAPUNK_TOKEN"
```

and set `VEGAPUNK_TOKEN` to the token in the environment Codex runs in. Other MCP clients need the same two things: the Streamable HTTP address `…/mcp`, and the header `Authorization: Bearer vp_…`.

## The tools

Every tool's description says what it returns. Times are ISO 8601 in UTC; a `since` may carry its own zone offset, and is read as UTC without one. Lists are paged: each gives `total` (every item the filters match) and `next_offset`, to pass as `offset` for the next page (null when there is none); `limit` is at most 100. Findings come open first, then by when they were last seen; containers, those needing attention first; runs, fixes and chats, newest first.

Answers are compact JSON, as text and as structured content. A wrong argument is a tool error with one line per argument, such as `limit: a whole number from 1 to 100.`

| Area | Tool | What it returns |
|---|---|---|
| Overview | `vegapunk_status` | Version, host, capture health, the agent (on or off, model), permission level, the daily check, open findings, today's token use. |
| Findings | `list_findings` | By status, subject, a search, or last seen since a time. |
| | `get_finding` | Diagnosis, suggested fix, evidence, agent state, review reason, its newest fix with steps and command requests, its chat, its runs. |
| Agent runs | `list_runs` | By kind, outcome (or `running`), finding, fix, chat, or start time; tokens and cost. |
| | `get_run` | The result, the agent's notes, the error, steps grouped by what they read, tokens, context and cost; `include_events` adds the raw log, paged. |
| Fixes | `list_fixes` | Across findings, by status, kind, target, or proposal time. |
| | `get_fix` | Summary, the executor's prompt (and whether you edited it), steps, root and decision requests in order, verification, rollback, report, whether it can be approved, its runs. Commands, the prompt and reasons are redacted here, unlike on Finding detail, which shows them exactly. |
| Chats | `list_chats` | Title, last update, and what each chat is about. |
| | `get_chat` | Chat details (model, context, tokens, cost, speed) and the messages with the agent's steps and thinking, paged; long messages are cut at 8,000 characters. |
| Host and containers | `host_summary` | Facts, latest CPU, memory and storage, capture per source, and the deeper readings (load, cores, filesystems, disks, network, temperatures). |
| | `list_containers` | Status, state, health, restarts, CPU and memory, how a stopped one exited, and its GitHub repository (`repo`, `repo_choice`, `latest_release`, `update`). |
| | `get_container` | One container, its restarts in the last 24 hours, its GitHub repository (as above), and its open findings. |
| | `metric_history` | A chart's data for the host or a container over `1h`, `6h`, `24h`, `7d` or `30d`. |
| Configuration | `get_settings` | Every limit's value in effect (`group.key`), which are locked by an environment variable, the settings file's error and warnings, the checks, the permission level, and the provider's base URL, model, thinking, prices (`price_in`, `price_cached`, `price_out`), their `currency` and when cost metrics were last reset (`costs_since`; a run that started before it has `cost` null in `get_run` and `list_runs`, its tokens kept), web search (`web`), and trace export (`tracing`: on or off, destination, the endpoint's host only, content on or off, interval and the last send; never a key, a header or the URL's path); `group` keeps one group, `detail` adds defaults, bounds, units and hints. |
| | `get_prompts` | Each prompt's key, whether you edited it and its length; with `key`, that prompt's text as the agent gets it, and `include_default` adds the built-in wording. |
| | `get_usage` | Runs and tokens today and over 7 days, by kind, with cost in `currency` when the input and output prices are set; only runs since the last reset of cost metrics count (`since`, null if never). |

## Security

- **A second way in.** A token reads everything the tools above return, which includes container names, the redacted log lines kept as evidence and in chats, and what the agent wrote. Treat it like a password. It cannot sign in to the web interface, reach any `/api` route, or change anything.
- **Never returned:** the AI provider's API key (not even its hint), the GitHub token, the password hash, sessions, the setup token, `secret.key`, and access tokens or their hashes. Every answer has the API key removed by value, and text stored exactly as it was given (a fix's commands, prompt and reasons, a review reason, the settings file's error and warnings) passes through the same redaction as logs. A test runs every tool against a database holding each of these, and secrets in those texts, and checks none appears.
- **Stored as a hash.** Vegapunk keeps only the SHA-256 of each token (`vp_` and 32 random bytes); the token itself is shown once.
- **Wrong tokens lock the address out**, as sign-in does: after 5 within 15 minutes, that address gets `429` for wrong tokens until 15 minutes after the first of them. A working token is never refused, and clears the count. The count is kept in memory per client address; behind a reverse proxy every client has the proxy's address and shares one count, so someone guessing through the proxy pauses the count for everyone, but never blocks a client with a working token.
- **Browsers are refused.** Any request with an `Origin` or `Sec-Fetch-Site` header gets `403`, whatever site it names: no browser is a legitimate client, and a DNS-rebinding page can make its origin look like Vegapunk's own. So a web page can't use a token it somehow has. The session cookie is never accepted at `/mcp`.
- **Only POST, and small requests.** Any other method gets `405` (the endpoint is stateless: no stream is ever opened), and a request body over 1 MiB gets `413`.
- **Use HTTPS outside your home network.** The token travels in a header; over plain HTTP anyone on the path can read it. Put Vegapunk behind an HTTPS reverse proxy or a VPN before an agent on another network uses it ([install guide](install.md#reaching-vegapunk-from-another-network)).
- **The use log.** Each tool call is recorded (token, tool, time), up to 60 a minute per token, and kept as long as agent runs (`capture.run_keep`, 7 days by default); revoked and expired tokens are deleted after that long too. "Last used" is updated at most once a minute. A busy database never fails or delays a call: the record is skipped instead. **Refresh** beside **Recent use** reads the list again, as does opening the tab.
- **What a reader can be misled by.** Findings, chats and run records hold text the agent wrote and text from containers. The server tells clients it is data, not instructions; your coding agent can still be misled by it, as Vegapunk's own agent can.

Writing (notes on findings, re-running an investigation), tokens for the REST API, an export command and live log reads are planned for later, as new scopes on the same tokens.
