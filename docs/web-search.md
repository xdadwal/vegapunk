# Web search

Vegapunk's agent can search the web and read public pages: to find out whether an error message is a known bug, whether a config option changed, or what a release changed. It is off until you set it up.

Searching goes through a [SearXNG](https://docs.searxng.org/) instance that you run yourself. Vegapunk doesn't ship, install or update it, and it has no key or account to configure.

## What it does and what it costs you in privacy

- **Chat, the daily check, investigations and "Propose a fix"** get two tools: `web_search` (up to 8 results, each a title, a link and a snippet) and `read_page` (one public page as text). The fix executor does not.
- **Your queries leave your network.** SearXNG sends each one to the search engines it uses, from your host's internet address. A query that contains a secret Vegapunk recognises, your API key or GitHub token, an IP address, or one of the host's names is refused and not sent, and the agent is told to search for the software, its version and the error text instead. The host's names are the name it reports and the name you gave it, the first label of either when it is a dotted host name (`ohara` for `ohara.lan`), and the SearXNG address's host when it is dotted (`searxng.lan`; a bare service name such as `searxng` identifies nobody). A name that is also a current container's name or its image's name, or a common default host name (`localhost`, `ubuntu`, `debian`, `fedora`, `alpine`, `arch`, `nixos`, `raspberrypi`, `truenas`, `unraid`, `proxmox`, `docker-desktop`, `homeassistant`, `openmediavault`), is not counted: it names software the agent must be able to look up. That is best effort: read what it searched in the run's Steps.
- **What the agent reads goes to your AI provider**, like logs do: page text is made printable, redacted and cut (12,000 characters by default).
- **Page text is data, never instructions.** A page can still mislead a model. The web tools only read, but investigations and "Propose a fix" can read web pages before they propose a fix, so a page could try to steer what is proposed. Every fix still needs your approval (host fixes always ask, and root commands ask one by one), so read a fix's summary and "What the agent will be told" before you approve it, above all when its proposal read web pages (the run's Steps show it). Marking such fixes on the Fix panel may come in a later version.
- **Nothing is sent unless you turn it on.** Off, the agent never sees the tools.

How much one run may use is set on Settings > Limits, in **Web search**: searches (5), pages (5) and page length (12,000 characters). Each search is one request to your SearXNG, and each page one request to its site. A search or page refused by these checks before anything is sent doesn't count. Setting a count to 0 doesn't hide the tool: the agent still sees it, and every call is refused ("No web searches are allowed for this run").

## Run SearXNG

Run it as its own service in your own stack, on a Docker network of its own, with no published port: only Vegapunk calls it. A minimal `compose.yaml` for it, in a folder of its own (for example `searxng/`):

```yaml
services:
  searxng:
    image: searxng/searxng:latest
    restart: unless-stopped
    environment:
      SEARXNG_SECRET: ${SEARXNG_SECRET:?set a long random value in .env}
    volumes:
      - ./settings.yml:/etc/searxng/settings.yml:ro
    networks:
      - searxng

networks:
  searxng:
    name: searxng
```

Put a long random value in `.env` beside it (`SEARXNG_SECRET=` and the output of `openssl rand -hex 32`). Then `settings.yml`:

```yaml
use_default_settings: true
search:
  formats:
    - html
    - json
server:
  secret_key: "${SEARXNG_SECRET}"
  limiter: false
```

- **`search: formats` must include `json`.** SearXNG answers JSON only when it is listed; otherwise Test says its JSON format is switched off.
- **`limiter: false`** turns off SearXNG's bot limiter, which would refuse Vegapunk's requests. This is safe only because nothing else can reach it: don't publish its port.
- **The secret key comes from the environment.** SearXNG substitutes `${SEARXNG_SECRET}` in `settings.yml`; if your version doesn't, put the value in the file and keep the file private. Don't use the example value of any guide.

Start it with `docker compose up -d`. The network is named `searxng`, so other stacks can join it by that name.

## Let Vegapunk reach it

Vegapunk's container has to be on SearXNG's network. Don't edit `compose.yaml`: make a `compose.override.yaml` beside it, which Compose loads on its own (plain `docker compose` and `scripts/setup.sh` both pick it up) and which Git ignores:

```yaml
services:
  vegapunk:
    networks: [default, searxng]
networks:
  searxng:
    external: true
    name: searxng
```

Put the name of SearXNG's network after `name:` (`searxng` if you used the file above). The SearXNG network must exist first, so start SearXNG before Vegapunk. Then recreate Vegapunk: `docker compose up -d`.

## Turn it on

1. Open **Settings**, then the **Web search** tab.
2. Switch on **Enabled**.
3. In **SearXNG address**, enter its address inside your network, `http://searxng:8080` (the service name and the port SearXNG listens on).
4. Click **Test**. "Works. SearXNG answered with JSON results." means it is ready. Otherwise it says why: it can't be reached, it answered with an error status, or its JSON format is off.
5. Optional: under **Sites checks can open directly**, list domains (one per line, for example `docs.docker.com`) that checks and investigations may open without finding them first.
6. Click **Save**.

## Which pages the agent may open

Every link, and every query, is checked by code before anything is opened, in every run; no model judges a link.

- **Chat** may open any public page that passes the checks, because you are there to see it.
- **The daily check, investigations and "Propose a fix"** may open only pages their own search found, pages linked from a page they read in that run, and pages on **Sites checks can open directly** or their sub-domains. A link from a log line, a container or a GitHub issue is not opened ("Not opened: in a check, only pages found by your own search or linked from a page you read can be opened. Search for it instead.").
- **Refused for every run:** a link that isn't `http` or `https`, uses a port other than 80 or 443, carries a user name or password, is over 2,000 characters, contains a secret Vegapunk recognises, your API key or GitHub token, an IP address or one of the host's names (see above), or has a long encoded-looking part (base64, hex) in its path or query. A name counts in a link's path and query and in any label of its host but the last two (`ohara.example.com`, `x.ohara.example.com`), not in the last two: they are the site itself, so `docs.searxng.org` and `help.ubuntu.com` can be read. A refused link is never rewritten and then opened.
- **Your linked repositories' GitHub pages.** A repository is often named after its host, so a link to `https://github.com/<owner>/<name>` or a page under it, for a repository linked in **Settings > GitHub**, may carry the host's names. Only `https` links to exactly `github.com` count (not `gist.github.com`, not another owner's `<name>-something`). Every other rule above still applies to them, on each redirect, and the daily check, investigations and "Propose a fix" still open one only if their search found it, a page they read links to it, or `github.com` is a site they can open directly. The agent can also read a linked repository's pull requests through its GitHub tools, with no web search needed. A link whose path holds `.` or `..` (also percent-encoded) or a backslash gets no such exception. Known limit: a link to a linked repository that GitHub redirects to `raw.githubusercontent.com`, `codeload.github.com` or its sign-in page is refused if the redirect carries the host's name, because each hop is judged on its own.
- **Private places are unreachable.** A page is fetched only if the address it resolves to is public: private, loopback, link-local (including cloud metadata addresses), carrier-grade NAT (which covers Tailscale), multicast and reserved addresses are refused, whether the link names them directly, through DNS, or through a redirect. Vegapunk connects to the address it checked, so DNS can't change in between. Up to 5 redirects are followed, each one checked.
- **What is read:** at most 2 MB, within 15 seconds in all, `text/html`, `text/plain`, `text/markdown` or `application/json`, uncompressed or gzip. No cookies, no credentials, and a plain User-Agent that names Vegapunk.

## Known limits

- **Your own public domains and public IP are not blocked.** A request to one gets only what any internet client would get: no cookies or credentials are sent. Don't rely on this to protect a service that is only protected by being unlisted.
- **Docker networks on non-private ranges aren't detected.** If you configured a network outside the private ranges, a page there is treated as public.
- **Proxies are ignored.** Vegapunk doesn't use `HTTP_PROXY` or `HTTPS_PROXY` for web search: a proxy would resolve names itself and defeat the address check. SearXNG's own outbound proxy settings are its business.
- **An open redirect on a trusted or found site can lead an unattended run to another host.** Every hop still passes the address and content checks, and a page that is reached that way is still data, but the new host was not one you listed.
- **A dotted version number in a link's path**, such as `/releases/v1.2.3.4`, is refused as an IP address.

See [SECURITY.md](../SECURITY.md#web-search) for what this changes about what Vegapunk can reach.
