# Vegapunk

**One lab, many machines.** Vegapunk is an open-source control room for your homelab: a central web interface that shows every host and container, and an agent on each host that reads its logs and metrics and carries out what you ask. Each host runs one agent. Every agent has a name ("Atlas" on `nas-01`) and its own settings page: name, model, agent permission level, instructions and access. The name Vegapunk comes from the genius scientist of *One Piece*, whose many "satellites" work as one mind. Vegapunk has the same shape: one web UI coordinating many agents.

This is a first, small system. It sets the foundations (color, type, spacing, radius) the web interface will be built on, thirty-eight components, an icon set, and the voice of the agent.

## Components

React components exposed as `window.Vegapunk` (React 18). Load `tokens.css` (every token as a CSS custom property), then `components/bundle.css`, then `components/bundle.js`. Put the `vp-root` class on your app's root element for the Lab (dark) theme, and add `theme-light` beside it for Daylight. Render dialogs and toasts inside that element so they get the tokens too.

- **Button**: primary, secondary, ghost, quiet and danger actions, with a `loading` state.
- **Input**: labelled text field with hint and error; `mono` for hostnames, IPs and paths.
- **Textarea**: the multi-line version of Input; grows with its content, and Enter can send (Shift+Enter adds a line).
- **StatusBadge**: online / degraded / offline / unknown, always dot plus word.
- **HostCard**: one machine: address, health, CPU and memory, containers, last seen.
- **ServiceRow**: one container in a list, with its host, port and health.
- **DataTable**: sortable table for many hosts or containers, with row links, row selection, bulk actions, loading and empty states.
- **DescriptionList**: key/value facts about one thing (Host, Image, Ports), two columns that stack on phones.
- **DetailsPanel**: facts about the thing on screen in a narrow column beside it, such as a chat's model, context, token use and cost; sections of short rows, an optional meter and a close button.
- **FilterBar**: the search and filters above a list or DataTable, with one Reset that clears them and the selection.
- **Alert**: inline info, success, warning and danger messages, with one optional action.
- **ConfirmDialog**: confirms destructive actions; can require typing the hostname.
- **Toast**: corner messages for results and background events; set up once with `ToastProvider`, raise with `useToast()`.
- **NotificationList**: the event history for the Alerts page or a bell panel, with unread state and mark-all-read.
- **Switch**: an on/off setting that saves immediately, with `nested` options shown while it is on.
- **Slider**: a labelled range with its value and unit, for limits and thresholds.
- **Select**: a labelled native dropdown for short, fixed lists.
- **Tabs**: switches between views of one host or container; keyboard navigable.
- **Pagination**: Previous and Next with an announced range, for short lists and card groups under about 50 items.
- **Steps**: numbered progress for setup and enrollment flows.
- **LogView**: streamed, monospace output from a host, with levels and follow mode.
- **Stat**: a labelled metric with unit, a good/bad delta and an optional sparkline; `hero` for a page's headline number, `compact` for a fifth card in a row.
- **Sparkline**: a tiny trend line beside a number.
- **TimeSeriesChart**: lines over time with crosshair tooltip, keyboard reading and a table view.
- **BarList**: ranked horizontal bars with the value at each bar's end.
- **Icon**: one of 56 Lucide line icons, inline in the current text color.
- **AppShell**: the app frame: sidebar on wide screens, top bar and drawer below 768px.
- **SideNav**: wordmark, the main navigation with icons, counts and host status, the account menu and a footer.
- **AccountMenu**: the signed-in admin at the bottom of the sidebar; opens Profile, Agents, Settings and Sign out.
- **Avatar**: an initial in a circle, beside a name.
- **PageHeader**: breadcrumbs, title (mono for hosts), status, one-line facts and actions.
- **EmptyState**: nothing yet, no results, or failed to load, with the one action that fixes it.
- **Skeleton**: host-card, service-row, text and block placeholders for first loads.
- **Spinner**: a small ring for actions in progress; Buttons use it through `loading`.
- **ChatThread**: the conversation on the Agent page, a scrolling log that follows the newest message, with the composer pinned under it.
- **ChatMessage**: one turn: your message on the right, or the agent's answer with the steps it took, thinking and streaming states.
- **ActionApproval**: the agent asking to change a host; pending, running, done, failed and dismissed.

## Content fundamentals

- **Plain and exact.** Say what happened and to which machine: "Restarted `nginx` on `pi-garage`", never a bare "Action completed successfully".
- **Hosts and containers are names, not prose.** Render hostnames, container names, commands and paths in the `code` style (`mono`).
- **Color is for problems.** A healthy lab shows little color. Save color and exclamation marks for what needs a person.
- **Waiting and empty states say what's happening.** "Waiting for agent on `pi-garage`", "No hosts yet", "Couldn't load containers". Never "Oops" or a spinner with no words.
- **Times of day: 12-hour clock, with the time zone.** "3:12 AM", and in logs "1:48:02 PM"; never 24-hour. Name the zone in sentences, alerts and table cells ("since 1:48 PM UTC"); when two times sit together, name it once ("1:00 AM to 3:00 AM UTC"). Logs and chat name it once, in their header ("Times in UTC"). Every time uses the server's time zone, set in Settings.
- **Relative times and durations keep their own form:** "4s ago", "expires in 14:52".
- **"AI" only names the language-model provider:** AI provider, API key. Whatever acts on hosts is the agent.
- **Destructive actions say their target.** "Stop 3 containers on `nas-01`", never just "Confirm".

## Visual foundations

- **Dark first.** The `Lab (dark)` theme is primary: homelabs live in terminals and dashboards left open overnight. `Daylight` mirrors every token.
- **Surfaces:** `surface-100` is the page; `surface-200` raises cards and panels. Separate with a `line` hairline, not shadows. The one exception is `shadow-float`, for toasts that hover over content.
- **Text:** `ink` for anything people read (body copy, dialog and alert text, descriptions); `ink-muted` only for labels, metadata, timestamps and hints. Both pass 4.5:1 on both surfaces in both themes. Text fields use 16px so phones never zoom the page.
- **Color means state.** Minimal: black and white (with greys between) are the core colours; there is no brand colour. The only hues are the pastel green and red for yes/no. Primary actions use `ink`: the primary button is an `ink` fill with `surface-200` text (white button in Lab, black in Daylight), and focus outlines, the active tab, the active nav icon, link underlines, checkboxes and sliders are `ink` too. `accent` is a neutral light grey (`#d4d4d4`, same in both themes) for *pending/degraded/warning*: degraded badges, warning alerts and the log WARN tag, as a fill with `on-soft` text. Meters go `ink-muted` → `ink` at 75% → `danger` at 90%; unread dots are `ink`. Truthy (true, yes, on, pass, online/healthy) = pastel green; falsey (false, no, off, fail, offline, errors) = pastel red, as soft fills with dark text, the same in both themes: `positive-soft` / `negative-soft` with `on-soft` text. Where there is no fill, use `positive` / `negative` (`.vp-true` / `.vp-false`). Components keep the `tone: 'brand'` option for compatibility; it draws ok/healthy in `positive`. **Every colour is a pastel.** Fills (badges, chips, alerts, switch track, destructive buttons, high meters) use the soft pastels with dark `on-soft` text, the same in both themes. Coloured text and lines (`positive`, `negative`/`danger`, chart lines) are pastel in Lab and a deeper shade of the same hue in Daylight, only so they stay readable on white. Charts use eight pastel hues: blue, peach, mint, butter, lilac, sage, aqua, sand. Never signal state with color alone: pair each state with a word or a check/cross icon.
- **Charts:** series use `chart-1`…`chart-8`, assigned in order and fixed to their entity (a host keeps its color when others are filtered out). Chart colors mean *which*, never *how healthy*; health stays with `positive` / `accent` / `negative`. The order was checked with a color-blindness validator against `surface-200` in both themes. In Daylight, aqua, yellow and magenta sit below 3:1 on white, so every multi-series chart has a legend and a table view. One y-axis per chart, hairline gridlines, 2px lines, text in ink tokens only.
- **Type:** IBM Plex Sans for interface text, IBM Plex Mono for anything a machine would print. `display` is for page titles only; most screens top out at `heading`.
- **Spacing:** a 4px base with the steps `space-1` 4, `space-2` 8, `space-3` 12, `space-4` 16, `space-6` 24, `space-8` 32, `space-12` 48 and `space-16` 64. Use `space-4` inside cards and between them, `space-6` between sections, `space-12` from a page heading to its content. Every margin, gap and padding comes from the scale; only 1–2px hairline gaps and optical icon nudges sit outside it.
- **Touch:** with a mouse, controls stay dense (36px buttons, 28px small buttons). On a touch screen every button, field, tab, nav item, checkbox and close control grows to at least 44px.
- **Motion:** small and fast, on hover and press only. Tokens `--m-in` 150ms, `--m-out` 120ms, `--m-press` 90ms, `--m-lift` 180ms, one ease-out `--ease`. Buttons step up 1px on hover and sink 1px (scale .985) when pressed; a linked card lifts 2px; colors fade. Only transform, opacity and colors move. Nothing animates on scroll, nothing bounces, and the focus ring never animates. Under reduced motion only colors change.
- **Corners:** `radius-sm` for badges, `radius-md` for buttons, inputs and host cards, `radius-lg` for dialogs.

## Agent voice

The Agent page is one global chat. Each host runs one agent, with its own name ("Atlas" on `nas-01`), which reads that host's Docker container logs and metrics and can start, stop or restart its containers within its agent permission level. How the agent writes:

- **First person, plain past tense.** "I restarted `pihole` on `pi-dns` at 3:12 AM UTC." Not "Pihole has been successfully restarted", not "I went ahead and…".
- **It names its evidence.** The log lines, the metric, the time window: "Its log shows `database is locked` about 40 times a minute since 1:44 PM UTC." Every claim about a host points at something it read.
- **It never claims a fix worked without showing the result.** "It has answered every health check since 2:04 PM UTC, and CPU is back to 18%." If it can't see a result yet, it says so and says when it will look again.
- **It says plainly when it can't act or can't see.** "I can't reach `old-thinkpad`." "`pi-garage` is set to Observe only, so I can't restart anything there." No apology spiral, no guessing.
- **It keeps to what it knows.** Every number comes from something it read. A guess is labelled as one, with what would confirm it.
- **Short.** The answer first, then the evidence, then one suggested next step at most.

**Fixed terms.** Use these words exactly, in the UI and in the agent's replies:

| Term | Means |
| --- | --- |
| **Agent permission level** | the per-agent setting for what that agent may change |
| **Observe only** | it reads logs and metrics; it changes nothing |
| **Ask first** | it may start or restart containers after you approve each one in an ActionApproval |
| **Auto-fix** | it may start or restart containers on its own, and reports each one afterwards |
| **AI provider** | the language-model service and its API key. One is registered at a time; each agent picks its own model from it |

**Stopping a container always asks, at every level**, including Auto-fix. The approval names the downtime.

## Iconography

Vegapunk uses a curated set of 56 [Lucide](https://lucide.dev) line icons (v0.460.0, ISC License): a 24px grid with round caps and joins. Use them through the `Icon` component, which draws them inline in the current text color.

- **Sizes:** 16px beside text, 20px in toolbars and icon-only buttons, 24px for empty states.
- **Color:** `ink` or `ink-muted` by default. Status icons take their state color (`positive`, `accent`, `danger`) and always sit next to a word.
- **Meanings stay fixed:** `rotate-cw` = restart, `refresh-cw` = re-sync, `square` = stop, `power` = power a host on or off, `scroll-text` = logs, `terminal` = run a command, `bot` = the Agent page (its nav item and every "Ask agent" action), `send` = send a message, `filter-x` = reset filters, `user` = Profile, `clock` = uptime and times, `history` = past conversations (never `scroll-text`, which stays for logs), `log-out` = sign out (never `power`, which stays for powering a host on or off). `rotate-cw` stays reserved for restart: never use it for resetting filters or forms.
- **Adding icons:** take them from the same Lucide version so the drawing style matches.

The Icons asset group holds each icon as an SVG file, and its README carries the license notice.

## Logo

No logo yet. Set the wordmark "Vegapunk" in IBM Plex Sans 600 in `ink`.
