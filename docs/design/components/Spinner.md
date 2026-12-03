# Spinner

A small turning ring for actions in progress: inside a Button, or inline next to text.

- **In a Button, use `loading`** rather than placing a Spinner yourself: it replaces a leading icon with the spinner, disables the button and sets `aria-busy`. Change the label to say what is happening: "Restarting…", "Adding host…".
- **Inline:** next to a short line that names the wait — "Waiting for agent on `pi-garage`". The spinner takes the text color.
- Don't use a spinner for loading a whole page or list; use `Skeleton` so the layout holds.
- Give it a `label` only when no nearby text explains it; the label is announced to screen readers.

With reduced motion the ring turns slowly instead of stopping, so it still shows that something is happening.
