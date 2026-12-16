# Settings

Open Settings from your account at the foot of the sidebar. It has eight tabs: **AI provider**, **Checks**, **GitHub**, **Web search**, **Tracing**, **Limits**, **Prompts** and **Access**. Every field says under it what it does and what it costs.

## Change a setting

1. Change what you need, on one tab or several. A changed tab is marked "edited", and the foot of the page says "Unsaved changes in …".
2. Click **Save** to save every changed tab at once. "Settings saved" confirms it. If a tab fails, Vegapunk opens it and says why.
3. **Reset** puts every changed tab back to what is saved, and sends nothing.

Closing or reloading the browser tab with unsaved changes asks first.

## AI provider

- **Enabled**: off pauses chat, the daily check and investigations, and nothing is sent to your provider. Every setting and the key are kept.
- **Base URL**, **API key** and **Model**: the provider the agent uses for everything. **Test connection** checks the server, lists its models, and measures whether the model's thinking can be changed (a few short requests, about 2,000 tokens). The refresh button beside Model lists the models again. A saved key is only sent to the base URL it was saved for.
- **Thinking** and **Effort**: offered only when Test connection found the model responds to them. One setting for chat, checks and fixes.
- **Currency**: the currency you type the prices in (USD by default; also INR, EUR, GBP, JPY, CNY, CAD, AUD, CHF and SGD). Costs are shown in it and nothing is converted, so they match your bill. Changing it, or a price, re-prices past runs.
- **Input**, **Cached input** and **Output, per million tokens**: optional. With input and output set, the usage summary, Agent runs and Chat details show a cost. Cached input is what your provider charges for tokens it served from its cache; left empty, they are priced as input.
- The usage summary shows runs, tokens and cost for **Today** and the **Last 7 days**, in UTC. To start the totals again from zero:
  1. Click **Reset cost metrics** under the summary.
  2. Click **Reset cost metrics** in the dialog. "Cost metrics reset" confirms it, and the summary and Chat details say "Since" the time you reset. Runs from before the reset show no cost; each run keeps its token counts, and nothing is deleted.
- **Remove API key** asks first; the agent then stops until you enter a key again.

## Checks

- **Run a check every day** and **Time of day**: the daily check, on any half hour in UTC (02:00 by default). One agent run a day, which can make up to 60 requests to your provider.
- **Investigation**: the agent looks into a finding as soon as a rule raises it. Off, findings still appear, without a diagnosis.
- **Agent permission level**: **Observe only**, **Ask first** or **Auto-fix**. See [Fixes](fixes.md#the-agent-permission-level).
- Under them, a line says who host commands run as ("Host commands run as alice (uid 1000, gid 1000), home /home/alice.") or why they can't run. See [host-fixes.md](../host-fixes.md).

## GitHub

Link the repositories your containers are built from, to see each container's latest release beside its running tag and to let the agent read the repository's releases, issues, pull requests and code.

1. Optional: paste a **GitHub token**. Only private repositories need one; code search needs one too. A token GitHub rejects is not saved. Give it read-only access to Contents, Issues, Pull requests and Metadata.
2. Under **Repositories**, **Add a repository**: pick one the token can read, or choose **Other…** and type `owner/name` or its github.com address, then click **Add**. Without a token, type it. **Refresh list**, beside the **Repositories** heading, asks GitHub again for the repositories your token can read (**List my repositories** the first time).
3. Vegapunk matches each container to a repository by its image or name. To choose another, or **None**, use **Repository** on the container's page.

Vegapunk only reads from `api.github.com`, and checks each repository's latest release every 12 hours by default. A newer release never updates a container by itself; only a fix you approve can. See [SECURITY.md](../../SECURITY.md#github).

## Web search

Lets the agent search the web through a SearXNG you run, and read public pages, in chat, checks and investigations. Set SearXNG up first: [Web search](../web-search.md).

- **Enabled**: off by default. Searches go to the engines SearXNG uses, from this host's address.
- **SearXNG address**: its address inside your network, for example `http://searxng:8080`. Its JSON format must be on. **Test** checks it with one search and says why if it fails.
- **Sites checks can open directly**: checks and investigations open only pages their own search found, or pages on these sites and their sub-domains. Chat can open any public page. Empty means none. One domain per line.
- The limits on searches and pages are in **Settings › Limits › Web search** (the link under the fields).

See [SECURITY.md](../../SECURITY.md#web-search).

## Tracing

Records each agent run as an OpenTelemetry trace and sends it to Langfuse or another platform that takes OTLP over HTTP. Chat titles are not traced. The whole walkthrough, and the URL and headers other platforms expect: [Trace export](../tracing.md).

- **Enabled**: off by default.
- **Destination**: **Langfuse**, or **Other OTLP endpoint**.
- For Langfuse: **Region** (EU, US or Self-hosted), **Langfuse address** when self-hosted, **Public key** and **Secret key**. Once saved, the secret key shows only its first and last characters, and is only sent to the address it was saved for: change the region or address and you type it again. **Remove secret key** asks first, then forgets the key alone and turns tracing to Langfuse off.
- For another platform: **Traces URL** (the full URL, usually ending in `/v1/traces`) and **Headers** (**Add header**, at most 10). A saved header's value shows only as a hint; leave it empty to keep it, unless you changed the URL, which asks for it again.
- **Include prompts and answers**: on by default. Traces then carry the prompts, answers, reasoning and tool results, container log lines included (redacted as for the AI provider). Off, they keep timings, tokens, models, tool names and errors only; traces recorded before are sent as they were recorded. With it on, each model call stores its prompt again, so one check or fix can take a few MB of disk, kept for **Data kept** whether sent or not.
- **Send every**: 1, 5, 15 or 60 minutes.
- **Test** sends one empty request with the settings on screen and says whether the platform accepted it. The line beside **Send now** says when traces were last sent and how many, or why sending stopped; **Send now** sends at once.

See [SECURITY.md](../../SECURITY.md#trace-export).

## Limits

Every tunable limit, in folding sections: **Problems** (the rules' thresholds), **Investigations**, **Chat**, **Checks and investigations**, **Fixes**, **Agent tools**, **Model context (logpose)**, **Chat titles**, **Data kept**, **GitHub**, **Web search** and **Sign-in**. A section's title says how many of its settings differ from the default; each field gives its default and bounds. Durations take `s`, `m`, `h` or `d` (`6h`); sizes take KB, MB or GB.

Settings tagged `logpose` are passed to the agent library. In **Model context (logpose)**, set the window to your model's real context window.

These live in `vegapunk.toml` in the data folder, which you can also edit by hand; Vegapunk picks up a change within about 2 seconds, without a restart. How the file works, and what happens when it has a mistake: [install guide, Settings file](../install.md#settings-file).

## Prompts

What the agent is told for each job: **This host** (shared by every job: tell the agent about your setup here), **Web search**, **Chat**, **Checks**, **Fix proposals**, **Fix executor** and **Titles**.

1. Open a section and edit its text. "Changed from default" shows beside a changed field.
2. **Preview** shows what the agent would get, built from fixed example data. Nothing is sent to your provider.
3. **Reset to default** brings back Vegapunk's own wording.
4. Click **Save**.

**Web search** is added to the prompts of chat, checks and proposals only while web search is on; it says when to search and what never to put in a query.

Vegapunk adds the data itself (the host, the finding, the container) after your text, so editing never removes it. The limits that matter (approval, the fix's one container, redaction, evidence checks, tool and time limits) are enforced by code, not by prompts. To measure a change, run the [evals](../evals.md).

## Access

Coding agents such as Claude Code or Codex can read what Vegapunk knows (findings, agent runs, fixes, chats, the host and containers, settings and prompts) over MCP at `/mcp`, with an access token. They can't change anything. Tokens are made and revoked at once, with their own buttons: **Save** has nothing to do on this tab.

1. Click **Create token**.
2. Fill in **Name** (which machine or agent will use it) and choose when it **Expires after**: **30 days**, **90 days** or **No expiry**.
3. Click **Create token**. Copy the token, or the Claude Code command shown with it, then click **Done**. The token is shown this once.

**Revoke** beside a token asks first, then stops it at once. **Connect Claude Code** shows the command with `vp_…` in place of a token, and **Recent use** lists the last tool calls: opening the tab reads it again, and so does **Refresh** beside it. At most 10 tokens work at a time. Outside your home network, use HTTPS or a VPN. How to connect other agents, the tools and what they never return: [MCP](../mcp.md).

## Your profile

**Profile**, in the same menu, has three cards: **Details** (display name and username), **Password** (at least 10 characters; changing it signs out every other browser) and **Sign-in and sessions** (when this sign-in ends, how many others are open, and **Sign out other sign-ins**). A sign-in lasts 30 days by default (`sign_in.session_lifetime`). Five failed sign-ins within 15 minutes pause sign-in for everyone until 15 minutes after the first.

## Good to know

- The settings file holds no secrets. The API key and the GitHub token stay encrypted in the database, and the admin password is kept there as a hash.
- `VEGAPUNK_CAPTURE_INTERVAL`, when set, overrides the capture interval, and Limits shows it read-only.
- A link can open a section: `/settings?tab=limits&open=sign_in`.
