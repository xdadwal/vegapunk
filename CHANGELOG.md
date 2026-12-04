# Changelog

All notable changes to Vegapunk are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

<!-- Credit contributors at the end of an entry: "... (thanks @username)". -->

### Changed

- **Prompts moved into Settings**, as a Prompts tab after Limits, with one folding section per job (as Limits) and saved with the page's Save. The old `/prompts` address leads there; the account menu no longer lists it.
- **Settings > Limits is shorter, and folds.** Each group is a section that starts folded and says how many of its settings differ from the default; a section opens to show an error. Durations no longer say "(seconds)": the hint says the box takes s, m, h or d. Settings passed to the agent library are tagged `logpose` and their hint names the argument.
- **Storage warns only at its threshold** (`rules.disk_high_percent`, 90% by default). The rule that warned when storage was filling at a rate, and its five `rules.disk_*` settings, are removed.
- **Fewer settings.** These keys are now fixed in the code and no longer read from `vegapunk.toml` (a file that still sets one keeps it, with a warning, and it has no effect): `checks.max_findings` (5), `checks.min_evidence_line` (12), `rules.coverage` (0.8), `rules.clean_exit_codes` (0, 130, 137, 143), `investigations.backoff` (30m), `investigations.clear_after` (30m), `investigations.review_quiet` (1d), `fixes.docker_stop_timeout` (30s), `fixes.host_command_timeout` (60s), `fixes.verify_window` (now 5m), `fixes.rollback_keep` (24h), `titles.max_tokens` (256), `titles.time_limit` (30s), `tools.max_containers` (50), `capture.raw_keep` (1d), `capture.restart_keep` (now 1d), `capture.investigation_keep` (7d), `github.per_tick` (10), `sign_in.max_failures` (5), `sign_in.lockout` (15m).
- **New defaults**, for an install that has not set them: a restart loop is 2 restarts in 5 minutes (was 3 in 15); up to 100 investigations a day (was 20); chat 30 steps, 50 lookups, 5 minutes; checks and investigations 30 steps, 50 lookups, 15 minutes; fixes 50 steps, 50 reads, 20 minutes, 90 s per tool call; 16,384 tokens per reply everywhere (was 4,096); tools return up to 16,000 characters and 500 log lines from 2 MB of output; capture every 30 seconds (was 15); findings and fixes kept 30 days (was 90), agent runs 7 days (was 14); GitHub releases checked every 12 hours (was 6).
- A running daily check, investigation or fix shows its steps as it takes them: the run starts open on Findings and Finding detail and refreshes every 2 seconds until it ends (events are now saved after each tool result and model turn, not only when a phase ends).
- The sidebar can be collapsed to icons (the arrow beside the wordmark); the browser remembers it. On the Agent page only the conversation scrolls, Send lines up with the message box, and folded thinking has an arrow.
- Containers, Findings and History are sortable tables (10 to a page, as are the agent runs on Findings and Finding detail; worst status or newest first; long titles are cut to fit the screen, with the full text on hover). History can be filtered by container, and a container that isn't running has Ask agent in its row. Container detail and Host show their open findings at the top, and the Host header says whether the host is being read. Setup shows its steps. The Agent page names the agent permission level and offers three starter questions in an empty conversation. Charts name their time zone, and a chart that can't load says the rest of the page still updates. A finding's evidence uses the log view. The sidebar shows the version. Settings > General can search the time zone list. A chat message's steps are no longer spaced like setup steps.
- The screens follow the design system more closely. A time that isn't today shows its date ("Nov 26, 3:12 PM UTC"). Container badges say Docker's word (Running, Unhealthy, Restarting, Paused, Exited, Dead), matching the Status filter. The side navigation is Overview, Agent, Host, Containers, Findings; Prompts moved to the account menu. Deleting a conversation asks in a dialog that names it. A search or filter with no match offers Reset. Apply, Stop and Remove the kept copy name their container. Host usage bars turn amber at 75% and red at 90%, like the overview's.
- **Vegapunk now runs as root, privileged, in the host's process list** (`user: "0"`, `privileged: true`, `pid: host` in `compose.yaml`), so host fixes can run. Anyone who can sign in as the admin can run root commands on the host through an approved fix. Remove `privileged` and `pid` to do without host fixes; see `docs/host-fixes.md` and `SECURITY.md`.

### Added

- **The agent now has a history.** Runs about a container are shown its other findings and fixes (one line each, no model text), a retry after a failed fix is shown that finding's earlier fixes, the failing step and the investigation's notes, and a proposal or fix is shown the finding's evidence. A new `container_history` tool gives more, `container_details` says how a container last stopped, and the daily check is told what you reviewed and which fixes failed in the last week. Everything is capped, redacted and marked as data.
- **Say why.** Rejecting a fix or marking a finding reviewed takes an optional one-line reason, which the agent reads in later runs about that container.
- **A proposed fix that repeats one that failed** (or was rolled back, not verified or rejected) says so. Approve is never blocked.
- Vegapunk's rollback copies are labelled, raise no signals and never become findings.
- **Model context (logpose)** in Settings > Limits: the model's context window (128,000 tokens), the most input in one request (64,000), when older turns are summarized (at 0.85 of that, down to 0.6) and how long an earlier tool result may be before it is sent as a pointer (1,000 characters), passed to the agent for chat, checks, investigations and fixes. A save is refused if "summarize to" is not below "summarize at", or if the window is not at least 2,048 tokens above the largest reply size.
- Setup script and agent setup. `sh scripts/setup.sh` (also `make up`) builds and starts Vegapunk, waits until it is healthy, and prints the address and the setup token; on Linux it saves `DOCKER_GID` in `.env`. `docs/agent-setup.md` is a runbook for coding agents asked to install Vegapunk, and the README has a prompt to paste into one. The README is shorter.
- Host fixes. A fix of kind `host` can now be approved: an executor agent runs shell commands as root on the host (on Docker Desktop, in Docker's Linux VM), one at a time, at most 15, each stopped with everything it started after 60 seconds (`fixes.host_command_timeout`) or on Stop. Each command is a step on the fix's card with its exit code and output, redacted. The fix is done if a command exited 0. Host fixes always ask, at every permission level, and Apply is disabled with the reason when Vegapunk can't enter the host. Host fixes proposed before this version are rejected; propose one again. See `docs/host-fixes.md`.
- Thinking and effort. Test connection now also checks whether the model's thinking can be changed: a few short requests (about 2,000 tokens at most) try the known request fields (`thinking`, as Z.ai's GLM takes it; `chat_template_kwargs.enable_thinking`, as local servers take it; `reasoning_effort`) and keep the one that measurably changes how the model reasons. The AI provider tab shows what it found, and offers Thinking (Model default, On, Off) and Effort (Model default, Low, Medium, High) only when the model responds to them. One setting for every run; conversation titles always run without thinking. Chat shows the model's thinking, folded above each answer ("Thought for 42 s"), and Agent runs show the setting each run used and its thinking tokens. A model the check couldn't change, or never checked, keeps its default.
- Fix actions and the agent permission level. A container fix can now also update its container: Vegapunk pulls the newest image of the container's own tag and recreates it with the same settings, keeping the old container stopped so you can roll back from the fix (Roll back, Discard rollback). A failed update puts the original back. A new `docker` fix frees Docker's disk space (dangling images or the build cache). After a fix ends, Vegapunk watches the rule that raised its finding: if it stays clear for 10 minutes (`fixes.verify_window`) the fix is Verified, if it comes back it is Not verified, and fixes from the daily check say "Check it yourself". A kept copy is removed 24 hours (`fixes.rollback_keep`) after the fix is verified. Settings > Checks has the Agent permission level: Observe only (fixes can't be approved), Ask first (the default) and Auto-fix (a fix that only starts or restarts runs without asking, and its tool refuses anything else; stopping, updating and cleaning up always ask). A fix says who approved it.
- Agent run records. Every check, investigation, fix proposal and fix keeps its tool calls, notes and answer (redacted, kept 14 days by default), and every run, chat included, keeps its token use. Finding detail shows its runs, Findings shows the daily checks, chat shows a conversation's token total, and the AI provider tab shows usage and takes optional prices per million tokens for a cost estimate.
- `python -m vegapunk eval` replays five known problems against your AI provider and scores what the agent says. See `docs/evals.md`.
- Settings file and Limits tab. Every tunable limit (agent steps, lookups and time limits, investigation cooldowns and caps, rule thresholds, how long data is kept, GitHub refresh, sign-in lockout) is an option in `vegapunk.toml` in the data folder, edited under Settings > Limits or by hand, and picked up within about 2 seconds without a restart. A broken file keeps the last good values and shows its error. `VEGAPUNK_CAPTURE_INTERVAL` still overrides the capture interval.
- Prompts page. Every prompt the agent is given (chat, check, investigation, fix proposal, fix execution, titles, and a shared "About this host") can be edited, reset to its default and previewed with example data. Prompts are kept in the database; the code's limits (approval, evidence checking, redaction) do not depend on them.
- Rules for a container that stopped with an error (exit code other than 0, 130, 137 or 143) and for a container whose health check reports unhealthy.
- Fixes. A finding can carry a fix: a short summary and a prompt for an executor agent. Finding detail shows it (the prompt under "What the agent will be told", editable before you approve), with Approve, Reject and Stop, and "Propose a fix" when there is none. After you approve a container fix, the executor starts, stops or restarts that container (at most 15 actions, 20 reads and 10 minutes) and each action is shown as a step. Host and repository fixes can be proposed but not approved yet. Fixes need Docker `POST`, so they fail behind the socket proxy. Chat and investigations stay read-only. See SECURITY.md.
- With a GitHub token saved, Settings lists the repositories it can read to pick from, with a Refresh button and "Other…" for any public repository. A token GitHub rejects is not saved.
- The agent can read a container's linked GitHub repository: release notes, open issues, folders, files and (with a token) a code search, in chat and in investigations. It can reach only repositories you linked.
- GitHub repositories. Link repositories in Settings (public ones need no token); each container is matched to one by its image or name, and you can choose another or none on the container's page. The container shows the repository's latest release beside the running tag and says when a newer one exists. Vegapunk only reads from GitHub and never updates a container.
- Capture of more about the host: load, each CPU core, swap, every real filesystem, disk and network rates, and temperatures where the host has sensors. `compose.yaml` now mounts the host's `/proc`, `/sys` and `/` read-only for this; see SECURITY.md, and remove the mounts to do without.
- The agent can read the host's load, cores, swap, filesystems, disk and network rates and temperatures, and their history. The background watch raises a finding when a real filesystem is 90% full or more.
- The host can be given a name of your own ("Rename" on the Host screen), shown instead of the name it reports. Under Docker Desktop that reported name is always `docker-desktop`.
- The Host screen has "Ask agent about this host". It starts one conversation about the host, which later visits continue.
- The Host screen says when the host is Docker Desktop's virtual machine and not your computer.
- A Time zone setting. Every time on screen is shown in it; by default it is the host's own time zone. The agent's answers still give times in UTC.
- A Host screen: the host's facts, load, each CPU core, swap, a table of filesystems with how full each is, disk and network rates and temperatures, with charts over the usual ranges.
- Container detail has "Ask agent about this container". It starts one conversation per container, which the agent is told is about that container, and later visits continue it.

### Changed

- The interface follows the Vegapunk design system: fixes use an approval card with their steps in a log, stopping a fix asks first, results show as notifications, thresholds in Settings → Limits are sliders, pages show placeholders while they load, lists have a filter bar with Reset, and wording follows the brand book (for example Try again, Remove API key, and the Prompts tabs This host and Fix proposals).
- The host instructions moved from Settings > AI provider to the Prompts page as "About this host"; an existing value is copied over on upgrade.
- A single tool call in a fix may now take 80 seconds by default (`fixes.tool_time_limit`), raised if needed to cover the Docker stop timeout.
- A finding appears as soon as a rule fires, even with no AI provider. The agent fills in its diagnosis afterwards, or the finding says why it couldn't (off, found no cause, or failed). Finding list and detail show this.
- Reading a container's logs is capped at 1 MB of the newest output.
- Creating the admin account now needs a setup token, which Vegapunk prints when it starts without an account (`docker logs vegapunk`). Before, whoever reached a new install first could create it.
- The background watch is now called Investigation on screen. Switches and fields in Settings say what they do, and what they cost, in a line under each.
- "Turn off AI" in Settings is now an "Enabled" switch. Switching it off pauses chat, the daily check and the background watch but keeps the provider's settings and key; before, turning AI off deleted them.
- Settings is split into tabs (AI provider, Checks, General) with one Save button for the whole page, and a Reset button that discards unsaved changes. A tab with unsaved changes is marked "edited".
- The daily check can start on any half hour, chosen from a list shown in your time zone.
- A new conversation's title is written by the AI provider after its first answer, instead of being the question cut short. This is one extra short request per new conversation.
- Settings shows the saved API key masked in its field, with the first three and last four characters visible for keys of 20 characters or more.
- The model list from "Test connection" is kept, so the Model dropdown stays after a reload. "Refresh" fetches it again, and "Other…" takes a model the server does not list.

### Fixed

- The daily check and investigations now read logs and metrics before reporting; with some providers they had been answering without looking.
- `httpx`, which the GitHub client uses, is now declared as a dependency; it was only installed because another package needs it.
- `SECURITY.md` said the agent has no tool that reaches the network and named six tools. It now describes the repository tools' requests to GitHub and all thirteen tools.

## [0.1.0] - 2026-11-27

First version. Vegapunk watches one Docker host and reports problems; it changes nothing on the host.

### Added

- Setup of the admin account and the AI provider, sign-in, and a Profile page. A `reset-password` command sets a new password from the host, and `python -m vegapunk version` prints the version.
- Capture of container status, restart counts and uptime, CPU and memory per container and for the host, and storage used, with history kept for trends.
- Overview, Containers and Container detail screens.
- Agent chat with a History page. The AI provider can be any OpenAI-compatible endpoint, set in Settings with your own API key.
- Findings: a daily check and a background watch, with rules for restart loops, out-of-memory kills, sustained high CPU or memory, and filling storage. Each finding carries a diagnosis and verified evidence.
- A Findings page and a Finding page, and chat linked to a finding.
- Answers that keep running when you leave the page, with a Stop button.
- A switch for the background watch, and Settings → Checks.
