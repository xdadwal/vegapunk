"""Turning a web page into the text the agent reads.

Only the page's own words are kept: scripts, styles and page furniture (navigation,
header, footer, side bars, forms) are dropped, line breaks in `pre` stay, and links
are collected as absolute addresses. Nothing here follows a link or runs anything.
"""

import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

SKIPPED = frozenset(
    {"script", "style", "noscript", "template", "svg", "nav", "footer", "header", "aside", "form"}
)
BLOCKS = frozenset(
    {"p", "div", "br", "li", "ul", "ol", "tr", "table", "section", "article", "main", "pre"}
    | {"h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "dt", "dd", "hr", "details", "summary"}
)
MAX_LINKS = 100
MAX_TITLE = 300
_SPACE = re.compile(r"\s+")


class _Reader(HTMLParser):
    def __init__(self, base: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base = base
        self.parts: list[str] = []
        self.title = ""
        self.links: list[str] = []
        self._skip = 0
        self._pre = 0
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in SKIPPED:
            self._skip += 1
            return
        if self._skip:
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
        if tag in SKIPPED:
            self._skip = max(0, self._skip - 1)
            return
        if self._skip:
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
            url = urljoin(self.base, href.strip())
            scheme = urlsplit(url).scheme.lower()
        except ValueError:
            return
        if scheme in ("http", "https") and url not in self.links:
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
