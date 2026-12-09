"""Settings > Access: the access tokens external agents use to read Vegapunk over MCP.

Making and revoking a token are actions, not settings: each is its own request, behind the
signed-in admin and the app header like every write. The token is returned once, by the
request that made it.
"""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, StrictStr, field_validator

from vegapunk.access import tokens
from vegapunk.api.security import AppHeader
from vegapunk.auth.admin import Admin
from vegapunk.auth.routes import Db, require_admin

router = APIRouter(prefix="/api/access")
Admin_ = Annotated[Admin, Depends(require_admin)]

NO_SUCH = "No such token."
MAX_ID = 2**63 - 1
TOO_MANY = f"You have {tokens.MAX_TOKENS} working tokens, the most there can be. Revoke one first."


class TokenIn(BaseModel):
    name: StrictStr
    expires: StrictStr

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        return tokens.clean_name(value)  # a ValueError becomes a 422

    @field_validator("expires")
    @classmethod
    def _expires(cls, value: str) -> str:
        if value not in tokens.EXPIRIES:
            raise ValueError("Choose 30 days, 90 days or no expiry.")
        return value


def _state(conn) -> dict:
    now = datetime.now(UTC)
    return {
        "tokens": tokens.list_tokens(conn, now),
        "uses": tokens.recent_uses(conn),
        "max_tokens": tokens.MAX_TOKENS,
    }


@router.get("")
def get_access(conn: Db, _: Admin_) -> dict:
    """The tokens (never their hashes) and the last few tool calls made with them."""
    return _state(conn)


@router.post("/tokens", status_code=201, dependencies=[AppHeader])
def create_token(body: TokenIn, conn: Db, _: Admin_) -> dict:
    """Make a read-only token. The answer is the only time the token is shown."""
    try:
        token, token_id = tokens.create(conn, body.name, body.expires, datetime.now(UTC))
    except tokens.TooMany:
        raise HTTPException(409, TOO_MANY) from None
    return {"token": token, "id": token_id, **_state(conn)}


@router.post("/tokens/{token_id}/revoke", status_code=204, dependencies=[AppHeader])
def revoke_token(token_id: str, conn: Db, _: Admin_) -> Response:
    raw = token_id
    if len(raw) > 19 or not raw.isascii() or not raw.isdigit() or not 0 < int(raw) <= MAX_ID:
        raise HTTPException(404, NO_SUCH)
    if not tokens.revoke(conn, int(token_id), datetime.now(UTC)):
        raise HTTPException(404, NO_SUCH)
    return Response(status_code=204)
