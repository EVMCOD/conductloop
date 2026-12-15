"""The rows the index holds: one document at a time.

A document is a note the app has indexed — a file of the vault, a page of a
connector, a live URL. This module owns its whole life cycle: it is created,
renamed, re-indexed when its content changed, and pruned when the file it
came from is gone. Every write goes through the same two rules:

* the pair (source, path) identifies a document, so re-indexing the same file
  updates the row instead of piling up copies of it;
* a row that is not seen again is removed, so the search never cites a note
  that no longer exists.

The owner of a document (the business it belongs to) is resolved through
``projects.project_for_path``, imported lazily: ``projects.py`` imports this
package, so a module-level import here would be circular.

Split out of ``db.py``. ``db.py`` re-exports the names, so every caller that
reached for ``db.upsert_document`` (or for the other helpers) keeps working.
"""
from __future__ import annotations

import os
import time

from ops_dashboard import db as _dbmod
from ops_dashboard import relpaths


def update_document_content(doc_id: int, content: str) -> bool:
    """Update a note's content. Returns True if updated."""
    now = int(time.time())
    with _dbmod.db() as conn:
        cur = conn.execute(
            "UPDATE documents SET content = ?, mtime = ?, indexed_at = ? WHERE id = ?",
            (content, now, now, doc_id),
        )
        return cur.rowcount > 0


def delete_document(doc_id: int) -> bool:
    """Delete a document (and its FTS rows via triggers).
    Returns True if a row was removed."""
    with _dbmod.db() as conn:
        cur = conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
        return cur.rowcount > 0


def rename_document(doc_id: int, *, title: str | None = None, path: str | None = None) -> bool:
    """Update title and/or path. Returns True if updated."""
    sets: list[str] = []
    vals: list = []
    if title is not None:
        sets.append("title = ?")
        vals.append(title)
    if path is not None:
        sets.append("path = ?")
        vals.append(path)
    if not sets:
        return False
    sets.append("indexed_at = ?")
    vals.append(int(time.time()))
    vals.append(doc_id)
    with _dbmod.db() as conn:
        cur = conn.execute(
            f"UPDATE documents SET {', '.join(sets)} WHERE id = ?",
            tuple(vals),
        )
        return cur.rowcount > 0


def create_document(*, source: str, path: str, title: str | None, content: str = "") -> int:
    """Create a new document. Returns the new doc id.
    Path is required to be unique per (source, path)."""
    now = int(time.time())
    with _dbmod.db() as conn:
        cur = conn.execute(
            """
            INSERT INTO documents (source, path, title, content, metadata, mtime, size, project_key, indexed_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (source, path, title, content, "{}", now, len(content), _project_key_for(path), now),
        )
        return cur.lastrowid or 0


def _project_key_for(path: str) -> str | None:
    """Which business owns this document path? (None when it belongs to none.)

    Imported lazily: projects.py imports db, so a module-level import here
    would be circular.
    """
    try:
        from . import projects as _projects_mod
        return _projects_mod.project_for_path(path)
    except Exception:
        return None


def get_document(doc_id: int) -> dict | None:
    """Fetch a single document by id."""
    with _dbmod.db() as conn:
        row = conn.execute(
            "SELECT id, source, path, title, content, mtime FROM documents WHERE id = ?",
            (doc_id,),
        ).fetchone()
    return dict(row) if row else None


def prune_documents(root: str, keep: set[str], *, source: str = "obsidian") -> int:
    """Remove the notes of a folder that are no longer there.

    A note the user deleted must stop answering questions: the index kept
    it for ever, so the map showed a body of work that no longer existed
    and the search cited notes that were gone (2026-10-23).

    Only the rows under ``root`` are considered, and only the ones this
    run did not see. The embeddings go with them (the foreign key cascades)
    and so does the full-text entry (the delete trigger fires).

    Whether a note is under the folder is the platform's answer, not the
    product's: the separator of Windows is "\\" and the one of macOS and
    Linux is "/", so the comparison is made with the rules of the platform
    (``relpaths.is_under``). With a hard-coded "/" a deleted note of a
    vault of Windows kept answering questions for ever.
    """
    root = str(root).rstrip("/")
    if not root:
        return 0
    keep_norm = {os.path.normcase(str(p)) for p in keep}
    with _dbmod.db() as conn:
        rows = conn.execute(
            "SELECT id, path FROM documents WHERE source = ?", (source,)).fetchall()
        gone = [(int(r["id"]),) for r in rows
                if relpaths.is_under(root, str(r["path"]))
                and os.path.normcase(str(r["path"])) not in keep_norm]
        if gone:
            conn.executemany("DELETE FROM documents WHERE id = ?", gone)
    return len(gone)


def upsert_document(
    *,
    source: str,
    path: str,
    title: str | None,
    content: str,
    metadata: dict | None,
    mtime: int | None,
    size: int | None,
    compare_content: bool = False,
) -> bool:
    """Returns True if inserted/updated, False if skipped (unchanged).

    Unchanged means same (mtime, size). Connectors whose change key can stay
    the same across a real edit (a same-length Slack edit, a Readwise tag, two
    clips in one second) pass ``compare_content=True``: equal (mtime, size) then
    also needs equal title, content and metadata to be skipped.

    A ``mtime`` of None means the source does not say when the item changed.
    The clock of this machine says nothing about it, so the text is what
    decides: same title, content and metadata means unchanged, and the row is
    not touched. Otherwise every sync rewrote the same document with the date
    of the sync, and the count of unchanged depended on whether two syncs
    landed in the same second — a race that only the slow runners lost.
    """
    import json as _json

    metadata = metadata or {}
    metadata.setdefault("tags_text", " ".join(metadata.get("tags", []) or []))

    with _dbmod.db() as conn:
        cols = "mtime, size, title, content, metadata" if (compare_content or mtime is None) \
            else "mtime, size"
        row = conn.execute(
            f"SELECT {cols} FROM documents WHERE source = ? AND path = ?",  # noqa: S608 - fixed column lists
            (source, path),
        ).fetchone()
        if row:
            if mtime is None:
                # No date from the source: the text decides.
                try:
                    same_meta = _json.loads(row["metadata"] or "{}") == _json.loads(_json.dumps(metadata))
                except ValueError:
                    same_meta = False
                if row["title"] == title and row["content"] == content and same_meta:
                    return False
            elif row["mtime"] == mtime and row["size"] == size:
                if not compare_content:
                    return False  # unchanged
                try:
                    same_meta = _json.loads(row["metadata"] or "{}") == _json.loads(_json.dumps(metadata))
                except ValueError:
                    same_meta = False
                if row["title"] == title and row["content"] == content and same_meta:
                    return False

        when = mtime if mtime is not None else int(time.time())
        if row:
            conn.execute(
                """
                UPDATE documents SET
                    title = ?, content = ?, metadata = ?, mtime = ?, size = ?,
                    project_key = ?, indexed_at = ?
                WHERE source = ? AND path = ?
                """,
                (title, content, _json.dumps(metadata, ensure_ascii=False), when, size,
                 _project_key_for(path), int(time.time()), source, path),
            )
        else:
            conn.execute(
                """
                INSERT INTO documents (source, path, title, content, metadata, mtime, size,
                                       project_key, indexed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (source, path, title, content, _json.dumps(metadata, ensure_ascii=False),
                 when, size, _project_key_for(path), int(time.time())),
            )
        return True
