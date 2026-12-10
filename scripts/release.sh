#!/bin/sh
# Prepare a release: set the version everywhere (compose.yaml's image tag included) and move the
# changelog's Unreleased entries into the version's section. It changes files only; it never
# commits, tags or pushes.
#
#   sh scripts/release.sh 0.2.0          # or: make release VERSION=0.2.0
#
# It refuses a version that isn't X.Y.Z (or X.Y.Z-rc.N), a tag that already exists, a tree with
# uncommitted changes to tracked files, and an empty Unreleased section.
#
# If CHANGELOG.md already has a section for the version (0.1.0 had one from before it was
# released), the Unreleased entries are merged into it: each "### Heading" (Added, Changed,
# Fixed, ...) of Unreleased goes to the top of the same heading in that section, a heading the
# section lacks is added at its end, and the section is re-dated to today (UTC). Only the newest
# version's section can be reused.
set -eu

cd "$(dirname "$0")/.."

fail() { printf 'release: %s\n' "$*" >&2; exit 1; }

[ $# -eq 1 ] || fail "usage: sh scripts/release.sh X.Y.Z"
version=$1
case $version in
	[0-9]*.[0-9]*.[0-9]*) ;;
	*) fail "'$version' is not a version like 1.2.3." ;;
esac
if ! printf '%s\n' "$version" | grep -Eq '^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(-rc\.[1-9][0-9]*)?$'; then
	fail "'$version' is not a version like 1.2.3 (or 1.2.3-rc.1)."
fi

command -v git >/dev/null 2>&1 || fail "git is not installed."
command -v uv >/dev/null 2>&1 || fail "uv is not installed (it updates backend/uv.lock)."
command -v npm >/dev/null 2>&1 || fail "npm is not installed (it updates the frontend version)."
for f in CHANGELOG.md backend/pyproject.toml frontend/package.json compose.yaml; do
	[ -f "$f" ] || fail "$f not found."
done

[ -z "$(git status --porcelain --untracked-files=no)" ] || fail "the working tree has uncommitted changes. Commit or stash them first."
if git rev-parse -q --verify "refs/tags/v$version" >/dev/null; then
	fail "the tag v$version already exists."
fi

today=$(date -u +%Y-%m-%d)
tmp=$(mktemp "${TMPDIR:-/tmp}/vegapunk-release.XXXXXX")
trap 'rm -f "$tmp" "$tmp.2"' EXIT

# Build the new changelog in $tmp. Two passes over the file: the first collects the Unreleased
# subsections, the second writes the result.
code=0
awk -v v="$version" -v today="$today" '
function is_heading(line) { return index(line, "## [") == 1 }
function is_unreleased(line) { return index(line, "## [Unreleased]") == 1 }
function is_version(line) { return index(line, "## [" v "]") == 1 }
function trim(s) { sub(/[ \t\r]+$/, "", s); return s }
function out(line) { print line; lastblank = (line ~ /^[ \t]*$/) }
function gap() { if (!lastblank) out("") }
FNR == NR {
	if (is_heading($0)) {
		inunrel = is_unreleased($0)
		if (inunrel) seen_unrel = 1
		else if (seen_unrel) {
			nver++
			if (is_version($0)) { if (nver == 1) existing = 1; else late = 1 }
		}
		cur = ""
		next
	}
	if (!inunrel) next
	if ($0 ~ /^### /) {
		cur = trim(substr($0, 5))
		if (!(cur in body)) { order[++nsec] = cur; body[cur] = "" }
		next
	}
	if (cur == "") next
	if ($0 ~ /^[ \t]*$/) { if (body[cur] == "" || body[cur] ~ /\n\n$/) next }
	else has[cur] = 1
	body[cur] = body[cur] $0 "\n"
	next
}
FNR == 1 {
	if (!seen_unrel) exit 5
	if (late) exit 4
	for (i = 1; i <= nsec; i++) {
		s = order[i]
		b = body[s]
		sub(/^([ \t]*\n)+/, "", b)
		sub(/(\n[ \t]*)+\n?$/, "\n", b)
		body[s] = b
		if (has[s]) any = 1
	}
	if (!any) exit 3
}
function emit_new(   i, s) {
	gap()
	out("## [" v "] - " today)
	for (i = 1; i <= nsec; i++) {
		s = order[i]
		if (!has[s]) continue
		out("")
		out("### " s)
		printf "%s", body[s]
		lastblank = 0
	}
	out("")
}
function flush_missing(   i, s) {
	for (i = 1; i <= nsec; i++) {
		s = order[i]
		if (has[s] && !(s in seen)) {
			gap()
			out("### " s)
			out("")
			printf "%s", body[s]
			lastblank = 0
			out("")
		}
	}
}
{
	if (is_heading($0)) {
		if (state == "version") flush_missing()
		if (is_unreleased($0)) { state = "unreleased"; skipping = 0; out($0); next }
		if (state == "unreleased" && !existing) emit_new()
		gap()
		if (is_version($0)) { state = "version"; out("## [" v "] - " today); next }
		state = "other"; out($0); next
	}
	if (state == "unreleased") {
		if ($0 ~ /^### /) skipping = 1
		if (!skipping) out($0)
		next
	}
	if (state == "version") {
		if ($0 ~ /^### /) {
			h = trim(substr($0, 5)); seen[h] = 1
			out($0)
			if ((h in body) && has[h]) {
				out("")
				printf "%s", body[h]
				lastblank = 0
				skipblank = 1
			}
			next
		}
		if (skipblank) { if ($0 ~ /^[ \t]*$/) next; skipblank = 0 }
		out($0); next
	}
	out($0)
}
END {
	if (state == "version") flush_missing()
	if (state == "unreleased" && !existing) emit_new()
}
' CHANGELOG.md CHANGELOG.md >"$tmp" || code=$?
case $code in
	0) ;;
	3) fail "CHANGELOG.md has no entries under '## [Unreleased]'. Write the changelog first." ;;
	4) fail "CHANGELOG.md has a section for $version, but it is not the newest one. Only the newest version can be reused." ;;
	5) fail "CHANGELOG.md has no '## [Unreleased]' section." ;;
	*) fail "could not rewrite CHANGELOG.md." ;;
esac

if grep -q "^## \[$version\]" CHANGELOG.md; then
	merged=1
else
	merged=0
fi

# Versions. pyproject.toml: the first top-level `version = "..."` line (the [project] one).
grep -q '^version = "' backend/pyproject.toml || fail "could not find the version line in backend/pyproject.toml."
awk -v v="$version" '!done && /^version = "/ { print "version = \"" v "\""; done = 1; next } { print }' \
	backend/pyproject.toml >"$tmp.2"
cat "$tmp.2" >backend/pyproject.toml

# compose.yaml: the published image's default tag, `${VEGAPUNK_VERSION:-X.Y.Z}`.
grep -q 'VEGAPUNK_VERSION:-[^}]*}' compose.yaml || fail "could not find the image's version in compose.yaml."
sed "s/VEGAPUNK_VERSION:-[^}]*}/VEGAPUNK_VERSION:-$version}/" compose.yaml >"$tmp.2"
cat "$tmp.2" >compose.yaml

printf 'release: setting the version in frontend/package.json and package-lock.json...\n'
(cd frontend && npm version "$version" --no-git-tag-version --allow-same-version >/dev/null) \
	|| fail "npm version failed. Undo with: git checkout -- ."
printf 'release: updating backend/uv.lock...\n'
(cd backend && uv lock >/dev/null) || fail "uv lock failed. Undo with: git checkout -- ."

cat "$tmp" >CHANGELOG.md

if grep -Eq '^\[(Unreleased|[0-9][^]]*)\]: ' CHANGELOG.md; then
	printf 'release: note: CHANGELOG.md has compare links. Add one for %s by hand.\n' "$version"
fi

if [ "$merged" = 1 ]; then
	printf 'release: %s already had a changelog section: merged the Unreleased entries into it and dated it %s.\n' "$version" "$today"
else
	printf 'release: moved the Unreleased entries under "## [%s] - %s".\n' "$version" "$today"
fi

cat <<NEXT

Version $version is set. Next:

  1. Review:   git diff
  2. Commit and open a pull request:
               git switch -c release-$version
               git commit -am "Release $version"
               git push -u origin release-$version
  3. Merge it once CI is green. The Release PR workflow then tags v$version on main and
     publishes the release (docs/releasing.md). Without it, tag and push by hand:
               git switch main && git pull
               git tag -a v$version -m "Vegapunk $version"
               git push origin v$version
NEXT
