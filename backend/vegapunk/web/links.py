"""Deciding which links and searches the agent may send to the web.

The agent can search and open pages, and a link or a search is a way to leak: a
secret, a host's name or a private address can be written into the address itself.
These checks look only at the text of a link or a search, before anything is sent.
They are pure functions with no network. Finding what a name resolves to is done
later, where the connection is made.

`check_link` and `check_query` return None when the text may go out, or one plain
line saying why not. Whatever the agent writes is data, so every rule fails closed.
"""

import ipaddress
import math
import re
import socket
from collections import Counter
from collections.abc import Sequence
from urllib.parse import unquote, urlsplit, urlunsplit

from vegapunk.ai.redact import redact

MAX_LINK = 2_000
MAX_QUERY = 200
MAX_PIECE = 64
MAX_ENTROPY = 4.5
MIN_NAME = 3
MIN_SECRET = 4
PORTS = (None, 80, 443)

REFUSED_SCHEME = "Refused: only http and https links can be opened."
REFUSED_LONG = "Refused: the address is too long."
REFUSED_USERINFO = "Refused: the address holds a user name or password."
REFUSED_PORT = "Refused: only the standard web ports, 80 and 443, can be used."
REFUSED_HOST = "Refused: the address has no usable host name."
REFUSED_ADDRESS = "Refused: the address points inside this network."
REFUSED_IP = "Refused: the address is an IP address. Use a host name."
REFUSED_ADDRESS_TEXT = "Refused: the address carries an IP address."
REFUSED_TOKEN = "Refused: the address carries something that looks like a token."
REFUSED_SECRET = "Refused: the address carries a secret."
REFUSED_NAME = "Refused: the address carries the name of a host or container."
REFUSED_BLOB = "Refused: the address carries a long encoded value."
REFUSED_QUERY_EMPTY = "Refused: the search is empty."
REFUSED_QUERY_LONG = f"Refused: the search is longer than {MAX_QUERY} characters."
REFUSED_QUERY_TEXT = "Refused: the search holds characters that cannot be printed."
REFUSED_QUERY_IP = (
    "Refused: the search names this host or an IP address. "
    "Search for the software and the error instead."
)
REFUSED_QUERY_TOKEN = "Refused: the search carries something that looks like a token."
REFUSED_QUERY_SECRET = "Refused: the search carries a secret."

_V4_IN_TEXT = re.compile(r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.])")
_ENCODED = re.compile(r"[A-Za-z0-9+/=]+")
_HEX = re.compile(r"[0-9a-fA-F]+")
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def is_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """True only for an address that is on the public internet."""
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return is_public(ip.ipv4_mapped)
        if ip.sixtofour is not None:
            return is_public(ip.sixtofour)
        if ip.teredo is not None:
            return False
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


def _address(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """The address a host stands for, in any form a browser would accept, else None."""
    host = host.rstrip(".")
    if ":" in host:
        try:
            return ipaddress.ip_address(host.split("%", 1)[0])
        except ValueError:
            return None
    try:
        # inet_aton accepts decimal, octal, hex and short forms: 2130706433, 0x7f.1, 127.1
        return ipaddress.IPv4Address(socket.inet_aton(host))
    except (OSError, ValueError, UnicodeError):
        return None


def _entropy(text: str) -> float:
    counts = Counter(text)
    return -sum(n / len(text) * math.log2(n / len(text)) for n in counts.values())


def _decode(text: str) -> str | None:
    """Percent-decode until nothing changes, or None if it still changes after 5 rounds."""
    for _ in range(5):
        step = unquote(text)
        if step == text:
            return text
        text = step
    return text if unquote(text) == text else None


def _pieces(parts) -> list[str] | None:
    """The path segments and the query keys and values, decoded; None if undecodable."""
    raw = parts.path.split("/") + re.split(r"[&=]", parts.query.replace("+", " "))
    out = [_decode(piece) for piece in raw]
    return None if None in out else out  # type: ignore[return-value]


def _is_blob(piece: str) -> bool:
    if len(piece) <= MAX_PIECE:
        return False
    if _ENCODED.fullmatch(piece) or _HEX.fullmatch(piece):
        return True
    if _entropy(piece) > MAX_ENTROPY:
        return True
    bare = re.sub(r"[-_.]", "", piece)
    if len(bare) <= MAX_PIECE:
        return False
    return bool(_HEX.fullmatch(bare)) or _entropy(bare) > MAX_ENTROPY


def _mentions_address(text: str) -> bool:
    """True if `text` holds an IPv4 or IPv6 address anywhere."""
    if _V4_IN_TEXT.search(text):
        return True
    for word in re.split(r"[\s,;()\[\]<>\"'/?=&]+", text):
        word = word.strip(".")
        if ":" in word and _address(word) is not None:
            return True
    return False


def _has_name(text: str, names: Sequence[str]) -> bool:
    """True if `text` holds one of `names` as a whole word: letters and digits around it
    join it to another word, anything else (`.`, `-`, `_`, `/`) separates it."""
    return any(
        len(name) >= MIN_NAME
        and re.search(rf"(?<![a-z0-9]){re.escape(name)}(?![a-z0-9])", text, re.IGNORECASE)
        for name in names
    )


def _host_has_name(host: str, names: Sequence[str]) -> bool:
    """True if a host name carries one of `names` where a link can choose it: in any label
    but the last two (`ohara.attacker.com`, `x.ohara.attacker.com`). The last two are the
    site itself, so `docs.searxng.org`, `help.ubuntu.com` and `www.ohara.com` never count.
    Looking such a host up would already send the name to someone's DNS server."""
    labels = (_decode(host) or host).lower().rstrip(".").split(".")
    return len(labels) >= 3 and _has_name(".".join(labels[:-2]), names)


def _has_secret(text: str, secrets: Sequence[str]) -> bool:
    return any(len(s) >= MIN_SECRET and s in text for s in secrets)


def _on_linked_repo(parts, repos: Sequence[str]) -> bool:
    """True for an https link to github.com whose path is a linked repository's
    (`/<owner>/<name>`, or under it). `repos` are `owner/name` in lower case."""
    if not repos or parts.scheme.lower() != "https" or parts.port not in (None, 443):
        return False
    if (parts.hostname or "") != "github.com":
        return False
    # Matched on the decoded path, and never through a dot segment or a backslash: a client
    # removes `..` before sending, so `/<owner>/<name>/../other` would reach another page.
    path = _decode(parts.path)
    if path is None or "\\" in path:
        return False
    if any(segment in (".", "..") for segment in path.split("/")):
        return False
    path = path.lower()
    return any(path == f"/{repo}" or path.startswith(f"/{repo}/") for repo in repos if repo)


def check_link(
    url: str, *, secrets: Sequence[str], names: Sequence[str], repos: Sequence[str] = ()
) -> str | None:
    """None if `url` may be opened, else the line saying why not. `repos` are the
    repositories linked in Settings, `owner/name` in lower case: a page of one of them on
    github.com may carry the host's names (a repository is often named after the host),
    and every other rule still holds."""
    if len(url) > MAX_LINK:
        return REFUSED_LONG
    try:
        parts = urlsplit(url.strip())
        port = parts.port
        host = parts.hostname
    except ValueError:
        return REFUSED_HOST
    if parts.scheme.lower() not in ("http", "https"):
        return REFUSED_SCHEME
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return REFUSED_USERINFO
    if port not in PORTS:
        return REFUSED_PORT
    if not host:
        return REFUSED_HOST
    ip = _address(host)
    if ip is not None:
        return REFUSED_IP if is_public(ip) else REFUSED_ADDRESS
    decoded = _decode(url)
    pieces = _pieces(parts)
    if decoded is None or pieces is None:
        return REFUSED_BLOB
    if redact(decoded) != decoded:
        return REFUSED_TOKEN
    if _has_secret(decoded, secrets):
        return REFUSED_SECRET
    rest = _decode(parts.path + "?" + parts.query) or ""
    if not _on_linked_repo(parts, repos) and (
        _has_name(rest, names) or _host_has_name(host, names)
    ):
        return REFUSED_NAME
    if _mentions_address(rest):
        return REFUSED_ADDRESS_TEXT
    if any(_is_blob(piece) for piece in pieces):
        return REFUSED_BLOB
    return None


def check_query(query: str, *, secrets: Sequence[str], names: Sequence[str]) -> str | None:
    """None if `query` may be sent to a search engine, else the line saying why not."""
    if not query.strip():
        return REFUSED_QUERY_EMPTY
    if len(query) > MAX_QUERY:
        return REFUSED_QUERY_LONG
    if not query.isprintable():
        return REFUSED_QUERY_TEXT
    if _mentions_address(query):
        return REFUSED_QUERY_IP
    if _has_name(query, names):
        return REFUSED_QUERY_IP
    if redact(query) != query:
        return REFUSED_QUERY_TOKEN
    if _has_secret(query, secrets):
        return REFUSED_QUERY_SECRET
    return None


def normalise(url: str) -> str:
    """The link with its scheme and host in lower case, no default port and no fragment."""
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if ":" in host:
        host = f"[{host}]"
    port = parts.port
    if port is not None and port != {"http": 80, "https": 443}.get(scheme):
        host = f"{host}:{port}"
    return urlunsplit((scheme, host, parts.path, parts.query, ""))


def on_trusted_site(url: str, sites: Sequence[str]) -> bool:
    """True if the link's host is one of `sites` or a sub-domain of one."""
    try:
        host = (urlsplit(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return False
    return any(host == site or host.endswith("." + site) for site in sites if site)


def clean_site(text: str) -> str:
    """A trusted site as a lower-case domain, or ValueError if it is anything else."""
    site = text.strip().lower()
    labels = site.split(".")
    if len(site) > 253 or len(labels) < 2 or _address(site) is not None:
        raise ValueError("A site is a plain domain such as docs.example.org.")
    if not all(_LABEL.fullmatch(label) for label in labels) or labels[-1].isdigit():
        raise ValueError("A site is a plain domain such as docs.example.org.")
    return site
