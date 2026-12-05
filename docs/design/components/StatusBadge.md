# StatusBadge

Shows the health of a host, container or agent as a colored dot plus a word.

| status | color token | meaning |
| --- | --- | --- |
| `online` | `positive-soft` fill, `on-soft` text | reporting and healthy |
| `degraded` | `accent` | reporting, but something needs attention (high load, updating, restarting) |
| `offline` | `negative-soft` fill, `on-soft` text | not reporting, or failed |
| `unknown` | `ink-muted` (hollow dot) | no data yet |

Online is a pastel green pill and offline a pastel red pill, the same in both themes; degraded is a light grey pill (`accent` fill, `on-soft` text). The label is always shown — color is never the only signal. Override it with `children` for a more specific word in the same state ("Updating"), but keep the state's meaning.
