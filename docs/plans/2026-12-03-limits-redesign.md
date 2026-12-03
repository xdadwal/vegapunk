# Limits redesign: fewer options, collapsible sections, plain units

Decided with the owner on 2026-12-03.

## Why

Settings > Limits shows all 57 options of `vegapunk.toml` at once, in 10 groups. Most of them are how the app works inside, not something an administrator would change, so the page is hard to read and easy to get wrong. The owner wants a short page of the settings worth changing, in sections that fold away, before deploying on a home server.

## Goals

- Remove the disk trend rule (storage filling at a rate) and its options. Storage warns only at `rules.disk_high_percent`. A trend rule may come back later.
- Remove 20 more options as settings: their value becomes a constant in the code.
- Keep 32 options, with new defaults (the owner's values from testing, and looser agent limits for testing models).
- Add 5 options for how much input logpose keeps (a new "Model context" section), which Vegapunk leaves at logpose's defaults today. 37 options in all.
- Mark every option whose value is passed straight to logpose, so the page shows what tunes the agent library and what tunes Vegapunk.
- Each group on the page is a collapsible section.
- Durations are labelled consistently: no "(seconds)" on fields that take `30s`, `15m`, `6h`, `2d`.

## Non-goals

- No new options, no change to how the settings file is read, written, versioned or reloaded.
- No change to which limits exist in the code: a removed option keeps working at its fixed value.
- No migration: the settings file is not a database.

## Approaches considered

- **A. Keep removed options in the file only**, hidden from the page. Rejected: the owner wants the list itself narrowed.
- **B. Keep them on the page under "Advanced".** Rejected: the page would still carry every field.
- **C. Remove them as options (chosen).** Their values become constants next to the code that uses them.

## Removed

### The disk trend rule (5 options)

`rules.disk_horizon`, `disk_trend_window`, `disk_min_history`, `disk_min_slope`, `disk_min_r2`, and the trend half of `watch/rules.py` `_disk` (the line fit and its "full in about n h" signal). The threshold half stays: the measured disk, else the fullest real filesystem, at `disk_high_percent` or more. Signal key, title and finding wording for the threshold are unchanged.

### Fixed in the code (20 options)

| Option | Fixed value |
|---|---|
| `checks.max_findings` | 5 |
| `checks.min_evidence_line` | 12 characters |
| `rules.coverage` | 0.8 |
| `rules.clean_exit_codes` | 0, 130, 137, 143 |
| `investigations.backoff` | 30m |
| `investigations.clear_after` | 30m |
| `investigations.review_quiet` | 1d |
| `fixes.docker_stop_timeout` | 30s |
| `fixes.host_command_timeout` | 60s |
| `fixes.verify_window` | 5m (owner's value; was 10m) |
| `fixes.rollback_keep` | 24h |
| `titles.max_tokens` | 256 |
| `titles.time_limit` | 30s |
| `tools.max_containers` | 50 |
| `capture.raw_keep` | 1d |
| `capture.restart_keep` | 1d (was 30d: only the restart-loop rule reads these records, no further back than `rules.restart_window`, whose maximum is 1d) |
| `capture.investigation_keep` | 7d |
| `github.per_tick` | 10 |
| `sign_in.max_failures` | 5 |
| `sign_in.lockout` | 15m |

`fixes.tool_time_limit` stays an option (owner). Its existing floor (at least 2 x the Docker stop timeout + 20 s) now reads the fixed 30 s, so it is at least 80 s.

A removed key still written in someone's `vegapunk.toml` is reported as an unknown key (a warning, kept in the file), as today; its value no longer applies. The CHANGELOG says so and lists the keys.

## Kept (32), with new defaults

Bounds are unchanged unless noted.

| Option | New default | Was |
|---|---|---|
| `rules.restarts` | 2 | 3 |
| `rules.restart_window` | 5m | 15m |
| `rules.high_percent` | 90 | |
| `rules.sustain` | 10m | |
| `rules.disk_high_percent` | 90 | |
| `investigations.cooldown` | 6h | |
| `investigations.daily_cap` | 100 | 20 |
| `chat.max_steps` | 30 | 8 |
| `chat.max_lookups` | 50 | 12 |
| `chat.time_limit` | 5m | 3m |
| `chat.max_tokens` | 16384 | 4096 |
| `checks.max_steps` | 30 (each of the two phases) | 10 |
| `checks.max_lookups` | 50 | 20 |
| `checks.time_limit` | 15m | 5m |
| `checks.max_tokens` | 16384 | 4096 |
| `fixes.max_steps` | 50 | 30 |
| `fixes.max_reads` | 50 | 20 |
| `fixes.max_actions` | 15 | |
| `fixes.time_limit` | 20m | 10m |
| `fixes.tool_time_limit` | 90s | 80s |
| `fixes.max_tokens` | 16384 | 4096 |
| `tools.max_chars` | 16000 | 8000 |
| `tools.max_log_lines` | 500 | 300 |
| `tools.max_log_bytes` | 2000000 | 1000000 |
| `titles.enabled` | on | |
| `capture.interval` | 30s | 15s |
| `capture.rollup_keep` | 30d | |
| `capture.finding_keep` | 30d | 90d |
| `capture.fix_keep` | 30d | 90d |
| `capture.run_keep` | 7d | 14d |
| `github.refresh_every` | 12h | 6h |
| `sign_in.session_lifetime` | 30d | |

The default for `rollup_keep` stays 30d so the 30-day chart range has data (owner); the review instance's `rollup_keep = "7d"` was removed from its file on 2026-12-03. Defaults that change affect every install that has not set the option: AGENTS.md, `docs/install.md` (the retention described under "Data and backups") and the CHANGELOG are updated to the new numbers, as are the places that quote them (`fixes` and `investigations` paragraphs in AGENTS.md).

`capture.interval` at 30s: staleness and "not reporting" already scale with the interval (`STALE_AFTER_INTERVALS`), and `container_down` waits two intervals; nothing else assumes 15 s. `VEGAPUNK_CAPTURE_INTERVAL` still overrides it.

## Model context (new, 5 options)

logpose has no settings file: it takes its settings as arguments when an agent is built, and Vegapunk builds one per run in `ai/operator.py` `build_agent`, from the options current at the run's start. These five are logpose arguments Vegapunk does not pass today, so logpose's defaults apply. They become the `[context]` group, passed by `build_agent` to the agents of chat, checks, investigations, proposals and fixes (not titles: one short request, logpose's defaults).

| Option | logpose argument | Default | Bounds | Meaning |
|---|---|---|---|---|
| `context.window` | `context_window` | 128000 | 4096 to 2000000 tokens | the model's whole context window; a request that would not fit beside `max_tokens` is refused before it is sent |
| `context.budget` | `context_budget` | 64000 (logpose: 32000) | 2048 to 2000000 tokens | most input in one request |
| `context.compact_at` | `compaction_threshold` | 0.85 | 0.1 to 1 | share of the budget at which older turns are summarized |
| `context.compact_to` | `compaction_target` | 0.6 | 0.05 to 0.95 | share of the budget the summary brings it down to |
| `context.pointer_min_chars` | `pointer_min_chars` | 1000 | 100 to 100000 characters | a tool result from an earlier question longer than this is sent as a pointer the agent can follow |

128000 is what logpose assumes when no window is given; passing it explicitly adds the refusal before sending. The hint says to set the model's real window.

logpose refuses to build an agent unless `compact_to` < `compact_at`, or when `window` minus `max_tokens` leaves no room for input; either would fail every run. So `compact_to` must be below `compact_at`, and `window` at least 2048 tokens above the largest of `chat`, `checks` and `fixes` `max_tokens`. The options store gets its first check across two options: a save that breaks it is refused (422, with the message on both fields), and a hand-edited file that breaks it is treated like a value out of bounds (the last good values stay in effect and the page shows the error).

## Marked as logpose's

Each option carries in the schema the logpose argument it is passed as, or none. The API returns it, and the page shows a small neutral "logpose" tag beside the field's label (text, not colour), and the hint ends "Passed to logpose as `max_iterations`." Marked:

- `chat.max_steps`, `checks.max_steps`, `fixes.max_steps` (`max_iterations`)
- `chat.max_tokens`, `checks.max_tokens`, `fixes.max_tokens` (`max_tokens`)
- `chat.time_limit`, `checks.time_limit`, `fixes.time_limit` (`run_timeout`)
- `fixes.tool_time_limit` (`tool_timeout`)
- the five `context.*` options

Not marked: `max_lookups`, `max_reads` and `max_actions` (Vegapunk's own gate counts them, through logpose's `on_tool_call` hook) and `tools.*` (limits of Vegapunk's tools). Options shared by every kind of run stay in their own section (chat, checks, fixes); only the context options form a section of their own (owner).

## Final list

Every option of `vegapunk.toml` after this change, with its default: 37 keys, as the settings file would write them. `# logpose` marks those passed to logpose.

```toml
[rules]
restarts = 2
restart_window = "5m"
high_percent = 90
sustain = "10m"
disk_high_percent = 90

[investigations]
cooldown = "6h"
daily_cap = 100

[chat]
max_steps = 30   # logpose
max_lookups = 50
time_limit = "5m"   # logpose
max_tokens = 16384   # logpose

[checks]
max_steps = 30   # logpose
max_lookups = 50
time_limit = "15m"   # logpose
max_tokens = 16384   # logpose

[fixes]
max_steps = 50   # logpose
max_reads = 50
max_actions = 15
time_limit = "20m"   # logpose
tool_time_limit = "90s"   # logpose
max_tokens = 16384   # logpose

[context]
window = 128000              # logpose
budget = 64000               # logpose
compact_at = 0.85            # logpose
compact_to = 0.6             # logpose
pointer_min_chars = 1000     # logpose

[tools]
max_chars = 16000
max_log_lines = 500
max_log_bytes = 2000000

[titles]
enabled = true

[capture]
interval = "30s"
rollup_keep = "30d"
finding_keep = "30d"
fix_keep = "30d"
run_keep = "7d"

[github]
refresh_every = "12h"

[sign_in]
session_lifetime = "30d"
```

## The page

- One collapsible section per group, native `<details>`/`<summary>` with a chevron that turns (the same pattern as the chat's thinking toggle; the design system has no disclosure component, so this is the app's own, recorded in AGENTS.md's design-system bullet). Plain titles, in this order: "Problems" (rules), "Investigations", "Chat", "Checks and investigations" (checks), "Fixes", "Agent tools" (tools), "Model context (logpose)" (context), "Conversation titles", "Data kept" (capture), "GitHub", "Sign-in". Each summary line shows how many of its options differ from the default ("2 changed").
- All sections start folded. A section opens on its own when it holds a field with an error, and stays open while it has unsaved edits; the file-error banner and the page's Save, Reset and version check are unchanged.
- Durations: the schema's unit for a duration is no longer `seconds`. The field label has no unit; the hint ends "Default: 6h. Takes s, m, h or d." Numbers with a real unit keep it ("(tokens)", "(%)").
- Every remaining field keeps its hint; hints that mention a removed option or the trend are rewritten.

## Left to the builder

- Where each constant lives (next to its one user, named after the old key).
- Test changes: drop tests of removed options and the trend; keep the threshold tests; add tests for the folded sections (open on error, count of changed options) and the duration label.
- The `fixes.tool_time_limit` floor test, with the stop timeout now a constant.
