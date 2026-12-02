# PageHeader

The top of every page: where you are, what this is, and the page's main actions.

- `title` is the page or object name. For a host or container set `mono` and put its `StatusBadge` in `meta`.
- `breadcrumbs` only on detail pages (Hosts › nas-01). The last crumb is the current page and is not a link.
- `description` is one line of facts (address, OS, agent version, uptime), not marketing copy.
- `actions`: up to three Buttons, with the primary one last (rightmost). Destructive actions belong in the page body or a menu, behind a ConfirmDialog, not here.
- The title is the page's only `<h1>`.
