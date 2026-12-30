"""The documents of the brain, seen from the outside (task #289).

Everything the app has indexed lives in one table: ``documents``. A row is a
note of the vault (``source='obsidian'``), a page of a connector
(``source='<connector id>'``), a clip of the web, a memory of the person.
Until now the only door to that table was the search over the notes; this
module is the one that opens it for a person: the explorer of ``/brain``
(``GET /api/brain/documents``) and the ⌘K palette (``GET /api/search``)
ask it, and both see the same documents.

Three rules, because this is the private knowledge of the owner:

* **the word of the person is a value, never a piece of SQL.** It goes into
  the ``LIKE`` bound (``?``), and the wildcards of ``LIKE`` (``%``, ``_``)
  are escaped: a search for "100%" finds the note that says "100%" and not
  every note of the index;
* **no credential ever leaves.** The answer carries the id, the title, the
  source, the URL, a snippet and the date — never the metadata blob, which
  may hold what the connector knows about the item;
* **a failure is a failure of the store, not of the server.** The caller
  decides what to do with it (the palette shows nothing, the page says so).

The query itself is the plain SQL of the table (``db_documents`` owns the
life cycle of the rows, this module only reads them).

One more door was opened in task #303: :func:`get_document`, the text of
one document, for the ``@`` mentions of the chat. The same rules hold
there: the text is cut to a size a prompt can carry, and it is redacted
before it travels (the vault holds pasted keys more often than not).
"""
from __future__ import annotations

import json
import logging
from typing import Any

from . import redact

log = logging.getLogger(__name__)

# How many documents come back when the caller does not say.
DEFAULT_LIMIT = 20
# The most a caller can ask for. A limit above it is a limit, not an error.
MAX_LIMIT = 50
# The longest word the search accepts. Past that it is not a word any more.
MAX_QUERY = 200
# The longest name of a source. A source is a connector id or "obsidian".
MAX_SOURCE = 80
# How long the snippet of a document is.
SNIPPET_WIDTH = 220
# The most text one document can give to a prompt (task #303).
MAX_DOCUMENT_CHARS = 12_000
# The biggest number SQLite can hold: an id above it is a bad id, not a row.
_MAX_ID = 2 ** 63 - 1

# The columns the explorer reads. They never change and they never come
# from the caller.
_COLUMNS = "id, source, path, title, content, metadata, mtime, indexed_at"


def escape_like(text: str) -> str:
    """The wildcards of ``LIKE`` (``%``, ``_``) of ``text``, escaped.

    Without this a search for "50%" is a search for "anything that starts
    with 50", and a search for "a_b" is a search for "a" + any character +
    "b". The escape character is the backslash, and the query says so
    (``ESCAPE '\\'``).
    """
    return (str(text or "")
            .replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_"))


def _like(text: str) -> str:
    """The pattern of a ``LIKE``: the word, wrapped in wildcards."""
    return "%" + escape_like(text) + "%"


def _where(query: str, source: str) -> tuple[str, list]:
    """The ``WHERE`` of the search and the values that go with it.

    The values are always bound (``?``): the word and the source of the
    person never reach SQLite as a piece of SQL.
    """
    clauses: list[str] = []
    params: list[Any] = []
    if query:
        pattern = _like(query)
        clauses.append(
            "(title LIKE ? ESCAPE '\\' OR content LIKE ? ESCAPE '\\'"
            " OR path LIKE ? ESCAPE '\\' OR source LIKE ? ESCAPE '\\')"
        )
        params.extend([pattern, pattern, pattern, pattern])
    if source:
        clauses.append("source = ?")
        params.append(source)
    if not clauses:
        return "", params
    return " WHERE " + " AND ".join(clauses), params


def _snippet(content: str, query: str, width: int = SNIPPET_WIDTH) -> str:
    """A piece of the text of the document, around the word that was asked.

    The piece is what the person reads in the list: the beginning of the
    note when there is no word, and the neighbourhood of the word when
    there is one (the word may be in the middle of a long document).
    """
    text = " ".join(str(content or "").split())
    if not text:
        return ""
    start = 0
    word = str(query or "").strip().lower()
    if word:
        found = text.lower().find(word)
        if found > 0:
            start = max(0, found - width // 3)
            # Cut at a word boundary: a piece that starts in the middle of
            # a word reads like a mistake.
            space = text.find(" ", start)
            if space != -1 and space - start < 24:
                start = space + 1
    piece = text[start:start + width]
    if start > 0:
        piece = "…" + piece
    if start + width < len(text):
        piece = piece + "…"
    return piece


def _url_of(metadata: str) -> str:
    """The URL of the document, when it has one.

    Only the URL comes out of the metadata: the rest of the blob is what
    the connector knows about the item, and it never travels. A URL that is
    not http(s) is not a URL of the web (a ``javascript:`` one would be a
    hole in the page that draws it), so it is dropped.
    """
    try:
        data = json.loads(metadata or "{}")
    except (TypeError, ValueError):
        return ""
    if not isinstance(data, dict):
        return ""
    url = str(data.get("url") or "").strip()
    if url.startswith("https://") or url.startswith("http://"):
        return url[:2000]
    return ""


def _title_of(title: str | None, path: str) -> str:
    """The name the person reads: the title of the document, or its path."""
    text = str(title or "").strip()
    if text:
        return text[:300]
    return str(path or "").rsplit("/", 1)[-1][:300] or "(untitled)"


def _row_to_document(row, query: str) -> dict:
    """One row of ``documents`` as the answer of the explorer."""
    path = str(row["path"] or "")
    content = str(row["content"] or "")
    updated = row["mtime"] if row["mtime"] is not None else row["indexed_at"]
    try:
        updated_at = int(updated)
    except (TypeError, ValueError):
        updated_at = 0
    return {
        "id": int(row["id"]),
        "title": _title_of(row["title"], path),
        "source": str(row["source"] or ""),
        "url": _url_of(row["metadata"]),
        "snippet": _snippet(content, query),
        "updated_at": updated_at,
    }


def search(*, query: str = "", source: str = "", limit: int = DEFAULT_LIMIT) -> dict:
    """The documents of the brain that match, and the sources they come from.

    The answer is always the same shape::

        {"query": "…", "source": "…", "total": 12,
         "sources": [{"source": "obsidian", "count": 7}, …],
         "documents": [{"id": 1, "title": "…", "source": "…", "url": "…",
                        "snippet": "…", "updated_at": 1730000000}, …]}

    * ``query`` is the word of the person; an empty word means "everything",
      and the answer is then the newest documents of the index;
    * ``source`` narrows the answer to one source (a connector id, or
      ``obsidian`` for the vault). The ``sources`` of the answer are the
      counts of the word across *every* source, so the pills of the page
      keep the whole picture when one of them is chosen;
    * ``limit`` is how many documents come back (1 to 50, twenty by
      default). ``total`` is how many there are, limit or not.
    """
    from . import db

    query = str(query or "").strip()[:MAX_QUERY]
    source = str(source or "").strip()[:MAX_SOURCE]
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = DEFAULT_LIMIT
    limit = max(1, min(limit, MAX_LIMIT))

    where, params = _where(query, source)
    # The counts of the sources ignore the filter of the source: they are
    # the facets of the word, and the page draws them as the pills.
    facet_where, facet_params = _where(query, "")
    with db.db() as conn:
        total = int(conn.execute(
            "SELECT COUNT(*) AS c FROM documents" + where, params).fetchone()["c"])
        facets = conn.execute(
            "SELECT source, COUNT(*) AS c FROM documents" + facet_where
            + " GROUP BY source ORDER BY c DESC, source ASC", facet_params).fetchall()
        rows = conn.execute(
            "SELECT " + _COLUMNS + " FROM documents" + where
            + " ORDER BY COALESCE(mtime, indexed_at) DESC, id DESC LIMIT ?",
            params + [limit]).fetchall()
    return {
        "query": query,
        "source": source,
        "total": total,
        "sources": [{"source": str(row["source"] or ""), "count": int(row["c"])}
                    for row in facets],
        "documents": [_row_to_document(row, query) for row in rows],
    }


def get_document(doc_id: int, *, max_chars: int = MAX_DOCUMENT_CHARS) -> dict:
    """One document of the index, with its whole text (task #303).

    This is the door of the ``@`` mentions of the chat: the person names a
    note of the vault or a page of a connector, and the text of it goes
    into the prompt of the turn. The answer is::

        {"id": 12, "title": "Pricing", "source": "obsidian",
         "path": "Notes/Pricing.md", "content": "…", "truncated": False}

    * the text is cut to ``max_chars`` (never more than
      ``MAX_DOCUMENT_CHARS``): a prompt has a size, and a note of the
      owner can be very long;
    * ``truncated`` says whether the text that comes back is the whole
      note or only the beginning of it;
    * the text is redacted (``redact.redact_secrets``) before it travels:
      the vault holds pasted keys more often than not, and this text goes
      to the provider the person chose;
    * a document that is not there is an empty answer, not an error: the
      caller answers 404 with it.
    """
    from . import db

    try:
        wanted = int(doc_id)
    except (TypeError, ValueError):
        return {}
    if wanted < 0 or wanted > _MAX_ID:
        return {}
    try:
        limit = int(max_chars)
    except (TypeError, ValueError):
        limit = MAX_DOCUMENT_CHARS
    limit = max(0, min(limit, MAX_DOCUMENT_CHARS))
    with db.db() as conn:
        row = conn.execute(
            "SELECT id, source, path, title, content FROM documents WHERE id = ?",
            (wanted,)).fetchone()
    if row is None:
        return {}
    path = str(row["path"] or "")
    content = str(row["content"] or "")
    truncated = len(content) > limit
    if truncated:
        content = content[:limit]
    return {
        "id": int(row["id"]),
        "title": _title_of(row["title"], path),
        "source": str(row["source"] or ""),
        "path": path,
        "content": redact.redact_secrets(content),
        "truncated": truncated,
    }
