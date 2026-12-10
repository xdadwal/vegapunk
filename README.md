# Vegapunk

[![CI](https://github.com/xdadwal/vegapunk/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/xdadwal/vegapunk/actions/workflows/ci.yml?query=branch%3Amain)
[![License: MIT](https://img.shields.io/github/license/xdadwal/vegapunk)](LICENSE)
[![Release](https://img.shields.io/github/v/release/xdadwal/vegapunk?include_prereleases&sort=semver)](https://github.com/xdadwal/vegapunk/releases)

An open-source tool for managing a homelab host and its services.

> **Status:** 0.1.0, the first release. It watches and reports, and changes nothing on your host unless you approve a fix. Tested on Docker Desktop for macOS so far; Linux is the target but not yet verified. Expect things to change.

## Overview

Vegapunk is a single server that runs on your homelab host. It periodically captures data about the host and the containers running on it, and gives you a web interface to view them.

**What it is:**

- A web interface for one host: its CPU, memory and storage, and each container's status, restarts, CPU and memory, with history for trends.
- An agent that watches that data, raises findings (a diagnosis with the evidence behind it and a suggested fix in words), and answers your questions in a chat. It uses an AI provider you choose.
- One container on the host it watches, with the host's Docker socket mounted, and the host's `/proc`, `/sys` and `/` mounted read-only for host detail (optional; see [SECURITY.md](SECURITY.md#the-host-mounts)). There is no separate agent to install.

**What it isn't (yet):**

- It changes nothing by itself. The one exception is a fix you approve: the agent then starts, stops, restarts or updates that container, frees Docker's disk space, or runs shell commands on the host as your user (root only for a command you approve one by one). Vegapunk itself does not run as root; [docs/host-fixes.md](docs/host-fixes.md) says how host commands work and what they can't protect against.
- It watches one host, the one it runs on, and Docker containers only, with one admin account.

## Screenshots

![A 24-second tour of Vegapunk: the Overview, a restarting container, the finding the agent raised about it, and the agent answering a follow-up question from the container's logs](docs/images/demo.gif)

*A short tour of a demo instance. The wait for the agent's answer is shortened.*

![The Overview page: the host's CPU, memory and storage, and one finding that needs attention](docs/images/overview.png)

| | |
|---|---|
| ![The Findings page with one open finding, the agent's diagnosis of a restarting container](docs/images/findings.png) | ![A finding about a container that keeps restarting, with its diagnosis, the log lines cited as evidence and a suggested fix](docs/images/finding-detail.png) |
| **Findings** the agent raised, by status. | **A finding**: diagnosis, evidence and a suggested fix in words. |
| ![The Agent chat answering why a container keeps restarting, after reading its details and logs](docs/images/agent.png) | ![The Containers page listing nine containers with their image, CPU, memory, restarts and status](docs/images/containers.png) |
| **The agent** answering a question from the container's logs. | **Containers** with their status, usage and restarts. |

Screenshots are from a demo instance with sample containers; the agent answer is a real answer from a local model (Gemma), and the findings are sample data.

## Quick start

You need Docker with Compose.

```sh
git clone https://github.com/xdadwal/vegapunk.git
cd vegapunk
sh scripts/setup.sh
```

The script pulls the published image of the version you cloned (`ghcr.io/xdadwal/vegapunk`, for amd64; on another platform, such as arm64, and when it can't pull, it builds from the folder, as it does when the folder isn't a release's code, and `--build` always builds), starts Vegapunk, waits until it is healthy, and prints the address and a **setup token**. Open http://localhost:8000, create the admin account with that token, and add an AI provider (or skip it for now). If port 8000 is taken, run `VEGAPUNK_PORT=8080 sh scripts/setup.sh`. To upgrade later: `git pull && sh scripts/setup.sh`. Behind a reverse proxy, give Vegapunk a hostname of its own (such as `vegapunk.home.example`), not a port beside other web apps on one hostname.

**Next: [Using Vegapunk](docs/guide/README.md)**, walkthroughs of the web interface: getting started, handling a finding, approving a fix, chatting with the agent, and Settings.

### With a coding agent

Paste this into Claude Code, Codex or another coding agent, in an empty folder:

```text
Set up Vegapunk (https://github.com/xdadwal/vegapunk) on this machine. If this folder is not
already a clone of it, clone it here first. Then follow docs/agent-setup.md in the repository
exactly: run its checks, start Vegapunk with scripts/setup.sh, and tell me the address and the
setup token it prints. Ask me before changing compose.yaml, and don't ask me for an AI API key:
I'll enter that in the browser.
```

[docs/agent-setup.md](docs/agent-setup.md) is what the agent follows: the checks, the rules it keeps (it never handles your API key or password, and doesn't change the security settings unless you ask), and what to do when something fails.

### More

- [Using Vegapunk](docs/guide/README.md): walkthroughs of every screen, task by task.
- [Install guide](docs/install.md): configuration, backups, upgrading, uninstalling and troubleshooting.
- [Security](SECURITY.md): what Vegapunk can reach, what it protects, and how to report a problem.
- [Host fixes](docs/host-fixes.md), the optional [read-only socket proxy](docs/socket-proxy.md), [evals](docs/evals.md), and [read access for coding agents](docs/mcp.md) over MCP.
- [All documentation](docs/README.md), for users and for contributors.

## The agent

Vegapunk has an agent you can ask about your host: "Is anything wrong right now?", "Why is a container restarting?". It answers by reading what Vegapunk has captured, plus a container's live logs. **In chat it only reads. It can't start, stop or change anything.**

It runs on your own AI provider. After you create the admin account, Vegapunk asks for one; you can skip that and add it later in Settings.

- **Which provider.** Any server that speaks the OpenAI API: OpenAI itself, OpenRouter, or a local server such as Ollama or vLLM. Enter its base URL, an API key if it needs one, and a model. "Test connection" lists the models the server offers; Vegapunk keeps that list so you can pick from it later, and "Refresh" fetches it again. "Other…" takes a model the server does not list.
  - OpenAI: base URL `https://api.openai.com/v1`.
  - Ollama on the same machine: base URL `http://host.docker.internal:11434/v1`, no key needed. (Ollama must listen on an address the container can reach; by default it listens only on `127.0.0.1`, so start it with `OLLAMA_HOST=0.0.0.0`.)
- **What is sent to the provider.** Your questions, what the agent reads to answer them (container names, images, state, CPU and memory; the host's load, filesystems with their mount points and devices, disk and network rates and temperatures), and log lines with secrets such as passwords, tokens, keys, private keys and credentials in URLs replaced by `[redacted]`. Redaction is best effort: it catches common shapes of secret, not every possible one, so don't point the agent at a provider you don't trust with your logs. Docker's container details include each container's environment variables. Vegapunk reads them in memory with the rest, but never stores, shows or sends them. Your edits to the agent's prompts (Settings > Prompts) go to the provider too.
- **Where the API key is kept.** Encrypted in Vegapunk's database, with the encryption key in `secret.key` beside it in the data volume. That keeps the key out of a copied database or backup. It does not protect against someone who can read the whole data volume, because the key and the data sit side by side. A saved key is only ever sent to the base URL it was saved for.
- **GitHub (optional).** Link repositories in Settings, under GitHub, to see each container's repository and its latest release, and to let the agent read that repository's releases, issues and code when it answers or investigates. What it reads goes to your AI provider. Vegapunk only reads from `api.github.com`; a token is needed only for private repositories. [SECURITY.md](SECURITY.md#github) has the details.
- **Good to know.** Limits (turns, lookups, message length, how long data is kept) are under Settings > Limits, and what the agent is told for each task is under Settings > Prompts. After the first answer in a new chat, Vegapunk asks the provider for a short title, sending the start of the question and answer. An answer keeps going if you leave the page; Stop cancels it. If the key stops working, the chat pauses and says so; monitoring goes on.

## Findings

The agent looks for problems on its own, in two ways. A daily check (02:00 UTC by default, any half hour you choose in Settings) asks your AI provider to review every container and the host. When a simple rule fires (a restart loop, a memory kill, a container that stopped with an error or is unhealthy, sustained high CPU or memory, filling storage, a temperature sensor past its own limit) its finding appears at once, with no AI provider needed; the agent then investigates and fills in the diagnosis, or says why it couldn't, at most 100 times a day by default. Both send container logs and metrics to your AI provider. You can turn the daily check and investigation off separately in Settings, under Checks.

Each finding has a diagnosis, the evidence it cites and a suggested fix in words. You can mark a finding as reviewed, with a reason the agent reads later. A finding can carry a fix: the agent proposes it, you read exactly what the agent will be told and approve it or say Not now, and Vegapunk then checks the problem stays gone. Secrets are redacted from logs before they are sent, but redaction is best effort and does not catch every possible secret. The [guide](docs/guide/findings.md) walks through a finding and a [fix](docs/guide/fixes.md).

## Development

You need [uv](https://docs.astral.sh/uv/) and Node.js 24. `make setup` installs everything, `make backend` and `make frontend` run the two dev servers, and `make check` runs what CI runs. [docs/development.md](docs/development.md) covers the code layout, tests and how to add to Vegapunk; coding agents also read [AGENTS.md](AGENTS.md).

## Contributing

Contributions, ideas and bug reports are welcome. Vegapunk has one maintainer, so help of any size counts: running it on Linux and reporting back, trying it with your AI provider, fixing docs, adding tests.

- [CONTRIBUTING.md](CONTRIBUTING.md): how to help, the first-version scope, and what a pull request needs.
- [docs/development.md](docs/development.md): setting up, running the tests and finding your way around the code.
- [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md): how we treat each other.
- [SUPPORT.md](SUPPORT.md): where to ask questions and how to report a bug.
- [Discussions](https://github.com/xdadwal/vegapunk/discussions): questions, ideas and sharing your setup.
- [GOVERNANCE.md](GOVERNANCE.md) and [MAINTAINERS.md](MAINTAINERS.md): how decisions are made and who maintains Vegapunk.

## Project status and roadmap

Vegapunk 0.1.0 is the first version, on one Docker host. The [roadmap](docs/plans/roadmap.md) shows how it was built and what comes next (repository fixes). What changed is in the [changelog](CHANGELOG.md), and what is known to be wrong or unverified (including Linux) is in [known issues](docs/known-issues.md).

## License

Released under the [MIT License](LICENSE). The image also bundles fonts, icons and libraries under their own licenses (IBM Plex under the SIL Open Font License, Lucide under ISC, and others): see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
