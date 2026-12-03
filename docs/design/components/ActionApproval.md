# ActionApproval

The card the agent shows in the conversation when it wants to change a host, and the record of what happened next.

- **Title:** a question naming the action and the target: "Restart home-assistant on pi-garage?"
- **Body:** what will happen. Downtime ("unavailable for about 40 seconds"), side effects ("automations that fire during the restart are skipped"), and what will not change.
- **Reason:** why it is asking, in the fixed terms: "pi-garage is set to Ask first". Stopping a container always asks, at every agent permission level: "Stopping a container always asks, at every agent permission level".
- **Buttons:** the primary names the action ("Restart home-assistant"); the other is "Not now". Use `destructive` for stop and anything else with downtime people didn't ask for.

| state | shows |
| --- | --- |
| `pending` | the card with an `accent` border, waiting for you |
| `running` | the button loading with `runningLabel` ("Restarting…"); Not now is disabled |
| `done` | a success Alert: `result` says what happened and when, `resultDetail` shows the evidence it worked |
| `failed` | a danger Alert: `error` says what went wrong, `errorDetail` what the agent knows, and Try again |
| `dismissed` | one plain line; the finding stays open in Alerts |

When it finishes, focus moves to the result, so keyboard users hear it. Never mark it `done` before the agent reports the result, and never say a fix worked without showing why (a health check, a metric, a log line).
