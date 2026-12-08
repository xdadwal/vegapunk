# Using Vegapunk

Walkthroughs for the web interface, one task per page. Each says what to click, what you see, and what Vegapunk does meanwhile. To install Vegapunk first, see the [install guide](../install.md).

| Page | What you do there |
|---|---|
| [Getting started](getting-started.md) | Create the admin account, connect an AI provider, and look around the Overview, Host and Containers screens. |
| [Findings](findings.md) | Handle your first finding: where findings come from, what the agent's badges mean, and marking one reviewed with a reason. |
| [Fixes](fixes.md) | Ask for a fix, read it, approve it or say Not now, watch it run, roll an update back, and approve a host fix that needs root. |
| [Chat with the agent](chat.md) | Ask the agent a question, chat about a finding, a container or the host, find old chats in History, and read Chat details. |
| [Settings](settings.md) | The five Settings tabs (AI provider, Checks, GitHub, Limits, Prompts), the settings file, and your Profile. |
| [Troubleshooting](troubleshooting.md) | Where to look when something doesn't work. |

## Good to know

- Every time in Vegapunk is UTC: on every screen, in the agent's answers and in host command output.
- Vegapunk changes nothing on your host unless you approve a fix. Chat, the daily check and investigations only read.
- The agent can be wrong. Check its diagnosis and suggested fix against the evidence it cites.
- What Vegapunk can reach and what it sends to your AI provider is in [SECURITY.md](../../SECURITY.md).
