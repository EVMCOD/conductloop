"""The morning briefing says how the goals of each business stand and what their work came to.

The chain of plan step 5 ends with the owner: a goal turns into tasks, the
tasks run by themselves, and the next morning the briefing says where each
goal is and which of its tasks were done, wait for the owner or failed.

The businesses of the fixtures are fictional on purpose (``acme``,
``northwind``): no real business is written here.
"""
from __future__ import annotations

import itertools
import time
from datetime import date

import pytest

from ops_dashboard import briefing, business_goals, db_revenue
from ops_dashboard import db as dbmod
from ops_dashboard import projects as projects_mod
from ops_dashboard.projects import Project

_IDS = itertools.count(1)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(tmp_path / "b.db"))
    monkeypatch.setenv("OPS_VAULT_ROOT", str(tmp_path / "vault"))
    (tmp_path / "vault").mkdir()
    monkeypatch.setattr(dbmod, "DB_PATH", tmp_path / "b.db")
    dbmod.init_db()
    monkeypatch.setattr(projects_mod, "PROJECTS", [
        Project(key="acme", name="Acme", aliases=[]),
        Project(key="northwind", name="Northwind", aliases=[]),
    ])
    monkeypatch.setattr("ops_dashboard.i18n.current_locale", lambda: "en")
    return monkeypatch


def _money(key: str, cents: int) -> None:
    source_id = db_revenue.add_revenue_source(key + " stripe", "stripe", key)
    db_revenue.insert_revenue_event(
        source_id=source_id, source_type="stripe", project_key=key,
        external_id=key + "-" + str(next(_IDS)), event_type="payment_succeeded", amount_cents=cents,
        currency="eur", status="succeeded", occurred_at=int(time.time() - 86400))


def test_the_briefing_says_where_each_goal_stands(env):
    business_goals.set_goal("acme", "revenue_7d", 50000)
    _money("acme", 32000)
    business_goals.set_goal("northwind", "sessions_7d", 100)      # no GA4 property: no data
    text = briefing.compose(date.today())
    assert "**Your goals:**" in text
    assert "  - Acme — Revenue, last 7 days: 320 of 500 (behind)" in text
    assert "  - Northwind — Sessions, last 7 days: — of 100 (no data)" in text


def test_the_briefing_says_what_the_work_came_to_since_yesterday(env):
    business_goals.set_goal("acme", "revenue_7d", 50000)
    _money("acme", 32000)
    research, offer = business_goals.plan_work("acme")
    dbmod.update_task(research["task_id"], status="done")
    dbmod.update_task(offer["task_id"], status="needs_approval")
    text = briefing.compose(date.today())
    assert "  - Done since yesterday: " + research["title"] in text
    assert "  - Waiting for you: " + offer["title"] in text


def test_work_that_finished_days_ago_is_not_told_again(env):
    business_goals.set_goal("acme", "revenue_7d", 50000)
    _money("acme", 32000)
    research, _offer = business_goals.plan_work("acme")
    dbmod.update_task(research["task_id"], status="error")
    with dbmod.get_connection() as conn:
        conn.execute("UPDATE tasks SET updated_at = ? WHERE id = ?",
                     (int(time.time()) - 3 * 86400, research["task_id"]))
        conn.commit()
    text = briefing.compose(date.today())
    assert "Failed: " not in text
    assert "Acme — Revenue, last 7 days: 320 of 500 (behind)" in text


def test_no_goal_says_nothing(env):
    assert "Your goals" not in briefing.compose(date.today())


def test_the_goals_are_told_in_the_language_of_the_owner(env):
    env.setattr("ops_dashboard.i18n.current_locale", lambda: "es")
    business_goals.set_goal("acme", "revenue_7d", 50000)
    _money("acme", 32000)
    research, _offer = business_goals.plan_work("acme")
    dbmod.update_task(research["task_id"], status="error")
    text = briefing.compose(date.today())
    assert "**Tus objetivos:**" in text
    assert "  - Acme — Ingresos, últimos 7 días: 320 de 500 (por detrás)" in text
    assert "  - Falló: " + research["title"] in text
