# ConfirmDialog

A modal that asks the person to confirm a destructive or far-reaching action before the agent runs it.

- The `title` is a question naming the action and its target: "Stop jellyfin on nas-01?"
- The body says what will happen and whether it can be undone.
- `confirmLabel` repeats the verb and target ("Stop jellyfin"), never "OK" or "Yes".
- For actions that can't be undone or affect a whole host (remove host, wipe, reboot), set `confirmText` to the hostname so the person has to type it.
- Set `busy` while the action runs; close the dialog when the agent reports back and show the result with an Alert.
- Focus starts on the typed-confirmation field if there is one, otherwise on Cancel. Escape and a click outside cancel.

The consumer controls `open` and runs the action in `onConfirm`. The dialog does not authorize anything by itself — the server must still check permissions before sending the command to the agent.
