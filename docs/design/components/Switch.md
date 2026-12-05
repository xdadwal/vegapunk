# Switch

An on/off setting that takes effect immediately, such as auto-restart or alert delivery.

- The `label` names the setting as a noun phrase that is true when on ("Auto-restart crashed containers").
- Use `description` to say what on means in practice.
- A switch saves on change. If a setting only applies after a Save button, use a checkbox instead.
- When a policy blocks a setting, disable it and say why in the description.
- Options that only matter while the switch is on go in `nested`: they sit under it, indented `space-6` behind a `line` hairline, and appear only while it is on. Keep them to the settings of that one switch (a Slider, a Select, another Switch).

On uses a `positive-soft` pastel green track with an `on-soft` thumb, the same in both themes; off is an outlined track. Pass `checked` + `onChange` to control it, or `defaultChecked` to let it manage itself.
