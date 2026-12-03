# Textarea

A labelled multi-line field that matches Input: notes, config snippets, and the agent's message box.

- Always pass `label`. In a chat composer the context names the field, so set `labelHidden`: screen readers still hear "Message the agent".
- Text is 16px (15px in `mono` with a mouse) so phones never zoom the page. `hint` and `error` work as in Input.
- It grows with its content from `rows` lines up to `maxHeight` (200px by default), then scrolls. People can't drag-resize it.
- `submitOnEnter` makes Enter call `onSubmit` with the text and Shift+Enter add a new line. It waits while an input method is composing (Japanese, Chinese, Korean), so Enter can confirm a word without sending. Say it in the hint: "Enter sends. Shift+Enter adds a line."
- For a chat composer, put it beside a primary Button with the `send` icon inside `.vp-composer`.

All other textarea attributes are forwarded.
