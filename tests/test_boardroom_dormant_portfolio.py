"""A CEO that says it is working but does nothing is shown dormant.

The Inbox and the directory of the Boardroom already tell the truth: a busy
CEO (working, active, thinking) with no activity for a week is shown as
"dormant" (``boardroom_roles.effective_status``). The portfolio and the
daily recap used to show the STORED status instead, so a CEO that had been
idle for months still looked "working" there.

These tests are the fixture of the portfolio registry (``acme`` and friends,
fictional on purpose) with a CEO of its own: asleep for a week, awake today,
and asleep again in the recap.
"""
from __future__ import annotations

import time

import pytest

from ops_dashboard import boardroom
from ops_dashboard import db as dbmod
from ops_dashboard import projects as projects_mod
from ops_dashboard.projects import Project

DAY = 86400


@pytest.fixture()
def portfolio_db(tmp_path, monkeypatch):
    """A database with a chairman team, a team of the registry and a team
    that is not in the registry; and a registry of two projects."""
    monkeypatch.setattr(dbmod, "DB_PATH", tmp_path / "portfolio.db")
    dbmod.init_db()
    # The chairman team is the first team created: the portfolio leaves it out.
    dbmod.create_team("holding", "Holding")
    dbmod.create_team("northwind", "Northwind")
    dbmod.create_team("lab", "Lab")
    if not dbmod.list_teams() or not any(t["key"] == "acme" for t in dbmod.list_teams()):
        dbmod.create_team("acme", "Acme Shop", type="mixed")
    monkeypatch.setattr(projects_mod, "PROJECTS", [
        Project(key="acme", name="Acme", aliases=[]),
        Project(key="northwind", name="Northwind", aliases=[]),
    ])
    return None


@pytest.fixture()
def acme_ceo(portfolio_db):
    """The CEO of the business of the registry: Acme CEO."""
    return boardroom.create_ceo(name="Acme CEO", project_slug="acme",
                                persona_summary="runs the shop")


def _sleep(ceo_id: int, days: int) -> None:
    """The CEO says it is working; its last activity was ``days`` ago."""
    last = int(time.time()) - days * DAY
    with dbmod.get_connection() as conn:
        conn.execute(
            "UPDATE team_members SET status = 'working', last_active_at = ? WHERE id = ?",
            (last, ceo_id),
        )
        conn.commit()


def _acme_row():
    """The row of the business of the registry in the portfolio."""
    rows = boardroom.portfolio()["projects"]
    return next((r for r in rows if r["key"] == "acme"), None)


def test_a_ceo_asleep_for_a_week_is_dormant_in_the_portfolio(acme_ceo):
    """It says it is working, but it has done nothing for eight days."""
    _sleep(acme_ceo["id"], 8)
    ceo = (_acme_row() or {}).get("ceo") or {}
    assert ceo.get("status") == "dormant"
    assert ceo.get("stored_status") == "working"


def test_a_ceo_with_a_message_today_is_working(acme_ceo):
    """It spoke today: the panel shows it as working."""
    _sleep(acme_ceo["id"], 8)
    with dbmod.get_connection() as conn:
        conn.execute(
            "INSERT INTO ceo_messages (member_id, role, content, created_at) "
            "VALUES (?, 'chairman', 'hello', ?)",
            (acme_ceo["id"], int(time.time())),
        )
        conn.commit()
    ceo = (_acme_row() or {}).get("ceo") or {}
    assert ceo.get("status") == "working"


def test_the_recap_shows_the_dormant_ceo(acme_ceo):
    """The daily recap tells the truth too."""
    _sleep(acme_ceo["id"], 8)
    ceos = boardroom._recap_payload()["ceos"]
    row = next((c for c in ceos if c.get("id") == acme_ceo["id"]), None)
    assert row is not None
    assert row.get("status") == "dormant"
