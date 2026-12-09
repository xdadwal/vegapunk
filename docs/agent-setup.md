# Setting up Vegapunk with a coding agent

This page is written for a coding agent (Claude Code, Codex, Cursor and others) asked to install Vegapunk for someone. A person can follow it too. For working on Vegapunk's code instead, see [development.md](development.md).

## The prompt

Paste this into your coding agent, in an empty folder or in a clone of this repository:

```text
Set up Vegapunk (https://github.com/xdadwal/vegapunk) on this machine. If this folder is not
already a clone of it, clone it here first. Then follow docs/agent-setup.md in the repository
exactly: run its checks, start Vegapunk with scripts/setup.sh, and tell me the address and the
setup token it prints. Ask me before changing compose.yaml, and don't ask me for an AI API key:
I'll enter that in the browser.
```

## For the agent: the steps

Work from the repository's root folder. Run the commands yourself; ask the person only where this page says to.

1. **Check the machine.**
   - `docker compose version` must work, and `docker info` must succeed. If Docker is missing or not running, stop and tell the person: installing Docker is theirs to do (Docker Engine on Linux, Docker Desktop on macOS or Windows).
   - `uname -s` tells you the platform. On macOS or Windows (Docker Desktop), Vegapunk sees Docker's Linux VM, not the computer itself. Say so once, in your summary.
2. **Choose the port.** Vegapunk listens on 8000 by default. If something else is already on it, use another with `VEGAPUNK_PORT=<port>`, for example 8080.
3. **Start it.**

   ```sh
   sh scripts/setup.sh                      # or: VEGAPUNK_PORT=8080 sh scripts/setup.sh
   ```

   The script checks Docker, saves `DOCKER_GID` in `.env` on Linux, saves `VEGAPUNK_UID` and `VEGAPUNK_GID` (the user running the script, or the user who ran `sudo`) in `.env`, pulls the published image of the checked-out version from `ghcr.io/xdadwal/vegapunk` (or builds it from the folder, a few minutes the first time, when the folder isn't that release's code or the pull fails; it says which), starts the container `vegapunk`, waits until it is healthy, and prints the address, the version, and the **setup token** if no admin account exists yet. It says "Saved VEGAPUNK_UID=… and VEGAPUNK_GID=…" the first time. The first time it saves the identity (`VEGAPUNK_UID` not yet in `.env`), it also hands the data volume `<project>_vegapunk-data` (`vegapunk_vegapunk-data` for the default project) over to that user, with a throwaway container from Vegapunk's own image: on an existing install the data is kept and only its owner changes; on a fresh install it creates the volume first, labelled so Compose adopts it. If it runs as root with no `SUDO_UID` it saves uid 0 and prints a warning: tell the person that approved host fixes would then run the agent's commands as root. If that step fails, nothing is saved and the script exits with the command it tried; fix the cause and run it again. It is safe to run again, and keeps the data. Don't pass `--build` (always build from the folder) unless the person asks for it.
4. **Hand over.** Tell the person:
   - the address (`http://localhost:<port>`, or the machine's name or IP from another computer);
   - the setup token, exactly as printed; it is needed once, to create the admin account, and changes if Vegapunk restarts before then;
   - that they create the admin account (password of at least 10 characters) and then add an AI provider in the browser. Any OpenAI-compatible server works (OpenAI, OpenRouter, Ollama at `http://host.docker.internal:11434/v1`, Docker Model Runner at `http://model-runner.docker.internal/engines/v1`), or they can skip it: monitoring works without one.

## Rules for the agent

- **Don't handle the API key or the password.** Never ask for them, put them in a file, a command or an environment variable. The person enters both in the browser, where the key is stored encrypted.
- **Don't change the security settings on your own.** `compose.yaml` runs Vegapunk as the user who ran `setup.sh` (not root, not privileged), and it mounts the Docker socket, which is full control of Docker, and the host's `/proc`, `/sys` and `/` read-only. An approved host fix runs commands on the host as that same user through a short-lived helper container; root only for a command the person approves one by one in the browser. Explain this in one or two sentences, with a link to [host-fixes.md](host-fixes.md) and [SECURITY.md](../SECURITY.md). Don't run `setup.sh` as root on purpose (that makes everything root), and never edit `VEGAPUNK_UID` or `VEGAPUNK_GID` in `.env` for the person. If the person wants less access, the documented options are:
  - no host fixes: the socket proxy refuses the helper container ([host-fixes.md](host-fixes.md#turning-it-off));
  - no host detail: remove the three `/host` mounts and `VEGAPUNK_HOST_ROOT` ([install.md](install.md#how-vegapunk-reads-your-host));
  - no Docker changes at all: the [socket proxy](socket-proxy.md).

  Make such a change only when they ask, then run `sh scripts/setup.sh` again.
- **Don't touch another Vegapunk.** If a container named `vegapunk` is already running from another folder, stop and ask: Compose would replace it.
- **Don't delete data.** Never run `docker compose down -v` or remove the `vegapunk-data` volume unless the person asks for exactly that; it holds the account, settings and history.
- **Don't commit or push** anything to the repository.

## If something goes wrong

Read `docker compose logs --tail 60 vegapunk` first; most problems say what is wrong there.

| What you see | What to do |
|---|---|
| `port is already allocated` | Run again with another port: `VEGAPUNK_PORT=8080 sh scripts/setup.sh`. |
| The page says "Vegapunk can't read the Docker socket" | On Linux, check `.env` has `DOCKER_GID` equal to `stat -c %g /var/run/docker.sock`, then run the script again. |
| "Can't use the data directory" in the logs | The `vegapunk-data` volume isn't writable; see [install.md](install.md#cant-use-the-data-directory). |
| Not healthy after 3 minutes | The script prints the last log lines; look for the first error. A failed build usually means no network for Python or npm packages, or GitHub (the agent library is fetched from GitHub). |
| `Could not pull ghcr.io/xdadwal/vegapunk:…` | The script builds from the folder instead; nothing to do unless that build fails too. If `VEGAPUNK_VERSION` is set in `.env`, it names a version that isn't published: tell the person. |
| Setup token not shown | `docker logs vegapunk 2>&1 \| grep "Setup token"`. If the account already exists, there is no token: sign in. |
| Forgot the password | `docker exec -it vegapunk python -m vegapunk reset-password` (interactive: the person types it). |

The full [install guide](install.md) covers configuration, backups, upgrading and uninstalling. Point the person at [Using Vegapunk](guide/README.md) for what to do once they are signed in.
