"""An agent reads the numbers of its business before it says anything about them.

The tasks of a goal ask an agent to compare this week with the last one. The
agent had no tool that read the traffic, the Google search or the payments of
a business, so it could only guess. ``business_numbers`` reads them, in two
windows, with the rules of the goals, and says what is not there.

The businesses of the fixtures are fictional on purpose (``acme``,
``northwind``): no real business is written here.
"""
from __future__ import annotations

import datetime as dt
import time

import pytest

from ops_dashboard import business_goals, db_ga, db_gsc, db_revenue, tools
from ops_dashboard import db as dbmod
from ops_dashboard import projects as projects_mod
from ops_dashboard.projects import Project


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(tmp_path / "n.db"))
    monkeypatch.setattr(dbmod, "DB_PATH", tmp_path / "n.db")
    dbmod.init_db()
    monkeypatch.setattr(projects_mod, "PROJECTS", [
        Project(key="acme", name="Acme", aliases=[]),
        Project(key="northwind", name="Northwind", aliases=[]),
    ])
    return monkeypatch


def _day(ago: int) -> str:
    return (dt.datetime.now(dt.UTC).date() - dt.timedelta(days=ago)).isoformat()


def _traffic(key: str, sessions_by_days_ago: dict[int, int]) -> None:
    site_id = db_ga.add_ga_site(property_id="properties/" + key, display_name=key, project_key=key)
    for ago, sessions in sessions_by_days_ago.items():
        db_ga.upsert_ga_metrics_daily(site_id=site_id, property_id="properties/" + key,
                                      project_key=key, date=_day(ago), users=sessions,
                                      sessions=sessions, page_views=2 * sessions,
                                      source_organic=sessions // 2, source_direct=sessions - sessions // 2)


def _numbers(**args) -> dict:
    out = tools.call("business_numbers", args)
    assert out["ok"], out
    return out["result"]


def test_the_traffic_of_this_week_and_the_one_before_is_read_with_the_rule_of_the_goal(env):
    _traffic("acme", {ago: 100 for ago in range(1, 8)} | {ago: 300 for ago in range(8, 15)})
    business_goals.set_goal("acme", "sessions_7d", 1000)

    got = _numbers(project="acme", days=7)

    assert got["traffic"]["last"]["sessions"] == 700
    assert got["traffic"]["previous"]["sessions"] == 2100
    assert got["traffic"]["last"]["channels"]["organic"] == 350
    assert got["traffic"]["previous"]["channels"]["direct"] == 1050
    assert got["traffic"]["last"]["channels"]["other"] == 0
    # The agent and the goal of its business read the same number.
    assert business_goals.current_value("acme", "sessions_7d") == got["traffic"]["last"]["sessions"]


def test_the_sessions_in_no_channel_are_counted_as_other(env):
    site_id = db_ga.add_ga_site(property_id="properties/acme", display_name="acme", project_key="acme")
    db_ga.upsert_ga_metrics_daily(site_id=site_id, property_id="properties/acme", project_key="acme",
                                  date=_day(1), sessions=100, source_organic=30, source_direct=50)

    channels = _numbers(project="acme")["traffic"]["last"]["channels"]

    assert channels["other"] == 20
    assert sum(channels.values()) == 100


def test_only_the_numbers_of_the_business_asked_for_are_read(env):
    _traffic("acme", {1: 100})
    _traffic("northwind", {1: 9000})

    assert _numbers(project="acme")["traffic"]["last"]["sessions"] == 100


def test_the_payments_are_counted_by_currency_in_their_window(env):
    source_id = db_revenue.add_revenue_source("acme stripe", "stripe", "acme")
    now = int(time.time())
    for i, (ago_hours, cents, currency) in enumerate([(2, 5000, "eur"), (30, 2500, "eur"),
                                                       (50, 1000, "usd"), (24 * 9, 7000, "eur")]):
        db_revenue.insert_revenue_event(
            source_id=source_id, source_type="stripe", project_key="acme",
            external_id="acme-" + str(i), event_type="payment_succeeded", amount_cents=cents,
            currency=currency, status="succeeded", occurred_at=now - ago_hours * 3600)
    db_revenue.insert_revenue_event(
        source_id=source_id, source_type="stripe", project_key="acme", external_id="acme-refund",
        event_type="refund", amount_cents=9999, currency="eur", status="succeeded",
        occurred_at=now - 3600)

    got = _numbers(project="acme", days=7)

    assert got["payments"]["last"] == {"count": 3, "cents_by_currency": {"eur": 7500, "usd": 1000}}
    assert got["payments"]["previous"] == {"count": 1, "cents_by_currency": {"eur": 7000}}


def test_the_google_search_of_both_windows_is_read(env):
    site_id = db_gsc.add_gsc_site(site_url="https://acme.example/", display_name="acme", project_key="acme")
    for ago, clicks, position in [(1, 10, 4.0), (2, 20, 6.0), (9, 5, 12.0)]:
        db_gsc.upsert_gsc_metrics_daily(site_id=site_id, site_url="https://acme.example/",
                                        project_key="acme", date=_day(ago), clicks=clicks,
                                        impressions=10 * clicks, position=position)

    got = _numbers(project="acme", days=7)

    assert got["search"]["last"] == {"clicks": 30, "impressions": 300, "position": 5.0}
    assert got["search"]["previous"] == {"clicks": 5, "impressions": 50, "position": 12.0}


def test_what_is_not_connected_or_not_kept_is_said_and_not_made_up(env):
    got = _numbers(project="acme")

    assert got["traffic"] is None and got["search"] is None and got["payments"] is None
    said = " ".join(got["missing"])
    assert "page by page" in said
    assert "no GA4 property" in said
    assert "no Search Console site" in said
    assert "no payment source" in said


def test_a_business_nobody_knows_or_a_bad_window_is_a_refusal_and_the_window_is_capped(env):
    assert tools.call("business_numbers", {"project": "nowhere"}) == {
        "ok": False, "error": "unknown project: nowhere"}
    assert tools.call("business_numbers", {}) == {"ok": False, "error": "project is required"}
    assert tools.call("business_numbers", {"project": "acme", "days": "many"})["ok"] is False
    assert _numbers(project="acme", days=400)["days"] == 28


def test_every_agent_is_offered_the_tool():
    names = [t["name"] for t in tools.tools_for_anthropic()]
    assert "business_numbers" in names
    assert "business_numbers" in [t["function"]["name"] for t in tools.tools_for_openai()]
