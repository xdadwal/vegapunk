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

The [install guide](install.md#docker-desktop-shows-the-wrong-memory-storage-or-host-name) now says that Docker Desktop reports the VM and that Storage is not meaningful there. The host can be renamed on the Host screen (its note about the VM, added 2026-11-29, was dropped on 2026-12-06 as not needed). The host mounts do not change this: they are the VM's `/proc`, `/sys` and `/`. Reading the Mac or Windows machine itself would need something running on it outside Docker (a host agent, a native install, or SSH); that was considered on 2026-11-29 and left out.

### 2. Not verified on a real Linux host

Everything was run against Docker Desktop, where the Docker socket is open to every user. On Linux the socket belongs to the `docker` group, which is why compose uses `group_add: ${DOCKER_GID}`. That path, and the claim that a container's own `/proc` is host-wide, are untested on Linux.

### 3. The pages have not been looked at in a browser by the builder

Layout, charts at real widths and phone width are covered by tests only. The user has seen the Overview, but the drawer, charts on phones and keyboard use of the account menu and chart have not been checked by eye.

### 4. "Old values are hidden after three missed captures" not observed live

A container's values are hidden once its newest reading is older than three capture intervals (90 seconds at the default 30). Covered by unit tests. A live run did not wait long enough to see a stale container's values disappear.

### 5. Backend test warning

`httpx` is deprecated for Starlette's test client, which prints a warning in every backend test run. Switching to `httpx2` was attempted and blocked by the permission system.

### 6. The agent has been tried with one local model only

Milestone 3 was verified against a scripted fake OpenAI-compatible server over real HTTP, which exercises logpose's real code path. Since then it has been run with one local model, Gemma through Docker Model Runner, and one hosted provider, Z.ai's GLM 5.3 Flash, which the maintainer's own instance uses for chat, checks, investigations and fixes. Other providers and models haven't been tried: how well they use the tools, how long answers take, and how they word their errors are unchecked.

### 7. Thresholds are not tunable (resolved)

Resolved: the watch rules' thresholds (restarts and their window, high CPU and memory and how long it lasts, storage used) are settings in `[rules]`, under Problems in Settings > Limits. Storage warns only at its threshold; the disk trend rule was removed on 2026-12-03.

### 8. Findings have been tried with one local model only

Findings were verified with a fake OpenAI-compatible server. Docker Model Runner with gemma4 accepts the strict JSON schema, but other real models and providers are unchecked.

### 9. Host findings from the daily check are dropped

A finding about the host has no container log lines to cite as evidence, so the daily check drops it.

### 10. Docker Desktop's storage figure can fire the filling-disk rule

On Docker Desktop the storage figure can read high (see known issue 1), which can raise a filling-storage finding that is not real.

### 11. Host commands have not run a real command yet

Host commands (redesigned 2026-12-04: the owner's user, a helper container, root by approval) are tested with a fake Docker client and a fake shell, and the helper's entry point with a faked operating system and fixture `/etc/passwd` and `/etc/group` files. No real helper container has run on Docker Desktop or on a Linux host, and no real host fix has. The setup script's hand-over of the data volume (`chown` from a throwaway container) is tested with a fake Docker too.

### 12. A process that leaves the helper's own cgroup is not stopped

Stop, the time limit and shutdown kill the helper container, which ends everything inside it. A process that moves itself out on purpose (a `systemd-run` unit, a daemon started through the host's init) keeps running after the fix. As before, `setsid` or `nohup` alone stay inside the helper and are stopped.

### 13. The line "Host commands run as ..." is empty until the first check

Settings > Checks shows the user host commands run as, and the agent is told what the host has, only after the first tool probe has run (a few seconds after start). Until then the line is blank, not an error. The probe's 10 second availability check (5 s until 2026-12-05) may still be too short on a very slow host, and then says the helper didn't answer.

### 14. Details of host commands that are known and not fixed

- **A root request left pending when a run fails is skipped,** not kept for you: a failed, timed-out or step-limited run skips its requests, so root commands it asked for before failing are lost.
- **A missing or unenterable Compose folder falls back to your home folder silently,** while the agent was told the folder's name.
- **The Fix panel's polling reads one container from Docker per read** to find a request's folder, only while the fix waits with a pending or running request (fixed 2026-12-04: it used to list every container whenever a fix had ever had requests).
- **A stop that lands between two steps of a root command's start can be lost,** and a Stop at the instant a fix starts can answer "not running". The next command is stopped normally.

### 15. A helper can outlive a Vegapunk that crashed mid-command

The helper is killed and removed by the Vegapunk that started it, on its time limit, Stop or shutdown. If Vegapunk itself crashes (or its container is killed) while a command runs, nothing is left to enforce the time limit: the helper, and a root command in it, keeps running until it ends on its own or Vegapunk starts again, whose startup sweep removes it. A deadline inside the helper would close this; it was deferred (2026-12-04).

### 16. Rootless Docker isn't detected up front

With rootless Docker as the daemon the helper can't enter the real host. Vegapunk doesn't check for this before offering host fixes: the tool probe's note ("Rootless Docker.") tells the agent, and a command fails with the helper's error. Decided 2026-12-04 not to add a `docker info` check for now.

### 17. Trace export: follow-ups from the review (2026-12-16)

Known, not fixed in the first version of trace export (`docs/tracing.md`):

- **Ten refused traces in a row stall a database.** logpose stops a send after 10 traces the platform refuses with none accepted, and Vegapunk doesn't ask it to drop them, so nothing newer in that database is sent until they age out (`capture.run_keep`). The tab shows the error. Large traces refused by size are the likely cause; turning **Include prompts and answers** off makes them smaller.
- **The platform's error text reaches `docker logs` and MCP.** logpose logs the response body of a failed send at warning level, unscrubbed; Vegapunk's own copy, on the tab and in MCP's `get_settings`, is scrubbed and redacted but is still the platform's text. A logging filter on `logpose.trace` and a status-only MCP answer would close it.
- **Only the AI key is scrubbed by value from trace content.** The GitHub token and the trace secrets rely on redaction's shapes if they turn up in a log line or a command's output, as for the text sent to the AI provider.
- **A new address gets the traces still kept, as they were recorded.** Said in `docs/tracing.md` and the content hint, not at the Destination, Region or Traces URL fields, and Save doesn't ask.
- **`vegapunk.run_id` can repeat.** Run ids start again from 1 once every run record has been pruned, so the id is unique only among the runs Vegapunk still keeps.
- **A data directory from the branch before its review fixes.** One that applied the earlier migration 0038 lacks `secret_for` and `headers_for`, and the tab, MCP and the sender fail on it. Released installs are unaffected; reset such a data directory.

## Deliberate limits (decided, not bugs)

- **Host commands as your user are limited only by the prompt, your approval of the fix, the limits and Stop** (the owner's decision, 2026-12-03; revised 2026-12-04). Every command passes a decision point that allows everything for now. Root commands are approved by you one at a time. Being in the `docker` group is already root-equivalent, so a compromised Vegapunk could still start a privileged container; the helper design is a boundary against the agent and an accidental `sudo`. See `docs/host-fixes.md`.

- **Sign-in pause is server-wide.** Anyone who can reach Vegapunk can pause sign-in for 15 minutes with five wrong tries. Follows the design; acceptable behind a firewall.
- **A recreated container starts a fresh history** (same name, new Docker id). Plan decision D5.
- **Storage on Overview is one filesystem:** the disk Docker keeps its data on, or `VEGAPUNK_DISK_PATH` (plan decision D2). Every real filesystem is captured separately for the Host screen, through the host mounts.
- **Host detail is as the mounts show it.** A filesystem mounted on the host after Vegapunk started appears after Vegapunk restarts. A filesystem this user may not enter is left out. A device mounted in several places is listed once, at its shortest mount point. Temperatures need sensors under `/sys/class/hwmon`; a virtual machine, including Docker Desktop's, has none. Checked on Docker Desktop for macOS only (2026-11-29), where it describes Docker's VM; not yet run on a Linux host.
- **Container CPU is a share of the whole host**, so it reads about a tenth of `docker stats` on a 10-core machine. Plan decision D1.
- **The list of repositories a GitHub token was given** is worked out, because GitHub has no call for it: a public repository is listed only if the token can list its collaborators. A repository you selected for the token but cannot push to (read-only access in an organisation) fails that test and is left out; add it with "Other…". A classic token lists everything its owner can see.
- **Every time is UTC.** Screens, the agent's answers and host commands all use UTC, and there is no setting to show another zone. Text inside a container's log lines is that app's own and may be in another zone; the time Docker puts at the start of each line is UTC. The daily check runs on the hour or the half hour, UTC.
- **Thinking and effort are measured, not known.** Providers don't say what a model supports and usually ignore a field they don't know, so Test connection tries each known field and keeps one only if the model's reasoning clearly changes. One sample per field: a model can occasionally measure differently on another day (Re-check runs it again). A provider that hides its reasoning and reports no reasoning tokens is judged from its output tokens. A provider that changes a model behind the same name can make a measurement stale; if it then refuses the field, the AI provider tab says so. The check takes about 3 minutes on a local model (measured: Gemma 4 through Docker Model Runner found the on/off switch and no effort control, 2026-12-02); Z.ai's GLM 5.3 Flash measured with the on/off switch (`thinking`; Off still leaves a token-sized thought) and effort levels.
- **Dark theme only.** The design system has a light theme, but the app doesn't offer it.
- **A stopped or failed answer leaves its question in History without an answer.** The next message sends two questions in a row, which providers accept.
- **No per-message times in the chat.** logpose messages carry no timestamps; History shows when each chat last changed.
- **Redaction of secrets is best effort.** It catches common shapes of secret, not every possible one.
- **The API key's encryption key sits beside the database.** It protects a copied database, not someone who can read the whole data folder.
- **One answer at a time**, server-wide, with at most 30 model turns and 50 lookups each by default (Settings > Limits, Chat).
- **An answer keeps running after the browser leaves**, until it ends, hits its limits (Settings > Limits, Chat) or someone presses Stop, so a model you are billed for keeps working meanwhile. A sync log read already under way when Stop is pressed finishes in the background.
- **A reattached answer replays merged text.** A reader who joins late gets the text so far as one event; past 5,000 events, step events are no longer kept for late readers (live readers still get them).
- **Chats keep the log lines the agent read** (redacted) in `conversations.db` until the chat is deleted. After a year with no new message its messages are hidden (the chat stays listed in History), not erased.
- **Long chats are summarised.** Once a chat's input reaches 85% of the context budget (64,000 tokens by default), logpose summarises older turns down to 60%; earlier long tool results are sent as pointers the agent can follow (it is told a pointer is unread until it recalls it; a model can still ignore that). Checks, investigations, proposals and fixes never get pointers. Set Settings > Limits, Model context, to your model's real window. A summary can drop a detail the agent read earlier.
