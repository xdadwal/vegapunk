# TimeSeriesChart

Lines over time on one axis: CPU per host, network throughput, temperatures.

**Data**
- Every series shares the same timestamps (`points: [{ t, v }]`). `v: null` breaks the line, so an offline agent shows as a gap rather than a made-up slope.
- Give each entity a fixed `slot` (1–8, tokens `chart-1`…`chart-8`) and keep it: if `nas-01` is blue, it stays blue when other hosts are filtered out. The eight slots are pastels: blue, peach, mint, butter, lilac, sage, aqua, sand (deeper pastels in Daylight).
- One unit per chart. Never put two measures with different scales on one plot (no second y-axis): make two charts.
- Up to 8 series; past about 4, consider one chart per host (small multiples) or the busiest few plus "Other".

**What it draws**
- 2px lines, hairline gridlines, five clean y ticks starting at zero (`yMax` fixes the top, e.g. 100 for %), time ticks along the bottom as 12-hour times ("1:30 PM"). Pass `timeZone` (the server's zone, such as "UTC") and name it once in `description`.
- One series: a 10% area wash and its latest value at the line's end; the `title` names it, so there is no legend.
- Two or more: a legend, plus names at the line ends when there are four or fewer and they don't collide.
- Series colors are for lines and keys only. All text uses ink tokens.

**Reading values**
- Hover shows a crosshair snapped to the nearest time and one tooltip listing every series at that time, value first.
- The chart is focusable: arrow keys, Home and End move the crosshair, and each reading is announced. Escape clears it.
- **Table** switches to a table of every value. It is always available because three light-theme colors (aqua, yellow, magenta) are below 3:1 against white, so the table and legend are the backup for anyone who can't tell lines apart.

**No data**
- With no series, or only `null` values, the chart keeps its frame: title, description, the five gridlines and baseline, y labels (from `yMax`; otherwise just `0`) and, when you pass `from` and `to` (timestamps), the time labels for that range. A message sits centred over the plot.
- `emptyTitle` (default "No data yet") says what is missing; `emptyText` says why or what will fill it ("Readings appear here once an agent reports in."). Keep both short and neutral, with no colour. The Table toggle and legend are hidden.

Put the chart in a card with `space-4` padding. For live data, update the points in place; don't show a skeleton on each refresh.
