# Known issues

Things we know are wrong, unverified, or deliberately limited. Each has a status so nothing is lost between milestones. Fix or close an item by editing this file in the same change.

## Release status (0.1.0)

What has been run, and what has not:

- **Verified on Docker Desktop for macOS:** Vegapunk was used during development with Gemma (`docker.io/ai/gemma4:latest`) through Docker Model Runner, and the [install guide](install.md)'s "Test connection" against it was run; install, backup, restore and upgrade were run from a local copy of the repository (cloning from GitHub and the folder mount were not); and the [socket proxy](socket-proxy.md) was run.
- **Not verified:** a Linux host, including the `DOCKER_GID` path (see 2); any hosted AI provider, and Ollama (see 6 and 8); the smoke test running in GitHub Actions; Windows.

## Open

### 1. Docker Desktop reports the Docker VM, not the machine

**Found:** 2026-11-26, running milestone 2 on macOS with Docker Desktop.

On Docker Desktop (Mac or Windows) containers run in a small Linux VM, so Vegapunk reports that VM:

| | Vegapunk showed | The Mac actually has |
|---|---|---|
| Host name | `docker-desktop` (kernel `linuxkit`) | the Mac's own name |
| Memory | 7.8 GiB (Docker Desktop's limit) | 16 GiB |
| Storage | 1007 GiB used 17 GiB (the VM's sparse disk image) | 460 GiB, 274 GiB used |
| Uptime | since the VM started | since the Mac booted |

CPU cores match only because Docker Desktop gives the VM every core. The **Storage figure is misleading** there: it is bigger than the real disk. Container data (names, states, CPU, memory per container) is real and matches `docker stats`.

On a Linux host the numbers are the machine's. That is the supported target, but it is **not yet verified on Linux** (see 2).

The [install guide](install.md#docker-desktop-shows-the-wrong-memory-storage-or-host-name) now says that Docker Desktop reports the VM and that Storage is not meaningful there. The Host screen says so too, in a note shown when the host's OS is `Docker Desktop` (decided 2026-11-29), and the host can be renamed there. The host mounts do not change this: they are the VM's `/proc`, `/sys` and `/`. Reading the Mac or Windows machine itself would need something running on it outside Docker (a host agent, a native install, or SSH); that was considered on 2026-11-29 and left out. Still open: the same note on the Overview.

### 2. Not verified on a real Linux host

Everything was run against Docker Desktop, where the Docker socket is open to every user. On Linux the socket belongs to the `docker` group, which is why compose uses `group_add: ${DOCKER_GID}`. That path, and the claim that a container's own `/proc` is host-wide, are untested on Linux.

### 3. The pages have not been looked at in a browser by the builder

Layout, charts at real widths and phone width are covered by tests only. The user has seen the Overview, but the drawer, charts on phones and keyboard use of the account menu and chart have not been checked by eye.

### 4. "Old values are hidden after 45 s" not observed live

Covered by unit tests. A live run did not wait long enough to see a stale container's values disappear.

### 5. Backend test warning

`httpx` is deprecated for Starlette's test client, which prints a warning in every backend test run. Switching to `httpx2` was attempted and blocked by the permission system.

### 6. The agent has been tried with one local model only

Milestone 3 was verified against a scripted fake OpenAI-compatible server over real HTTP, which exercises logpose's real code path. Since then it has been run with one local model, Gemma through Docker Model Runner. No hosted provider has been tried: how well other models use the tools, how long answers take, and how a given provider words its errors are unchecked.

### 7. Thresholds are not tunable (resolved)

Resolved: the watch rules' thresholds (restarts and their window, high CPU and memory and how long it lasts, storage used) are settings in `[rules]`, under "Problems" in Settings > Limits. Storage warns only at its threshold; the disk trend rule was removed on 2026-12-03.

### 8. Findings have been tried with one local model only

Findings were verified with a fake OpenAI-compatible server. Docker Model Runner with gemma4 accepts the strict JSON schema, but other real models and providers are unchecked.

### 9. Host findings from the daily check are dropped

A finding about the host has no container log lines to cite as evidence, so the daily check drops it.

### 10. Docker Desktop's storage figure can fire the filling-disk rule

On Docker Desktop the storage figure can read high (see known issue 1), which can raise a filling-storage finding that is not real.

### 11. Host fixes have not run a real command yet

Host fixes (2026-12-03) are tested with a fake shell and, for the shell itself, with `/bin/sh` on the build machine. In the review instance on Docker Desktop, only the check that Vegapunk can enter the host has run (`true`). No real host fix has run on Docker Desktop or on a Linux host.

## Deliberate limits (decided, not bugs)

- **Host fixes run as root with nothing but the prompt to guide them** (the owner's decision, 2026-12-03). Vegapunk is root on the host all the time; the admin account is root on the host; one approval covers every command the executor chooses; a command can read Vegapunk's own key, stop Vegapunk, or start a process that outlives the fix. See `docs/host-fixes.md`.

- **Sign-in pause is server-wide.** Anyone who can reach Vegapunk can pause sign-in for 15 minutes with five wrong tries. Follows the design; acceptable behind a firewall.
- **A recreated container starts a fresh history** (same name, new Docker id). Plan decision D5.
- **Storage on Overview is one filesystem:** the disk Docker keeps its data on, or `VEGAPUNK_DISK_PATH` (plan decision D2). Every real filesystem is captured separately for the Host screen, through the host mounts.
- **Host detail is as the mounts show it.** A filesystem mounted on the host after Vegapunk started appears after Vegapunk restarts. A filesystem this user may not enter is left out. A device mounted in several places is listed once, at its shortest mount point. Temperatures need sensors under `/sys/class/hwmon`; a virtual machine, including Docker Desktop's, has none. Checked on Docker Desktop for macOS only (2026-11-29), where it describes Docker's VM; not yet run on a Linux host.
- **Container CPU is a share of the whole host**, so it reads about a tenth of `docker stats` on a 10-core machine. Plan decision D1.
- **The list of repositories a GitHub token was given** is worked out, because GitHub has no call for it: a public repository is listed only if the token can list its collaborators. A repository you selected for the token but cannot push to (read-only access in an organisation) fails that test and is left out; add it with "Other…". A classic token lists everything its owner can see.
- **Times follow the Time zone setting** (Settings; by default the host's own zone, read from its `/etc/timezone` or `/etc/localtime` through the host mounts, else UTC). Under Docker Desktop the host is Docker's VM, whose zone is UTC, so choose yours. Times are stored and sent in UTC. **The agent's answers and findings' text still give times in UTC**, and say so. The daily check's time is stored in UTC, on the hour or the half hour, and the list in Settings shows it in the chosen zone; in a zone offset by 45 minutes the choices fall on the quarter hours.
- **Thinking and effort are measured, not known.** Providers don't say what a model supports and usually ignore a field they don't know, so Test connection tries each known field and keeps one only if the model's reasoning clearly changes. One sample per field: a model can occasionally measure differently on another day (Re-check runs it again). A provider that hides its reasoning and reports no reasoning tokens is judged from its output tokens. A provider that changes a model behind the same name can make a measurement stale; if it then refuses the field, the AI provider tab says so. The check takes about 3 minutes on a local model (measured: Gemma 4 through Docker Model Runner found the on/off switch and no effort control, 2026-12-02); Z.ai's GLM 5.3 Flash measured with the on/off switch (`thinking`; Off still leaves a token-sized thought) and effort levels.
- **Dark theme only.**
- **A stopped or failed answer leaves its question in History without an answer.** The next message sends two questions in a row, which providers accept.
- **No per-message times in the chat.** logpose messages carry no timestamps; History shows when each conversation last changed.
- **Redaction of secrets is best effort.** It catches common shapes of secret, not every possible one.
- **The API key's encryption key sits beside the database.** It protects a copied database, not someone who can read the whole data folder.
- **One answer at a time**, server-wide, with at most 30 model turns and 50 lookups each by default (Settings > Limits, Chat).
- **An answer keeps running after the browser leaves**, until it ends, hits its limits by default; see Settings > Limits or someone presses Stop, so a model you are billed for keeps working meanwhile. A sync log read already under way when Stop is pressed finishes in the background.
- **A reattached answer replays merged text.** A reader who joins late gets the text so far as one event; past 5,000 events, step events are no longer kept for late readers (live readers still get them).
- **Chat conversations keep the log lines the agent read** (redacted) in `conversations.db` until the conversation is deleted. After a year with no new message its messages are hidden (the conversation stays listed in History), not erased.
- **Long conversations rely on logpose's own context handling,** which summarises when a provider rejects an over-long request.
