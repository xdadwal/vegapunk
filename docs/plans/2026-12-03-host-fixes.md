# Fixes, phase 2: host fixes — plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development. Steps use checkbox (`- [ ]`) syntax.

**Goal:** A `host` fix can be approved. The executor then runs shell commands as root on the host (on Docker Desktop: in Docker's Linux VM), each recorded as a step.

**Owner request (2026-12-02/03):** "let's continue with our plan". This is phase 2 of `docs/plans/2026-12-01-fixes-design.md`. On 2026-12-03 the owner settled that design's four deferred questions by keeping the original design:
- **Vegapunk itself runs as root** (not a separate root helper).
- **On by default** in `compose.yaml` (not an opt-in override file).
- **Approve the prompt once**, as for container fixes (not command by command, and no fixed list of commands).
- **No password again** before a host fix.

These stay listed as known risks in the design document's "Known disagreements", marked "decided 2026-12-03: kept".

## What exists (checked 2026-12-03)

- Fix kinds `container`, `docker`, `host` and `repository` are stored. The investigator already proposes `host` fixes (for host findings it may only propose `host` or `docker`). Approval refuses them with `HOST_LATER` (`api/fixes.py:86`).
- The executor (`fixes/execute.py`) runs one approved fix at a time. It gets the read tools plus the action tools from `tools.tool_names(kind)`, under one split gate (actions and reads counted separately) and one action lock. Each action is a `fix_steps` row. A fix is `done` only if an action succeeded, otherwise `failed` with "No action was carried out."
- The image runs as uid 10001 and has `/usr/bin/nsenter` (util-linux). `compose.yaml` mounts the Docker socket and `/proc`, `/sys` and `/` read-only under `/host`.
- The permission levels already make host fixes ask at every level. Observe only refuses approval.

## Decisions (author's calls; change any)

- **Root and namespaces.** `compose.yaml` gains `privileged: true`, `pid: host` and `user: "0"` on the `vegapunk` service, with a comment that this makes Vegapunk root on the host and why. The image is unchanged (still `USER vegapunk`), so `docker run` without the compose file stays unprivileged. The read-only `/host` mounts stay for the Host screen.
- **`host/shell.py` (`HostShell`)** is the one place that runs a host command. AGENTS.md is updated: `host/actions.py` changes containers, `host/shell.py` runs host commands, and `host/docker.py` stays read-only.
  - `run(command, timeout) -> ShellResult(exit_code, output, timed_out)` runs `nsenter --target 1 --mount --uts --ipc --net --pid -- /bin/sh -c <command>` with `subprocess` (an argument list, never `shell=True` on Vegapunk's side).
  - The command gets an environment of only `PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin` and `HOME=/root`, so none of Vegapunk's environment reaches it. It runs in its own process group, with stdin closed and stderr merged into stdout.
  - Output is read to at most 64 KiB (the newest part is kept, as for logs).
  - On timeout, or when the fix is stopped, the whole process group is killed (SIGKILL) and the result says so.
  - `available() -> str | None` is checked once at startup and again before approving or running while it is unknown. It runs `nsenter --target 1 --mount -- /bin/true` with a 5 s limit. It returns None when that works, else the reason a host fix can't run. The reasons:
    - not root: "Vegapunk isn't running as root.";
    - nsenter refused: "Vegapunk can't enter the host's namespaces: it needs `privileged: true` and `pid: host`.".

    Each reason is followed by "See docs/host-fixes.md."
  - `create_app(make_shell=)` injects it for tests.
- **Tool `host_command(command)`** is the action tool of a `host` fix (`tools.tool_names("host") == ("host_command",)`). Its checks are basic: 1 to 4,000 characters, no NUL, printable apart from newlines and tabs. Its result is "Exit code N." followed by the output (redacted and cut like a log), and "Stopped after 60 seconds." on a timeout. Like the other action tools, it is refused with the existing `BUSY` result while another action holds the executor's lock (`guarded`, `tools.py`); it never waits.
- **Limits** (`[fixes]` in the settings file): the existing 15 actions, 20 reads and 10 minutes, plus a new `fixes.host_command_timeout` (default 60 s, 5 s to 10 min). `fixes.tool_time_limit` is raised to at least the command timeout + 10 s, as it already is for the Docker stop timeout.
- **Done or failed:** a `host` fix is `done` if at least one `host_command` exited 0, else `failed` with "No action was carried out." (the rule container fixes already use). Its report is the agent's final text.
- **Steps:** each command is a `fix_steps` row with the tool `host_command`, the command as input, and output "Exit code N." plus the redacted, cut output. `ok` is true when the exit code is 0.
- **Approval** (`api/fixes.py`):
  - `host` drops `HOST_LATER`. Approval is refused with the `available()` reason while host commands can't run, and with `OBSERVE_ONLY` at that level.
  - Auto-fix never approves a host fix (unchanged).
  - The fix's target is "Host" (`fixes.store.HOST_TARGET`, beside `DOCKER_TARGET`), and its `target_id` is NULL.
  - The approval reason line says "Host fixes run commands as root on the host. They always ask, at every agent permission level."
- **Vegapunk's own container:** a host command can stop Vegapunk itself (`docker stop vegapunk`, `kill`) and nothing prevents it. The fix prompt tells the executor never to stop or restart Vegapunk or Docker. If Vegapunk dies mid-fix, the fix is found `running` at startup and marked failed, "interrupted", as today. This is documented, not enforced.
- **Prompts:** the default `fix` prompt gains a section for host fixes. It covers:
  - using `host_command`;
  - checking before changing (read with `df`, `du`, `ls`, `systemctl status`, `journalctl -n`);
  - preferring the smallest change that fixes the finding;
  - never touching Vegapunk, Docker's own data folder or the files under `/data`;
  - no interactive commands (`-y`, no pagers);
  - each command runs on its own (no shell state carries over), so `cd` must be repeated or absolute paths used;
  - ending with what was run and whether it worked.

  The golden prompt tests are updated. The `propose` prompt already describes `host` fixes. Its wording changes from "runs commands on the host" to "runs shell commands as root on the host, one at a time".
- **Verification:** unchanged. A host fix on a rule finding (storage filling up, high load) is verified by its rule like any fix, and one from the daily check is "Check it yourself". There is no rollback for host fixes, and the panel says so.
- **Screen** (`FixPanel.tsx`):
  - Target "Host".
  - The approve hint: "Runs shell commands as root on `<host name>` (on Docker Desktop, in Docker's Linux VM), one at a time, at most 15, each up to 60 seconds."
  - Each step shows its command in mono and its exit code. A non-zero exit shows as failed, with a word, not colour alone.
  - When the host can't run commands, Approve is disabled with the reason and a link to `docs/host-fixes.md`.
- **Docs:**
  - A new `docs/host-fixes.md` covers what it does, what root means here, Docker Desktop vs Linux, how to turn it off (remove the three compose lines; host fixes then can't be approved and say why), and the risks the owner accepted.
  - `SECURITY.md`: Vegapunk now runs as root with the host's PID namespace by default, so anyone who signs in as the admin can run root commands on the host through an approved fix.
  - `AGENTS.md`: scope, architecture (`host/shell.py`), the Fixes convention, and "Planned for later", which keeps only repository fixes.
  - `CHANGELOG.md` and `docs/known-issues.md`.
  - The fixes design document's disagreements are marked as decided.
- **Socket proxy override:** unchanged. It never allowed fixes. Host commands don't use the Docker socket, so they would work behind it, but `docs/socket-proxy.md` says host fixes still make Vegapunk root.
- **Tests never run a real host command.** `HostShell` is tested with the prefix swapped for nothing, running `/bin/sh -c` in a temporary folder: exit codes, output cap, timeout kill of a process group (`sleep` in a child), stop, environment, NUL refused. Everything else uses a fake shell.

## Changes after review (2026-12-03)

An independent review of this plan found the following. Each is now part of the plan and overrides anything above.

1. **Stop and timeouts really kill the command.** Tools run on worker threads, and cancelling the executor's task doesn't stop a `subprocess` there.
   - `HostShell.run` starts the process with `start_new_session=True`, and keeps a handle to it while it runs. `HostShell.kill()` sends `os.killpg(pgid, SIGKILL)`.
   - `Executor.stop`, `Executor.shutdown` and the tool's own timeout call `kill()`.
   - nsenter is given `--cgroup` too, so the command runs in the host's cgroup and isn't killed when Vegapunk's container stops. Stop and the timeout are still the only ways Vegapunk ends it.
   - Documented: a command that calls `setsid` or double-forks escapes the process group and keeps running (for example `nohup … &`). Vegapunk can't stop it.
2. **Reading output can't hang.**
   - A reader thread copies stdout into a 64 KiB ring buffer (newest kept), and the caller waits with `proc.wait(timeout)`.
   - On exit or timeout, the group is killed, then the reader is joined for at most 2 s. So a background child that holds stdout open can't hang the tool.
3. **Step results carry `ok`.** `host_command` returns an `Outcome`-like result (text and `ok` = exit code 0). The executor stores that `ok` instead of the current fixed `ok=True`, and `succeeded()` counts it. Host wording replaces "container" in `NOTHING_CHANGED`, `NOT_SUPPORTED` and the done/failed sentences for a host fix.
4. **Commands are redacted too.**
   - A step's input (the command) passes through `redact` before it is stored, for every action tool.
   - A command's output passes through `scrub_secret` with the decrypted API key, as well as `redact`.
   - The `fix` prompt says never to read Vegapunk's data folder (`secret.key`, `vegapunk.db`). This is documented as unenforced: root can read it.
5. **Data folder ownership.**
   - At startup, when running as root, Vegapunk `chown`s the data folder and everything in it to uid 10001, and keeps creating its files as 10001: the database's `-wal` and `-shm`, `secret.key`, evals output. Removing `user: "0"` later still works.
   - `docs/host-fixes.md` says how to turn host fixes off: remove `privileged` and `pid` (keeping `user` is harmless).
6. **Smoke test.** See Task 5: the override resets the three keys.
7. **Host fixes proposed before this version.** They were proposed while they couldn't run, their target is the finding's subject, and their prompt was never written for root. So migration 0024 rejects every `proposed` host fix with "Proposed before host fixes could run. Propose a fix again." New host fixes get `target_name` `HOST_TARGET` ("Host") and no `target_id`.

   Any finding may get a host fix (a missing config file on the host is a container finding with a host fix; the evals expect one). Every host fix asks for approval, and its target says "Host". Decided while building, reversing the first draft of this item.
8. **Underspecified points, settled:**
   - **No "not Linux" reason:** inside a container it is always Linux.
   - **`available()` never runs on a request.** It is probed at startup in a thread, cached, and probed again (in a thread, at most once a minute) only from approve or run while the cache says unavailable. `fix_payload` reads the cache.
   - **Docker Desktop:** `nsenter -t 1` lands in Docker's LinuxKit VM: busybox tools, no `systemctl` or `apt`, and much of `/` is lost when Docker Desktop restarts. The `fix` prompt is told whether the host is Docker Desktop (from the host facts it already has) and says this, and so does the approve hint.
   - **Output caps:** the command's output is kept to its newest 64 KiB, as read. The model and the stored step see what the action tools already keep: `MAX_OUTPUT`, 2,000 characters, from the end.
   - **`approval_reason`** gets a host branch with the host line above.

## Global Constraints

- Only `host/shell.py` runs host commands, and only for an approved `host` fix's executor. Chat, checks and investigations stay read-only, and their tools are unchanged (pinned tests).
- Every command and its output passes through `redact` before it is stored or sent to the model. The API key and environment values never reach a command.
- No new dependency. Migration 0024 rejects host fixes proposed before this version.
- `make check` passes after every task. Commit trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; commit only when the owner asks.
- Development and testing never run commands on the owner's host. The real check is one `available()` probe in the review instance, plus one harmless approved fix (`df -h /`) only if the owner asks for it.

## Tasks

### Task 1: `HostShell`
- [ ] `host/shell.py`: `ShellResult`, `HostShell.run`, `available`, the minimal environment, process-group kill, and the output cap.
- [ ] Tests with the prefix removed: success, non-zero exit, output over 64 KiB keeps the end, timeout kills children, cancellation kills, environment holds only PATH and HOME, NUL refused, and each `available` reason.

### Task 2: Tool, executor and limits
- [ ] `fixes/tools.py`: `host_command`, `tool_names("host")`, results and step recording; `fixes.host_command_timeout` in the options schema, with the `tool_time_limit` floor.
- [ ] `fixes/execute.py`: builds the host tools for a `host` fix; done/failed rule; Stop kills a running command.
- [ ] `app.py`: `make_shell`, the startup probe.
- [ ] Tests: a host fix runs commands through a fake shell and records steps; exit 0 → done, only failures → failed; limits (15 actions, timeout); the tool is absent for every other kind and for chat and investigations; redaction of output.

### Task 3: Approval and API
- [ ] `api/fixes.py`: host approval, the unavailable reason, the target, the approval reason line; `fix_payload` says whether host commands can run.
- [ ] Tests: approve works when available; refused with the reason when not; observe only; auto-fix never approves it.

### Task 4: Prompts
- [ ] Default `fix` and `propose` prompt changes, and golden tests.

### Task 5: Compose, screen and docs
- [ ] `compose.yaml` (privileged, pid host, user 0, comment). CI's compose check passes. `scripts/smoke.override.yaml` resets `privileged`, `pid` and `user` with `!reset`, so the throwaway run stays unprivileged and host fixes say they can't run there. The smoke test still passes. CI's `docker compose config -q` accepts the new keys.
- [ ] `FixPanel.tsx`: target, hint, steps with command and exit code, disabled Approve with reason. Vitest tests.
- [ ] Docs as listed under Decisions.
- [ ] Rebuild the review instance and confirm `available()` is None there (one `nsenter … /bin/true`). Run no other command unless the owner asks.

## Review Focus

1. Can any path other than an approved `host` fix's executor reach `HostShell.run`?
2. Does a timeout or Stop always kill the command's whole process group, so nothing keeps running as root?
3. Does anything from Vegapunk's environment, or the API key, reach a command or its recorded output?
4. Is the 4-point risk the owner accepted stated plainly in SECURITY.md and `docs/host-fixes.md`?

## As built (2026-12-03)

- All five tasks are built on branch `host-fixes`, stacked on `thinking-effort` (PR #43). `make check` passes: 1,952 backend tests at 97.6% coverage, and 676 frontend tests.
- Changed while building:
  - Any finding may get a host fix (see item 7 above).
  - A fix's payload also carries `command_limit_seconds` and `max_actions` for the approve hint.
  - The probe runs `true` through the host's `/bin/sh`, not `/bin/true`, so it works where `true` lives elsewhere.
- Review instance (Docker Desktop):
  - It was rebuilt with the new `compose.yaml`: user 0, privileged, `pid: host`, and healthy.
  - `HostShell().available()` returned None, so Vegapunk can enter Docker's VM.
  - Data files stayed owned by uid 10001.
  - The schema is at 24, and the two host fixes proposed earlier were rejected by the migration.
  - No other host command was run.
