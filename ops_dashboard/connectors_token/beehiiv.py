"""Beehiiv - read-only: the publications of the account and their most recent
posts land in the vault as clean, searchable documents.

The credential is a **Beehiiv API key** (Beehiiv -> Settings -> API Keys). It
lives only in the OS keychain (``connector_tokens``): it is never written to
the database, never logged, never put in a URL and never pasted into a
document.

The key travels in one header, ``Authorization: Bearer <key>``, and nowhere
else: not in the query string, not in a path, not in the body.

This connector never writes. It declares one single read action (``sync``),
so the app cannot turn it into a write connector and the local permission
stays ``read``.

Sync: the publications of the account (their name, their description, their
status, when they were created, how many subscribers they have, how many
posts they have) and the most recent posts of the top publications (their
title, their subtitle, their status, when they were published, how many
views, opens and clicks they got). The body of a post is HTML: it is not
copied into the document, because a vault document is text to read and
search, not a page to render.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from .. import connector_registry as registry
from . import base

API = "https://api.beehiiv.com"
PUBLICATIONS_LIMIT = 10           # how many publications are read
POSTS_LIMIT = 15                  # how many posts of a publication are read
TOP_PUBLICATIONS = 3              # how many publications get their posts read
NO_ARGUMENTS = {"type": "object", "properties": {}, "required": []}

# The two failures a user can fix by themselves. The key is never part of
# the message: a message can end up in a log, in the audit trail or on
# screen.
AUTH_HELP = {
    401: ("beehiiv: the API key was rejected (401). Paste a valid Beehiiv "
          "API key (Beehiiv -> Settings -> API Keys) and make sure it is "
          "not revoked."),
    403: ("beehiiv: the key was accepted but may not read this (403). Check "
          "that the key belongs to this account, that it has not been "
          "revoked and that the account can read the publications."),
}


def _get(c: base.TokenClient, path: str, params: dict | None = None) -> Any:
    """GET a Beehiiv resource and map its failures to the beehiiv errors.

    Beehiiv answers with a JSON body and a status code; the kit speaks in
    error codes, so the two are mapped here and nowhere else.
    """
    r = c.request("GET", API + path, params=params)
    if r.status_code in (401, 403):
        raise base.TokenError("unauthorized", AUTH_HELP[r.status_code], 401)
    if r.status_code == 429:
        raise base.TokenError("rate_limited", "beehiiv: too many requests (429)", 429)
    if 300 <= r.status_code < 400:
        raise base.TokenError("redirect_refused", f"beehiiv: HTTP {r.status_code}", 502)
    if r.status_code >= 400:
        raise base.TokenError("http_error", f"beehiiv: HTTP {r.status_code}", 502)
    try:
        return r.json()
    except ValueError:
        raise base.TokenError("bad_response", "beehiiv: the answer is not JSON", 502) from None


def _text(value: Any) -> str:
    return str(value or "").strip()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")[:40]


def _ts(value: Any) -> int:
    """Beehiiv sends ISO timestamps (``2024-05-02T10:30:00.000Z``)."""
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


def _count(value: Any) -> str:
    """A number of people (subscribers) or things (posts), as text."""
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, (int, float)):
        return str(int(value))
    s = _text(value)
    return s if s.replace(",", "").isdigit() else ""


def _rows(answer: Any, key: str, limit: int) -> tuple[list[dict], bool]:
    """The rows of a Beehiiv list, and whether there was more behind them.

    A Beehiiv list answers with the rows under their own name
    (``publications``, ``posts``) and a ``total``: when the total is bigger
    than what came back, there is a next page, so nothing is pruned as if the
    set were complete.
    """
    items = answer.get(key) if isinstance(answer, dict) else None
    if not isinstance(items, list):
        raise base.TokenError("bad_response", f"beehiiv: the answer has no {key}", 502)
    rows = [row for row in items if isinstance(row, dict)]
    more = False
    if isinstance(answer, dict):
        total = answer.get("total")
        if isinstance(total, (int, float)) and not isinstance(total, bool):
            more = int(total) > len(rows)
    return rows, more or len(rows) >= limit


def _publications(c: base.TokenClient) -> tuple[list[dict], bool]:
    """The publications of the account, and whether there were more than we read."""
    return _rows(_get(c, "/v2/publications"), "publications", PUBLICATIONS_LIMIT)


def _posts(c: base.TokenClient, publication: dict) -> tuple[list[dict], bool]:
    """The most recent posts of a publication, and whether there were more."""
    pid = _text(publication.get("id"))
    if not pid:
        return [], False
    return _rows(_get(c, f"/v2/publications/{pid}/posts", {"limit": POSTS_LIMIT}),
                 "posts", POSTS_LIMIT)


def _top(publications: list[dict]) -> list[dict]:
    """The publications whose posts are read: the ones with the most
    subscribers first. A publication without a count goes last."""
    def subscribers(pub: dict) -> int:
        value = pub.get("subscribers_count")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return 0
        return int(value)

    return sorted(publications, key=subscribers, reverse=True)[:TOP_PUBLICATIONS]


def whoami(c: base.TokenClient) -> str:
    """The connection test: the key is accepted and the publications answer."""
    publications, _more = _publications(c)
    names = [_text(p.get("name")) for p in publications]
    names = [n for n in names if n]
    if not names:
        return "Beehiiv"
    if len(names) == 1:
        return f"Beehiiv ({names[0]})"
    return f"Beehiiv ({len(names)} publications)"


def _publication_item(publication: dict) -> base.Item | None:
    """One publication, as a vault document."""
    pid = _text(publication.get("id"))
    name = _text(publication.get("name"))
    if not pid and not name:
        return None
    title = name or pid
    status = _text(publication.get("status"))
    lines = [f"Beehiiv publication: {title}"]
    for label, value in (("id", pid),
                         ("name", name),
                         ("description", _text(publication.get("description"))),
                         ("status", status),
                         ("subscribers", _count(publication.get("subscribers_count"))),
                         ("posts", _count(publication.get("posts_count"))),
                         ("created", _moment(publication.get("created_at"))),
                         ("updated", _moment(publication.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    url = _text(publication.get("web_url"))
    tags = tuple(t for t in ("beehiiv", "publication", _slug(status)) if t)[:10]
    return base.Item(kind="publication", key=pid or _slug(title), title=title,
                     content="\n".join(lines), url=url,
                     updated=_ts(publication.get("updated_at")),
                     tags=tags)


def _post_item(post: dict, publication: dict) -> base.Item | None:
    """One post, as a vault document."""
    pid = _text(post.get("id"))
    title = _text(post.get("title"))
    if not pid and not title:
        return None
    pub_name = _text(publication.get("name"))
    status = _text(post.get("status"))
    audience = _text(post.get("audience"))
    stats = post.get("analytics")
    stats = stats if isinstance(stats, dict) else {}

    lines = [f"Beehiiv post: {title or pid}"]
    if pub_name:
        lines.append(f"publication: {pub_name}")
    for label, value in (("id", pid),
                         ("title", title),
                         ("subtitle", _text(post.get("subtitle"))),
                         ("status", status),
                         ("audience", audience),
                         ("published", _moment(post.get("publish_date"))),
                         ("views", _count(stats.get("views"))),
                         ("opens", _count(stats.get("opens"))),
                         ("clicks", _count(stats.get("clicks"))),
                         ("created", _moment(post.get("created_at"))),
                         ("updated", _moment(post.get("updated_at")))):
        if value:
            lines.append(f"{label}: {value}")
    tags = tuple(t for t in ("beehiiv", "post", _slug(status), _slug(audience)) if t)[:10]
    url = _text(post.get("web_url"))
    return base.Item(kind="post", key=pid or _slug(title), title=title or pid,
                     content="\n".join(lines), url=url,
                     updated=_ts(post.get("updated_at")) or _ts(post.get("publish_date")),
                     tags=tags)


def sync(c: base.TokenClient, config: dict) -> Iterator[base.Item]:
    """Read-only: the publications and the recent posts, as vault documents."""
    partial = False

    publications, more_publications = _publications(c)
    publications = publications[:PUBLICATIONS_LIMIT]
    for publication in publications:
        item = _publication_item(publication)
        if item is not None:
            yield item
    partial = partial or more_publications

    for publication in _top(publications):
        posts, more_posts = _posts(c, publication)
        for post in posts[:POSTS_LIMIT]:
            item = _post_item(post, publication)
            if item is not None:
                yield item
        partial = partial or more_posts

    if partial:
        # There may be more behind the page we read: say so, so nothing is
        # pruned as if the set were complete.
        yield base.PARTIAL


CONNECTOR = base.register_connector(base.TokenConnector(
    spec=registry.ConnectorSpec(
        id="beehiiv", name="Beehiiv", auth="token",
        allowed_hosts=("api.beehiiv.com",),
        description="Your Beehiiv newsletter: the publications and their latest posts",
        description_es="Tu newsletter de Beehiiv: las publicaciones y sus últimas entradas",
        category="work", brand="#F5A623",
        docs_url="https://api.beehiiv.com/docs",
        actions={
            "sync": registry.ActionSpec("sync", "read",
                                        "Import publications and posts into the vault",
                                        base.sync_action("beehiiv"),
                                        input_schema=NO_ARGUMENTS),
        }),
    # The key travels in one header (``Authorization: Bearer <key>``) and
    # nowhere else: never in a URL, never in the body, never in a document.
    token_mode="keychain", auth_scheme="Bearer", whoami=whoami, sync=sync,
    token_help_es="Pega tu clave de API de Beehiiv (Beehiiv -> Ajustes -> Claves de API). Se guarda solo en el llavero del sistema y viaja solo en la cabecera Authorization. Solo lectura: nunca se escribe nada en Beehiiv.",
    token_help_en="Paste your Beehiiv API key (Beehiiv -> Settings -> API Keys). It is stored only in the system keychain and travels only in the Authorization header. Read-only: nothing is ever written to Beehiiv.",
))
