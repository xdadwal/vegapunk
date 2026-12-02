# Thinking and effort — plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development. Steps use checkbox (`- [ ]`) syntax.

**Goal:** The administrator can turn the agent model's thinking on or off and set its effort, with the controls shown only for what the configured model actually supports, measured by Test connection.

**Owner request (2026-12-02):** "can we toggle thinking and adjust efforts? … these options should be shown as per model's capabilities." Owner's choices: **measure on Test** (not a built-in model table), **one setting for all runs** (not per kind of run), and in the UI the measurement summary with the controls, **chat shows the thinking**, and **runs show the setting they used** (not a usage share of thinking tokens).

## What was checked (2026-12-02)

- logpose's `openai-compat` provider takes `extra_body` (fields merged into every request) and `Agent(..., **provider_kwargs)` forwards it. Vegapunk passes none today, so every run uses the model's default.
- No provider tested says what a model supports: Z.ai's `/models` (the owner's `glm-5.3-flash` at `https://api.z.ai/api/coding/paas/v4`) and Docker Model Runner's list only ids.
- Providers use different fields:
  - GLM on Z.ai: `thinking: {"type": "enabled" | "disabled"}` (documented by Z.ai; not measured here, as the key stays in the app).
  - OpenAI reasoning models: `reasoning_effort`.
  - llama.cpp/vLLM chat templates (Qwen3, DeepSeek, Gemma): `chat_template_kwargs.enable_thinking`.
- Measured on the owner's Docker Model Runner `gemma4` with one short question:

  | Field | Output tokens | Reasoning characters |
  |---|---|---|
  | none | 527 | 2,112 |
  | `reasoning_effort: "low"` | 24 | 0 |
  | `reasoning_effort: "high"` | 600 (cap) | 2,452 |
  | `enable_thinking: false` | 26 | 0 |
  | `enable_thinking: true` | 281 | 1,119 |

  The server accepted every field without error. Unknown fields are usually ignored, not refused, so the only reliable check is whether the reasoning changes.

- Repeated **streamed through logpose** (how Vegapunk sends it):

  | Field | Time | Thinking characters | Output tokens |
  |---|---|---|---|
  | none | 50 s | 1,262 | 327 |
  | `enable_thinking: false` | 3 s | 0 | 27 |
  | `reasoning_effort: "low"` | 55 s | 1,692 | 400 |
  | `reasoning_effort: "high"` | 48 s | 1,427 | 354 |

  Effort had no effect when streamed (the non-streamed "low" above was not reproducible), which is why the margin rule below is needed. gemma4 should come out with a switch and no effort. Docker Model Runner reports no `reasoning_tokens`.
- logpose v0.2.0 needs no change:
  - `extra_body`, forwarded by `Agent`;
  - `CompletionRequest.extra` on `provider.stream()`;
  - `ProviderThinkingDelta` and `Usage.reasoning_tokens`;
  - `ProviderError.status_code`.

  The session keeps `ThinkingBlock`s verbatim, so a conversation's thinking can be read back.

## Decisions (author's calls; change any)

- **Measured, not assumed.** `ai/reasoning.py` holds a fixed list of request shapes. None is free text, and the model never chooses one:
  - Switch `thinking`: `{"thinking": {"type": "enabled"|"disabled"}}`.
  - Switch `template`: `{"chat_template_kwargs": {"enable_thinking": true|false}}`.
  - Effort `reasoning_effort`: `{"reasoning_effort": "low"|"medium"|"high"}`.
- **The probe** (`ai/reasoning.py` `measure(provider, model)`):
  - Uses one fixed question that needs a little reasoning and contains no host data. Each request has a 400-token output cap and 90 s; the whole probe has 8 minutes (measured through logpose on 2026-12-02: the owner's local gemma4 takes about 50 s per thinking request and 3 s with thinking off). Once a switch works, the remaining switch shapes are skipped. No `temperature` is sent, because OpenAI reasoning models refuse it.
  - **A reply reasoned** if any of these hold:
    - thinking text was streamed (`reasoning_content`, `reasoning` or `<think>`, which logpose already splits out);
    - `usage.reasoning_tokens` > 0;
    - hidden reasoning: output tokens ≥ 100 and ≥ 4× the visible answer's length / 4 (a server that hides reasoning and reports no reasoning tokens still counts it as output).
  - **Its amount** is reasoning characters, else reasoning tokens, else output tokens minus the visible answer's estimate.
  - **Steps**, run one after another (a local server serves one request at a time anyway): at most 5 requests and about 2,000 output tokens.
    1. Baseline with no field.
       - If it fails for any reason (404 unknown model, 400, 401, timeout and so on), the probe stops with that error. Nothing is stored.
    2. Switch.
       - If the baseline reasoned: try each switch's *off*. The first one that is accepted and doesn't reason is the model's switch.
       - If the baseline didn't reason: try each switch's *on*. The first one that is accepted and reasons is the switch.
    3. Effort: send `low` then `high`, each together with the switch's *on* when the baseline didn't reason and a switch was found.
       - Supported if both are accepted and there is a clear margin: `low` didn't reason and `high` did, or `high`'s amount is at least 2× `low`'s.
       - One sample each, so the margin guards against noise.
  - **Errors on a shaped request:**
    - Only 400 or 422 means "this shape isn't supported", and the probe moves on.
    - A timeout, 408, 409, 429, 5xx, network error or rejected key stops the probe with "Couldn't check what `<model>` supports: `<reason>`." The earlier measurement is kept.
- **When it runs:** after a successful Test connection or Refresh, the page calls `POST /api/settings/ai/thinking` with `base_url`, `model` and an optional typed `api_key`.
  - The saved-key rule is the same as Test's: the saved key is used only for the base URL it was saved for.
  - The probe runs as a background task (`app.state`, at most one per base URL; a second POST while one runs returns the running one) and the page polls `GET /api/settings/ai/thinking?base_url=&model=` every 2 s. No request stays open for minutes behind a proxy.
  - The page shows "Checking what `<model>` supports…" while it runs.
  - It runs only when a model is entered.
  - It costs a few hundred to 2,000 output tokens, and the Test button's hint says so.
- **Kept per server and model:** table `ai_capabilities` (migration 0023).
  - Columns: `base_url`, `model`, `switch` (NULL, `thinking`, `template`), `effort` (0/1), `reasoned` (did the baseline reason), `measured_at`.
  - Primary key `(base_url, model)`, at most 50 rows, oldest pruned.
  - Every measurement is kept, whatever server is saved: it holds no secret and is keyed, unlike the single-row model list. So testing a new server and then saving it doesn't need a second probe.
  - The poll returns the measurement, so the Selects appear before Save.
  - `GET /api/settings/ai` returns the measurement for the saved base URL and model, or null.
- **The setting** (one for all runs, owner): `ai_settings.thinking` (NULL = model default, `on`, `off`) and `ai_settings.effort` (NULL = model default, `low`, `medium`, `high`), also migration 0023. They are saved by `PUT /api/settings/ai` with the page's Save; left out, they stay as they are (like the prices). An unknown value is a 422.
- **Applying it:** `reasoning.request_fields(caps, thinking, effort) -> dict` gives the `extra_body` from the measured shape only:
  - A setting the measurement doesn't support sends nothing, so a changed model never gets a field it wasn't measured for.
  - Thinking `off` with a switch sends the switch's off and no effort.
  - Effort on a model whose baseline didn't reason means turning thinking on, so it also sends the switch's on, the way it was measured. In that case the Effort select is disabled unless Thinking is On, and its hint says so.
  - `build_agent` takes `extra_body` and every run kind passes it: chat, check, investigation, proposal and fix.
  - Titles always send the switch's off when there is one, else effort `low` when supported, else nothing.
  - Evals: `evals/seed.py` `Source` also carries thinking, effort and the measurement, read from the snapshot. The measurement is looked up by the *effective* base URL and model, after `--base-url` and `--model`, and if none matches no field is sent.
- **If the provider later refuses a field:** a run that gets a 400 or 422 while its `extra_body` was not empty sets `ai_settings.thinking_refused_at` (migration 0023, like `key_rejected_at`).
  - The run fails as provider errors do today. Nothing is retried without the field.
  - The AI provider tab shows "`<model>` refused its thinking setting. Test connection again, or set Thinking and Effort to Model default."
  - A successful probe or a save that changes thinking, effort, base URL or model clears it.
- **Screen** (AI provider tab, under Model; design-system `DescriptionList`, `Select` with `hint`, `Alert`):
  - A summary of the measurement. Its header is "Checked `<date>` · Re-check", and it lists:
    - Thinks by default: Yes / No.
    - Can turn thinking on/off: Yes / No.
    - Effort levels: Supported / Not supported.

    "Re-check" runs the probe again.
  - While the probe runs: "Checking what `<model>` supports… up to 5 short requests, about 2,000 tokens.", with "Request 2 of 5" from the poll.
  - Check failed: a warning `Alert` with the reason and Re-check.
  - Refused later: a danger `Alert` (see above).
  - "Thinking": Model default / On / Off, shown only when a switch was measured. Hint: "Off answers faster and uses fewer tokens; On reasons first, which can help with investigations and fixes. Applies to chat, checks and fixes."
  - "Effort": Model default / Low / Medium / High, shown only when effort was measured. It is disabled while Thinking is Off. Hint: "Higher effort reasons longer and uses more tokens."
  - Not measured for this model: one line, "Test connection to check whether `<model>` lets you change its thinking."
  - Measured and nothing found: "Vegapunk couldn't change `<model>`'s thinking through its API, so it uses the model's default."
  - The measurement date is shown with `format.ts`.
- **Chat shows the thinking** (owner, 2026-12-02):
  - The answer stream gains a `thinking` event, from logpose's `ThinkingDelta`, redacted like text.
  - While it streams, the message shows "Thinking… `<n>` s" (replacing today's "Thinking…"). Above the answer, a collapsed "Thought for `<n>` s" can be expanded to read the thinking as it grows.
  - Recorded events for readers who reattach keep thinking like text (merged), within `MAX_EVENTS`.
  - History: `_fold` returns each answer's `ThinkingBlock` text, redacted and cut to 20,000 characters. A past answer shows "Show thinking", without a duration, because the duration isn't stored.
  - Kept with the conversation until it is deleted, like the log lines the agent read.
  - Nothing is shown for a model that returns no thinking text.
- **Runs show their setting** (owner, 2026-12-02):
  - `agent_runs.thinking` and `agent_runs.effort` (migration 0023) record what each run actually sent, or NULL for the model's default / nothing sent.
  - Agent runs rows show "Thinking: on/off" and "Effort: `<level>`" when set, and the tokens line shows thinking tokens beside output ("out 2,310 (1,880 thinking)").
  - Where the provider reports no reasoning tokens, the thinking count is left out rather than estimated.
  - `GET /api/agent-runs` and `/{id}` carry the two fields.
- **Run records:** reasoning tokens are already recorded per run (migration 0020).

## As built (2026-12-02)
- Tasks 1 to 5 are built. Departures:
  - The thinking text in chat is redacted where it is returned with the history (as one text), not chunk by chunk while it streams: a secret split across chunks can't be caught there, and the answer's own text isn't redacted live either. The model only ever sees redacted data.
  - A refusal is shown for the saved server and model only; the check's "Re-check" sits in the refusal alert.
  - The Test connection button's tooltip says it also checks thinking; the checking line names the cost.
- The switch counts when off makes the model reason at least 3x less, not only when it stops: GLM 5.3 Flash on Z.ai, measured 2026-12-02, still writes a token-sized thought with `thinking: {"type": "disabled"}` ("Simple.", about 10 against 180), and was first measured as having no switch. Its effort measured clearly (low 21, high 341).
- Measured for real on the owner's Gemma 4 through Docker Model Runner with this code: 5 requests in 184 s, `switch = template`, no effort, reasons by default (it accepted and ignored `thinking: {type}`). Z.ai's GLM is not measured yet.

## Global Constraints

- The key is never logged, stored with the measurement, or put in an error (`scrub_secret` on every provider message).
- Request fields come only from the fixed shapes; nothing typed by the administrator or written by the model is sent as a field.
- No new dependency. Migration 0023 is new; shipped migrations are not edited.
- `make check` passes after every task. Commit trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; commit only when the owner asks.

## Tasks

### Task 1: Measurement
- [ ] `ai/reasoning.py`: shapes, `Measurement` dataclass, `measure()`, `request_fields()`.
- [ ] Tests with a scripted provider:
  - reasons, and switch-off works (`thinking`, then `template`);
  - doesn't reason, and switch-on works;
  - hidden reasoning counted from output tokens;
  - 400/422 moves to the next shape, but 429/408/5xx/timeout stop the probe;
  - a failed baseline stops the probe and stores nothing;
  - effort with the margin (supported), without it (not), refused (not), and tested together with switch-on when the baseline didn't reason;
  - never more than 5 requests;
  - `request_fields` for every combination, including unsupported settings sending nothing, and titles.

### Task 2: Storage and API
- [ ] Migration 0023: `ai_capabilities`; `ai_settings.thinking`, `effort` and `thinking_refused_at`; `agent_runs.thinking` and `effort`.
- [ ] Probe task registry on `app.state` (one per base URL), cancelled on shutdown.
- [ ] `ai/store.py`: save and load measurements (50-row cap), and thinking/effort in `LoadedAi` and `save_ai` (KEEP semantics).
- [ ] `POST /api/settings/ai/thinking`; `GET`/`PUT /api/settings/ai` carry `thinking`, `effort` and `capabilities`.
- [ ] Tests: saved-key rule; key never in the response or the measurement; another server's measurement not kept after setup; 422 on unknown values; the error text for a stopped probe.

### Task 3: Apply to runs
- [ ] `build_agent(..., extra_body=)`; chat, investigations, proposals, fixes, titles and evals pass `request_fields(...)`.
- [ ] Tests: each run kind sends the fields (scripted `make_agent` sees `extra_body`); unsupported setting sends nothing; a refused field gives the "Test connection again" message.

- [ ] Each run records the thinking and effort it sent (`RunRecorder`), and `api/runs.py` returns them.

### Task 4: Chat thinking
- [ ] Operator: a `thinking` event (redacted) in the answer stream and the reattach record; `_fold` returns redacted, cut thinking per answer.
- [ ] `chatState.ts` and `ChatMessage.tsx`: live "Thinking… n s", a collapsible "Thought for n s", and "Show thinking" in history.
- [ ] Tests: backend (events, redaction, cut, history) and vitest (live, collapsed, expanded, history, none).

### Task 5: Screen and docs
- [ ] `AiProviderForm`: the probe after a successful Test or Refresh (started, then polled), the two Selects with hints, the not-measured, nothing-found, checking, failed and refused lines.
  - Thinking and effort are part of `dirty` and `reset()`.
  - A probe result is ignored if the base URL or model changed while it ran.
  - Saved with the page (`embedded`). Setup's own `save()` sends them too.
- [ ] The measurement summary (`DescriptionList`), with Re-check and the checking progress.
- [ ] `AgentRuns.tsx`: thinking/effort and thinking tokens.
- [ ] Tests (vitest) for each state.
- [ ] `AGENTS.md` (Conventions: a "Thinking and effort" bullet; data model: migration 0023), `CHANGELOG.md`, `docs/known-issues.md` (a provider that ignores fields measures as unsupported; the measurement can go stale when a provider changes a model behind the same name).

## Review Focus

1. Can any setting send a field the measurement didn't find?
2. Does the probe ever use the saved key with another base URL, or show the key in an error?
3. A model that ignores every field (common) must show "couldn't change", never controls that do nothing.
4. Chat thinking is redacted before it is streamed, recorded or returned in history.
