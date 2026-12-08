# Troubleshooting

Most problems say what is wrong in Vegapunk's own log. From the folder you installed it in:

```sh
docker compose logs vegapunk
```

The [install guide's troubleshooting section](../install.md#troubleshooting) covers the common ones, each with what you see and what to do:

- ["Vegapunk can't read the Docker socket"](../install.md#vegapunk-cant-read-the-docker-socket): Containers stays empty.
- [Port 8000 is already in use](../install.md#port-8000-is-already-in-use).
- [It keeps restarting after going back to an older version](../install.md#it-keeps-restarting-after-going-back-to-an-older-version).
- [Forgot your password](../install.md#forgot-your-password).
- ["Your AI provider rejected the API key"](../install.md#your-ai-provider-rejected-the-api-key): the chat pauses; monitoring goes on.
- [Nothing is shown yet](../install.md#nothing-is-shown-yet), right after the first start.
- [Docker Desktop shows the wrong memory, storage or host name](../install.md#docker-desktop-shows-the-wrong-memory-storage-or-host-name).
- [Behind an HTTPS reverse proxy](../install.md#behind-an-https-reverse-proxy).
- ["Can't use the data directory"](../install.md#cant-use-the-data-directory).

## In the app

- **A finding says "Agent: not run".** There is no AI provider, the agent is switched off (Settings > AI provider, **Enabled**), Investigation is off (Settings > Checks), or the daily investigation limit is 0. See [Findings](findings.md#handle-it).
- **Apply is greyed out on a fix.** The reason is under the button: for example the permission level is Observe only, the prompt has unsaved edits, the container was recreated since the fix was proposed, there is no working AI provider, another fix is running, or host commands can't run here. See [Fixes](fixes.md) and [host-fixes.md](../host-fixes.md#where-it-cant-work).
- **Settings > Limits shows an error and won't save.** `vegapunk.toml` has a mistake; Vegapunk keeps the last good values. Fix the line it names, or overwrite the file with the values in effect. See [Settings file](../install.md#settings-file).
- **"The server hasn't answered in 10 seconds"** on a page: Vegapunk is busy or stopped. Check `docker compose ps`, then the log.

## Still stuck

Check [known issues](../known-issues.md), then ask in [Discussions](https://github.com/xdadwal/vegapunk/discussions) or file a bug: [SUPPORT.md](../../SUPPORT.md) says what to include. Report a security problem privately, as [SECURITY.md](../../SECURITY.md#reporting-a-vulnerability) says.
