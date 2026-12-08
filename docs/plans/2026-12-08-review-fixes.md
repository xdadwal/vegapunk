# Review fixes (2026-12-08)

A whole-code review (three reviewers: backend security, backend logic, frontend) found one serious
defect and a number of smaller ones. The owner chose what to fix:
both critical issues, the medium security issues, the Limits "Try again", and the lower issues as
needed. The medium correctness issues (review quiet lost when a finding is pruned, the restart-loop
false positive after a capture gap) are left for later. One branch, `review-fixes`, one PR.

Vegapunk will run on its own sub-domain. The host-only session cookie is then never sent to a sibling
sub-domain, but a sibling is still the same *site*, so `SameSite=Lax` does not stop its requests or
frames. Requiring the app header on every write and refusing to be framed (below) close that.

## Decisions

- **D1. The administrator sees the exact command a request runs.** Redaction exists for what reaches
  the AI provider, not for the owner. A request's command is returned in full (it is at most 4,000
  characters, `check_command`), never redacted or cut, so "Run" runs exactly what the card shows.
  The `hidden` field, the hidden-part note and the hidden-echo 422 go. Steps keep storing a redacted
  input as before.
- **D2. Every non-GET `/api` route needs `X-Requested-With: vegapunk`**, sign-out excepted, whatever
  its body, so CSRF protection no longer rests on FastAPI's content-type default. The frontend
  already sends it on every non-GET request (`api.ts`). A test pins it for every route.
- **D3. Security headers on every response:** `X-Frame-Options: DENY`,
  `Content-Security-Policy: frame-ancestors 'none'`, `X-Content-Type-Options: nosniff`,
  `Referrer-Policy: same-origin`.
- **D4. The Compose folder is data.** `plain_folder` refuses whitespace, and the folder appears in
  the prompt only between the random data markers, marked as data read from a container label.
- **D5. Docs:** install and README say to give Vegapunk its own hostname (a sub-domain), not a port
  beside other web apps on one hostname.

## Tasks

Backend (security; Opus):
1. D1 in `api/fixes.py` (`_request_view`, the run route) and `fixes/execute.py`; tests.
2. D2: app-wide check (a router-level dependency on the `/api` routers, or middleware), sign-out
   exempt; a test that walks every non-GET route and expects 403 without the header.
3. D3: middleware in `app.py`; test.
4. D4 in `ai/prompt.py` (`plain_folder`, `host_line`) and wherever the folder reaches a prompt; tests.
5. `fixes/execute.py:261-274`: everything after `start_request` claims a request runs inside the
   `try/finally` that finishes it and settles, so a database error never leaves it `running`.

Backend (lower; Opus, same agent):
6. `fixes.propose` stores a fix only for an open finding (same transaction).
7. `ai/history.py` `_notes` ignores the recorder's `omitted` note; the recorder keeps room so the
   final notes, answer and error events are always kept past the 200-event cap.
8. `watch/rules.py` `_disk` reads only a fresh host sample (same freshness as `_filesystems`).
9. A second OOM kill held by the cooldown gets a waiting text instead of "shortly".
10. `scripts/setup.sh`: add a newline before appending to a `.env` that lacks one.
11. `capture/rollup.py` comment: `fix_keep` is 30 days.

Frontend (Sonnet):
12. `FixPanel.tsx:131` host fix text: commands run as the user Vegapunk runs as; root asks again one
    command at a time.
13. D1 in the request card: drop `hidden` and its notes.
14. `SettingsLimits.tsx`: the save-failure alert no longer reloads (and discards) drafts; offer
    "Reload the file" only for the 409 conflict, and clear the failure after a successful load.
15. `AgentRuns.tsx`: keep polling after a failed request, and say it couldn't refresh.
16. `AuthProvider.tsx`: a stable `request`, so Settings tabs never reload and lose drafts.
17. `Agent.tsx`: no send while the subject (`about`, `container`, `host`) is still being looked up.
18. `format.ts`: show the year when it isn't the current UTC year.
19. Copy: daily check hint (an agent run, up to 60 requests), Investigation hint names temperature,
    `ContainerRepo.tsx` ("only a fix you approve can"), Agent empty-chat line, "Why?" hints for host
    subjects, backticks in the Prompts label, dead `Chat with agent` ternaries, History's header link
    `quiet`.

Docs (lead): AGENTS.md (capture interval default 30 s, `HostShell.stop_probes`, D1 to D4),
`docs/host-fixes.md` (D1), `docs/install.md` (interval, D5), `CHANGELOG.md`.

Checks: `make check`.
