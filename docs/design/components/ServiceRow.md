# ServiceRow

One container in a list: its name, where it runs, and its health.

- `name` and `host:port` are set in mono.
- Group rows inside a `.vp-list` container with `role="table"`; rows divide with a `line` hairline.
- `actions` takes ghost buttons at `size="sm"` — usually one (Restart, Start, Logs).
- Sort offline and degraded containers first when a list is long.

The consumer provides the data and action handlers.
