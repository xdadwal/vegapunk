# Limits Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Cut the settings file from 57 options to 37, add the logpose context options, mark what goes to logpose, and make Settings > Limits a page of collapsible sections with plain duration labels.

**Architecture:** Options live in `backend/vegapunk/options/schema.py` (one `Option` per key; group order there is the page's order). A removed option becomes a module constant next to its one user. Context options reach logpose through `ai/operator.py` `build_agent`, the one place every agent is built. The page (`frontend/src/pages/SettingsLimits.tsx`) renders the groups the API returns.

**Tech Stack:** Python 3.12, FastAPI, pytest, ruff (backend); React, TypeScript, Vitest, Testing Library, oxlint, Prettier (frontend).

**Spec:** `docs/plans/2026-12-03-limits-redesign.md` (approved 2026-12-03). Read it first: its tables hold every value this plan uses.

## Global Constraints

- Work on a new branch `limits-redesign` from `main`. Do not push or open a PR unless the owner asks.
- Every task ends with `make check` from the repository root passing (it is what CI runs).
- Never edit `frontend/src/styles/components.css` or `tokens.css` (verbatim design-system copies). App rules go in `frontend/src/styles/base.css` or page CSS. Run Prettier from `frontend/`, never from `src/`.
- A removed option's value becomes an UPPER_CASE module constant in the file that uses it, named after the old key (`checks.max_findings` → `MAX_FINDINGS`). Where two files used it, the constant lives with the module that owns the behaviour and the other imports it.
- Values, defaults and bounds are exactly those in the spec's tables. Bounds of kept options do not change.
- UI wording: "Agent", not "AI"; every field keeps a hint; times only through `format.ts`.
- Tests never call a real provider or run a real host command.

## Review Focus

1. An existing `vegapunk.toml` that still sets a removed key (`[rules] disk_horizon = "2d"`, `[fixes] verify_window = "5m"`): loads with a warning per key, the key is kept in the file on save, its value is not used, and the page still saves. Test in Task 2.
2. A hand edit that sets `compact_to` ≥ `compact_at`, or `window` too small for a `max_tokens`: the last good values stay in effect, the page shows the error with the line, and saving is refused until it is fixed. Test in Task 4.
3. The page saving a change to one context option that breaks the cross-check with the other's saved value: a 422 naming both fields. Test in Task 4.
4. A section folded while its field has a save error from the server: it opens to show it. Test in Task 5.
5. Durations shown as the API returns them (`"90s"`, `"5m"`) round-trip unchanged through an untouched save: the page sends only changed fields. Test in Task 5.

---

### Task 1: Remove the disk trend rule

**Files:**
- Modify: `backend/vegapunk/watch/rules.py` (`_disk`, lines ~311-351)
- Modify: `backend/vegapunk/options/schema.py` (delete the five `rules.disk_*` trend options: `disk_horizon`, `disk_trend_window`, `disk_min_history`, `disk_min_slope`, `disk_min_r2`)
- Modify: `frontend/src/pages/SettingsLimits.tsx` (`RATIOS`: drop `rules.disk_min_r2`) and its test fixture
- Test: `backend/tests/test_watch_rules.py`

**Interfaces:**
- Produces: `_disk(conn, now, r) -> list[Signal]` returns the threshold signal only (key `disk_filling`, subject `host`, text `Storage at N% used.`), or `[]`.

- [ ] **Step 1: Write the failing test** `test_a_rising_disk_below_the_threshold_raises_nothing`: seed `host_metrics` 5-minute rows over 6 h rising from 50% to 80% steadily (the case the trend used to catch), evaluate, assert no `disk_filling` signal. Delete the existing trend tests (grep `full in about`, `disk_horizon`, `disk_min_`), keep every threshold test.
- [ ] **Step 2: Run** `cd backend && uv run pytest tests/test_watch_rules.py -q` — Expected: the new test FAILS (the trend fires).
- [ ] **Step 3: Remove** the trend half of `_disk` (everything after the threshold `if`, returning `[]`) and the five options. Remove any now-unused import or constant (`ROLLUP_RES` if unused).
- [ ] **Step 4: Run** `make check` — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -am "Remove the disk trend rule; storage warns at its threshold only"`

### Task 2: Fix 20 options as constants

**Files:**
- Modify: `backend/vegapunk/options/schema.py` (delete the 20 options in the spec's "Fixed in the code" table)
- Modify (one constant each, at the values in the spec table): `watch/investigate.py` (`MAX_FINDINGS = 5`, `MIN_EVIDENCE_LINE = 12`), `watch/rules.py` (`COVERAGE = 0.8`, `CLEAN_EXIT_CODES = (0, 130, 137, 143)`), `watch/runner.py` (`BACKOFF = timedelta(minutes=30)`, `CLEAR_AFTER = timedelta(minutes=30)`, `REVIEW_QUIET = timedelta(days=1)`), `host/actions.py` (`DOCKER_STOP_TIMEOUT = 30` seconds), `fixes/execute.py` (`HOST_COMMAND_TIMEOUT = 60` seconds, where it is passed to `HostShell.run`; `api/fixes.py` imports it), `fixes/verify.py` (`VERIFY_WINDOW = timedelta(minutes=5)`), `fixes/execute.py` (`ROLLBACK_KEEP = timedelta(hours=24)`), `ai/operator.py` (`TITLE_MAX_TOKENS = 256`, `TITLE_TIME_LIMIT = 30` seconds), `ai/tools.py` (`MAX_CONTAINERS = 50`), `capture/rollup.py` (`RAW_KEEP = timedelta(days=1)`, `RESTART_KEEP = timedelta(days=1)`, `INVESTIGATION_KEEP = timedelta(days=7)`), `github/refresh.py` (`PER_TICK = 10`), `auth/sessions.py` (`MAX_FAILURES = 5`, `LOCKOUT = timedelta(minutes=15)`)
- Modify: every reader found by `grep -rn "\.<key>\b" backend/vegapunk` for each removed key, including `api/fixes.py` (payload `verify_minutes` and `rollback_keep_hours` read the constants) and `auth/routes.py`
- Modify: `fixes.tool_time_limit`'s floor (it reads the stop timeout): it now reads `DOCKER_STOP_TIMEOUT`, so the floor is 2 × 30 + 20 = 80 s
- Test: the tests that set any removed option through `Options`/the file move to patching the constant or to the default; `backend/tests/test_options*.py`

**Interfaces:**
- Produces: the constants above, importable by name from the listed modules. `Options` no longer has these attributes; any reference is an `AttributeError`.

- [ ] **Step 1: Write the failing test** `test_a_removed_option_in_the_file_is_kept_and_reported` in `backend/tests/test_options_store.py` (or the file holding the store tests): a file with `[fixes]\nverify_window = "5m"\n[rules]\ndisk_horizon = "2d"\n[chat]\nmax_steps = 9\n`; assert the store loads with no error, `current().chat.max_steps == 9`, two warnings ending "isn't a Vegapunk setting. It is kept but not used.", and after `save({"chat.max_steps": 10}, version)` the file still contains `verify_window = "5m"` and `disk_horizon = "2d"`.
- [ ] **Step 2: Run** it — Expected: FAIL (`verify_window` is still an option, so no warning).
- [ ] **Step 3: Remove** the 20 options from the schema and replace each reader with its constant. Keep behaviour identical except `restart_keep` (now 1 day) and `verify_window` (now 5 minutes), which the spec changes.
- [ ] **Step 4: Run** `cd backend && uv run pytest -q` then `make check` — Expected: PASS. A test that asserted a removed option's old default (`verify_window` 10 min, `restart_keep` 30 days) is updated to the constant.
- [ ] **Step 5: Commit** `git commit -am "Fix 20 internal limits as constants; drop them from the settings file"`

### Task 3: New defaults, group order and duration units

**Files:**
- Modify: `backend/vegapunk/options/schema.py` (defaults per the spec's "Kept (32)" table; reorder `OPTIONS` groups to: `rules`, `investigations`, `chat`, `checks`, `fixes`, `tools`, `context` (Task 4), `titles`, `capture`, `github`, `sign_in`; `_dur` sets `unit=None`)
- Modify: `backend/vegapunk/api/options.py` (`GROUP_TITLES`: `rules` "Problems", `investigations` "Investigations", `chat` "Chat", `checks` "Checks and investigations", `fixes` "Fixes", `tools` "Agent tools", `context` "Model context (logpose)", `titles` "Conversation titles", `capture` "Data kept", `github` "GitHub", `sign_in` "Sign-in")
- Modify: `frontend/src/pages/SettingsLimits.tsx` `hintOf` (durations: "Default: 6h. Takes s, m, h or d.")
- Test: `backend/tests/test_options_schema.py` (or where defaults are tested), `frontend/src/pages/SettingsLimits.test.tsx`

**Interfaces:**
- Produces: `GROUPS` order as above; duration options have `unit is None`.

- [ ] **Step 1: Write the failing tests.** Backend `test_defaults_match_the_limits_redesign`: a dict of all 32 kept `name: default` from the spec's final list (durations as `timedelta`) equals `{o.name: o.default for o in OPTIONS if o.group != "context"}`; `test_durations_have_no_unit`: every `o.type == "duration"` has `o.unit is None`; `GROUPS[:6] == ("rules", "investigations", "chat", "checks", "fixes", "tools")`. Frontend: a duration option `{name: 'cooldown', type: 'duration', unit: null, default: '6h'}` renders label `cooldown` (no "(seconds)") and hint ending `Default: 6h. Takes s, m, h or d.`
- [ ] **Step 2: Run** both — Expected: FAIL.
- [ ] **Step 3: Change** defaults, order, `_dur`'s unit and `hintOf`. Fix tests that relied on old defaults (e.g. `max_steps` 8, interval 15 s) by setting the value they need explicitly rather than reading the default.
- [ ] **Step 4: Run** `make check` — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -am "New limit defaults, page order and plain duration units"`

### Task 4: Model context options, the logpose marker and the cross-check

**Files:**
- Modify: `backend/vegapunk/options/schema.py` (`Option` gains `logpose: str | None = None`; five `context` options per the spec's "Model context" table, `float` for `compact_at`/`compact_to`; set `logpose=` on the 10 marked kept options; add `check_together`)
- Modify: `backend/vegapunk/options/toml_file.py` `_parse` and `backend/vegapunk/options/store.py` `save` (call `check_together`)
- Modify: `backend/vegapunk/options/store.py` `status()` and `backend/vegapunk/api/options.py` `_payload` (add `"logpose": o.logpose`)
- Modify: `backend/vegapunk/ai/operator.py` `build_agent` (new keyword `context: Any | None = None`); callers in `ai/operator.py` (chat), `watch/investigate.py`, `fixes/execute.py` pass `context=opts.context`; titles pass nothing
- Test: `backend/tests/test_options_*.py`, `backend/tests/test_operator.py` (or where `build_agent` is tested), `backend/tests/test_api_options.py`

**Interfaces:**
- Produces: `Option.logpose: str | None` (the logpose argument name). `check_together(values: Mapping[str, Any]) -> dict[str, str]` in `schema.py`, given every option's value by name, returns errors by option name: `context.compact_at` and `context.compact_to` both get "Summarize to must be below summarize at." when `compact_to >= compact_at`; `context.window` gets "Must be at least 2048 tokens above the largest max_tokens (N)." when `window < max(chat, checks, fixes max_tokens) + 2048`. `build_agent(..., context=None)`: when given, adds `context_window=context.window`, `context_budget=context.budget`, `compaction_threshold=context.compact_at`, `compaction_target=context.compact_to`, `pointer_min_chars=context.pointer_min_chars` to the logpose kwargs. API option objects gain `logpose: string | null`.

- [ ] **Step 1: Write the failing tests.**
  - `test_build_agent_passes_the_context_options`: with a fake `make_agent` capturing kwargs, `build_agent(..., context=Options.defaults().context)` passes `context_window=128000, context_budget=64000, compaction_threshold=0.85, compaction_target=0.6, pointer_min_chars=1000`; with `context=None` none of those keys is passed.
  - `test_chat_checks_and_fixes_use_the_context_options` (one per caller, or a parametrized test using the existing scripted-model fixtures): the captured kwargs contain `context_budget`; a title's do not.
  - `test_compact_to_must_be_below_compact_at` (store `save`): saving `{"context.compact_to": 0.9}` with the default `compact_at` 0.85 raises `InvalidOptions` with both keys.
  - `test_a_file_breaking_the_context_rule_keeps_the_last_good_values`: write a valid file, load, then write `[context]\ncompact_at = 0.5\ncompact_to = 0.6\n`; `current()` still has the defaults, `status()["error"]` names `compact_to`.
  - `test_window_must_leave_room_for_max_tokens`: `save({"context.window": 16384})` with `max_tokens` 16384 raises `InvalidOptions` on `context.window`.
  - `test_logpose_options_are_marked`: `{o.name: o.logpose for o in OPTIONS if o.logpose}` equals the 14 from the spec (`chat.max_steps: "max_iterations"`, `chat.max_tokens: "max_tokens"`, `chat.time_limit: "run_timeout"`, the same for checks and fixes, `fixes.tool_time_limit: "tool_timeout"`, `context.window: "context_window"`, `context.budget: "context_budget"`, `context.compact_at: "compaction_threshold"`, `context.compact_to: "compaction_target"`, `context.pointer_min_chars: "pointer_min_chars"`); `GET /api/options` returns `logpose` on each option.
- [ ] **Step 2: Run** them — Expected: FAIL.
- [ ] **Step 3: Implement.** In `_parse`, run `check_together` on the defaults overlaid with the file's values and raise `InvalidFile` with each message placed by `_at` on its key's line; in `save`, run it on the current values overlaid with `clean` and raise `InvalidOptions`. Hints of the five context options are the spec's "Meaning" column, `window`'s ending "Set it to your model's real window."
- [ ] **Step 4: Run** `make check` — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -am "Add the model context options, passed to logpose, and mark what logpose reads"`

### Task 5: Collapsible sections and the logpose tag on the page

**Files:**
- Modify: `frontend/src/types.ts` (`LimitOption.logpose: string | null`)
- Modify: `frontend/src/pages/SettingsLimits.tsx` (each group a `<details className="limits-section">` with `<summary>`; a "logpose" tag beside marked labels; hint suffix)
- Modify: `frontend/src/styles/base.css` (or the page's CSS) for `.limits-section` and `.limits-tag`, reusing the chat thinking toggle's chevron pattern (`.vp-msg-thought-arrow` in `pages/agent.css`)
- Test: `frontend/src/pages/SettingsLimits.test.tsx`

**Interfaces:**
- Consumes: API option `logpose` (Task 4), group titles (Task 3).

- [ ] **Step 1: Write the failing tests.**
  - `test: sections start folded and name how many settings differ`: with a group of two options, one `value !== default`, the `summary` reads `Chat · 1 changed`, and the section is not `open`.
  - `test: a section opens when one of its fields is edited and stays open`: open it, change a field, assert the section is still `open` after the edit and after the page reloads its data.
  - `test: a section with a save error opens to show it`: the save answers 422 `{errors: {"context.compact_to": "…"}}` while "Model context (logpose)" is folded; after Save it is `open` and the message is visible.
  - `test: logpose settings carry a tag and name the argument`: an option with `logpose: 'max_iterations'` shows the text `logpose` next to its label and its hint ends `Passed to logpose as max_iterations.`; an option with `logpose: null` shows no tag.
  - `test: an untouched save sends only the changed field`: change one field, Save, assert the PUT body's `changes` has one key.
- [ ] **Step 2: Run** `cd frontend && npx vitest run src/pages/SettingsLimits.test.tsx` — Expected: FAIL.
- [ ] **Step 3: Implement.** Section open state: `open` when the user opened it, or it has a dirty field, or a field error; the summary's count is options whose saved value differs from the default. The chevron rotates like the thinking toggle's (reduced motion: no transition). The tag is the plain text `logpose` in a `vp-mono` span after the label text; it needs no `aria-label`, since the hint (the field's accessible description) already names the argument.
- [ ] **Step 4: Run** `cd frontend && npm run format && cd .. && make check` — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -am "Limits page: collapsible sections, a logpose tag, plain duration labels"`

### Task 6: Documents

**Files:**
- Modify: `AGENTS.md` (Settings file: groups now `rules`, `investigations`, `chat`, `checks`, `fixes`, `tools`, `context`, `titles`, `capture`, `github`, `sign_in`; the numbers it quotes: investigations cooldown/daily cap, checks steps and lookups, fixes limits, `capture.run_keep` 7 days, `fix_keep` 30 days, `clear_after`/`backoff`/`review_quiet`/`verify_window`/`rollback_keep`/`docker_stop_timeout` now constants; the watch rules: no trend; `findings.reopen_recent`'s cooldown name unchanged; the design-system bullet: Limits' collapsible sections are the app's own)
- Modify: `docs/install.md` ("Data and backups" retention if quoted), `docs/known-issues.md` (issue 7 resolved: thresholds are in `[rules]`; issue 10 still true for the threshold), `CHANGELOG.md` under `## [Unreleased]` (removed keys listed; new defaults; context options; collapsible Limits)
- Modify: `docs/plans/2026-12-03-limits-redesign.md` only if the build departed from it

- [ ] **Step 1: Run** `grep -rn "max_findings\|min_evidence_line\|clean_exit_codes\|clear_after\|review_quiet\|docker_stop_timeout\|host_command_timeout\|verify_window\|rollback_keep\|raw_keep\|restart_keep\|investigation_keep\|per_tick\|max_failures\|disk_horizon\|disk_trend\|disk_min_\|max_containers" AGENTS.md docs CHANGELOG.md README.md` and update every hit that describes a setting (a hit that only names the behaviour may stay).
- [ ] **Step 2: Run** `make check` — Expected: PASS.
- [ ] **Step 3: Commit** `git commit -am "Document the narrower settings file"`

### Task 7: Rebuild and look

- [ ] **Step 1: Run** `sh scripts/setup.sh` — Expected: "Vegapunk 0.1.0 is running".
- [ ] **Step 2:** `curl -s localhost:8000/api/health` answers 200, and `docker logs vegapunk` has no "Keeping the last good values" line: the review instance's own `vegapunk.toml` still sets removed keys (`verify_window`, `restart_keep`), which must load as warnings, not an error.
- [ ] **Step 3:** Render the Limits page statically (a vitest dump of the rendered markup, wrapped with the app's CSS, screenshotted by headless Chromium) with one section open, and check the tag, the count and the duration hints by eye.
