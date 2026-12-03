# AccountMenu

The signed-in admin at the bottom of the sidebar, and the way to the admin pages: Profile, Agents, Settings and Sign out.

- Pass it to SideNav's `account`; it sits at the bottom-left, above `footer`. Admin pages never get a labelled section in the main navigation.
- The button shows an Avatar, the display name and a chevron. It is 44px tall and says whether it is open (`aria-expanded`, `aria-controls`).
- Clicking it opens the items above it. Each item has an `icon`: `user` for Profile, `shield-check` for Agents, `settings` for Settings, `log-out` for Sign out (never `power`, which powers a host on or off).
- On an admin page, pass its id as `value`: that item is marked like a SideNav item (`aria-current="page"`), and the menu opens by default so people can see where they are.
- `meta` adds a line under the items: a fleet-health StatusBadge and the version. Show fleet health here or in SideNav's `footer`, not both.
- Escape closes it and puts focus back on the button. Inside AppShell, choosing an item also closes the drawer.

Keep Sign out last.
