#!/bin/sh
# Install or update Vegapunk on this machine with Docker Compose, wait until it is healthy,
# and say what to do next: the address, the version, and the setup token if no admin account
# exists yet. Safe to run again: it keeps the data volume. To upgrade: git pull, then run it.
#
#   sh scripts/setup.sh              # port 8000, or VEGAPUNK_PORT from the environment or .env
#   VEGAPUNK_PORT=8080 sh scripts/setup.sh
#   sh scripts/setup.sh --build      # build the image from this folder, never pull it
#
# The image: the published one for this checkout's version (ghcr.io/xdadwal/vegapunk:X.Y.Z,
# the version in backend/pyproject.toml), unless what goes into the image differs from that
# release's tag in git (an unreleased commit on main, or local changes), or the pull fails
# (offline, a version not published yet): then it builds from this folder. VEGAPUNK_VERSION
# (environment or .env) asks for another release; that one is pulled, never built.
#
# It changes nothing outside Docker and this folder's .env (which it only writes when it has
# to remember DOCKER_GID on Linux and the user Vegapunk runs as). The only secret it prints
# is the setup token; the rest is Docker's build output and where to go next.
set -eu

cd "$(dirname "$0")/.."

stopped=0
# Once setup has stopped a running Vegapunk, any later failure leaves it stopped: say so.
on_exit() {
	code=$?
	if [ "$code" != 0 ] && [ "$stopped" = 1 ]; then
		printf 'setup: Vegapunk was stopped and is still stopped. `docker compose start` brings back the old version, or run setup again.\n' >&2
	fi
}
trap on_exit EXIT

say() { printf '%s\n' "$*"; }
fail() { printf 'setup: %s\n' "$*" >&2; exit 1; }

build=0
case "${1:-}" in
'') ;;
--build) build=1 ;;
*) fail "Unknown option '$1'. Usage: sh scripts/setup.sh [--build]" ;;
esac
[ $# -le 1 ] || fail "Too many arguments. Usage: sh scripts/setup.sh [--build]"

command -v docker >/dev/null 2>&1 || fail "Docker is not installed. Install Docker Engine (Linux) or Docker Desktop (macOS, Windows) first."
docker info >/dev/null 2>&1 || fail "Docker is installed but not running, or this user can't reach it. Start Docker (or Docker Desktop) and try again."
docker compose version >/dev/null 2>&1 || fail "The Docker Compose plugin is missing ('docker compose'). Install it and try again."

# A value set in .env, if any (Compose reads .env itself; this is only to report it).
env_value() { [ -f .env ] && sed -n "s/^$1=//p" .env | tail -n 1 || true; }

# Append lines to .env, first ending its last line if it lacks a newline (a hand-edited
# file), so a saved value never runs onto the end of someone else's line.
env_append() {
	if [ -s .env ] && [ "$(tail -c 1 .env | od -An -c | tr -d ' ')" != '\n' ]; then
		printf '\n' >>.env
	fi
	printf "$@" >>.env
}

port="${VEGAPUNK_PORT:-$(env_value VEGAPUNK_PORT)}"
port="${port:-8000}"

# On Linux the Docker socket belongs to the docker group, whose id differs per machine.
if [ "$(uname -s)" = Linux ] && [ -S /var/run/docker.sock ] && [ -z "${DOCKER_GID:-}" ] && [ -z "$(env_value DOCKER_GID)" ]; then
	gid=$(stat -c %g /var/run/docker.sock)
	env_append 'DOCKER_GID=%s\n' "$gid"
	say "Saved DOCKER_GID=$gid (the Docker socket's group) in .env."
fi

# The version this checkout is, and the one asked for (VEGAPUNK_VERSION picks another release).
checkout=$(sed -n 's/^version = "\(.*\)"$/\1/p' backend/pyproject.toml | head -n 1)
wanted="${VEGAPUNK_VERSION:-$(env_value VEGAPUNK_VERSION)}"
image=$(docker compose config --images 2>/dev/null | head -n 1)
[ -n "$image" ] || fail "docker compose config failed: check compose.yaml and .env."

# Whether this folder is the release's code: no git (a downloaded release) counts as yes, and so
# does a tag git doesn't have; then the pull decides. Only the files that go into the image count.
is_release() {
	command -v git >/dev/null 2>&1 || return 0
	git rev-parse --git-dir >/dev/null 2>&1 || return 0
	git rev-parse -q --verify "refs/tags/v$1" >/dev/null || return 0
	git diff --quiet "v$1" -- Dockerfile .dockerignore backend/pyproject.toml backend/uv.lock \
		backend/.python-version backend/vegapunk frontend 2>/dev/null
}

build_image() {
	say "Building the Vegapunk image from this folder (the first build takes a few minutes)..."
	docker compose build || fail "Building the image failed (see the output above). Nothing was saved; run setup again."
}

if [ "$build" = 1 ]; then
	build_image
elif [ -n "$wanted" ] && [ "$wanted" != "$checkout" ]; then
	say "Pulling $image (VEGAPUNK_VERSION=$wanted)..."
	docker pull "$image" ||
		fail "Could not pull $image. Check VEGAPUNK_VERSION=$wanted is a released version (it is never built: this folder is version $checkout), or remove it."
elif ! is_release "$checkout"; then
	say "This folder differs from the $checkout release (an unreleased commit, or local changes)."
	build_image
else
	say "Pulling $image..."
	if docker pull "$image"; then
		say "Using the published image $image."
	else
		say "Could not pull $image (offline, or not published yet)."
		build_image
	fi
fi

# Vegapunk, and the host commands it runs, run as the user who installs it (under sudo, the
# user who ran sudo). The data volume is handed to that user once, when the identity is first
# saved: one an older version wrote as another user, or a new one, created here (labelled as
# Compose labels its own, so Compose adopts it) because Docker would otherwise give it the
# image's own user on the first start.
if [ -z "${VEGAPUNK_UID:-}" ] && [ -z "$(env_value VEGAPUNK_UID)" ]; then
	uid=$(id -u)
	gid=$(id -g)
	if [ "$uid" = 0 ] && [ -n "${SUDO_UID:-}" ]; then
		uid="$SUDO_UID"
		gid="${SUDO_GID:-$gid}"
	fi
	# The host commands' helper only accepts the account's primary group (the one in passwd), and
	# the process's own group differs in a newgrp or sg shell: save the account's.
	name=""
	case "$uid$gid" in '' | *[!0-9]*) ;; *) name=$(id -un "$uid" 2>/dev/null || true) ;; esac
	if [ -n "$name" ]; then
		primary=$(id -g "$name" 2>/dev/null || true)
		case "$primary" in '' | *[!0-9]*) ;; *) gid="$primary" ;; esac
	fi
	case "$uid" in '' | *[!0-9]*) uid_ok=0 ;; *) uid_ok=1 ;; esac
	case "$gid" in '' | *[!0-9]*) uid_ok=0 ;; esac
	[ "$uid_ok" = 1 ] || fail "The user id or group id is not a number ($uid:$gid). Nothing was saved."
	project=$(docker compose config 2>/dev/null | sed -n 's/^name: //p' | head -n 1 || true)
	project="${project:-vegapunk}"
	volume="${project}_vegapunk-data"
	if ! docker volume inspect "$volume" >/dev/null 2>&1; then
		docker volume create --label "com.docker.compose.project=$project" --label com.docker.compose.volume=vegapunk-data "$volume" >/dev/null ||
			fail "Could not create the data volume $volume. Nothing was saved; run setup again."
	fi
	# An older Vegapunk still running as another user could not write while the volume changes
	# hands: stop it first (the later `up` starts it again).
	if [ -n "$(docker ps --filter name='^vegapunk$' --format '{{.Names}}' 2>/dev/null || true)" ]; then
		docker compose stop >/dev/null ||
			fail "Could not stop the running Vegapunk. Nothing was saved; run setup again."
		stopped=1
	fi
	# Docker gives an empty volume the image's owner again on every start, so a file is left
	# in it: the hand-over then sticks.
	hand="touch /data/.vegapunk-owner && chown -R $uid:$gid /data"
	docker run --rm --user 0 -v "$volume":/data --entrypoint "" "$image" sh -c "$hand" >/dev/null ||
		fail "Could not hand the data volume to user $uid. Nothing was saved; run setup again, or run: docker run --rm --user 0 -v $volume:/data --entrypoint \"\" $image sh -c '$hand'"
	env_append 'VEGAPUNK_UID=%s\nVEGAPUNK_GID=%s\n' "$uid" "$gid"
	say "Saved VEGAPUNK_UID=$uid and VEGAPUNK_GID=$gid (the user Vegapunk and its host commands run as) in .env."
	if [ "$uid" = 0 ]; then
		say "Warning: Vegapunk will run as root. Once you approve a host fix, the agent's commands run as root on the host, with no per-command approval. To avoid that, run setup as your own user (or with sudo from it): remove VEGAPUNK_UID and VEGAPUNK_GID from .env and run it again."
	fi
fi

# A port taken by something other than Vegapunk stops the start with a clear message.
running=$(docker ps --filter name='^vegapunk$' --format '{{.Names}}' 2>/dev/null || true)
if [ -z "$running" ] && command -v nc >/dev/null 2>&1 && nc -z 127.0.0.1 "$port" 2>/dev/null; then
	fail "Port $port is already in use. Choose another: VEGAPUNK_PORT=8080 sh scripts/setup.sh"
fi

say "Starting Vegapunk on port $port..."
VEGAPUNK_PORT="$port" docker compose up -d --no-build
stopped=0

say "Waiting for it to become healthy..."
status=""
i=0
while [ $i -lt 90 ]; do
	status=$(docker inspect -f '{{.State.Health.Status}}' vegapunk 2>/dev/null || true)
	[ "$status" = healthy ] && break
	i=$((i + 1))
	sleep 2
done
if [ "$status" != healthy ]; then
	docker compose logs --tail 40 vegapunk >&2 || true
	fail "Vegapunk did not become healthy within 3 minutes (status: ${status:-unknown}). The last log lines are above; see docs/install.md#troubleshooting."
fi

version=$(docker exec vegapunk python -m vegapunk version 2>/dev/null || echo Vegapunk)
say ""
say "$version is running: http://localhost:$port"

setup=$(docker exec vegapunk python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/api/setup/status', timeout=3).read().decode())" 2>/dev/null || true)
case "$setup" in
*'"admin_created":true'*)
	say "The admin account already exists: sign in with it."
	;;
*)
	token=$(docker logs vegapunk 2>&1 | sed -n 's/^Setup token: //p' | tail -n 1)
	if [ -n "$token" ]; then
		say "Open it, create the admin account, and enter this setup token when asked:"
		say ""
		say "  Setup token: $token"
		say ""
		say "The token changes every time Vegapunk restarts until the account exists."
	else
		say "Open it and create the admin account. The setup token is in: docker logs vegapunk"
	fi
	;;
esac
say "Then add an AI provider (or skip it and add one later in Settings). See docs/install.md."
