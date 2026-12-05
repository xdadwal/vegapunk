# Select

A labelled dropdown for choosing one value from a short, fixed list (poll intervals, target host, log level).

- Always pass `label`. For a required choice with no sensible default, start with a "Choose a host…" option and validate it.
- Use it for up to about 15 options. For a long list of hosts or containers, use a searchable input instead.
- `hint` and `error` work as in Input.

It draws its own themed list instead of the browser's: a `surface-200` panel with a `line` border, `radius-md` corners and the floating shadow. It opens just below the field, with a check beside the chosen option and a `line` highlight on the active one. The chevron turns when it opens.

- Keyboard follows the select-only combobox pattern: ↓, ↑, Enter or Space opens it; arrows, Home, End and Page Up/Down move; Enter, Space or Tab picks; Escape closes without changing; typing letters jumps to a matching option.
- Clicking outside closes it. Options are 44px tall on touch screens.
- `onChange` receives an event-like object, so `e.target.value` works as before. Pass `name` to submit the value with a form.
- Pass `options` (strings or `{value, label, disabled}`) or `<option>` children.
- An option with value `''` shows as a muted placeholder (e.g. "Choose a host…").
- Inside a box with `overflow: hidden` the list can be cut off; keep Selects in forms, filter bars and cards, not inside table cells.
