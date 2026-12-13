"""Turning a web page into the text the agent reads.

Only the page's own words are kept: scripts, styles, embedded frames and drawings, page
furniture (navigation, header, footer, side bars, forms) and hidden elements (`hidden`,
`aria-hidden="true"`, an inline `display: none` or `visibility: hidden`), where a page
can put text for a model that no reader sees, are dropped. Line breaks in `pre` stay,
and links are collected as absolute addresses, without their `#fragment`, each once,
leaving out links back to the page itself. Nothing here follows a link or runs anything.
"""

import re
from html.parser import HTMLParser
from urllib.parse import urldefrag, urljoin, urlsplit

from vegapunk.web.links import normalise

SKIPPED = frozenset(
    {"script", "style", "noscript", "template", "svg", "iframe"}
    | {"nav", "footer", "header", "aside", "form"}
)
VOID = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source"}
    | {"track", "wbr"}
)
BLOCKS = frozenset(
    {"p", "div", "br", "li", "ul", "ol", "tr", "table", "section", "article", "main", "pre"}
    | {"h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "dt", "dd", "hr", "details", "summary"}
)
MAX_LINKS = 100
MAX_TITLE = 300
_SPACE = re.compile(r"\s+")


def _hidden(attrs: list[tuple[str, str | None]]) -> bool:
    """True for an element the page hides from its readers."""
    for key, value in attrs:
        key = key.lower()
        value = (value or "").lower()
        if key == "hidden":
            return True
        if key == "aria-hidden" and value.strip() == "true":
            return True
        if key == "style":
            style = re.sub(r"\s+", "", value)
            if "display:none" in style or "visibility:hidden" in style:
                return True
    return False


def _key(url: str) -> str:
    try:
        return normalise(url)
    except ValueError:
        return url


class _Reader(HTMLParser):
    def __init__(self, base: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base = base
        self.parts: list[str] = []
        self.title = ""
        self.links: list[str] = []
        self._seen = {_key(urldefrag(base)[0])} if base else set()  # the page counts as seen
        self._skip_tag = ""  # the element being dropped, with everything in it
        self._skip = 0  # how deep in elements of that name
        self._pre = 0
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._skip:
            if tag == self._skip_tag:
                self._skip += 1
            return
        if tag not in VOID and (tag in SKIPPED or _hidden(attrs)):
            self._skip_tag, self._skip = tag, 1
            return
        if tag == "title":
            self._in_title = True
        elif tag == "base":
            href = dict(attrs).get("href")
            if href and not self.base:
                self.base = href
        elif tag == "a":
            self._link(dict(attrs).get("href"))
        if tag == "pre":
            self._pre += 1
        if tag in BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self._skip:
            if tag == self._skip_tag:
                self._skip -= 1
            return
        if tag == "title":
            self._in_title = False
        if tag == "pre":
            self._pre = max(0, self._pre - 1)
        if tag in BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
            return
        if self._skip:
            return
        if self._pre:
            self.parts.append(data)
            return
        text = _SPACE.sub(" ", data)
        if not self.parts or self.parts[-1].endswith("\n"):
            text = text.lstrip()
        if text:
            self.parts.append(text)

    def _link(self, href: str | None) -> None:
        if not href or len(self.links) >= MAX_LINKS:
            return
        try:
            url = urldefrag(urljoin(self.base, href.strip()))[0]
            scheme = urlsplit(url).scheme.lower()
        except ValueError:
            return
        key = _key(url)
        if scheme not in ("http", "https") or key in self._seen:
            return  # seen already, or back to this page (a table of contents' anchors)
        self._seen.add(key)
        self.links.append(url)


def page_text(body: str, base: str = "") -> tuple[str, str, list[str]]:
    """The title, the text and the absolute http(s) links of an HTML page.

    `base` is the page's own address, which relative links are made absolute against.
    """
    reader = _Reader(base)
    try:
        reader.feed(body)
        reader.close()
    except Exception:  # noqa: BLE001 - a broken page gives what was read so far
        pass
    lines = [line.rstrip() for line in "".join(reader.parts).split("\n")]
    out: list[str] = []
    for line in lines:
        if line or (out and out[-1]):
            out.append(line)
    title = _SPACE.sub(" ", reader.title).strip()[:MAX_TITLE]
    return title, "\n".join(out).strip(), reader.links
