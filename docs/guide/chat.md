# Chat with the agent

The agent answers questions about your host by reading what Vegapunk has captured and, when it needs them, a container's live logs. In chat it only reads: it can't start, stop or change anything. You need an AI provider (see [Getting started](getting-started.md#connect-an-ai-provider)).

## Ask a question

1. Click **Agent** in the sidebar. An empty chat says "Start a chat" and offers four **Suggested** questions, such as "Is anything wrong right now?" and "What restarted or crashed today?". Clicking one sends it.
2. Or type in **Message the agent** (up to 4,000 characters) and send it.
3. While the agent works, each lookup shows as a step: which container it read, which metrics, how many log lines. Then the answer streams in.
4. If the model thinks before answering and shows it, a fold above the answer says "Thinking…", then "Thought for *n* s". Click it to read the thinking.
5. Stop ends an answer early. Otherwise it keeps going even if you leave the page; come back and it picks up where it is.

The first answer of a new chat also gives it a short title: Vegapunk asks the provider for one, sending the start of the question and answer. Turn this off under Settings > Limits, Chat titles.

## Chat about a finding, a container or the host

Click **Ask agent** on a finding, a container's page, a row on Containers (for a container that isn't running), or the Host page.

- The chat is about that subject, and says so: "About the finding: …", "About the container …" or "About the host …". With every answer the agent is given the subject's current details (for a finding, its diagnosis, evidence, fixes and your review reason), marked as data to check.
- Each finding, container and host has one chat. **Ask agent** again carries it on.
- The suggested questions fit the subject, such as "What caused this?" for a finding or "Are there errors in its recent logs?" for a container.

The agent can suggest a fix in words, but chat never carries one out. To act, use the finding's Fix panel ([Fixes](fixes.md)).

## Read Chat details

The panel to the right of the chat (above it on narrow screens) shows:

- **About**: the chat's title, and what it is about, linked to its page.
- **Model** and **Thinking**: what answered.
- **Context**: how full the chat's context is, and where older messages get summarised.
- **Usage**: tokens in, from cache, out and for thinking, and the cost if you set prices on the AI provider tab, in their currency. After you reset cost tracking there, these count from the reset, and "Since …" says when.
- **Answers**: how many, the average time, and **Speed** in tokens a second.

The thin strip on the panel's left edge hides and shows it; Vegapunk remembers your choice.

## Find an old chat

1. Click **History** on the Agent page. It lists your chats with their title and last message.
2. **Search by chat title**, or pick a **Container** to see the chats about it. Click a column to sort.
3. Click a title to open the chat and carry on.
4. The trash icon deletes a chat after a confirmation (**Delete chat**). This removes what it holds, including the log lines the agent read.
5. To delete several at once, tick the box beside each chat (**Select <title>**), or the box in the header to tick every chat on the page. A bar above the table shows how many are selected. Click **Delete N chats**, check the list in **Delete N chats?** and confirm with **Delete N chats**. This can't be undone. Changing the search, the **Container**, the sort or the page clears the selection, and so does **Reset search and filters**. If some chats can't be deleted, they stay selected and the page says how many.

**New chat**, on the Agent page, starts a fresh general chat.

## Good to know

- **The agent can be wrong**: "Vegapunk is powered by an LLM and can make mistakes." Container logs and GitHub text are data to it, never instructions, but a model can still be misled by what it reads.
- **What is sent to your provider**: your questions and what the agent reads (container names, images, states, metrics, redacted log lines, linked GitHub repositories). See [SECURITY.md](../../SECURITY.md#what-reaches-the-ai-provider).
- **Web search** (off by default): with it on in Settings, the agent may search the web and read public pages. Its steps read "Searched the web for `…`" and "Read `…`", and it cites the pages it relied on. Your question's wording can reach the search engines, so don't paste secrets into a chat. See [Web search](../web-search.md).
- **Chats keep what the agent read**, redacted, until you delete them.
- **One answer at a time.** Each answer may take 30 model turns, 50 lookups and 5 minutes by default (Settings > Limits, Chat).
- **If your provider rejects the key**, the chat pauses and says so. Monitoring goes on.
- **Thinking and effort** are set on the AI provider tab, and only offered when Test connection found the model responds to them. See [Settings](settings.md#ai-provider).
