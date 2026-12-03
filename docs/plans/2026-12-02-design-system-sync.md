# Design system sync: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Every screen follows the Vegapunk design system: the components it defines are used where they apply, its brand-book rules hold on every page, and future screens have the reference in the repo.

**Reference (now in the repo, owner request 2026-12-02):** `docs/design/brand-book.md` (the design system's README: content fundamentals, visual foundations, agent voice, iconography), `docs/design/components/*.md` (component guidelines), `docs/design/components.d.ts` (component props), `docs/design/bundle.css` (the design system's stylesheet), `docs/design/tokens.json`. The canonical source stays the design-system artifact; these are copies.

## Global Constraints
- `frontend/src/styles/components.css` stays a verbatim copy of the design system's stylesheet: replace it with `docs/design/bundle.css` (do not hand-edit it). App-only rules stay in `styles/base.css` and page CSS.
- React components follow the props in `docs/design/components.d.ts` and the rules in `docs/design/components/<Name>.md`, rendering the design system's class names (`vp-approval`, `vp-dialog`, `vp-log`, …) so the stylesheet applies unchanged.
- Brand-book rules on every page: 12-hour times with the zone named (via `format.ts`); hostnames, container names, commands and paths in mono; colour only for state, always with a word; Button variants as defined (one primary per region, danger labels name the target); icons with their fixed meanings (`rotate-cw` = restart only, `scroll-text` = logs, `bot` = Agent, `history` = past conversations, `log-out` = sign out); EmptyState wording (no "Oops"); Skeleton only for first loads; Toast for results that finish out of view; "Agent", not "AI", except the AI provider.
- Tokens only; no hard-coded colours, spacing or fonts. Every field keeps its `hint` (AGENTS.md).
- Commit trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; `make check` passes after every task.

## Review Focus
1. The new components match the design system's markup closely enough that `bundle.css` styles them without page CSS (compare class names against `docs/design/bundle.css`).
2. Replacing `components.css` doesn't break existing screens (any class the app used that the new stylesheet renamed or dropped).
3. Dialogs: focus starts on the typed field or Cancel, Escape and outside click cancel, focus returns afterwards.
4. Toasts never take focus and are announced; warning/danger stay until dismissed.
5. Text from containers or the agent stays plain text everywhere (LogView, ActionApproval).

---

### Task 1: The missing components
**Files:** replace `frontend/src/styles/components.css` with `docs/design/bundle.css`; create `components/ActionApproval.tsx`, `ConfirmDialog.tsx`, `LogView.tsx`, `Slider.tsx`, `Skeleton.tsx`, `Toast.tsx` (`ToastProvider`, `useToast`), each with tests; mount `ToastProvider` once in the app shell as the design system says.
- [ ] TDD per component (props from `components.d.ts`, behaviour from its README), commit "Add the design system's remaining components".

### Task 2: Use them where they apply
- `FixPanel`: the proposed fix is an `ActionApproval` (title a question naming the action and the container; body = summary; reason; primary names the action, other "Not now" = reject; `running`/`done`/`failed`/`dismissed` states from the fix status, `done` shows the report); the prompt stays under the collapsed details; steps render in a `LogView` (titled with the container, times in the display zone); Stop asks through a `ConfirmDialog` ("Stop the fix on `web`?").
- Settings → Limits: percentage and ratio options (`rules.high_percent`, `rules.disk_high_percent`, `rules.coverage`, `rules.disk_min_r2`) use `Slider`; everything else stays Input.
- First loads of Overview, Containers, Findings, History, Host and Finding detail use `Skeleton` (not a bare spinner); background refreshes keep old data.
- Toasts: a fix that finishes while its finding page is open, and "Check started" after Run check now.
- [ ] TDD, commit "Use the design system's components for fixes, limits and loading".

### Task 3: Brand-book audit of every page
- Go through every page and component against the Global Constraints' brand-book rules and fix what differs (times, mono names, button variants and labels, icon meanings, empty states, wording). Record each change in the report.
- AGENTS.md: a "Design system" convention: the reference in `docs/design/`, components.css is a verbatim copy, new UI uses the design system's components and brand-book rules, update the copies when the design system changes. Update the memory-style note that the design system lived only in the artifact.
- Visual check: build the frontend and screenshot the Fix panel states, Limits and Prompts in both themes with the headless browser (see `docs/development.md` if it describes it; else skip and say so).
- [ ] Commit "Bring every page in line with the brand book".
