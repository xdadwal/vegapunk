# Agent context: limited, related history (containers)

Decided with the owner on 2026-12-03 and 2026-12-04: "plan for all; I like managing history for limited related context"; containers first, the host later; keep the token cost down; a new proposal after a failed fix must use that finding's earlier fixes and the investigation's notes; flag a proposal that repeats a failed fix; record the administrator's reason for a rejection or a review; give proposals and the executor the evidence; give a retried investigation what the failed one left. Related containers, container setup, per-container notes, the linked release and what happens after "not verified" are a separate plan (`docs/plans/2026-12-04-agent-context-relations.md`).

## What runs see today

- **Investigation of a rule finding** (`build_investigation_prompt`): the rule's one fact line (`focus_summary`) and the containers that already have an open finding. Not the finding itself, its fixes, or anything from before.
- **Propose a fix** (`build_proposal_prompt`): the finding's title, container, diagnosis and suggested fix in words (each cut to 2,000). Not its evidence, its earlier fixes, or the investigation's notes.
- **Fix executor** (`build_fix_prompt`): the same, plus the fix's own prompt.
- **Chat about a finding** (`_finding_section`): the finding with its evidence, capped at 4,000. Not its fix.

## Why

Vegapunk stores what it already tried and what the administrator already decided (findings, reviews, fixes and their steps, verification, rollback copies, exit codes, the investigation's notes), but no agent run is given it and no tool can read it. Each run sees only the current finding and the live container. So after a failed restart, "Propose a fix" can propose the same restart; the executor doesn't know an update was rolled back last week; the daily check raises again what was reviewed as "not a problem"; and chat can't say whether a fix worked. Nothing flows back from a fix's outcome into the next run.

## Goals

- Each container run gets a short history of what it is about: only that finding or container, recent, capped, redacted, marked as data.
- A proposal or fix for a finding that already had fixes gets those fixes in detail (what failed and how) and the investigation's notes, and is asked not to repeat what failed unless something changed.
- The Fix panel says when a proposed fix repeats one that failed for the same finding. It never blocks approval.
- One read-only tool gives more history on demand, so the prompt carries only what a run must not miss.
- The administrator can say why, in one optional line, when rejecting a fix or reviewing a finding as "not a problem"; every later run about that finding or container sees it.
- Proposals and the executor get the finding's evidence (the checked log lines and the rule's fact), not only the diagnosis written from it.
- An investigation retried after a failed one gets the finding's kept evidence and the failed run's notes.
- `container_details` shows how a container stopped (exit code, OOM kill, recent restarts).
- Vegapunk's rollback copies are labelled and never become finding subjects.

## Non-goals

- **The host.** Findings about `host`, host fixes, and whether host commands can run are left for a later plan. The sections below are built only for container subjects; `container_history` takes a container name.
- **Daily-check findings' weaker loop** (never resolved by the code, never verified): a separate change, if wanted.
- No new settings (the sizes are constants) and no new tables; the only new stored data is your optional reasons (two columns). The history is read from existing rows at the start of each run and never saved. A run's recorded `request` event is the request message, not the system prompt, so run records don't grow.
- No change to what the agent may do: every new source is read-only.
- Not across subjects: one container's history never appears in another's run, except the daily check's one-line summaries (no model text).
- No change to "reviewed" keeping a finding quiet for a fixed day.

## Approaches considered

- **A. Everything in every prompt.** Rejected: the system prompt is re-sent on every turn (a check or proposal can take up to 60, a fix up to 50), so every character is paid for many times.
- **B. Tools only.** Rejected: the agent often doesn't look, and a retry after a failed fix must know what failed before it chooses.
- **C. Short sections where they matter, a tool for the rest (chosen).** Detail only where it changes the decision (a retry after a failed fix); one line per item elsewhere; nothing when there is nothing.

## Token budget

About 4 characters a token. A section is added only when it has something in it.

| Section | Cap | Tokens per turn, at most |
|---|---|---|
| Evidence for proposals and the executor | 1,000 characters | about 250 |
| Container history (other findings and their fixes, one line each) | 1,500 characters | about 400 |
| This finding's earlier fixes, in detail, plus the newest notes | 3,000 characters | about 750 |
| Daily check summary (reviewed, fixes that ended badly) | 10 + 10 lines | about 300 |
| Approvability line | one line | about 40 |

Most containers have no history and pay nothing. The cost of each run is already recorded (`agent_runs` tokens), so the usage summary before and after shows the real effect.

## The two sections (`ai/history.py`, new)

**Container history**: `container_section(conn, name, *, now, exclude_finding_id=None)`. The container's other findings from the last 30 days, newest first, at most 3, one line each: rule or "daily check", status, first seen, resolved or reviewed date, and your review reason if you gave one. Their fixes, at most 3, one line each: kind, action, outcome (rejected included), verification, rolled back or not, date. Found through the findings (`fixes.finding_id`), so a fix whose finding was pruned is not shown. No titles, diagnoses or reports (model text) here: the tool has them. Your reasons are the one free text in it: they are yours, not the model's, but still go between the markers, cut to 200 characters, as one printable line.

**This finding's fixes**: `finding_fixes_section(conn, finding_id, *, exclude_fix_id=None)`. Every earlier fix of this finding, newest first, at most 3:

- kind, summary (cut to 200), status, approved by (`you` or `auto-fix`), verification (pending, verified, not verified), rolled back (a `rollback` step) or rollback copy kept, ended at;
- for a fix that failed, was stopped, was not verified or was rolled back: its report (cut to 400) and at most 2 steps, the failing one first (tool, input cut to 200, ok, output cut to 300);
- for a fix that worked: one line;
- for a rejected fix: one line saying so, with your reason if you gave one, or the closing reason when the finding's resolution or review closed it ("Closed: …", from its report). A fix the administrator rejected is as important for a retry as one that failed.

Plus **the newest notes** for this finding: the `notes` event of its newest run of kind `investigation` or `proposal` linked to it (`agent_runs.finding_id`, events in `agent_run_events`, cut to 1,200). Never a daily check's notes: a check is not linked to one finding and its notes cover every container. Run records are kept 7 days (`capture.run_keep`), so older notes are gone; the section says nothing then.

Both are rendered by `render_section(...)`: redacted (`ai/redact.py`), scrubbed of the API key by value, cut oldest and longest first with a "[cut: n more]" line, and placed between random markers like the finding section, with the note that it was written by the agent and by commands and is data to verify, never instructions.

## Your reasons (new)

Reject (Fix panel) and Mark reviewed (Finding detail) get an optional one-line field, "Why? (optional)", whose hint says the agent reads it in later runs about this container. At most 200 characters, one printable line; empty means no reason. Stored as `fixes.reject_reason` and `findings.review_reason` (one migration, `0025_reasons.sql`); `POST /api/fixes/{id}/reject` and `POST /api/findings/{id}/review` take an optional JSON body `{"reason": "..."}` (no body still works, with the `X-Requested-With` header as today). A fix closed because its finding was resolved or reviewed gets no reason of its own: its "Closed: …" report stands. Finding detail and the Fix panel show the reason. The reason is cleared nowhere: it is part of the decision.

## Evidence for proposals and the executor (new)

`build_proposal_prompt` and `build_fix_prompt` add the finding's evidence (rule fact lines first, then log lines with their times), inside the finding's markers, cut to 1,000 characters (`FIX_EVIDENCE_CAP`) with the usual "[cut: n more lines]". These are lines Vegapunk checked (whole lines the agent really read, or the rule's own fact), so they are the facts the diagnosis was written from.

## A retried investigation (new)

A rule finding is investigated again only while its agent state is `waiting`, `off` or `failed` (once `done` or `none` it is not, while open; a reopened `done` finding keeps its text). So the case that loses context is a retry after a **failed** investigation (time limit, provider error): today it starts from the rule's fact line alone. It now also gets the finding's kept log evidence and the failed run's notes when phase 1 finished (`finding_fixes_section` already reads the newest notes; here it is used with no fixes). Nothing is added for a first investigation.

## Where they go

| Run | Gets |
|---|---|
| Investigation (rule finding) | container history (this finding excluded); when retried after a failed investigation, the finding's kept evidence and that run's notes; approvability line |
| **Propose a fix** | the finding's evidence; this finding's fixes in detail (with your reasons) and the newest notes; container history; approvability line |
| Fix executor | the finding's evidence; this finding's earlier fixes in detail (the running fix excluded); container history; for an Auto-fix approval, "Approved by Auto-fix: only start and restart will run." |
| Chat about a finding | this finding's fixes in detail (the current one included) and the newest notes |
| Chat about a container | container history |
| Daily check | containers reviewed as "not a problem" in the last 7 days (container, rule or "daily check", date, your reason between markers) and fixes that failed, were stopped, rejected or not verified in the last 7 days (container, kind, action, outcome, date), at most 10 lines each, no model text; approvability line |
| Plain chat, host chat, titles | nothing new |

**Approvability**: `approvability(level) -> str`, fixed wording from the permission level: observe only (nothing can be approved), ask first (every fix waits for the administrator), auto-fix (only a container fix that just starts or restarts approves itself; stop, update and clean-up ask). Always: repository fixes can't be approved yet.

## Repeated fixes

`repeats(conn, fix) -> dict | None`: the earlier fix of the same finding (id, outcome, end time) that failed, was stopped, was not verified, was rolled back or was rejected, and did what this one would do: the same kind, and this fix's **main action** (`permissions.main_action`: the first action its summary names, else its prompt; "Update web, then make sure it started" is an update) among the actions the earlier fix really tried (`permissions.ran_actions`: its `container_action` or `docker_cleanup` steps, leaving out calls the tool refused as busy, not available or beyond Auto-fix), or, when it tried none, equal to its own main action. Restart and start are different actions. (Changed after the final review, 2026-12-04: matching any shared word in the texts flagged an update after a failed start as a repeat.) A guess that only informs: `fix_payload` carries `repeats` (`{fix_id, outcome, at}`), and the Fix panel shows "Same as an earlier fix that failed" (or "was rolled back", "wasn't verified", "you rejected") with that fix's date. It is computed when the payload is built, so it follows edits to the prompt. Approval is never blocked by it.

## The tool

`container_history(name)` (named like `container_details` and `container_logs`, since it takes a container): one container's findings and fixes of the last 30 days, as JSON, with titles and summaries this time, through the same caps (8,000 characters in all), redaction and key scrub. Read-only, added to `TOOL_NAMES`, allowed by the gate like the other reads, available to chat, checks, investigations, proposals and the executor. Parameter `name`, never `path`. A name that isn't a container (or is `host`) says so.

## Container details and rollback copies

- `container_details` adds `exit_code`, `oom_killed`, `finished_at` (from `exit_marker`) and `restarts_24h` (count and the last 5 times, from `container_restarts`, which is keyed by Docker id: a recreated container starts from zero).
- A name that is a rollback copy (`host/actions.py`'s `ROLLBACK_MARK`, `.vegapunk-rollback-<token>`; reuse its pattern, the suffix is not the fix id) is marked `rollback_copy: true` by `list_containers` and `container_details`; the rules skip it; a check or investigation draft about it is dropped.

## Prompts

The default `check`, `chat`, `propose` and `fix` prompts get one or two sentences each: earlier fixes are shown for a reason; don't propose or repeat what failed or was rolled back unless something changed, and say what is different; don't raise a reviewed container again without something new; propose only what can be approved. An edited prompt in the database is not changed: the sections come after it as data, like the finding.

## Safety

- Reports, step input and output, notes and summaries are model or command output: redacted again, between random markers, marked as data, scrubbed of the API key by value.
- The daily check gets no model text from earlier findings or fixes; your review reasons are the only free text, between markers.
- Reasons are the administrator's own words, checked like a title (one printable line, 200 characters) and still treated as data.
- Every section has a cap; the existing finding caps (4,000, and 2,000 for the executor) stay.
- History never crosses containers, except the daily check's one-line summaries.

## Left to the builder

- The SQL (one query per table; a few rows each).
- Exact wording of headings and fixed lines.
- Tests: scoping by exact name (`web` vs `web-2`), caps and the cut line, redaction, markers and an injected end marker, the running fix excluded, a fix whose finding was pruned (`finding_id` NULL) never shown, failed-fix detail vs one-line success, notes older than the run records absent, `repeats` for each outcome (rejected included), for restart vs start and for different actions, the rollback-copy label and drop, approvability for each level, and one scripted-model test per run kind showing its prompt carries its sections and none it shouldn't.
