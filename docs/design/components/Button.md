# Button

Triggers an action on the web interface or, through the agent, on a host.

- **primary**: the one main action of a view ("Add host"). One per screen region.
- **secondary** (default): everyday actions ("Restart agent").
- **ghost**: low-emphasis actions in toolbars, rows and card footers.
- **quiet**: lower still, for secondary links in a page header ("History"). `ink-muted` with no fill; it turns `ink` on hover.
- **danger**: destructive actions, drawn as a pastel red (`negative-soft`) fill with `on-soft` text. The label names what and where: "Stop 3 containers on `nas-01`", never "Confirm" or "OK".

Use `size="sm"` (28px) inside `HostCard` and `ServiceRow`; the default is 36px. On touch screens both grow to 44px. Labels are verbs in sentence case. While an action runs on a host, set `loading`: it shows a spinner, disables the button and sets `aria-busy`. Change the label to say what is happening ("Syncing…").

On hover a button's fill moves 14% toward the ink color and it steps up 1px; pressed, it sinks 1px and scales to .985. With reduced motion only the color changes.

The consumer provides `onClick` and any confirmation dialog; Button renders a native `<button type="button">` and forwards all other button attributes.
