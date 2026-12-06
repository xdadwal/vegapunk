# Sparkline

A tiny line of recent values, for showing direction next to a number. It has no axes, so it shows shape, not exact values.

- Use it beside the number it describes (inside a Stat, a table cell, a HostCard). The number is the readout; the sparkline only adds "rising", "steady" or "spiky".
- The line is drawn in a quiet ink; only the latest point gets color (`chart-1`, or `slot`).
- `null` values break the line, so gaps (agent offline) stay visible instead of being bridged.
- When it stands alone, pass `label` with what it shows ("CPU on nas-01, last hour, rising from 12% to 34%"). Beside its number, leave `label` off and it is hidden from screen readers.
- Need exact values or more than one series? Use TimeSeriesChart.
- Fewer than two values: it keeps its size and draws a dashed `line` with "No data" (or `emptyTitle`) at the end, instead of disappearing and shifting what's beside it.
