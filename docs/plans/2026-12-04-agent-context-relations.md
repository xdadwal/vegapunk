# Agent context, part 2: related containers, setup, your notes, releases, and after "not verified"

Written 2026-12-04 at the owner's request, as a separate plan from `docs/plans/2026-12-03-agent-context-history.md` (part 1), to be built separately and after it. Containers only; the host comes later. This is a design to agree on: each item ends with the questions for the owner, and a build plan is written once they are answered.

## Why

Part 1 gives each run what Vegapunk already knows about one finding or one container. Five gaps remain that it doesn't cover, because they need data Vegapunk reads but doesn't keep, something only the administrator knows, or a change to the workflow:

| # | Gap | Effect today |
|---|---|---|
| D | Nothing says which containers belong together | `web` restarting because `db` is out of memory looks like two unrelated problems; the agent may restart `web` |
| E | The container's setup is not visible to the agent | "Missing config", a wrong volume or a failing health check is guessed from logs alone |
| F | What the administrator explains in chat never reaches checks or investigations | Told once that a container idles at 100% CPU, the next investigation doesn't know it |
| G | The agent isn't told a container's linked repository or newer release | It must think to call `repo_info` before suggesting an update |
| H | A fix that is "not verified" leads nowhere | The finding stays open with its old diagnosis; the administrator must notice and click "Propose a fix" |

## Shared rules (as part 1)

- Containers only; read-only on the Docker side (`host/docker.py` unchanged: its `list_containers` already returns each container's full inspect data, so D and E need no new Docker call).
- Everything that reaches the model is redacted, cut, between random markers and marked as data. Values that can hold secrets (environment values, labels' values beyond the Compose ones, health-check commands) are left out or redacted.
- Each addition has a fixed cap and is left out when empty, so a container with nothing to say costs nothing (part 1's token budget applies).
- No new settings unless the owner asks; sizes are constants.

---

## D. Related containers

**What:** capture each container's Docker Compose project, service and `depends_on` from its labels (`com.docker.compose.project`, `com.docker.compose.service`, `com.docker.compose.depends_on`), which Docker already returns with every listing. Store them on `containers` (new nullable columns, one migration).

**Use:**
- `container_details` adds `compose_project`, `compose_service`, `depends_on` (names) and `related` (the other current containers of the same project).
- An investigation's prompt adds one line per related container that has an open finding: name, rule or "daily check", status, since. No titles or diagnoses (model text), at most 5 lines.
- Part 1's "never across containers" rule is relaxed only for this: same Compose project, and only those fields.

**Cost:** a few lines when a related container has an open finding; nothing otherwise.

**For the owner:**
1. Containers not started by Compose have no project. Relate them by shared Docker network as well, or Compose only? (Recommended: Compose only; networks are often shared by unrelated containers, such as a reverse proxy's.)

## E. Container setup

**What:** from the same inspect data, keep: image reference and tag, restart policy, mounts (type, source, destination, read-only), published ports, the health check's command and timing, and the **names** of environment variables (never their values). Stored when they change (a `container_setup` table keyed by Docker id, or columns on `containers`), not on every capture.

**Use:** `container_details` adds a `setup` object. Mount sources, the health-check command and variable names go through `redact` (a health check can carry a token in a URL); values of environment variables are never read into Vegapunk's records.

**Cost:** only when the agent asks for the details; nothing in the prompt.

**For the owner:**
1. Is showing environment variable **names** acceptable? (Names like `DATABASE_URL` help a "missing config" diagnosis; names are rarely secret, and values are never kept.)
2. Should the Container detail screen show the setup too? (Not needed for the agent; it would be a UI addition.)

## F. Your notes for the agent, per container

**What:** an optional "Notes for the agent" field on Container detail, written by the administrator (for example: "Backup job: stops every night at 2 AM on purpose." or "Idles at high CPU while transcoding."). At most 1,000 characters, stored by container **name** (like `container_repos`) so it survives the container being recreated. One migration.

**Use:** every run about that container (investigation, proposal, executor, chat about it or its finding) gets the note between markers, labelled as the administrator's words. The daily check gets each container's note cut to one line (at most 200 characters, at most 20 containers).

**Cost:** only for containers with a note.

**For the owner:**
1. Should chat be able to suggest a note ("Save this as a note for `web`?"), with you confirming it, or only typed by you? (Recommended: typed by you first; a suggestion is a later step.)
2. Should a note also keep the rules quiet (for example, "stops nightly" silencing `container_down` for that container)? (Recommended: no, not in this plan: notes inform the agent; silencing a rule is a separate, explicit setting.)

## G. Linked repository and release

**What:** when a container is linked to a GitHub repository, its prompt sections (investigation, proposal, executor, chat about it) add one line: "Linked to `owner/name`; running `1.2.0`; latest release `1.4.0` (12 Nov)." from what `github/` already stores (`update_state`). Nothing when not linked or when the tag isn't a version number.

**Cost:** one line, only for linked containers.

**For the owner:** none expected; it uses data the Containers screen already shows.

## H. After "not verified"

**What:** when a fix ends `not_verified` (its rule fired again, or never cleared), the finding's agent state goes back to `waiting` with a note ("The fix didn't hold; looking again."), so the runner investigates it again. With part 1, that investigation sees the fix that didn't hold, its steps and your reasons, and can propose a different fix (a finding that already had a fix gets its next one only from "Propose a fix" today; this would allow one from this re-investigation, at most once per fix).

**Limits:** counts towards the daily cap of investigations and the cooldown like any investigation; at most one re-investigation per fix; never when the investigations switch is off; never after a rollback (you decided).

**Cost:** one investigation per fix that didn't hold.

**For the owner:**
1. Look again automatically, or only offer a "Look again" button on the finding? (Recommended: automatically, within the cap; that is the loop this whole effort is closing.)
2. Should that re-investigation be allowed to propose a new fix, or only update the diagnosis? (Recommended: propose, at most once per fix that didn't hold; it still waits for approval, or for Auto-fix's start/restart rule.)

---

## Order and size

Suggested order: G (small, no migration) → F (one migration, one field) → D (one migration, capture change) → E (capture and a new table) → H (workflow change; most useful once part 1 is in). Each is its own task with its own tests; D and E share the capture change and can be built together.

## Not in this plan

- The host (findings about `host`, host fixes): later.
- Daily-check findings that are never resolved or verified by the code: separate, if wanted.
- Anything that lets the agent change a note, a link or a setting on its own.
