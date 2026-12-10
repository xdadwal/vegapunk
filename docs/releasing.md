# Releasing

A release is a version tag, GitHub release notes, and the image, published to GitHub Container Registry as `ghcr.io/xdadwal/vegapunk` for `linux/amd64` only (decided 2026-12-10; 0.3.0 also had `linux/arm64`, dropped the same day to save compute). Users clone the repository; `compose.yaml` names the image of the checked-out version and `scripts/setup.sh` pulls it, or builds it from the folder ([install guide](install.md#install)).

## Versioning policy

Vegapunk follows [Semantic Versioning 2.0.0](https://semver.org/spec/v2.0.0.html): `MAJOR.MINOR.PATCH`, one version for the whole project (the same in `backend/pyproject.toml` and `frontend/package.json`).

**While the version is 0.y.z**, Vegapunk is pre-release and a minor version (0.1 to 0.2) may include breaking changes. They are always listed under "Changed" or "Removed" in [CHANGELOG.md](../CHANGELOG.md), starting with **Breaking:**, so read it before upgrading. From 1.0.0 a breaking change makes a major version ([The changelog decides the version](#the-changelog-decides-the-version)). A patch version (0.1.0 to 0.1.1) has fixes only.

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

A release is cut by merging the release pull request. The `Release PR` workflow (`.github/workflows/release-pr.yml`) keeps one open, titled "Release X.Y.Z", from the branch `release/next` into `main`, and rebuilds it after every merge to `main`. Merging it tags the release and creates the GitHub release.

### Before the first release

Private vulnerability reporting must be on (repository Settings → Code security). Check it with `gh api repos/xdadwal/vegapunk/private-vulnerability-reporting`, which must report `{"enabled":true}`. It is already on. `SECURITY.md` tells people to report vulnerabilities that way.

### The changelog decides the version

Every pull request a user would notice adds a line under `## [Unreleased]` in `CHANGELOG.md`, under the heading that says what kind of change it is ([CONTRIBUTING.md](../CONTRIBUTING.md#changelog)). `scripts/next-version.sh` reads those headings and the current version and prints the next one:

| Under Unreleased | While 0.y.z | From 1.0.0 |
| --- | --- | --- |
| only `Fixed` or `Security` | patch (0.1.0 → 0.1.1) | patch (1.2.3 → 1.2.4) |
| any `Added`, `Changed` or `Deprecated` | minor (0.1.0 → 0.2.0) | minor (1.2.3 → 1.3.0) |
| any `Removed` | minor | major (1.2.3 → 2.0.0) |
| an entry that starts `- **Breaking:**` | minor | major |

A heading counts only when it has an entry. After a pre-release such as `1.0.0-rc.1` the next version is its release, `1.0.0`. With nothing under Unreleased there is no release pull request.

### 1. Check the release pull request

1. Open the pull request labelled `release`. Its description is that version's release notes, its one commit is what `scripts/release.sh` changed (the version in `backend/pyproject.toml`, `backend/uv.lock`, `frontend/package.json` and `frontend/package-lock.json`, the image's default tag in `compose.yaml` (`${VEGAPUNK_VERSION:-X.Y.Z}`), and the Unreleased entries moved under `## [X.Y.Z] - <date>`), and CI runs on it like any pull request.
2. Check the [dependencies updated by hand](#dependencies-updated-by-hand).
3. To fix a changelog entry, change it on `main` (a pull request like any other), not on `release/next`: the release pull request is rebuilt from `main` after the merge, and anything committed to `release/next` by hand is lost.
4. To release a higher version than the changelog asks for (a `1.0.0`, or a release candidate such as `1.0.0-rc.1`), run the workflow by hand: Actions → Release PR → Run workflow, with `version` set. A version lower than the changelog's is refused. The next merge to `main` goes back to the changelog's version, so run it again after that merge if you still want yours.

### 2. Merge it

Merge it once CI is green. The push to `main` runs the `Release PR` workflow again, which sees that the version in `backend/pyproject.toml` has no tag yet and that `CHANGELOG.md` has entries for it, and:

1. creates the annotated tag `vX.Y.Z` ("Vegapunk X.Y.Z") on the commit that set the version, the release pull request's merge;
2. runs `.github/workflows/release.yml` for it (below);
3. deletes `release/next`, since Unreleased is now empty. The next merge that adds a changelog entry opens a new release pull request.

### What the release workflow does

`.github/workflows/release.yml` runs on a pushed `vX.Y.Z` tag, or called by the `Release PR` workflow with the version:

1. **verify** checks that the tag is on `main`, that it matches the version in `backend/pyproject.toml`, `frontend/package.json`, `frontend/package-lock.json`, `backend/uv.lock` and `compose.yaml`'s image tag, and that `CHANGELOG.md` has entries for it. It also chooses the image's tags (below).
2. **ci** runs the whole of `ci.yml`: lint, tests with coverage, the frontend build, and the image build with the smoke test.
3. **image** (only if both passed) builds the image for `linux/amd64` on `ubuntu-latest`, with a GitHub Actions build cache. (Another platform is one more entry in the job's matrix: `linux/arm64` ran on the native `ubuntu-24.04-arm` for 0.3.0.) Each one is started and must become healthy and answer `/api/health` and `/api/setup/status` before it is pushed, by digest only, to `ghcr.io/<owner>/<repo>` (the repository's name, lowercased). The image carries OCI labels: source, version, revision (the tagged commit) and license (MIT).
4. **merge** makes the image index from the platforms' digests (one, amd64, today) (`docker buildx imagetools create`), tags it, and pushes a build provenance attestation beside it (`actions/attest-build-provenance`), which anyone can check with `gh attestation verify oci://ghcr.io/xdadwal/vegapunk:X.Y.Z -R xdadwal/vegapunk`.
5. **release** (only once the image is published) creates the GitHub release with `gh release create`, unless it exists already. The notes are that version's changelog section, from `scripts/release-notes.sh`. A version that starts with `0.` or has a suffix such as `-rc.1` is marked as a pre-release.

**Image tags.** `X.Y.Z` always. `X.Y` too, unless a higher `X.Y.Z` is already released. `latest` only from 1.0.0, and only for the highest release: **while the version is 0.y.z there is no `latest`**, so nobody gets a pre-1.0 image by accident. A pre-release (`1.0.0-rc.1`) is tagged with its own version only. Re-running a release pushes the same tags again, which replaces them with the new build of the same commit and never fails because a tag exists; `X.Y` and `latest` never move back to an older release.

**Permissions.** Only the image and merge jobs can write packages (`packages: write`, with the workflow's `GITHUB_TOKEN`), and only merge can attest (`id-token: write`, `attestations: write`). When `release-pr.yml` calls `release.yml`, its calling job grants these, since a called workflow's jobs get at most what the caller gives.

**The package's visibility.** The first push creates the package `vegapunk` under the owner's packages. If it shows as private, make it public once (the package's settings → Change visibility), and check that it is connected to this repository (the `org.opencontainers.image.source` label normally does that).

### The workflow's identity

The `Release PR` workflow acts as the project's GitHub App when the repository has the variable `RELEASE_APP_ID` (the app's App ID or Client ID) and the secret `RELEASE_APP_KEY` (its private key), set under Settings → Secrets and variables → Actions. The app is installed on this repository only, with Contents and Pull requests set to Read and write. Its commit on `release/next` is signed and shows as the app, CI runs on the release pull request, its tag push starts `release.yml`, and `release.yml` creates the GitHub release with the app's token too, so the release shows as the app. Every token it asks for has Contents (and, in the `Release PR` workflow's prepare job, Pull requests) only: GitHub refuses a token that asks for a permission the app doesn't have. When `release-pr.yml` calls `release.yml`, it passes the secret with `secrets: inherit`.

Without them it falls back to `GITHUB_TOKEN` (the release then shows as github-actions[bot]) (the repository setting "Allow GitHub Actions to create and approve pull requests" must be on). That works, with two differences, because GitHub starts no workflow for what `GITHUB_TOKEN` pushes: the `Release PR` workflow calls `release.yml` itself after tagging, and CI does not start on the release pull request, so close and reopen it to run the checks before merging.

Either way the release is published once: with the app the tag push runs `release.yml` and the workflow doesn't call it; with `GITHUB_TOKEN` the tag push runs nothing and the workflow calls it; and `release.yml` leaves a release that exists already alone.

### If the release fails

Read the failed job. If the tag is right and something passing by (a flaky test, an outage) failed, re-run the failed jobs. Otherwise undo the tag:

```
git push origin --delete vX.Y.Z
gh release delete vX.Y.Z --yes    # only if the release was already created
```

If the merge job already pushed the image, its tags stay until the release is redone (which pushes them again) or you delete that version under the repository's Packages → `vegapunk` → Manage versions. A version pushed by digest only (the image job ran, merge didn't) has no tag and does no harm.

Fix the problem with a pull request (a version file that is out of step, a failing test, an empty changelog section) and merge it. As long as the version in `main` has no tag and has changelog entries, the next run of the `Release PR` workflow tags it again, on the commit that set the version; run it by hand (Actions → Release PR → Run workflow) to do it at once. If the fix had to change that commit's content, tag the fixed commit by hand instead (below). Do not move a tag that someone may already have used: if the release was public for a while, publish a patch version instead.

### By hand

If the workflow can't be used, the release can be cut the old way:

1. Check that the entries for this release are under `## [Unreleased]` in `CHANGELOG.md`, and that CI is green on `main`. `sh scripts/next-version.sh` prints the version the changelog asks for.
2. On a branch, run `make release VERSION=X.Y.Z` (or `sh scripts/release.sh X.Y.Z`). It needs `git`, `uv` and `npm`, a clean tree, and a version like `1.2.3` or `1.2.3-rc.1`. It:
   - sets the version in `backend/pyproject.toml`, `frontend/package.json` and `frontend/package-lock.json`, and runs `uv lock` so `backend/uv.lock` matches (the Docker build fails on a stale lock file);
   - moves the `## [Unreleased]` entries under `## [X.Y.Z] - <today, UTC>` and leaves `## [Unreleased]` empty;
   - refuses a bad version, an existing tag, uncommitted changes and an empty Unreleased section.

   It commits, tags and pushes nothing. If `CHANGELOG.md` already has a section for that version (0.1.0 had one from before it was released), the Unreleased entries are merged into it: each `### Added`, `### Changed`, `### Fixed`, `### Removed` or `### Security` list goes to the top of the same heading in that section, a heading it lacks is added at its end, and the section gets today's date. Only the newest version's section can be reused.
3. Review `git diff`, commit, and open a pull request. Merge it once CI is green. The `Release PR` workflow tags it on that merge, as it does a release pull request.
4. If the workflow can't run at all, tag by hand from an up-to-date `main`:

   ```
   git tag -a vX.Y.Z -m "Vegapunk X.Y.Z"
   git push origin vX.Y.Z
   ```

   Pushing the tag runs `release.yml`.

## Dependencies updated by hand

Dependabot does not bump these, so check them when preparing a release: `logpose`, a git dependency pinned to a tag in `backend/pyproject.toml` (change the tag, then run `uv lock`), and the digest-pinned proxy image in `compose.socket-proxy.yaml` (see [the image](socket-proxy.md#the-image) in the socket proxy guide).
