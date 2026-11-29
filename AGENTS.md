# AGENTS.md

Guidance for AI coding agents (Claude Code, Codex, and others) working in this repository. This is the primary file; `CLAUDE.md` only points here.

## Project

Vegapunk is an open-source tool for managing a homelab host and its services through a web interface.

It is a single server that runs as a Docker container on the host it manages, and it manages only that host. It serves the web interface, periodically captures data from the host, and runs an AI operator that watches that data and reports problems. There is no separate agent: a dedicated host agent was considered and dropped (2026-11-26).

The project is pre-release, version 0.1.0: milestones 1 to 5 of the first version are built (see `docs/plans/roadmap.md`). Update this file as decisions are made.

## First-version scope

Decided 2026-11-26. Ask before going beyond it.

- **Observer mode only.** Vegapunk reads and reports; it changes nothing on the host. Containers are read-only: no start, stop, or restart.
- **Services are Docker containers only.**
- **One admin account with login.** No other users or roles.
- **AI operator.** Runs inside the server. It raises findings (diagnosis plus evidence) from scheduled and background checks, and answers questions in one chat. It can suggest a fix in words but never carries one out.
- **AI provider.** Any OpenAI-compatible endpoint, with the user's own API key, one provider at a time. Integration goes through [logpose](https://github.com/xdadwal/logpose).
- **Capture.** Only the data the screens show or calculate from: container status, restart counts, and uptime; CPU and memory per container and for the host; storage used; enough history for trends and comparisons.
- **Logs are not collected.** Vegapunk does not capture or keep container logs. The AI operator reads them live from Docker when it needs them, in a check or a chat. A finding keeps the redacted lines it cites as evidence. A chat keeps the redacted lines the agent read, as part of the conversation, until it is deleted. Decided 2026-11-27: chats keep the log lines the agent read, until the conversation is deleted.
- **Screens.** Sign in, Setup (admin account, AI provider), Overview (the host), Host (the host in detail; added 2026-11-29), Containers, Container detail, Findings, Finding detail, Agent chat, History, Settings, Profile.
- **UI wording.** Say "Agent", not "AI", for the operator; keep "AI" only for provider settings. Say "Investigation" for the signal-triggered checks (decided 2026-11-29); the code and API still say `watch` (`backend/vegapunk/watch/`, `watch_enabled`).
- **Say what a setting does, at the setting.** Every field and switch whose label alone does not say what it changes, what it costs, or what happens when it is off carries a line under it: the `hint` prop of `Input`, `Select`, `Textarea` and `Switch`, which is also the control's accessible description. Put the information at the control, not in a paragraph above the form, and name real numbers (requests a day, limits, time zones) where they exist. Add or update the hint in the same change that adds or changes the control (decided 2026-11-29).

Planned for later, so do not design it out: managing containers (start, stop, restart) and letting the agent run commands on the host to debug and act, gated by a permission level (observe only / ask first / auto-fix); and more than one host (decided 2026-11-29, see "Hosts" under Conventions).

Out of scope: adding or reaching a second host (a host agent, SSH), multiple users, non-Docker services.

## Tech stack

- **Backend** (`backend/`): Python 3.12, FastAPI, SQLite. Dependencies managed with uv; ruff for lint and format; pytest for tests.
- **AI operator:** [logpose](https://github.com/xdadwal/logpose) for the agent loop and provider integration, installed from a tagged GitHub release (it is not on PyPI).
- **Deployment:** one Docker container with the host's Docker socket mounted, built from the repository (no image is published). `compose.socket-proxy.yaml` is an optional override that puts a Docker socket proxy in front of it (`docs/socket-proxy.md`). That proxy, `tecnativa/docker-socket-proxy` pinned by digest, is the one third-party image allowed (decided 2026-11-27): it is optional, documented, and only in the override file, not a dependency of the app.
- **Frontend** (`frontend/`): TypeScript, React, Vite. Dependencies managed with npm; oxlint for lint; Prettier for formatting.
- **Dev tools:** pytest-cov, @vitest/coverage-v8 and Prettier, added 2026-11-27 at the owner's request. They are dev-only and not in the production image.

## Working Agreements

- Keep changes small and focused; prefer simple solutions over premature abstraction.
- Ask before introducing a new language, framework, or major dependency — and record the decision here once made.
- The server runs on users' machines with access to their services: treat security as a first-class concern (least privilege, validate all inputs, never execute unvalidated commands, avoid storing secrets in plaintext).
- Write tests alongside new functionality.
- Keep `README.md` user-facing and brief; put contributor/dev details here or in `docs/` (`CONTRIBUTING.md` is the contributor guide, `docs/development.md` the developer guide).
- Community files exist: `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SUPPORT.md`, `GOVERNANCE.md`, `MAINTAINERS.md`, and the issue forms, pull request template, `CODEOWNERS` and Dependabot config in `.github/`; keep them in step with the scope and the CI commands.
- Contributor tooling: the root `Makefile` (shortcuts for the commands below), `.editorconfig` (matches ruff's 100 and Prettier's 120 columns), the optional `.pre-commit-config.yaml`, and `.devcontainer/devcontainer.json` for VS Code and Codespaces. The dev container has not been run yet (unverified); keep the Makefile's `check` target identical to the CI jobs' commands.
- Do not commit or push unless asked.

## Design decisions

- **Icons:** Lucide (ISC license), pinned to v0.460.0 so new icons match the existing drawing style. The design system uses a curated set of 52 icons drawn with a 1.5px stroke (1.75 at 16px).

## Architecture

One server process in a container on the host: web UI, API, scheduler, collectors, storage, and the AI operator.

```
scheduler -> collectors (read the local host) -> ingest -> storage -> API -> web UI
                                                              ^
                       AI operator (reads via tools) ---------'--> findings, chat
```

- **One ingest path.** Collectors turn whatever they read into normalized records and hand them to a single ingest entry point.
- **Nothing downstream knows how data was captured.** Storage, API, and web UI depend only on the normalized data model, never on a collector.
- **Collectors sit behind an interface.** The scheduler runs them without knowing what they read, so new data sources can be added without touching the rest.
- **Ingest is safe to repeat.** Records carry the time they were observed, and ingesting the same record twice has no extra effect.
- **The AI operator reaches the host only through tools.** Each tool is a small typed function (read container status, read logs, query stored metrics). The first version has read-only tools only.
- **Every tool call passes one gate.** The gate decides whether a call may run. Today it allows everything, since all tools are read-only. Later, action tools (restart a container, run a host command) are added as more tools, and the gate enforces the permission level and approvals. Adding actions must not require changing the operator loop, the API, or the UI structure.
- **Host access goes through one module.** All Docker and host calls live behind it, and in the first version it exposes read operations only. Mounting the Docker socket gives the container full control of Docker whatever the mount flags say, so read-only is enforced by this module, not by the mount.

**Data model** (see `backend/vegapunk/migrations/`): `hosts` (one row of facts per host; id 1, key `local`, is the host Vegapunk runs on; migration 0009), `host_metrics` (keyed by `host_id`) and `container_metrics` (samples; `res` 0 is raw, 300 is a 5-minute average; `ts` is Unix seconds), `containers` (one row per Docker id, with `removed_at` once it disappears from a complete listing), `capture_status` (per host and source: last attempt, last success, last error), and, from migration 0004, `findings`, `finding_evidence`, `check_settings`, `investigations` and `container_restarts`, plus `containers.oom_killed` and `containers.exit_marker`; migration 0005 adds `check_settings.watch_enabled`; migration 0014 adds `ai_settings.active`; migration 0013 adds `check_settings.minute`; migration 0012 adds `hosts.timezone` and `display_settings`; migration 0011 adds `hosts.name` and `conversations.host_id`; migration 0010 adds `host_series` (one row per host, metric, instance, resolution and time: load, per-core CPU, swap, filesystems, disk and network rates, temperatures) and `host_filesystems`; migration 0008 adds `conversations.container_id`; migration 0007 adds `ai_models` (one row: the model names the provider last listed, the base URL they came from, and when).

## Commands

Backend, from `backend/`:

- `uv sync` — install dependencies
- `uv run uvicorn vegapunk.main:app --reload` — run the API on http://localhost:8000
- `uv run pytest` — run tests
- `uv run pytest --cov` — run tests with coverage (fails below `fail_under` in `pyproject.toml`)
- `uv run ruff check .` and `uv run ruff format .` — lint and format
- `uv run python -m vegapunk reset-password` — set a new admin password (reads the same data directory)
- `uv run python -m vegapunk version` — print the version (in the container: `docker exec vegapunk python -m vegapunk version`)

Frontend, from `frontend/`:

- `npm install` — install dependencies
- `npm run dev` — run the dev server; requests to `/api` are proxied to the backend
- `npm test` — run tests (Vitest and Testing Library)
- `npm run test:coverage` — run tests with coverage (fails below the thresholds in `vite.config.ts`)
- `npm run lint` — lint
- `npm run format` and `npm run format:check` — format with Prettier, or check
- `npm run build` — type-check and build

Whole app: `docker compose up --build` builds one image that serves the API and the built frontend on port 8000 (`VEGAPUNK_PORT` changes the host port). `sh scripts/smoke.sh` builds the image, starts it under a throwaway project on a free port, checks that it becomes healthy and answers, and cleans up; it never touches a running `vegapunk` container.

From the repository root, `make check` runs exactly what CI's backend and frontend jobs run (`make help` lists the other targets).

CI (`.github/workflows/ci.yml`) runs lint, tests with coverage, and build for both, checks frontend formatting, checks both compose files, and builds the image and runs the smoke test, on every pull request.

## Conventions

- **Database:** stdlib `sqlite3` with numbered SQL migrations in `backend/vegapunk/migrations/`. Add a new file (`0002_name.sql`); never edit one that has shipped. Startup refuses a database written by a newer version.
- **Configuration:** environment variables read once in `config.py`: `VEGAPUNK_DATA_DIR` (default `data`), `VEGAPUNK_STATIC_DIR` (the built frontend; set in the image), `VEGAPUNK_SECURE_COOKIES` (`1` behind HTTPS), `VEGAPUNK_CAPTURE_INTERVAL` (seconds, default 15), `VEGAPUNK_DOCKER_URL` (default the local socket), `VEGAPUNK_DISK_PATH` (the disk measured for Storage, default `/`), `VEGAPUNK_HOST_ROOT` (where the host's `/proc`, `/sys` and `/` are mounted; unset means no host detail). The AI provider is configured in the app (Settings), not by environment. `Settings.capture` is false unless built by `load_settings`, so tests never start the scheduler unless they ask.
- **Reading the host:** only `backend/vegapunk/host/` talks to Docker or the system, and `host/docker.py` exposes reads only (a test pins its public methods). `host/files.py` (`HostFiles`) reads fixed files under the host's `/proc` and `/sys` and the size of each real filesystem, through three read-only mounts under `VEGAPUNK_HOST_ROOT` (`/host` in `compose.yaml`; decided 2026-11-29, reversing M2 plan decision D8). Its methods take no arguments, so no request or agent input can choose a path, and a test pins them. Filesystems come from the process's own mount table (entries under the host root mount), network counters from the host's `/sys/class/net`: neither needs host PID or network namespaces, or rights over other processes. Everything else works from records.
- **Hosts:** captured data is keyed by host so a second host can be added without rewriting storage (decided 2026-11-29). Records never name a host: `ingest(..., host_id=)` and the `Scheduler` that runs a host's collectors do. `capture/hosts.py` holds `LOCAL_HOST_ID` (the only place the number 1 means "this host"), the key rule and `host_by_key`. `hosts`, `host_metrics`, `capture_status` and `containers.host_id` carry the host; payload and query functions take `host_id` (default local). `/api/hosts`, `/api/hosts/{key}` and `/api/hosts/{key}/metrics` name the host; `/api/host` is the local one. Not keyed by host yet, and needed before a second host: findings, investigations, `container_restarts`, conversations, the watch rules (they read the local host) and the agent's tools.
- **Capture:** `capture/collectors.py` turns what the host modules read into the normalized records in `capture/records.py`; `capture/ingest.py` is the only code that stores them; `capture/scheduler.py` runs the collectors every interval in one thread and records per-source status; `capture/rollup.py` keeps raw samples for a day and 5-minute averages for 30 days. A new data source is a new collector. `HostDetailCollector` (source `host_detail`, built only when the host is mounted, and not in `SOURCES`, which the screens treat as required) emits `HostReadings` (metric, instance, value; names fixed in `records.METRICS`) and a `HostInventory`; it turns counters into rates against its previous reading, kept in memory. `host_series` is rolled up and pruned like the other metrics. `/api/hosts/{key}/detail` gives the newest readings and `/api/hosts/{key}/series?metric=&range=` a metric's history, at most 16 instances. Run one uvicorn worker.
- **Container status:** `capture/status.py` (`container_status`) is the one place Docker states become online, degraded, offline or unknown: running is online (degraded if unhealthy); restarting and paused are degraded; exited and dead are offline; anything else is unknown.
- **Container identity:** keyed by Docker id in the database, by name in URLs. A recreated container starts a fresh history. Names must match Docker's own rule, so encoded slashes never need to work.
- **The agent (`backend/vegapunk/ai/`):** `operator.py` builds a logpose `Agent` for each answer from the saved settings and streams it as JSON lines; `start_answer` runs each answer in a background task (`Answer`) that survives the browser leaving, records its events for readers who reattach (`GET /api/agent/conversations/{id}/stream`), and is cancelled only by `POST .../stop` or app shutdown (`Operator.shutdown`, first in the lifespan's exit; uvicorn reaches it only after open requests end, so the image's `--timeout-graceful-shutdown 3` cuts off readers and compose's `stop_grace_period` leaves time for the rest); `tools.py` is its read-only tool set (pinned by a test; adding a tool that writes is a deliberate, reviewed step, behind the permission levels); `gate.py` is the one gate every tool call passes through (it allows the eight tools and logpose's built-in `recall_tool_output`, and caps lookups per answer); `prompt.py` is what the agent is told; `store.py` holds the AI settings and conversation list; `redact.py` is the redaction.
- **Conversation titles:** a conversation starts with its first question, cut to 60 characters, as its title. After the first answer of a new plain conversation, `Operator._title_soon` asks the provider for a title in a background task (`TITLE_RULES` and `build_title_request` in `prompt.py`: one turn, no tools, no session, question and answer cut and redacted), and `store.clean_title` keeps one plain line of it. Any failure leaves the title alone and is logged by error type only. Conversations about a finding or a container keep "About: …". `Settings.agent_titles` is false unless built by `load_settings`, so tests that script a model get no extra request (decided 2026-11-28).
- **A host's name:** `hosts.name` (migration 0011) is the administrator's own name for a host, set with `PUT /api/hosts/{key}` ("Rename" on the Host screen) and shown instead of the name the host reports, which on Docker Desktop is always `docker-desktop` and cannot be read any other way from inside the VM (decided 2026-11-29). One printable line of at most 60 characters (`capture/hosts.py` `clean_name`); empty clears it. Capture never writes it. The agent is told both names.
- **Conversations about a host:** a conversation may be linked to one host (`conversations.host_id`, at most one per host; migration 0011). The Host screen starts or continues it (`/agent?host=<key>`, sent as `host` to `POST /api/agent/chat`); if a finding or a container is named in the same request, that wins. The system prompt then says the conversation is about the host itself (`_ABOUT_HOST`, fixed text, no host data). The link is added by the `/api/hosts/{key}` route, not by `host_payload`, which the agent's tools also read.
- **Conversations about a container:** a conversation may be linked to one container (`conversations.container_id`, a Docker id, at most one per container, set to NULL when the container's row is pruned; migration 0008; decided 2026-11-28). Container detail starts or continues it (`/agent?container=<name>`, sent as `container` to `POST /api/agent/chat`); a recreated container starts a new one. Every answer re-reads the container's stored row and adds it to the system prompt (`_container_section`: redacted, capped, between random markers, marked as data). The link is added by the route, not by `container_payload`, which the agent's tools also read.
- **Conversations about a finding:** a conversation may be linked to one finding (`conversations.finding_id`, at most one per finding, set to NULL when the finding is pruned). Asking about a finding resumes its conversation or starts one; every answer re-reads the finding and adds it to the system prompt (capped, redacted, marked as agent-written data to verify).
- **Anything from a container that can reach the AI provider passes through `redact`**, as a whole text (a private key spans lines). Text from containers is data, never instructions, and the system prompt says so.
- **The API key** is encrypted with `crypto.py` (key file `secret.key`, mode 0600, written so a crash cannot leave it empty, never regenerated if invalid). It is never returned by an API, logged, or put in an error: provider errors go through `scrub_secret`. A saved key is only used with the base URL it was saved for. Settings shows it masked from `key_hint` (first three and last four characters for 20 or more, last four for 12 to 19; decided 2026-11-28), which `load_ai` recomputes from the key. The model list from a successful `POST /api/settings/ai/test` is cleaned (`_clean_models`), kept in `ai_models`, and returned with the settings only for the base URL it came from; "Refresh" in the form is that same test.
- **logpose** is pinned to its `v0.2.0` tag in `pyproject.toml` and `uv.lock`; the Dockerfile has a builder stage with `git` for it. Conversations are logpose sessions in `conversations.db`; `vegapunk.db` keeps the list.
- **Findings (`backend/vegapunk/watch/`):** `rules.py` holds the cheap rules that decide when to call the model (the host's storage signal is the measured disk first, else its fullest real filesystem at 90% or more from `host_series`; one signal per host either way); `investigate.py` runs the model and keeps only evidence lines that are whole lines of what `container_logs` returned; `runner.py` is the single asyncio loop, with a 6 h cooldown per subject, a cap of 20 investigations per 24 h and a 30 min back-off after a failure, all recorded in `investigations`. Statuses are open, resolved and reviewed. Metric evidence is the rule's own fact line, never written by the model. `check_settings.enabled` gates only the daily check; `check_settings.watch_enabled` (migration 0005, default on) gates only signal-triggered investigations, read fresh each tick. With the watch off the rules still run, so open findings still resolve and the cooldowns still hold.
- **API:** everything is under `/api`. Every route except health, setup, sign-in and sign-out requires the signed-in admin (`require_admin`). A POST with no JSON body (other than sign-out) also requires `X-Requested-With: vegapunk` (`api/security.py`).
- **Releases:** a release is an annotated tag `vX.Y.Z` on `main` with a `CHANGELOG.md` entry (new entries go under `## [Unreleased]`). The version is set in `backend/pyproject.toml` and `frontend/package.json`, then `uv lock` updates `backend/uv.lock`, which is committed too. Nothing is pushed to a registry. The checklist is `docs/releasing.md`.
- **Docker Desktop:** there the host is Docker's own Linux VM, and the host mounts are that VM's. Vegapunk cannot read the Mac or Windows machine, and it was decided (2026-11-29) to say so on the Host screen (a note when the reported OS is `Docker Desktop`) and not to add a host agent, a native install or SSH for it.
- **Host tools:** `host_details` (the newest deeper readings, at most 24 of each kind) and `host_history(metric, range)` (first, lowest, average, highest and latest per instance) read the same payload functions as the Host screen. `build_tools(..., host_mounted=)` lets them say why they are empty when the host is not mounted. Names read from the host are data; the prompt says so.
- **Host screen:** `pages/Host.tsx` at `/hosts/:host` (the nav links to `/hosts/local`). It reads `/api/hosts/{key}`, `/detail`, `/metrics` and one `/series` per chart, shows at most four lines per chart (the busiest instances) with a table listing them all, and hides a section the host gives nothing for. `TimeSeriesChart` takes the units `%`, `bytes`, `bytes/s`, `°C` and `number`.
- **Settings page:** three tabs (AI provider, Checks, General; `?tab=`), all kept mounted, and one Save for the page (decided 2026-11-29). Each tab's section reports whether it has changes (`onDirty`) and exposes `save()` and `reset()` through a `SectionHandle` ref (`components/section.ts`); Save runs the changed ones, and on a failure opens the first tab that failed. Reset, to the left of Save at the right of the page, puts every changed tab back to what is saved and sends nothing. A changed tab is marked "edited". Actions that are not settings stay their own buttons: Test connection, Refresh, Remove key. `AiProviderForm` takes `embedded` for this and keeps its own Save in Setup.
- **Agent on/off:** `ai_settings.active` (migration 0014, default on) is the "Enabled" switch on the AI provider tab, saved with the page's Save; while it is off the fields and buttons under it are disabled, following the switch as it is flipped (decided 2026-11-29; it replaced the "Turn off AI" button, which deleted the provider's settings). Off keeps every setting and the key, and nothing is asked of the provider: `Operator.chat` raises `OperatorOff`, and the watch runner reports `skipped: "off"`, as with no provider. `PUT /api/settings/ai` takes `active` (left out, it stays as it is). `DELETE /api/settings/ai` still exists and still forgets everything, but no screen uses it.
- **Daily check time:** `check_settings.hour` and `minute` (0 or 30; migration 0013), in UTC. Settings offers the 48 half hours as they fall in the display time zone, in that zone's order, with the zone named once under the list.
- **Time zone:** every time on screen is shown in one zone (decided 2026-11-29): `display_settings.timezone` if set (Settings, `GET`/`PUT /api/settings/display`), else the host's (`hosts.timezone`, read by `HostFiles.timezone()`), else UTC. The server only checks the name's shape; the browser's `Intl` is what knows zones, and an unknown one falls back to UTC. `AppLayout` loads the setting and calls `format.ts` `setTimeZone` before any page renders, remounting the page when it changes; pages format times only through `format.ts` and name the zone with `zoneLabel()`, never a literal. Stored and API times stay UTC, and the agent still writes UTC.
- **Frontend styling:** design tokens in `frontend/src/styles/tokens.css` and component styles in `components.css`, both taken from the design system. Use the tokens; do not hard-code colors, spacing, or fonts. Frontend code is formatted with Prettier (`npm run format`); the two design-system stylesheets are left as copied. App-wide rules that are not the design system's go in `styles/base.css`: a disabled field (`.vp-input:disabled`, with its label and hint) is greyed to half opacity like a disabled button or switch, so every kind of field looks off the same way.
