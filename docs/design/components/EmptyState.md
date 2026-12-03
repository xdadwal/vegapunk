# EmptyState

Fills a page, card or list that has nothing to show, and says what to do next.

| kind | when | default icon |
| --- | --- | --- |
| `empty` | nothing exists yet (first run, no hosts, no alerts) | `box` |
| `no-results` | a search or filter matched nothing | `search` |
| `error` | the data failed to load | `circle-alert` (in `danger`) |

- **Title:** a plain statement of what is missing: "No hosts yet", "No containers match “grafana”", "Couldn't load containers". Never "Oops" or a joke.
- **Body:** one or two sentences: why it is empty and what happens next. For errors, say what is *not* affected ("Your hosts are not affected").
- **Action:** the one Button that fixes it — primary for `empty` (Add host), secondary for `no-results` (Clear search) and `error` (Try again). An optional ghost `secondaryAction` links to docs.
- Pick an `icon` for the object that is missing (`server`, `boxes`, `bell`); the default is fine otherwise.
- Use `compact` inside cards, lists and tab panels; the full size only when it is the whole page's content.
- A healthy empty state is good news: "No alerts — every host is reporting" uses `kind="empty"` with the `check` icon and no action.

Errors are announced to screen readers. Set `headingLevel` so the title fits the page outline (2 on a page, 3 inside a section).
