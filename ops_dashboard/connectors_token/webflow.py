"""Webflow (API v2 token) — read-only: the sites the account can reach and
their CMS collections land in the vault as clean, searchable documents.

The credential is a **Webflow API v2 token**: a token that belongs to one
account and to the scopes that account granted. It lives only in the OS
keychain (``connector_tokens``): it is never written to the database, never
logged, never put in a URL and never pasted into a document.

The token travels in one header, ``Authorization: Bearer <token>``, and
nowhere else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the sites the token can reach (name, id, short name, when it was
created, updated and last published) and the CMS collections of the first
few of them (name, id, slug, type and dates), all as clean documents.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.webflow.com"
SITES_LIMIT = 25               # how many sites are read
COLLECTIONS_LIMIT = 25         # how many collections of a site are read
TOP_SITES_LIMIT = 5            # how many sites the collections are read of

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("webflow: the API token was rejected (401). Paste a valid Webflow "
          "API v2 token (Webflow → Settings → API keys) and make sure it is "
          "not revoked."),
    403: ("webflow: the token was accepted but may not read this (403). "
          "Check that the token belongs to this account and that it has not "
          "been revoked."),
}

# A site id goes into the path of the collections. Only the shape Webflow
# gives it is accepted: nothing else goes into a URL.
SITE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Webflow resource and map its failures to the kit's errors.

    Webflow answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found", "webflow: HTTP 404", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "webflow: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"webflow: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"webflow: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "webflow: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Webflow sends ISO timestamps (``2024-05-02T09:00:00.000Z``)."""
    if value is None or isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    s = str(value).strip()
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


def _page(answer: Any, what: str) -> tuple[list[dict], bool]:
    """The rows of a Webflow list, and whether there was more behind them.

    Webflow answers with the rows under ``sites`` or ``collections`` and a
    ``pagination`` block that says how many there are in all: a total
    bigger than what was read means there is another page behind, so
    nothing is pruned as if the set were complete.
    """
    items = answer.get(what) if isinstance(answer, dict) else None
    if not isinstance(items, list):
        raise base.TokenError("bad_response", f"webflow: the answer has no {what}", 502)
    rows = [row for row in items if isinstance(row, dict)]
    pagination = answer.get("pagination") if isinstance(answer, dict) else None
    pagination = pagination if isinstance(pagination, dict) else {}
    total = pagination.get("total")
    more = isinstance(total, int) and total > len(rows)
    return rows, more


def _sites(c: base.TokenClient) -> tuple[list[dict], bool]:
    """The sites the token can reach, and whether there were more than we read."""
    rows, more = _page(_get(c, "/v2/sites"), "sites")
    return rows[:SITES_LIMIT], more or len(rows) >= SITES_LIMIT


def _collections(c: base.TokenClient, site_id: str) -> tuple[list[dict], bool]:
    """The CMS collections of a site, and whether there were more than we read.

    A site without a CMS answers 404: that is not a failure of the token,
    so it simply means there is nothing to read there.
    """
    try:
        answer = _get(c, f"/v2/sites/{site_id}/collections")
    except base.TokenError as e:
        if e.code == "not_found":
            return [], False
        raise
    rows, more = _page(answer, "collections")
    return rows[:COLLECTIONS_LIMIT], more or len(rows) >= COLLECTIONS_LIMIT


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the sites answer."""
    sites, _more = _sites(c)
    names = [_text(s.get("name")) for s in sites]
    names = [n for n in names if n]
    if not names:
        return "Webflow"
    if len(names) == 1:
        return f"Webflow ({names[0]})"
    return f"Webflow ({len(names)} sites)"


def _site_id(site: dict) -> str:
    """The id of a site: only the shape Webflow gives it is accepted."""
    site_id = _text(site.get("id"))
    return site_id if SITE_ID_RE.fullmatch(site_id) else ""


def _site_item(site: dict) -> base.Item | None:
    """One site, as a vault document."""
    site_id = _site_id(site)
    name = _text(site.get("name"))
    if not site_id and not name:
        return None
    title = name or site_id
    short = _text(site.get("shortName"))
    created = _text(site.get("createdOn"))
    updated = _text(site.get("lastUpdatedOn"))
    published = _text(site.get("lastPublished"))

    lines = [f"Webflow site: {title}"]
    if name:
        lines.append(f"site: {name}")
    if site_id:
        lines.append(f"site id: {site_id}")
    if short:
        lines.append(f"short name: {short}")
    if created:
        lines.append(f"created: {_moment(created)}")
    if updated:
        lines.append(f"last updated: {_moment(updated)}")
    if published:
        lines.append(f"last published: {_moment(published)}")

    return base.Item(kind="site", key=site_id or _slug(title), title=title,
                     content="\n".join(lines), updated=_ts(updated or created),
                     tags=("webflow", "site"))


def _collection_item(site: dict, collection: dict) -> base.Item | None:
    """One CMS collection of a site, as a vault document."""
    site_id = _site_id(site)
    site_name = _text(site.get("name")) or site_id
    collection_id = _text(collection.get("id"))
    name = _text(collection.get("name"))
    if not name and not collection_id:
        return None
    title = name or collection_id
    slug = _text(collection.get("slug"))
    kind = _text(collection.get("type"))
    created = _text(collection.get("createdOn"))
    updated = _text(collection.get("lastUpdatedOn"))

    lines = [f"Webflow collection: {title} ({site_name})",
             f"site: {site_name}" + (f" ({site_id})" if site_id else "")]
    if name:
        lines.append(f"collection: {name}")
    if collection_id:
        lines.append(f"collection id: {collection_id}")
    if slug:
        lines.append(f"slug: {slug}")
    if kind:
        lines.append(f"type: {kind}")
    if created:
        lines.append(f"created: {_moment(created)}")
    if updated:
        lines.append(f"last updated: {_moment(updated)}")

    tags: tuple[str, ...] = ("webflow", "collection")
    if site_name:
        tags = tags + (_slug(site_name),)
    return base.Item(kind="collection",
                     key=f"{site_id}:{collection_id}" if site_id else collection_id,
                     title=title, content="\n".join(lines),
                     updated=_ts(updated or created), tags=tags)


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the sites and their CMS collections, as vault documents."""
    sites, more_sites = _sites(c)
    sites = sites[:SITES_LIMIT]
    for site in sites:
        item = _site_item(site)
        if item is not None:
            yield item

    partial = more_sites
    for site in sites[:TOP_SITES_LIMIT]:
        site_id = _site_id(site)
        if not site_id:
            continue
        collections, more = _collections(c, site_id)
        for collection in collections[:COLLECTIONS_LIMIT]:
            item = _collection_item(site, collection)
            if item is not None:
                yield item
        if more:
            partial = True
    if len(sites) > TOP_SITES_LIMIT:
        # There are more sites than the collections we read of: say so, so
        # nothing is pruned as if the set were complete.
        partial = True
    if partial:
        # There may be more behind the page we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="webflow", name="Webflow", auth="token", allowed_hosts=("api.webflow.com",),
        description="Web design: your sites and the CMS collections behind them",
        description_es="Diseño web: tus sitios y las colecciones de CMS que hay detrás",
        category="work", brand="#4353ff",
        docs_url="https://developers.webflow.com/data/reference/rest-introduction",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import sites and collections into the vault",
                                        base.sync_action("webflow"),
                                        input_schema={"type": "object", "properties": {}, "required": []}),
        }),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: never in a URL, never in the body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de API de Webflow (Webflow → Ajustes → Claves de API). Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Webflow.",
    token_help_en="Paste your Webflow API token (Webflow → Settings → API keys). It is stored only in the system keychain. Read-only: nothing is ever written to Webflow.",
))
