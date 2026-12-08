# Releasing

Nothing is published to a registry. A release is a version tag and GitHub release notes; users build the image from the repository with `docker compose up --build`.

## Versioning policy

Vegapunk follows [Semantic Versioning 2.0.0](https://semver.org/spec/v2.0.0.html): `MAJOR.MINOR.PATCH`, one version for the whole project (the same in `backend/pyproject.toml` and `frontend/package.json`).

**While the version is 0.y.z**, Vegapunk is pre-release and a minor version (0.1 to 0.2) may include breaking changes. They are always listed under "Changed" or "Removed" in [CHANGELOG.md](../CHANGELOG.md), so read it before upgrading. A patch version (0.1.0 to 0.1.1) has fixes only.

**What counts as a stable interface**, so that breaking it is a breaking change:

- the environment variables documented in the [install guide](install.md#configuration);
- the documented options of `compose.yaml` and `compose.socket-proxy.yaml` (the port, `DOCKER_GID`, the data volume, the socket proxy setup);
- the data directory: a newer version opens a data directory written by an older one, and updates it on start with forward-only migrations.

**What is not a stable interface**, and can change in any release:

- the HTTP API under `/api`, which exists for Vegapunk's own web interface;
- the database schema itself, beyond the promise that migrations carry existing data forward;
- the agent's prompt, its tools and what they return.

**Deprecations.** Where practical, something that will be removed is announced as deprecated in the changelog at least one minor release before it is removed.

**Supported versions.** Only the latest release is supported and gets security fixes; see [SECURITY.md](../SECURITY.md#supported-versions).

**Upgrades are forward-only.** An older version refuses a database written by a newer one, so going back means restoring a backup taken before the upgrade ([Upgrading](install.md#upgrading)).

## Cutting a release

A release is cut in three steps: prepare it with a script, merge it, tag it. The tag starts a workflow that checks everything and creates the GitHub release.

### Before the first release

Private vulnerability reporting must be on (repository Settings → Code security). Check it with `gh api repos/xdadwal/vegapunk/private-vulnerability-reporting`, which must report `{"enabled":true}`. It is already on. `SECURITY.md` tells people to report vulnerabilities that way.

### 1. Prepare

1. Check that the entries for this release are under `## [Unreleased]` in `CHANGELOG.md`, and that CI is green on `main`.
2. Check the [dependencies updated by hand](#dependencies-updated-by-hand).
3. On a branch, run `make release VERSION=X.Y.Z` (or `sh scripts/release.sh X.Y.Z`). It needs `git`, `uv` and `npm`, a clean tree, and a version like `1.2.3` or `1.2.3-rc.1`. It:
   - sets the version in `backend/pyproject.toml`, `frontend/package.json` and `frontend/package-lock.json`, and runs `uv lock` so `backend/uv.lock` matches (the Docker build fails on a stale lock file);
   - moves the `## [Unreleased]` entries under `## [X.Y.Z] - <today, UTC>` and leaves `## [Unreleased]` empty;
   - refuses a bad version, an existing tag, uncommitted changes and an empty Unreleased section.

   It commits, tags and pushes nothing. If `CHANGELOG.md` already has a section for that version (0.1.0 had one from before it was released), the Unreleased entries are merged into it: each `### Added`, `### Changed`, `### Fixed`, `### Removed` or `### Security` list goes to the top of the same heading in that section, a heading it lacks is added at its end, and the section gets today's date. Only the newest version's section can be reused.
4. Review `git diff`, commit, and open a pull request. Merge it once CI is green.

### 2. Tag

From an up-to-date `main`:

```
git tag -a vX.Y.Z -m "Vegapunk X.Y.Z"
git push origin vX.Y.Z
```

### 3. What the workflow does

Pushing a `vX.Y.Z` tag runs `.github/workflows/release.yml`:

1. **verify** checks that the tag matches the version in `backend/pyproject.toml`, `frontend/package.json`, `frontend/package-lock.json` and `backend/uv.lock`, and that `CHANGELOG.md` has entries for it.
2. **ci** runs the whole of `ci.yml`: lint, tests with coverage, the frontend build, and the image build with the smoke test.
3. **release** (only if both passed) creates the GitHub release with `gh release create`. The notes are that version's changelog section, from `scripts/release-notes.sh`. A version that starts with `0.` or has a suffix such as `-rc.1` is marked as a pre-release.

Nothing is built or pushed to a registry. The release is the tag, the notes and the source.

### If the workflow fails

Read the failed job, then undo the tag and try again:

```
git push origin --delete vX.Y.Z
git tag -d vX.Y.Z
gh release delete vX.Y.Z --yes    # only if the release was already created
```

Fix the problem with a pull request (a version file that is out of step, a failing test, an empty changelog section), merge it, and tag again. Do not move a tag that someone may already have used: if the release was public for a while, publish a patch version instead.

## Dependencies updated by hand

Dependabot does not bump these, so check them when preparing a release: `logpose`, a git dependency pinned to a tag in `backend/pyproject.toml` (change the tag, then run `uv lock`), and the digest-pinned proxy image in `compose.socket-proxy.yaml` (see [the image](socket-proxy.md#the-image) in the socket proxy guide).

## Publishing later

To publish an image, add a workflow that builds the image on a version tag and pushes it to a registry, and point `compose.yaml` at it with an `image:` line.
