"""Coda (API token) — read-only: the docs the account can reach and the pages
of the first few of them land in the vault as clean, searchable documents.

The credential is a **Coda API token**: a token that belongs to one account
and to the scopes that account granted. It lives only in the OS keychain
(``connector_tokens``): it is never written to the database, never logged,
never put in a URL and never pasted into a document.

The token travels in one header, ``Authorization: Bearer <token>``, and
nowhere else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the docs the token can reach (name, id, owner, folder and when they
were created and last modified) and the pages of the first few of them
(name, id, content type and dates), all as clean documents.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://coda.io/apis/v1"
DOCS_LIMIT = 25                 # how many docs are read
PAGES_LIMIT = 15                # how many pages of a doc are read
TOP_DOCS_LIMIT = 5              # how many docs the pages are read of

# The two failures a user can fix by themselves. The token is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("coda: the API token was rejected (401). Paste a valid Coda API "
          "token (Coda → Settings → API tokens) and make sure it is not "
          "revoked."),
    403: ("coda: the token was accepted but may not read this (403). "
          "Check that the token belongs to this account and that it has not "
          "been revoked."),
}

# A doc id goes into the path of its pages. Only the shape Coda gives it is
# accepted: nothing else goes into a URL.
DOC_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Coda resource and map its failures to the kit's errors.

    Coda answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 404:
        raise base.TokenError("not_found", "coda: HTTP 404", 404)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "coda: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"coda: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"coda: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "coda: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Coda sends ISO timestamps (``2024-05-02T09:00:00.000Z``)."""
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


def _rows(answer: Any, what: str) -> tuple[list[dict], bool]:
    """The rows of a Coda list, and whether there was more behind them.

    A Coda list answers with the rows under ``items`` and a
    ``nextPageToken`` when there is another page behind: the token says so,
    so nothing is pruned as if the set were complete.
    """
    items = answer.get("items") if isinstance(answer, dict) else None
    if not isinstance(items, list):
        raise base.TokenError("bad_response", f"coda: the answer has no {what}", 502)
    rows = [row for row in items if isinstance(row, dict)]
    more = bool(_text(answer.get("nextPageToken"))) if isinstance(answer, dict) else False
    return rows, more


def _docs(c: base.TokenClient) -> tuple[list[dict], bool]:
    """The docs the token can reach, and whether there were more than we read."""
    rows, more = _rows(_get(c, "/docs", params=dict(limit=DOCS_LIMIT)), "docs")
    return rows[:DOCS_LIMIT], more or len(rows) >= DOCS_LIMIT


def _pages(c: base.TokenClient, doc_id: str) -> tuple[list[dict], bool]:
    """The pages of a doc, and whether there were more than we read.

    A doc without pages answers 404: that is not a failure of the token,
    so it simply means there is nothing to read there.
    """
    try:
        answer = _get(c, f"/docs/{doc_id}/pages", params=dict(limit=PAGES_LIMIT))
    except base.TokenError as e:
        if e.code == "not_found":
            return [], False
        raise
    rows, more = _rows(answer, "pages")
    return rows[:PAGES_LIMIT], more or len(rows) >= PAGES_LIMIT


def whoami(c: base.TokenClient) -> str:
    """The connection test: the token is accepted and the account answers."""
    answer = _get(c, "/whoami")
    name = _text(answer.get("name")) if isinstance(answer, dict) else ""
    return f"Coda ({name})" if name else "Coda"


def _doc_id(doc: dict) -> str:
    """The id of a doc: only the shape Coda gives it is accepted."""
    doc_id = _text(doc.get("id"))
    return doc_id if DOC_ID_RE.fullmatch(doc_id) else ""


def _doc_item(doc: dict) -> base.Item | None:
    """One doc, as a vault document."""
    doc_id = _doc_id(doc)
    title = _text(doc.get("title"))
    if not doc_id and not title:
        return None
    name = title or doc_id
    raw_owner = doc.get("owner")
    owner: dict = raw_owner if isinstance(raw_owner, dict) else {}
    owner_name = _text(owner.get("name")) or _text(owner.get("email"))
    raw_folder = doc.get("folder")
    folder: dict = raw_folder if isinstance(raw_folder, dict) else {}
    folder_name = _text(folder.get("name"))
    created = _text(doc.get("createdTime"))
    modified = _text(doc.get("lastModifiedTime"))

    lines = [f"Coda doc: {name}"]
    if title:
        lines.append(f"doc: {title}")
    if doc_id:
        lines.append(f"doc id: {doc_id}")
    if owner_name:
        lines.append(f"owner: {owner_name}")
    if folder_name:
        lines.append(f"folder: {folder_name}")
    if created:
        lines.append(f"created: {_moment(created)}")
    if modified:
        lines.append(f"last modified: {_moment(modified)}")

    tags = ["coda", "doc"]
    if folder_name:
        tags.append(_slug(folder_name))
    return base.Item(kind="doc", key=doc_id or _slug(name), title=name,
                     content="\n".join(lines), url=f"https://coda.io/d/{doc_id}" if doc_id else "",
                     updated=_ts(modified or created), tags=tuple(tags))


def _page_item(doc: dict, page: dict) -> base.Item | None:
    """One page of a doc, as a vault document."""
    doc_id = _doc_id(doc)
    doc_title = _text(doc.get("title")) or doc_id
    page_id = _text(page.get("id"))
    name = _text(page.get("name"))
    if not name and not page_id:
        return None
    title = name or page_id
    kind = _text(page.get("contentType"))
    created = _text(page.get("createdTime"))
    modified = _text(page.get("lastModifiedTime"))

    lines = [f"Coda page: {title} ({doc_title})", f"doc: {doc_title}"]
    if doc_id:
        lines.append(f"doc id: {doc_id}")
    if name:
        lines.append(f"page: {name}")
    if page_id:
        lines.append(f"page id: {page_id}")
    if kind:
        lines.append(f"content type: {kind}")
    if created:
        lines.append(f"created: {_moment(created)}")
    if modified:
        lines.append(f"last modified: {_moment(modified)}")

    return base.Item(kind="page",
                     key=f"{doc_id}:{page_id}" if doc_id else page_id,
                     title=title, content="\n".join(lines),
                     url=f"https://coda.io/d/{doc_id}" if doc_id else "",
                     updated=_ts(modified or created), tags=("coda", "page"))


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the docs and the pages of the first few of them."""
    docs, more_docs = _docs(c)
    docs = docs[:DOCS_LIMIT]
    for doc in docs:
        item = _doc_item(doc)
        if item is not None:
            yield item

    partial = more_docs
    for doc in docs[:TOP_DOCS_LIMIT]:
        doc_id = _doc_id(doc)
        if not doc_id:
            continue
        pages, more = _pages(c, doc_id)
        for page in pages[:PAGES_LIMIT]:
            item = _page_item(doc, page)
            if item is not None:
                yield item
        if more:
            partial = True
    if len(docs) > TOP_DOCS_LIMIT:
        # There are more docs than the pages we read of: say so, so nothing
        # is pruned as if the set were complete.
        partial = True
    if partial:
        # There may be more behind the page we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="coda", name="Coda", auth="token", allowed_hosts=("coda.io",),
        description="Docs and tables: the docs you can reach and their pages",
        description_es="Documentos y tablas: los documentos a los que llegas y sus páginas",
        category="work", brand="#f4b400",
        docs_url="https://coda.com/developers/apis",
        actions={
            "sync": registry.ActionSpec("sync", "read", "Import docs and pages into the vault",
                                        base.sync_action("coda"),
                                        input_schema={"type": "object", "properties": {}, "required": []}),
        }),
    # The token travels in one header (``Authorization: Bearer <token>``) and
    # nowhere else: never in a URL, never in the body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu token de API de Coda (Coda → Ajustes → Tokens de API). Se guarda solo en el llavero del sistema. Solo lectura: nunca se escribe nada en Coda.",
    token_help_en="Paste your Coda API token (Coda → Settings → API tokens). It is stored only in the system keychain. Read-only: nothing is ever written to Coda.",
))
