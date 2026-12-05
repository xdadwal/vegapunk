# ChatMessage

One turn in the Agent conversation: yours, or the agent's answer with what it looked at.

**Yours** sit on the right, at most 80% wide, on `surface-200` with a `line` hairline and `radius-md`. The time goes underneath.

**The agent's** have no box. A small `bot` icon, its `name` (default "Agent"; pass the agent's own name, such as "Atlas") and the time sit above in `ink-muted`; the answer is in `ink`.

- Pass the model's output as `text`. Blank lines make paragraphs, lines starting `- ` make a list, `1. ` a numbered list, and `backticks` set hosts, containers, commands and paths in mono. It is never parsed as HTML, so a log line can't inject markup.
- `steps` list what it read or ran for this answer, one line each, in the past tense when done: "Read 15 min of logs from `home-assistant` on `pi-garage`". Running steps show a spinner, done a check in `positive` (the Icon `brand` tone), failed an x in `danger`, and screen readers hear "Running", "Done" or "Failed" first.
- `status="thinking"` shows "Thinking…" while steps run and there is no text yet. `status="streaming"` shows a caret at the end of the text as it arrives; the message is marked busy, so screen readers read it once it is finished instead of word by word.
- Put an ActionApproval in `children` when the answer asks to change a host.

`time` is a 12-hour time of day ("2:02 PM"); the conversation header names the zone once. Write the text in the agent voice (README, Agent voice).
