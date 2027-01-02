"""The offline evals of the business exam (suite ``business-week``).

The exam asks, week after week, whether the product can run a business. This
is its first step: do the numbers of a business — its traffic and its money —
reach the Boardroom? The suite runs the REAL code of the product (the registry
of projects, the GA4 metrics, the revenue, the anomaly detector, the revenue
summary and the portfolio of the Boardroom) against a throwaway database, with
the network blocked and no keys.

What is checked here is not only that the suite passes, but that it FAILS when
the product breaks: a business whose money never reaches the Boardroom, or a
business that is not in the portfolio, must turn the suite red. A suite that
cannot fail is not a measurement.
"""
from __future__ import annotations

import json
from pathlib import Path

import yaml

from ops_dashboard.evals import runner

ROOT = Path(__file__).resolve().parent.parent
EVALS = ROOT / "evals"
CI = ROOT / ".github" / "workflows" / "ci.yml"


def _suite(name: str = "business-week"):
    return runner.discover(runner.default_evals_dir(), [name])[0]


def _run(suite=None):
    return runner.run([suite] if suite else [_suite()])


def _failed(rep) -> set[str]:
    return {c["key"] for c in rep["cases"] if not c["passed"]}


def test_the_suite_is_registered_like_the_others():
    """It is a suite of the repo: same place, same format, same discovery."""
    assert (EVALS / "business-week" / "evals.json").is_file()
    suites = runner.discover(runner.default_evals_dir())
    names = {s.name for s in suites}
    assert "business-week" in names
    suite = _suite()
    assert suite.target == "business.week"
    assert suite.target in runner.TARGETS
    assert len(suite.cases) == 22
    # The three numbers of the business block the CI.
    assert all(c.required for c in suite.cases)


def test_the_suite_covers_the_three_numbers_of_the_business():
    """One case per number: the traffic, the money and the one who runs it."""
    keys = {c.key for c in _suite().cases}
    assert keys == {"a-drop-in-traffic-is-seen", "the-money-reaches-the-boardroom",
                    "a-business-nobody-runs-is-visible", "the-drop-reaches-the-recap",
                    "a-ceo-asleep-for-a-week-is-dormant",
                    "a-ceo-that-worked-today-is-working",
                    "a-goal-says-how-far-the-week-is", "a-reached-goal-is-met",
                    "a-goal-without-data-is-not-behind",
                    "a-behind-goal-becomes-work", "a-met-goal-makes-no-work",
                    "the-goal-says-the-number-moved", "work-that-moved-nothing-is-flat",
                    "a-trusted-write-of-the-writer-goes-alone", "another-agent-still-asks",
                    "nothing-goes-alone-when-paused", "the-week-plans-the-work-by-itself",
                    "the-work-of-the-goals-runs-by-itself", "the-briefing-tells-what-the-goal-work-did",
                    "work-that-waits-for-the-owner-is-told", "an-agent-reads-the-numbers-of-its-business",
                    "work-that-answered-nothing-is-not-done"}


def test_the_business_of_the_case_is_fictional():
    """The exam never touches a real business: only Acme."""
    from ops_dashboard.evals import business

    assert business.PROJECT_KEY == "acme"
    assert business.PROJECT_NAME == "Acme Shop"


def test_the_suite_passes_offline():
    """The suite is green: the numbers of the business reach the Boardroom."""
    rep = _run()
    broken = {c["key"] for c in rep["cases"] if c["required"] and not c["passed"]}
    assert broken == set(), broken
    ok, problems, _ = runner.compare(rep, None)
    assert ok, problems


def test_the_exam_asks_no_model_and_no_network():
    """No provider, no key, no cassette: a provider that fails is never asked."""
    def _boom(*a, **k):
        raise AssertionError("the business exam must not call a provider")

    rep = runner.run([_suite()], provider_factory=_boom)
    broken = {c["key"] for c in rep["cases"] if c["required"] and not c["passed"]}
    assert broken == set(), broken
    assert not (EVALS / "business-week" / "cassettes").exists()


def test_a_business_without_money_fails_the_case(monkeypatch):
    """Break the money: the revenue of the shop never reaches the Boardroom."""
    from ops_dashboard import db_revenue

    monkeypatch.setattr(db_revenue, "insert_revenue_event", lambda **kw: None)
    rep = _run()
    assert "the-money-reaches-the-boardroom" in _failed(rep)


def test_a_business_that_is_not_in_the_portfolio_fails_the_case(monkeypatch):
    """Break the registry: the business nobody runs is not visible."""
    from ops_dashboard import boardroom

    monkeypatch.setattr(boardroom, "portfolio", lambda: {"projects": []})
    rep = _run()
    assert "a-business-nobody-runs-is-visible" in _failed(rep)


def test_a_portfolio_without_goals_fails_the_cases_of_the_goals(monkeypatch):
    """Break the goals: the portfolio never says where a goal stands."""
    from ops_dashboard import business_goals

    monkeypatch.setattr(business_goals, "progress", lambda key, **kw: [])
    rep = _run()
    assert {"a-goal-says-how-far-the-week-is", "a-reached-goal-is-met",
            "a-goal-without-data-is-not-behind"} <= _failed(rep)


def test_a_business_that_plans_no_work_fails_the_case(monkeypatch):
    """Break the plan: a goal that is behind never turns into a task."""
    from ops_dashboard import business_goals

    monkeypatch.setattr(business_goals, "plan_work", lambda key, **kw: [])
    rep = _run()
    assert "a-behind-goal-becomes-work" in _failed(rep)
    assert "the-week-plans-the-work-by-itself" in _failed(rep)
    assert "a-met-goal-makes-no-work" not in _failed(rep)


def test_a_week_that_plans_nothing_fails_the_case(monkeypatch):
    """Break the weekly job: the goal waits for somebody to press the button."""
    from ops_dashboard import business_goals

    monkeypatch.setattr(business_goals, "plan_all", lambda **kw: {"businesses": 0, "created": {}, "skipped": []})
    rep = _run()
    assert "the-week-plans-the-work-by-itself" in _failed(rep)
    assert "a-behind-goal-becomes-work" not in _failed(rep)


def test_a_week_that_plans_twice_fails_the_case(monkeypatch):
    """Break the guard: the second Monday queues the same work again."""
    from ops_dashboard import business_goals

    monkeypatch.setattr(business_goals, "OPEN_TASK_STATUSES", ())
    rep = _run()
    assert "the-week-plans-the-work-by-itself" in _failed(rep)


def test_work_that_never_runs_fails_the_case(monkeypatch):
    """Break the hourly job: the queued work waits for somebody to press "run"."""
    from ops_dashboard import business_goals

    monkeypatch.setattr(business_goals, "run_next", lambda **kw: {})
    rep = _run()
    assert "the-work-of-the-goals-runs-by-itself" in _failed(rep)
    assert "the-week-plans-the-work-by-itself" not in _failed(rep)


def test_work_that_ignores_the_cap_of_the_day_fails_the_case(monkeypatch):
    """Break the cap: every hour starts another task, whatever the day allows."""
    from ops_dashboard import business_goals

    monkeypatch.setattr(business_goals, "runs_per_day", lambda: 99)
    rep = _run()
    assert "the-work-of-the-goals-runs-by-itself" in _failed(rep)


def test_a_briefing_that_forgets_the_work_fails_the_case(monkeypatch):
    """Break the morning: the work of the goal ran and nobody tells the owner."""
    from ops_dashboard import business_goals

    monkeypatch.setattr(business_goals, "finished_since", lambda since: [])
    rep = _run()
    assert "the-briefing-tells-what-the-goal-work-did" in _failed(rep)
    assert "the-work-of-the-goals-runs-by-itself" not in _failed(rep)


def test_a_heartbeat_that_forgets_the_work_fails_the_case(monkeypatch):
    """Break the heartbeat: the work of a goal waits for the owner and nobody says so."""
    from ops_dashboard import nudges

    monkeypatch.setattr(nudges, "_goal_work", lambda ts: [])
    rep = _run()
    assert "work-that-waits-for-the-owner-is-told" in _failed(rep)
    assert "the-briefing-tells-what-the-goal-work-did" not in _failed(rep)


def test_an_agent_without_the_numbers_of_its_business_fails_the_case(monkeypatch):
    """Break the tool: the agent asks for the numbers of the business and gets nothing."""
    from ops_dashboard import tools

    monkeypatch.setitem(tools.IMPL, "business_numbers", lambda args: {"ok": False, "error": "gone"})
    rep = _run()
    assert "an-agent-reads-the-numbers-of-its-business" in _failed(rep)
    assert "a-behind-goal-becomes-work" not in _failed(rep)


def test_a_run_that_saves_no_answer_as_done_fails_the_case(monkeypatch):
    """Break the run: an agent that answered nothing is saved as done again."""
    from ops_dashboard import orchestrator

    monkeypatch.setattr(orchestrator, "_NOT_ANSWERS", ())
    rep = _run()
    assert "work-that-answered-nothing-is-not-done" in _failed(rep)
    assert "the-work-of-the-goals-runs-by-itself" not in _failed(rep)


def test_a_goal_that_forgets_its_work_fails_the_cases_of_the_result(monkeypatch):
    """Break the result: a goal never says what its number did after the work."""
    from ops_dashboard import business_goals

    monkeypatch.setattr(business_goals, "work_result", lambda key, metric, current: None)
    rep = _run()
    assert {"the-goal-says-the-number-moved", "work-that-moved-nothing-is-flat"} <= _failed(rep)


def test_a_write_that_forgets_who_asked_fails_the_cases_of_the_trust(monkeypatch):
    """Break the seat: the connector tools ask every write as the owner, so
    the trust the writer earned is nobody's."""
    from ops_dashboard import connector_tools

    monkeypatch.setattr(connector_tools, "acting_seat", lambda: None)
    rep = _run()
    assert "a-trusted-write-of-the-writer-goes-alone" in _failed(rep)


def test_a_trust_that_ignores_the_pause_fails_the_case(monkeypatch):
    """Break the pause: "nothing goes alone" is never read."""
    from ops_dashboard import action_trust

    monkeypatch.setattr(action_trust, "paused", lambda: False)
    rep = _run()
    assert "nothing-goes-alone-when-paused" in _failed(rep)
    assert "a-trusted-write-of-the-writer-goes-alone" not in _failed(rep)


def test_a_shop_without_traffic_sees_no_anomaly(monkeypatch):
    """Break the traffic: the GA4 of the shop never arrives, so there is no
    drop to see (and no anomaly either)."""
    from ops_dashboard import db_ga

    monkeypatch.setattr(db_ga, "upsert_ga_metrics_daily", lambda **kw: 0)
    rep = _run()
    assert "a-drop-in-traffic-is-seen" in _failed(rep)


def test_a_recap_that_forgets_the_anomalies_fails_the_case(monkeypatch):
    """Break the recap: it never carries the anomalies, as before step 2."""
    from ops_dashboard import boardroom

    real = boardroom._recap_payload

    def _forgetful():
        payload = real()
        payload["anomalies"] = []
        return payload

    monkeypatch.setattr(boardroom, "_recap_payload", _forgetful)
    rep = _run()
    assert "the-drop-reaches-the-recap" in _failed(rep)
    assert "a-drop-in-traffic-is-seen" not in _failed(rep)


def test_a_portfolio_that_shows_the_stored_status_fails_the_case(monkeypatch):
    """Break the status: the portfolio shows what the CEO says, not what it does."""
    from ops_dashboard import boardroom_roles

    monkeypatch.setattr(boardroom_roles, "effective_status", lambda status, *a, now: status)
    rep = _run()
    assert "a-ceo-asleep-for-a-week-is-dormant" in _failed(rep)
    assert "a-ceo-that-worked-today-is-working" not in _failed(rep)


def test_the_ci_runs_the_suite_as_a_blocking_step():
    """The suite is run by the CI, and a failure of it fails the CI."""
    workflow = yaml.safe_load(CI.read_text(encoding="utf-8"))
    steps = workflow["jobs"]["test"]["steps"]
    runs = [s for s in steps if "ops_dashboard.evals run" in str(s.get("run", ""))]
    assert runs, "the CI does not run the offline evals"
    business = [s for s in runs if "--suite business-week" in str(s.get("run", ""))]
    assert business, "the CI does not run the suite of the business exam"
    for step in business:
        assert not step.get("continue-on-error"), "the suite must block the CI"


def test_the_checks_of_the_business():
    """The checks read the numbers of the business: they must fail when they
    are wrong."""
    from ops_dashboard.evals import checks

    business = {
        "anomalies": [{"project": "acme", "label": "Acme Shop GA users",
                       "message": "Acme Shop GA users ↓ -60% vs 7d baseline (120 vs avg 300)"}],
        "revenue_7d_cents": 35000,
        "portfolio_row": {"key": "acme", "name": "Acme Shop", "ceo": None},
    }
    outcome = checks.Outcome(business=business)

    def run(spec: dict) -> bool:
        return checks.run_check(outcome, spec).passed

    assert run({"type": "business_anomaly", "contains": ["users", "↓"]})
    assert not run({"type": "business_anomaly", "contains": ["sessions"]})
    assert run({"type": "business_revenue", "min_cents": 30000})
    assert not run({"type": "business_revenue", "min_cents": 35001})
    assert run({"type": "business_owner", "listed": True, "has_ceo": False})
    assert not run({"type": "business_owner", "listed": True, "has_ceo": True})
    assert not run({"type": "business_owner", "listed": False, "has_ceo": False})
    business["portfolio_row"] = {"key": "acme", "name": "Acme Shop",
                                 "ceo": {"id": 3, "name": "Acme CEO"}}
    assert run({"type": "business_owner", "listed": True, "has_ceo": True})
    assert not run({"type": "business_owner", "listed": True, "has_ceo": False})
    business["portfolio_row"]["goals"] = [{"metric": "revenue_7d", "target": 50000, "current": 32000,
                                           "share": 64, "status": "behind"}]
    assert run({"type": "business_goal", "metric": "revenue_7d", "status": "behind", "share": 64})
    assert not run({"type": "business_goal", "metric": "revenue_7d", "status": "behind", "share": 65})
    assert not run({"type": "business_goal", "metric": "revenue_7d", "status": "met"})
    assert not run({"type": "business_goal", "metric": "sessions_7d", "status": "behind"})
    business["portfolio_row"]["goals"][0]["tasks"] = [{"task_id": 1, "role": "researcher", "status": "queued"},
                                                      {"task_id": 2, "role": "writer", "status": "queued"}]
    business["planned"] = [{"metric": "revenue_7d", "role": r, "status": "queued",
                            "prompt": "The number this task moves: Revenue, last 7 days (320 of 500)."}
                           for r in ("researcher", "writer")]
    work = {"type": "business_goal_work", "metric": "revenue_7d", "roles": ["researcher", "writer"]}
    assert run(work)
    assert not run(work | {"roles": ["writer"]})
    business["planned"][1]["prompt"] = "Write an offer."
    assert not run(work)
    result = {"type": "business_goal_result", "metric": "revenue_7d", "moved": "up", "delta": 12000}
    assert not run(result)
    business["portfolio_row"]["goals"][0]["result"] = {"done": 2, "start": 32000, "delta": 12000, "moved": "up"}
    assert run(result)
    assert not run(result | {"delta": 11999})
    assert not run(result | {"moved": "flat"})
    trust = {"type": "business_trust", "goes_alone": True, "counted_for": "writer"}
    assert not run(trust)
    business["trust"] = {"seats": {"writer": 4, "researcher": 5},
                         "last": {"ok": True, "status": "done", "auto": True, "error": None},
                         "standing": [{"requested_by": 4, "seat_role": "writer", "streak": 3, "auto": True}]}
    assert run(trust)
    assert not run({"type": "business_trust", "goes_alone": False})
    assert not run(trust | {"counted_for": "researcher"})
    business["trust"]["last"] = {"ok": True, "status": "confirmation_required", "auto": False, "error": None}
    assert run({"type": "business_trust", "goes_alone": False})
    assert not run(trust)


def test_the_suite_file_is_valid_json():
    """The case file is what the runner reads: it must be valid JSON."""
    data = json.loads((EVALS / "business-week" / "evals.json").read_text(encoding="utf-8"))
    assert data["conductloop"]["suite"] == "business-week"
    assert data["conductloop"]["target"] == "business.week"
    assert len(data["evals"]) == 22
