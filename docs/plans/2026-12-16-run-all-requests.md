# Run a fix's command requests together

Status: approved by the owner, 2026-12-16.

## Why

A waiting host fix asks the administrator to decide each command on its own: one Run as root, one confirm dialog and one time-limit choice per command, card by card. The owner found that odd, and said the time limit isn't needed.

## Approaches

1. **One list, one Run all (chosen).** Each command can still be edited or skipped first. Root is never automatic, and every command still runs only after the administrator saw its exact text.
2. **Root commands named in the proposal and approved with the fix.** Deferred. The proposal often can't know the commands (they depend on what the fix finds as the user), and only an exact match would be safe, so many fixes would still end with requests. It may come later as an add-on.
3. **Root for the whole fix on approval.** Rejected: that is a fix getting root, which the 2026-12-04 rule exists to stop.

## Design

### What the administrator sees
A waiting fix's requests are one list, "Needs your approval", in the agent's order.
- **Each pending card:**
  - its position ("Command 2 of 3");
  - the agent's reason;
  - who it runs as (root, or the user);
  - the command, in mono;
  - the folder it starts in, when there is one.
- **Per-command controls:** **Edit** (the command becomes a Textarea, "Runs exactly what you type.", marked "edited"; **Undo edits** goes back) and **Skip** (asks nothing; the command is skipped at once, as today).
- **No per-command Run button.**
- **Decided cards** say how they ended, as today: ran, failed with exit code N, or skipped by you or automatically.
- **One button under the list:** primary when every command runs as the user, danger when any runs as root.
  - Labels: "Run N commands as root" (any root), "Run N commands" (none), "Run 1 command as root" / "Run 1 command".
  - Its hint: "Runs them in order and stops at the first that fails. Each may take up to 10 minutes. when any runs as root; "…Each may take up to 60 seconds." when all run as the user (refined in review, 2026-12-16: the user's limit is 60 s).
- **The confirm dialog:**
  - title "Run N commands on <host>?";
  - lists every command that will run, in order, as it will run (edits included), each marked "as root" or "as <user>";
  - confirm label the same as the button;
  - tone danger when any is root.
- **No time-limit choice.**
- **Skip the rest** stays a quiet button behind its ConfirmDialog.
- **While the batch runs:**
  - the panel re-reads every 2 seconds, as it does while a fix runs;
  - the card at work shows "Running…";
  - the button shows its busy state ("Running…") and is disabled;
  - Stop on the fix stops the command at work and the rest of the batch; its dialog says "The command at work is stopped, and no further command runs. The rest stay waiting." (added in review).
- **When a command fails** (exit code not 0, refused, stopped, timed out):
  - the batch stops there;
  - the commands after it stay pending;
  - the next one shows the existing warning ("Command N failed…" with "Check its output before running this one.");
  - the button runs the rest again.

### Time limit
- Fixed at 600 seconds for a root command (`ROOT_COMMAND_TIMEOUT`, replacing the choice among `ROOT_TIMEOUTS`).
- A command run as the user keeps `HOST_COMMAND_TIMEOUT` (60 s).
- The single-request route no longer takes `timeout`. Sent anyway, it is ignored, not refused, so an old page still works.

### Server
- **New route `POST /api/fixes/{id}/requests/run-all`:**
  - behind `require_admin` and the app header;
  - body `{"commands": {"<request id>": "<edited text>"}}`: only edited commands, optional. Each edit passes `check_command` (422), and an id that isn't a pending request of this fix is a 422;
  - checks, in order:
    - 404 for no such fix;
    - 409 when the fix isn't waiting, nothing is pending, or the executor is busy;
    - 403 at Observe only, as today.
- **It answers 202 at once and runs in the background.** The `Executor` runs the fix's pending requests in order, through the same path as a single request (`_run_request`: the one action lock, the decision point with `asked_by` admin, the step record, settle when nothing is left).
  - **It stops at the first command whose result isn't ok.** Those after it stay pending.
  - The background task survives the browser leaving.
- **Stop and shutdown** (`Executor.stop` for the fix, `shutdown`) end the command at work and the batch: no further command starts.
- **A crash or restart mid-batch** is handled by the existing startup recovery for a request left `running`. The rest stay pending.
- **Unchanged and still used:** `POST .../requests/{rid}/run` and `/skip` (Skip on a card; the single route stays for compatibility, while the page uses run-all) and `/skip-rest`.
- **One batch per fix at a time.** A second run-all while one runs is a 409.
- **`fix_payload` adds `batch_running`** (bool) so the page knows to poll and to show the busy state.

### Docs
- **AGENTS.md:** the "Host fixes" entry (Requests and the sequence paragraph; the fixed limits) and the routes.
- **`docs/host-fixes.md` and `docs/guide/fixes.md`:** the steps use the new button and dialog wording.
- **CHANGELOG** under Unreleased: Changed.

## Plan

Two tasks, test-first.

1. **Backend.**
   - `ROOT_COMMAND_TIMEOUT`; the single route ignores `timeout`.
   - `Executor.run_all(fix_id, edits)`: a background task with a stop flag; a stop of the fix ends it.
   - The run-all route and its checks; `batch_running` in `fix_payload`.
   - Tests:
     - order kept;
     - edits used;
     - stops at the first failure and leaves the rest pending;
     - skipped ones not run;
     - Stop ends the batch;
     - each 409, 403, 404 and 422;
     - app header required;
     - a root command gets 600 s and a user one 60 s;
     - the fix settles once nothing is pending.
   - Use the existing fake shell; no real command runs.
2. **Frontend.**
   - `FixPanel` request list:
     - no per-card Run, no time-limit Select;
     - Edit and Skip per card, with edits kept in the panel's state until run;
     - the one button with its labels and tone, and its confirm dialog listing the final commands;
     - polling and busy states while `batch_running`;
     - the failure warning.
   - Tests for each.
   - Docs and CHANGELOG.
