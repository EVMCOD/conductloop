"""Dub (API key) - read-only: the domains of the account and the links that
were shortened on them land in the vault as clean, searchable documents.

The credential is a **Dub API key** (Dub -> Settings -> API keys). It lives
only in the OS keychain (``connector_tokens``): it is never written to the
database, never logged, never put in a URL and never pasted into a document.

The token travels in one header, ``Authorization: Bearer <token>``, and
nowhere else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the domains (``GET /domains``) and the recent links (``GET /links``).
"""
from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.dub.co"
DOMAINS_PATH = "/domains"
LINKS_PATH = "/links"
DOMAINS_LIMIT = 25                # how many domains are read
LINKS_LIMIT = 50                  # how many recent links are read
NO_ARGUMENTS = dict(type="object", properties=dict(), required=[])

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_401 = ("dub: the API key was rejected (401). Paste a valid Dub API key "
            "(Dub -> Settings -> API keys) and make sure it has not been "
            "revoked.")
AUTH_403 = ("dub: the key was accepted but may not read this (403). Check "
            "that the key belongs to this account and that it has not been "
            "revoked.")
AUTH_HELP = {401: AUTH_401, 403: AUTH_403}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Dub resource and map its failures to the kit's errors.

    Dub answers with a JSON body and a status code; the kit speaks in error
    codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found", "dub: the resource does not exist (404)", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "dub: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"dub: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"dub: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "dub: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _ts(value: Any) -> int:
    """Dub sends ISO timestamps (``2024-01-20T10:00:00Z``)."""
    if value is None or isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    s = _text(value)
    if not s:
        return 0
    try:
        return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return 0


def _moment(value: Any) -> str:
    """A timestamp, as a readable moment in UTC."""
    ts = _ts(value)
    if not ts:
        return ""
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d %H:%M UTC")


def _rows(answer: Any, what: str) -> list[dict]:
    """The rows of a Dub list, whatever shape the answer comes in.

    Dub answers with a plain list; the rows under ``data`` or ``links`` are
    read too, so a change of shape upstream does not break the sync.
    """
    rows: Any = answer
    if isinstance(answer, dict):
        for key in ("data", what, "links", "domains"):
            inner = answer.get(key)
            if isinstance(inner, list):
                rows = inner
                break
    if not isinstance(rows, list):
        raise base.TokenError("bad_response", f"dub: the answer has no {what}", 502)
    return [row for row in rows if isinstance(row, dict)]


def whoami(c: base.TokenClient) -> str:
    """The connection test: the key is accepted and the domains answer."""
    rows = _rows(_get(c, DOMAINS_PATH), "domains")
    for row in rows:
        slug = _text(row.get("slug"))
        if slug:
            return f"Dub ({slug})"
    return "Dub"


def _domain_item(row: dict) -> base.Item | None:
    """One domain, as a vault document."""
    did = _text(row.get("id"))
    slug = _text(row.get("slug"))
    if not did and not slug:
        return None
    lines = [f"Dub domain {slug or did}"]
    for label, value in (("id", did),
                         ("slug", slug),
                         ("type", _text(row.get("type"))),
                         ("project", _text(row.get("projectId") or row.get("project_id"))),
                         ("verified", "yes" if row.get("verified") else ""),
                         ("created at", _moment(row.get("createdAt") or row.get("created_at")))):
        if value:
            lines.append(f"{label}: {value}")
    return base.Item(kind="domain", key=did or slug, title=slug or f"Domain {did}",
                     content="\n".join(lines),
                     updated=_ts(row.get("createdAt") or row.get("created_at")),
                     tags=("dub", "domain"))


def _link_item(row: dict) -> base.Item | None:
    """One short link, as a vault document."""
    lid = _text(row.get("id"))
    key = _text(row.get("key"))
    url = _text(row.get("url"))
    domain = _text(row.get("domain"))
    if not lid and not key and not url:
        return None
    title = _text(row.get("title")) or key or url
    lines = [f"Dub link {title}"]
    for label, value in (("id", lid),
                         ("key", key),
                         ("url", url),
                         ("domain", domain),
                         ("title", _text(row.get("title"))),
                         ("clicks", _text(row.get("clicks"))),
                         ("created at", _moment(row.get("createdAt") or row.get("created_at"))),
                         ("updated at", _moment(row.get("updatedAt") or row.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    return base.Item(kind="link", key=lid or key or url, title=title,
                     content="\n".join(lines),
                     updated=_ts(row.get("updatedAt") or row.get("updated_at")),
                     tags=("dub", "link"))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the domains and the recent links, as vault documents."""
    rows = _rows(_get(c, DOMAINS_PATH), "domains")
    for row in rows[:DOMAINS_LIMIT]:
        item = _domain_item(row)
        if item is not None:
            yield item
    if len(rows) >= DOMAINS_LIMIT:
        # There may be more behind the page we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL

    rows = _rows(_get(c, LINKS_PATH), "links")
    for row in rows[:LINKS_LIMIT]:
        item = _link_item(row)
        if item is not None:
            yield item
    if len(rows) >= LINKS_LIMIT:
        yield base.PARTIAL


# The only action of this connector, and it only reads.
ACTIONS = dict(
    sync=registry.ActionSpec("sync", "read",
                             "Import the domains and the recent links into the vault",
                             base.sync_action("dub"),
                             input_schema=NO_ARGUMENTS),
)


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="dub", name="Dub", auth="token",
        allowed_hosts=("api.dub.co",),
        description="Your Dub domains and the links you shortened on them",
        description_es="Tus dominios de Dub y los enlaces que acortaste en ellos",
        category="web", brand="#18181B",
        docs_url="https://dub.co/docs/api/introduction",
        actions=ACTIONS),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: never in a URL, never in a body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu clave de API de Dub (Dub -> Ajustes -> Claves de API). Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Dub.",
    token_help_en="Paste your Dub API key (Dub -> Settings -> API keys). It is stored only in the system keychain. Read-only: nothing is ever written to Dub.",
))
