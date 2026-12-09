# Getting started

From a fresh install to a first look around: about five minutes. You need Vegapunk running (see the [install guide](../install.md)) and, for the agent, the base URL and API key of an AI provider. The provider is optional: monitoring works without one.

## Create the admin account

1. Open Vegapunk in your browser: http://localhost:8000, or the address `scripts/setup.sh` printed.
2. You see **Set up your control room**. Fill in:
   - **Setup token**: the token `setup.sh` printed. If you've lost it, run `docker logs vegapunk 2>&1 | grep "Setup token"`. A restart before you create the account prints a new one, and the old one stops working.
   - **Username**: 1 to 32 lowercase letters, numbers, dashes or underscores.
   - **Password** and **Confirm password**: at least 10 characters.
3. Click **Create account**. You are signed in. There is only this one account.

## Connect an AI provider

Next you see **Connect an AI provider**. The agent uses it to investigate findings, run the daily check, propose fixes and answer your questions.

1. **Base URL**: any server that speaks the OpenAI API. For example `https://api.openai.com/v1` for OpenAI, or `http://host.docker.internal:11434/v1` for Ollama on the same machine (no key; Ollama must listen beyond `127.0.0.1`). The [install guide](../install.md#first-sign-in-and-the-ai-provider) lists more.
2. **API key**, if your server needs one. It is stored encrypted and never shown again in full.
3. Click **Test connection**. Vegapunk checks the server answers, lists its models, and measures whether the model's thinking can be changed: a few short requests, about 2,000 tokens.
4. Pick a **Model** from the list. **Other…** takes a name the server didn't list.
5. Click **Save and continue**.

Not ready? Click **Skip, use Vegapunk without the agent**. You can add the provider later under Settings, on the AI provider tab ([Settings](settings.md)).

What is sent to the provider, and how secrets are redacted first, is in the [README](../../README.md#the-agent) and [SECURITY.md](../../SECURITY.md#what-reaches-the-ai-provider).

## Look around

The sidebar has **Overview**, **Agent**, **Host**, **Containers** and **Findings**. Your account, at its foot, has **Profile**, **Settings** and **Sign out**.

1. **Overview.** Right after the first start it says "Nothing to show yet" for a few seconds while Vegapunk captures for the first time. Then you see five cards: Hosts online, Containers running, Average CPU, Memory used and Storage used. CPU appears after the second capture, because it is worked out from the change between two readings. Vegapunk reads the host every 30 seconds by default.
2. **Needs attention**, under the cards, has three tabs: Findings, Hosts and Containers. "All clear" means there is nothing in that tab.
3. **Host** shows the machine Vegapunk runs on: its facts (System and Hardware), then CPU and memory, Storage (each filesystem with a usage bar, disk reads and writes), Network and Temperature (the CPU's sensor, or the hottest when the host has no CPU sensor; the agent's Running hot check still watches every sensor). The range tabs above the charts go from **1 h** to **30 d**. Click the pencil beside the name to give the host a name of your own: Enter saves, Escape cancels.
4. **Containers** lists every container with its status, CPU, memory and restarts. Search by name or image, or filter by Status. Click a name to open its page: CPU, Memory used, Restarts (with how many were in the last 24 hours) and Uptime, or Stopped for a container that isn't running, then charts of CPU, memory, disk and network.
5. **Ask agent**, on the host's and each container's page, opens a chat about it. See [Chat with the agent](chat.md).

Filters, sort, page and chart range are kept in the address, so Back from a row returns you to the list as you left it, and you can bookmark a filtered view.

## Good to know

- **On Docker Desktop** (Mac or Windows), the Host screen describes Docker's Linux VM, not your computer: its name is `docker-desktop`, and Storage can be larger than your real disk. Container figures are real. See [known issue 1](../known-issues.md#1-docker-desktop-reports-the-docker-vm-not-the-machine).
- **Container CPU** is a share of the whole host, so it reads lower than `docker stats` on a machine with many cores.
- **Logs are not collected.** The agent reads a container's logs live from Docker when it needs them.
- **Forgot your password?** Run `docker exec -it vegapunk python -m vegapunk reset-password` on the host.
- **Change your details or password** on **Profile**. It also shows your sign-ins and can sign out every other browser.

Next: [handle your first finding](findings.md).
