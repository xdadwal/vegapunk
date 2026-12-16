# Documentation

Everything about Vegapunk beyond the [README](../README.md), by who it is for.

## Using Vegapunk

- [Install guide](install.md): what you need, installing, configuration, the settings file, backups, upgrading, uninstalling and troubleshooting.
- [Setting up with a coding agent](agent-setup.md): the runbook a coding agent follows to install Vegapunk for you, and the prompt to give it.
- [Using Vegapunk](guide/README.md): walkthroughs of the web interface.
  - [Getting started](guide/getting-started.md): the admin account, the AI provider, a first look around.
  - [Findings](guide/findings.md): where findings come from and how to handle one.
  - [Fixes](guide/fixes.md): proposing, approving, verifying and rolling back fixes, and root commands.
  - [Chat with the agent](guide/chat.md): asking questions, chats about a subject, History and Chat details.
  - [Settings](guide/settings.md): each Settings tab, prompts, GitHub, access tokens and your profile.
  - [Troubleshooting](guide/troubleshooting.md): where to look when something doesn't work.
- [Read access for coding agents (MCP)](mcp.md): letting Claude Code, Codex or another agent read findings, runs, fixes and chats with an access token.
- [Web search](web-search.md): letting the agent search the web through your own SearXNG, and the rules for which pages it may open.
- [Trace export](tracing.md): sending each agent run as an OpenTelemetry trace to Langfuse or another platform, and what the traces carry.
- [Host fixes](host-fixes.md): how commands run on the host as your user, root by approval, and what that can't protect against.
- [Read-only socket proxy](socket-proxy.md): an optional proxy in front of Docker, and what it does and doesn't prevent.
- [Evals](evals.md): replaying known problems against your AI provider to score a prompt or a model.
- [Known issues](known-issues.md): what is wrong, unverified or deliberately limited.
- [Security](../SECURITY.md): what Vegapunk can reach, what it protects, and how to report a vulnerability.
- [Getting help](../SUPPORT.md): where to ask and what to put in a bug report.
- [Changelog](../CHANGELOG.md): what changed in each version.

## Working on Vegapunk

- [Contributing](../CONTRIBUTING.md): how to help, the first-version scope, and what a pull request needs.
- [Developing Vegapunk](development.md): the code layout, running it locally, tests and common changes.
- [AGENTS.md](../AGENTS.md): the full set of decisions and conventions, written for coding agents and people alike.
- [Releasing](releasing.md): how a release is cut.
- [Design system](design/brand-book.md): the brand book and reference copies of the design system the web interface follows.
- [Plans](plans/): design and build plans, including the [roadmap](plans/roadmap.md).
- [Screenshots](images/README.md): how the screenshots and the demo are made.
- [Governance](../GOVERNANCE.md), [Maintainers](../MAINTAINERS.md) and the [Code of Conduct](../CODE_OF_CONDUCT.md).
- [Third-party notices](../THIRD_PARTY_NOTICES.md): what the built image bundles under its own license.
