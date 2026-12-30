"""The auto-sync of the connectors (task #291).

A connector that is connected and never synced is a connector whose vault
is stale: the person does not know it, because nothing failed and nothing
said so. The fix is a clock: the connected read-only token connectors sync
themselves every fifteen minutes, every hour or every day, on the cadence
the person chose in ``/connectors``.

The rules of the game, all of them about not breaking anything:

* **the default is off.** Nothing syncs by itself until the person asks
  for it (``off`` is the first cadence and the one a fresh installation
  has);
* **a connector that fails does not stop the others.** Every connector is
  synced inside its own ``try``: one provider that is down leaves the
  rest of the work done;
* **two ticks never sync twice.** The tick of the app and the daemon of
  launchd can wake at the same second: the run is *claimed* in the
  database (one conditional ``UPDATE``) before any connector is touched,
  so the second one sees the claim and does nothing;
* **a failure of the whole thing is a failure of nothing.** A schedule
  that cannot be read is a schedule that is off, and a sync that cannot
  be written leaves the connectors alone.

The settings live in one row of ``connector_auto_sync`` (migration 70):
the cadence, when the last automatic sync happened and how many there
have been. No secret is ever written here -- a cadence and two numbers.
"""
from __future__ import annotations

import logging
import sqlite3
import time
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)

# The cadences a person can choose. The first one is the default: nothing
# syncs by itself until the person says so.
CADENCE_OFF = "off"
CADENCE_EVERY_15M = "every_15m"
CADENCE_HOURLY = "hourly"
CADENCE_DAILY = "daily"
CADENCES = (CADENCE_OFF, CADENCE_EVERY_15M, CADENCE_HOURLY, CADENCE_DAILY)
DEFAULT_CADENCE = CADENCE_OFF

# How long each cadence waits, in seconds.
CADENCE_SECONDS: dict[str, int] = {
    CADENCE_EVERY_15M: 15 * 60,
    CADENCE_HOURLY: 60 * 60,
    CADENCE_DAILY: 24 * 60 * 60,
}

# The name of the table and of its single row.
TABLE = "connector_auto_sync"
ROW_ID = 1
# The longest cadence a caller may send: the longest one is nine letters.
MAX_CADENCE = 32


class CadenceError(ValueError):
    """The cadence asked for is not one of the four."""


def _now(now_ts: float | None = None) -> int:
    """The moment, in unix seconds."""
    if now_ts is None:
        return int(time.time())
    try:
        return int(now_ts)
    except (TypeError, ValueError):
        return int(time.time())


def ensure_schema(conn: sqlite3.Connection) -> None:
    """The table of the schedule, if it is not there yet.

    The migration creates it; this is the belt to its braces, for a
    database that was made before the migration existed.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS connector_auto_sync ("
        "  id INTEGER PRIMARY KEY,"
        "  cadence TEXT NOT NULL DEFAULT 'off',"
        "  last_auto_sync_at INTEGER NOT NULL DEFAULT 0,"
        "  last_auto_sync_count INTEGER NOT NULL DEFAULT 0,"
        "  updated_at INTEGER NOT NULL DEFAULT 0)")
    conn.execute(
        "INSERT OR IGNORE INTO connector_auto_sync "
        "(id, cadence, last_auto_sync_at, last_auto_sync_count, updated_at) "
        "VALUES (?, 'off', 0, 0, 0)", (ROW_ID,))


def _row_to_config(row: Any) -> dict[str, Any]:
    """The row of the schedule, as the answer of the API."""
    cadence = str(row["cadence"] or DEFAULT_CADENCE)
    if cadence not in CADENCES:
        cadence = DEFAULT_CADENCE
    try:
        last_at = int(row["last_auto_sync_at"] or 0)
    except (TypeError, ValueError):
        last_at = 0
    try:
        count = int(row["last_auto_sync_count"] or 0)
    except (TypeError, ValueError):
        count = 0
    return {"cadence": cadence,
            "last_auto_sync_at": max(0, last_at),
            "last_auto_sync_count": max(0, count)}


def _read(conn: sqlite3.Connection) -> dict[str, Any]:
    ensure_schema(conn)
    row = conn.execute(
        "SELECT cadence, last_auto_sync_at, last_auto_sync_count "
        "FROM connector_auto_sync WHERE id = ?", (ROW_ID,)).fetchone()
    if row is None:
        return {"cadence": DEFAULT_CADENCE, "last_auto_sync_at": 0,
                "last_auto_sync_count": 0}
    return _row_to_config(row)


def get_auto_sync_config() -> dict[str, Any]:
    """The schedule of the automatic sync: the cadence, when the last
    automatic sync happened and how many there have been.

    A schedule that cannot be read is a schedule that is off: the page
    shows the truth it can and keeps working.
    """
    from . import db
    try:
        with db.db() as conn:
            return _read(conn)
    except Exception as e:
        log.warning("the auto-sync schedule could not be read: %s: %s",
                    type(e).__name__, e)
        return {"cadence": DEFAULT_CADENCE, "last_auto_sync_at": 0,
                "last_auto_sync_count": 0}


def update_auto_sync_config(cadence: str) -> dict[str, Any]:
    """Set the cadence of the automatic sync and answer the new schedule.

    A cadence that is not one of the four is refused (:class:`CadenceError`):
    the caller wrote it wrong, and the server says so in a clean answer.
    Never a 500.
    """
    name = str(cadence or "").strip()
    if name not in CADENCES:
        raise CadenceError("cadence must be one of: " + ", ".join(CADENCES))
    from . import db
    now = int(time.time())
    try:
        with db.db() as conn:
            ensure_schema(conn)
            conn.execute(
                "INSERT INTO connector_auto_sync "
                "(id, cadence, last_auto_sync_at, last_auto_sync_count, updated_at) "
                "VALUES (?,?,0,0,?) "
                "ON CONFLICT(id) DO UPDATE SET cadence = excluded.cadence, "
                "updated_at = excluded.updated_at", (ROW_ID, name, now))
            return _read(conn)
    except Exception as e:
        # The schedule could not be written: the caller is told so (the
        # route answers a clean 503), and the old schedule is left alone.
        log.warning("the auto-sync schedule could not be written: %s: %s",
                    type(e).__name__, e)
        raise


def _due(config: dict[str, Any], now: int) -> bool:
    """Is the automatic sync due at ``now``?

    A schedule that has never run is due at once: the person turned it on
    and expects the connectors to be fresh, not to wait a whole hour for
    the first tick that finds them fresh enough.
    """
    cadence = str(config.get("cadence") or DEFAULT_CADENCE)
    seconds = CADENCE_SECONDS.get(cadence)
    if seconds is None:
        return False
    last = int(config.get("last_auto_sync_at") or 0)
    if last <= 0:
        return True
    return (now - last) >= seconds


def is_auto_sync_due(now_ts: float | None = None) -> bool:
    """Is the automatic sync due?

    ``off`` is never due. Everything else is due when the cadence has
    waited long enough since the last automatic sync.
    """
    return _due(get_auto_sync_config(), _now(now_ts))


def _claim(now: int) -> tuple[str, bool]:
    """Take the automatic sync of this moment, once.

    The claim is one conditional ``UPDATE`` inside a write transaction:
    the row is only written when the moment it claims is still the one
    that is written there. Two ticks that wake at the same second read
    the same row, and only the first one writes it -- the second one sees
    that the row changed and does nothing.

    Answers ``(cadence, claimed)``.
    """
    from . import db
    conn = db.get_connection()
    try:
        try:
            conn.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError:
            # A connection that is already in a transaction (the reuse of
            # the connection) writes inside it: the claim is still one
            # statement, so it is still atomic.
            pass
        ensure_schema(conn)
        row = conn.execute(
            "SELECT cadence, last_auto_sync_at, last_auto_sync_count "
            "FROM connector_auto_sync WHERE id = ?", (ROW_ID,)).fetchone()
        config: dict[str, Any] = (
            _row_to_config(row) if row is not None
            else {"cadence": DEFAULT_CADENCE, "last_auto_sync_at": 0})
        if not _due(config, now):
            conn.rollback()
            return str(config["cadence"]), False
        last = int(config.get("last_auto_sync_at") or 0)
        cur = conn.execute(
            "UPDATE connector_auto_sync SET last_auto_sync_at = ?, "
            "last_auto_sync_count = last_auto_sync_count + 1, updated_at = ? "
            "WHERE id = ? AND last_auto_sync_at = ?",
            (now, now, ROW_ID, last))
        changed = cur.rowcount
        if not isinstance(changed, int) or changed != 1:
            # Somebody else claimed this moment: this tick does nothing.
            conn.rollback()
            return str(config["cadence"]), False
        conn.commit()
        return str(config["cadence"]), True
    except Exception as e:
        log.warning("the automatic sync could not be claimed: %s: %s",
                    type(e).__name__, e)
        try:
            conn.rollback()
        except Exception:
            pass
        return DEFAULT_CADENCE, False
    finally:
        conn.close()


def _connected_token_connectors() -> list[str]:
    """The token connectors that are connected and read-only.

    Only the token connectors of the kit: they are the ones whose sync is
    a read-only ingestion into the vault, and the account of each one
    says whether it is connected and whether it may write.
    """
    from . import connector_store as store
    from .connectors_token import base
    out: list[str] = []
    try:
        connectors = base.all_connectors()
    except Exception as e:
        log.warning("the token connectors could not be listed: %s: %s",
                    type(e).__name__, e)
        return out
    for nc in connectors:
        try:
            account = store.get_account(nc.id)
        except Exception as e:
            log.warning("the account of %s could not be read: %s: %s",
                        nc.id, type(e).__name__, e)
            continue
        if str(account.get("status") or "") != "connected":
            continue
        if str(account.get("permission") or "read") != "read":
            continue
        out.append(nc.id)
    return out


def _sync_one(connector_id: str) -> Any:
    """Sync one token connector: the read-only ingestion into the vault."""
    from .connectors_token import base
    return base.run_sync(connector_id)


def run_due_auto_sync(now_ts: float | None = None,
                      sync_fn: Callable[[str], Any] | None = None) -> dict[str, Any]:
    """Sync the connected token connectors when the cadence says so.

    ``sync_fn`` is the function that syncs one connector (it takes the id
    of the connector and answers whatever it wants). It is a parameter so
    the tests can put a fake in there; the default is the sync of the kit
    of the token connectors.

    The answer says what happened:

    * ``ran`` -- whether an automatic sync happened at all;
    * ``synced`` -- the connectors that were synced;
    * ``failed`` -- the ones that were not, each with the name of the
      failure (never its text: a provider could echo a secret back);
    * ``last_auto_sync_at`` / ``last_auto_sync_count`` -- the schedule
      after the run.

    One connector that fails never stops the others: every connector is
    synced inside its own ``try``.
    """
    now = _now(now_ts)
    cadence, claimed = _claim(now)
    if not claimed:
        config = get_auto_sync_config()
        return {"ok": True, "ran": False, "reason": "not_due",
                "cadence": cadence,
                "last_auto_sync_at": int(config.get("last_auto_sync_at") or 0),
                "last_auto_sync_count": int(config.get("last_auto_sync_count") or 0),
                "synced": [], "failed": [], "count": 0}
    sync = sync_fn if sync_fn is not None else _sync_one
    synced: list[str] = []
    failed: list[dict] = []
    for connector_id in _connected_token_connectors():
        try:
            sync(connector_id)
            synced.append(connector_id)
        except Exception as e:
            # A connector that fails is a connector that failed: the rest
            # of the work goes on.
            log.warning("the automatic sync of %s failed: %s: %s",
                        connector_id, type(e).__name__, e)
            failed.append({"connector": connector_id, "error": type(e).__name__})
    config = get_auto_sync_config()
    return {"ok": True, "ran": True, "reason": "ran",
            "cadence": cadence,
            "last_auto_sync_at": int(config.get("last_auto_sync_at") or now),
            "last_auto_sync_count": int(config.get("last_auto_sync_count") or 0),
            "synced": synced, "failed": failed, "count": len(synced)}
