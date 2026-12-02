# StatusBadge

Shows the health of a host, container or agent as a colored dot plus a word.

| status | color token | meaning |
| --- | --- | --- |
| `online` | `brand` | reporting and healthy |
| `degraded` | `accent` | reporting, but something needs attention (high load, updating, restarting) |
| `offline` | `danger` | not reporting, or failed |
| `unknown` | `ink-muted` (hollow dot) | no data yet |

The label is always shown — color is never the only signal. Override it with `children` for a more specific word in the same state ("Updating"), but keep the state's meaning.
