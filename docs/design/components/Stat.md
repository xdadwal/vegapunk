# Stat

One number people check at a glance: hosts online, average CPU, containers running.

- `label` in sentence case, no colon. `value` is compacted for you (1,284 · 12.9K · 4.2M); pass a string when the value isn't a plain number ("5 of 6").
- `unit` sits after the value in a smaller, muted size.
- `delta` compares with a named period ("vs last hour"). Its color says whether the change is **good** (`positive`) or **bad** (`danger`), not whether it went up: CPU going down is good. Leave `good` out for changes that are neither (muted). The arrow and the word "Up"/"Down" (for screen readers) carry direction, so color is never the only signal.
- `trend` adds a sparkline of about 12 recent values: the line in a quiet ink, the latest point in `chart-1`.
- `size="hero"` (48px) is for the one headline number of a page. Never more than one per view.

Put Stats in cards in a `.vp-grid`, four across at most. For a fifth number, either let it wrap to a second row, or set `compact` on all five so they fit one row: the value drops to 22px and each delta stays on one line.
