# FilterBar

The row of filters above a list or DataTable: a search Input and filter Selects, then a Reset button.

**Use**
- One FilterBar per list, directly above it. Fields sit in a row with `space-4` gaps, aligned to their bottoms, and wrap when the row runs out; on phones they stack full width.
- Give every field a visible label ("Search hosts", "Status"). Put search first, then filters from broadest to narrowest.

**Reset**
- Reset clears the search, every filter and the table's selection in one step. The consumer owns that state and does the clearing in `onReset`.
- Pass `active` when any search, filter or selection is set; Reset is disabled otherwise, never hidden.
- Its screen reader name is "Reset search, filters and selection". When the press clears everything and Reset disables, focus moves to the first field.
- Under a FilterBar, give the DataTable `hideClear`, so the selection has one way out, not two.

**Say what's hidden**
- When filters change what's shown, say so beside the list: "Showing 7 of 41". Make that line `aria-live="polite"` so the new count is announced as filters change.
- With nothing left, show a compact EmptyState ("No hosts match") whose action is Reset.
