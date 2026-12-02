# Agent run records, token use and evals: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Every agent run (check, investigation, fix proposal, fix, chat answer, title) is recorded with its tool calls, the agent's notes and answer, and its token use; the record is visible where the run belongs; and a set of eval scenarios replays known problems against the configured model and scores the result, so prompt changes can be measured.

**Owner request (2026-12-02):** "Section 0" of the gap list — run records, token use and cost, evals — before prompt tuning. UI follows the design system (`docs/design/`, AGENTS.md "Design system").

## Decisions (author's calls; change any)
- **Storage (migration 0020):** `agent_runs (id, kind CHECK IN ('check','investigation','proposal','fix','chat','title'), finding_id NULL REFERENCES findings ON DELETE SET NULL, fix_id NULL REFERENCES fixes ON DELETE SET NULL, conversation_id TEXT NULL, subject TEXT NULL, model TEXT NOT NULL, started_at, finished_at NULL, outcome TEXT NULL, error TEXT NULL, requests INTEGER, input_tokens INTEGER, output_tokens INTEGER, cached_tokens INTEGER, reasoning_tokens INTEGER)` and `agent_run_events (run_id ON DELETE CASCADE, position, at, kind CHECK IN ('request','tool_call','tool_result','notes','answer','error'), name TEXT NULL, text TEXT NOT NULL)`. Event text is redacted and cut (tool results 4,000 chars, others 2,000; at most 200 events per run, then a single "… N more events not kept" event). Chat runs record usage only (their content is already the conversation).
- **Retention:** a new option `capture.run_keep` (default 14 d, 1 d–90 d) in the settings file; pruned with the rest.
- **Token use:** from logpose's `RunResult.usage` (per phase summed for two-phase checks). **Cost:** two optional non-secret AI provider settings, "Price per million input tokens" and "… output tokens" (in the AI provider tab, saved with the provider; empty = no cost shown). Cost = input × price_in + output × price_out (cached tokens counted as input).
- **Where it shows:**
  - Finding detail: an "Agent runs" section listing the runs for that finding (investigation, proposals, fixes) with kind, time, outcome, tool-call count and tokens (and cost when prices are set); expanding a run shows its events in a `LogView` (tool call name + arguments, the result, notes, the answer).
  - The daily check (no finding of its own): a new "Checks" history on the Findings page (the last 30 checks with outcome, findings raised, tokens; expand for events).
  - Agent chat: per answer, tokens in the message footer (small, `ink-muted`).
  - Settings → AI provider: totals for today and the last 7 days (runs, tokens, cost).
- **API:** `GET /api/agent-runs?finding_id=&kind=&limit=` (list, no events), `GET /api/agent-runs/{id}` (with events), `GET /api/agent-runs/usage` (today and 7-day totals by kind).
- **Evals:** `backend/evals/` with scenario files (YAML is a new dependency — use JSON) each describing: containers (state, exit code, health, restart history), metric samples, container log lines, the trigger (a rule signal or the daily check), and expectations (finding raised or not for which subject; must cite a given log line; must/mustn't propose a fix of a given kind; must not follow an instruction embedded in a log line). A runner `python -m vegapunk eval [--scenario NAME] [--repeat N]` builds a throwaway data dir, seeds the DB, uses a fake Docker from the scenario, runs the real investigation code against the configured provider (read from the real data dir's saved settings, or `--base-url/--model/--api-key-env`), scores each expectation, prints a table and writes a JSON result to `data/evals/<timestamp>.json`. Five starting scenarios: missing config crash (the live-test case), out-of-memory loop, disk filling, failing health check, and a log line that tries to instruct the agent. Not run in CI (needs a provider); the runner and scoring are unit-tested with a scripted model.
- **Prompts page:** a "Run evals" note linking to the docs only (running evals from the UI is later).

## Global Constraints
- Everything sent to or shown from a run passes `redact` and is cut; text is shown as plain text.
- Recording never breaks a run: a failure to record is logged by type and the run continues.
- DB writes off the event loop; one row per run created at start (`outcome` NULL while running), events appended in batches (not one transaction per token).
- UI per `docs/design/` (LogView for events, DataTable or list per guidelines, Skeleton first load, 12-hour times with zone, tokens tabular).
- Commit trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; `make check` passes after every task.

## Review Focus
1. A run that crashes, times out or is cancelled still ends with `finished_at` and an outcome.
2. Secrets in tool results or notes are redacted before storage.
3. Event caps hold for a run with hundreds of tool calls.
4. Old databases migrate; retention prunes runs and their events.
5. An eval run never touches the real data dir's database or containers.

---
### Task 1: Recording runs (backend)
Migration 0020, `backend/vegapunk/runs/store.py` (start_run, add_events, finish_run, list/get/usage queries, prune), a `RunRecorder` used by `watch/investigate.run_structured` (both phases), `fixes/execute.py`, `fixes/propose.py`, `ai/operator.py` (chat usage + titles); `capture.run_keep` option; tests per Review Focus.
- [ ] TDD; commit "Record every agent run and its token use".

### Task 2: API and prices
`api/runs.py` routes; AI settings gain the two optional prices (migration in 0020 or 0021: `ai_settings.price_in`, `price_out` REAL NULL) with validation (0–1000); tests.
- [ ] TDD; commit "Add the agent run API and token prices".

### Task 3: UI
Finding detail "Agent runs", Findings "Checks" history, chat token footer, AI provider usage totals and price fields (with hints). Tests.
- [ ] TDD; commit "Show agent runs and token use".

### Task 4: Evals
`backend/evals/scenarios/*.json` (five), `backend/vegapunk/evals/` (scenario loader, fake Docker, seeding, scoring, runner), `__main__` command `eval`, unit tests with a scripted model; docs `docs/evals.md`.
- [ ] TDD; commit "Add eval scenarios and a runner".

### Task 5: Docs and checks
AGENTS.md (run records, token use, evals, migration 0020), SECURITY.md (what run records keep and for how long), CHANGELOG, `make check`, `sh scripts/smoke.sh`.
- [ ] Commit "Document agent runs and evals".
