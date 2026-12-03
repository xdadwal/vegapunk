# Skeleton

Placeholder shapes shown while data loads for the first time, so the layout doesn't jump when it arrives.

- Use the variant that matches what is coming: `host` (HostCard grid), `service` (ServiceRow list of containers), `text` (paragraphs) or `block` (charts, log panels).
- Set `count` to what usually loads — three host cards, five rows — not a screenful.
- Only for the first load. When data refreshes in the background, keep showing the old data; don't flash skeletons every poll.
- If loading takes more than about 10 seconds, replace the skeleton with an `EmptyState` of `kind="error"` or a message saying what is slow ("Waiting for 2 agents…").

Skeletons are hidden from screen readers. Mark the region that is loading with `aria-busy="true"` and give it a visually hidden label (`.vp-sr-only`: "Loading hosts"). Bones use the `line` color and a slow pulse that stops when the person prefers reduced motion.
