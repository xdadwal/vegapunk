# Alert

An inline message about the state of the lab, placed at the top of the page or section it concerns.

| tone | mark | use for |
| --- | --- | --- |
| `info` | `ink-muted` | neutral news: an update is available, a sync is scheduled |
| `success` | `positive-soft` fill, `on-soft` text | an action the person started has finished |
| `warning` | `accent` | needs attention soon: high load, disk filling, certificate expiring |
| `danger` | `negative-soft` fill, `on-soft` text | something failed or a host is unreachable |

- The `title` says what happened and where, in one line. Body text says what to do next.
- At most one `action` (a small Button) that resolves it.
- Pass `onDismiss` only for info and success; warnings and errors clear when the cause does.
- Warning and danger alerts are announced to screen readers (`role="alert"`); use them only for new, real problems.
- For a short confirmation after an action, a success alert near the thing that changed is enough. Don't stack more than three.
