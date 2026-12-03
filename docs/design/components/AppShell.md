# AppShell

The frame of the Vegapunk web interface: navigation on the left, the current page on the right.

- Pass a `SideNav` as `nav` and the page as children. Start each page with a `PageHeader`.
- It fills the viewport, and only `<main>` scrolls, so the navigation stays put.
- Below 768px the sidebar becomes a drawer opened from a menu button in a 52px top bar. Choosing an item, pressing Escape or tapping outside closes it, and focus returns to the menu button.
- Use `barActions` for one or two icon buttons that must stay reachable on phones (alerts, search). Give each an `aria-label`.
- Put the skip link ("Skip to content") in your page template and point it at `#main` (or your `mainId`).

Main content is padded with `space-6` (`space-4` on narrow screens); don't add another page-level padding.
