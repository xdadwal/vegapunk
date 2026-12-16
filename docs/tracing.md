# Trace export

Vegapunk can record each agent run as an OpenTelemetry trace and send it to an evaluation or observability platform, so you can watch, compare and judge its runs: what it was asked, which tools it called with what, what each returned, what it answered, and the tokens, time and model of each step. It is off until you turn it on.

**Langfuse** is built in. Any other platform that takes OTLP over HTTP works with its traces URL and headers.

## What is traced

- **Traced:** chat answers, the daily check and "Run check now", investigations, "Propose a fix", and the fix executor. A check or a proposal asks the model twice in one run (it investigates, then answers in a fixed shape), and a fix is asked afterwards what it achieved: each of those requests is its own trace.
- **Never traced:** chat titles, and evals (`python -m vegapunk eval`).
- **Each trace names its Vegapunk run.** Its run id is `vegapunk-run-<id>-<part>-<random>`, where `<id>` is the run's number in Vegapunk's agent run records (the `id` that MCP's `list_runs` and `get_run` give), and every span carries the metadata `vegapunk.run_id` and `vegapunk.kind` (chat, check, investigation, proposal or fix). Chat traces also carry the chat's id as their session, so Langfuse groups a chat's answers.
- Traces follow the OpenTelemetry GenAI conventions (`invoke_agent`, `chat`, `execute_tool` spans with `gen_ai.*` attributes) and carry `service.name` `vegapunk`.

## What is sent

With **Include prompts and answers** on (the default), a trace carries what the agent was given and wrote: the system prompt, the questions, its answers and reasoning, and each tool call's input and result, including container log lines. That is the same text Vegapunk sends your AI provider, already redacted the same way; where the AI provider's API key itself turns up in that text (in a log line the agent read, say), it is replaced by a marker that keeps its first six characters and its length (logpose's own scrub; a key shorter than 12 characters is not replaced at all). Turned off, traces keep only timings, token counts, models, tool names and errors. The switch applies to runs from the moment you save it: traces already recorded with content are still sent with their content, including after you turn export off and on again while they are kept.

**This text leaves your host.** It goes to the platform you choose, so choose one you would trust with your logs, or run it yourself.

## Turn it on with Langfuse

1. In Langfuse, open your project's **Settings**, then **API keys**, and create a key pair.
2. In Vegapunk, open **Settings**, then the **Tracing** tab.
3. Turn on **Enabled**.
4. Leave **Destination** on **Langfuse** and pick the **Region** your project is in: **EU** (`cloud.langfuse.com`), **US** (`us.cloud.langfuse.com`) or **Self-hosted**. For a Langfuse you run, choose **Self-hosted** and type its base address in **Langfuse address**, for example `http://langfuse:3000`.
5. Paste the **Public key** (`pk-lf-…`) and the **Secret key** (`sk-lf-…`).
6. Click **Test**. It sends one empty request and says whether Langfuse accepted it, refused the keys, or couldn't be reached. It sends no trace.
7. Click **Save**.

Vegapunk sends to `<address>/api/public/otel/v1/traces` with `Authorization: Basic` made from the two keys. Traces appear in Langfuse after the next send: every 5 minutes by default (**Send every**: 1, 5, 15 or 60 minutes), or at once with **Send now**. The line beside **Send now** says when the last send was and how many traces it sent, or why it stopped.

A self-hosted Langfuse on the same Docker network as Vegapunk can be reached by its service name. With an `http://` address the traces cross your network unencrypted.

## Other platforms

Choose **Other OTLP endpoint**, type the full **Traces URL**, and add the **Headers** the platform asks for (at most 10; values are stored encrypted and never shown again). Vegapunk sends OTLP over HTTP as JSON (`Content-Type: application/json`), not protobuf and not gRPC. Headers Vegapunk sets itself (`Content-Type`, `Content-Length`, `Host`) and those that control how the request is carried (`Transfer-Encoding`, `Connection`, `Content-Encoding`, `Expect`, `Keep-Alive`, `Upgrade`, `TE`, `Trailer` and any `Proxy-…`) are refused.

These URLs and headers are taken from each platform's documentation and have not been tried with Vegapunk. Whether a platform takes OTLP as JSON, and how much of the GenAI conventions it shows, varies: Langfuse reads them fully; others may show the spans and their attributes without a view made for agents. **Test** says whether the endpoint answers and takes your key, not whether it will show traces the way you want.

| Platform | Traces URL | Headers |
| --- | --- | --- |
| Arize Phoenix (self-hosted) | `http://phoenix:6006/v1/traces` | none, or `Authorization: Bearer <API key>` with authentication on |
| LangSmith | `https://api.smith.langchain.com/otel/v1/traces` (EU: `https://eu.api.smith.langchain.com/otel/v1/traces`) | `x-api-key: <API key>`, and optionally `Langsmith-Project: <project>` |
| Braintrust | `https://api.braintrust.dev/otel/v1/traces` | `Authorization: Bearer <API key>`, `x-bt-parent: project_name:<project>` |
| Honeycomb | `https://api.honeycomb.io/v1/traces` (EU: `https://api.eu1.honeycomb.io/v1/traces`) | `x-honeycomb-team: <API key>` |
| Grafana Tempo, or an OpenTelemetry Collector | `http://<collector>:4318/v1/traces` | whatever the collector is set to require |

A Collector in your own stack can also take the traces and pass them on to anything it supports, in any format.

## How long traces are kept

Traces wait in Vegapunk's data volume until they are sent: chat traces in `conversations.db`, beside the chat, and the others in `traces.db`. They are deleted once they are older than the agent run records (**Settings › Limits › Data kept**, 7 days by default), sent or not, and a chat's traces go when you delete the chat. A trace the platform refuses on its own is held back and tried again; after a later trace is accepted it is skipped, and the last send counts it as refused.

**Disk use.** With **Include prompts and answers** on, each model call in a run stores the prompt it was sent again, and that grows with every turn (each attribute is capped at 64,000 characters). One check, investigation, proposal or fix can take a few MB in `traces.db`, and a long chat adds as much to `conversations.db`. They are kept for **Data kept** even after they are sent, and the files don't shrink when old traces are deleted (the space is reused for new ones). On a small disk, turn **Include prompts and answers** off or shorten **Data kept**.

**A damaged `traces.db`.** Runs carry on untraced, but every send reports an error on the tab. Stop Vegapunk (`docker compose stop`), delete `traces.db` from the data volume, and start it again: only traces not yet sent are lost.

Changing the destination's address (the region, the Langfuse address or the traces URL) starts sending again from the oldest trace still kept, so the new address gets those too. The place a send left off is kept per address, not per key: pointing the same address at another project with new keys (another Langfuse project in the same region, say) does not send again what the old project already got.

Your saved secret key and header values are only ever sent to the address they were saved for. When you change the address, Vegapunk asks you to type them again before it saves or tests, so a mistyped or changed address can't receive them.

## Turning it off

Turn off **Enabled** and save. Runs that start after that record no traces, and nothing more is sent; a run already under way records its trace until it ends; traces already recorded stay until they are deleted as above. **Remove secret key** forgets the Langfuse secret key, and nothing else you changed on the tab, and turns trace export to Langfuse off. It and **Test** work while **Enabled** is off. **Send now** works only while Vegapunk captures data (always, in the container).

See [SECURITY.md](../SECURITY.md#trace-export).
