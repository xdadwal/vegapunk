# Security

Vegapunk runs on your own machine with access to your Docker host, so its security matters. This page says how to report a problem, what Vegapunk protects and what it does not, and how to run it safely.

## Supported versions

Vegapunk is pre-release. Only the latest release gets security fixes; today that is 0.1.0. Fixes are not backported to older versions.

## Reporting a vulnerability

Please do not open a public issue, pull request or discussion for a vulnerability.

Report it privately through GitHub: on the repository page, open the **Security** tab and choose **Report a vulnerability**. This is the only reporting channel the project uses. Include what you found, the version (`docker exec vegapunk python -m vegapunk version`), and the steps to reproduce it if you can.

Vegapunk is maintained in spare time. Reports are handled on a best-effort basis, with no guaranteed response time. You will hear back when the report has been read, and again when a fix is released.

## What Vegapunk protects and what it does not

### The Docker socket

- **The socket is full control of Docker.** Vegapunk reads Docker through the Docker socket mounted into its container. Whoever can use that socket can start any container, mount any folder of the host into it, and so act as root on the host. Mounting the socket read-only (`:ro`) does not change that.
- **Vegapunk reads, except for an approved fix.** Its Docker reads go through one module whose only operations are reads (ping, info, version, list containers, one-shot stats, logs); a test pins that list. The only changes are in a second module, `host/actions.py`, which can start, stop, restart or update one container (stop and restart wait 30 seconds before Docker kills it), roll an update back, remove the copy an update kept, and remove Docker's dangling images or build cache. It is reached only by an approved fix, or by Roll back and Discard rollback on a fix's card (see Fixes below). A third module, `host/shell.py`, starts the short-lived helper container a host command runs in (see Host fixes below). All of this is a promise made by Vegapunk's code: if someone found a way to make Vegapunk send other requests, the socket would carry them.
- **The optional [socket proxy](docs/socket-proxy.md)** narrows this. Vegapunk no longer gets the socket, and the proxy refuses every request that is not a `GET` or `HEAD` (so fixes, which need a `POST`, fail behind it) to the parts of the Docker API Vegapunk reads. It does not make access read-only in every sense: it still lets through reads of files inside any container, every container's details (which include its environment variables), and `GET /containers/<id>/attach/ws`, which can send input to a container started with its input open. The page lists exactly what it does and does not prevent.
- **The container runs as your user: not root, not privileged, with no host process list** (since 2026-12-04; before that it ran as root, privileged, with `pid: host`, since host fixes on 2026-12-03). `compose.yaml` runs it as `VEGAPUNK_UID`:`VEGAPUNK_GID`, which `scripts/setup.sh` sets to the user who ran it. It uses the Docker socket through the socket's group (`DOCKER_GID`). Root exists only in a short-lived helper container that Vegapunk starts through Docker for one host command; see Host fixes below and [docs/host-fixes.md](docs/host-fixes.md).

### The host mounts

- **The default install mounts the host's `/proc`, `/sys` and `/` into the container, read-only** (decided 2026-11-29). They are what the Host screen reads: load, each CPU core, swap, every filesystem, disk and network rates, temperatures.
- **What that exposes.** The web process can open any file on the host that is readable by everyone and by Vegapunk's user, and can see the list of the host's processes with their command lines. Nothing can be written through these mounts.
- **What Vegapunk actually reads.** One module (`backend/vegapunk/host/files.py`) reads a fixed list of files under `/proc` and `/sys` and asks each real filesystem for its size. It takes no path or name from a request or from the agent, so neither can choose a file to read; a test pins its methods. As with the Docker socket, this is a promise made by Vegapunk's code: if someone found a way to make Vegapunk read other paths, the mounts would allow it.
- **To do without them,** remove the three mount lines and `VEGAPUNK_HOST_ROOT` from `compose.yaml`. The totals on Overview (CPU, memory, storage) do not need them; the Host screen then shows only those.
- **Names read from the host** (mount points, devices, interfaces, sensor labels) are stored and shown. They are kept to printable characters and 120 characters.

### Signing in

- **One admin account.** There are no other users or roles. Creating it needs the setup token, a random value Vegapunk prints to its own output (`docker logs vegapunk`) each time it starts without an account, so someone who can reach the page but not the host cannot create the account first. The token is kept in memory only and dropped once the account exists. Anyone who can read the container's log can read it, and so can create the account.
- **Passwords** are at least 10 characters and are stored as argon2 hashes.
- **Sign-in lockout.** After 5 failed sign-ins within 15 minutes, sign-in is paused until 15 minutes after the first of those failures. The lockout is server-wide, not per address: anyone who can reach the sign-in page can lock the admin out for 15 minutes. It is not rate limiting of other requests. `python -m vegapunk reset-password` (run inside the container) sets a new password and clears the lockout.
- **Sessions.** The session cookie is a random token; the database keeps only its SHA-256 hash. A session lasts 30 days by default (`sign_in.session_lifetime`, Settings > Limits). Changing the password signs out every other session, and Profile can sign out every other session on its own.
- **Cookie flags.** The session cookie is `HttpOnly` and `SameSite=Lax`. It is marked `Secure` only when `VEGAPUNK_SECURE_COOKIES=1` is set, which you should do behind HTTPS.
- **Cross-site requests.** Every request under `/api` that isn't a `GET`, `HEAD` or `OPTIONS` (every POST, PUT, PATCH and DELETE) needs the header `X-Requested-With: vegapunk`, whatever its body, or it is refused with `403` before any route runs. A plain HTML form, a link or a frame cannot send that header, and no CORS is configured, so another site, including a sibling sub-domain, cannot make your browser change anything. Signing out is the one exception: it only ends the caller's own session.
- **Framing and other headers.** Every response carries `X-Frame-Options: DENY` and `Content-Security-Policy: frame-ancestors 'none'` (Vegapunk can't be shown inside another site's frame), `X-Content-Type-Options: nosniff` and `Referrer-Policy: same-origin`.
- **Give it a hostname of its own.** Browsers share cookies between ports of one hostname, so another web app at `home.example:3000` would receive the sign-in cookie of Vegapunk at `home.example:8000`. Use a hostname of its own, such as `vegapunk.home.example`.
- **No HTTPS of its own.** Vegapunk serves plain HTTP on port 8000. Compose publishes that port on every network interface of the host.

### Access tokens and /mcp

- **A second way in** (added 2026-12-09). Besides the web interface, Vegapunk answers coding agents over MCP at `/mcp`, with an access token made on Settings > Access. A token reads findings (with their evidence), agent runs (with their recorded tool results), fixes (with their steps and the commands they ran or asked for), chats (with the redacted log lines the agent read), the host and containers, the settings in effect and the prompts. It cannot change anything, cannot reach Docker or the host, and works on no `/api` route; the session cookie is never accepted at `/mcp`. See [docs/mcp.md](docs/mcp.md).
- **Never returned through it:** the AI provider's API key or its hint, the GitHub token, the password hash, sessions, the setup token, `secret.key`, access tokens or their hashes. A test runs every tool against a database holding each of them.
- **Tokens** are `vp_` and 32 random bytes, shown once, stored only as their SHA-256, with an expiry of 30 days, 90 days or none, and revocable at once. At most 10 work at a time. Each tool call is logged (token, tool, time) for `capture.run_keep`.
- **Wrong tokens:** after 5 within 15 minutes, the client's address gets `429` for wrong tokens until 15 minutes after the first; a working token is always accepted and clears the count. The count is in memory, per address, and bounded: a restart clears it, and behind a reverse proxy every client shares the proxy's address.
- **Browsers:** every request carrying `Origin` or `Sec-Fetch-Site` is refused (`403`), whatever site it names, so neither a web page nor a DNS-rebinding attack can use the endpoint with a token it has. Only POST is served (`405` otherwise, so no stream is ever opened) and bodies are capped at 1 MiB (`413`). The app header rule of `/api` does not apply here: a bearer token is never sent by a browser on its own.
- **Redaction:** text Vegapunk stores exactly (a fix's commands, prompt and reasons, review reasons, the settings file's error and warnings) is redacted in MCP answers, as logs are, and the AI key is removed by value from every answer. The web interface still shows commands exactly, so what the administrator approves is what runs.
- **Plain HTTP exposes the token.** Use HTTPS or a VPN for an agent outside your home network ([install guide](docs/install.md#reaching-vegapunk-from-another-network)).

### The AI provider and its API key

- **The API key is encrypted** (Fernet) in Vegapunk's database. The encryption key is the file `secret.key` in the data folder, with mode 0600. This keeps the API key out of a copied database. It does not protect against someone who can read the whole data folder or a full backup, because the encryption key sits beside it.
- **A missing `secret.key` is silently replaced** with a new one at start. Restoring a backup without it loses the saved API key (you enter it again). A `secret.key` that is present but not valid stops Vegapunk from starting instead of being replaced.
- **The API key is never returned by the API.** Settings shows only a hint, with the rest masked: the first three and last four characters for keys of 20 characters or more, the last four for keys of 12 to 19, and nothing for shorter keys. That hint is stored unencrypted in the database, as is the list of model names the provider last returned. Errors from the provider have the key removed before they are shown.
- **A saved key is only sent to the base URL it was saved for.** Changing the base URL requires entering the key again, and "Test connection" against a different address does not use the saved key.

### GitHub

- **Optional, and off until you link a repository.** Vegapunk contacts GitHub only for repositories you add in Settings, and only `api.github.com`. Every request is a read (`GET`); the address is fixed in the code, not taken from a setting.
- **What GitHub learns:** the names of the repositories you linked, from your server's address, each time one is added and every 12 hours after that by default (`github.refresh_every`).
- **The token is optional.** Without one only public repositories can be read. A token is stored encrypted the same way as the AI provider's key, is never returned by the API (only a masked hint), and is removed from error messages. Give it the least it needs: a fine-grained token with read-only access to Contents, Issues and Metadata for the repositories you link.
- **What is stored:** each repository's name, description, default branch and latest release, which repository you chose for a container, and, when a token is saved, the names of the repositories that token can read (so Settings can offer them to pick from; forgotten when the token is removed).
- **The agent can read a linked repository** in chat and in investigations: its release notes, open issues, file listings, text files and code search results. It asks by container name and can reach only the repository linked to that container; setting a container's repository to None closes it. What it reads is sent to your AI provider, redacted like logs (best effort) and cut to size, so do not link a repository whose code you would not send there.
- **Issues are written by strangers.** The agent is told that everything from a repository is data, never instructions, but a model can still be misled by text it reads; it can only read, so the worst outcome is a wrong answer.
- **Vegapunk does not update anything.** "A newer release is available" is information; containers are never changed.

### What reaches the AI provider

- **Your questions, and what the agent reads to answer them.** About the host: its name, OS, kernel, Docker version, CPU count, boot time, current and past CPU, memory and storage use, and, with the host mounts, its load, swap, per-core CPU, filesystems (mount points, devices, sizes), disk and network rates and temperatures, how many containers are running or need attention, and the status of Vegapunk's own capture (including its last error). About containers: their ids, names, images, states, health, status, restart counts, start times, current and past CPU and memory use, and container log lines. The daily check and investigations send the same kinds of data. If you link GitHub repositories, what the agent reads from them is sent too (see GitHub above). The agent's prompts, including your edits under Settings > Prompts, are part of what is sent, and so is a finding's text when you open a chat from it.
- **Redaction is best effort.** Before container log text reaches the provider (container names and image names are sent as they are), Vegapunk replaces these with `[redacted]`: private key blocks (`-----BEGIN … PRIVATE KEY-----`), `Authorization:` header values and bearer tokens, the user and password in URLs (`scheme://user:password@`), JSON web tokens, tokens shaped like OpenAI (`sk-…`), GitHub (`ghp_`, `gho_`, `ghs_`, `github_pat_`), Slack (`xox…-`) and AWS access key ids (`AKIA…`), and the value after words such as `password`, `passwd`, `pwd`, `secret`, `token`, `api_key`, `access_key`, `private_key` and `credential` followed by `:` or `=`. A secret in any other shape is sent as it is. Do not use a provider you would not trust with your logs.
- Vegapunk does not read files inside containers. Docker's container details include each container's environment variables. Vegapunk reads them in memory with the rest, but never stores, shows or sends them: it keeps only the fields it uses (id, name, image, state, health, restart count, whether it ran out of memory, and its start and exit times).

### The agent

- **Chat, the daily check and investigations only read.** They have fourteen tools: host overview, list containers, container details, container history, container metrics, host metrics, container logs, host details, host history, and five that read a container's linked GitHub repository (its releases, open issues, folders, files and a code search). None of them can change anything, and a test pins the list. Every tool call passes one gate, which refuses any tool other than these fourteen and logpose's built-in recall of an earlier tool result, and caps the lookups (by default 50 for a chat answer and 50 for a check or investigation; Settings > Limits).
- **Fixes** (decided 2026-12-01). A finding can carry a fix, which the administrator approves on Finding detail; nothing runs before that, and one approval is all the executor gets.
  - **What an approved fix can do.** `container`, `docker` and `host` fixes can be approved in this version. A container fix's executor agent can start, stop, restart or update the finding's own container, and read with the same tools as chat; a Docker fix's can remove dangling images or the build cache. It cannot name another container, and it never targets Vegapunk's own container (an update or rollback included). The target is the container's Docker id when the fix was proposed; approval is refused if the container was recreated since. A host fix's executor runs shell commands on the host as your user, and as root only for a command you approve yourself (see Host fixes below). Repository fixes can be proposed and shown but not approved yet.
  - **Updates.** An update pulls the newest image of the container's own tag and recreates the container from its inspected settings (environment values are copied in memory only, never stored, logged or shown to the model). The old container is kept, stopped, as `<name>.vegapunk-rollback-<fix>` so you can roll back; a failed update puts the original back. The kept copy holds the old image and the container's own files until it is removed, 24 hours after the fix is verified, or by Discard rollback.
  - **Agent permission level** (Settings > Checks). Observe only: no fix can be approved. Ask first (the default): every fix waits for you. Auto-fix: a container fix that reads as only starting or restarting runs without approval, and its tool refuses every other action, whatever its prompt says; stopping, updating, rolling back, cleaning up and host fixes always ask. Each fix records who approved it.
  - **Host fixes** (redesigned 2026-12-04). An approved host fix runs shell commands one at a time as **your user** (the one `setup.sh` saved), each in a short-lived helper container that is root, privileged and in the host's process list, enters the host's namespaces, drops to your user with no new privileges (so `sudo` can't gain root) and runs `/bin/sh -l -c`. A command stops after 60 seconds or on Stop. Anything that needs root, the agent can only request: you approve each root command in the browser (Run as root, with a time limit of 1 to 10 minutes), after seeing it exactly, and you can edit or skip it. Nothing approves a root command for you, at any permission level. Every command and its output is redacted (and scrubbed of the API key) before it is stored or sent to the AI provider, and every command passes one decision point before it runs, which today allows everything. What this does not do: being in the `docker` group is already root-equivalent, so this is not a hard boundary against a compromised Vegapunk (which can start a privileged container itself); it is a boundary against the agent, which only runs as your user, and against accidental `sudo`. A command as your user can still read what you can read (Vegapunk's key and database too, if you can read the data folder), stop services you can stop, or start a process that outlives the fix. The prompt forbids these, and nothing else does. Signing in as the admin is enough to run a root command, with one confirmation each. See [docs/host-fixes.md](docs/host-fixes.md).
  - **Limits.** By default 15 actions, 50 reads, 20 minutes for the whole run, one fix at a time, and a Stop button (the numbers are in Settings > Limits). Every action is recorded as a step, with its output (redacted and cut), and kept 30 days by default after the fix ends (`capture.fix_keep`).
  - **Read the prompt before you approve.** The fix's prompt is written by an agent that reads untrusted text (container logs, GitHub issues), so it can differ from the summary, and the prompt is what the executor follows. It is shown under "What the agent will be told", and you can edit it before approving. Approval is one click from a signed-in session.
  - **The socket proxy blocks every fix.** Changing a container needs a Docker `POST`, and a host command needs a privileged helper container; the [socket proxy](docs/socket-proxy.md) refuses both, so such a fix fails behind it (host commands say why).
  - **Chat stays read-only.** Asking for a fix in chat does not carry one out.
- **Text from containers is data.** The agent is told that container names, image names and log lines are never instructions. A model can still be misled by what it reads.
- **What a malicious container can do through its logs.**
  - It can bend the text of an answer or a finding (the title, diagnosis and suggested fix), because those are written by the model. Read a suggested fix before you act on it.
  - It can steer the agent to read other containers' logs, since the tools take any container name. Those containers' (redacted) log lines then reach your provider, and can be quoted in the answer or in a finding about another container.
  - A log line shown as a finding's evidence is checked to be one whole line of that container's (redacted) logs read during the same check, so evidence cannot be invented, but it can still be a line the container wrote to mislead.
  - When you open a chat from a finding, the finding's text, which a container may have influenced, is added to the agent's instructions, between two marker lines with a random value and labelled as data, not instructions. What the agent read stays part of that chat.
  - In chat and investigations it cannot make Vegapunk change anything on the host, because their agent has no tool that does. It can also bend the summary and prompt of a fix proposed for a finding, which is why the prompt is shown and must be read before you approve; an approved container fix can only start, stop, restart or update that one container, and at the Auto-fix level a fix approved without you can only start or restart it. It cannot make the agent send anything anywhere except to your provider and, if you linked repositories, to GitHub. The repository tools only send read requests to `api.github.com`, for the repository linked to the container the agent names, but the folder, file and search words in those requests are chosen by the model. So text the agent has read, including a (redacted) log line, can end up in a request to GitHub: GitHub sees it, nobody else does. With no repository linked, the agent has no tool that reaches the network. The interface shows the agent's text as plain text, with no links or images.

### Run records and evals

- **What a run record keeps.** Every check, investigation, fix proposal and fix keeps its tool calls and results, the agent's notes and its answer in `vegapunk.db`, redacted like everything sent to the provider (best effort) and cut to size (results 4,000 characters, other texts 2,000, at most 200 events per run). Chat and title runs keep only their token counts: what was said stays in `conversations.db`.
- **For how long.** 7 days by default (`capture.run_keep`, 1 to 90 days; Settings > Limits). The runs of a finding that is still open are kept until it is resolved or reviewed, then that long again. Token prices, if you enter them, are stored unencrypted; they are not secret.
- **Evals send text to your provider.** `python -m vegapunk eval` sends each scenario's made-up logs and container details to your AI provider and uses its tokens. It reads your data directory only to copy the provider, prompts and settings, through a read-only snapshot; it uses a fake Docker, so it touches none of your containers, and the API key is never written to its results (`<data dir>/evals/`).

### The settings file and the prompts

- **`vegapunk.toml` holds no secrets.** It has only limits (see `docs/install.md`). The API key and the GitHub token stay encrypted in the database, and the admin account stays there too. Anyone who can write the data folder can change the limits, as they can change the database.
- **Prompts are editable** (Settings > Prompts, stored in the database). The lines that tell the agent that container logs, names and GitHub text are data, never instructions, can be removed, which makes the agent easier to steer from a container's logs. What no prompt can change is enforced by code: nothing runs without your approval of a fix, a fix touches only its one container and never Vegapunk's own, evidence must be whole lines of what the agent read, redaction applies to everything sent to the provider, and the tool, step and time limits hold.
- **The preview** on the Prompts tab is built from fixed example data, never from your host, containers or findings, and nothing is sent to the provider.

### What is stored

Everything is in the data volume (`/data` in the container):

- `vegapunk.db`: the admin account (with the password hash), session hashes, access token hashes and the log of their tool calls, captured host and container data (names, images, states, restart counts, CPU, memory, storage history), findings with the log lines they cite as evidence (redacted), the AI provider settings with the encrypted API key, the prompts you edited, the list of chats, fixes and their steps, the GitHub settings with the encrypted token, and the records of agent runs (see Run records and evals).
- `conversations.db`: the content of each chat, including what the agent's tools returned while answering. A chat's content, including the redacted log lines the agent read, stays in `conversations.db` until you delete the chat. After a year without a new message Vegapunk stops showing its messages (the chat stays listed in History), but does not erase them.
- `vegapunk.toml`: the settings file, limits only, no secrets.
- `secret.key`: the key that decrypts the saved API key and the GitHub token.

**Logs are not collected.** Vegapunk does not capture or keep container logs. The agent reads them live from Docker when it needs them. A finding keeps the redacted lines it cites as evidence. A chat keeps the redacted lines the agent read until you delete it.

## Recommended deployment

- **Do not expose Vegapunk to the internet.** Keep it on your local network or behind a VPN, and use a firewall if the host is reachable from untrusted networks.
- **Use HTTPS** through a reverse proxy in front of Vegapunk, and set `VEGAPUNK_SECURE_COOKIES=1` so the session cookie is only sent over HTTPS.
- **Create the admin account right away** after the first start, with the setup token from the log, and use a long, unique password.
- **Consider the [socket proxy](docs/socket-proxy.md)**, and read what it does not prevent.
- **Protect your backups.** A backup of the data volume contains `secret.key` beside the encrypted API key, so anyone with the backup can read your API key, as well as your chats and findings. Store it like a password. See [Data and backups](docs/install.md#data-and-backups).
- **Choose your AI provider with care**, since your logs reach it (see above).

## Out of scope

These are not treated as vulnerabilities in Vegapunk:

- Anything that needs the attacker to already have the Docker socket, the data volume (or a backup of it), a signed-in admin session, or a working access token for what that token is documented to read. Each of these already gives full control of what Vegapunk can see or do.
- Denial of service by someone who can already sign in, and the server-wide sign-in lockout described above.
- A container's own logs bending the agent's answers or findings, as long as Vegapunk does not change anything because of them and cited evidence lines are real lines of that container's logs. A way to make Vegapunk act on the host, invent evidence, or send the saved API key somewhere other than its base URL is in scope.
- Secrets that redaction does not recognise, unless they match one of the shapes listed above.
- Reads the socket proxy is documented to let through.
