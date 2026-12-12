from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, StrictBool

from vegapunk.auth.admin import Admin
from vegapunk.auth.routes import Db, require_admin
from vegapunk.web.links import clean_site
from vegapunk.web.store import MAX_SITES, WebSettings, save_web, web_payload

router = APIRouter(prefix="/api/settings/web")
Admin_ = Annotated[Admin, Depends(require_admin)]

NEEDS_ADDRESS = "Enter the SearXNG address to turn web search on."
BAD_ADDRESS = "The SearXNG address must start with http:// or https:// and name a host."
MAX_URL = 2000


class WebIn(BaseModel):
    enabled: StrictBool
    searxng_url: str | None = None
    trusted_sites: list[str] = []


class TestIn(BaseModel):
    searxng_url: str


def clean_url(text: str | None) -> str | None:
    """The address as a plain http(s) URL, None for empty, or ValueError. A private address
    is fine: SearXNG usually runs on the same network."""
    url = (text or "").strip()
    if not url:
        return None
    try:
        parts = urlsplit(url)
        host, _ = parts.hostname, parts.port
    except ValueError:
        raise ValueError(BAD_ADDRESS) from None
    if (
        len(url) > MAX_URL
        or not url.isprintable()
        or " " in url
        or parts.scheme not in ("http", "https")
        or not host
        or parts.username is not None
        or parts.password is not None
        or "@" in parts.netloc
        or "#" in url
    ):
        raise ValueError(BAD_ADDRESS)
    return url


def clean_sites(items: list[str]) -> tuple[str, ...]:
    sites: list[str] = []
    for item in items:
        try:
            sites.append(clean_site(item))
        except ValueError:
            raise ValueError(
                f"{item.strip()[:100]!r} is not a plain domain such as docs.example.org."
            ) from None
    unique = tuple(dict.fromkeys(sites))
    if len(unique) > MAX_SITES:
        raise ValueError(f"At most {MAX_SITES} trusted sites.")
    return unique


@router.get("")
def get_web(conn: Db, _: Admin_) -> dict:
    return web_payload(conn)


@router.put("")
def put_web(body: WebIn, conn: Db, _: Admin_) -> dict:
    try:
        url = clean_url(body.searxng_url)
        sites = clean_sites(body.trusted_sites)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    if body.enabled and url is None:
        raise HTTPException(422, NEEDS_ADDRESS)
    save_web(conn, WebSettings(body.enabled, url, sites))
    return web_payload(conn)


@router.post("/test")
def test_web(body: TestIn, request: Request, _: Admin_) -> dict:
    try:
        url = clean_url(body.searxng_url)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    if url is None:
        raise HTTPException(422, "Enter the SearXNG address to test.")
    reason = request.app.state.make_web().test(url)
    if reason is None:
        return {"ok": True, "message": "SearXNG answered with JSON results."}
    return {"ok": False, "message": reason}
