# Host fixes

A host fix lets the agent change the host itself, not only a container: free space on a disk, clear an old log, create a missing config file a container needs. When you approve one, an executor agent runs shell commands on the host, one at a time, **as the user who installed Vegapunk**. Anything that needs root, the agent can only ask for: you decide each such command yourself, in the browser. Vegapunk records each command with its exit code and output. For a click-by-click walkthrough, see [Approve a fix that needs root](guide/fixes.md#approve-a-fix-that-needs-root).

## One identity

`scripts/setup.sh` saves `VEGAPUNK_UID` and `VEGAPUNK_GID` in `.env`: the user who ran it (under `sudo`, the user who ran `sudo`), with that account's primary group from the host's passwd (not the group of the shell you ran it in). If a host command says "gid N isn't uid M's group on the host" (a group changed later, or an older `.env`), set `VEGAPUNK_GID` in `.env` to the number the message names (that user's own group) and run `docker compose up -d`. `compose.yaml` runs Vegapunk's container as that user and group. Host commands run as the same user, so a file a fix creates in your folders is yours, `~` is your home folder, and `docker` or `systemctl --user` talk to what you would reach yourself.

- Vegapunk's container is **not root, not privileged, and has no host process list.**
- The first time it saves the identity, `setup.sh` hands the data volume over to that user, with a one-off container from Vegapunk's own image (no `sudo` needed). On a fresh install it creates the volume first (`<project>_vegapunk-data`, labelled as Compose labels its own volumes, so Compose adopts it) and leaves a file in it (`.vegapunk-owner`), because Docker gives an empty volume the image's owner again every time it is mounted. If the hand-over fails nothing is saved, and running `setup.sh` again retries it.
- **Without an identity** (an install that didn't run the new `setup.sh`), the container runs as uid 10001 and host commands are unavailable: "Set VEGAPUNK_UID and VEGAPUNK_GID: run scripts/setup.sh again."
- **uid 0 on purpose** (`setup.sh` run by root itself, with no `SUDO_UID`): allowed, and `setup.sh` warns about it. Everything then runs as root, the agent is told so, and there is no root request because nothing more is needed: once you approve a host fix, the agent's commands run as root on the host with no per-command click.
- Settings > Checks shows one line, "Host commands run as alice (uid 1000, gid 1000), home /home/alice.", or why they can't run. It stays empty until the first check of the host has finished (a few seconds after start).

## How it works

1. A finding gets a fix of kind `host`, from an investigation or from "Propose a fix". Its card says **Run this fix on the host?** and shows a summary and the prompt the executor will follow ("What the agent will be told"). Read the prompt: it is what runs, and you can edit it.
2. You approve it with **Apply fix to the host** (or decline with **Not now**). Host fixes ask at every agent permission level: Auto-fix never approves one, and at Observe only none can be approved.
3. The executor reads with the same tools as chat and has two tools for the host:
   - `host_command(command)` runs a command **as the user**.
   - `request_root(command, reason)` runs nothing. It stores a request for a command that needs root, with a one-line reason (200 characters at most). There is no limit on the number of requests; only the run's own step and time limits apply.
4. Each user command starts a short-lived **helper container** (below), runs in `/bin/sh -l`, and is recorded as a step on the card: the command, its exit code and the end of its output, redacted. A command as the user stops after **60 seconds** (fixed). A fix may run at most 15 commands in 20 minutes by default (Settings > Limits); requests, refused commands and commands sent to you for a decision don't count. Commands run one at a time, in the order the agent asked for them. **Stop** ends the running command and everything it started.
5. When the executor ends with requests still open, the fix is **Waiting for you** (it is still the finding's one live fix, so no new proposal is made over it). Otherwise it ends as `done` if at least one command exited 0 and the agent, asked once it finished, says the change is in place (`applied`); if it says `partly` or `not_applied`, the fix is `failed`, with that and its reason at the top of the report. If its answer can't be read, a command that exited 0 decides alone.

## Root commands: you decide each one

A fix that is waiting shows its commands first, under **Fix**, in one list: **N commands need root** (or **N commands wait for you** when some run as your user), "On `<host>`. The fix paused here, and nothing runs until you choose." Each row has its number in the agent's order, the command in mono exactly as it will run, and the agent's reason; a command that runs as your user says "Runs as `<user>`", and the folder it starts in is shown when there is one. Rows already decided stay in the list with how they ended. On each command still waiting you can:

- **Edit** the command first. The edited command is checked and marked edited, and it is what runs. The row always shows the whole command exactly as it will run: nothing in it is hidden or shortened, even text that looks like a secret (that is only hidden from the AI provider).
- **Skip** it. Nothing runs for it, at once, and the agent's next proposal is told you skipped it, so it doesn't ask again.

The list's footer says "Runs in order and stops at the first that fails. Each may take up to 10 minutes." (60 seconds when none runs as root) and has the one button that runs them: **Run 3 commands as root** when any runs as root, **Run 3 commands** when all run as your user. There is no dialog: the list is what you check, and the button runs exactly what it shows, your edits included (it is held while an edited command is blank). They run one after another, in the agent's order, in the background (leaving the page doesn't stop them): the list says **Running 3 commands as root**, the row at work "Running…", the next "Next", and the footer "Running 1 of 3…" beside **Stop**. A root command may take up to **10 minutes** and one as your user **60 seconds**; there is no choice of time limit. The first command that fails (an exit code other than 0, refused, stopped or timed out) stops the run there: the commands after it stay waiting, the next row says what happened ("Command 1 failed: exit code 2."), and the button runs the rest again. **Stop** ends the command at work; the rest stay waiting. **Skip all** (while two or more wait) ends the sequence at once, after you confirm.

What you confirm is what runs. Approving the fix does not approve its requests, and no permission level approves one for you. At Observe only, running them is refused as approval is. Requests run one at a time, under the same lock as the executor's actions, with the same output, redaction and Stop. If the finding is resolved or reviewed, its open requests are skipped ("Closed: …"); requests nobody decided in **24 hours** are skipped too. When the last request is decided, the fix ends `done` if a command you ran from a request exited 0; if none did, `done` only if the agent didn't say `partly` or `not_applied` and one of its own commands exited 0; else `failed`, and verification begins as below for a `done` fix.

A run that fails, times out or stops at its step limit skips its open requests instead of waiting: a report from a run that went wrong is no basis for a root decision.

## The helper container

One host command is one helper container, started through Docker, run with the image Vegapunk itself runs from, and removed when the command ends. Only `host/shell.py` creates it.

- It runs as root, **privileged, in the host's process list, with no network and no mounts**, with a fixed name (`vegapunk-host-command-…`) and labels. The only inputs are the command, the folder and the identity. Nothing from Vegapunk's environment reaches it.
- A small entry point inside it enters the host's namespaces through the host's first process, changes root to the host's `/`, reads your user from the host's own `/etc/passwd` and `/etc/group`, becomes that user with **no new privileges** (so `sudo`, `su` and `pkexec` can't gain root) and runs `/bin/sh -l -c <command>`, stdin closed and stderr merged into stdout. For an approved root command it stays root. It never falls back to root: an unknown uid, or anything it can't enter, stops with "uid N doesn't exist on the host" or a similar line and the command does not run.
- The environment is what your login profile gives (`/etc/profile`, `~/.profile`), plus `HOME`, `USER`, `LOGNAME`, `SHELL=/bin/sh`, and, if `/run/user/<uid>` exists, `XDG_RUNTIME_DIR` and `DBUS_SESSION_BUS_ADDRESS` (rootless Docker, `systemctl --user`). Standard folders and `/snap/bin` are added to `PATH` if the profile left them out, and `TZ` is `UTC` whatever the profile says, so commands print times in UTC like the rest of Vegapunk. Your login shell (zsh, fish) is not used: `sh` is what the agent writes.
- **Where a command starts.** If the finding's container was started by Docker Compose, in that project's folder (the container's `com.docker.compose.project.working_dir` label, if it is a plain absolute path), else in your home folder (root: `/`). If the folder doesn't exist on the host or you can't enter it, it is your home folder. The agent is told which folder.
- A command's output is the newest 64 KiB. On the time limit, Stop or shutdown the helper is killed, which ends everything inside it, and removed. The result is redacted and scrubbed of the API key before it is stored or sent to the AI provider.
- Helpers never show up as services: they are left out of the container list, the rules and findings. At startup Vegapunk removes any a crash left behind: only its own, named `vegapunk-host-command-…` and labelled `vegapunk.owner` with the name of the Vegapunk container that started them, so another Vegapunk on the same Docker keeps its helpers. If Vegapunk can't find its own container it matches by name and role only, and logs that once.
- Starting a helper adds some delay to every command; it hasn't been measured.

## What the agent is told about the host

At startup and once a day a helper runs a fixed script as the user: the OS name, whether `/bin/sh` is BusyBox, which of a fixed list of tools exist (`docker`, `podman`, `systemctl`, `journalctl`, `apt`, `dnf`, `apk`, `pacman`, `perl`, `python3`, `curl`, `du`, `df`, `find`, `logrotate`, `crontab`, `snap`, `nix`, `brew`), your home folder, and whether `/run/user/<uid>/docker.sock` exists. Proposals and host executors get one fixed line from it ("Host: Ubuntu 24.04. Commands run as alice; root only through request_root. Available: … Missing: …"), so they don't propose commands the host can't run. If the check failed, the line says the host's tools are unknown. The result is never written by the model.

A host fix also gets the finding's **earlier fixes**: each earlier host fix's line names the first command that failed or that you skipped, and whether it ran as the user or as root ("you skipped: `…`" for your decision, "not run: `…` (skipped automatically)" for a closed finding or a 24-hour expiry). Chat about the finding sees the same. A host finding has no container history.

## Verification

When a fix ends `done` and its finding is a rule's and still open (storage filling up, high CPU or memory, a host running hot), Vegapunk watches the rule's signal, as for container fixes. When the daily check raised the finding, the next 3 daily checks judge the fix instead (Verified, Not verified, or Not seen), as for container fixes. A finding that was resolved or reviewed while the fix ran is not verified. There is no rollback: a host command can't be undone by Vegapunk.

## What this does and doesn't protect

- **Being in the `docker` group is already root-equivalent.** Anyone who can use the Docker socket can start a privileged container. Vegapunk uses that power one command at a time, through a helper, instead of being root all the time. This is **not a hard boundary against a compromised Vegapunk**, which can still start a privileged container itself. It is a boundary against the agent, which can only run commands as your user, and against an accidental `sudo`.
- **Signing in as the admin is still enough to run a fix's root commands,** with one press of the run button for them all. There is no second password.
- **The command text is the agent's.** The list shows it exactly, and what it shows is what runs. The agent reads untrusted text (container logs, GitHub issues), so read the command, not only the reason.
- **A command as your user can do what you can do:** read your files, including Vegapunk's data if you can read the data folder (`secret.key`, `vegapunk.db`), or stop services you can stop. The executor's prompt says not to; command output is redacted before it is stored or sent to the provider; nothing else prevents it.
- **A command can stop Vegapunk,** or Docker. The prompt says never to. If Vegapunk stops during a fix, the fix is marked failed, "interrupted", when it starts again; a root command that was running is recorded as interrupted.
- **A command that leaves the helper's own process group or cgroup on purpose** (`setsid`, a `systemd-run` unit, a daemon) may keep running after the fix: Stop and the time limit end the helper and what stays inside it.
- **Every command passes one decision point before it runs,** whoever asked for it. Today it allows everything. It is the place where a later guardrail model can allow, refuse, or turn a command into one of your requests; anything it doesn't clearly allow is refused. When it refuses, the step says "Refused: …" and nothing runs.
- **The decision point is not a guardrail yet.** The owner accepted this on 2026-12-04 and 2026-12-03: the prompt, your approval, the limits and Stop are what limits a user command today.

## Where it can't work

- **Docker Desktop (Mac, Windows).** The helper enters Docker's Linux VM, not your computer. Your Mac's uid (often 501) has no account in the VM, so commands can't run as you. When the check as your user fails with "uid 501 doesn't exist on the host" and a fixed `true` runs as root, host fixes work in **root-only mode**: the agent has `request_root` only (no `host_command`), so it can't run anything itself and every command waits for you to run it as root; the daily tools check runs as root; Settings > Checks says "Host commands can't run as the user: uid 501 doesn't exist on the host. Root commands still run after you approve them." A command is never run as root in your place. The VM has basic tools only (BusyBox) and loses much of its state when Docker restarts. A host fix can't reach your Mac or Windows files.
- **Rootless Docker as the daemon.** "Root" in the helper is your own user, and the first process is not the real host's, so the helper can't enter the host. Vegapunk doesn't detect this ahead of time: commands fail with the helper's error, and the agent is told when its own check sees a rootless socket. Host commands are not supported there.
- **Behind the [socket proxy](socket-proxy.md).** It refuses privileged containers, so host commands are unavailable ("Docker refused to start a privileged helper container…"). Container and Docker fixes are blocked there too.
- **No own image.** If Vegapunk can't find its own container's image, host commands are unavailable with that reason.
- **`userns-remap`** needs nothing from you: the helper's own settings opt out of it.

## Turning it off

Host commands need Docker to start a privileged helper, so the way to stop them is the [socket proxy](socket-proxy.md), which refuses that. Host fixes can then still be proposed and read, but approving one is refused with the reason. There is no setting that turns host fixes off while Docker changes stay on; Observe only refuses every approval.
