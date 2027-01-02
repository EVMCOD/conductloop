"""How far the owner trusts a write of an agent: the confirmations in a row (plan step 6).

A write of a connector (send an email, post a message) never runs on its own:
it waits until the owner confirms it (``connector_actions.confirm``). Every
decision of the owner is counted here, per seat that asked for it, connector
and action: a confirmation adds one to the streak, a rejection puts it back to
zero. After ``TRUST_AFTER`` confirmations in a row the write is *eligible*: the
app may offer the owner to let it go alone.

This module counts and offers. It never lets anything go alone by itself:
``auto`` is the owner's own switch (``set_auto``), it can only be turned on
for an eligible write, a rejection turns it off, and the owner's switch for
all of it (``set_paused``: "nothing goes alone") puts every write back to
asking, without losing the streaks.

The seat is the agent whose turn asked for the write: a task of the
orchestrator runs as its ``agent_member_id``, an agent woken by a trigger as
itself, a CEO answering the chairman as the CEO (``connector_tools.acting_as``).
The owner, or a turn of nobody in particular, is seat 0. ``seats`` gives the
name and the role of a seat, so the owner reads "Ana (writer)" and not a number.
"""
from __future__ import annotations

import time
from collections.abc import Iterable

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


def set_auto(requested_by: int | None, connector_id: str, action: str, on: bool,
             *, now: float | None = None) -> dict:
    """The owner's switch of one key: let the write go alone, or ask again.

    Turning it on needs ``TRUST_AFTER`` confirmations in a row; turning it off
    is always allowed and keeps the streak. Raises ValueError when the key is
    not eligible.
    """
    row = get(requested_by, connector_id, action)
    if on and (row is None or row["streak"] < TRUST_AFTER):
        raise ValueError("not eligible: it needs " + str(TRUST_AFTER) + " confirmations in a row")
    if row is None:
        return {}
    with db.get_connection() as conn:
        conn.execute(
            "UPDATE action_trust SET auto = ?, updated_at = ?"
            " WHERE requested_by = ? AND connector_id = ? AND action = ?",
            (1 if on else 0, int(time.time() if now is None else now), _who(requested_by), connector_id, action),
        )
        conn.commit()
    return get(requested_by, connector_id, action) or {}


def paused() -> bool:
    """Whether the owner's switch for all of it says "nothing goes alone"."""
    with db.get_connection() as conn:
        row = conn.execute("SELECT paused FROM action_trust_switch WHERE id = 1").fetchone()
    return bool(row and row["paused"])


def set_paused(on: bool, *, now: float | None = None) -> bool:
    """Turn "nothing goes alone" on or off. Returns the new value."""
    ts = int(time.time() if now is None else now)
    with db.get_connection() as conn:
        conn.execute(
            "INSERT INTO action_trust_switch (id, paused, updated_at) VALUES (1, ?, ?)"
            " ON CONFLICT(id) DO UPDATE SET paused = excluded.paused, updated_at = excluded.updated_at",
            (1 if on else 0, ts),
        )
        conn.commit()
    return paused()


def goes_alone(requested_by: int | None, connector_id: str, action: str) -> bool:
    """Whether a write of this key runs without asking: its switch on, and not paused."""
    row = get(requested_by, connector_id, action)
    return bool(row and row["auto"]) and not paused()


def get(requested_by: int | None, connector_id: str, action: str) -> dict | None:
    """The standing of one key, or None when the owner never decided on it."""
    with db.get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM action_trust WHERE requested_by = ? AND connector_id = ? AND action = ?",
            (_who(requested_by), connector_id, action),
        ).fetchone()
    return _view(dict(row)) if row else None


def seats(ids: Iterable[int | None]) -> dict[int, dict]:
    """The name and the role of the seats that asked, by id.

    Seat 0 (the owner, or nobody in particular) is not a member. A seat that
    was deleted is missing: the caller shows its number.
    """
    wanted = sorted({int(i) for i in ids if i})
    if not wanted:
        return {}
    marks = ",".join("?" for _ in wanted)
    with db.get_connection() as conn:
        rows = conn.execute(
            f"SELECT id, name, role FROM team_members WHERE id IN ({marks})",  # noqa: S608 - fixed placeholders
            wanted,
        ).fetchall()
    return {int(r["id"]): {"name": str(r["name"] or ""), "role": str(r["role"] or "")} for r in rows}


def with_seat(item: dict, known: dict[int, dict]) -> dict:
    """An item with ``requested_by``, plus the name and the role of that seat."""
    seat = known.get(int(item.get("requested_by") or 0)) or {}
    return item | {"seat_name": seat.get("name") or None, "seat_role": seat.get("role") or None}


def standing() -> list[dict]:
    """Every key the owner decided on, the longest streaks first, with who asked."""
    with db.get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM action_trust ORDER BY streak DESC, updated_at DESC, id"
        ).fetchall()
    views = [_view(dict(r)) for r in rows]
    known = seats(v["requested_by"] for v in views)
    return [with_seat(v, known) for v in views]
