"""The only code that talks to the web for the agent: SearXNG and page fetches.

A page is fetched at an address this module checked itself: the name is resolved
here, every resolved address must be public, and the connection goes to that address
(with the name in the Host header and in the TLS server name), so a name cannot
change what it points at between the check and the connection. Redirects are never
followed by the HTTP library; each hop passes every check again. No cookies, no
credentials, no environment proxies.
"""

import ipaddress
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx

from vegapunk.web.links import REFUSED_ADDRESS, REFUSED_HOST, check_link, is_public
from vegapunk.web.text import page_text

SEARCH_TIMEOUT = 10.0
READ_TIMEOUT = 15.0
MAX_BYTES = 2_000_000
MAX_REDIRECTS = 5
MAX_RESULT_TEXT = 500
USER_AGENT = "Vegapunk (homelab manager; +https://github.com/xdadwal/vegapunk)"
REDIRECTS = (301, 302, 303, 307, 308)
TEXT_TYPES = ("application/xhtml+xml", "application/json", "application/xml")

REFUSED_REDIRECTS = "Refused: the page redirected too many times."
REFUSED_TYPE = "Refused: the page is not text."
REFUSED_TIME = "The page took too long to load."
JSON_OFF = (
    "SearXNG answered, but its JSON format is switched off. "
    "Add json to search.formats in its settings.yml."
)


class WebError(Exception):
    """A failure whose text is one plain line, safe to show and to give the agent."""


@dataclass(frozen=True)
class Result:
    title: str
    url: str
    snippet: str


@dataclass(frozen=True)
class Page:
    url: str
    title: str
    text: str
    links: list[str]
    cut: bool


def system_resolve(host: str, port: int) -> list[str]:
    """Every address the system resolver gives for a name."""
    found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(item[4][0]).split("%", 1)[0] for item in found))


def _line(text: object, limit: int) -> str:
    return " ".join(str(text).split())[:limit]


class WebClient:
    def __init__(
        self,
        resolve: Callable[[str, int], list[str]] = system_resolve,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._resolve = resolve
        self._transport = transport

    def _client(self, timeout: float) -> httpx.Client:
        return httpx.Client(
            transport=self._transport,
            timeout=timeout,
            trust_env=False,
            follow_redirects=False,
            headers={"User-Agent": USER_AGENT},
        )

    def search(self, base_url: str, query: str, count: int = 8) -> list[Result]:
        url = base_url.rstrip("/") + "/search"
        try:
            with self._client(SEARCH_TIMEOUT) as client:
                reply = client.get(url, params={"q": query, "format": "json"})
        except (httpx.HTTPError, ValueError) as error:
            raise WebError(f"Couldn't reach SearXNG: {type(error).__name__}.") from None
        if reply.status_code == 403:
            raise WebError(JSON_OFF)
        if reply.status_code != 200:
            raise WebError(f"SearXNG answered with status {reply.status_code}.")
        try:
            items = reply.json()["results"]
            if not isinstance(items, list):
                raise TypeError
        except (ValueError, KeyError, TypeError):
            raise WebError(JSON_OFF) from None
        results: list[Result] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            link = str(item.get("url", "")).strip()
            try:
                scheme = urlsplit(link).scheme.lower()
            except ValueError:
                continue
            if scheme not in ("http", "https"):
                continue
            results.append(
                Result(
                    _line(item.get("title", ""), MAX_RESULT_TEXT),
                    link,
                    _line(item.get("content", ""), MAX_RESULT_TEXT),
                )
            )
            if len(results) >= count:
                break
        return results

    def test(self, base_url: str) -> str | None:
        """None if SearXNG answers with JSON, else the reason it doesn't."""
        try:
            self.search(base_url, "vegapunk test", 1)
        except WebError as error:
            return str(error)
        return None

    def read(self, url: str, *, max_chars: int, allow: Callable[[str], str | None]) -> Page:
        deadline = time.monotonic() + READ_TIMEOUT
        current = url.strip()
        for _hop in range(MAX_REDIRECTS + 1):
            got = self._hop(current, allow, deadline)
            if isinstance(got, str):
                current = got
                continue
            return self._page(current, max_chars, *got)
        raise WebError(REFUSED_REDIRECTS)

    def _hop(
        self, url: str, allow: Callable[[str], str | None], deadline: float
    ) -> str | tuple[str, bytes, bool]:
        """One request after its checks: the redirect target, or the body, type and cut."""
        refusal = check_link(url, secrets=(), names=()) or allow(url)
        if refusal:
            raise WebError(refusal)
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        https = parts.scheme.lower() == "https"
        port = parts.port or (443 if https else 80)
        if not host:
            raise WebError(REFUSED_HOST)
        try:
            addresses = self._resolve(host, port)
        except (OSError, UnicodeError):
            raise WebError("Couldn't find that address.") from None
        try:
            parsed = [ipaddress.ip_address(a) for a in addresses]
        except ValueError:
            raise WebError(REFUSED_ADDRESS) from None
        if not parsed or not all(is_public(ip) for ip in parsed):
            raise WebError(REFUSED_ADDRESS)
        ip = str(parsed[0])
        target = f"[{ip}]" if ":" in ip else ip
        request_url = f"{parts.scheme.lower()}://{target}:{port}{parts.path or '/'}"
        if parts.query:
            request_url += "?" + parts.query
        host_header = host if parts.port is None else f"{host}:{parts.port}"
        remaining = max(deadline - time.monotonic(), 0.1)
        extensions = {"sni_hostname": host} if https else {}
        try:
            with (
                self._client(remaining) as client,
                client.stream(
                    "GET",
                    request_url,
                    headers={"Host": host_header},
                    extensions=extensions,
                ) as response,
            ):
                if response.status_code in REDIRECTS:
                    location = response.headers.get("location", "").strip()
                    if not location:
                        raise WebError(f"The page answered with status {response.status_code}.")
                    return urljoin(url, location)
                if response.status_code != 200:
                    raise WebError(f"The page answered with status {response.status_code}.")
                kind = response.headers.get("content-type", "text/html")
                media = kind.split(";", 1)[0].strip().lower()
                if not (media.startswith("text/") or media in TEXT_TYPES):
                    raise WebError(REFUSED_TYPE)
                body, cut = bytearray(), False
                for chunk in response.iter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        del body[MAX_BYTES:]
                        cut = True
                        break
                    if time.monotonic() > deadline:
                        raise WebError(REFUSED_TIME)
                return kind, bytes(body), cut
        except httpx.TimeoutException:
            raise WebError(REFUSED_TIME) from None
        except httpx.HTTPError as error:
            raise WebError(f"Couldn't open the page: {type(error).__name__}.") from None

    def _page(self, url: str, max_chars: int, kind: str, body: bytes, cut: bool) -> Page:
        media, _, rest = kind.partition(";")
        charset = "utf-8"
        for item in rest.split(";"):
            name, _, value = item.partition("=")
            if name.strip().lower() == "charset":
                charset = value.strip().strip("\"'") or "utf-8"
        try:
            text = body.decode(charset, errors="replace")
        except LookupError:
            text = body.decode("utf-8", errors="replace")
        if media.strip().lower() in ("text/html", "application/xhtml+xml"):
            title, text, links = page_text(text, url)
        else:
            title, links = "", []
        if len(text) > max_chars:
            text, cut = text[:max_chars], True
        return Page(url=url, title=title, text=text, links=links, cut=cut)
