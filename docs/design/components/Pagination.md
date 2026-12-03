# Pagination

Previous and Next for a short list or a group of cards: the "Needs attention" tabs on Hosts, Findings and Agents.

**When to use it:** lists under about 50 items that would otherwise push the rest of the page down. For long lists and tables, keep DataTable and let it scroll (with `maxHeight` and its sticky header); people search and sort a long list, they don't page through it. There are no page-number buttons and no page-size picker.

- It shows the range, then Previous, then Next: "1–2 of 4" in the caption style. A page holding one item reads "3 of 3". With no items it says "None" and both buttons are disabled.
- Previous is disabled on the first page and Next on the last, with the `disabled` attribute, never hidden. When the button you pressed becomes disabled, focus moves to the other one, so keyboard users stay in place.
- The range is announced on every change. Pass `itemLabel` so screen readers hear the noun: "3–4 of 4 findings".
- Put it at the top right of the list's card, beside the list's heading.
- **Reset to page 0 when the filter or tab changes.** That is the consumer's job: pass `page={0}` when the filter changes. If the list shrinks under the current page anyway, Pagination snaps back to the last page that has items and calls `onPageChange` with it, so you never land on an empty page.

Normal Tab, Enter and Space on the buttons; no other keyboard shortcuts.
