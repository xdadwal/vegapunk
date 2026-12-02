# DescriptionList

Key/value facts about a single container or host, such as a container's host, image, ports and restart policy, or a host's address and OS.

- Two columns: terms in `ink-muted` 13px at their natural width, values in `ink` 15px. Below 768px each term sits above its value.
- Set `mono` on values a machine would print: hostnames, images, ports, paths.
- Long values wrap anywhere, so an image digest or a path never pushes the page sideways.
- `href` makes a value a link, such as the host a container runs on.
- Use an em dash for a missing value, never an empty cell. Times of day follow the README, such as "Started 1:48 PM UTC".
- For many rows that people compare or sort, use DataTable.
