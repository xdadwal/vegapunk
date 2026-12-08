#!/bin/sh
# Print one version's section of CHANGELOG.md (without its heading), for the release notes.
#
#   sh scripts/release-notes.sh 0.1.0
#
# Exits 1 with a message on stderr if the version has no section or the section is empty.
set -eu

cd "$(dirname "$0")/.."

fail() { printf 'release-notes: %s\n' "$*" >&2; exit 1; }

[ $# -eq 1 ] || fail "usage: sh scripts/release-notes.sh X.Y.Z"
version=$1
case $version in
	[0-9]*.[0-9]*.[0-9]*) ;;
	*) fail "'$version' is not a version like 1.2.3." ;;
esac
[ -f CHANGELOG.md ] || fail "CHANGELOG.md not found."

notes=$(awk -v v="$version" '
	index($0, "## [") == 1 {
		if (on) exit
		if (index($0, "## [" v "]") == 1) { on = 1; next }
	}
	on { lines[++n] = $0 }
	END {
		first = 1; last = n
		while (first <= last && lines[first] ~ /^[ \t]*$/) first++
		while (last >= first && lines[last] ~ /^[ \t]*$/) last--
		for (i = first; i <= last; i++) print lines[i]
	}
' CHANGELOG.md)

[ -n "$notes" ] || fail "CHANGELOG.md has no entries under '## [$version]'."
printf '%s\n' "$notes"
