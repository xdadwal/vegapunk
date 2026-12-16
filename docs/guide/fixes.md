# Fix a problem

A fix is the one way Vegapunk changes anything on your host. The agent proposes it; nothing runs until you approve it. There are three kinds you can approve:

- **Container**: start, stop, restart or update the finding's own container.
- **Docker**: free Docker's disk space (dangling images or the build cache).
- **Host**: run shell commands on the host as your user, and as root only for a command you approve yourself.

Repository fixes can be proposed and read, but not approved in this version.

## Get a fix

1. Open a finding (see [Findings](findings.md)). The **Fix** panel sits under **Suggested fix**.
2. If the investigation proposed one, it is already there. If not, click **Propose a fix**. "The agent is working on a fix." shows while it thinks; the fix appears when it's done.

An investigation proposes a fix only for a finding that has never had one. After a fix is rejected or ends, **Propose a fix** asks for another while the finding is open.

## Read it, then approve it

1. The panel asks a question: "Apply this fix to `web`?", "Clean up Docker's disk space?" or "Run this fix on the host?". Under it are the fix's summary, the agent permission level's line, and what approving will do.
2. Open **What the agent will be told**. This prompt is what the executor follows, not the summary. It was written by an agent that read container logs, which anyone with a container can write to, so read it. You can change it: edit the **Prompt** and click **Save prompt** ("Edited by you" shows). Approval waits until the edit is saved.
3. If a warning says **Same as an earlier fix that failed** (or was rolled back, wasn't verified, or you rejected), check what is different this time. It never blocks you.
4. Click **Apply fix to** *target* to approve it. Or click **Not now**: a dialog asks **Why? (optional)**, which the agent reads in later runs, and **Reject the fix for** *target* closes it. Nothing runs.

## Watch it run

1. The badge says **Running**. An executor agent reads with the same tools as chat and acts with one tool for the fix's kind. Each action is a step in the log on the card, with its output.
2. **Stop** ends it at any time, after a confirmation. An action already sent to Docker may still finish.
3. When it ends, the badge says **Done**, **Failed** or **Stopped**, with the agent's report and the steps. A container fix is done only if an action worked; a host fix, only if a command exited 0. When it finishes, the agent is also asked whether the change is in place: if it says **Not applied** (nothing changed, or every change was undone) or **Partly applied**, the fix ends **Failed**, with that and its reason above the report, even if a command exited 0. The Fix panel shows what the agent said.

By default a fix may take 15 actions, 50 reads and 20 minutes (Settings > Limits, Fixes). Only an action that actually ran counts: one that was refused, or sent to you for a decision, doesn't. The agent's steps run one at a time, in the order it asked for them. One fix runs at a time. A fix that used all its actions says so at the end of its report ("…so it may not have finished"), and the next fix proposed for the finding is told where it stopped.

## Check that it worked

When a fix ends Done and its finding came from a rule, Vegapunk watches the rule: "Vegapunk is watching the finding's signal for 5 minutes after it clears." The badge beside it then says:

- **Verified**: the signal stayed clear for 5 minutes.
- **Not verified**: it came back, or never cleared.
- **Check it yourself**: the finding was closed or removed before there was anything to watch.

When its finding came from the daily check, no rule watches the problem (it may only show under load), so the next daily checks judge the fix instead. The Fix panel says "Waiting for the next daily checks (1 of 3)" and, under it, what the latest daily check said. Each daily check looks for the problem since the fix ended, then the badge says:

- **Verified**: a daily check saw that the problem is gone.
- **Not verified**: a daily check saw the problem again.
- **Not seen**: the problem didn't come up in 3 daily checks (or no daily check judged the fix within 4 days, for example because the daily check is off), so nothing shows whether the fix held. Check it yourself if it comes back.
- **Check it yourself**: you marked the finding as reviewed before the daily checks judged the fix.

A check you start with **Run check now** may say Verified or Not verified, but doesn't count towards the 3.

## Roll an update back

An update pulls the newest image of the container's own tag and recreates it with the same settings. The old container is kept, stopped, as `<name>.vegapunk-rollback-<fix>`.

- **Roll back** puts the old container back, after a confirmation.
- **Discard rollback** removes the kept copy; you can no longer roll back.
- Vegapunk removes the copy itself 24 hours after the fix is verified (or ends Not seen). A fix that wasn't verified keeps it until you decide, and one still waiting for the daily checks keeps it until they decide.

## Approve a fix that needs root

A host fix runs its commands as the user who installed Vegapunk. When a command needs root, the agent can only ask for it.

1. After the agent ends, the badge says **Waiting for you: 2 commands**, and the first thing under **Fix** is the list of commands, titled **2 commands need root** (or **2 commands wait for you** when some run as your user), with "On *host*. The fix paused here, and nothing runs until you choose." Each row shows its number, the command exactly as it will run, and the agent's reason; a command that runs as your user says "Runs as *user*", and one that starts in a folder says "Starts in *folder*".
2. Read each command. On any row you can:
   - **Edit**: change the command first; it runs exactly what you type, and the row is marked "edited". **Undo edits** goes back to the agent's.
   - **Skip**: nothing runs for it, at once. The agent's next proposal is told you skipped it.
3. Press the button in the list's footer, beside "Runs in order and stops at the first that fails.": **Run 2 commands as root** when any runs as root, **Run 2 commands** when all run as your user ("Run 1 command" for one).
4. A dialog, "Run 2 commands on *host*?", lists every command that will run, in order, as it will run (your edits included), each marked "as root" or as your user, and says how long each may take: up to 10 minutes as root, 60 seconds as your user. Confirm with the same words as the button.
5. The commands run one after another. The list is titled **Running 2 commands as root**, says "You can leave this page; they keep running.", the row at work says "Running…" and the others "Next" and "Waiting", and the footer's button says "Running 1 of 2…". **Stop** in the footer stops the command at work; the rest stay waiting.
6. If a command fails, the rest don't run: they stay listed, and the next row says so, for example "Command 1 failed: exit code 2. Check its output before running this one." Press the run button again to run the rest.
7. **Skip all**, in the footer while two or more wait, ends the sequence after you confirm ("Skip 2 commands"): nothing more runs, and the fix ends with what has run so far.

Once nothing is left to decide, the fix ends Done if a command you ran from a request exited 0. If none did, it ends Done only if the agent said the change was already in place (or wasn't asked) and one of its own commands exited 0; else Failed. A request nobody decides within 24 hours is skipped, and resolving or reviewing the finding skips the rest.

## The agent permission level

Set under Settings > Checks, **Agent permission level**:

- **Observe only**: the agent can propose fixes, but none can be approved.
- **Ask first** (the default): nothing changes until you approve each fix.
- **Auto-fix**: a container fix that only starts or restarts a container approves itself ("Approved by Auto-fix"), and its tool refuses anything else. Stopping, updating and cleaning up always ask. Host fixes always ask, and no level runs a root command for you.

## Good to know

- **Behind the [socket proxy](../socket-proxy.md)** no fix can run: the proxy refuses Docker changes and the helper container host commands need.
- **A host command can't be undone** by Vegapunk: host fixes have no rollback.
- **Vegapunk never targets its own container.**
- How host commands run, and what they can and can't protect against: [host-fixes.md](../host-fixes.md). The security side: [SECURITY.md](../../SECURITY.md#the-agent).
