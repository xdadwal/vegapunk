# HostCard

Summarises one machine running the Vegapunk agent: name, address, health, load and containers.

- `name` is the hostname, set in mono; `address` and `os` sit under it in `ink-muted`.
- `cpu` and `memory` are 0–100. Bars use `ink-muted`, switch to `ink` at 75% and `negative-soft` (pastel red) at 90%, and always show the number.
- `containers` is how many Docker containers it runs, shown as "12 containers". The older `services` prop still works and shows the same text.
- `lastSeen` is when the agent last reported; show it so stale data is obvious.
- `actions` takes small buttons (`size="sm"`), at most two; put the rest behind the host's detail page.
- Pass `href` to make the card a link to the host's page. The hostname is the link (so screen readers hear the host's name), the whole card is the click target, and it lifts 2px on hover. Buttons in `actions` stay separately clickable.
- Lay cards out in a grid with `space-4` gaps (`.vp-grid` does this).

The consumer provides the data (polled from the server) and the action handlers.
