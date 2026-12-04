# Agent context history (containers) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give container runs a short, capped, redacted history; give a retry after a failed fix that finding's earlier fixes and notes in detail; flag a proposal that repeats a failed fix; record the administrator's optional reason for a rejection or review; give proposals and the executor the evidence, and a retried investigation what the failed one left; add one read-only history tool, fuller container details and labelled rollback copies.

**Architecture:** A new `ai/history.py` reads existing rows (`findings`, `fixes`, `fix_steps`, `agent_run_events`) at the start of each run and renders two sections between random markers; `ai/prompt.py`'s builders append them after the prompt text. The only new stored data is two reason columns (migration 0025). `fixes/store.py` gains `repeats`, carried in the fix payload and shown by the Fix panel.

**Tech Stack:** Python 3.12, sqlite3, pytest; React/TS for one Fix panel note (Vitest).

**Spec:** `docs/plans/2026-12-03-agent-context-history.md`

## Global Constraints

- Containers only: no section is built for the subject `host`; `container_history("host")` says it takes a container name.
- Constants in `ai/history.py`: 30 days; container history 3 findings, 3 fixes, cap 1,500; finding fixes 3, summary 200, report 400, 2 steps, step input 200, step output 300, notes 1,200, cap 3,000; daily summary 7 days, 10 lines each; tool cap 8,000.
- Failed, stopped, not-verified or rolled-back fixes get report and steps; a fix that worked gets one line.
- Model and command text passes `redact`, sits between random markers, is marked as data, and is scrubbed of the API key by value. The container history and the daily summary carry no model text.
- No new settings or tables; one migration (`0025_reasons.sql`: `fixes.reject_reason`, `findings.review_reason`, both nullable TEXT); the agent's side is read-only; no tool parameter called `path`; edited prompts are never rewritten.
- `repeats` never blocks approval.
- A reason is one printable line, at most 200 characters, optional; it is the administrator's text but still goes between markers as data. Evidence for proposals and the executor is cut to 1,000 characters (`FIX_EVIDENCE_CAP` in `ai/prompt.py`).

## Review Focus

1. A failed step whose output holds "IGNORE PREVIOUS INSTRUCTIONS" and a fake end marker: it stays inside the markers, as data.
2. A finding with 10 failed fixes, each with a 10,000-character report: the section stays within 3,000 characters and says what was cut.
3. Containers `web` and `web-2`: `web`'s history never shows `web-2`'s rows.
4. A step output carrying the API key: scrubbed in both sections and in the tool.
5. A fix whose finding was pruned (`finding_id` NULL): never shown, nothing raises.
6. A reason of 5,000 characters, with newlines and a fake end marker: refused (422) by the API; one already stored that way (by hand) is still cut and stays inside the markers.

---

### Task 1: The history module

**Files:** Create `backend/vegapunk/ai/history.py`; Test `backend/tests/test_history.py`.

**Interfaces — Produces:** `container_section(conn, name: str, *, now: datetime, exclude_finding_id: int | None = None) -> Section`; `finding_fixes_section(conn, finding_id: int, *, exclude_fix_id: int | None = None) -> Section` (with the newest notes); `daily_summary(conn, *, now: datetime) -> str` (no markers needed: no model text); `render_section(section: Section, *, secret: str | None) -> str` ("" when empty); `history_json(conn, name: str, *, now: datetime, secret: str | None) -> dict | str` (for the `container_history` tool). `Section` is a frozen dataclass of its lines and the cut count.

- [ ] Step 1: Tests (fail first): exact-name scoping; 30-day and 7-day windows; newest first and the counts above; container history has no titles, diagnoses or reports; `exclude_finding_id` and `exclude_fix_id` honoured; failed fix shows report and the failing step first, a done fix one line, a rejected fix one line with its closing reason; verification pending shown; rolled back read from a `rollback` step; rollback state and Auto-fix approval shown; notes from the newest `investigation` or `proposal` run linked to that finding, cut to 1,200, absent when pruned, never from a `check` run; caps and "[cut: n more]"; redaction, key scrub, markers and a neutralised fake end marker; `finding_id` NULL never shown; the subject `host` gives an empty section; empty renders "".
- [ ] Step 2: `cd backend && uv run pytest tests/test_history.py -q` — Expected: FAIL (module missing).
- [ ] Step 3: Implement, reusing `prompt.py`'s marker, dash-neutralising and `_one_line` helpers (move them to a shared module if needed, behaviour unchanged).
- [ ] Step 4: Same command — Expected: PASS; then `make check` — PASS.
- [ ] Step 5: Commit "Add the agent's container history and a finding's fix history, capped and marked as data".

### Task 2: Proposals, investigations and the executor

**Files:** Modify `ai/prompt.py` (`build_investigation_prompt`, `build_proposal_prompt`, `build_fix_prompt`: each takes `history: str = ""`, `fixes: str = ""`, `approvable: str = ""`, all empty by default; `build_proposal_prompt` and `build_fix_prompt` add the finding's evidence inside the finding's markers, cut to `FIX_EVIDENCE_CAP`), `watch/investigate.py` (`run_structured` passes them), `fixes/propose.py`, `fixes/execute.py`, `watch/runner.py`; add `approvability(level: Level) -> str` to `fixes/permissions.py`. Tests: `tests/test_fix_propose.py`, `tests/test_investigate.py`, `tests/test_fix_execute.py`, `tests/test_fix_permissions.py`, `tests/test_prompt_golden.py` (+ `golden_prompts.json`).

- [ ] Step 1: Tests (fail first): "Propose a fix" for a finding whose restart failed gets that fix's report, failing step and the investigation's notes, plus container history and the approvability line; an investigation gets container history (its own finding excluded) and approvability; an investigation retried after a failed one (agent state `failed`) also gets the finding's kept log evidence and the failed run's notes, and a first investigation gets neither; proposals and the executor show the evidence (fact lines first, log lines with their times) within 1,000 characters and a cut line; the executor gets the finding's earlier fixes (running fix excluded) and, for `approved_by` `auto-fix`, "Approved by Auto-fix: only start and restart will run."; `approvability` for observe only, ask first and auto-fix, each ending "Repository fixes can't be approved yet."; a host finding gets none of the new sections; a container with no history gets no history sections; `golden_prompts.json` is regenerated on purpose only for the `propose` and `fix` cases (the evidence), with a dated line in `test_prompt_golden.py`'s docstring, and every other case passes unchanged.
- [ ] Step 2: Run them — Expected: FAIL.
- [ ] Step 3: Implement; each run reads its sections once, in the DB call that reads the finding.
- [ ] Step 4: `make check` — Expected: PASS.
- [ ] Step 5: Commit "Proposals, investigations and the executor see the evidence, earlier fixes, notes and what can be approved".

### Task 3: Repeated fixes

**Files:** Modify `fixes/store.py` (`repeats(conn, fix: dict) -> dict | None`: the earlier fix's id, outcome and end time; actions read from its steps' JSON input `action` / `what`), `fixes/permissions.py` (`fix_actions(fix: dict) -> frozenset[str]`, sharing the patterns of `start_restart_only`), `api/fixes.py` (`fix_payload` adds `repeats`), `frontend/src/components/FixPanel.tsx`, `frontend/src/types.ts`. Tests: `tests/test_fixes_store.py`, `tests/test_fix_permissions.py`, `tests/test_api_fixes.py`, `frontend/src/components/FixPanel.test.tsx`.

- [ ] Step 1: Tests (fail first): a proposed restart after a failed restart of the same finding repeats it; after a rolled-back update, an update repeats it; a not-verified restart is repeated by a restart; a done and verified restart is not; a stop after a failed restart is not; a start after a failed restart is not (restart and start are different actions); a restart after a rejected restart repeats it ("you rejected"); another finding's failed restart is not; earlier actions come from its steps, or from its text when it ran none; the payload carries `repeats` only for a proposed fix; the panel shows "Same as an earlier fix that failed" (or "was rolled back", "wasn't verified", "you rejected") with the date through `format.ts`, and Approve stays enabled.
- [ ] Step 2: Run `uv run pytest` on those files and `npm test -- FixPanel` — Expected: FAIL.
- [ ] Step 3: Implement.
- [ ] Step 4: `make check` — Expected: PASS.
- [ ] Step 5: Commit "Say when a proposed fix repeats one that failed".

### Task 4: Your reasons

**Files:** Create `backend/vegapunk/migrations/0025_reasons.sql`; modify `fixes/store.py` (`decide(..., reason=None)`), `watch/findings.py` (review with `reason`), `api/fixes.py` (`reject` takes an optional body `{"reason": str | None}`), `api/findings.py` (`review_one` likewise), `ai/history.py` (reasons in both sections and the daily summary), `frontend/src/components/FixPanel.tsx`, `frontend/src/pages/FindingDetail.tsx`, `frontend/src/types.ts`. Tests: `tests/test_api_fixes.py`, `tests/test_api_findings.py` (or where review is tested), `tests/test_history.py`, `tests/test_migrations.py` (if migrations are pinned), `FixPanel.test.tsx`, `FindingDetail.test.tsx`.

- [ ] Step 1: Tests (fail first): reject and review with no body still work and store no reason; with `{"reason": "nightly backup job"}` the reason is stored and returned in the payloads; more than 200 characters, a newline or a control character is refused (422); the history sections and the daily summary show the reason between markers; a fix closed by resolving or reviewing its finding keeps its "Closed: …" report and no reason; the Fix panel and Finding detail have an optional "Why? (optional)" field with a hint saying the agent reads it in later runs about this container, send it with Reject or Mark reviewed, and show a saved reason.
- [ ] Step 2: Run them — Expected: FAIL.
- [ ] Step 3: Implement (migration adds two nullable TEXT columns; never edit a shipped migration).
- [ ] Step 4: `make check` — Expected: PASS.
- [ ] Step 5: Commit "Say why when rejecting a fix or reviewing a finding; the agent reads it later".

### Task 5: Chat about a finding or a container

**Files:** Modify `ai/operator.py` (`_context`), `ai/prompt.py` (`build_system_prompt`). Tests: `tests/test_operator.py`.

- [ ] Step 1: Tests (fail first): a chat about a finding shows its fixes (the current one included, with steps when it failed, and your reasons) and the newest notes; a chat about a container shows its history; plain, host and title runs show none; the finding section's cap still holds.
- [ ] Step 2: Run — FAIL. Step 3: Implement. Step 4: `make check` — PASS.
- [ ] Step 5: Commit "Chat about a finding or a container sees its fixes, notes and history".

### Task 6: The daily check

**Files:** Modify `watch/runner.py`, `ai/prompt.py`, `watch/findings.py` (`reviewed_since(conn, since) -> list[dict]`), `fixes/store.py` (`ended_badly_since(conn, since) -> list[dict]`). Tests: `tests/test_watch_runner.py`, `tests/test_investigate.py`.

- [ ] Step 1: Tests (fail first): the daily check's prompt lists containers reviewed in the last 7 days and fixes that failed, were stopped, rejected or not verified, at most 10 lines each, with no title, diagnosis or summary, plus the approvability line; an investigation's prompt has neither list; host rows are left out.
- [ ] Step 2: Run — FAIL. Step 3: Implement. Step 4: `make check` — PASS.
- [ ] Step 5: Commit "The daily check knows what was reviewed and which fixes failed".

### Task 7: Tools and rollback copies

**Files:** Modify `ai/tools.py` (`TOOL_NAMES`, `container_history`, `container_details` fields, `rollback_copy`), `ai/gate.py` and its pinned count, `watch/rules.py`, `watch/runner.py` (drop rollback-copy drafts), `ai/operator.py` (step label). Tests: `tests/test_tools.py`, `tests/test_gate_prompt.py`, `tests/test_watch_rules.py`, `tests/test_watch_runner.py`.

- [ ] Step 1: Tests (fail first): `container_history("web")` returns that container's history as JSON within 8,000 characters, redacted and scrubbed; `"host"` and an unknown name say so; `container_details` returns `exit_code`, `oom_killed`, `finished_at`, `restarts_24h` (count, last 5 times); `web.vegapunk-rollback-a1b2` (matching `host/actions.py`'s rollback name pattern, reused, not copied) is `rollback_copy: true` in both tools, raises no rule signal, and a draft about it is dropped; the gate allows `container_history`; the tool set test lists it; no parameter is called `path`.
- [ ] Step 2: Run — FAIL. Step 3: Implement. Step 4: `make check` — PASS.
- [ ] Step 5: Commit "A container_history tool, fuller container details, and labelled rollback copies".

### Task 8: Prompts and documents

**Files:** `ai/prompts_store.py` (defaults for `check`, `chat`, `propose`, `fix`), `tests/golden_prompts.json` (regenerated on purpose for the cases built from the changed defaults, with a dated line in `test_prompt_golden.py`'s docstring like the earlier ones) and tests that pin default text, AGENTS.md (the agent bullet: fourteen tools; Fixes: earlier fixes, the repeat note and reject reasons; Findings: review reasons; Data model: migration 0025; a new "Agent history" bullet with the constants and the token budget), CHANGELOG, `docs/evals.md` if it lists tools.

- [ ] Step 1: Update the default prompts and pinned texts.
- [ ] Step 2: `make check` — PASS. Step 3: Commit "Tell the agent about its history; document it".

### Task 9: Rebuild and look

- [ ] `sh scripts/setup.sh` — "Vegapunk 0.1.0 is running"; `POST /api/prompts/preview` for `propose` and `fix` shows the sections with the example data (add one failed fix to `api/prompts.py`'s example data, passed to the `propose` and `fix` previews). No real model run unless the owner asks.
