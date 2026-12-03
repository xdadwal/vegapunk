# BarList

A ranked list of horizontal bars: memory by container, disk by folder, CPU by container.

- One color for every bar (`chart-1`): the bars compare amounts of the same thing, so color would only repeat what length already shows.
- Sorted largest first. Each value is printed at the end of its bar, so no hover is needed to read it.
- Bars are 12px with a rounded end and a square start at the baseline.
- Set `max` to the real total when there is one (a host's 32 GB of RAM), so bars show share of the whole; otherwise the largest item fills the width.
- Show the top 5–10 and fold the rest into "Other" or a "Show all" link to a DataTable.
- Use `mono` when labels are container or host names.
