"""The only code that talks to the web for the agent: SearXNG and page fetches.

A page is fetched at an address this module checked itself: the name is resolved
here, every resolved address must be public, and the connection goes to that address
(with the name in the Host header and in the TLS server name), so a name cannot
change what it points at between the check and the connection. Redirects are never
followed by the HTTP library; each hop passes every check again. No cookies, no
credentials, no environment proxies.
"""

import codecs
import ipaddress
import socket
import threading
import time
import zlib
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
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
TEXT_TYPES = ("text/html", "text/plain", "text/markdown", "application/json")

REFUSED_REDIRECTS = "Refused: the page redirected too many times."
REFUSED_TYPE = "Refused: the page is not text."
REFUSED_ENCODING = "Refused: the page uses a compression that is not supported."
REFUSED_TIME = "Stopped: the page took longer than 15 seconds."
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


def _remaining(deadline: float) -> float:
    left = deadline - time.monotonic()
    if left <= 0:
        raise WebError(REFUSED_TIME)
    return left


def _collect(response: httpx.Response, deadline: float) -> tuple[bytes, bool]:
    """The decoded body up to the cap, and whether it was cut.

    Compression is undone here, never by httpx, so what is decoded is bounded: at
    most MAX_BYTES plus one byte is ever held, however small the compressed reply.
    """
    encoding = response.headers.get("content-encoding", "").strip().lower()
    if encoding not in ("", "identity", "gzip"):
        raise WebError(REFUSED_ENCODING)
    inflater = zlib.decompressobj(16 + zlib.MAX_WBITS) if encoding == "gzip" else None
    body = bytearray()
    for chunk in response.iter_raw():
        _remaining(deadline)
        if inflater is None:
            body += chunk[: MAX_BYTES + 1 - len(body)]
        else:
            data = chunk
            try:
                while data and len(body) <= MAX_BYTES:
                    body += inflater.decompress(data, MAX_BYTES + 1 - len(body))
                    data = inflater.unconsumed_tail
            except zlib.error:
                raise WebError("Couldn't read the page: its compression is broken.") from None
        if len(body) > MAX_BYTES:
            del body[MAX_BYTES:]
            return bytes(body), True
    return bytes(body), False


def _line(text: object, limit: int) -> str:
    return " ".join(str(text).split())[:limit]


def _bounded(work: Callable[[], object], deadline: float, client: list[httpx.Client]) -> object:
    """Run `work` in a thread and stop waiting for it at the deadline.

    The HTTP library's timeouts apply to each socket operation, so a server that
    sends a byte now and then could hold a read for ever. When the time is used, the
    request's client is closed and the thread is left to end on its own.
    """
    outcome: list[object] = []

    def run() -> None:
        try:
            outcome.append(work())
        except BaseException as error:  # noqa: BLE001 - handed to the caller's thread
            outcome.append(error)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(_remaining(deadline))
    if thread.is_alive():
        for active in client:
            try:
                active.close()
            except Exception:  # noqa: BLE001 - closing is only to hurry the thread along
                pass
        raise WebError(REFUSED_TIME)
    result = outcome[0]
    if isinstance(result, BaseException):
        raise result
    return result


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
            timeout=httpx.Timeout(timeout),
            trust_env=False,
            follow_redirects=False,
            headers={"User-Agent": USER_AGENT},
        )

    def search(self, base_url: str, query: str, count: int = 8) -> list[Result]:
        url = base_url.rstrip("/") + "/search"
        try:
            with self._client(SEARCH_TIMEOUT) as client:
                reply = client.get(url, params={"q": query, "format": "json"})
        except (httpx.HTTPError, httpx.InvalidURL, ValueError) as error:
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
        https = parts.scheme.lower() == "https"
        port = parts.port or (443 if https else 80)
        try:
            host = (parts.hostname or "").lower().encode("idna").decode("ascii")
        except UnicodeError:
            raise WebError(REFUSED_HOST) from None
        if not host:
            raise WebError(REFUSED_HOST)
        addresses = self._lookup(host, port, deadline)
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
        extensions = {"sni_hostname": host} if https else {}
        active: list[httpx.Client] = []

        def fetch() -> str | tuple[str, bytes, bool]:
            client = self._client(_remaining(deadline))
            active.append(client)
            with (
                client,
                client.stream(
                    "GET",
                    request_url,
                    headers={"Host": host_header, "Accept-Encoding": "gzip, identity"},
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
                kind = response.headers.get("content-type", "")
                if kind.split(";", 1)[0].strip().lower() not in TEXT_TYPES:
                    raise WebError(REFUSED_TYPE)
                body, cut = _collect(response, deadline)
                return kind, body, cut

        try:
            return _bounded(fetch, deadline, active)  # type: ignore[return-value]
        except WebError:
            raise
        except httpx.TimeoutException:
            raise WebError(REFUSED_TIME) from None
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, RuntimeError) as error:
            raise WebError(f"Couldn't open the page: {type(error).__name__}.") from None

    def _lookup(self, host: str, port: int, deadline: float) -> list[str]:
        """The resolver's answer, given up on when the read's time is used."""
        pool = ThreadPoolExecutor(max_workers=1)
        try:
            return pool.submit(self._resolve, host, port).result(timeout=_remaining(deadline))
        except FutureTimeout:
            raise WebError(REFUSED_TIME) from None
        except (OSError, UnicodeError, ValueError):
            raise WebError("Couldn't find that address.") from None
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    def _page(self, url: str, max_chars: int, kind: str, body: bytes, cut: bool) -> Page:
        media, _, rest = kind.partition(";")
        charset = "utf-8"
        for item in rest.split(";"):
            name, _, value = item.partition("=")
            if name.strip().lower() == "charset":
                charset = value.strip().strip("\"'") or "utf-8"
        try:
            if not getattr(codecs.lookup(charset), "_is_text_encoding", True):
                raise LookupError(charset)
            text = body.decode(charset, errors="replace")
        except (LookupError, UnicodeError, ValueError):
            text = body.decode("utf-8", errors="replace")
        if media.strip().lower() == "text/html":
            title, text, links = page_text(text, url)
        else:
            title, links = "", []
        if len(text) > max_chars:
            text, cut = text[:max_chars], True
        return Page(url=url, title=title, text=text, links=links, cut=cut)
