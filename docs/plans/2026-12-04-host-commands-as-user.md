# Host commands as the owner's user, root by approval: design

Status: designed 2026-12-04 with the owner; **not built**. Replaces part of the 2026-12-03 host fixes decision (`2026-12-03-host-fixes.md`, `docs/host-fixes.md`): Vegapunk's container stops running as root.

## Why

Host fixes today run every command as root, through `nsenter` from Vegapunk's own container, which runs as root, privileged, with `pid: host` (`compose.yaml`, `host/shell.py`). The owner hit three problems:

- **Root is the wrong user.** Services on a homelab are often run by the owner's own user. Root's fixed `PATH` (`/usr/local/sbin:…:/bin`) misses tools installed for that user (`~/.local/bin`, Homebrew on Linux, nix, nvm and pyenv) and `/snap/bin`; root's `docker` talks to the system daemon, not a rootless one; `systemctl --user` services can't be reached; `~` is `/root`; and files a fix creates in the user's folders become root's, which can break the service later.
- **The agent doesn't know what the host has.** On Docker Desktop the host is Docker's VM (BusyBox: no `docker`, no `perl`, no `systemctl`), and the agent proposes commands that can't run.
- **Vegapunk is root all the time,** not only during a fix: a bug anywhere in the web server is a bug running as root.

## Decisions (owner, 2026-12-04)

1. **One identity.** The same user and group run Vegapunk's container and every host command: the user who ran `setup.sh`.
2. **Vegapunk's container is not root and not privileged.** Only a short-lived helper container, started through Docker for one command, has root powers, and only to enter the host.
3. **Root only by the owner's approval of the exact command, in the UI.** No SSH, no `sudo`, no password stored. The agent can ask for a root command; it can never run one.
4. **Root requests are decided after the executor ends** (option A). Pausing a running fix for a decision (option B) is a later item.
5. **The agent is told what the host has** (tool probe), and `/snap/bin` is on the PATH.
6. **Host fixes get history** like container fixes: the finding's earlier fixes, with their commands and your root decisions (section 5).
7. **Host proposals get the permission-level line** (a gap left after #51).
8. **Root commands may run longer:** the Run as root dialog offers a time limit of up to 10 minutes; commands as the user keep 60 s.
9. **Commands start in the Compose project's folder** when the finding's container was started by Compose (section 6).
10. **A decision point for a later guardrail model:** every command passes one check before it runs; today it allows everything (section 7). Guardrails come from that model later, not from patterns in code (owner, 2026-12-04).

## Not in this plan

- Pausing a fix for a root decision (B), a "Run as root" button on commands the agent suggests in chat or a report, and live output while a command runs: later items, listed at the end.
- The guardrail model itself (section 7 only leaves its place).
- Running commands outside a fix, a second host, SSH: out of scope (AGENTS.md).

## 1. One identity

- **`setup.sh`** writes `VEGAPUNK_UID` and `VEGAPUNK_GID` to `.env` beside `DOCKER_GID`, from `id -u` and `id -g`, or `SUDO_UID` and `SUDO_GID` when run under `sudo`. It writes them only when they're not set already, like `DOCKER_GID`. On Docker Desktop it writes them too (the Mac's uid, often 501, exists only in the VM as a number: see "Where it can't work").
- **`compose.yaml`**: `user: "${VEGAPUNK_UID:-10001}:${VEGAPUNK_GID:-10001}"`, `group_add` keeps `DOCKER_GID`, and `privileged` and `pid: host` go. The read-only host mounts stay.
- **The data volume** belongs to that uid:gid. An existing install's files belong to 10001 (or root): `setup.sh` gives them over once with a one-off container from Vegapunk's own image (`docker run --rm --user 0 -v vegapunk-data:/data <image> chown -R uid:gid /data`), so no `sudo` is needed. `db.keep_data_owned` and the root start-up and shutdown code are removed.
- **No identity set** (an install that didn't rerun `setup.sh`): the container runs as 10001 as before; host commands are unavailable, with the reason "Set VEGAPUNK_UID and VEGAPUNK_GID: run scripts/setup.sh again."
- **uid 0 set on purpose** (`setup.sh` run by root itself, with no `SUDO_UID`): allowed. Then everything runs as root as today; Settings says so in the host line, and root requests are unnecessary (the tool isn't given).
- **Settings > Checks** (beside the permission level) shows one read-only line: "Host commands run as `alice` (uid 1000, gid 1000), home `/home/alice`." It's the owner's environment, not a setting, so the page can't change it.

## 2. The helper container

One host command = one helper container. Only `host/shell.py` creates it (`host/docker.py` stays read-only; a test pins `shell.py`'s public methods, as now).

- **Image:** Vegapunk's own, found by inspecting its own container (`ContainerActions.own_id`). Own id unknown: host commands unavailable, with the reason. No other image.
- **Config, fixed in code; the only inputs are the command and the identity:** user 0, `privileged`, `pid: host`, network `none` (it enters the host's network anyway), `auto_remove`, the name `vegapunk-host-command-<random>` and labels `vegapunk.role=host-command` and `vegapunk.fix=<id>`, no mounts, no environment from Vegapunk. The command is passed as one argument, never through a shell on the Docker side.
- **Inside the helper, a small entry point in the image** (`python -m vegapunk.host.enter`; builder's call on the name) does, in order:
  1. `setns` into PID 1's mount, UTS, IPC, network, PID and cgroup namespaces, and changes root to the host's `/`;
  2. reads the user from the host's own `/etc/passwd` and `/etc/group` (uid → name, home, groups); an unknown uid stops here with "uid N doesn't exist on the host";
  3. for a user command: `setgroups` to the user's groups, `setgid`, `setuid`, and sets **no new privileges** (`prctl PR_SET_NO_NEW_PRIVS`), so `sudo`, `su` and `pkexec` can't gain root; for an approved root command, stays root;
  4. runs `/bin/sh -l -c <command>` from the given folder if it exists (section 6), else the home folder (root: `/`), with stdin closed and stderr merged into stdout, in a new session.

  Doing this in the image's own Python, rather than with the host's `setpriv` or `runuser`, means it works on hosts without util-linux (the Docker Desktop VM, Alpine, BusyBox). Builder's call if `nsenter` plus `setpriv` turns out simpler; then a host without `setpriv` gets no user commands, with the reason, never a silent fall back to root.
- **Environment:** `/bin/sh -l` reads `/etc/profile` and `~/.profile`, which give the user's `PATH`. On top, Vegapunk sets only `HOME`, `USER`, `LOGNAME`, `SHELL=/bin/sh`, `XDG_RUNTIME_DIR=/run/user/<uid>` and `DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/<uid>/bus` when that folder exists (rootless Docker, `systemctl --user`), and appends any of the standard folders and `/snap/bin` that the profile left out. The user's own login shell (zsh, fish) isn't used: `-c` syntax differs, and `sh` is what the agent writes.
- **Limits, output and Stop are as today:** 60 s per command as the user (`HOST_COMMAND_TIMEOUT`; a root command's limit is chosen when it's approved, section 3), the newest 64 KiB of output, "Exit code N." or "Stopped after N seconds…". Timeout, Stop and shutdown kill the helper container, which ends everything inside it, and remove it. The result is redacted and scrubbed of the API key as now. A process that leaves the container's cgroup on purpose (a `systemd-run` unit) keeps running: documented, as `setsid` is today.
- **The helper never shows as a service:** capture, the rules and the container list skip containers named `vegapunk-host-command-…` (`is_helper`, next to `is_rollback_copy`), as rollback copies are skipped; the label is how Docker-side clean-up finds them. At startup Vegapunk removes any left over from a crash.
- **`available()`** starts a helper that runs `true` as the user (at most 5 s). It is probed at startup and again at most once a minute while it says no, as now. Reasons: no identity set, own image unknown, Docker refused a privileged container (the socket proxy override), the uid isn't on the host, the helper couldn't enter the host.
- **Cost:** about 0.5 to 1 s per command to start the helper.

## 3. Root commands, approved one by one in the UI

- **The executor of a host fix gets two tools:** `host_command(command)`, which runs as the user, and `request_root(command, reason)`, which runs nothing and stores a request. The reason is one line of at most 200 characters; the command passes the same `check_command` rules. No limit on the number of requests (owner, 2026-12-04): they don't count against the action budget, so only the run's own step and time limits (`fixes.max_steps`, `fixes.time_limit`) bound them. The default `fix` prompt says: commands run as `<user>`; for anything that needs root, use `request_root` with the exact command and why; never write `sudo` (it can't work).
- **Storage:** a new table `command_requests` (fix id, command, reason, `as_root`, `source` (`agent` for `request_root`, `decision` for a command the decision point sent to you, section 7), created, decided, decided command, time limit, state `pending`, `ran` or `skipped`, and the step it produced). Migration `0026`, which also rebuilds `fixes` for the `waiting` status the way `0021_fix_actions.sql` rebuilt it.
- **The fix ends as `waiting`** when the executor finishes with pending requests: a new live status, so the finding still has one live fix and no new proposal is made over it. With no requests it ends as today.
- **The Fix panel lists "Needs your approval"** (one row per request: the command in mono, "as root" or "as `<user>`", and the reason) with:
  - **Run as root** (primary): a ConfirmDialog that shows the exact command, names the host ("Run as root on `<host>`?") and has a **Time limit** Select: 1 minute (default), 2, 5 or 10 minutes, with a hint saying the command and everything it started are stopped then;
  - **Edit**: change the command first, marked edited, checked by `check_command`;
  - **Skip**.

  Hints say what each does. The request then runs through the same helper container, staying root, under the executor's action lock, with the same timeout, output and redaction, and is recorded as a step with `approved_by` set to the admin. `POST /api/fixes/{id}/root/{request id}/run` (optional edited command) and `/skip`, behind `require_admin`, refused unless the fix is `waiting` and the request is `pending`.
- **Never automatic:** not at Auto-fix and not at any level. Approving the fix doesn't approve its root requests. At Observe only, Run as root is refused like approval.
- **When the last request is decided,** the fix ends `done` if any command (as the user or as root) exited 0, else `failed`, and verification begins then, as it does today at the end of a run. Requests left pending for 24 h (a constant) are skipped and the fix ends the same way; resolving or reviewing the finding skips them too ("Closed: the finding was resolved.").
- **History:** the requests, the decided command and its output are steps of the fix, so a later proposal's fix history (the context-history work) sees them once host history exists.

## 4. What the agent is told about the host

- **Tool probe:** at startup and once a day, a helper runs, as the user, a fixed script: the OS name from `/etc/os-release`, whether `/bin/sh` is BusyBox, `command -v` for a fixed list (`docker`, `podman`, `systemctl`, `journalctl`, `apt`, `dnf`, `apk`, `pacman`, `perl`, `python3`, `curl`, `du`, `df`, `find`, `logrotate`, `crontab`, `snap`, `nix`, `brew`), and whether `/run/user/<uid>/docker.sock` exists (rootless Docker). The result is kept in memory; it's never written by the model, and names are checked against the list.
- **One fixed line** goes to the prompts of `propose` (for a host fix) and the host executor, about 40 tokens: "Host: Ubuntu 24.04. Commands run as alice; root only through request_root. Available: docker, systemctl, apt, perl, … Missing: podman, nix, …". The `about_host` text is unchanged. Unknown (the probe failed): "The host's tools are unknown."

## 5. History for host fixes

- **The finding's earlier fixes** (`ai/history.py` `fixes_text`, today containers only) are given for any finding with a host fix too: to "Propose a fix", to the host executor, and to chat about the finding. Same caps (3,000 characters, 3 fixes, notes shortened first).
- **A host fix's line names its commands:** the first command that failed or that you skipped, cut to 80 characters, and whether it ran as the user or as root, e.g. "host fix, failed: `apt-get install -y perl` (root, exit 100)". Your Skip decisions are shown as "you skipped: `…`", so the agent doesn't ask for the same root command again.
- **Container history** stays containers only: a host finding (subject `host`) has no container history.
- **The permission-level line** (`approvable_text`) is given to host proposals and host investigations too: today it's containers only. The `auto_fix` text already says host fixes always ask.
- **Repeat notes** ("Same as an earlier fix that failed") stay containers only: matching shell commands by text says little. The history above is what stops a repeat.

## 6. Starting in the Compose project's folder

- When the finding's subject is a container with the label `com.docker.compose.project.working_dir`, read at the start of the fix through `host/docker.py` (a read), commands start in that folder. The folder must be an absolute path of printable characters, at most 4,096; else it's ignored.
- The helper changes to it only if it exists on the host and the user can enter it; otherwise the home folder. The tool's description, and the host line (section 4), say which folder commands start in.
- Root commands start there too.

## 7. The decision point (for a later guardrail model)

- **One function every command passes before it runs**, as the user or as root, whether the agent ran it or you approved it: `fixes/decide.py` `decide(check) -> Verdict`. `check` carries the exact command, the fix, its finding, `as_root`, the folder and who asked (agent or admin). `Verdict` is `allow`, `ask` or `refuse`, with a reason.
- **Today it always answers `allow`** (`AllowAll`), and nothing is recorded for it. A model plugged in later is one class implementing the same protocol, injected through `create_app(make_decider=)`.
- **What each verdict does:**
  - `allow`: the command runs.
  - `refuse`: it doesn't run. The tool answers "Refused: <reason>", and the step records it with `ok` false.
  - `ask`: a command the agent would have run as the user becomes a pending request (`source` `decision`, as the user) in the "Needs your approval" list. Its button says **Run** instead of **Run as root**. It runs only when you approve it, as the user or as root, as the request says.
- **Your own Run as root also passes it:** a later model can refuse even an approved command. The dialog then shows its reason.

## Where it can't work, and what it says

- **Docker Desktop:** the helper enters Docker's VM, as now; the user is the Mac's uid, which has no account there, so user commands are unavailable ("uid 501 doesn't exist on the host"). Root requests still work in the VM. The Host screen's existing Docker Desktop note says this.
- **Rootless Docker as the daemon:** "root" in the helper is the owner's user, and PID 1 is rootlesskit's. Entering the real host isn't possible; detected (Docker's info reports rootless) and said, with host commands unavailable.
- **The socket proxy override:** it refuses privileged containers, so host commands are unavailable with the reason, as all fixes are behind it today.
- **`userns-remap`:** the helper needs `userns_mode: host` in its own config (fixed in code), so it works without changing `compose.yaml`.

## Security notes (for `docs/host-fixes.md`)

- Being in the `docker` group is already root-equivalent: the helper uses that power one command at a time, instead of Vegapunk holding root all the time. This isn't a hard boundary against a compromised Vegapunk, which can still start a privileged container; it is a boundary against the agent, which can only run as the user, and against accidental `sudo`.
- Signing in as the admin is still enough to run a root command, with one confirmation per command.
- The command text is the agent's: Run as root shows it exactly, and what you confirm is what runs.

## Where it lands in the code

- `scripts/setup.sh`: identity in `.env`, one-off ownership change of the volume.
- `compose.yaml`: `user` from the identity; `privileged`, `pid: host` removed; comments rewritten.
- `host/shell.py`: helper containers instead of `nsenter` from Vegapunk; `available()`; the probe.
- `host/enter.py` (new; builder's call on the name): the entry point run inside the helper.
- `capture/collectors.py`, `watch/rules.py`, container payloads: skip the helper label.
- `fixes/decide.py` (new): the decision point and `AllowAll`.
- `ai/history.py`: host fixes in `fixes_text`, `approvable_text` for the host.
- `host/docker.py`: no new method; the Compose folder is read from the container's labels in what `list_containers` already returns.
- `fixes/tools.py`: `request_root`; `fixes/store.py`, `api/fixes.py`: requests, the `waiting` status, run and skip routes; `fixes/execute.py`: end as `waiting`, settle when decided; `fixes/verify.py`: begin when settled.
- `ai/prompt.py`, `ai/prompts_store.py`: the host line; the default `fix` prompt.
- `db.py`, `app.py`: remove `keep_data_owned` and the root start-up and shutdown.
- `frontend/src/components/FixPanel.tsx`: "Needs your approval" (Run as root or Run, with the time limit, Edit, Skip); `pages/Settings*`: the read-only identity line.
- Docs: `docs/host-fixes.md` rewritten, `AGENTS.md` (Deployment, Host fixes, data model), `SECURITY.md`, `docs/agent-setup.md` if setup's output changes, `CHANGELOG.md`.
- Tests: no real host command and no real helper container, as now (a fake Docker for `shell.py`; the entry point tested in parts, the identity read from a fixture `/etc/passwd` and `/etc/group`, `setns` and `setuid` faked).

## Owner answers (2026-12-04)

1. **Existing installs:** `setup.sh` gives the data volume over to the identity itself, with the one-off container described in section 1.
2. **Pending root requests** are skipped after 24 h (a constant), so a fix doesn't stay live for days.
3. **Root requests per fix:** no limit (section 3).

## Later items

- **B. Pause the fix for a root decision:** the executor waits ("Waiting for you: 1 root command") and continues with the output. This needs a paused state and time limits that stop while waiting.
- **Run as root from chat and reports:** the same ConfirmDialog on a command the agent suggests outside a fix, recorded like a step. This is outside a fix, so it's the "commands outside a fix" item in AGENTS.md, gated by the permission level.
- **Live output:** show a command's output in the Fix panel while it runs, useful for long root commands. It needs output streamed from the helper to the page.
- **The guardrail model** behind the decision point (section 7).
