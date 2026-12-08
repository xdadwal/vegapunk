# First release: docs, release pipeline, walkthroughs (2026-12-08)

Everything a first public release of Vegapunk needs. Branch `release-prep`, stacked on PR #68
(`review-fixes`); retarget to `main` once #68 is merged.

## Decisions (owner, 2026-12-08)

- **D1. The first tagged release is 0.1.0.** The changelog's existing `0.1.0 - 2026-11-27` section
  and today's Unreleased entries become one `0.1.0` section, dated release day.
- **D2. No published image.** A release is a tag, a GitHub release with notes from `CHANGELOG.md`,
  and the source; users build with `scripts/setup.sh` as before.
- **D3. Walkthroughs live in the repository**, in `docs/guide/`, versioned with the code.
- **D4. Screenshots and the demo GIF are recaptured** from a throwaway demo instance with sample
  containers. The agent answer comes from the owner's cloud provider, which the owner enters in the
  demo instance (Claude never handles the key); never the local model.

## Already in place (keep, check for accuracy)

LICENSE (MIT), CODE_OF_CONDUCT, CONTRIBUTING, SECURITY (private vulnerability reporting is on),
SUPPORT, GOVERNANCE, MAINTAINERS, issue forms, PR template, CODEOWNERS, Dependabot, CI, CodeQL,
dependency review; docs: install, development, agent-setup, host-fixes, socket-proxy, evals,
known-issues, releasing. Discussions are on; repository description and topics are set.

## Tasks

**A. Release pipeline**
1. `scripts/release.sh X.Y.Z`: sets the version in `backend/pyproject.toml`, `frontend/package.json`
   and `package-lock.json` (`npm version --no-git-tag-version`), runs `uv lock`, moves the
   Unreleased entries under `## [X.Y.Z] - <today UTC>` (leaving an empty Unreleased) and updates the
   compare links if any; refuses a dirty tree, a version that isn't SemVer, or an empty Unreleased.
   It doesn't commit, tag or push: it prints the next commands.
2. `scripts/release-notes.sh X.Y.Z`: prints that version's changelog section (used by the workflow).
3. `.github/workflows/release.yml`, on a pushed `v*.*.*` tag: checks the tag matches every version
   file and that the changelog has a non-empty section for it; runs the CI jobs (`ci.yml` gains
   `workflow_call`); builds the image and runs the smoke test; then creates the GitHub release
   (`gh release create`, notes from `release-notes.sh`, pre-release while 0.y.z). Least-privilege
   permissions (`contents: write` only on the release job), pinned actions as in `ci.yml`.
4. `docs/releasing.md` rewritten around the script and the workflow; a Makefile target `release`.

**B. Documentation**
5. `docs/guide/`: walkthroughs, each task-shaped, with what you see on screen and what Vegapunk does:
   `README.md` (index), `getting-started.md` (first sign-in, AI provider, first look around),
   `findings.md` (where findings come from, the agent's states, reviewing with a reason, the Subject
   filter), `fixes.md` (proposing, approving, permission levels, verification and rollback, host fixes
   and root commands in sequence), `chat.md` (asking the agent, chats about a finding, container or
   host, History, chat details, thinking), `settings.md` (each Settings tab, the settings file,
   prompts, GitHub), `troubleshooting.md` pointer to install.md's section.
6. `docs/README.md`: an index of every doc, for users and for contributors.
7. Accuracy pass over README, install, host-fixes, SECURITY, CONTRIBUTING, SUPPORT, known-issues and
   development against AGENTS.md and the code (e.g. "at most 20 investigations a day" is 100 now;
   capture every 30 s; PR #68's changes). README links the guide; its status line says 0.1.0.
8. `THIRD_PARTY_NOTICES.md`: what the built image bundles under its own license (IBM Plex fonts,
   OFL-1.1; Lucide icons, ISC; logpose; the main Python and npm runtime dependencies), linked from
   README's License section.
9. CONTRIBUTING: how a release is cut (link), and Recognition kept.

**C. Screenshots** (after A and B)
10. Demo instance under its own Compose project with sample containers, recapture with
    `docs/images/capture.mjs` and `make-demo.mjs`, update `docs/images/README.md` and the README
    captions; remove the demo instance afterwards.

**Lead:** AGENTS.md (release pipeline, guide, notices), the final changelog via `release.sh` on
release day, `make check`, smoke test.
