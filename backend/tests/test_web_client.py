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


def html(body: str = "<p>hi</p>", kind: str = "text/html") -> httpx.Response:
    return httpx.Response(200, content=body.encode(), headers={"content-type": kind})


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
    reply = httpx.Response(
        200,
        content=body.encode("iso-8859-1"),
        headers={"content-type": "text/html; charset=iso-8859-1"},
    )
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


def test_test_ok_and_reasons():
    c, _ = client(lambda r: httpx.Response(200, json={"results": []}))
    assert c.test("http://searx.lan") is None
    c, _ = client(lambda r: httpx.Response(403))
    assert "JSON format" in (c.test("http://searx.lan") or "")

    def boom(request):
        raise httpx.ConnectError("x")

    c, _ = client(boom)
    assert (c.test("http://searx.lan") or "").startswith("Couldn't reach SearXNG")
