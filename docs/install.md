# Installing and running Vegapunk

This guide covers installing Vegapunk, configuring it, backing it up, upgrading, removing it, and fixing common problems. The [README](../README.md) has the short version, and [Using Vegapunk](guide/README.md) walks through the web interface once it runs.

Each release is published as an image, `ghcr.io/xdadwal/vegapunk:X.Y.Z`, for `linux/amd64` only (0.3.0 also has `linux/arm64`; later releases are amd64 only, decided 2026-12-10). On an arm64 host such as a Raspberry Pi, the pull finds no image for it and the setup script builds from the folder instead, which takes a few minutes. You still clone the repository: `compose.yaml` and the setup script come from it, and `compose.yaml` names the image of the version you checked out. You can also [build the image yourself](#building-the-image-yourself).

- [What you need](#what-you-need)
- [Install](#install)
- [First sign-in and the AI provider](#first-sign-in-and-the-ai-provider)
- [How Vegapunk reads your host](#how-vegapunk-reads-your-host)
- [Configuration](#configuration)
- [Data and backups](#data-and-backups)
- [Upgrading](#upgrading)
- [Checking the image](#checking-the-image)
- [Building the image yourself](#building-the-image-yourself)
- [Uninstalling](#uninstalling)
- [Troubleshooting](#troubleshooting)
- [What has been verified](#what-has-been-verified)

## What you need

- The machine whose containers you want to watch. Vegapunk runs on it, as a container, and watches only that machine.
- Docker with the Compose plugin (`docker compose`, not the older `docker-compose`). The optional [socket proxy](socket-proxy.md) needs Compose 2.24.4 or newer.
- Git, to get the code.

Check what you have:

```sh
docker compose version
```

## Install

Get the code and go into its folder:

```sh
git clone https://github.com/xdadwal/vegapunk.git
cd vegapunk
```

Then start it. The easiest way is the setup script, which does the steps below for you (including `DOCKER_GID` on Linux), waits until Vegapunk is healthy, and prints the address and the setup token:

```sh
sh scripts/setup.sh
```

The script pulls the published image of the version you checked out (the version in `backend/pyproject.toml`). It builds the image from the folder instead when the folder isn't that release's code (an unreleased commit on `main`, or your own changes: it compares the files that go into the image with the release's tag in git), or when the pull fails (offline, or a version not published yet). Building takes a few minutes the first time. To always build, run `sh scripts/setup.sh --build`. To run another release than the one checked out, set `VEGAPUNK_VERSION` (for example `VEGAPUNK_VERSION=0.2.0` in `.env`); that one is only pulled, never built.

Before 1.0.0 there is no `latest` tag: each image is tagged with its version (`0.2.0`) and its minor version (`0.2`, the newest patch of 0.2). From 1.0.0 the newest release is also `latest`. `compose.yaml` always names an exact version, so an install changes version only when you upgrade.

A coding agent can do this for you: see [agent-setup.md](agent-setup.md). To run the steps by hand instead, the command differs between Linux and Docker Desktop.

**On Linux,** the container reaches the Docker socket through the group that owns it (usually `docker`), and that group's id differs from machine to machine. Pass it in with `DOCKER_GID`:

```sh
DOCKER_GID=$(stat -c %g /var/run/docker.sock) docker compose up -d
```

`stat -c` is the GNU (Linux) form; it does not work on macOS. Not verified: this command has not been run on a Linux host yet (see [What has been verified](#what-has-been-verified)).

**On Docker Desktop (macOS or Windows),** leave `DOCKER_GID` out:

```sh
docker compose up -d
```

`DOCKER_GID` defaults to `0`, the root group. That works where the socket is open to the root group or to everyone, as it is inside Docker Desktop's VM (`root:root`, mode 660). It does not work on a normal Linux host, where the socket is `root:docker`.

Compose pulls the image named in `compose.yaml` if it isn't on the machine yet, and builds it from the folder if the pull fails. Unlike the setup script, it doesn't check whether the folder is that release's code: on an unreleased commit or with changes of your own, add `--build` to build from the folder. When it is up, open http://localhost:8000. If port 8000 is already taken, pick another one with `VEGAPUNK_PORT`:

```sh
VEGAPUNK_PORT=8080 docker compose up -d
```

To avoid typing `DOCKER_GID` or `VEGAPUNK_PORT` every time, put them in a file called `.env` next to `compose.yaml`; Compose reads it on its own, and git ignores it:

```sh
VEGAPUNK_PORT=8080
DOCKER_GID=998
```

The container is called `vegapunk`. Check that it is running and healthy (it shows `health: starting` for its first few seconds) and which version it is:

```sh
docker compose ps
docker exec vegapunk python -m vegapunk version
```

## First sign-in and the AI provider

The first time you open Vegapunk it asks you to create the admin account: a username and a password of at least 10 characters. There is only one account.

It also asks for the **setup token**, so that nobody else on your network can create the account before you do. Vegapunk prints it when it starts with no account:

```sh
docker logs vegapunk 2>&1 | grep "Setup token"
```

The token is not stored. If Vegapunk restarts before you create the account it prints a new one, and the old one stops working. Once the account exists no token is printed or asked for.

Next it asks for an AI provider for the agent. You can skip this and add one later in Settings; monitoring works without it. Any server that speaks the OpenAI API works: enter its base URL, an API key if it needs one, and a model, and use "Test connection" to list the models it offers. The list is kept, so the Model dropdown is still there when you come back; "Refresh" fetches it again. The [README](../README.md#the-agent) has the details, including what is sent to the provider.

Some base URLs:

- OpenAI: `https://api.openai.com/v1`.
- Ollama on the same machine: `http://host.docker.internal:11434/v1`, no key. Ollama must listen on an address the container can reach (start it with `OLLAMA_HOST=0.0.0.0`). On Docker Desktop the name `host.docker.internal` is built in; on Linux it comes from the `extra_hosts` line in `compose.yaml`.
- Docker Model Runner (Docker Desktop's local models): `http://model-runner.docker.internal/engines/v1`, no key. "Test connection" against this address listed `docker.io/ai/gemma4:latest` on Docker Desktop for macOS.

## How Vegapunk reads your host

- **Docker access.** Vegapunk reads container state and usage through the Docker socket. The socket gives this container control of Docker, whatever the mount flags say, so treat Vegapunk as having that power. Vegapunk reads from it in one small module (`backend/vegapunk/host/docker.py`) that only has read operations. The only changes come from a fix you approve: starting, stopping, restarting or updating a container, or freeing Docker's disk space (`backend/vegapunk/host/actions.py`), and starting the short-lived helper container a host command runs in (`backend/vegapunk/host/shell.py`; see [host fixes](host-fixes.md)). To take that power away from Vegapunk's container, put the optional [read-only socket proxy](socket-proxy.md) in front of Docker; fixes then fail.
- **`DOCKER_GID`.** With the shipped `compose.yaml` the container runs as the user `scripts/setup.sh` saved (`VEGAPUNK_UID` and `VEGAPUNK_GID` in `.env`; see [host fixes](host-fixes.md)), not as root, and reaches the socket through the group that owns it; if the page then says "Vegapunk can't read the Docker socket", set `DOCKER_GID` as shown in [Install](#install).
- **What is measured.** CPU, memory and uptime come from the container's own `/proc`, which on Linux already reports the whole host. The Host screen's detail (load, each CPU core, swap, every filesystem, disk and network rates, temperatures) comes from three read-only mounts of the host in `compose.yaml`: `/proc`, `/sys` and `/`. Remove them and `VEGAPUNK_HOST_ROOT` to do without it; [SECURITY.md](../SECURITY.md#the-host-mounts) says what they expose. A filesystem mounted on the host after Vegapunk started is seen after Vegapunk restarts. Storage is the disk Docker keeps its data on; to measure another disk, mount a folder on it read-only and set `VEGAPUNK_DISK_PATH` to that path. On Docker Desktop these numbers describe Docker's VM, not your computer (see [Troubleshooting](#docker-desktop-shows-the-wrong-memory-storage-or-host-name)).
- **How often.** Every 30 seconds by default; change `capture.interval` in Settings > Limits, or set `VEGAPUNK_CAPTURE_INTERVAL` (seconds), which wins. Detail is kept for a day and 5-minute averages for 30 days.
- **Logs are not collected.** Vegapunk does not capture or keep container logs. The agent reads them live from Docker when it needs them. A finding keeps the redacted lines it cites as evidence. A chat keeps the redacted lines the agent read until you delete it.

## Reaching Vegapunk from another network

Vegapunk serves plain HTTP. On your home network that is the usual setup; anything that reaches it from outside, a browser or a coding agent reading over [MCP](mcp.md) with an access token, should go through HTTPS or a VPN, because the sign-in cookie and access tokens travel in every request and anyone on the path could read them over HTTP.

- **A VPN** (WireGuard, Tailscale and the like) keeps Vegapunk off the internet entirely: agents and browsers reach it at its home address through the VPN. This is the simpler choice.
- **An HTTPS reverse proxy** (Caddy, Traefik, nginx) in front of port 8000, on a hostname of its own, with `VEGAPUNK_SECURE_COOKIES=1` ([see below](#behind-an-https-reverse-proxy)). The proxy must pass `/mcp` through like any other path, with its `Authorization` header. Behind a proxy every MCP client has the proxy's address, so wrong tokens from one pause wrong tokens from all of them for 15 minutes; a client with a working token is never refused.

Do not publish port 8000 to the internet directly.

## Configuration

Four settings are read by Compose when it starts the container. Set them in the shell or in `.env`:

| Variable | Default | What it does |
|---|---|---|
| `VEGAPUNK_PORT` | `8000` | The port on the host that Vegapunk is published on. |
| `DOCKER_GID` | `0` | The group id that owns the Docker socket. Needed on Linux; see [Install](#install). |
| `VEGAPUNK_UID`, `VEGAPUNK_GID` | `10001` | The user and group the container runs as, and host commands run as. `scripts/setup.sh` saves yours in `.env` the first time, and hands the data volume to that user; see [host fixes](host-fixes.md#one-identity) before changing them. |

The rest are read by Vegapunk itself, once at start:

| Variable | Default | What it does |
|---|---|---|
| `VEGAPUNK_SECURE_COOKIES` | off | Set to `1` when Vegapunk is behind an HTTPS reverse proxy, so the sign-in cookie is only sent over HTTPS. |
| `VEGAPUNK_CAPTURE_INTERVAL` | unset (`capture.interval`, 30 s) | Seconds between captures. A whole number, 1 or more; anything else stops Vegapunk from starting. When set, it overrides `capture.interval` in the [settings file](#settings-file), which Settings then shows as read-only. |
| `VEGAPUNK_DISK_PATH` | `/` | The path whose disk is shown as Storage. `/` inside the container is the disk Docker keeps its data on. |
| `VEGAPUNK_HOST_ROOT` | unset (`/host` in `compose.yaml`) | Where the host's `/proc`, `/sys` and `/` are mounted read-only, as `proc`, `sys` and `root` under it. Unset, only the totals are captured. |
| `VEGAPUNK_DOCKER_URL` | `unix:///var/run/docker.sock` | Where Docker is. The [socket proxy](socket-proxy.md) sets it to `tcp://socket-proxy:2375`. |
| `VEGAPUNK_DATA_DIR` | `/data` in the image | Where the database and key file live. Leave it alone: the volume is mounted there. |
| `VEGAPUNK_STATIC_DIR` | `/app/static` in the image | The built web interface. Set by the image; leave it alone. |

The AI provider is not set here. It is set in the app, under Settings.

To set one of Vegapunk's own variables, create a file called `compose.override.yaml` next to `compose.yaml`. Compose merges it in on its own whenever you run `docker compose` without `-f`:

```yaml
services:
  vegapunk:
    environment:
      VEGAPUNK_SECURE_COOKIES: "1"
      VEGAPUNK_CAPTURE_INTERVAL: "30"
```

Then run `docker compose up -d` again. If you use the socket proxy, Compose no longer picks the file up on its own; name it yourself: `docker compose -f compose.yaml -f compose.socket-proxy.yaml -f compose.override.yaml up -d`.

**Using a folder instead of the volume?** The container runs as the user `scripts/setup.sh` saved in `.env` as `VEGAPUNK_UID` and `VEGAPUNK_GID` (10001 if unset), so that user must be able to write to it. Put the mount in `compose.override.yaml` rather than editing `compose.yaml`, so `git pull` does not conflict when you upgrade. A mount at `/data` there replaces the volume:

```yaml
services:
  vegapunk:
    volumes:
      - ./data:/data
```

Create the folder and hand it to that user before the first start (otherwise Docker creates it owned by root), on Linux with `mkdir data && sudo chown "$VEGAPUNK_UID" data`. Not verified: `docker compose config` shows the folder replacing the volume, but Vegapunk has not been run with a folder mount.

`compose.override.yaml` and `.env` are your own settings for this install; git ignores both.

## Settings file

Vegapunk's limits (how long the agent may run, how much it reads, how often it investigates, how long data is kept, and more) live in one file, `vegapunk.toml`, in the data folder (`/data/vegapunk.toml` in the container). Settings, under Limits, edits it, in one folding section per group, and so can you. Settings tagged `logpose` are passed to the agent library as they are; "Model context (logpose)" sets how much input the agent keeps, and its window should be your model's real context window. Vegapunk creates it on first start; every option is listed in it with what it does, commented out at its default.

- **Editing by hand.** Remove the `#` before a line and change the value; durations take a unit (`15s`, `30m`, `6h`, `30d`). Vegapunk notices the change within a couple of seconds and needs no restart (a new capture interval applies from the next capture). Saving from Settings rewrites the file: values that differ from the default are written as they are and the rest as commented lines, so comments you wrote yourself are replaced. Keys Vegapunk does not know are kept and reported as warnings; that includes keys earlier versions had (such as `verify_window` or `restart_keep`), which are now fixed in the code and ignored.
- **A mistake in the file.** Vegapunk keeps the last good values and Settings shows the error and its line. Settings cannot save until you fix the file, or choose to overwrite it with the values in effect. If the file changed after you opened Settings, a save is refused and you reload first.
- **The environment wins for one option.** `VEGAPUNK_CAPTURE_INTERVAL`, when set, overrides `capture.interval` and Settings shows it as read-only. Remove the variable to edit it in the file.
- **Two checks across values.** In Model context, "summarize to" must be below "summarize at", and the window must be at least 2,048 tokens above the largest `max_tokens` of chat, checks and fixes; a save that breaks either is refused, and a file that breaks either is treated as a mistake. Other values are checked on their own. An investigation `cooldown` longer than 7 days (how long investigation records are kept) works only for 7 days. A rule's `sustain` time longer than a day (how long every sample is kept) can never be met, because the samples it needs are already averaged.
- **Lowering the capture interval** briefly delays the high CPU and memory rules: they wait until enough samples at the new interval exist.

The file holds no secrets: the API key, the GitHub token and the admin account stay in the database. The agent's prompts are not in it either; they are under Settings > Prompts.

## Data and backups

Everything Vegapunk keeps is in one Docker volume, mounted at `/data` in the container:

- `vegapunk.toml`: the settings file: the limits and rules from Settings > Limits. You can edit it by hand. It holds no secrets (the agent's prompts are not in it).
- `vegapunk.db`: the admin account, settings, captured history and findings.
- `conversations.db`: the agent chats (created the first time you use the chat).
- `traces.db`: traces of checks, investigations, fix proposals and fixes waiting to be sent, only once you turn on trace export (see [Trace export](tracing.md)); chat traces wait in `conversations.db`.
- `secret.key`: the key that encrypts the saved AI provider API key, the GitHub token and the trace export secrets (the Langfuse secret key and header values).

The volume is called `<project>_vegapunk-data`. The project name is the name of the folder you cloned into, lowercased, with characters other than letters, digits, `-` and `_` dropped (`vegapunk_vegapunk-data` if you kept the default). To be sure, ask Docker:

```sh
docker inspect vegapunk --format '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}'
```

If you use the [socket proxy](socket-proxy.md), give both `-f` files (or set `COMPOSE_FILE=compose.yaml:compose.socket-proxy.yaml` in `.env`) to every `docker compose` command in this section and the next. A plain `docker compose up -d` would start Vegapunk on the Docker socket again and leave the proxy running on its own.

### Back up

Stop Vegapunk first. The databases are written all the time and a copy taken while they are open can miss recent changes. Stopping takes a few seconds and monitoring resumes when you start it again.

Run this in the cloned folder. It writes the backup to your home folder, outside the clone, readable only by you:

```sh
VOLUME=$(docker inspect vegapunk --format '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}')
docker compose stop
(umask 077; docker run --rm -v "$VOLUME":/data:ro python:3.12-slim tar -C /data -cpf - . > ~/vegapunk-backup.tar)
docker compose start
```

If you use a folder mount (`compose.override.yaml`) instead of the volume, the `docker inspect` line returns nothing. Back the folder up directly with `tar` on the host instead, after `docker compose stop`, running it as root or as that user so ownership is kept (not verified).

`python:3.12-slim` is the base image in Vegapunk's `Dockerfile`, so it is normally on your machine already (Docker pulls it if not). Any image with GNU tar works. The archive keeps file ownership. Check what is in it:

```sh
ls -l ~/vegapunk-backup.tar
tar -tvf ~/vegapunk-backup.tar
```

**The backup contains `secret.key`, the key that decrypts your saved AI provider API key, GitHub token and trace export secrets, next to the encrypted secrets themselves.** Anyone with the file can read them. With trace export on, `traces.db` and `conversations.db` also hold what the agent read and wrote, container log lines included. Store it like a password, and do not keep it inside the cloned folder, where `git add` or a Docker build could pick it up.

### Restore

Restore only into an empty volume: unpacking over existing data mixes old and new files.

On the same machine, run this in the cloned folder to remove the container and the old volume (this deletes the current data, so be sure the backup is good):

```sh
VOLUME=$(docker inspect vegapunk --format '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}')
docker compose down
docker volume rm "$VOLUME"
```

On a new machine, clone the repository first and do not start it yet.

Then (on a new machine, after cloning; on the same machine, straight after the removal above), in the cloned folder, create the empty volume, unpack the backup into it as root, give the files back to that user (`VEGAPUNK_UID` and `VEGAPUNK_GID` in `.env`; which Vegapunk runs as and which must be able to write them), and start:

```sh
# The volume Compose will use: <project>_vegapunk-data, where the project is this folder's
# name as Compose writes it (lowercased, other characters dropped).
VOLUME=$(docker compose config | awk '$1 == "name:" && $2 ~ /_vegapunk-data$/ {print $2}')
docker volume create "$VOLUME"
docker run --rm -i -v "$VOLUME":/data python:3.12-slim \
  sh -c 'tar -C /data --same-owner -xpf - && chown -R <uid>:<gid> /data' < ~/vegapunk-backup.tar
docker compose up -d --build
```

If you started Vegapunk with `-p <name>` or `COMPOSE_PROJECT_NAME`, add the same `-p <name>` to the `docker compose config` and `docker compose up` commands above.

Compose may warn that the volume "already exists but was not created by Docker Compose". That is expected, and it uses the volume. After the start, the `docker inspect` line above shows the same name.

Sign in with the same username and password as before.

**Without `secret.key`.** If the backup has no `secret.key`, Vegapunk still starts, everything else is there, and it makes a new key. The saved API key can no longer be read: Settings says "The saved API key can't be read. Enter it again." Enter it again and the agent works as before.

## Upgrading

Upgrades are done by pulling the new code and running the setup script again, which pulls the new version's image (or builds it, as when installing). The database is updated on start.

1. Back up first ([Back up](#back-up)). Going back to an older version means restoring that backup: an older Vegapunk refuses a database written by a newer one.
2. Get the new code and start the new version:

   ```sh
   git pull && sh scripts/setup.sh
   ```

   By hand instead: `git pull`, then `docker compose up -d` (Compose pulls the new version's image, since `compose.yaml` now names it), or `docker compose up -d --build` to build it. On Linux, pass `DOCKER_GID` as you did when installing (or keep it in `.env`). If you use the [socket proxy](socket-proxy.md), give both `-f` files (or `COMPOSE_FILE` in `.env`) here too.
3. Check the version and that it is healthy:

   ```sh
   docker exec vegapunk python -m vegapunk version
   docker compose ps
   ```

The admin account, settings, history and findings carry over. The changes between versions are in the [changelog](../CHANGELOG.md).

## Checking the image

Each published image has a build provenance attestation: a signed statement from GitHub that it was built by this repository's release workflow, from the tagged commit. Check it with the [GitHub CLI](https://cli.github.com/):

```sh
gh attestation verify oci://ghcr.io/xdadwal/vegapunk:X.Y.Z -R xdadwal/vegapunk
```

The image's labels also name its source, version and commit (`docker image inspect ghcr.io/xdadwal/vegapunk:X.Y.Z`).

## Building the image yourself

To run what is in your folder rather than a published image (your own changes, an unreleased commit, or a machine that can't reach `ghcr.io`), build it:

```sh
sh scripts/setup.sh --build
```

or by hand, `docker compose up -d --build`. The build tags the image with the name in `compose.yaml`, so on this machine it takes the place of the published image of that version until that is pulled again (`docker compose pull`, or `sh scripts/setup.sh` on the release's code). The first build takes a few minutes, and needs to reach PyPI, npm and GitHub (one Python dependency is installed from GitHub).

## Uninstalling

Stop and remove the container, keeping the data volume (you can start again later with `docker compose up -d`):

```sh
docker compose down
```

To remove the data too, add `-v`. **This deletes the admin account, settings, history, findings, chats and the saved API key, and cannot be undone.** Back up first if you might want them:

```sh
docker compose down -v --rmi all
```

`--rmi all` also removes Vegapunk's image, pulled or built. Then delete the cloned folder.

## Troubleshooting

Start with the logs; most problems say what is wrong there:

```sh
docker compose logs vegapunk
```

### "Vegapunk can't read the Docker socket"

The container cannot use the Docker socket, so Containers stays empty and the page shows the message. On Linux, start it with the socket's group id as shown in [Install](#install):

```sh
DOCKER_GID=$(stat -c %g /var/run/docker.sock) docker compose up -d
```

With the socket proxy, Vegapunk does not use the socket at all; see [its troubleshooting](socket-proxy.md#troubleshooting).

### Port 8000 is already in use

`docker compose up` fails with `Bind for 0.0.0.0:8000 failed: port is already allocated`. Use another port:

```sh
VEGAPUNK_PORT=8080 docker compose up -d
```

Then open http://localhost:8080.

### It keeps restarting after going back to an older version

If you ran a newer Vegapunk and then started an older one on the same data, the older one refuses to start, and Docker restarts it over and over (`docker compose ps` shows it restarting or up for less than a second). The logs say:

```text
The database is at version 6, but this Vegapunk only knows version 3. It was written by a newer Vegapunk; upgrade instead of downgrading.
```

Go back to the newer version (`git checkout` it and `docker compose up -d --build`), or restore the backup you took before upgrading ([Restore](#restore)).

The chats file, `conversations.db`, is upgraded the same way by the agent library. A Vegapunk older than 0.7.0 starts on it, but every chat fails with "database schema version 4 is newer than the supported …". The fix is the same: go back to the newer version, or restore the backup.

### Forgot your password

Run this on the host. It asks for the new password twice and signs everyone out:

```sh
docker exec -it vegapunk python -m vegapunk reset-password
```

### "Your AI provider rejected the API key"

The provider turned the key down (it was revoked, expired or mistyped). The Agent page and Settings say so and the chat pauses until you save a working key in Settings. Monitoring is not affected.

### Nothing is shown yet

Vegapunk captures every 30 seconds by default from the moment it starts. Right after the first start the pages are empty for a few seconds, and CPU appears only after the second capture, because CPU use is worked out from the change between two readings.

### Docker Desktop shows the wrong memory, storage or host name

On Docker Desktop (Mac or Windows), containers run in a small Linux VM, and Vegapunk reports that VM: its host name (`docker-desktop`), its memory limit, its uptime, and the VM's disk image as Storage, which can be larger than your real disk. Container data is real. This is [known issue 1](known-issues.md#1-docker-desktop-reports-the-docker-vm-not-the-machine). On a Linux host the numbers are the machine's. The VM does not know your computer's name, so Vegapunk cannot read it: use the pencil beside the name on the Host screen to show a name of your own instead of `docker-desktop`.

### Behind an HTTPS reverse proxy

Set `VEGAPUNK_SECURE_COOKIES=1` (see [Configuration](#configuration)) so the sign-in cookie is only sent over HTTPS. Vegapunk does not serve HTTPS itself.

Give Vegapunk a hostname of its own, such as `vegapunk.home.example`, rather than a port beside other web apps on one hostname (`home.example:8000` next to `home.example:3000`). Browsers share cookies between ports of one hostname, so another app there would receive Vegapunk's sign-in cookie. On its own hostname the cookie stays with Vegapunk, and Vegapunk refuses to be shown inside another site's frame and accepts changes only from its own pages.

### "Can't use the data directory"

Vegapunk cannot write to `/data`. This happens with a folder mount (or a restored volume) owned by another user. Make it writable by the user in `VEGAPUNK_UID` (10001 if unset), for a folder `sudo chown -R <uid>:<gid> data` on Linux, or for a volume the `chown` step in [Restore](#restore).

## What has been verified

- **Docker Desktop for macOS**: the commands in this guide were run there, under throwaway project names so an existing install was not touched: install, the health check, first sign-in, settings through `compose.override.yaml` and `.env`, back up and restore (including without `secret.key`), upgrading from earlier builds, the downgrade refusal, password reset, a port already in use, a wrong `DOCKER_GID`, and the socket proxy. Cloning from GitHub and Windows were not tried.
- **Linux** is the supported target, but it has not been run by the author yet. The `DOCKER_GID` line and the folder mount are therefore not verified.
- **AI providers**: no hosted provider has been tried, and neither has Ollama. The one local model tried is Gemma (`docker.io/ai/gemma4:latest`) through Docker Model Runner.
- **The socket proxy** was checked on Docker Desktop for macOS; see [socket-proxy.md](socket-proxy.md).
- **Published images** (from 0.3.0, the first release with them): the setup script's choice between pulling and building was checked on Docker Desktop for macOS with the pull failing (no image published yet), and Compose's pull-then-build with both `image:` and `build:` in `compose.yaml`. Pulling a published image, the arm64 image and `gh attestation verify` have not been tried yet.

Known problems are listed in [known-issues.md](known-issues.md).
