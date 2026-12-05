# Icon

Renders one icon from the Vegapunk set, a curated subset of Lucide line icons, inline as SVG in the current text color.

- `name` picks the icon (see the Icons asset group or `Icon.names`). Unknown names render nothing.
- Sizes: **16** beside body and label text (the default), **20** in toolbars and icon-only buttons, **24** for empty states and page headers. The stroke is 1.75 at 16px and 1.5 above, so lines look the same weight at every size.
- Color: leave `tone` off to inherit the text color (`ink` or `ink-muted`). Use `brand` (drawn in `positive` green: ok/healthy), `accent` or `danger` only for state, the same way StatusBadge does, and always next to a word.
- Accessibility: an icon next to text that says the same thing needs no `label` (it is hidden from screen readers). An icon-only button needs an `aria-label` on the button; a standalone icon that carries meaning gets `label`.
- Put icons before the label inside Buttons (`h(Button, null, h(Icon, {name: 'plus'}), 'Add host')`); Button already spaces them.

To add an icon, take it from the same Lucide version (0.460.0) so the drawing style matches, add it to the bundle's icon map and upload its SVG to the Icons group.
