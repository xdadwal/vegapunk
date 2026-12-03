# Fixes: design

Status: proposed, 2026-12-01. Not built. Decisions marked "owner" were made by the owner in
conversation on 2026-12-01; the rest are the author's calls and can be changed.

## Why

A finding ends in a suggested fix written in words, and nothing can act on it. The owner wants
a finding to carry a concrete **fix** that Vegapunk can carry out once the administrator
approves it. This is the first step out of observer mode and towards the planned autonomous
agents.

## What a fix is

- **It belongs to one finding.** A finding has at most one live fix (proposed, approved or
  running) at a time; a rejected or finished one stays as history, and another can be asked for.
- **Three kinds** (owner): `container` (start, stop or restart the finding's container), `host`
  (commands on the host, as root), `repository` (a code change in the container's linked GitHub
  repository).
- **Two texts** (owner):
  - `summary`: short and readable, for the administrator to decide on. What will be done, to
    what, and what it should achieve.
  - `prompt`: detailed instructions for a second agent, the executor, which performs the fix.
- **The prompt is shown**, collapsed under the summary (owner agreed), and can be edited before
  approval. An edited prompt is marked as edited.
- **The target is not chosen by the model.** It comes from the finding: a `container` fix acts
  on the finding's own container, a `repository` fix on the repository linked to that container,
  a `host` fix on the host. A finding about the host can only get a `host` fix.

Statuses: `proposed` → `approved` → `running` → `done` or `failed`; `proposed` → `rejected`;
`running` → `stopped`.

## Two agents

- **The investigator** is today's agent with the same read-only tools. Its report gains an
  optional fix (kind, summary, prompt) per finding, and its instructions change to say so (today
  they say the administrator carries a fix out). A finding without one has a "Propose a fix"
  button: a separate short run, about that one finding, whose only output is a fix or "none".
- **The executor** runs only for an approved fix. It gets the fix's prompt, the finding, the
  read-only tools (to check its work), and the action tools of the fix's kind and nothing else:

  | Kind | Action tools | Limited to |
  |---|---|---|
  | `container` | `container_action(action)`: start, stop, restart | the fix's container; no name parameter |
  | `host` | `host_command(command)` | nothing: root on the host |
  | `repository` | `repo_write_file(file, content)`, `repo_open_pull_request(title, body)` | the fix's repository; a new branch and one pull request, never the default branch |

- **Freedom after approval** (owner): one approval; the executor then works freely inside the
  fix's target. Limits: 15 action calls, 10 minutes, 60 seconds per host command, and a Stop
  button. Chat stays read-only.
- **Everything is recorded.** Each action call is a step on the fix: the tool, its input, its
  output (redacted and cut like a log), and whether it succeeded. The executor ends with a short
  report of what it did and whether it worked.
- A fix never closes its finding. A rule's finding resolves when the signal clears, as today.
- **Vegapunk's own container is a special case** (owner): it is never the target of a
  `container` fix, because stopping or restarting it would kill the executor mid-fix. A
  `repository` fix against Vegapunk's own repository is allowed, which is how the agent can
  propose changes to itself. Deploying a merged change stays manual (owner).

## How it reaches things

- **Containers:** the Docker socket already allows it. A new module `host/actions.py` holds the
  three actions; `host/docker.py` stays read-only and its pin test stays.
- **The host** (owner: the whole container runs as root, kept simple for a development box):
  `compose.yaml` gains `privileged: true`, `pid: host` and `user: "0"`, and a host command runs
  as `nsenter -t 1 -m -u -i -n -p -- sh -c <command>`. Checked on the owner's Docker Desktop on
  2026-12-01: this gives a root shell in Docker's Linux VM (not on the Mac). When the container
  is not privileged, a `host` fix cannot be approved and the page says why.
- **GitHub:** a new module `github/write.py` creates a branch, writes files and opens a pull
  request through the API, to `api.github.com` only. `github/client.py` stays read-only. The
  token needs write access to Contents and Pull requests; without it a `repository` fix cannot
  be approved and the page says why.
- **Later** (owner): host actions move to a dedicated daemon installed on the host. Host
  commands therefore go through one small interface (`HostShell.run(command, timeout)`), so the
  daemon replaces one implementation.

## Storage (migration 0017)

- `fixes`: id, finding_id (cascade), kind, target, summary, prompt, prompt_edited, status,
  report, pull_request_url, created_at, decided_at, started_at, finished_at. Unique live fix per
  finding.
- `fix_steps`: fix_id (cascade), position, at, tool, input, output, ok.

`findings.suggested_fix` stays: it is the words a finding has when there is no fix.

## API

- `GET /api/findings/{id}` adds `fix` (the newest one, with its steps).
- `POST /api/findings/{id}/fix`: ask the investigator for a fix.
- `PUT /api/fixes/{id}`: edit the prompt while proposed.
- `POST /api/fixes/{id}/approve`, `/reject`, `/stop`.

All need the signed-in admin and the request header, like every other POST.

## Screen

Finding detail gains a Fix section: the kind and target, the summary, the prompt collapsed
("What the agent will be told"), Approve and Reject. While running: the steps as they happen and
Stop. Afterwards: the report, the steps, and a link to the pull request if there is one. Each
control carries a hint saying what it does, including that a host fix runs as root.

## Order of work, one PR each

1. The fix entity, storage, API, the Fix section, the executor, and `container` fixes.
2. `host` fixes: the compose change and the root shell.
3. `repository` fixes: pull requests.

Already done ahead of this (2026-12-01): the setup token, so a stranger cannot create the admin
account on a fresh install and then approve root commands.

## Details settled after a builder's read (author's calls)

- **A fix and its finding.** Re-investigating a finding leaves its fix alone. Approve is refused
  unless the finding is open. A fix is history: `fixes.finding_id` is set to NULL, not cascaded,
  when the finding is pruned, the fix keeps a copy of the finding's title, and fixes are pruned
  90 days after they end, like findings.
- **"Propose a fix"** shares the investigation lock (one model run at a time) but does not count
  against the 20 a day or the cooldown: the administrator asked for it.
- **The target container** is stored by Docker id when the fix is proposed. Approve is refused
  if that container has been recreated or removed since. Vegapunk finds its own container id at
  startup and never accepts it as a target.
- **Running.** The executor is a background task like a chat answer: it survives the browser
  leaving. Stop cancels it and kills a host command that is still running. A fix found `running`
  at startup is marked failed, "interrupted", the way investigations are.
- **Limits.** Only action calls count towards the 15; read calls have their own cap of 20. The
  10 minutes is one timeout around the whole run.
- **Can it be approved?** The API says, per fix, whether it can be and why not: `host` needs the
  container to be root and able to enter the host (probed once at startup); `repository` needs
  the token to have push rights on that repository (GitHub reports it with the repository).
  Fixes do not work behind `compose.socket-proxy.yaml`, which blocks changes; the docs will say so.
- **Repository changes.** The branch is `vegapunk/fix-<id>`. Text files up to 400,000 bytes, no
  deletes in this version. The executor's read tools read its own branch. A failed run leaves
  the branch, and the report says so.
- **Redaction.** A step's output is redacted before the model sees it and before it is stored. A
  prompt the administrator edited is redacted when it is sent.
- **The screen** re-reads the fix every 2 seconds while it runs.
- **Root** comes from `user: "0"` in `compose.yaml` only; the image is unchanged.

## Known disagreements, deferred by the owner

Recorded so they are fixed later, not forgotten. The owner chose the simple version for now
because this runs on a development box. **Decided 2026-12-03, building host fixes: all four
kept as they are** (Vegapunk itself root, on by default, the prompt approved once, no password
again). They are stated as accepted risks in `docs/host-fixes.md` and `SECURITY.md`; plan
`docs/plans/2026-12-03-host-fixes.md`.

1. **The web server runs as root on the host.** Any bug in the server, or in code that parses
   container data, is root on the host, all the time and not only during a fix. Better: keep the
   server unprivileged and run a small root executor beside it that accepts only "run this
   command for this approved fix". That process is the planned host daemon.
2. **Privileged is the default.** Anyone who updates gets a root-capable container without
   choosing it. Better: an override file like `compose.socket-proxy.yaml`, and a permission
   level in Settings that defaults to observe only (observe only / ask first / auto-fix, as
   `AGENTS.md` already plans).
3. **The prompt comes from an agent that reads untrusted text.** Container logs and GitHub
   issues can mislead the investigator, so a prompt can differ from its summary, and the prompt
   is what runs. Showing the prompt is the only guard today. For a `host` fix nothing limits the
   executor but the prompt, the limits above and Stop. Better, later: show the exact commands
   before they run, or confirm each one.
4. **Approval is one click from a signed-in session.** Better, later: ask for the password again
   before a `host` fix.

## Not in this work

Automatic fixes without approval, fixes from chat, more than one host, and rollback of a fix.
