"""The Portfolio of the Boardroom lists every business of the registry.

``/api/boardroom/portfolio`` used to read the table ``teams``, so a project
of the registry without a team was invisible to the Boardroom (the main
business of the owner among them). Now the portfolio lists the registry
first -- with or without a team -- and the teams that are not in the registry
after it.

The names in the fixtures are fictional on purpose (``acme``, ``northwind``,
``lab``): no real business is written here.
"""
from __future__ import annotations

import pytest

from ops_dashboard import boardroom
from ops_dashboard import db as dbmod
from ops_dashboard import projects as projects_mod
from ops_dashboard.projects import Project


def _row(rows, key):
    """The row of that key, or None."""
    for r in rows:
        if r["key"] == key:
            return r
    return None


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
    monkeypatch.setattr(projects_mod, "PROJECTS", [
        Project(key="acme", name="Acme", aliases=[]),
        Project(key="northwind", name="Northwind", aliases=[]),
    ])
    return None


def test_the_registry_comes_first_and_the_team_that_is_not_in_it_follows(portfolio_db):
    """Acme (no team), Northwind (with a team), Lab (a team of no registry)."""
    data = boardroom.portfolio()
    assert [p["key"] for p in data["projects"]] == ["acme", "northwind", "lab"]


def test_a_business_of_the_registry_without_a_team_is_listed(portfolio_db):
    """The business of the owner: in the registry, without a team."""
    rows = boardroom.portfolio()["projects"]
    acme = _row(rows, "acme")
    assert acme is not None
    assert acme["registered"] is True
    assert acme["has_team"] is False
    assert acme["team_id"] is None
    assert acme["age_days"] is None
    assert acme["ceo"] is None
    assert acme["name"] == "Acme"


def test_a_team_that_is_not_in_the_registry_is_listed_as_not_registered(portfolio_db):
    """A team the registry does not know is still a business of the panel."""
    rows = boardroom.portfolio()["projects"]
    lab = _row(rows, "lab")
    assert lab is not None
    assert lab["registered"] is False
    assert lab["has_team"] is True
    assert lab["team_id"] is not None
    assert lab["name"] == "Lab"
    assert isinstance(lab["age_days"], int)


def test_the_counters_know_the_businesses_without_a_ceo(portfolio_db):
    """Three businesses, none of them with a CEO yet."""
    kpis = boardroom.portfolio()["kpis"]
    assert kpis["projects_total"] == 3
    assert kpis["projects_without_ceo"] == 3
