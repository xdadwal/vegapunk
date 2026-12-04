# Host commands as the owner's user: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Vegapunk and every host command run as the owner's user; a short-lived helper container enters the host for each command; root commands run only when the admin approves each one in the Fix panel; every command passes one decision point; host fixes get history, the permission-level line, the host's tools and the Compose folder.

**Architecture:** `host/shell.py` stops calling `nsenter` itself and instead asks Docker to start a helper container from Vegapunk's own image, which runs `python -m vegapunk.host.enter` (setns into PID 1, chroot, switch user, no new privileges, exec `sh -l -c`). Requests for approval live in a new `command_requests` table; a fix with pending requests ends as the new live status `waiting` and settles when the last one is decided. `fixes/decide.py` is the one check before any command runs.

**Tech Stack:** Python 3.12 (FastAPI, SQLite, the `docker` SDK already in use, `os.setns`, `ctypes` for `prctl`), React/TypeScript (Vitest, Testing Library), POSIX sh for `setup.sh`.

**Spec:** `docs/plans/2026-12-04-host-commands-as-user.md`

## Global Constraints

- No new dependency, language or third-party image; the helper uses Vegapunk's own image, found through `ContainerActions.own_id`.
- `host/docker.py` stays read-only (its pinned-methods test is unchanged). Only `host/shell.py` creates helper containers; its public methods stay pinned by `tests/test_host_shell.py`.
- Tests never run a real host command and never start a real helper container: a fake Docker client for `shell.py`, `os.setns`/`os.setuid`/`prctl` faked for `enter.py`.
- No root command ever runs without an admin's approval of that exact command, at any permission level; Observe only refuses it like approval.
- Times: user commands 60 s (`HOST_COMMAND_TIMEOUT`); root commands 60, 120, 300 or 600 s, chosen at approval (`ROOT_TIMEOUTS`). Pending requests are skipped after 24 h (`REQUEST_KEEP`). No limit on requests per fix.
- Helper container name `vegapunk-host-command-<12 hex>`, labels `vegapunk.role=host-command`, `vegapunk.fix=<id>`; `is_helper(name)` beside `is_rollback_copy`.
- History caps are the existing constants in `ai/history.py`; a host command in a history line is cut to 80 characters.
- Every UI control that needs it carries a `hint`; names and commands in mono; `components.css` and `tokens.css` are never edited; Prettier from `frontend/`.
- Migration `0026_command_requests.sql`; rebuild `fixes` the way `0021_fix_actions.sql` did, adding `waiting` to the status CHECK and to the `fixes_live` index.
- AGENTS.md is updated in the task that changes the behaviour it describes; `make check` green at the end of every task.
- Commits end with `Co-Authored-By: Claude …` only (no session link).

## Review Focus

1. **A uid that has no account on the host** (Docker Desktop's 501): user commands must be unavailable with "uid N doesn't exist on the host", never fall back to root. Test in Task 2 and Task 3.
2. **Stop or shutdown while a helper runs:** the helper container is killed and removed, the step says "Stopped…", and no helper is left behind; leftovers from a crash are removed at startup. Tests in Task 3.
3. **The finding is resolved or reviewed while requests are pending:** pending requests are skipped, the fix settles, verification never starts for a closed finding. Test in Task 6.
4. **Two admins' clicks race** (Run and Skip on the same request, or Run twice): only one decides; the second gets 409. Test in Task 7.
5. **An edited command that breaks `check_command`** (empty, NUL, over 4,000) or a time limit outside `ROOT_TIMEOUTS`: 422, nothing runs, request stays pending. Test in Task 7.

---

### Task 1: One identity in setup and compose

**Files:**
- Modify: `scripts/setup.sh`, `compose.yaml`, `scripts/smoke.override.yaml`
- Create: `backend/tests/test_setup_script.py`

**Interfaces:**
- Produces: `.env` keys `VEGAPUNK_UID`, `VEGAPUNK_GID`; the container runs as `${VEGAPUNK_UID:-10001}:${VEGAPUNK_GID:-10001}` without `privileged` or `pid: host`. The app reads its identity with `os.getuid()`/`os.getgid()` (no new config).

- [ ] **Step 1: Write the failing tests.** `test_setup_script.py` runs `sh scripts/setup.sh` in a temp copy of the repo with fake `docker`, `id` and `uname` scripts first on `PATH` (the fake `docker` records its arguments to a file and answers `inspect` with `healthy`):
  - `test_writes_the_identity_once`: `id -u` → 1000, `id -g` → 1000; `.env` gets `VEGAPUNK_UID=1000` and `VEGAPUNK_GID=1000`; a second run adds nothing.
  - `test_uses_sudo_uid_under_sudo`: `id -u` → 0 with `SUDO_UID=1000 SUDO_GID=1001` → `.env` has 1000 and 1001.
  - `test_hands_the_data_volume_over_once`: the recorded docker calls include `run --rm --user 0 -v vegapunk_vegapunk-data:/data` … `chown -R 1000:1000 /data` before `compose up`, and not on a run where `.env` already had the identity.
  - `test_compose_runs_as_the_identity`: `compose.yaml`'s lines include `user: "${VEGAPUNK_UID:-10001}:${VEGAPUNK_GID:-10001}"` and no `privileged:` or `pid:` line.
- [ ] **Step 2:** `uv run pytest tests/test_setup_script.py -v` → FAIL (no identity written).
- [ ] **Step 3: Implement.** In `setup.sh`, after the `DOCKER_GID` block and with the same "only when not set" rule: compute uid/gid (`SUDO_UID`/`SUDO_GID` when set and `id -u` is 0), append them, say "Saved VEGAPUNK_UID=… and VEGAPUNK_GID=… (the user Vegapunk and its host commands run as) in .env.", and when they were newly written and the volume exists, run the one-off `chown` with Vegapunk's built image (`docker compose build` first, image from `docker compose images -q` or the project's default name). `compose.yaml`: replace the three root lines and their comment with the `user:` line and a comment pointing to `docs/host-fixes.md`. `smoke.override.yaml` keeps its reset.
- [ ] **Step 4:** the tests pass; `docker compose config -q` and `docker compose -f compose.yaml -f compose.socket-proxy.yaml config -q` pass.
- [ ] **Step 5: Commit** "One identity: setup saves the user, compose runs as it".

### Task 2: The entry point run inside the helper

**Files:**
- Create: `backend/vegapunk/host/enter.py`, `backend/tests/test_host_enter.py`

**Interfaces:**
- Produces: `python -m vegapunk.host.enter --uid N --gid N [--root] [--cwd PATH] -- COMMAND`. Exit code is the command's, or 125 with one line on stderr when it can't enter or switch ("uid N doesn't exist on the host", "Couldn't enter the host: …"). Functions: `lookup(uid: int, passwd: str, group: str) -> Account` (`name`, `home`, `gid`, `groups: tuple[int, ...]`), `environment(account, root: bool, runtime_dir_exists: bool) -> dict[str, str]`, `main(argv, *, os_=os, prctl=…) -> int`.

- [ ] **Step 1: Write the failing tests:**
  - `test_lookup_reads_the_hosts_files`: fixture `/etc/passwd` and `/etc/group` text; uid 1000 → name `alice`, home `/home/alice`, groups include `docker` (998) and her primary group.
  - `test_unknown_uid_is_refused`: uid 501 → `main` returns 125 and stderr says "uid 501 doesn't exist on the host"; `setuid` was never called and the command never ran (fake `os_.execve` not called).
  - `test_user_command_order`: fake `os_` records calls; order is `setns`×6 (mnt, uts, ipc, net, pid, cgroup), `chroot('/proc/1/root')`… then `setgroups`, `setgid`, `setuid`, `prctl(PR_SET_NO_NEW_PRIVS)`, `chdir`, `execve('/bin/sh', ['sh','-l','-c',cmd], env)`.
  - `test_root_command_does_not_switch`: `--root` → no `setuid`/`setgid`/no-new-privs; `HOME=/root`; cwd `/` unless `--cwd` exists.
  - `test_environment`: PATH ends with any of `/usr/local/sbin … /bin` and `/snap/bin` missing from the profile's; `XDG_RUNTIME_DIR` and `DBUS_SESSION_BUS_ADDRESS` only when `/run/user/<uid>` exists; nothing else from Vegapunk's environment.
  - `test_cwd_falls_back_to_home`: a `--cwd` that doesn't exist or isn't enterable → home.
- [ ] **Step 2:** FAIL (module missing).
- [ ] **Step 3: Implement** with `os.setns` on `/proc/1/ns/<name>` fds opened before entering the mount namespace, `os.chroot` of PID 1's root, `os.initgroups`-equivalent from the parsed host files (not NSS), `prctl` through `ctypes.CDLL(None)`; `/snap/bin` and the standard folders appended in `environment`, which the login shell's PATH then extends.
- [ ] **Step 4:** PASS. **Step 5: Commit** "The helper's entry point: enter the host, become the user".

### Task 3: Host commands through the helper container

**Files:**
- Modify: `backend/vegapunk/host/shell.py`, `backend/vegapunk/host/actions.py` (add `is_helper`), `backend/vegapunk/app.py`
- Test: `backend/tests/test_host_shell.py` (rewritten around a fake Docker client)

**Interfaces:**
- Consumes: Task 2's command line.
- Produces: `HostShell(client_factory, own_image: Callable[[], str | None])` with pinned public methods `run(command: str, timeout: float, *, as_root: bool = False, cwd: str | None = None) -> ShellResult`, `kill() -> None`, `available() -> str | None`, `probe() -> HostTools | None` (Task 9), `remove_leftovers() -> int`. `is_helper(name: str) -> bool` in `host/actions.py`. `check_command` and `ShellResult` unchanged. Reasons: `NO_IDENTITY` ("Set VEGAPUNK_UID and VEGAPUNK_GID: run scripts/setup.sh again.", when `os.getuid()` is 10001, the image's own user), `NO_IMAGE`, `PRIVILEGED_REFUSED` (Docker 403, e.g. the socket proxy), the helper's own 125 line.

- [ ] **Step 1: Write the failing tests** (fake client records `containers.run` kwargs, can block, exit with a code, or raise):
  - `test_helper_config_is_fixed`: image is the own image id; `privileged=True`, `pid_mode='host'`, `network_mode='none'`, `userns_mode='host'`, `user='0'`, name matches `vegapunk-host-command-[0-9a-f]{12}`, both labels, no volumes, environment empty, command `["python","-m","vegapunk.host.enter","--uid",str(uid),"--gid",str(gid),"--",cmd]` (plus `--root`, `--cwd` when given).
  - `test_output_and_exit_code` / `test_long_output_keeps_the_newest_part` (64 KiB) / `test_a_timeout_kills_and_removes_the_helper` (result `timed_out`, `kill` and `remove(force=True)` called) / `test_kill_stops_a_running_command` (`stopped`).
  - `test_unknown_uid_is_not_available`: helper exits 125 with "uid 501 doesn't exist on the host" → `available()` returns that line; `run` never retries as root.
  - `test_privileged_refused_by_the_proxy`: 403 on create → `available()` names the socket proxy.
  - `test_remove_leftovers`: lists by label, removes each, returns the count; `app.py` calls it at startup in a thread.
  - `test_public_methods_are_pinned`: exactly the five above.
  - `test_is_helper`: true for the name pattern only.
- [ ] **Step 2:** FAIL. **Step 3: Implement**; delete `ENTER`, `SHELL`, `ENV`, `NOT_ROOT`, `NO_NAMESPACES` and the subprocess code; remove `db.keep_data_owned` and its calls in `app.py` (and their tests). `create_app(make_shell=)` keeps working for tests.
- [ ] **Step 4:** PASS, then `make check`. **Step 5: Commit** "Host commands run in a helper container, as the user".

### Task 4: Helpers never look like services

**Files:**
- Modify: `backend/vegapunk/capture/collectors.py`, `backend/vegapunk/watch/rules.py`, `backend/vegapunk/watch/runner.py:135`, `backend/vegapunk/ai/tools.py`
- Test: `test_collectors.py`, `test_watch_rules.py`, `test_tools.py`

**Interfaces:** Consumes `is_helper`.

- [ ] **Step 1: Failing tests:** `test_helper_containers_are_not_captured` (a listing with `vegapunk-host-command-abc123def456` stores no row for it); `test_helpers_raise_no_signal` (exited with code 1: no `container_down`); `test_helpers_are_not_subjects` (runner subject list); `test_container_list_tool_skips_helpers`.
- [ ] **Step 2:** FAIL. **Step 3:** filter with `is_helper` where `is_rollback_copy` is filtered, and in the collector before ingest. **Step 4:** PASS. **Step 5: Commit** "Helper containers are never captured or raised".

### Task 5: Requests, the `waiting` status and the decision point

**Files:**
- Create: `backend/vegapunk/migrations/0026_command_requests.sql`, `backend/vegapunk/fixes/decide.py`, `backend/tests/test_fix_requests.py`, `backend/tests/test_fix_decide.py`
- Modify: `backend/vegapunk/fixes/store.py`

**Interfaces:**
- Produces:
  - table `command_requests (id, fix_id → fixes ON DELETE CASCADE, command, reason, as_root INTEGER, source TEXT CHECK IN ('agent','decision'), state TEXT CHECK IN ('pending','ran','skipped'), created_at, decided_at, decided_command, timeout INTEGER, step_position INTEGER)`; `fixes.status` gains `waiting`; `store.LIVE = ("proposed", "approved", "running", "waiting")`.
  - `store.add_request(conn, fix_id, command, reason, *, as_root: bool, source: str, now) -> int`, `store.requests(conn, fix_id) -> list[dict]`, `store.claim_request(conn, request_id, *, state: Literal["ran","skipped"], command: str | None, timeout: int | None, now) -> dict | None` (None when not pending: the race guard), `store.pending_count(conn, fix_id) -> int`, `store.skip_pending(conn, fix_id, now, reason: str) -> int`, `store.expired_waiting(conn, now) -> list[int]` (fixes whose oldest pending request is older than `REQUEST_KEEP`); `_payload` carries `requests`.
  - `decide.py`: `Check` (frozen: `command`, `as_root`, `cwd`, `fix_id`, `finding_id`, `asked_by: Literal["agent","admin"]`), `Verdict` (`decision: Literal["allow","ask","refuse"]`, `reason: str = ""`), `class Decider(Protocol): def decide(self, check: Check) -> Verdict`, `class AllowAll` (always `allow`).
- [ ] **Step 1: Failing tests:** migration keeps every existing fix and step (`test_migration_keeps_fixes_and_steps`, seeded at 0025); `waiting` is live (a second live fix for the finding is refused by the index); `claim_request` twice → second returns None; `skip_pending` returns the count; `expired_waiting` at 24 h and not before; `AllowAll().decide(...) == Verdict("allow")`.
- [ ] **Step 2:** FAIL. **Step 3:** implement (migration copies `0021`'s rebuild pattern). **Step 4:** PASS. **Step 5: Commit** "Command requests, the waiting status, and the decision point".

### Task 6: The executor asks, waits and settles

**Files:**
- Modify: `backend/vegapunk/fixes/tools.py`, `backend/vegapunk/fixes/execute.py`, `backend/vegapunk/fixes/verify.py`, `backend/vegapunk/watch/runner.py` (maintain hook), `backend/vegapunk/watch/findings.py` (resolve/review skip), `backend/vegapunk/app.py` (`make_decider=`)
- Test: `test_fix_tools.py`, `test_fix_execute.py`, `test_fix_verify.py`

**Interfaces:**
- Consumes: Tasks 3 and 5.
- Produces: `HOST_TOOLS = ("host_command", "request_root")`; `build_action_tools(..., decider: Decider, cwd: str | None, on_request: Callable[[str, str, bool, str], None])`; `Executor.settle(fix_id: int) -> None` (ends a `waiting` fix `done` if any command step exited 0, else `failed`, then `verify.begin`); `REQUEST_KEEP = timedelta(hours=24)`.

- [ ] **Step 1: Failing tests:**
  - `test_request_root_runs_nothing_and_is_recorded`: the tool answers "Asked the administrator to run it as root."; the fake shell was not called; one pending request with `as_root` true, `source` agent.
  - `test_a_fix_with_pending_requests_ends_waiting` and `test_one_without_ends_as_before`.
  - `test_ask_verdict_turns_a_command_into_a_request` and `test_refuse_verdict_records_a_refused_step` (fake decider).
  - `test_settle_ends_done_if_any_command_exited_0` (a user step failed, the root request's step exited 0 → `done`), and `failed` otherwise; verification begins at settle, not at the run's end.
  - `test_resolving_the_finding_skips_pending_requests` (fix ends with "Closed: the finding was resolved.", no verification).
  - `test_requests_expire_after_24h` (maintain hook).
  - `test_requests_do_not_count_against_the_action_budget`.
  - `test_uid_0_gets_no_request_root`: running as uid 0 (the spec's "uid 0 set on purpose"), `HOST_TOOLS` given to the agent is only `host_command`, and its commands run as root.
- [ ] **Step 2:** FAIL. **Step 3:** implement; the `fix` default prompt (Task 9 updates the text) is not touched here. **Step 4:** PASS + `make check`. **Step 5: Commit** "Host fixes ask for root and wait for the administrator".

### Task 7: Run, Edit and Skip from the API

**Files:**
- Modify: `backend/vegapunk/api/fixes.py`, `backend/vegapunk/fixes/execute.py` (`run_request`)
- Test: `backend/tests/test_api_fix_requests.py`

**Interfaces:**
- Produces: `POST /api/fixes/{fix_id}/requests/{request_id}/run` body `{"command"?: str, "timeout"?: int}` → 200 with the fix payload; `POST …/skip` → 200. `ROOT_TIMEOUTS = (60, 120, 300, 600)` in `fixes/tools.py`; a user request's timeout is always 60. `Executor.run_request(fix_id, request_id, command, timeout) -> dict` runs under the action lock through the decider (`asked_by="admin"`), records the step with `approved_by` the admin, and calls `settle` when none are pending.

- [ ] **Step 1: Failing tests:** run as root with the default 60 s and with 600; edited command stored as `decided_command` and marked edited; 422 for a bad command or a timeout of 900, request still pending; 409 for a request already decided (Review Focus 4) and for a fix not `waiting`; Observe only → 403 with the level's reason; a refused verdict → step `ok` false, request `ran`, reason in the payload; `require_admin` and `X-Requested-With` enforced.
- [ ] **Step 2:** FAIL. **Step 3:** implement. **Step 4:** PASS. **Step 5: Commit** "Approve, edit or skip each request".

### Task 8: History and the permission line for host fixes

**Files:**
- Modify: `backend/vegapunk/ai/history.py`, `backend/vegapunk/fixes/execute.py:382-407`, `backend/vegapunk/watch/runner.py:512-530`
- Test: `backend/tests/test_history.py`, `test_fix_execute.py`, `test_gate_prompt.py`

**Interfaces:**
- Produces: `fixes_text` renders for any finding (container or host subject); `approvable_text` for the host subject too; `_actions` for a host fix gives the first failed or skipped command, cut to 80, with "root" or "user" and its exit code; skipped requests as "you skipped: `…`". `container_text` unchanged (containers only).

- [ ] **Step 1: Failing tests:** `test_host_fix_line_names_the_failed_command` ("host fix, failed: `apt-get install -y perl` (root, exit 100)"); `test_skipped_root_request_is_named`; `test_host_subject_gets_fixes_but_no_container_history`; `test_host_executor_gets_the_fixes_section`; `test_host_investigation_gets_the_permission_line`; the existing "a host subject never gets any section" test is changed on purpose to "never gets container history".
- [ ] **Step 2:** FAIL. **Step 3:** implement; regenerate `golden_prompts.json` on purpose and say so in the commit. **Step 4:** PASS. **Step 5: Commit** "Host fixes get their history and the permission line".

### Task 9: What the host has, and where commands start

**Files:**
- Modify: `backend/vegapunk/host/shell.py` (`probe`), `backend/vegapunk/fixes/execute.py` (Compose folder, host line), `backend/vegapunk/watch/runner.py` (host line for host proposals), `backend/vegapunk/ai/prompt.py`, `backend/vegapunk/ai/prompts_store.py` (default `fix` and `propose` text)
- Test: `test_host_shell.py`, `test_fix_execute.py`, `test_prompts_store.py`

**Interfaces:**
- Produces: `HostTools` (frozen: `os: str`, `busybox: bool`, `user: str`, `available: tuple[str, ...]`, `missing: tuple[str, ...]`, `rootless_docker: bool`); `TOOL_NAMES` (the fixed list in the spec, section 4); `host_line(tools: HostTools | None, cwd: str | None) -> str` in `ai/prompt.py` ("Host: Ubuntu 24.04. Commands run as alice, starting in /srv/app; root only through request_root. Available: …. Missing: …." or "The host's tools are unknown."); `compose_folder(attrs: dict) -> str | None` in `fixes/execute.py`.

- [ ] **Step 1: Failing tests:** probe output parsed (names outside `TOOL_NAMES` dropped); probed at startup and once a day, kept in memory; `compose_folder` reads `com.docker.compose.project.working_dir`, refuses a relative path, a NUL or over 4,096 characters; the executor passes it as `cwd`; host line in the host executor's and host proposal's prompts, about 40 tokens (under 300 characters for the fixture); default `fix` prompt says to use `request_root` and never `sudo`; an edited prompt in the database is not rewritten.
- [ ] **Step 2:** FAIL. **Step 3:** implement; regenerate golden prompts on purpose. **Step 4:** PASS. **Step 5: Commit** "Tell the agent what the host has and where commands start".

### Task 10: The Fix panel and the identity line

**Files:**
- Modify: `frontend/src/components/FixPanel.tsx`, `frontend/src/api.ts` (types and calls), `frontend/src/pages/Settings.tsx` (Checks tab line), `backend/vegapunk/api/settings.py` (or wherever `GET /api/settings/agent` lives: add `host_identity: {user, uid, gid, home} | null` and `host_reason`)
- Test: `frontend/src/components/FixPanel.test.tsx`, `frontend/src/pages/Settings.test.tsx`, backend settings test

**Interfaces:** Consumes Task 7's routes and the payload's `requests`.

- [ ] **Step 1: Failing tests:**
  - "Needs your approval" lists each pending request: command in mono, "as root" or "as `alice`", the reason.
  - **Run as root** opens a ConfirmDialog titled "Run as root on `<host>`?" showing the exact command and a **Time limit** Select (1, 2, 5, 10 minutes; default 1; hint "The command and everything it started are stopped then."); confirming posts `{timeout: 60}` (or the choice); a user request's button says **Run** and has no Select.
  - **Edit** shows a Textarea with a hint; the posted command is the edited one; **Skip** posts skip.
  - Decided requests show as steps with "approved by you"; a 409 shows the server's message and re-reads the fix.
  - The waiting fix shows "Waiting for you: N commands" in its status line.
  - Settings > Checks shows "Host commands run as `alice` (uid 1000, gid 1000), home `/home/alice`." or the reason they can't run.
- [ ] **Step 2:** FAIL. **Step 3:** implement with design-system components only (`Button`, `ConfirmDialog`, `Select`, `Textarea`, `Badge`). **Step 4:** PASS, `npm run format`, `npm run lint`, `npm run build`. **Step 5: Commit** "Approve each host command from the Fix panel".

### Task 11: Docs and the review instance

**Files:**
- Modify: `docs/host-fixes.md` (rewritten: one identity, helper, requests, decision point, where it can't work, the security notes from the spec), `AGENTS.md` (Deployment, Host fixes, data model 0026, the helper in "Host access", Fixes statuses), `SECURITY.md`, `docs/agent-setup.md` (setup's new output), `CHANGELOG.md` (Unreleased), `docs/known-issues.md` (a process leaving the helper's cgroup)

- [ ] **Step 1:** write the docs. **Step 2:** `make check` green. **Step 3:** `sh scripts/setup.sh` on the review instance; verify: container runs as the user (`docker exec vegapunk id`), `privileged` false, health 200, `/api/settings/agent` shows the identity or the Docker Desktop reason. No host command is run unless the owner asks. **Step 4: Commit** "Document host commands as the owner's user".
