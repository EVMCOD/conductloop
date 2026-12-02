"""The blocks of numbers a question asks for, in their own module.

Some questions are not about the notes but about the numbers: how much money
came in, how much traffic the site had, how many errors Sentry saw, what
looked wrong lately. For those the brain reads the database and puts a tight
summary in front of the prompt, so the answer is about the business and not
only about what the vault happens to say.

That piece used to live inside brain.py, next to the provider plumbing. It is
now ops_dashboard/brain_context.py, and brain.py re-exports the names it had
— this file pins both halves of that move:

* the behaviour (which question asks for which block, and what the block
  says), and
* the compatibility of the re-exports, so no caller has to change.

Everything in here is generic on purpose: two imaginary projects (alex and
northwind), numbers that were made up, and no person.
"""
from __future__ import annotations

import datetime as dt
import time

import pytest

from ops_dashboard import brain, brain_context, db

# The months the brain knows by name. The question is asked in the language
# the user speaks, and the block reads the month out of it.
_MONTHS = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
           "agosto", "septiembre", "octubre", "noviembre", "diciembre")


def _this_month() -> tuple[int, int, str]:
    """The year, the number and the name of the month that is going on."""
    now = time.gmtime()
    return now.tm_year, now.tm_mon, _MONTHS[now.tm_mon - 1]


# ── the move itself ───────────────────────────────────────────────────────

def test_the_blocks_live_in_their_own_module():
    assert brain._build_revenue_context is brain_context._build_revenue_context
    assert brain._build_ga_context is brain_context._build_ga_context
    assert brain._build_sentry_context is brain_context._build_sentry_context
    assert brain._build_anomaly_context is brain_context._build_anomaly_context


def test_brain_still_answers_to_the_names_it_always_had():
    # The routes and the team chat reach for brain._build_revenue_context:
    # those names are part of the app's surface.
    for name in ("_build_revenue_context", "_build_ga_context",
                 "_build_sentry_context", "_build_anomaly_context",
                 "REVENUE_KEYWORDS", "GA_KEYWORDS", "SENTRY_KEYWORDS",
                 "ANOMALY_KEYWORDS"):
        assert hasattr(brain, name), name


def test_the_brain_asks_with_the_blocks_of_the_module():
    # brain.ask() goes through the re-exported names on purpose: a caller that
    # swaps brain._build_revenue_context has to be heard. If ask() called the
    # module directly, it would not be.
    assert brain.ask.__globals__["_build_revenue_context"] is brain_context._build_revenue_context
    assert brain.ask.__globals__["REVENUE_KEYWORDS"] is brain_context.REVENUE_KEYWORDS


# ── which question asks for which block ───────────────────────────────────

@pytest.mark.parametrize("question", [
    "how much revenue did northwind make?",
    "la facturacion de mayo",
    "any mrr?",
])
def test_a_question_about_money_asks_for_the_revenue_block(question):
    assert brain_context.REVENUE_KEYWORDS.search(question)


def test_a_question_about_traffic_does_not_ask_for_the_revenue_block():
    assert not brain_context.REVENUE_KEYWORDS.search("how many page views did the site get?")


@pytest.mark.parametrize("question", [
    "how many page views did the site get?",
    "cuantas visitas hubo?",
    "the analytics of last month",
])
def test_a_question_about_traffic_asks_for_the_traffic_block(question):
    assert brain_context.GA_KEYWORDS.search(question)


def test_a_question_about_money_does_not_ask_for_the_traffic_block():
    assert not brain_context.GA_KEYWORDS.search("how much revenue came in?")


@pytest.mark.parametrize("question", [
    "any bugs in production?",
    "hay errores?",
    "how many crashes?",
])
def test_a_question_about_errors_asks_for_the_sentry_block(question):
    assert brain_context.SENTRY_KEYWORDS.search(question)


def test_a_question_about_traffic_does_not_ask_for_the_sentry_block():
    assert not brain_context.SENTRY_KEYWORDS.search("how much traffic did we get?")


@pytest.mark.parametrize("question", [
    "hay anomalias?",
    "cual es el spike?",
])
def test_a_question_about_anomalies_asks_for_the_anomaly_block(question):
    assert brain_context.ANOMALY_KEYWORDS.search(question)


def test_a_question_about_money_does_not_ask_for_the_anomaly_block():
    assert not brain_context.ANOMALY_KEYWORDS.search("how much revenue came in?")


# ── the numbers the blocks read ───────────────────────────────────────────

def _revenue_summary(**extra):
    """A revenue summary of two projects and one source."""
    summary = {
        "total_cents": 123456,
        "count": 3,
        "by_source": [{"source_type": "stripe", "total": 10000, "cnt": 2}],
        "by_project": [{"project_key": "alex", "total": 10000, "cnt": 2}],
        "by_type": [{"event_type": "subscription", "total": 10000, "cnt": 2}],
    }
    summary.update(extra)
    return summary


def _revenue_events():
    return [
        {"occurred_at": 1767225600, "source_type": "stripe", "project_key": "alex",
         "event_type": "subscription", "amount_cents": 5000, "status": "paid"},
    ]


def _ga_summary(users=1200):
    return {
        "totals": {
            "users": users,
            "sessions": 2400,
            "page_views": 3600,
            "avg_engagement_rate": 0.42,
            "avg_bounce_rate": 0.5,
            "avg_session_duration": 65.4,
        },
        "by_site": [{"display_name": "northwind", "users": 900, "sessions": 1800}],
    }


def _sentry_summary(total=4):
    return {
        "total": total,
        "by_level": [{"level": "error", "cnt": 3}, {"level": "warning", "cnt": 1}],
        "by_status": [],
        "by_project": [],
    }


def _sentry_issues():
    return [
        {"last_seen": 1767225600, "level": "error", "title": "Boom in the worker",
         "event_count": 12, "culprit": "worker.py"},
    ]


# ── the revenue block ─────────────────────────────────────────────────────

def test_the_revenue_block_says_the_total_and_the_breakdown(monkeypatch):
    monkeypatch.setattr(db, "revenue_summary", lambda **kw: _revenue_summary())
    monkeypatch.setattr(db, "list_revenue_events", lambda **kw: _revenue_events())
    block = brain_context._build_revenue_context("how much revenue?")
    assert "Revenue: €1,234.56 from 3 events" in block
    assert "by source: stripe=€100(2)" in block
    assert "by project: alex=€100(2)" in block
    assert "by event type: subscription=€100(2)" in block
    assert "2026-01-01 stripe alex subscription €+50.00 (paid)" in block


def test_the_revenue_block_is_empty_when_there_is_no_money(monkeypatch):
    monkeypatch.setattr(db, "revenue_summary",
                        lambda **kw: _revenue_summary(total_cents=0, count=0))
    assert brain_context._build_revenue_context("how much revenue?") == ""


def test_the_revenue_block_names_the_project_it_is_about(monkeypatch):
    monkeypatch.setattr(db, "revenue_summary", lambda **kw: _revenue_summary())
    monkeypatch.setattr(db, "list_revenue_events", lambda **kw: _revenue_events())
    block = brain_context._build_revenue_context("how much revenue?", project_key="northwind")
    assert "for project 'northwind'" in block


def test_the_revenue_block_asks_the_database_again_for_the_month(monkeypatch):
    asked = []

    def fake_summary(**kwargs):
        asked.append(kwargs)
        return _revenue_summary()

    monkeypatch.setattr(db, "revenue_summary", fake_summary)
    monkeypatch.setattr(db, "list_revenue_events", lambda **kw: _revenue_events())
    _, _, month = _this_month()
    block = brain_context._build_revenue_context(f"la facturacion de {month}")

    # The month in the question narrows the period: the summary is asked
    # again, with the window of that month.
    assert len(asked) == 2
    window = asked[1]
    assert window["since"] is not None
    assert window["until"] is not None
    assert 28 * 86400 <= window["until"] - window["since"] <= 31 * 86400
    # And the block says which month it is about.
    assert block.startswith(f"Revenue {time.gmtime(window['since']).tm_year}-"
                            f"{time.gmtime(window['since']).tm_mon:02d} ")


def test_a_broken_database_does_not_break_the_answer(monkeypatch):
    def boom(**kwargs):
        raise RuntimeError("the database is not there")

    monkeypatch.setattr(db, "revenue_summary", boom)
    block = brain_context._build_revenue_context("how much revenue?")
    assert block == "(revenue lookup failed: the database is not there)"


# ── the traffic block ─────────────────────────────────────────────────────

def test_the_traffic_block_says_the_totals_and_the_sites(monkeypatch):
    monkeypatch.setattr(db, "ga_summary", lambda **kw: _ga_summary())
    monkeypatch.setattr(db, "ga_daily_totals",
                        lambda **kw: [{"date": "2026-01-01", "users": 100, "sessions": 200}])
    block = brain_context._build_ga_context("how many page views?")
    assert "GA4 traffic (last 7d): 1,200 users, 2,400 sessions, 3,600 page views" in block
    assert "engagement 42%, bounce 50%, avg session 65s" in block
    assert "by site: northwind=900u/1,800s" in block
    assert "recent days: 01-01=100u" in block


def test_the_traffic_block_is_empty_when_there_was_no_traffic(monkeypatch):
    monkeypatch.setattr(db, "ga_summary", lambda **kw: _ga_summary(users=0))
    assert brain_context._build_ga_context("how many page views?") == ""


def test_the_traffic_block_asks_for_the_period_the_question_names(monkeypatch):
    asked = []
    monkeypatch.setattr(db, "ga_summary",
                        lambda **kw: asked.append(kw) or _ga_summary())
    monkeypatch.setattr(db, "ga_daily_totals", lambda **kw: [])
    block = brain_context._build_ga_context("how many page views in the last 30 days?")
    assert "GA4 traffic (last 30d)" in block
    # The window starts the day the question asks for.
    assert asked[0]["since"] == (dt.date.today() - dt.timedelta(days=30)).isoformat()


def test_the_traffic_block_asks_for_a_month_when_the_question_says_so(monkeypatch):
    asked = []
    monkeypatch.setattr(db, "ga_summary",
                        lambda **kw: asked.append(kw) or _ga_summary())
    monkeypatch.setattr(db, "ga_daily_totals", lambda **kw: [])
    block = brain_context._build_ga_context("the analytics of last month")
    assert "GA4 traffic (last 30d)" in block
    assert asked[0]["since"] == (dt.date.today() - dt.timedelta(days=30)).isoformat()


def test_the_traffic_block_names_the_project_it_is_about(monkeypatch):
    monkeypatch.setattr(db, "ga_summary", lambda **kw: _ga_summary())
    monkeypatch.setattr(db, "ga_daily_totals", lambda **kw: [])
    block = brain_context._build_ga_context("how many page views?", project_key="alex")
    assert "for project 'alex'" in block


def test_a_broken_database_does_not_break_the_traffic_block(monkeypatch):
    def boom(**kwargs):
        raise RuntimeError("the database is not there")

    monkeypatch.setattr(db, "ga_summary", boom)
    block = brain_context._build_ga_context("how many page views?")
    assert block == "(ga lookup failed: the database is not there)"


# ── the sentry block ──────────────────────────────────────────────────────

def test_the_sentry_block_says_the_issues_and_where_they_are(monkeypatch):
    monkeypatch.setattr(db, "sentry_summary", lambda **kw: _sentry_summary())
    monkeypatch.setattr(db, "list_sentry_issues", lambda **kw: _sentry_issues())
    block = brain_context._build_sentry_context("any bugs in production?")
    assert "Sentry issues (last 7d): 4 total" in block
    assert "by level: error=3, warning=1" in block
    assert "top unresolved issues:" in block
    assert "2026-01-01 [error] Boom in the worker (12 events, last in worker.py)" in block


def test_the_sentry_block_is_empty_when_nothing_broke(monkeypatch):
    monkeypatch.setattr(db, "sentry_summary", lambda **kw: _sentry_summary(total=0))
    assert brain_context._build_sentry_context("any bugs?") == ""


def test_the_sentry_block_asks_for_the_period_the_question_names(monkeypatch):
    asked = []
    monkeypatch.setattr(db, "sentry_summary",
                        lambda **kw: asked.append(kw) or _sentry_summary())
    monkeypatch.setattr(db, "list_sentry_issues", lambda **kw: _sentry_issues())
    block = brain_context._build_sentry_context("any bugs in the last 14 days?")
    assert "Sentry issues (last 14d)" in block
    # The window starts two weeks ago (the clock may have ticked meanwhile).
    assert abs(asked[0]["since"] - (int(time.time()) - 14 * 86400)) <= 2


def test_the_sentry_block_names_the_project_it_is_about(monkeypatch):
    monkeypatch.setattr(db, "sentry_summary", lambda **kw: _sentry_summary())
    monkeypatch.setattr(db, "list_sentry_issues", lambda **kw: _sentry_issues())
    block = brain_context._build_sentry_context("any bugs?", project_key="northwind")
    assert "for 'northwind'" in block


def test_a_broken_database_does_not_break_the_sentry_block(monkeypatch):
    def boom(**kwargs):
        raise RuntimeError("the database is not there")

    monkeypatch.setattr(db, "sentry_summary", boom)
    block = brain_context._build_sentry_context("any bugs?")
    assert block == "(sentry lookup failed: the database is not there)"


# ── the anomaly block ─────────────────────────────────────────────────────

def _anomalies(count=2):
    return {
        "anomalies": [
            {"severity": "high", "message": "revenue dropped in alex"},
            {"severity": "medium", "message": "traffic fell in northwind"},
        ][:count],
        "count": count,
        "by_severity": {"high": 1, "medium": 1},
    }


def test_the_anomaly_block_says_how_many_there_are(monkeypatch):
    from ops_dashboard.indexers import anomalies

    monkeypatch.setattr(anomalies, "detect_recent_anomalies", lambda: _anomalies())
    block = brain_context._build_anomaly_context("hay anomalias?")
    assert "Detected 2 anomalies (high: 1, medium: 1):" in block
    assert "🔴 revenue dropped in alex" in block
    assert "🟡 traffic fell in northwind" in block


def test_the_anomaly_block_is_empty_when_nothing_is_wrong(monkeypatch):
    from ops_dashboard.indexers import anomalies

    monkeypatch.setattr(anomalies, "detect_recent_anomalies", lambda: _anomalies(count=0))
    assert brain_context._build_anomaly_context("hay anomalias?") == ""


def test_a_broken_detector_does_not_break_the_answer(monkeypatch):
    from ops_dashboard.indexers import anomalies

    def boom():
        raise RuntimeError("the detector is not there")

    monkeypatch.setattr(anomalies, "detect_recent_anomalies", boom)
    block = brain_context._build_anomaly_context("hay anomalias?")
    assert block == "(anomaly lookup failed: the detector is not there)"
