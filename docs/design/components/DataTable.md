# DataTable

A sortable table for many hosts, containers or agents at once, with optional row selection and bulk actions.

Use it when people compare or act on many rows (the full Hosts list, all containers). For a handful of items, HostCard and ServiceRow read better.

**Columns**
- Put the name first: it becomes the row header, which screen readers announce with every cell. Hostnames, IPs, ports and versions get `mono`.
- Numbers align right (`align: "right"`) with tabular figures. Show units in the cell ("23%"), and an em dash for no data, never 0.
- Status columns render a `StatusBadge` and sort by severity via `sortValue` (offline first), not alphabetically.
- Times show relative text ("4s ago") but sort by the real value through `sortValue`.

**Sorting**
- Mark columns `sortable`. Clicking cycles ascending and descending; the active column shows a solid arrow and `aria-sort`.
- Default to the order that surfaces problems: status (worst first) for hosts, usage columns with `defaultDir: "desc"`.
- For server-side data, set `manualSort` and sort in `onSortChange`.

**Selection and bulk actions**
- `selectable` adds checkboxes and a select-all with an indeterminate state. Each checkbox is labelled "Select <name>".
- While rows are selected, the bar above the table shows the count, your `bulkActions` and Clear. The count is announced to screen readers.
- `rowHref` turns rows into links: the first column's text becomes a link to that URL (so it works with middle-click and screen readers), and a click anywhere else on the row opens it too. The name underlines on hover. Checkboxes, buttons and links in other cells keep their own clicks, and selecting text in a row doesn't open it.
- Under a `FilterBar`, set `hideClear`: the bar keeps the count and the bulk actions but drops its Clear button, because the FilterBar's Reset already clears the selection. Without a FilterBar, leave it off so the selection always has a way out.
- Bulk labels say how many and what: "Remove 2 hosts", "Restart agents". Destructive bulk actions open a `ConfirmDialog` that lists the hosts.
- Without a selection the bar shows your `toolbar` (one search field), or nothing. For a search plus filters, put a `FilterBar` above the table instead.

**Loading and empty**
- `loading` shows skeleton rows (`loadingRows`, default 5) and sets `aria-busy`. Only for the first load; keep old rows visible during background refreshes.
- `empty` takes a compact `EmptyState`: "No hosts yet" for a new install, "No hosts match" with Reset (or Clear search) for a filter.

**Size**
- Rows are 44px. Wide tables scroll sideways inside their frame; set `maxHeight` to scroll long tables with a sticky header.
- Give every table a `caption` ("Hosts"); it names the table and its scroll region for screen readers.
