"""The trust of the local API: the cookies, the tokens and the loopback rule.

Why: the server (``ops_dashboard/server.py``) decides who is talking to it
and whether the request may change anything: the session cookie, the bearer
token of a paired device, the CSRF token of the double-submit pattern, and
the loopback address that stands for "the owner at the machine". Those are
rules of trust, not plumbing, and rules that live in the middle of a long
request router are rules nobody reads twice, so they live here, alone, and
the server calls them.

The module is pure: it imports nothing from the package, so it can be
imported from anywhere (the server, the routes, the tests) without a cycle.

What it holds:

* :data:`LOOPBACK_ADDRESSES`, :func:`peer_address`, :func:`peer_is_loopback`
  and :func:`is_local_request` — the addresses of the machine itself, and the
  rule that a relayed request is never local.
* :func:`cookie_value`, :func:`session_token` and :func:`bearer_token` — the
  credentials a request carries.
* :data:`CSRF_TOKENS`, :func:`issue_csrf_token`, :func:`forget_csrf_token`
  and :func:`csrf_valid` — the CSRF token of the double-submit cookie
  pattern.
* :data:`SESSION_COOKIE`, :data:`CSRF_COOKIE` and :data:`CSRF_HEADER` — the
  names of the cookies and of the header of the pattern.
"""
from __future__ import annotations

import secrets
from collections.abc import MutableMapping
from typing import Any

__all__ = [
    "CSRF_COOKIE",
    "CSRF_HEADER",
    "CSRF_TOKENS",
    "LOOPBACK_ADDRESSES",
    "SAFE_METHODS",
    "SESSION_COOKIE",
    "bearer_token",
    "cookie_value",
    "csrf_valid",
    "forget_csrf_token",
    "is_local_request",
    "issue_csrf_token",
    "peer_address",
    "peer_is_loopback",
    "session_token",
]

# The cookie of the session (HttpOnly: the browser sends it, the pages of
# the dashboard never read it).
SESSION_COOKIE = "ops_session"

# The cookie of the CSRF token (NOT HttpOnly: the pages read it and send it
# back in the header below).
CSRF_COOKIE = "ops_csrf"

# The header that carries the CSRF token back to the server.
CSRF_HEADER = "X-CSRF-Token"

# The addresses that mean "this machine". "localhost" is not an address of a
# socket, but a client may name it instead of the number.
LOOPBACK_ADDRESSES = frozenset((
    "127.0.0.1",
    "::1",
    "::ffff:127.0.0.1",
    "localhost",
))

# The methods that change nothing: they need no CSRF token.
SAFE_METHODS = frozenset(("GET", "HEAD", "OPTIONS"))

# The CSRF tokens of the sessions that are open: session token -> the token
# bound to it. The store lives in memory: a restart of the server asks the
# browser for a new token, and the sessions themselves live in the database.
CSRF_TOKENS: dict[str, str] = {}


def peer_address(client_address: Any) -> str:
    """The address of the peer of a request, as a string ("" when there is none)."""
    if not client_address:
        return ""
    try:
        address = client_address[0]
    except (IndexError, KeyError, TypeError):
        return ""
    return address if isinstance(address, str) else ""


def peer_is_loopback(client_address: Any) -> bool:
    """True when the peer of the request is this machine (the socket only).

    This looks at the socket address and at nothing else: a header cannot
    answer the question, because anybody on the network can send any header
    it likes. "May this request create an account?" is about the peer.
    """
    return peer_address(client_address) in LOOPBACK_ADDRESSES


def is_local_request(
    client_address: Any,
    *,
    forwarded_for: str = "",
    relay: str = "",
) -> bool:
    """True when the request comes from the machine itself.

    A request that carries the header of a relay (``X-Forwarded-For`` or
    ``X-Relay``) is somebody else's request forwarded: it is never local,
    even when the socket says loopback, because the relay forwards the
    request of a phone or of a browser somewhere else.
    """
    if forwarded_for or relay:
        return False
    return peer_is_loopback(client_address)


def cookie_value(cookie_header: str, name: str, default: str = "") -> str:
    """The value of one cookie of the header of the request.

    The default is returned when the cookie is not there; a cookie that is
    there but empty gives an empty value (not the default).
    """
    for part in (cookie_header or "").split(";"):
        part = part.strip()
        if part.startswith(name + "="):
            return part[len(name) + 1:]
    return default


def session_token(cookie_header: str) -> str | None:
    """The session token of the cookies of the request (None when there is none)."""
    for part in (cookie_header or "").split(";"):
        part = part.strip()
        if part.startswith(SESSION_COOKIE + "="):
            return part[len(SESSION_COOKIE) + 1:]
    return None


def bearer_token(authorization: str) -> str | None:
    """The token of an ``Authorization: Bearer`` header (None when there is none)."""
    auth = authorization or ""
    if auth.startswith("Bearer "):
        return auth[len("Bearer "):].strip() or None
    return None


def issue_csrf_token(session: str, tokens: MutableMapping[str, str] | None = None) -> str:
    """The CSRF token of a session, bound to it in the store."""
    store = CSRF_TOKENS if tokens is None else tokens
    token = secrets.token_urlsafe(24)
    store[session] = token
    return token


def forget_csrf_token(session: str, tokens: MutableMapping[str, str] | None = None) -> None:
    """Drop the CSRF token bound to a session (the session is over)."""
    store = CSRF_TOKENS if tokens is None else tokens
    store.pop(session, None)


def csrf_valid(
    method: str,
    *,
    cookie_header: str = "",
    csrf_header: str = "",
    authorization: str = "",
    tokens: MutableMapping[str, str] | None = None,
) -> bool:
    """True when the request carries a CSRF token that may be trusted.

    The double-submit cookie pattern: the client must send the same token
    twice — as the cookie ``ops_csrf`` (set by us, readable by the pages)
    and as the header ``X-CSRF-Token``. If they match AND the token is bound
    to the session of the request, the request is allowed. A page on another
    origin cannot read our cookie, so it cannot forge the pair.

    No token is asked of the methods that change nothing (GET, HEAD,
    OPTIONS), nor of the requests that carry a bearer token (the API
    clients: they have no cookie to forge).
    """
    if method in SAFE_METHODS:
        return True
    if (authorization or "").startswith("Bearer "):
        return True
    cookie_token = cookie_value(cookie_header, CSRF_COOKIE, "")
    if not cookie_token or not csrf_header:
        return False
    if cookie_token != csrf_header:
        return False
    # The token must also be the one bound to the session of the request.
    session = session_token(cookie_header)
    if session:
        store = CSRF_TOKENS if tokens is None else tokens
        if store.get(session) != cookie_token:
            return False
    return True
