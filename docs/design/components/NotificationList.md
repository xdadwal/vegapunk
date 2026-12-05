# NotificationList

The history of events across the lab: hosts going offline, disks filling up, agents updating. Use it on the Alerts page or in a panel opened from a bell button.

- Each item has a tone icon, a title that says what happened, an optional one-line body, and the host (mono) and time underneath.
- Unread items have an `ink` dot (announced as "Unread") and a bold title. Opening an item marks it read; "Mark all read" appears while anything is unread.
- Newest first. Group by day once the list is long.
- Warning and danger toasts belong here too, so a closed toast is never the only record.
- `onSelect` makes each item a button; use it to open the host or container the event is about.
- With nothing to show, it renders a compact EmptyState ("No notifications"). For a healthy lab, prefer `empty` with a reassuring line: "No alerts. Every host is reporting."

Keep the SideNav "Alerts" count in step with the unread count.
