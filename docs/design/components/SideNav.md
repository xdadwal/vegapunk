# SideNav

The main navigation: the wordmark, the app's main areas, and the account menu pinned to the bottom.

- **Top section, no heading:** Overview, Agent, Hosts, Containers, Findings. Keep it to about six items.
- **Admin pages live in the account menu,** not in a labelled section: pass an `AccountMenu` (Profile, Agents, Settings, Sign out) to `account`, and it sits at the bottom-left, as in desktop apps.
- Every main item gets an `icon`. Host and container items get a `status` dot instead, and their names are set in mono; long names truncate with an ellipsis.
- `count` shows a number people check often (hosts, open findings). Leave it off when it is zero or irrelevant.
- The current page is marked with `aria-current="page"`: a raised background and a `brand` icon, not color alone. Admin pages are marked the same way inside the account menu, which opens by default on them.
- Navigation goes in `sections` and `account`, never in `footer`. `footer` stays for fleet health ("5 of 6 online") and the version. Show fleet health in one place: `footer`, or the AccountMenu's `meta`.

Give items an `href` when your router uses links (they then work with middle-click and new tabs); otherwise handle `onSelect`.
