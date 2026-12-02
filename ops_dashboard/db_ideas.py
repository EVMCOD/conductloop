"""The backlog of ideas the team captured on the fly.

An idea is a thought worth keeping that is not a task yet: it is written in
one line, it carries the business it belongs to, and it moves through the
same four states (``new`` -> ``in_progress`` -> ``done``, plus ``archived``).
This module owns that whole life cycle: the capture, the listing, the
change, the removal and the count the dashboard shows.

Two rules hold the table together:

* the tags of an idea are a JSON array, so they survive a round trip through
  the list without the caller having to parse anything;
* a captured idea is logged in the activity feed, so the dashboard can show
  that it happened -- the log entry is written before the capture returns,
  not after it.

Split out of ``db.py``. ``db.py`` re-exports the names, so every caller that
reached for ``db.add_idea`` (or for the other helpers) keeps working.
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


# ---- Idea helpers ----

def add_idea(content: str, project_key: str | None = None, tags: list[str] | None = None) -> int:
    """Capture an idea. Returns its new id."""
    import json as _json

    with _conn() as conn:
        cur = conn.execute(
            "INSERT INTO ideas (content, project_key, tags, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            (content, project_key, _json.dumps(tags or []), int(time.time()), int(time.time())),
        )
        new_id = int(cur.lastrowid or 0)
    # Audit 2026-06-23 H1: dead code post-`return` (unreachable). Moved
    # activity logging out of the with block, before the return, so it
    # actually fires.
    from .db_usertodos import add_activity

    add_activity("idea_added", content[:100], project_key)
    return new_id


def list_ideas(*, status: str | None = None, project_key: str | None = None, limit: int = 200) -> list[dict]:
    """List the ideas, newest first, optionally filtered by state and business."""
    import json as _json

    with _conn() as conn:
        sql = "SELECT * FROM ideas"
        clauses: list[str] = []
        params: list = []
        if status:
            clauses.append("status = ?")
            params.append(status)
        if project_key:
            clauses.append("project_key = ?")
            params.append(project_key)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try: d["tags"] = _json.loads(d["tags"] or "[]")
        except Exception: d["tags"] = []
        out.append(d)
    return out


def update_idea(idea_id: int, **fields) -> bool:
    """Change an idea. Returns True if a row was updated.

    Only the four known fields are written: an unknown key is ignored, so a
    caller cannot push a column that does not exist into the query.
    """
    if not fields: return False
    allowed = {"content", "project_key", "tags", "status"}
    sets: list[str] = []
    params: list = []
    for k, v in fields.items():
        if k not in allowed: continue
        if k == "tags":
            import json as _json
            v = _json.dumps(v if isinstance(v, list) else [v])
        sets.append(f"{k} = ?")
        params.append(v)
    if not sets: return False
    sets.append("updated_at = ?")
    params.append(int(time.time()))
    params.append(idea_id)
    with _conn() as conn:
        cur = conn.execute(f"UPDATE ideas SET {', '.join(sets)} WHERE id = ?", params)
        return cur.rowcount > 0


def delete_idea(idea_id: int) -> bool:
    """Remove an idea. Returns True if a row was removed."""
    with _conn() as conn:
        cur = conn.execute("DELETE FROM ideas WHERE id = ?", (idea_id,))
        return cur.rowcount > 0


def idea_summary() -> dict:
    """How many ideas there are, by state."""
    with _conn() as conn:
        total = conn.execute("SELECT COUNT(*) AS c FROM ideas").fetchone()["c"]
        new_count = conn.execute("SELECT COUNT(*) AS c FROM ideas WHERE status = 'new'").fetchone()["c"]
        in_progress = conn.execute("SELECT COUNT(*) AS c FROM ideas WHERE status = 'in_progress'").fetchone()["c"]
        done = conn.execute("SELECT COUNT(*) AS c FROM ideas WHERE status = 'done'").fetchone()["c"]
        return {"total": total, "new": new_count, "in_progress": in_progress, "done": done}
