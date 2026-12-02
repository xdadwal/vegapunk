# Settings file and Prompts page: design and implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every tunable limit of Vegapunk and of its agent runs (logpose) becomes a setting stored in one TOML file in the data folder, edited on Settings → Limits and by hand, with changes picked up live. Separately, every prompt the agent is given becomes editable on a new Prompts page and is stored in the database.

**Architecture:** A new package `backend/vegapunk/options/` holds the schema (every option: key, type, default, bounds, unit, group, hint), a TOML reader (stdlib `tomllib`) and a small writer of our own (no new dependency), and `OptionStore`: the one in-memory current set, reloaded when the file changes, keeping the last good values when the file is invalid. Code that used module constants reads the current options instead. Routes in `api/options.py`; pages `pages/SettingsLimits` (a Settings tab) and `pages/Prompts.tsx`.

**Tech Stack:** Python 3.12 (`tomllib`), FastAPI, React 19.

## Decisions (owner, 2026-12-02)

- The file is the store. The pages read and write it; editing the file by hand is picked up within a few seconds, without a restart. An invalid file keeps the last good values and the pages show the error. No import or export.
- TOML. Only non-sensitive settings: API keys, the GitHub token and the admin account stay in the database (encrypted); startup-only settings (data folder, static folder, Docker URL, disk path, host root, secure cookies) stay environment variables.
- Prompts are kept in the database, not the file (owner, 2026-12-02): migration 0019 adds `agent_prompts (key TEXT PRIMARY KEY, text TEXT NOT NULL, updated_at TEXT NOT NULL)`, holding only prompts that differ from their default. The TOML file holds application limits only.
- Everything in every prompt is editable, including the safety lines, with today's wording as the default and "Reset to default" per task. Code-enforced limits (approval, the executor's one container, evidence checking, redaction, tool and time limits) do not depend on the prompt. The host instructions move from Settings → AI provider to the Prompts page as "About this host", shared by every task.

## Author's calls (change any)

- **File:** `<data dir>/vegapunk.toml`. Only values that differ from the default are written as `key = value`; every other option is written as a commented line `# key = default` with its hint above it, so the file lists everything and a future update can improve untouched defaults. Unknown keys are kept on rewrite and reported as warnings; a value of the wrong type or out of bounds makes the file invalid (last good values stay).
- **Live reload:** `OptionStore.current()` checks the file's modification time at most every 2 seconds (a `stat`, no thread) and reloads it when it changed.
- **Environment:** `VEGAPUNK_CAPTURE_INTERVAL` still wins when set; the page shows that option as set by the environment and read-only.
- **Instructions:** migration 0019 copies a non-empty `ai_settings.instructions` into `agent_prompts` as `about_host`; afterwards the column is unused. `PUT /api/settings/ai` stops taking `instructions`.
- **Limits:** a prompt is at most 20,000 characters; may be empty (the hint warns the task then gets only the data the code adds).

## The options (key, default, bounds)

Groups and keys, defaults equal today's constants (verify each against the code; the code's current value wins):

- `[chat]` `max_steps` 8 (1–50), `max_lookups` 12 (1–100), `time_limit` 180 s (10–3600), `max_tokens` 4096 (256–65536)
- `[checks]` `max_steps` 10 per phase, `max_lookups` 20, `time_limit` 300 s, `max_tokens` 4096, `max_findings` 5 (1–20), `min_evidence_line` 12 chars
- `[investigations]` `cooldown` 6 h, `backoff` 30 min, `daily_cap` 20 (0–500), `clear_after` 30 min, `review_quiet` 24 h
- `[rules]` `restarts` 3, `restart_window` 15 min, `high_percent` 90, `sustain` 10 min, `coverage` 0.8 (0.1–1), `disk_high_percent` 90, `disk_horizon` 24 h, `disk_trend_window` 6 h, `disk_min_history` 2 h, `disk_min_slope` 0.5, `disk_min_r2` 0.8, `clean_exit_codes` [0, 130, 137, 143]
- `[fixes]` `max_steps` 30, `max_actions` 15, `max_reads` 20, `time_limit` 600 s, `tool_time_limit` 80 s (at least 2 × `docker_stop_timeout` + 20 s), `docker_stop_timeout` 30 s, `max_tokens` 4096
- `[titles]` `enabled` true, `max_tokens` 256, `time_limit` 30 s
- `[tools]` `max_chars` 8000, `max_log_lines` 300, `max_log_bytes` 1000000, `max_containers` 50
- `[capture]` `interval` 15 s (env override), `raw_keep` 24 h, `rollup_keep` 30 d, `restart_keep` 30 d, `investigation_keep` 7 d, `finding_keep` 90 d, `fix_keep` 90 d
- `[github]` `refresh_every` 6 h, `per_tick` 10
- `[sign_in]` `session_lifetime` 30 d, `max_failures` 5, `lockout` 15 min
- Prompts (database, not the file): `about_host`, and per task: `chat`, `check`, `check_answer` (phase-2 message), `propose`, `propose_request`, `propose_answer`, `fix`, `fix_request`, `title` — each a multi-line string whose default is today's full static text.

Durations are written with units in the file (`cooldown = "6h"`, `"30m"`, `"15s"`, `"30d"`); numbers are plain.

## Global Constraints

- One reader/writer: only `vegapunk/options/` touches `vegapunk.toml`. Writes are atomic (temp file + rename) and keep mode 0644 owned by the process user.
- `OptionStore.current()` returns an immutable `Options`; callers read it at the start of each run or tick, never cache it across runs.
- No new dependency. `tomllib` reads; our writer escapes TOML strings correctly (multi-line literal or basic strings with escapes) and a round-trip test proves every default survives write → read unchanged.
- Changing an option never needs a restart, except `capture.interval` (applied at the next capture cycle) — state it in its hint.
- Every option has a hint (AGENTS.md "Say what a setting does, at the setting"), from the schema, shown on the page and written above the line in the file.
- Prompt structure: the code still appends the dynamic parts (host line, About this host, finding/container/fix data between random markers, open subjects) after the editable static text; editing a prompt never removes those.
- Commit trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; `make check` passes after every task.

## Review Focus

0. Prompts never end up in the TOML file, and the file never holds a secret.
1. A hand edit that breaks the file (bad TOML, a string where a number goes, a value out of bounds): the last good values stay in effect, the page shows the error and its line, and saving from the page is refused until the file is fixed or "Use the page's values" overwrites it.
2. The page and a hand edit at the same time: the page sends the file's modification time it loaded; a save against a changed file is refused with "The file changed since you opened this page. Reload to see it."
3. A prompt with unusual text (quotes, backslashes, unicode, a leading newline, 20,000 characters) is stored and used exactly; a string option in the file with TOML-hostile text round-trips exactly.
4. An option set to its bound or beyond (daily cap 0, coverage 1.0, a 1-second time limit) behaves sensibly and doesn't crash a run.
5. Upgrade: an existing install's host instructions become the `about_host` prompt, and nothing is lost.

---

### Task 1: The option schema, the TOML file and the store
**Files:** Create `backend/vegapunk/options/__init__.py`, `schema.py` (`Option` dataclass: key, group, type `int|float|bool|duration|str|int_list`, default, min, max, unit, hint, `env` name or None; `OPTIONS` tuple; `Options` frozen mapping with attribute access by `group.key`), `toml_file.py` (`read(path) -> (values, warnings)`, `write(path, values)`, duration parse/format), `store.py` (`OptionStore(path, env)`: `current()`, `save(changes, expected_mtime) -> Options` raising `StaleFile`/`InvalidOptions`, `status()` → mtime, error with line, warnings, env-locked keys), tests `backend/tests/test_options_*.py`.
**Tests:** defaults; round trip of every default and of hostile strings; bad TOML → last good + error with line; out-of-bounds/wrong type rejected; unknown keys kept and warned; env override locks `capture.interval`; reload after mtime change (fake clock + `os.utime`); stale save refused; atomic write; only non-defaults uncommented.
- [ ] TDD, commit "Add the settings file and its store".

### Task 2: Agent runs read the options
**Files:** `ai/operator.py` (chat limits, titles), `watch/investigate.py`, `fixes/execute.py`, `fixes/propose.py`, `ai/tools.py` (tool caps), `host/docker.py` (log bytes passed in, not global), `host/actions.py` (stop timeout passed in), `app.py` (create `OptionStore` at startup, `app.state.options`; pass it to Operator, Runner, Executor). Tests: each run builds its agent from `options.current()`; a changed option takes effect on the next run.
- [ ] TDD, commit "Read agent limits from the settings file".

### Task 3: Investigations, rules, retention, GitHub refresh and sign-in read the options
**Files:** `watch/runner.py`, `watch/rules.py` (`evaluate(conn, now, options, ...)`), `capture/rollup.py`, `capture/scheduler.py` (interval per cycle), `github/refresh.py`, `auth/sessions.py`, the API stale-after computation that uses the capture interval. Tests per module that a changed option changes behaviour.
- [ ] TDD, commit "Read watch, retention and sign-in limits from the settings file".

### Task 4: Prompts come from the database
**Files:** migration `0019_agent_prompts.sql` (table + copy of instructions), `ai/prompts_store.py` (`DEFAULT_PROMPTS`, `PROMPT_KEYS`, `load_prompts(conn) -> Prompts` with defaults filled in, `save_prompts(conn, changes, now)`, reset = delete the row; at most 20,000 characters each), `ai/prompt.py` (each builder takes the task's static text from the loaded prompts and appends the dynamic parts exactly as today; `DEFAULT_PROMPTS` holds today's texts, used as the schema defaults), the request/follow-up messages in `investigate.py`, `propose.py`, `execute.py`, `operator.py` (title); `about_host` replaces `config.instructions`; prompts are read fresh from the database at the start of each run; `api/settings.py` drops `instructions`. Tests: with defaults, every built prompt is byte-identical to today's (golden tests captured before the change); an edited prompt is used; empty prompt works; the migration copies instructions; `tests/test_db.py` LATEST = 19.
- [ ] TDD, commit "Take the agent's prompts from the settings file".

### Task 5: Options and prompts API
**Files:** `api/options.py`: `GET /api/options` (groups with each option's key, type, value, default, bounds, unit, hint, `locked_by_env`; file path, mtime, error, warnings), `PUT /api/options` `{changes: {key: value}, mtime}` (validates, writes, returns the new state; 409 stale, 422 invalid with per-key messages), `POST /api/options/overwrite` (writes the page's last good values over an invalid file). `api/prompts.py`: `GET /api/prompts` (each key: value, default, edited, hint, task), `PUT /api/prompts` `{changes: {key: text | null}}` (null resets to default), `POST /api/prompts/preview` `{task, texts}` → the full prompt with example data (fixed sample host, finding, container, fix). Admin + header rules as elsewhere. Tests for all.
- [ ] TDD, commit "Add the settings file API".

### Task 6: Settings → Limits tab
**Files:** `frontend/src/pages/SettingsLimits.tsx` (a `SectionHandle` section, grouped cards, number/duration/bool/list inputs with unit and hint, per-field "Reset", "edited" marks), register the tab in `pages/Settings.tsx` (`?tab=limits`), types, tests. The file path and any file error/warnings are shown at the top with "Use these values" when the file is invalid.
- [ ] TDD, commit "Edit limits on the Settings page".

### Task 7: Prompts page
**Files:** `frontend/src/pages/Prompts.tsx` at `/prompts`, side-nav item "Prompts", tabs About this host / Chat / Checks / Propose a fix / Fix executor / Titles; each field a `Textarea` with hint (when the task runs), "Reset to default", "edited"; "Preview" opens the full prompt from `POST /api/prompts/preview`; one Save and Reset for the page; remove Instructions from `AiProviderForm` (Setup keeps no instructions). Tests.
- [ ] TDD, commit "Add the Prompts page".

### Task 8: Docs and checks
**Files:** `AGENTS.md` (new convention entry "Settings file", update entries whose numbers are now defaults, Settings page tabs, Prompts screen in scope list, `about_host`), `SECURITY.md` (the file holds no secrets; prompts are editable and stored in the database, code limits are not), `docs/install.md` (the file, hand edits, env override), `README.md` (one line), `CHANGELOG.md`.
- [ ] `make check` and `sh scripts/smoke.sh` pass; commit "Document the settings file".
