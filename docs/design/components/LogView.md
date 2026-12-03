# LogView

A scrolling, monospace view of output streamed from a host: container logs, command output, agent events.

- Put the source in `title`: the command or unit and the host ("docker logs jellyfin · nas-01 · times in UTC").
- Each line can carry a `time` and a `level`. Times are 12-hour with seconds ("1:48:02 PM"); name the zone once in `title` ("times in UTC"), not on every line.
- Info lines show no level; `warn` and `error` show it in text as well as color, and error lines turn `danger`.
- It follows new lines by default. Offer a Pause control in `toolbar` and set `follow={false}` while paused.
- Cap what you keep in memory (for example the last 1,000 lines) and say so when lines are dropped.

Log text is shown as plain text, never as HTML, so output from a host can't inject markup into the web interface.
