# Select

A labelled dropdown for choosing one value from a short, fixed list (poll intervals, target host, log level).

- Always pass `label`. For a required choice with no sensible default, start with a "Choose a host…" option and validate it.
- Use it for up to about 15 options. For a long list of hosts or containers, use a searchable input instead.
- `hint` and `error` work as in Input.

It wraps a native `<select>`, so keyboard and mobile behaviour come from the browser. Pass `options` (strings or `{value, label, disabled}`) or `<option>` children.
