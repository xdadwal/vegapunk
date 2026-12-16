# Handle your first finding

A finding is something Vegapunk noticed on your host: a container that crashed, memory that stays high, a disk filling up. It carries a diagnosis, the evidence behind it, and a suggested fix in words. This page walks through one from start to end.

## Where findings come from

**Rules**, checked every capture (every 30 seconds by default). When one fires, its finding appears at once, even with no AI provider:

| Finding | When |
|---|---|
| *name* keeps restarting | A container restarted 2 times within 5 minutes. |
| *name* ran out of memory | A container was killed for running out of memory. |
| *name* stopped with an error | A container exited with a code other than 0, 130, 137 or 143. |
| *name* is unhealthy | A running container's health check says unhealthy. |
| Host CPU has been high | The host's CPU stayed at 90% or more for 10 minutes. |
| *name* memory has been high | The host's memory, or a container's against its own limit, stayed at 90% or more for 10 minutes. |
| Storage is filling up | The host's disk, or one of its filesystems, is 90% full or more. |
| Host is running hot | A temperature sensor stayed at or above its own limit for 10 minutes. |

These numbers are the defaults; change them under Settings > Limits, in Problems. The agent then **investigates**: it reads the container's details, logs and metrics and fills in the diagnosis. By default at most 100 investigations a day, and one every 6 hours for the same container or the host.

**The daily check**: once a day, at 02:00 UTC by default, the agent reviews every container and the host and reports what it finds. **Run check now**, on Findings, starts one at once.

## Handle it

1. A finding shows up on **Overview**, under Needs attention, and on **Findings**, in the **Needs you** tab. A container's or the host's page shows its open findings at the top, each with **Review**.
2. Open it. The line under the title says what it is about, since when, and whether it was found by an investigation or by the scheduled check.
3. Look at the badge under **Diagnosis**. Until the agent has written one, it says where the agent is:
   - **Agent: looking into it**: it will look, or is looking now. The text says when, if it has to wait.
   - **Agent: not run**: no AI provider, the agent is switched off, or Investigation is off in Settings.
   - **Agent: couldn't look**: the investigation failed; the text says why.
   - **Agent: found no cause**: it looked and found nothing to blame.
4. Read the **Diagnosis**, then the **Evidence**. Log lines are lines the agent really read from the container's logs (Vegapunk checks each one), with secrets redacted. A line starting "Measured:" is Vegapunk's own measurement, not the model's.
5. Read the **Suggested fix**. Vegapunk changes nothing unless you approve a fix below it; see [Fixes](fixes.md).
6. Want to know more? Click **Ask agent** in the header. The chat is about this finding, and the agent is given the finding with every answer. See [Chat with the agent](chat.md).
7. Done with it? Click **Mark as reviewed**. A dialog asks **Why? (optional)**: one line, up to 200 characters, such as "Expected: nightly backup". The agent reads it in later runs about that container or the host. Click **Mark as reviewed** in the dialog, or press Enter.

The finding moves to **Reviewed**, and a fix still waiting for your approval is closed. The same problem raises no new finding for 24 hours, and after that only once it has cleared and come back.

## How findings end

- **Resolved**: a rule's finding resolves on its own once its signal has been clear for 30 minutes. If it fires again within 6 hours, the same finding reopens instead of a new one.
- **Reviewed**: you marked it. A finding from the daily check stays in Needs you until you do.
- Resolved and reviewed findings are kept 30 days by default (`capture.finding_keep`).

## Find findings

- The tabs **Needs you**, **Reviewed** and **Resolved** each show how many findings they hold.
- **Search by title or container** searches within the tab.
- **Subject** shows one container's findings, or the host's. "See all *n* open findings" on a container's or the host's page opens Findings with it set.
- A subject in the list, and in the line under a finding's title, links to its page: a container's own page, or **Host**. A container that has been removed, or Vegapunk's kept copy of one, has no page and shows as plain text.

## See what the agent did

**Agent runs**, at the foot of a finding, lists every investigation, fix proposal and fix about it. Open one to see its **Result**, the **Agent's notes**, its **Steps** grouped by what they read, and the **Raw log**. On Findings, **Recent system checks** lists the daily and on-demand checks the same way. A run still going refreshes every 2 seconds.

## Good to know

- **Investigations and the daily check send data to your AI provider**: container details, metrics and log lines (redacted, best effort). The daily check is one agent run that can make up to 60 requests.
- **Turn them off** separately under Settings > Checks: **Run a check every day** and **Investigation**. With Investigation off, findings still appear and resolve, without a diagnosis.
- **The agent can be wrong**, and its text can be bent by what a container writes to its logs. Check the diagnosis against the evidence.
- **A finding about the host from the daily check** is dropped if it has no log line to cite ([known issue 9](../known-issues.md#9-host-findings-from-the-daily-check-are-dropped)).

Next: [act on a finding with a fix](fixes.md).
