# Fixes 4a: update and roll back, clean-up, verification, permission levels — plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Container fixes can update a container's image with a kept rollback, clean up Docker disk use, are checked after they run (verified / not verified, rollback offered), and the administrator chooses how much the agent may do on its own.

**Owner request (2026-12-02):** Section 4 of the gap list. UI per `docs/design/` (ActionApproval, ConfirmDialog, StatusBadge, Select; brand-book fixed terms).

## Decisions (author's calls; change any)
- **Actions** (`host/actions.py`, the only module that changes Docker), exposed to the fix executor as tools:
  - `container_action(action)` gains `update`: pull the container's image reference (`Config.Image`), then recreate the container from its own inspected config (image, cmd, entrypoint, env, labels, exposed ports, host config, networks with aliases) under the same name. The old container is renamed `<name>.vegapunk-rollback-<fix id>` and left stopped (never removed by the action). If create or start fails, the new container is removed and the old one renamed back and started again, and the action reports the failure.
  - `rollback` (a separate approved action, never a tool the agent can call): stop and remove the new container, rename the kept one back, start it.
  - `docker_cleanup(what)` with `what` = `dangling_images` or `build_cache`: Docker's prune for that; reports the space reclaimed. A new fix kind `docker` (Docker itself, not one container); target "Docker".
  - Kept rollback containers are removed 24 h after the fix is verified (option `fixes.rollback_keep`, default 24 h), or by "Discard rollback" on the fix.
- **Verification** (new column `fixes.verification`: `pending`, `verified`, `not_verified`, `not_applicable`): after a fix ends `done`, if its finding came from a rule, Vegapunk watches that rule's key for `fixes.verify_window` (default 10 min, 2–60 min). Signal stays clear for the window → `verified` (and the finding resolves as today). Fires again → `not_verified` with the rule's fact line; the Fix panel offers Roll back when a rollback is kept. Fixes on findings without a rule (daily check) → `not_applicable`, shown as "Check it yourself".
- **Permission level** (new setting `agent_settings.permission_level`, migration 0021, default `ask_first`; on Settings → AI provider as a Select labelled "Agent permission level" with the brand book's terms and hints):
  - `observe_only`: fixes can be proposed and read, never approved ("Agent permission level is Observe only.").
  - `ask_first`: today.
  - `auto_fix`: a proposed container fix whose prompt asks only for `start` or `restart` runs without approval — enforced at the tool: in an auto-approved fix the executor's `container_action` refuses anything but start/restart. Stop, update, rollback, Docker clean-up, host and repository fixes always ask. The fix records `approved_by` (`you` or `auto-fix`), shown on the card.
  - Verification and rollback behave the same at every level.
- **Approval card wording** per the brand book: reason line names the level ("Agent permission level is Ask first."; for stop/update/cleanup "Stopping, updating and cleaning up always ask, at every agent permission level."); update fixes say the downtime ("`web` is recreated with the newest `nginx:1.27` image; a stopped copy is kept for rollback").

## As built (2026-12-02)
- Tasks 1 to 5 are built. Two departures from the decisions above:
  - The Agent permission level Select is on Settings > **Checks**, not AI provider: the page saves one section per tab, and Checks is where what the agent does on its own is set. It saves with the page's Save (`PUT /api/settings/agent`).
  - Verification counts the window from the first tick the signal is seen **clear** after the fix, not from when the fix ended, and gives a signal that has not cleared the window plus the rule's own look-back (`rules.restart_window`, `rules.sustain`) before calling it not verified: a restart loop's own lookback outlasts a restart that worked.
- Kept copies of fixes that cannot be verified (`not_applicable`) also go `fixes.rollback_keep` after the fix ended; pending and not verified ones stay until the administrator decides. A failed automatic removal is tried again an hour later.
- Auto-fix approves only at proposal time (from an investigation or "Propose a fix"); a proposal it could not approve then (another fix running, provider off) waits for the administrator.

## Global Constraints
- `host/docker.py` stays read-only; only `host/actions.py` changes Docker; Vegapunk never acts on its own container (update/rollback included).
- Recreate copies config from inspect data only; it never reads files in the container. Env values are copied in memory and never logged, stored or sent to the model.
- Every new action is recorded as a fix step; run records (PR #41) apply.
- A failed update always leaves the original container running.
- Commit trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; `make check` passes after every task.

## Review Focus
1. Update with a container on a user-defined network with aliases, published ports, named volumes and a restart policy comes back with the same settings.
2. Update failure at pull, create or start leaves the original running under its name.
3. Auto-fix can never stop, update or clean up without approval, whatever the prompt says.
4. Rollback after a not-verified update restores the old container exactly; a second rollback is refused.
5. Env values never appear in step output, run records or the model's context.

---
### Task 1: Update, rollback and clean-up actions (`host/actions.py`) with tests against a fake Docker client; migration 0021 (fixes.verification, fixes.approved_by, fixes.rollback_container, agent_settings / permission level), kind `docker`.
### Task 2: Executor tools and approval: `container_action` gains `update`; `docker_cleanup` tool for `docker` fixes; Roll back and Discard rollback routes (`POST /api/fixes/{id}/rollback`, `/discard-rollback`) as approved actions with ConfirmDialog; the investigator's prompt default mentions update and Docker clean-up fixes.
### Task 3: Verification: watcher in the runner tick (no new thread), statuses, resolution interplay, rollback-keep cleanup in prune; tests with a fake clock.
### Task 4: Permission levels: setting, API, enforcement (observe_only refuses approval; auto_fix auto-approves start/restart-only fixes and the tool refuses other actions), Settings Select with hints; tests.
### Task 5: UI: Fix panel shows verification (StatusBadge "Verified" / "Not verified" / "Checking for 10 min"), approved_by, Roll back / Discard rollback (ConfirmDialog), update downtime wording, Docker fixes; docs (AGENTS.md, SECURITY.md, CHANGELOG, design note); `make check`, smoke.
