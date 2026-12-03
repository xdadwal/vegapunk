# ChatThread

The scrolling conversation on the Agent page: ChatMessages oldest first, with the composer pinned underneath.

- It is a `role="log"` region named "Agent conversation". New messages are announced politely, and a message that is still streaming is read once it is complete.
- It follows the newest message while you are at the bottom. Scroll up to read and it stays put; a "Jump to latest" button appears when something new arrives.
- `composer` takes the message box: a Textarea with `labelHidden`, `rows={1}`, `submitOnEnter` and `onSubmit`, beside a primary Send button, inside `.vp-composer`.
- Set `maxHeight`, or give the thread a flex parent with a fixed height, so the log scrolls instead of the page.
- One global thread on the Agent page, with no per-host chat. When a message is about one host, it names it, and answers carry the name of that host's agent.
- Name the time zone once, in the page header ("Times in UTC"), and give messages bare 12-hour times ("2:02 PM").

The consumer streams messages in and runs approved actions; the thread only shows them.
