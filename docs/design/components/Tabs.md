# Tabs

Switches between views of the same object, such as a host's Overview, Containers, Logs and Settings.

- Keep to two to six tabs with one- or two-word labels.
- Use `count` for lists inside a tab (Containers 12) so people see the size without opening it.
- The active tab has a `brand` underline. Arrow keys, Home and End move between tabs.
- Don't use tabs to step through a process; each tab must make sense on its own.

Pass `content` per tab to render panels, or leave it out and use `value` + `onChange` to drive routing yourself.
