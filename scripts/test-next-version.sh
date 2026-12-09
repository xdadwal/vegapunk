#!/bin/sh
# Tests for scripts/next-version.sh. Each case writes a throwaway pyproject.toml and CHANGELOG.md
# next to a copy of the script, runs it, and checks what it printed and how it exited.
#
#   sh scripts/test-next-version.sh
set -eu

here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d "${TMPDIR:-/tmp}/vegapunk-next-version.XXXXXX")
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/scripts" "$work/backend"
cp "$here/next-version.sh" "$work/scripts/"

# Each case runs on the right of a pipe (a subshell in most shells), so results go to a file.
: >"$work/results"

# check NAME CURRENT EXPECTED_OUTPUT EXPECTED_EXIT [MIN]; the changelog comes on stdin.
check() {
	name=$1 current=$2 want=$3 want_code=$4
	shift 4
	printf '[project]\nname = "vegapunk"\nversion = "%s"\n' "$current" >"$work/backend/pyproject.toml"
	cat >"$work/CHANGELOG.md"
	code=0
	got=$(sh "$work/scripts/next-version.sh" "$@" 2>/dev/null) || code=$?
	if [ "$got" = "$want" ] && [ "$code" = "$want_code" ]; then
		echo pass >>"$work/results"
	else
		echo fail >>"$work/results"
		printf 'FAIL %s: got "%s" (exit %s), want "%s" (exit %s)\n' "$name" "$got" "$code" "$want" "$want_code" >&2
	fi
}

# changelog HEADING ENTRY [HEADING ENTRY ...]: an Unreleased section, then a released one.
changelog() {
	printf '# Changelog\n\n## [Unreleased]\n\n<!-- Credit contributors: "- ... (thanks @x)". -->\n'
	while [ $# -ge 2 ]; do
		printf '\n### %s\n\n%s\n' "$1" "$2"
		shift 2
	done
	printf '\n## [0.0.1] - 2026-01-01\n\n### Removed\n\n- **Breaking:** an old entry.\n'
}

# Before 1.0
changelog Fixed '- A fix.' | check "0.x fixed is a patch" 0.1.0 0.1.1 0
changelog Security '- A fix.' | check "0.x security is a patch" 0.1.0 0.1.1 0
changelog Fixed '- A fix.' Security '- Another.' | check "0.x fixed and security" 0.1.0 0.1.1 0
changelog Added '- A thing.' | check "0.x added is a minor" 0.1.0 0.2.0 0
changelog Changed '- A thing.' | check "0.x changed is a minor" 0.1.3 0.2.0 0
changelog Deprecated '- A thing.' | check "0.x deprecated is a minor" 0.1.0 0.2.0 0
changelog Removed '- A thing.' | check "0.x removed is a minor" 0.1.0 0.2.0 0
changelog Fixed '- **Breaking:** a fix that breaks.' | check "0.x breaking is a minor" 0.1.0 0.2.0 0
changelog Fixed '- A fix.' Added '- A thing.' | check "0.x the largest wins" 0.4.2 0.5.0 0

# From 1.0
changelog Fixed '- A fix.' | check "1.x fixed is a patch" 1.2.3 1.2.4 0
changelog Security '- A fix.' | check "1.x security is a patch" 1.2.3 1.2.4 0
changelog Added '- A thing.' | check "1.x added is a minor" 1.2.3 1.3.0 0
changelog Changed '- A thing.' | check "1.x changed is a minor" 1.2.3 1.3.0 0
changelog Deprecated '- A thing.' | check "1.x deprecated is a minor" 1.2.3 1.3.0 0
changelog Removed '- A thing.' | check "1.x removed is a major" 1.2.3 2.0.0 0
changelog Changed '- **Breaking:** the port moved.' | check "1.x breaking is a major" 1.2.3 2.0.0 0
changelog Fixed '* **Breaking:** a star list.' | check "1.x breaking with a star" 1.2.3 2.0.0 0
changelog Changed '- Not **Breaking:** in the middle.' | check "1.x breaking must lead" 1.2.3 1.3.0 0

# Nothing to release
changelog | check "no headings" 0.1.0 "" 3
changelog Added '' Fixed '' | check "empty headings" 0.1.0 "" 3
printf '# Changelog\n\n## [Unreleased]\n\n## [0.1.0] - 2026-01-01\n\n### Added\n\n- Old.\n' \
	| check "entries only in a release" 0.1.0 "" 3
printf '# Changelog\n\n## [Unreleased]\n\n<!--\n### Added\n\n- Commented out.\n-->\n' \
	| check "entries in a comment" 0.1.0 "" 3

# Pre-releases
changelog Fixed '- A fix.' | check "after an rc comes its release" 1.0.0-rc.2 1.0.0 0

# The minimum
changelog Fixed '- A fix.' | check "a higher minimum wins" 0.1.0 1.0.0 0 1.0.0
changelog Added '- A thing.' | check "an equal minimum" 0.1.0 0.2.0 0 0.2.0
changelog Added '- A thing.' | check "a release candidate as minimum" 0.1.0 1.0.0-rc.1 0 1.0.0-rc.1
changelog Added '- A thing.' | check "a lower minimum is refused" 0.1.0 "" 1 0.1.5
changelog Added '- A thing.' | check "an rc below the release is refused" 0.1.0 "" 1 0.2.0-rc.1
changelog Added '- A thing.' | check "a minimum that isn't SemVer" 0.1.0 "" 1 1.2
changelog Added '- A thing.' | check "a minimum with a v" 0.1.0 "" 1 v1.2.3

# Bad input
changelog Added '- A thing.' | check "a bad current version" 1.2 "" 1
printf '# Changelog\n' | check "no Unreleased section" 0.1.0 "" 3

passed=$(grep -c pass "$work/results" || true)
failed=$(grep -c fail "$work/results" || true)
printf 'test-next-version: %d passed, %d failed\n' "$passed" "$failed"
[ "$failed" = 0 ] && [ "$passed" -gt 0 ]
