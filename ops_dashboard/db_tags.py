"""The topics a note can be filed under.

A tag is a free-form label stuck on a document: a cross-cutting topic that
cuts across the businesses (``release``, ``infra``, ``notes``). This module
owns the whole life of that label: it is added to a note, taken off it, read
back for one note, counted across the whole index, and used to find the
notes that carry it.

The rules that hold the table together:

* a tag is normalised when it is added and when it is looked up (trimmed and
  lowercased), so ``Release`` and ``release`` are the same topic;
* the pair (document, tag) identifies the label, so tagging a note twice does
  not pile up copies of it;
* a note that is deleted takes its tags with it (the foreign key cascades),
  so the count of a topic never counts a note that is gone.

Split out of ``db.py``. ``db.py`` re-exports the names, so every caller that
reached for ``db.add_tag`` (or for the other helpers) keeps working.
"""
from __future__ import annotations

import sqlite3
import time
from contextlib import AbstractContextManager


def _conn() -> AbstractContextManager[sqlite3.Connection]:
    """The connection context manager of ``db.py``.

    Imported lazily, on purpose: ``db.py`` re-exports the helpers of this
    module, so a module-level import here would be circular -- importing this
    module first would leave ``db.py`` importing names that do not exist yet.
    """
    from ops_dashboard import db as _dbmod

    return _dbmod.db()


# ---- Tag helpers ----

def add_tag(doc_id: int, tag: str) -> None:
    """File a document under a topic. Adding a topic twice does nothing.

    The tag is stored trimmed and lowercased, so the topic a note is filed
    under does not depend on how it was typed.
    """
    with _conn() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO doc_tags (doc_id, tag, added_at) VALUES (?, ?, ?)",
            (doc_id, tag.strip().lower(), int(time.time())),
        )


def remove_tag(doc_id: int, tag: str) -> None:
    """Take a document out of a topic.

    The tag is matched as it is given, so it has to be the stored form (the
    same one ``add_tag`` wrote).
    """
    with _conn() as conn:
        conn.execute("DELETE FROM doc_tags WHERE doc_id = ? AND tag = ?", (doc_id, tag))


def tags_for_doc(doc_id: int) -> list[str]:
    """The topics a document is filed under, in alphabetical order."""
    with _conn() as conn:
        rows = conn.execute("SELECT tag FROM doc_tags WHERE doc_id = ? ORDER BY tag", (doc_id,)).fetchall()
    return [r["tag"] for r in rows]


def all_tags() -> list[dict]:
    """Every topic in use, with how many documents carry it (most used first)."""
    with _conn() as conn:
        rows = conn.execute(
            "SELECT tag, COUNT(*) AS c FROM doc_tags GROUP BY tag ORDER BY c DESC"
        ).fetchall()
    return [dict(r) for r in rows]


def docs_by_tag(tag: str, limit: int = 50) -> list[dict]:
    """The documents filed under a topic, most recently changed first.

    The tag is lowercased before the lookup, so the topic is found whatever
    the case it was typed in.
    """
    with _conn() as conn:
        rows = conn.execute(
            """
            SELECT d.id, d.source, d.path, d.title, d.mtime
            FROM documents d
            JOIN doc_tags t ON t.doc_id = d.id
            WHERE t.tag = ?
            ORDER BY d.mtime DESC
            LIMIT ?
            """,
            (tag.lower(), limit),
        ).fetchall()
    return [dict(r) for r in rows]
