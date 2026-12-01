"""The setup token: what stops a stranger from creating the admin account.

Until the admin account exists, anyone who can reach Vegapunk could create it. So on a start
with no account, a random token is printed to the server's own output (`docker logs vegapunk`),
which only someone with access to the host can read, and creating the account needs it. It is
kept in memory only: a restart prints a new one, and it is dropped once the account exists.
"""

import hmac
import secrets
import sys
from typing import TextIO


def new_token() -> str:
    return secrets.token_urlsafe(18)


def matches(expected: str, given: str | None) -> bool:
    return given is not None and hmac.compare_digest(expected.encode(), given.strip().encode())


def announce(token: str, out: TextIO | None = None) -> None:
    """Print the token where the administrator, and nobody on the network, can read it."""
    print(
        "\nVegapunk has no admin account yet.\n"
        f"Setup token: {token}\n"
        "Enter it on the setup page to create the account. A restart prints a new one.\n",
        file=out or sys.stderr,
        flush=True,
    )
