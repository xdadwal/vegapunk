# Fixes, part 1: the fix entity, approval and container fixes. Implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A finding can carry a fix (a readable summary and a prompt for an executor agent); the administrator approves it on Finding detail, and an executor agent carries out `container` fixes (start, stop, restart), recording every step.

**Architecture:** A new package `backend/vegapunk/fixes/` holds storage (`store.py`), the proposal run (`propose.py`), the executor's action tools (`tools.py`) and the executor (`execute.py`, background tasks like chat answers). The only code that changes a container is `host/actions.py`; `host/docker.py` stays read-only. The investigator's report gains an optional fix; routes live in `api/fixes.py`; Finding detail gains a Fix panel.

**Tech Stack:** Python 3.12, FastAPI, sqlite3 migrations, logpose v0.2.0 (`Agent.stream`, `ToolCall`, `ToolResult`, `RunEnd`, `@tool`), docker SDK; React 19, Vitest.

**Spec:** `docs/plans/2026-12-01-fixes-design.md` (read it first; this plan builds "Order of work" step 1 only).

## Global Constraints

- Kinds stored: `container`, `host`, `repository`. Only `container` can be approved in this part; the others are stored and shown with the reason "Host fixes come in a later version." / "Repository fixes come in a later version."
- Statuses: `proposed`, `approved`, `running`, `done`, `failed`, `rejected`, `stopped`. At most one live fix (proposed, approved, running) per finding.
- Lengths: summary 400, prompt 4,000, report 1,200, finding title copy 120, step input 300, step output 2,000 characters. Everything from the model or a container passes `redact` before it is stored or sent.
- Executor limits: 15 action calls, 20 read calls, 10 minutes for the whole run (`RUN_TIMEOUT = 600`), one fix running at a time on the server.
- Container actions: `start`, `stop`, `restart`, Docker timeout 30 s. The target is the Docker id stored on the fix; no tool takes a container name.
- Vegapunk's own container is never a target: a proposal for it is stored, but approval is refused with "Vegapunk can't stop or restart its own container."
- Fixes are kept 90 days after they end; `fixes.finding_id` becomes NULL when its finding is pruned.
- Chat and investigations stay read-only: `TOOL_NAMES` and its pin tests do not change.
- UI wording: "Fix", "Approve", "Reject", "Stop", "Propose a fix"; the prompt is under a collapsed "What the agent will be told". Every control has a `hint` (AGENTS.md).
- Commit trailer: `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. `make check` passes after every task.

## Review Focus

1. **Container recreated or removed between proposal and approval:** approve is refused with "The container has changed since this fix was proposed." and the fix stays proposed. (Task 6)
2. **Two approvals at once (double click, two tabs):** exactly one run starts; the other gets 409. The status change is one `UPDATE … WHERE status = 'proposed'`. (Tasks 1, 6)
3. **Restart while a fix runs:** at startup a `running` or `approved` fix becomes `failed` with "Interrupted: Vegapunk restarted while this fix ran." (Task 5)
4. **Agent off or no provider when approving:** refused with the same text as chat ("The agent is off. …"), fix stays proposed. (Task 6)
5. **Secrets in what the model wrote or a command printed:** summary, prompt, report and step output are redacted before storage; an edited prompt is redacted when sent. (Tasks 1, 4, 5)

---

### Task 1: Storage for fixes

**Files:**
- Create: `backend/vegapunk/migrations/0017_fixes.sql`, `backend/vegapunk/fixes/__init__.py`, `backend/vegapunk/fixes/store.py`
- Modify: `backend/vegapunk/capture/rollup.py` (`prune`), `backend/tests/test_db.py` (`LATEST = 17`)
- Test: `backend/tests/test_fixes_store.py`, `backend/tests/test_rollup.py`

**Interfaces:**
- Produces (`fixes/store.py`):
  - `Kind = Literal["container", "host", "repository"]`; `LIVE = ("proposed", "approved", "running")`
  - `@dataclass(frozen=True) FixDraft(kind: Kind, summary: str, prompt: str)`
  - `propose(conn, finding_id: int, draft: FixDraft, *, target_id: str | None, target_name: str, now: datetime) -> int | None` — None when the finding already has a live fix. Redacts and cuts summary and prompt; copies the finding's title.
  - `get(conn, fix_id: int) -> dict | None` (with `steps: list[dict]`), `latest_for(conn, finding_id: int) -> dict | None`
  - `edit_prompt(conn, fix_id, prompt: str) -> bool` — only while proposed; sets `prompt_edited = 1`.
  - `decide(conn, fix_id, status: Literal["approved", "rejected"], now) -> bool` — `UPDATE … WHERE id = ? AND status = 'proposed'`; True only for the caller that changed it.
  - `start(conn, fix_id, now) -> bool` (approved → running), `add_step(conn, fix_id, *, tool: str, input: str, output: str, ok: bool, now) -> None`, `finish(conn, fix_id, status: Literal["done", "failed", "stopped"], report: str, now) -> None`
  - `interrupt_all(conn, now) -> int` — running and approved become failed with the interrupted report.
  - `running_id(conn) -> int | None`

- [ ] **Step 1: Write the failing tests** in `test_fixes_store.py`: `test_propose_redacts_and_cuts` (a summary holding `sk-` + 30 chars comes back `[redacted]`; a 5,000-char prompt is 4,000), `test_one_live_fix_per_finding` (second `propose` returns None; after `decide(..., "rejected")` a new one is accepted), `test_decide_only_once` (two `decide(approved)` calls: `[True, False]`), `test_edit_prompt_only_while_proposed`, `test_steps_are_ordered_and_cut` (output of 3,000 chars stored as 2,000), `test_interrupt_all` (running and approved → failed with the interrupted report; done untouched), `test_finding_prune_keeps_the_fix` (delete the finding → `finding_id` is None, `finding_title` kept). In `test_rollup.py`: `test_prune_drops_fixes_90_days_after_they_end` (a fix finished 91 days ago is gone, one finished 89 days ago and a proposed one of any age stay).
- [ ] **Step 2: Run** `cd backend && uv run pytest tests/test_fixes_store.py tests/test_rollup.py -q`. Expected: FAIL, module not found.
- [ ] **Step 3: Write `0017_fixes.sql`**: `fixes (id INTEGER PRIMARY KEY, finding_id INTEGER REFERENCES findings (id) ON DELETE SET NULL, finding_title TEXT NOT NULL, kind TEXT NOT NULL CHECK (kind IN ('container','host','repository')), target_id TEXT, target_name TEXT NOT NULL, summary TEXT NOT NULL, prompt TEXT NOT NULL, prompt_edited INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL CHECK (status IN ('proposed','approved','running','done','failed','rejected','stopped')), report TEXT, created_at TEXT NOT NULL, decided_at TEXT, started_at TEXT, finished_at TEXT)`; `CREATE UNIQUE INDEX fixes_live ON fixes (finding_id) WHERE status IN ('proposed','approved','running')`; `fix_steps (fix_id INTEGER NOT NULL REFERENCES fixes (id) ON DELETE CASCADE, position INTEGER NOT NULL, at TEXT NOT NULL, tool TEXT NOT NULL, input TEXT NOT NULL, output TEXT NOT NULL, ok INTEGER NOT NULL, PRIMARY KEY (fix_id, position))`.
- [ ] **Step 4: Implement `fixes/store.py`** with the interfaces above, times through `z()` as `watch/findings.py` does, and `prune` in `rollup.py` deleting fixes whose `finished_at` (or `decided_at` for rejected) is older than `FIX_KEEP = 90 * 86_400`.
- [ ] **Step 5: Run** the tests and `uv run pytest tests/test_db.py -q`. Expected: PASS.
- [ ] **Step 6: Commit** `Store fixes and their steps`.

### Task 2: Container actions and Vegapunk's own id

**Files:**
- Create: `backend/vegapunk/host/actions.py`
- Test: `backend/tests/test_host_actions.py`

**Interfaces:**
- Produces: `ContainerAction = Literal["start", "stop", "restart"]`; `class ContainerActions: __init__(self, url: str, client: Any = None)`; `run(self, container_id: str, action: ContainerAction) -> str` (a short sentence: "Restarted." / "The container is gone."; raises `DockerError` with `_describe` text otherwise); `own_id(self) -> str | None` (the full id of the container named by `socket.gethostname()`, None outside Docker or on any error).

- [ ] **Step 1: Write the failing tests** with a fake client object (as `test_host_docker.py` does): `test_public_methods_are_pinned` (`{"run", "own_id"}`), `test_each_action_calls_docker` (`restart` calls `container.restart(timeout=30)`; `stop` `container.stop(timeout=30)`; `start` `container.start()`), `test_unknown_action_is_refused` (`ValueError`, no Docker call), `test_gone_container` (NotFound → "The container is gone."), `test_own_id` (hostname `abc123` → the container's full id; NotFound → None).
- [ ] **Step 2: Run** `uv run pytest tests/test_host_actions.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** reusing `_describe` and `TIMEOUT_SECONDS` from `host/docker.py`; `TIMEOUT = 30` for stop and restart.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `Add the one module that changes a container`.

### Task 3: The investigator proposes a fix

**Files:**
- Modify: `backend/vegapunk/watch/investigate.py` (`ReportedFinding`, `_drafts`), `backend/vegapunk/watch/findings.py` (`FindingDraft.fix: FixDraft | None = None`), `backend/vegapunk/watch/runner.py` (`finish` in `_run`), `backend/vegapunk/ai/prompt.py` (`_CHECK`)
- Test: `backend/tests/test_investigate.py`, `backend/tests/test_watch_runner.py`, `backend/tests/test_gate_prompt.py`

**Interfaces:**
- Consumes: `FixDraft`, `propose` (Task 1).
- Produces: `class ReportedFix(BaseModel): kind: Literal["container", "host", "repository"]; summary: str; prompt: str`; `ReportedFinding.fix: ReportedFix | None = None`.

- [ ] **Step 1: Write the failing tests**: `test_a_reported_fix_becomes_a_draft_fix` (redacted, cut), `test_a_container_fix_for_the_host_is_dropped` (subject `host`, kind `container` → `fix is None`, finding kept), `test_a_fix_with_an_empty_prompt_is_dropped`; in `test_watch_runner.py`, `test_a_finding_with_a_fix_stores_it` (target id is the container's Docker id from `containers`, name the subject; a second run for the same open finding does not add another) and `test_a_host_fix_targets_the_host` (`target_id` None, `target_name` "host"); in `test_gate_prompt.py`, `test_check_prompt_describes_fixes` (`_CHECK` contains "fix" field rules and no longer says "the administrator carries out themselves").
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement.** `_CHECK`'s fix line becomes: the suggested fix is one fix in words; when a concrete action would fix it, also fill `fix` with its kind (`container` restarts, stops or starts that finding's container; `host` runs commands on the host; `repository` changes the linked repository's code), a summary of at most two sentences for the administrator, and a prompt telling another agent exactly what to do and how to check it worked; leave `fix` empty otherwise. In `finish`, after `store_findings`, call `propose` for each draft with a fix.
- [ ] **Step 4: Run** `uv run pytest tests/test_investigate.py tests/test_watch_runner.py tests/test_gate_prompt.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `Let an investigation propose a fix`.

### Task 4: The executor's tools and gate

**Files:**
- Create: `backend/vegapunk/fixes/tools.py`
- Modify: `backend/vegapunk/ai/gate.py`
- Test: `backend/tests/test_fix_tools.py`, `backend/tests/test_gate_prompt.py`

**Interfaces:**
- Produces: `ACTION_TOOL_NAMES = ("container_action",)`; `build_action_tools(actions: ContainerActions, *, container_id: str) -> list[ToolDef]` with one tool `container_action(action: Literal["start", "stop", "restart"]) -> str` (no container parameter; result redacted and cut to 2,000). `make_split_gate(reads: Iterable[str], acts: Iterable[str], *, max_reads: int, max_acts: int) -> gate` with the same refusal strings as `make_gate`.

- [ ] **Step 1: Write the failing tests**: `test_action_tool_names_are_pinned`, `test_container_action_has_no_name_parameter` (its schema's properties are exactly `{"action"}`), `test_container_action_runs_on_the_fix_container` (fake actions records `("cid", "restart")`), `test_docker_error_comes_back_as_text`, `test_read_tools_hold_no_action` (`set(ACTION_TOOL_NAMES).isdisjoint(TOOL_NAMES)`), `test_split_gate_counts_separately` (20 reads then 15 acts pass, the 16th act is `BUDGET_USED`, an unknown tool is `NOT_AVAILABLE`).
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement** both.
- [ ] **Step 4: Run** `uv run pytest tests/test_fix_tools.py tests/test_gate_prompt.py tests/test_tools.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `Add the executor's container tool and its gate`.

### Task 5: The executor

**Files:**
- Create: `backend/vegapunk/fixes/execute.py`
- Modify: `backend/vegapunk/ai/prompt.py` (`build_fix_prompt`), `backend/vegapunk/app.py` (create and shut down the executor; `create_app(..., make_actions=None)`)
- Test: `backend/tests/test_fix_execute.py`

**Interfaces:**
- Consumes: Tasks 1, 2, 4; `build_agent`, `build_tools`, `redact`, `limit_text`.
- Produces: `class FixReport(BaseModel): worked: bool; report: str`. `class Executor: __init__(self, settings, docker: DockerHost, actions: ContainerActions, crypto_key: bytes, started_at: datetime, make_agent, repos)`; `async def start(self, fix_id: int, config: AiConfig) -> None` (fix must already be `approved`; marks it running and runs in a background task); `async def stop(self, fix_id: int) -> bool`; `def busy(self) -> bool`; `async def shutdown(self) -> None`; `own_id: str | None` (read once with `actions.own_id()` in a thread at startup). `build_fix_prompt(host: dict | None, instructions: str, finding: dict, fix: dict) -> str`: the finding between random markers as data (as `_container_section` does), then the fix's prompt as the task, then rules (act only through `container_action`; check the result with the read tools; end with `worked` and a short `report`).

- [ ] **Step 1: Write the failing tests** with a scripted fake agent (as `test_investigate.py` does): `test_a_fix_runs_and_records_its_steps` (one `container_action` call → one step with tool, input `{"action": "restart"}`, output; status `done`; report stored), `test_worked_false_is_failed`, `test_provider_error_fails_the_fix` (report "The AI provider couldn't answer: …" with the key scrubbed), `test_stop_cancels_and_marks_stopped`, `test_timeout_fails`, `test_shutdown_leaves_no_task`, `test_startup_interrupts_running_fixes` (app lifespan calls `interrupt_all`), `test_step_output_is_redacted`.
- [ ] **Step 2: Run** `uv run pytest tests/test_fix_execute.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** Record steps from the stream: on `ToolResult` for a call in `ACTION_TOOL_NAMES`, `add_step`; read calls are not stored. Map errors as `investigate` does, through `scrub_secret`. The agent's db is a temporary directory, as in `investigate`. Shutdown order in the lifespan: executor first, beside `Operator.shutdown`.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `Run an approved fix with an executor agent`.

### Task 6: API

**Files:**
- Create: `backend/vegapunk/api/fixes.py`, `backend/vegapunk/fixes/propose.py`
- Modify: `backend/vegapunk/api/findings.py` (`get_one` adds `fix`), `backend/vegapunk/app.py` (router), `backend/vegapunk/watch/runner.py` (`propose_fix_now`)
- Test: `backend/tests/test_api_fixes.py`, `backend/tests/test_fix_propose.py`

**Interfaces:**
- Consumes: Tasks 1, 3, 5; `require_admin`, `AppHeader`, runner `_provider`.
- Produces: `fix_payload(conn, fix: dict, *, own_id: str | None) -> dict` (fields of the row, `steps`, `can_approve: bool`, `cannot_approve: str | None`); `propose_fix(agent_factory, finding: dict) -> FixDraft | None` (one short run, output type `ReportedFix | None` wrapped as `class Proposal(BaseModel): fix: ReportedFix | None`); `Runner.propose_fix_now(finding_id: int) -> bool` (False when busy; shares the runner's lock, not the cooldown or daily cap).
- Routes: `POST /api/findings/{id}/fix` → 202 `{"started": true}`, 409 busy/off, 404; `PUT /api/fixes/{id}` `{prompt}` → 200 fix, 409 unless proposed; `POST /api/fixes/{id}/approve` → 202, 409 with `cannot_approve` text, 409 "Another fix is running."; `/reject` → 204; `/stop` → 204 or 409 "This fix isn't running.". Body-less POSTs need `X-Requested-With`.

- [ ] **Step 1: Write the failing tests**: `test_routes_require_sign_in`, `test_finding_detail_has_its_fix` (`fix` is null with none), `test_approve_starts_once` (two approves: 202 then 409), `test_approve_refuses` parametrized over: finding resolved ("This finding is no longer open."), container removed or recreated ("The container has changed since this fix was proposed."), own container ("Vegapunk can't stop or restart its own container."), kind host ("Host fixes come in a later version."), agent off ("The agent is off. Connect an AI provider, or switch it on, in Settings."), another running ("Another fix is running."); `test_edit_prompt_marks_it_edited`, `test_reject_then_propose_again`, `test_stop`, `test_body_less_posts_need_the_header`, `test_responses_never_carry_the_key`; in `test_fix_propose.py`, `test_propose_stores_a_fix`, `test_propose_none`.
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement.** `can_approve` checks in this order: status proposed, finding open, kind container, `target_id` still the row in `containers` with `removed_at IS NULL` for that name, not `own_id`, provider usable, no running fix.
- [ ] **Step 4: Run** `uv run pytest tests/test_api_fixes.py tests/test_fix_propose.py tests/test_api_findings.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `Add the fix routes`.

### Task 7: The Fix panel on Finding detail

**Files:**
- Create: `frontend/src/components/FixPanel.tsx`, `frontend/src/components/FixPanel.test.tsx`
- Modify: `frontend/src/types.ts` (`Fix`, `FixStep`, `FindingDetail.fix: Fix | null`), `frontend/src/pages/FindingDetail.tsx` (panel under "Suggested fix"; poll every 2 s while the fix is approved or running, else 30 s), `frontend/src/pages/findings.css`

**Interfaces:**
- Consumes: the routes of Task 6.
- Produces: `FixPanel({ findingId, findingOpen, fix, onChange }: { findingId: string; findingOpen: boolean; fix: Fix | null; onChange: () => void })`.

- [ ] **Step 1: Write the failing tests**: `shows the summary and keeps the prompt collapsed` (`<details>` closed, summary "What the agent will be told"), `approves and reloads` (POST approve sent once, `onChange` called), `shows why it cannot be approved` (Approve disabled, `cannot_approve` text visible as its hint), `edits the prompt and marks it edited`, `rejects`, `shows steps and Stop while running`, `shows the report and steps when done`, `offers Propose a fix when there is none and the finding is open`, `shows the server's message on 409`.
- [ ] **Step 2: Run** `cd frontend && npx vitest run src/components/FixPanel.test.tsx`. Expected: FAIL.
- [ ] **Step 3: Implement** with `Button`, `Alert`, `Textarea` (`hint` on each control: Approve says "The agent will carry this out now, using only this container."), status shown with `StatusBadge`, step output in the `EvidenceLog` style.
- [ ] **Step 4: Run** the tests, `npm run lint`, `npm run format:check`, `npx tsc -b`. Expected: PASS.
- [ ] **Step 5: Commit** `Show a finding's fix and let the administrator approve it`.

### Task 8: Docs and the whole check

**Files:**
- Modify: `AGENTS.md` (scope: "Observer mode only" becomes "Observer by default; changes only through an approved fix", decided 2026-12-01; a "Fixes" convention entry; data model 0017), `SECURITY.md` (what an approved fix can do, the executor's limits, socket proxy blocks fixes), `README.md` (one line), `CHANGELOG.md` (Added), `docs/socket-proxy.md` (fixes need the proxy to allow POST, which it does not)

- [ ] **Step 1:** Write the docs.
- [ ] **Step 2: Run** `make check` and `sh scripts/smoke.sh`. Expected: both pass.
- [ ] **Step 3:** Rebuild the local server (`docker compose up --build -d`), open a finding with a container fix, approve it, and confirm the container restarted and the steps are shown.
- [ ] **Step 4: Commit** `Document fixes`.
