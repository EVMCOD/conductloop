"""The health of the connectors: the last sync of each one, and the tokens
that no longer work (task #276).

A connector that stops working is silent. The vault simply has no new
documents and nothing says why: the person has to guess whether the token
expired, whether the provider changed something or whether the sync never
ran at all. So every sync leaves a row:

* ``connector_sync_history`` (migration 63) — one row per sync: the
  connector (``slug``), how it ended (``status``), how many documents it
  ingested (``docs_count``), how long it took (``duration_ms``) and, when
  it failed, why (``error_code``, ``error_message``);
* :func:`record` — the row of a sync that just ran;
* :func:`latest` — the last sync of every connector that has one;
* :func:`history` — the whole history of one connector;
* :func:`health` — the answer of ``GET /api/connectors/health``: the
  summary (how many connectors are tracked, how many are healthy, how many
  have a token that no longer works) and the alerts (the connectors whose
  last sync ended with a 401 or a 403).

Three states, and only three:

* ``ok`` — the sync worked;
* ``auth_error`` — the provider answered 401 or 403: the token expired or
  was revoked. This is the one the person has to act on;
* ``error`` — anything else (the provider was down, the answer was
  nonsense, the network failed).

**No secret is ever written here.** A row carries the id of the connector,
the state of the sync and the reason of the failure — never a token, never
a header, never a credential. The reason is redacted and cut short before
it is stored, because the text of a failure is the one place where a
provider could echo back what was sent to it.

A history that cannot be read is an empty history: the page shows what it
can and keeps working. It is never a 500 of the server.
"""
from __future__ import annotations

import logging
import sqlite3
import time
from typing import Any

from . import redact

# The auto-sync of the connectors (task #291) lives in a module of its own
# (``connector_schedule.py``), because it is a clock and not a history. Its
# names are re-exported here, so a caller that reached for
# ``connector_health.get_auto_sync_config`` keeps working.
from .connector_schedule import (  # noqa: F401  (re-exported on purpose)
    get_auto_sync_config,
    is_auto_sync_due,
    run_due_auto_sync,
    update_auto_sync_config,
)

log = logging.getLogger(__name__)

# The three states of a sync.
STATUS_OK = "ok"
STATUS_AUTH_ERROR = "auth_error"
STATUS_ERROR = "error"
STATUSES = (STATUS_OK, STATUS_AUTH_ERROR, STATUS_ERROR)

# The codes of a provider that say "your token is not valid any more".
AUTH_ERROR_CODES = ("unauthorized", "unauthenticated", "invalid_token",
                    "invalid_auth", "token_expired", "expired_token", "forbidden")

DEFAULT_LIMIT = 50
MAX_LIMIT = 200
MAX_MESSAGE = 300
MAX_SLUG = 64
MAX_CODE = 64


def _clamp(limit: Any) -> int:
    """A limit that is a number and that is not the whole table."""
    try:
        count = int(limit)
    except (TypeError, ValueError):
        return DEFAULT_LIMIT
    return max(1, min(count, MAX_LIMIT))


def ensure_schema(conn: sqlite3.Connection) -> None:
    """The table of the history, if it is not there yet.

    The migration creates it; this is the belt to its braces, for a
    database that was made before the migration existed.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS connector_sync_history ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  slug TEXT NOT NULL,"
        "  status TEXT NOT NULL,"
        "  docs_count INTEGER NOT NULL DEFAULT 0,"
        "  duration_ms INTEGER NOT NULL DEFAULT 0,"
        "  error_code TEXT,"
        "  error_message TEXT,"
        "  synced_at INTEGER NOT NULL)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_connector_sync_history_slug_time "
        "ON connector_sync_history(slug, synced_at DESC)")


def _clean_message(message: Any) -> str | None:
    """The reason of a failure, safe to keep.

    The text is redacted (a provider that echoes the request back would
    put the token in here), the control characters are dropped and the
    text is cut short: a row of the history is not a place for a novel.
    """
    if message is None:
        return None
    text = redact.redact_secrets(str(message))
    text = "".join(ch for ch in text if ch in ("\n", "\t") or ord(ch) >= 32)
    text = text.strip()
    if not text:
        return None
    return text[:MAX_MESSAGE]


def is_auth_error(code: Any, status: Any = None) -> bool:
    """Is this failure the one that says "the token is not valid"?

    A 401 or a 403 is. So is the code of a provider that says the same
    thing in its own words (``unauthorized``, ``invalid_token``...).
    """
    try:
        if status is not None and int(status) in (401, 403):
            return True
    except (TypeError, ValueError):
        pass
    return str(code or "").strip().lower() in AUTH_ERROR_CODES


def record(slug: str, status: str, *, docs_count: int = 0, duration_ms: int = 0,
           error_code: str | None = None, error_message: str | None = None,
           synced_at: float | None = None) -> int:
    """Write the row of a sync that just ran. Returns its id (0 if it could
    not be written).

    A row that cannot be written is not a failure of the sync: the
    documents are already in the vault, and the person is waiting. So the
    error stays in the log and the sync goes on.
    """
    from . import db
    name = str(slug or "").strip()[:MAX_SLUG]
    if not name:
        return 0
    state = status if status in STATUSES else STATUS_ERROR
    try:
        count = max(0, int(docs_count))
    except (TypeError, ValueError):
        count = 0
    try:
        millis = max(0, int(duration_ms))
    except (TypeError, ValueError):
        millis = 0
    when = int(time.time() if synced_at is None else synced_at)
    code = str(error_code)[:MAX_CODE] if error_code else None
    message = _clean_message(error_message)
    try:
        with db.db() as conn:
            ensure_schema(conn)
            cur = conn.execute(
                "INSERT INTO connector_sync_history (slug, status, docs_count, duration_ms, "
                "error_code, error_message, synced_at) VALUES (?,?,?,?,?,?,?)",
                (name, state, count, millis, code, message, when))
            return int(cur.lastrowid or 0)
    except Exception as e:
        log.warning("the sync of %s could not be written in the history: %s: %s",
                    name, type(e).__name__, e)
        return 0


def _row_to_dict(row: Any) -> dict:
    return {
        "slug": str(row["slug"] or ""),
        "status": str(row["status"] or STATUS_ERROR),
        "docs_count": int(row["docs_count"] or 0),
        "duration_ms": int(row["duration_ms"] or 0),
        "error_code": (str(row["error_code"]) if row["error_code"] else None),
        "error_message": (str(row["error_message"]) if row["error_message"] else None),
        "synced_at": int(row["synced_at"] or 0),
    }


def latest(limit: int = DEFAULT_LIMIT) -> list[dict]:
    """The last sync of every connector that has one, the most recent first.

    A history that cannot be read is an empty history: the page shows
    nothing about the syncs and it is not a 500 of the server.
    """
    from . import db
    count = _clamp(limit)
    try:
        with db.db() as conn:
            ensure_schema(conn)
            rows = conn.execute(
                "SELECT h.slug, h.status, h.docs_count, h.duration_ms, h.error_code, "
                "       h.error_message, h.synced_at "
                "FROM connector_sync_history h "
                "JOIN (SELECT slug, MAX(synced_at) AS ms FROM connector_sync_history GROUP BY slug) m "
                "  ON m.slug = h.slug AND m.ms = h.synced_at "
                "WHERE h.id = (SELECT MAX(x.id) FROM connector_sync_history x "
                "             WHERE x.slug = h.slug AND x.synced_at = h.synced_at) "
                "ORDER BY h.synced_at DESC, h.id DESC LIMIT ?", (count,)).fetchall()
            last_ok = {str(r[0]): int(r[1] or 0) for r in conn.execute(
                "SELECT slug, MAX(synced_at) FROM connector_sync_history "
                "WHERE status = ? GROUP BY slug", (STATUS_OK,)).fetchall()}
    except Exception as e:
        log.warning("the history of the syncs could not be read: %s: %s", type(e).__name__, e)
        return []
    out = [_row_to_dict(row) for row in rows]
    for row in out:
        row["last_ok_at"] = int(last_ok.get(row["slug"], 0) or 0)
        row["token_expired"] = row["status"] == STATUS_AUTH_ERROR
    return out


def history(slug: str, limit: int = DEFAULT_LIMIT) -> list[dict]:
    """The whole history of one connector, the most recent first."""
    from . import db
    name = str(slug or "").strip()[:MAX_SLUG]
    if not name:
        return []
    count = _clamp(limit)
    try:
        with db.db() as conn:
            ensure_schema(conn)
            rows = conn.execute(
                "SELECT slug, status, docs_count, duration_ms, error_code, error_message, synced_at "
                "FROM connector_sync_history WHERE slug = ? "
                "ORDER BY synced_at DESC, id DESC LIMIT ?", (name, count)).fetchall()
    except Exception as e:
        log.warning("the history of %s could not be read: %s: %s", name, type(e).__name__, e)
        return []
    return [_row_to_dict(row) for row in rows]


def health(limit: int = DEFAULT_LIMIT) -> dict:
    """The health of the connectors: the summary, the cards and the alerts.

    * ``summary`` — how many connectors are tracked (``total_tracked``),
      how many are healthy (``healthy``), how many have a token that no
      longer works (``auth_errors``) and how many failed for another
      reason (``errors``);
    * ``connectors`` — the last sync of each tracked connector;
    * ``alerts`` — the connectors whose last sync ended with a 401 or a
      403: their token expired or was revoked, and only the person can fix
      that.
    """
    rows = latest(limit)
    healthy = sum(1 for r in rows if r["status"] == STATUS_OK)
    auth_errors = sum(1 for r in rows if r["status"] == STATUS_AUTH_ERROR)
    errors = sum(1 for r in rows if r["status"] == STATUS_ERROR)
    alerts = [{
        "slug": r["slug"],
        "code": STATUS_AUTH_ERROR,
        "status": r["status"],
        "error_code": r["error_code"],
        "message": r["error_message"],
        "synced_at": r["synced_at"],
        "docs_count": r["docs_count"],
    } for r in rows if r["status"] == STATUS_AUTH_ERROR]
    return {
        "summary": {
            "total_tracked": len(rows),
            "healthy": healthy,
            "auth_errors": auth_errors,
            "errors": errors,
        },
        "connectors": rows,
        "alerts": alerts,
    }

