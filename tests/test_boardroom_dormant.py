"""A seat that says it works but has done nothing for a week is dormant.

The panel must not show a chair as "working" when the seat has been silent
for weeks: the stored status stays as it is, the panel shows "dormant" and
carries the stored value next to it.

The team in the fixtures is fictional on purpose (``northwind``): no name of
the team is used here, and no real path.
"""
from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from ops_dashboard import boardroom, boardroom_roles
from ops_dashboard import db as dbmod


@pytest.fixture()
def boardroom_db(tmp_path, monkeypatch):
    """A database with a team the new seats belong to."""
    monkeypatch.setattr(dbmod, "DB_PATH", tmp_path / "boardroom.db")
    dbmod.init_db()
    team = dbmod.create_team("northwind", "Northwind")
    return SimpleNamespace(team=team)


def _seat(name: str = "Northwind CEO") -> int:
    """A seat of the fictional team, and its id."""
    row = boardroom.create_ceo(
        name=name, project_slug="northwind", persona_summary="runs the shop")
    return int(row["id"])


def _set_state(member_id: int, status: str, last_active_at: int | None) -> None:
    """Store a status and a last activity for a seat."""
    with dbmod.get_connection() as conn:
        conn.execute(
            "UPDATE team_members SET status = ?, last_active_at = ? WHERE id = ?",
            (status, last_active_at, member_id),
        )
        conn.commit()


def _add_message(member_id: int, created_at: int) -> None:
    """A message the seat sent, so it did do something."""
    with dbmod.get_connection() as conn:
        conn.execute(
            "INSERT INTO ceo_messages (member_id, role, content, created_at) "
            "VALUES (?, 'ceo', 'on it', ?)",
            (member_id, created_at),
        )
        conn.commit()


def test_a_working_seat_that_did_nothing_for_a_month_is_dormant(boardroom_db):
    """The panel tells the truth; the stored status is kept next to it."""
    member_id = _seat()
    _set_state(member_id, "working", int(time.time()) - 30 * 86400)

    item = next(i for i in boardroom.inbox()["items"] if i["id"] == member_id)
    assert item["status"] == "dormant"
    assert item["stored_status"] == "working"
    assert item["status_icon"] == "💤"
    assert item["status_label"] == "dormant"

    row = next(d for d in boardroom.directory()["items"] if d["id"] == member_id)
    assert row["status"] == "dormant"
    assert row["stored_status"] == "working"


def test_a_working_seat_that_worked_an_hour_ago_is_working(boardroom_db):
    """A seat that did something recently keeps its status."""
    member_id = _seat()
    _set_state(member_id, "working", int(time.time()) - 3600)

    item = next(i for i in boardroom.inbox()["items"] if i["id"] == member_id)
    assert item["status"] == "working"
    assert item["stored_status"] == "working"

    row = next(d for d in boardroom.directory()["items"] if d["id"] == member_id)
    assert row["status"] == "working"


def test_only_busy_statuses_become_dormant(boardroom_db):
    """A blocked seat is blocked, however long it has been waiting."""
    member_id = _seat()
    _set_state(member_id, "blocked", int(time.time()) - 30 * 86400)

    item = next(i for i in boardroom.inbox()["items"] if i["id"] == member_id)
    assert item["status"] == "blocked"
    assert item["stored_status"] == "blocked"

    row = next(d for d in boardroom.directory()["items"] if d["id"] == member_id)
    assert row["status"] == "blocked"


def test_a_message_an_hour_ago_keeps_the_seat_working(boardroom_db):
    """The seat spoke an hour ago: it is not dormant."""
    member_id = _seat()
    _set_state(member_id, "working", int(time.time()) - 30 * 86400)
    _add_message(member_id, int(time.time()) - 3600)

    item = next(i for i in boardroom.inbox()["items"] if i["id"] == member_id)
    assert item["status"] == "working"
    assert item["stored_status"] == "working"


def test_effective_status_of_a_seat_that_never_did_anything():
    """A busy status with no activity at all is dormant."""
    assert boardroom_roles.effective_status("active", None, None, now=1_000_000) == "dormant"
    assert boardroom_roles.effective_status("idle", None, now=1_000_000) == "idle"
