# Host fixes

A host fix lets the agent change the host itself, not only a container: free space on a disk, clear an old log, create a missing config file a container needs. When you approve one, an executor agent runs shell commands **as root on the host**, one at a time, and Vegapunk records each command with its exit code and output.

## How it works

1. A finding gets a fix of kind `host`, from an investigation or from "Propose a fix". Its card says **Run this fix on the host?** and shows a summary and the prompt the executor will follow ("What the agent will be told"). Read the prompt: it is what runs, and you can edit it.
2. You approve it. Host fixes ask at every agent permission level: Auto-fix never approves one, and at Observe only none can be approved.
3. The executor reads with the same tools as chat and runs commands through one tool, `host_command`. Each command:
   - runs on its own in `/bin/sh`, starting in `/`, in the host's namespaces (entered with `nsenter` through the host's first process);
   - gets only `PATH` and `HOME` as its environment, so none of Vegapunk's own settings reach it, and has no input;
   - is stopped, with every process it started, after 60 seconds (`fixes.host_command_timeout` in Settings > Limits);
   - is recorded as a step on the card: the command, its exit code and the end of its output, redacted.
4. A fix may run at most 15 commands in 10 minutes (Settings > Limits). **Stop** kills the running command and everything it started. The fix is done if at least one command exited 0; otherwise it failed.
5. If the finding came from a rule (storage filling up, high load), Vegapunk then watches the rule's signal to verify the fix, as for container fixes. There is no rollback: a host command can't be undone by Vegapunk.

## What root means here

Host fixes need Vegapunk's container to run as root (`user: "0"`), privileged (`privileged: true`), and in the host's process list (`pid: host`). `compose.yaml` sets all three by default. Choosing that was the owner's decision (2026-12-03). It means:

- **Vegapunk is root on the host all the time,** not only during a fix. A bug in Vegapunk, or in the code that reads container data, is a bug running as root.
- **Signing in as the admin is root on the host.** Anyone who has the admin password, or a signed-in browser session, can approve a host fix. Approval is one click, with no second password.
- **The prompt can be misled.** It is written by an agent that reads untrusted text (container logs, GitHub issues). Nothing checks the commands the executor chooses beyond your approval of the prompt, the limits, and Stop.
- **A command can read anything,** including Vegapunk's own data (`secret.key`, `vegapunk.db`). The executor's prompt says not to, and command output is redacted (and scrubbed of the API key) before it is stored or sent to the AI provider, but nothing else prevents it.
- **A command can stop Vegapunk,** or Docker. The prompt says never to. If Vegapunk stops in the middle of a fix, the fix is marked failed, "interrupted", when it starts again.
- **A command that leaves its process group on purpose** (`setsid`, `nohup … &`, a daemon) keeps running after the fix: Stop and the time limit end only the command's own group.

Vegapunk keeps the files in its data folder owned by its normal user (uid 10001) even while it runs as root, so taking root away later still works.

## Docker Desktop

On a Mac or Windows machine the host is Docker's own Linux VM, not your computer. Host commands run there: it has basic tools only (BusyBox; no `systemctl`, no `apt`), and much of it is lost when Docker Desktop restarts. A host fix can free space inside the VM, but it can't reach your Mac or Windows files.

## Turning it off

Remove these two lines from the `vegapunk` service in `compose.yaml` and run `docker compose up -d`:

```yaml
    privileged: true
    pid: host
```

Removing `user: "0"` as well is fine. Without them, host fixes can still be proposed and read, but **Apply fix** is disabled with the reason ("Vegapunk can't enter the host's namespaces…"). Container and Docker fixes are not affected.

The [socket proxy](socket-proxy.md) doesn't change any of this: host commands don't use the Docker socket, and with the three lines in place Vegapunk is still root.
