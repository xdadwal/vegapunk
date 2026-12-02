# Slider

A labelled range, laid out like Input: the label with the current value at the right, the track, the min and max under it, and a hint.

- Use it for limits and thresholds where the exact number matters less than its place in a range: restarts allowed, an alert threshold, a log retention size. For an exact value people type, use Input.
- `unit` follows the value, the min and max captions and the screen-reader value: "%" or " GB". The value is `ink` with tabular figures, so it doesn't jiggle while dragging.
- The track uses the browser's control in `brand`. The hit area is 44px tall and the focus ring matches inputs.
- `onChange` gets a number. Pass `value` + `onChange` to control it, or `defaultValue` to let it manage itself.
- When a policy blocks a setting, disable it and say why in `hint`.
