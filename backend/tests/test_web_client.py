import httpx
import pytest

from vegapunk.web.client import MAX_BYTES, WebClient, WebError
from vegapunk.web.text import page_text

PUBLIC = "93.184.216.34"


def allow_all(url: str) -> None:
    return None


def client(handler, hosts=None) -> tuple[WebClient, list[httpx.Request]]:
    seen: list[httpx.Request] = []
    table = hosts if hosts is not None else {}

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    def resolve(host: str, port: int) -> list[str]:
        if host not in table:
            raise OSError("no such host")
        return table[host]

    return WebClient(resolve, httpx.MockTransport(wrapped)), seen


def raw(content: bytes, headers: dict[str, str]) -> httpx.Response:
    """A reply as a transport gives it: a stream, not yet read."""
    return httpx.Response(200, headers=headers, stream=httpx.ByteStream(content))


def html(body: str = "<p>hi</p>", kind: str = "text/html") -> httpx.Response:
    return raw(body.encode(), {"content-type": kind})


def test_search_parses_results():
    items = [{"title": f"T{i}", "url": f"https://e.org/{i}", "content": f"c{i}"} for i in range(10)]
    items.insert(0, {"title": "x", "url": "javascript:alert(1)", "content": ""})
    c, seen = client(lambda r: httpx.Response(200, json={"results": items}))
    out = c.search("http://searx.lan:8080", "nginx 502", 8)
    assert len(out) == 8 and out[0].url == "https://e.org/0" and out[0].snippet == "c0"
    assert seen[0].url.path == "/search"
    assert seen[0].url.params["q"] == "nginx 502" and seen[0].url.params["format"] == "json"


@pytest.mark.parametrize(
    "reply",
    [httpx.Response(403, text="no"), httpx.Response(200, text="<html></html>")],
)
def test_search_json_off(reply):
    c, _ = client(lambda r: reply)
    with pytest.raises(WebError, match="JSON format"):
        c.search("http://searx.lan", "q")


def test_search_unreachable():
    def boom(request):
        raise httpx.ConnectError("refused")

    c, _ = client(boom)
    with pytest.raises(WebError) as err:
        c.search("http://searx.lan", "q")
    assert str(err.value).startswith("Couldn't reach SearXNG")


def test_read_connects_to_checked_ip():
    c, seen = client(lambda r: html(), {"example.org": [PUBLIC]})
    page = c.read("https://example.org/a?b=1", max_chars=1000, allow=allow_all)
    request = seen[0]
    assert request.url.host == PUBLIC and request.url.query == b"b=1"
    assert request.headers["host"] == "example.org"
    assert request.extensions["sni_hostname"] == "example.org"
    assert page.text == "hi" and page.url == "https://example.org/a?b=1"


def test_read_refuses_private_resolution():
    c, seen = client(lambda r: html(), {"example.org": ["10.0.0.5", PUBLIC]})
    with pytest.raises(WebError, match="inside this network"):
        c.read("http://example.org/", max_chars=1000, allow=allow_all)
    assert seen == []


@pytest.mark.parametrize("target", ["http://192.168.1.1/", "http://x.org:8080/"])
def test_read_redirect_to_private_refused(target):
    def handler(request):
        return httpx.Response(302, headers={"location": target})

    c, seen = client(handler, {"example.org": [PUBLIC], "x.org": [PUBLIC]})
    with pytest.raises(WebError, match="Refused"):
        c.read("http://example.org/", max_chars=1000, allow=allow_all)
    assert len(seen) == 1


def test_read_redirect_limit():
    c, seen = client(
        lambda r: httpx.Response(302, headers={"location": "/next"}), {"example.org": [PUBLIC]}
    )
    with pytest.raises(WebError, match="redirected too many times"):
        c.read("http://example.org/", max_chars=1000, allow=allow_all)
    assert len(seen) == 6


def test_read_allow_called_on_every_hop():
    asked: list[str] = []

    def allow(url):
        asked.append(url)
        return "Refused: no." if url.endswith("/two") else None

    def handler(request):
        return httpx.Response(302, headers={"location": "/two"})

    c, _ = client(handler, {"example.org": [PUBLIC]})
    with pytest.raises(WebError, match="Refused: no."):
        c.read("http://example.org/one", max_chars=1000, allow=allow)
    assert asked == ["http://example.org/one", "http://example.org/two"]


def test_read_stops_at_cap():
    c, _ = client(lambda r: html("a" * 3_000_000, "text/plain"), {"example.org": [PUBLIC]})
    page = c.read("http://example.org/", max_chars=10_000_000, allow=allow_all)
    assert page.cut and len(page.text) <= MAX_BYTES == 2_000_000


def test_read_cuts_at_max_chars():
    c, _ = client(lambda r: html("<p>" + "a" * 50 + "</p>"), {"example.org": [PUBLIC]})
    page = c.read("http://example.org/", max_chars=10, allow=allow_all)
    assert page.cut and page.text == "a" * 10


def test_read_content_type():
    c, _ = client(lambda r: html("x", "image/png"), {"example.org": [PUBLIC]})
    with pytest.raises(WebError, match="not text"):
        c.read("http://example.org/", max_chars=100, allow=allow_all)
    body = "<p>caf\xe9</p>"
    reply = raw(body.encode("iso-8859-1"), {"content-type": "text/html; charset=iso-8859-1"})
    c, _ = client(lambda r: reply, {"example.org": [PUBLIC]})
    assert c.read("http://example.org/", max_chars=100, allow=allow_all).text == "caf\xe9"


def test_read_no_cookies_or_auth():
    c, seen = client(lambda r: html(), {"example.org": [PUBLIC]})
    c.read("http://example.org/", max_chars=100, allow=allow_all)
    headers = seen[0].headers
    assert "cookie" not in headers and "authorization" not in headers
    assert headers["user-agent"].startswith("Vegapunk")


def test_read_unresolvable():
    c, _ = client(lambda r: html(), {})
    with pytest.raises(WebError, match="Couldn't find"):
        c.read("http://nowhere.example/", max_chars=100, allow=allow_all)


def test_page_text():
    body = (
        "<html><head><title> My  Page </title><style>b{}</style><script>x()</script></head><body>"
        "<header>HEAD</header><nav>NAV</nav><aside>SIDE</aside><form>FORM</form>"
        "<h1>Hello</h1><p>one   two</p><pre>a\n  b</pre>"
        '<a href="/rel">r</a><a href="mailto:x@y.z">m</a><a href="https://o.org/x">o</a>'
        "<footer>FOOT</footer></body></html>"
    )
    title, text, links = page_text(body, "https://example.org/dir/page")
    assert title == "My Page"
    for gone in ("HEAD", "NAV", "SIDE", "FORM", "FOOT", "x()", "b{}"):
        assert gone not in text
    assert "one two" in text and "a\n  b" in text and "Hello" in text
    assert links == ["https://example.org/rel", "https://o.org/x"]


@pytest.mark.parametrize(
    "hidden",
    [
        "<div hidden>SECRET</div>",
        '<div HIDDEN="">SECRET</div>',
        '<span aria-hidden="true">SECRET</span>',
        '<span aria-hidden=" TRUE ">SECRET</span>',
        '<p style="display:none">SECRET</p>',
        '<p style="color: red; DISPLAY : None !important">SECRET</p>',
        '<p style="visibility:hidden">SECRET</p>',
        '<p style="Visibility:  Hidden">SECRET</p>',
        "<template><p>SECRET</p></template>",
        "<noscript>SECRET</noscript>",
        "<svg><text>SECRET</text></svg>",
        '<iframe srcdoc="x">SECRET</iframe>',
        "<div hidden><div>SECRET</div><div>SECRET</div></div>",
        "<div hidden><p>SECRET<div hidden>SECRET</div>SECRET</p></div>",
    ],
)
def test_page_text_drops_hidden(hidden):
    title, text, links = page_text(f"<p>before</p>{hidden}<p>after</p>")
    assert "SECRET" not in text
    assert "before" in text and "after" in text


def test_page_text_keeps_shown():
    body = (
        '<p aria-hidden="false">one</p><p style="display:block">two</p>'
        '<img hidden src="x.png"><p>three</p><input type="hidden" value="v"><p>four</p>'
    )
    text = page_text(body)[1]
    assert all(word in text for word in ("one", "two", "three", "four"))


def test_page_text_links_without_fragments_or_self():
    body = (
        '<a href="#a">a</a><a href="#b">b</a><a href="/dir/page#c">c</a>'
        '<a href="https://EXAMPLE.org:443/dir/page">self</a>'
        '<a href="/other#x">x</a><a href="/other#y">y</a><a href="/other">z</a>'
        '<a href="https://o.org/p#top">o</a>'
    )
    links = page_text(body, "https://example.org/dir/page#here")[2]
    assert links == ["https://example.org/other", "https://o.org/p"]


def test_page_text_link_cap_counts_distinct_links():
    toc = "".join(f'<a href="#s{i}">s</a><a href="/p{i % 3}#x{i}">p</a>' for i in range(200))
    real = "".join(f'<a href="/r{i}">r</a>' for i in range(200))
    links = page_text(toc + real, "https://d.org/doc")[2]
    assert links[:3] == ["https://d.org/p0", "https://d.org/p1", "https://d.org/p2"]
    assert len(links) == 100 and links[3] == "https://d.org/r0"


def test_test_ok_and_reasons():
    c, _ = client(lambda r: httpx.Response(200, json={"results": []}))
    assert c.test("http://searx.lan") is None
    c, _ = client(lambda r: httpx.Response(403))
    assert "JSON format" in (c.test("http://searx.lan") or "")

    def boom(request):
        raise httpx.ConnectError("x")

    c, _ = client(boom)
    assert (c.test("http://searx.lan") or "").startswith("Couldn't reach SearXNG")


def stream_of(chunk: bytes, counter: list[int], total: int):
    def chunks():
        sent = 0
        while sent < total:
            counter[0] += len(chunk)
            sent += len(chunk)
            yield chunk

    return chunks()


def test_read_stops_pulling_at_cap():
    pulled = [0]
    reply = httpx.Response(
        200,
        content=stream_of(b"a" * 65536, pulled, 500_000_000),
        headers={"content-type": "text/plain"},
    )
    c, _ = client(lambda r: reply, {"example.org": [PUBLIC]})
    page = c.read("http://example.org/", max_chars=10_000_000, allow=allow_all)
    assert page.cut and pulled[0] <= MAX_BYTES + 2 * 65536


def gzip_bomb(times: int) -> bytes:
    import gzip

    data = b"\0" * 300_000_000
    for _ in range(times):
        data = gzip.compress(data, 9)
    return data


@pytest.mark.parametrize("encoding", ["gzip", "gzip, gzip", "br", "deflate"])
def test_read_compressed_bomb(encoding):
    import tracemalloc

    body = gzip_bomb(1) if encoding == "gzip" else gzip_bomb(2)
    reply = raw(body, {"content-type": "text/plain", "content-encoding": encoding})
    c, seen = client(lambda r: reply, {"example.org": [PUBLIC]})
    tracemalloc.start()
    try:
        if encoding == "gzip":
            page = c.read("http://example.org/", max_chars=10_000_000, allow=allow_all)
            assert page.cut and len(page.text) == MAX_BYTES
        else:
            with pytest.raises(WebError, match="compression"):
                c.read("http://example.org/", max_chars=10_000_000, allow=allow_all)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 20_000_000
    assert seen[0].headers["accept-encoding"] == "gzip, identity"


def test_read_gzip_roundtrip_and_broken():
    import gzip

    good = raw(
        gzip.compress(b"<p>zipped</p>"), {"content-type": "text/html", "content-encoding": "gzip"}
    )
    c, _ = client(lambda r: good, {"example.org": [PUBLIC]})
    assert c.read("http://example.org/", max_chars=100, allow=allow_all).text == "zipped"
    bad = raw(b"not gzip", {"content-type": "text/html", "content-encoding": "gzip"})
    c, _ = client(lambda r: bad, {"example.org": [PUBLIC]})
    with pytest.raises(WebError, match="compression"):
        c.read("http://example.org/", max_chars=100, allow=allow_all)


def test_read_slow_resolver_hits_overall_limit(monkeypatch):
    import time

    from vegapunk.web import client as module

    monkeypatch.setattr(module, "READ_TIMEOUT", 0.1)
    c = WebClient(lambda h, p: time.sleep(1) or [PUBLIC], httpx.MockTransport(lambda r: html()))
    start = time.monotonic()
    with pytest.raises(WebError, match="took longer"):
        c.read("http://example.org/", max_chars=100, allow=allow_all)
    assert time.monotonic() - start < 0.8


def test_read_deadline_spans_chunks(monkeypatch):
    from types import SimpleNamespace

    from vegapunk.web import client as module

    now = [0.0]
    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: now[0]))

    def chunks():
        while True:
            now[0] += 6
            yield b"a" * 10

    reply = httpx.Response(200, content=chunks(), headers={"content-type": "text/plain"})
    c, _ = client(lambda r: reply, {"example.org": [PUBLIC]})
    with pytest.raises(WebError, match="took longer"):
        c.read("http://example.org/", max_chars=100, allow=allow_all)


@pytest.mark.parametrize(
    "kind",
    ["text/event-stream", "application/xml", "text/css", "application/xhtml+xml", None],
)
def test_read_refuses_other_types(kind):
    headers = {"content-type": kind} if kind else {}
    c, _ = client(
        lambda r: httpx.Response(200, content=b"x", headers=headers), {"example.org": [PUBLIC]}
    )
    with pytest.raises(WebError, match="not text"):
        c.read("http://example.org/", max_chars=100, allow=allow_all)


@pytest.mark.parametrize("kind", ["text/markdown", "application/json; charset=utf-8", "text/plain"])
def test_read_allows_listed_types(kind):
    c, _ = client(
        lambda r: raw(b"ok", {"content-type": kind}),
        {"example.org": [PUBLIC]},
    )
    assert c.read("http://example.org/", max_chars=100, allow=allow_all).text == "ok"


def test_read_odd_charset_falls_back():
    for charset in ("idna", "rot13", "nonsense"):
        headers = {"content-type": f"text/plain; charset={charset}"}
        c, _ = client(lambda r, h=headers: raw(b"plain", h), {"example.org": [PUBLIC]})
        assert c.read("http://example.org/", max_chars=100, allow=allow_all).text == "plain"


def test_read_idna_host():
    c, seen = client(lambda r: html(), {"xn--exmple-cua.org": [PUBLIC]})
    c.read("https://exämple.org/", max_chars=100, allow=allow_all)
    assert seen[0].headers["host"] == "xn--exmple-cua.org"
    assert seen[0].extensions["sni_hostname"] == "xn--exmple-cua.org"


def test_read_bad_host_is_web_error():
    c, _ = client(lambda r: html(), {})
    with pytest.raises(WebError):
        c.read("http://" + "a" * 70 + ".org/", max_chars=100, allow=allow_all)


def test_invalid_url_is_web_error():
    c, _ = client(lambda r: html())
    for bad in ("http://x:abc", "http://x\x00y", "http://a b\n"):
        with pytest.raises(WebError, match="Couldn't reach SearXNG"):
            c.search(bad, "q")


def test_read_cut_at_deadline_when_headers_trickle(monkeypatch):
    import socket
    import threading
    import time

    from vegapunk.web import client as module

    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    stop = threading.Event()

    def trickle():
        conn, _ = server.accept()
        conn.recv(4096)
        conn.sendall(b"HTTP/1.1 200 OK\r\n")
        while not stop.is_set():
            try:
                conn.sendall(b"X")
            except OSError:
                break
            time.sleep(0.1)
        conn.close()

    thread = threading.Thread(target=trickle, daemon=True)
    thread.start()
    monkeypatch.setattr(module, "READ_TIMEOUT", 1.0)
    monkeypatch.setattr(module, "is_public", lambda ip: True)
    monkeypatch.setattr(module, "check_link", lambda *a, **k: None)
    c = WebClient(lambda host, p: ["127.0.0.1"])
    start = time.monotonic()
    try:
        with pytest.raises(WebError, match="took longer"):
            c.read(f"http://loopback.test:{port}/", max_chars=100, allow=allow_all)
        assert time.monotonic() - start < 1.5
    finally:
        stop.set()
        server.close()
