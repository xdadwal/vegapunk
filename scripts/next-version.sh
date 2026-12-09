#!/bin/sh
# Print the next version, worked out from the current version (backend/pyproject.toml) and the
# "### " headings under "## [Unreleased]" in CHANGELOG.md. It changes nothing.
#
#   sh scripts/next-version.sh           # e.g. 0.2.0
#   sh scripts/next-version.sh 1.0.0     # at least 1.0.0
#
# A heading counts only if it has an entry ("- ..." line) under it. Before 1.0:
#   Fixed, Security only                      -> patch (0.1.0 -> 0.1.1)
#   any Added, Changed, Deprecated, Removed   -> minor (0.1.0 -> 0.2.0)
#   an entry that starts "- **Breaking:"      -> minor
# From 1.0:
#   Fixed, Security only                      -> patch
#   any Added, Changed, Deprecated            -> minor
#   any Removed, or a "- **Breaking:" entry   -> major
# Another heading counts as a patch. If the current version is a pre-release (1.0.0-rc.1), the
# next version is the release it led to (1.0.0).
#
# The optional MIN (X.Y.Z or X.Y.Z-rc.N) is used when it is higher than the computed version;
# a lower MIN is refused.
#
# Exit codes: 0 the version is printed; 3 Unreleased has no entries (nothing is printed);
# 1 anything else (a message on stderr).
set -eu

cd "$(dirname "$0")/.."

fail() { printf 'next-version: %s\n' "$*" >&2; exit 1; }

semver='^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(-rc\.[1-9][0-9]*)?$'

[ $# -le 1 ] || fail "usage: sh scripts/next-version.sh [MIN]"
min=${1:-}
if [ -n "$min" ] && ! printf '%s\n' "$min" | grep -Eq "$semver"; then
	fail "'$min' is not a version like 1.2.3 (or 1.2.3-rc.1)."
fi
[ -f backend/pyproject.toml ] || fail "backend/pyproject.toml not found."
[ -f CHANGELOG.md ] || fail "CHANGELOG.md not found."

current=$(sed -n 's/^version = "\(.*\)"$/\1/p' backend/pyproject.toml | head -n 1)
printf '%s\n' "$current" | grep -Eq "$semver" \
	|| fail "backend/pyproject.toml has no version like 1.2.3 (found '$current')."

# The largest change named in Unreleased: none, patch, minor or major (as 0 to 3), split into
# "plain" (by heading) and whether a Breaking entry or a Removed heading was seen.
kinds=$(awk '
	index($0, "## [") == 1 { if (on) exit; on = (index($0, "## [Unreleased]") == 1); next }
	!on { next }
	/<!--/ { incomment = 1 }
	incomment { if (/-->/) incomment = 0; next }
	/^### / { h = $0; sub(/^### +/, "", h); sub(/[ \t\r]+$/, "", h); next }
	/^[-*][ \t]+[^ \t]/ {
		if (h == "") next
		any = 1
		if (h == "Added" || h == "Changed" || h == "Deprecated") minor = 1
		else if (h == "Removed") removed = 1
		if ($0 ~ /^[-*][ \t]+\*\*Breaking:/) breaking = 1
	}
	END { printf "%d %d %d %d\n", any, minor, removed, breaking }
' CHANGELOG.md)
read -r any minor removed breaking <<KINDS
$kinds
KINDS
[ "$any" = 1 ] || exit 3

core=${current%%-*}
major=${core%%.*}
rest=${core#*.}
mid=${rest%%.*}
patch=${rest#*.}

if [ "$current" != "$core" ]; then
	next=$core
elif [ "$major" = 0 ]; then
	if [ "$minor" = 1 ] || [ "$removed" = 1 ] || [ "$breaking" = 1 ]; then
		next="0.$((mid + 1)).0"
	else
		next="0.$mid.$((patch + 1))"
	fi
elif [ "$removed" = 1 ] || [ "$breaking" = 1 ]; then
	next="$((major + 1)).0.0"
elif [ "$minor" = 1 ]; then
	next="$major.$((mid + 1)).0"
else
	next="$major.$mid.$((patch + 1))"
fi

# SemVer order for X.Y.Z and X.Y.Z-rc.N: prints -1, 0 or 1 for a compared with b.
compare() {
	printf '%s %s\n' "$1" "$2" | awk '
		function key(v,   c, p, n) {
			c = v; p = ""
			if (index(v, "-")) { c = substr(v, 1, index(v, "-") - 1); p = substr(v, index(v, "-rc.") + 4) }
			split(c, n, ".")
			# A release sorts after its release candidates.
			return sprintf("%010d%010d%010d", n[1], n[2], n[3]) (p == "" ? "z" : sprintf("%010d", p))
		}
		{ a = key($1); b = key($2); print (a < b) ? -1 : (a > b) ? 1 : 0 }'
}

if [ -n "$min" ]; then
	case $(compare "$min" "$next") in
		-1) fail "$min is lower than $next, the version the changelog asks for." ;;
		*) next=$min ;;
	esac
fi
[ "$(compare "$next" "$current")" = 1 ] || fail "$next is not higher than the current version $current."

printf '%s\n' "$next"
