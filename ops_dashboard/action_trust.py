"""How far the owner trusts a write of an agent: the confirmations in a row (plan step 6).

A write of a connector (send an email, post a message) never runs on its own:
it waits until the owner confirms it (``connector_actions.confirm``). Every
decision of the owner is counted here, per seat that asked for it, connector
and action: a confirmation adds one to the streak, a rejection puts it back to
zero. After ``TRUST_AFTER`` confirmations in a row the write is *eligible*: the
app may offer the owner to let it go alone.

This module only counts and offers. It never lets anything go alone by itself:
``auto`` is the owner's own switch, and nothing here turns it on.
"""
from __future__ import annotations

import time

from . import db

# The confirmations in a row after which the app offers to let a write go alone.
TRUST_AFTER = 3
DECISIONS = ("confirmed", "rejected")


def _who(requested_by: int | None) -> int:
    """The seat of a key: the member that asked, or 0 for nobody in particular."""
    return int(requested_by or 0)


def record(requested_by: int | None, connector_id: str, action: str, decision: str,
           *, now: float | None = None) -> dict:
    """Count a decision of the owner on a write: confirmed adds one, rejected resets.

    A rejection also turns ``auto`` off: a write the owner said no to asks
    again. Returns the standing of the key after the decision.
    """
    if decision not in DECISIONS:
        raise ValueError("decision must be one of " + ", ".join(DECISIONS))
    who = _who(requested_by)
    ts = int(time.time() if now is None else now)
    with db.get_connection() as conn:
        row = conn.execute(
            "SELECT streak FROM action_trust WHERE requested_by = ? AND connector_id = ? AND action = ?",
            (who, connector_id, action),
        ).fetchone()
        streak = (int(row["streak"]) if row else 0) + 1 if decision == "confirmed" else 0
        if row is None:
            conn.execute(
                "INSERT INTO action_trust (requested_by, connector_id, action, streak, auto, last_decision,"
                " updated_at) VALUES (?, ?, ?, ?, 0, ?, ?)",
                (who, connector_id, action, streak, decision, ts),
            )
        elif decision == "confirmed":
            conn.execute(
                "UPDATE action_trust SET streak = ?, last_decision = ?, updated_at = ?"
                " WHERE requested_by = ? AND connector_id = ? AND action = ?",
                (streak, decision, ts, who, connector_id, action),
            )
        else:
            conn.execute(
                "UPDATE action_trust SET streak = 0, auto = 0, last_decision = ?, updated_at = ?"
                " WHERE requested_by = ? AND connector_id = ? AND action = ?",
                (decision, ts, who, connector_id, action),
            )
        conn.commit()
    return get(requested_by, connector_id, action) or {}


def _view(row: dict) -> dict:
    streak = int(row["streak"])
    auto = bool(row["auto"])
    return {
        "requested_by": int(row["requested_by"]),
        "connector_id": row["connector_id"],
        "action": row["action"],
        "streak": streak,
        "auto": auto,
        "last_decision": row["last_decision"],
        "updated_at": int(row["updated_at"]),
        "eligible": streak >= TRUST_AFTER and not auto,
    }


def get(requested_by: int | None, connector_id: str, action: str) -> dict | None:
    """The standing of one key, or None when the owner never decided on it."""
    with db.get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM action_trust WHERE requested_by = ? AND connector_id = ? AND action = ?",
            (_who(requested_by), connector_id, action),
        ).fetchone()
    return _view(dict(row)) if row else None


def standing() -> list[dict]:
    """Every key the owner decided on, the longest streaks first."""
    with db.get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM action_trust ORDER BY streak DESC, updated_at DESC, id"
        ).fetchall()
    return [_view(dict(r)) for r in rows]
