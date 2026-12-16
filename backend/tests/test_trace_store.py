"""Trace export settings: the row, the checks, the destination and the payloads."""

import base64
import dataclasses

import pytest
from cryptography.fernet import Fernet

from tests.helpers import now
from vegapunk.timefmt import z
from vegapunk.trace.store import (
    TraceSettings,
    clean_header_name,
    clean_header_value,
    clean_key,
    clean_url,
    last_pass,
    load_trace,
    load_tracing,
    record_pass,
    save_trace,
    scrub,
    trace_payload,
    trace_summary,
)

KEY = Fernet.generate_key()
SECRET = "sk-lf-0123456789abcdef"
HEADER = "Bearer tok-abcdefghijklmnop"


def bound(s: TraceSettings) -> TraceSettings:
    """`s` with its secrets saved for the addresses it names, as the API saves them."""
    return dataclasses.replace(s, secret_for=s.langfuse_endpoint(), headers_for=s.otlp_url)


def langfuse(**over) -> TraceSettings:
    base = dict(enabled=True, public_key="pk-lf-1234", secret_key=SECRET)
    return bound(TraceSettings(**(base | over)))


def test_defaults(conn):
    s = load_trace(conn, KEY)
    assert s == TraceSettings()
    assert s.enabled is False and s.capture_content is True and s.interval_minutes == 5
    assert load_tracing(conn) is None
    assert last_pass(conn) is None


def test_secrets_are_encrypted_at_rest(conn):
    s = TraceSettings(
        destination="otlp",
        otlp_url="https://otel.example.org/v1/traces",
        otlp_headers=(("Authorization", HEADER),),
        secret_key=SECRET,
    )
    save_trace(conn, KEY, s)
    row = dict(conn.execute("SELECT * FROM trace_settings").fetchone())
    assert SECRET not in str(row) and HEADER not in str(row)
    assert load_trace(conn, KEY) == s


def test_unreadable_secrets_read_as_unset(conn):
    save_trace(conn, KEY, langfuse(otlp_headers=(("X-Key", "value-1"),)))
    s = load_trace(conn, Fernet.generate_key())
    assert s.secret_key is None and s.otlp_headers == () and s.target() is None


@pytest.mark.parametrize(
    ("region", "url", "endpoint"),
    [
        ("eu", None, "https://cloud.langfuse.com/api/public/otel/v1/traces"),
        ("us", None, "https://us.cloud.langfuse.com/api/public/otel/v1/traces"),
        ("self", "http://langfuse:3000/", "http://langfuse:3000/api/public/otel/v1/traces"),
    ],
)
def test_langfuse_destination(region, url, endpoint):
    target = langfuse(langfuse_region=region, langfuse_url=url).target()
    assert target is not None and target.endpoint == endpoint
    expected = base64.b64encode(f"pk-lf-1234:{SECRET}".encode()).decode()
    assert target.headers == {"Authorization": f"Basic {expected}"}
    assert target.name.startswith("vp-") and len(target.name) == 19


def test_langfuse_needs_both_keys_and_a_self_hosted_address():
    assert langfuse(secret_key=None).target() is None
    assert langfuse(public_key=None).target() is None
    assert langfuse(langfuse_region="self").target() is None


def test_otlp_destination_and_cursor_name():
    a = TraceSettings(destination="otlp", otlp_url="https://a.example/v1/traces")
    b = TraceSettings(destination="otlp", otlp_url="https://b.example/v1/traces")
    assert a.target().headers == {} and a.target().name != b.target().name
    assert TraceSettings(destination="otlp").target() is None


def test_tracing_follows_the_switch_and_content(conn):
    save_trace(conn, KEY, langfuse())
    tracing = load_tracing(conn)
    assert tracing is not None and tracing.capture_content and tracing.service_name == "vegapunk"
    save_trace(conn, KEY, langfuse(capture_content=False))
    assert load_tracing(conn).capture_content is False
    save_trace(conn, KEY, langfuse(enabled=False))
    assert load_tracing(conn) is None


@pytest.mark.parametrize(
    "url",
    [
        "ftp://x.example",
        "x.example/v1/traces",
        "http://",
        "https://user:pw@x.example",
        "https://user@x.example",
        "https://x.example/v1/traces?key=1",
        "https://x.example/v1/traces#a",
        "https://x.example/a b",
        "https://x.example/\x00",
        "https://x.example/" + "a" * 2000,
        "http://x.example:99999",
    ],
)
def test_bad_urls(url):
    with pytest.raises(ValueError):
        clean_url(url, "The traces URL")


def test_good_urls():
    assert (
        clean_url(" http://192.168.1.5:4318/v1/traces ", "x") == "http://192.168.1.5:4318/v1/traces"
    )
    assert clean_url("", "x") is None and clean_url(None, "x") is None


@pytest.mark.parametrize("name", ["", "Bad Name", "x" * 65, "X_Key", "Content-Type", "host"])
def test_bad_header_names(name):
    with pytest.raises(ValueError):
        clean_header_name(name)


@pytest.mark.parametrize("value", ["", "a\nb", "x" * 4097])
def test_bad_header_values(value):
    with pytest.raises(ValueError):
        clean_header_value(value)


def test_keys():
    assert clean_key(" pk-lf-1 ", "public key") == "pk-lf-1"
    assert clean_key("", "public key") is None
    for bad in ("a\nb", "x" * 201):
        with pytest.raises(ValueError):
            clean_key(bad, "secret key")


def test_payload_gives_hints_never_secrets(conn):
    save_trace(
        conn,
        KEY,
        langfuse(otlp_url="https://o.example/v1/traces", otlp_headers=(("Authorization", HEADER),)),
    )
    got = trace_payload(conn, KEY)
    text = str(got)
    assert SECRET not in text and HEADER not in text and "tok-abcdefghijklmnop" not in text
    assert got["secret_set"] is True and got["secret_hint"] == "sk-…cdef"
    assert got["otlp_headers"] == [{"name": "Authorization", "hint": "Bea…mnop"}]
    assert got["configured"] is True and got["public_key"] == "pk-lf-1234"


def test_summary_names_the_host_only(conn):
    save_trace(conn, KEY, langfuse())
    got = trace_summary(conn, KEY)
    assert got == {
        "enabled": True,
        "destination": "langfuse",
        "host": "cloud.langfuse.com",
        "content": True,
        "interval_minutes": 5,
        "last_pass": None,
    }


def test_record_pass(conn):
    at = now()
    record_pass(conn, at, sent=12, dropped=1, caught_up=True, error=None)
    assert last_pass(conn) == {
        "at": z(at),
        "sent": 12,
        "dropped": 1,
        "caught_up": True,
        "error": None,
    }


def test_scrub_removes_every_secret():
    s = langfuse()
    auth = s.target().headers["Authorization"]
    text = f"HTTP 401: bad {SECRET} and {auth}\nnext line"
    out = scrub(text, s.secrets())
    assert SECRET not in out and auth.split(" ")[1] not in out and "\n" not in out
    assert len(scrub("x" * 1000, ())) == 300
