# Rule findings first, then the agent. Implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A rule that fires creates its finding at once, without the model; the agent then investigates that finding, fills in the diagnosis and proposes a fix. Two new rules (container down, container unhealthy) and a byte cap on log reads.

**Architecture:** The watch runner (`backend/vegapunk/watch/runner.py`) stores a rule finding on the tick a signal fires, with a title and fact line from the rule and an `agent_state` saying where the agent is. The investigation then upserts the same open finding (same key) as today. New rules live in `watch/rules.py` and read a new `containers.exit_code`. `host/docker.py` reads logs as a stream and keeps only the newest bytes.

**Tech Stack:** Python 3.12, FastAPI, sqlite3 migrations, docker SDK; React 19 for one small badge.

**Spec:** the design approved by the owner on 2026-12-02 (in conversation), restated here as Global Constraints.

## Global Constraints

- A rule signal with no open finding for its key creates one immediately: `trigger` `watch`, `title` from `RULE_TITLES` below, `diagnosis` from `agent_state`, `suggested_fix` "", evidence one metric line = the signal's `summary`. Not created while the key is quiet after a review (same rule as `Runner._due`: within `REVIEW_QUIET` of the review, or not cleared since it).
- `findings.agent_state` (migration 0018): `waiting`, `done`, `none`, `failed`, `off`. Existing rows become `done`. Placeholder diagnoses, exact text:
  - `waiting`: "The agent will look into this shortly."
  - `off`: "The agent is off or has no AI provider, so nothing has looked into this yet." (also for a rejected key or no structured answers)
  - `off` with investigations switched off: "Investigations are switched off in Settings, so nothing has looked into this yet."
  - `none`: "The agent looked into this and found no cause."
  - `failed`: "The agent couldn't look into this: " + the investigation's error message.
  - Waiting for the daily cap: stays `waiting` with "The agent will look into this when the daily limit of 20 investigations allows."
- The agent never overwrites a finding the agent already diagnosed (`done`) with a placeholder; placeholders only replace placeholders.
- A rule finding whose `agent_state` is not `done` is investigated (when due, with the usual cooldown, back-off and cap); one whose state is `done` is not re-investigated while open (today's behaviour). The open-key skip in `tick` changes accordingly.
- `RULE_TITLES` (subject `{name}`): restart_loop "{name} keeps restarting"; oom_kill "{name} ran out of memory"; high_cpu "Host CPU has been high"; high_memory "{name} memory has been high" (host: "Host memory has been high"); disk_filling "Storage is filling up"; container_down "{name} stopped with an error"; container_unhealthy "{name} is unhealthy".
- `container_down`: a current container whose `state` is `exited` or `dead`, `exit_code` not in {0, 130, 137, 143} (clean exit, Ctrl-C, killed, stopped), and `exit_marker` (FinishedAt) at least `2 × interval` seconds ago. Summary: "Stopped with exit code {code} at {HH:MM} UTC." One signal per container; key `container_down:{name}`.
- `container_unhealthy`: a current container with `state` `running` and `health` `unhealthy` (Docker's own retries already debounce). Summary: "Its health check reports unhealthy."
- Log cap: `DockerHost.container_logs` streams the output and keeps at most `MAX_LOG_BYTES = 1_000_000` of the newest bytes (whole lines after the first cut); the tool's 300-line and 8,000-character limits are unchanged.
- Resolution, cooldowns, the 20-a-day cap, OOM marker handling, and the daily check are unchanged.
- Commit trailer: `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. `make check` passes after every task.

## Review Focus

1. **No provider at all:** a rule still creates its finding, with the `off` text; nothing calls a model. (Task 3)
2. **A rule that fires while a reviewed finding is quiet:** no new finding until quiet ends or the signal clears and returns. (Task 3)
3. **The agent finds nothing:** the rule finding stays open with `none`; it is not re-investigated every tick. (Task 3)
4. **A container stopped on purpose (`docker stop`, exit 143 or 137):** no `container_down`. (Task 2)
5. **A container that writes a 50 MB line:** the log read stays under ~1 MB of memory. (Task 4)

---

### Task 1: Capture exit codes; finding agent state

**Files:** Create `backend/vegapunk/migrations/0018_rule_findings.sql`. Modify `capture/records.py` (`ContainerObservation.exit_code: int | None = None`), `capture/collectors.py` (from `State.ExitCode`, None if absent or the container never exited), `capture/ingest.py`, `watch/findings.py` (`agent_state` read in `list_findings`/`get_finding`; `upsert_finding`/`_upsert` take `agent_state: str = "done"`; new `set_placeholder(conn, key, state, text, now) -> bool` that updates only an open finding whose `agent_state` is not `done`), `tests/test_db.py` (`LATEST = 18`).
**Tests:** collector reads ExitCode; ingest stores it; migration keeps existing findings as `done`; `set_placeholder` never touches a `done` finding; API detail and list carry `agent_state`.
- [ ] Write failing tests, see them fail, implement, pass, commit "Capture exit codes and where the agent is on a finding".

### Task 2: Two new rules

**Files:** `backend/vegapunk/watch/rules.py` (`Rule` gains `container_down`, `container_unhealthy`; `evaluate` adds them), `backend/tests/test_watch_rules.py`.
**Tests:** down fires for exit 1 after 2 intervals, not before; not for 0, 130, 137, 143; not for running; unhealthy fires for running+unhealthy, not for healthy/none/exited; summaries exact; a removed container never fires.
- [ ] TDD, commit "Add rules for a container that is down or unhealthy".

### Task 3: Rule findings first, then the agent

**Files:** `backend/vegapunk/watch/runner.py`, `backend/vegapunk/watch/findings.py`, `backend/tests/test_watch_runner.py`, `backend/tests/test_findings_e2e.py` if it pins old behaviour.
**Interfaces:** `RULE_TITLES: dict[Rule, str]` and `rule_title(signal) -> str` in `watch/rules.py`; runner methods `_open_rule_findings(conn, signals, seen, now)` (creates missing ones with the right placeholder) and placeholder updates on skip, failure (`_failed`) and an empty result (`finish` in `_run`).
**Tests:** every Review Focus item 1–3; a fired rule creates exactly one finding across many ticks; the investigation then replaces title/diagnosis and sets `done` (fact line kept first in evidence); `none` and `failed` texts; cap-reached text; investigations switched off text; agent off text; a `done` finding is not re-investigated; a placeholder finding becomes investigated when the provider comes back; resolution after 30 min still works; the daily check is unchanged.
- [ ] TDD, commit "Create a rule's finding at once and let the agent fill it in".

### Task 4: Cap log reads

**Files:** `backend/vegapunk/host/docker.py` (`container_logs` streams with `stream=True, follow=False` and keeps a bounded buffer; `MAX_LOG_BYTES`), `backend/tests/test_host_docker.py`.
**Tests:** a fake stream of 5 MB keeps ≤ 1,000,000 bytes, the newest, starting at a whole line; normal output unchanged; NotFound → None; the public-method pin is unchanged.
- [ ] TDD, commit "Read at most a megabyte of a container's logs".

### Task 5: Show where the agent is

**Files:** `frontend/src/types.ts` (`agent_state`), `frontend/src/pages/FindingDetail.tsx` (under the diagnosis heading, a muted line for `waiting`/`off`/`failed`/`none`: "Agent: looking into it" / "Agent: not run" / "Agent: couldn't look" / "Agent: found no cause"; nothing for `done`), `frontend/src/pages/Findings.tsx` (same words as a small badge in the list), tests.
- [ ] TDD, commit "Show whether the agent has looked at a finding".

### Task 6: Docs and checks

**Files:** `AGENTS.md` (Findings entry: rule findings first, `agent_state`, the two rules, log cap; data model 0018), `CHANGELOG.md` (Unreleased: Added rules; Changed: findings appear as soon as a rule fires), `README.md` if it lists the rules, `SECURITY.md` only if a statement became false.
- [ ] `make check` and `sh scripts/smoke.sh` pass; commit "Document rule findings".
