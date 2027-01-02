"""The goals of a business: one to three numbers for the week (plan step 5).

The Boardroom knew the numbers of a business and nothing about what they
should be. A business now carries up to three goals for the week, read with
the same rules the Boardroom uses (only ``payment_succeeded`` is money), and
the portfolio says where each one stands: met, behind or no_data.

The names in the fixtures are fictional on purpose (``acme``, ``northwind``):
no real business is written here.
"""
from __future__ import annotations

import datetime as dt
import itertools
import time

import pytest

from ops_dashboard import boardroom, business_goals, db_ga, db_revenue, db_teams
from ops_dashboard import db as dbmod
from ops_dashboard import projects as projects_mod
from ops_dashboard.projects import Project


@pytest.fixture()
def goals_db(tmp_path, monkeypatch):
    """A throwaway database and a registry of two fictional businesses."""
    monkeypatch.setattr(dbmod, "DB_PATH", tmp_path / "goals.db")
    dbmod.init_db()
    monkeypatch.setattr(projects_mod, "PROJECTS", [
        Project(key="acme", name="Acme", aliases=[]),
        Project(key="northwind", name="Northwind", aliases=[]),
    ])
    return None


_IDS = itertools.count(1)


def _money(key: str, cents: int, *, days_ago: float = 1, event_type: str = "payment_succeeded") -> None:
    """Record money of the business, ``days_ago`` days back."""
    sources = db_revenue.list_revenue_sources(project_key=key)
    source_id = sources[0]["id"] if sources else db_revenue.add_revenue_source(key + " stripe", "stripe", key)
    db_revenue.insert_revenue_event(
        source_id=source_id, source_type="stripe", project_key=key,
        external_id=key + "-" + str(next(_IDS)), event_type=event_type, amount_cents=cents,
        currency="eur", status="succeeded", occurred_at=int(time.time() - days_ago * 86400))


def _sessions(key: str, per_day: int, days: int) -> None:
    """GA4 sessions of the business for the last ``days`` days (yesterday last)."""
    site_id = db_ga.add_ga_site(property_id="properties/" + key, display_name=key, project_key=key)
    today = dt.datetime.now(dt.UTC).date()
    for i in range(1, days + 1):
        db_ga.upsert_ga_metrics_daily(site_id=site_id, property_id="properties/" + key, project_key=key,
                                       date=(today - dt.timedelta(days=i)).isoformat(),
                                       users=per_day, sessions=per_day, page_views=per_day)


def _goal(key: str, metric: str) -> dict:
    return next(g for g in business_goals.progress(key) if g["metric"] == metric)


def test_a_goal_that_is_not_reached_is_behind_with_its_share(goals_db):
    business_goals.set_goal("acme", "revenue_7d", 50000)
    _money("acme", 32000)
    goal = _goal("acme", "revenue_7d")
    assert (goal["current"], goal["target"], goal["share"], goal["status"]) == (32000, 50000, 64, "behind")


def test_a_reached_goal_is_met(goals_db):
    business_goals.set_goal("acme", "sessions_7d", 1000)
    _sessions("acme", 300, 14)
    goal = _goal("acme", "sessions_7d")
    assert goal["status"] == "met"
    assert goal["current"] == 2100


def test_only_a_payment_counts_as_money_as_in_the_boardroom(goals_db):
    business_goals.set_goal("acme", "revenue_7d", 50000)
    _money("acme", 10000)
    _money("acme", 90000, event_type="refund")
    assert _goal("acme", "revenue_7d")["current"] == 10000


def test_money_older_than_a_week_does_not_count(goals_db):
    business_goals.set_goal("acme", "revenue_7d", 50000)
    _money("acme", 10000, days_ago=2)
    _money("acme", 90000, days_ago=9)
    assert _goal("acme", "revenue_7d")["current"] == 10000


def test_a_goal_whose_number_cannot_be_read_is_no_data(goals_db):
    business_goals.set_goal("acme", "revenue_7d", 50000)
    business_goals.set_goal("acme", "sessions_7d", 1000)
    statuses = {g["metric"]: (g["status"], g["current"], g["share"]) for g in business_goals.progress("acme")}
    assert statuses == {"revenue_7d": ("no_data", None, None), "sessions_7d": ("no_data", None, None)}


def test_a_goal_belongs_to_its_business(goals_db):
    business_goals.set_goal("acme", "revenue_7d", 50000)
    _money("northwind", 99000)
    _money("acme", 1000)
    assert _goal("acme", "revenue_7d")["current"] == 1000
    assert business_goals.progress("northwind") == []


def test_setting_a_goal_again_changes_its_target(goals_db):
    business_goals.set_goal("acme", "revenue_7d", 50000)
    business_goals.set_goal("acme", "revenue_7d", 70000)
    goals = business_goals.list_goals("acme")
    assert [(g["metric"], g["target"]) for g in goals] == [("revenue_7d", 70000)]


@pytest.mark.parametrize("metric,target", [
    ("visits_forever", 100),    # not a metric the product reads
    ("revenue_7d", 0),          # a goal of nothing
    ("revenue_7d", -5),
    ("revenue_7d", 1.5),        # not a whole number
    ("revenue_7d", True),       # a boolean is not a number here
    ("revenue_7d", "500"),
])
def test_a_bad_goal_is_refused(goals_db, metric, target):
    with pytest.raises(ValueError):
        business_goals.set_goal("acme", metric, target)
    assert business_goals.list_goals("acme") == []


def test_a_business_has_at_most_three_goals(goals_db, monkeypatch):
    monkeypatch.setattr(business_goals, "METRICS", {
        "revenue_7d": "a", "sessions_7d": "b", "m3": "c", "m4": "d"})
    for metric in ("revenue_7d", "sessions_7d", "m3"):
        business_goals.set_goal("acme", metric, 10)
    with pytest.raises(ValueError):
        business_goals.set_goal("acme", "m4", 10)
    # Changing one of the three is still allowed.
    business_goals.set_goal("acme", "m3", 20)
    assert len(business_goals.list_goals("acme")) == 3


def test_a_goal_can_be_removed(goals_db):
    business_goals.set_goal("acme", "revenue_7d", 50000)
    assert business_goals.remove_goal("acme", "revenue_7d") is True
    assert business_goals.remove_goal("acme", "revenue_7d") is False
    assert business_goals.list_goals("acme") == []


def test_the_portfolio_says_where_each_goal_stands(goals_db):
    business_goals.set_goal("acme", "revenue_7d", 50000)
    _money("acme", 32000)
    data = boardroom.portfolio()
    rows = {p["key"]: p for p in data["projects"]}
    assert [(g["metric"], g["status"], g["share"]) for g in rows["acme"]["goals"]] == [("revenue_7d", "behind", 64)]
    assert rows["northwind"]["goals"] == []
    assert data["kpis"]["projects_behind_goal"] == 1


# --- 10.2: a goal the business is behind on turns into work -----------------

def _seat(key: str, role: str) -> int:
    """A member of the business (``project_slug``) whose role is ``role``."""
    team_id = db_teams.create_team(key + "-team", key.title() + " team")
    member_id = db_teams.add_member(team_id, key.title() + " " + role, type="ai_agent", role=role)
    with dbmod.db() as conn:
        conn.execute("UPDATE team_members SET project_slug = ? WHERE id = ?", (key, member_id))
    return int(member_id)


def test_a_behind_goal_turns_into_one_task_per_role(goals_db):
    business_goals.set_goal("acme", "revenue_7d", 50000)
    _money("acme", 32000)
    created = business_goals.plan_work("acme")
    assert [(c["metric"], c["role"]) for c in created] == [("revenue_7d", "researcher"), ("revenue_7d", "writer")]
    task = dbmod.get_task(created[0]["task_id"])
    assert task["status"] == "queued"
    assert task["project_key"] == "acme"
    assert task["created_by"] == "goal"
    assert task["prompt"].startswith("The number this task moves: Revenue, last 7 days (320 of 500).")
    assert [(t["role"], t["status"]) for t in _goal("acme", "revenue_7d")["tasks"]] == [
        ("researcher", "queued"), ("writer", "queued")]


def test_the_number_at_the_start_is_kept(goals_db):
    business_goals.set_goal("acme", "sessions_7d", 1000)
    _sessions("acme", 30, 7)
    business_goals.plan_work("acme")
    with dbmod.db() as conn:
        rows = conn.execute("SELECT role, start_value FROM goal_tasks ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == [("researcher", 210), ("writer", 210)]


def test_a_goal_with_open_work_gets_no_second_task(goals_db):
    business_goals.set_goal("acme", "revenue_7d", 50000)
    _money("acme", 32000)
    first = business_goals.plan_work("acme")
    assert business_goals.plan_work("acme") == []
    dbmod.update_task(first[0]["task_id"], status="done")
    again = business_goals.plan_work("acme")
    assert [c["role"] for c in again] == ["researcher"]


def test_a_met_goal_or_one_without_data_gets_no_work(goals_db):
    business_goals.set_goal("acme", "sessions_7d", 100)
    _sessions("acme", 30, 7)
    business_goals.set_goal("acme", "revenue_7d", 50000)
    assert business_goals.plan_work("acme") == []
    with dbmod.db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0


def test_the_task_goes_to_the_seat_of_its_role(goals_db):
    writer = _seat("acme", "writer")
    _seat("northwind", "researcher")
    business_goals.set_goal("acme", "revenue_7d", 50000)
    _money("acme", 32000)
    created = {c["role"]: dbmod.get_task(c["task_id"]) for c in business_goals.plan_work("acme")}
    assert created["writer"]["agent_member_id"] == writer
    assert created["researcher"]["agent_member_id"] is None


def test_planning_work_needs_a_business(goals_db):
    with pytest.raises(ValueError):
        business_goals.plan_work("  ")


# ── the weekly job: nobody has to press "plan work" ────────────────────────

def test_the_week_plans_the_work_of_every_business_with_a_goal(goals_db):
    business_goals.set_goal("acme", "revenue_7d", 50000)
    _money("acme", 32000)
    business_goals.set_goal("northwind", "sessions_7d", 100)
    _sessions("northwind", 30, 7)          # 210 of 100: met, no work
    assert business_goals.plan_all() == {"businesses": 2, "created": {"acme": 2}, "skipped": []}
    # The next Monday the work is still open: nothing is queued twice.
    assert business_goals.plan_all() == {"businesses": 2, "created": {}, "skipped": []}


def test_a_business_that_breaks_does_not_stop_the_week(goals_db, monkeypatch):
    business_goals.set_goal("acme", "revenue_7d", 50000)
    _money("acme", 32000)
    business_goals.set_goal("northwind", "revenue_7d", 50000)
    _money("northwind", 32000)
    real = business_goals.plan_work

    def breaks(key, **kw):
        if key == "acme":
            raise RuntimeError("the goals of acme cannot be read")
        return real(key, **kw)
    monkeypatch.setattr(business_goals, "plan_work", breaks)
    assert business_goals.plan_all() == {"businesses": 2, "created": {"northwind": 2}, "skipped": ["acme"]}


def test_the_week_starts_on_monday_morning():
    import datetime as _dt

    from ops_dashboard import scheduler

    jobs = {name: spec for name, spec, _fn in scheduler._system_jobs()}
    assert jobs["goal_work"] == "0 9 * * 1"
    assert scheduler.cron_matches(jobs["goal_work"], _dt.datetime(2027, 1, 4, 9, 0))      # a Monday
    assert not scheduler.cron_matches(jobs["goal_work"], _dt.datetime(2027, 1, 5, 9, 0))  # a Tuesday


# ── 17.2: the queued work runs by itself, a few tasks a day ────────────────

def _providers(monkeypatch, *up: str) -> None:
    """Only the named providers are available; nothing is probed."""
    from ops_dashboard import brain

    monkeypatch.delenv("BRAIN_PROVIDER", raising=False)
    monkeypatch.setattr(brain, "list_providers_status", lambda: [
        {"name": name, "available": name in up or name == "mock", "model": None}
        for name in ("ollama", "anthropic", "openai", "gateway", "minimax", "mock")])


def _started(monkeypatch) -> list[int]:
    """Start a run the way the orchestrator claims it, without any agent."""
    from ops_dashboard import orchestrator

    started: list[int] = []

    def run(task_id, *, sync=True, **kw):
        assert sync is False                  # the scheduler is never held
        started.append(task_id)
        return {"ok": True, "run_id": dbmod.start_run(task_id, "anthropic", "a-model")}
    monkeypatch.setattr(orchestrator, "run_task", run)
    return started


def _planned() -> list[int]:
    business_goals.set_goal("acme", "revenue_7d", 50000)
    _money("acme", 32000)
    return [t["task_id"] for t in business_goals.plan_work("acme")]


def test_the_work_runs_one_task_at_a_time_within_the_day(goals_db, monkeypatch):
    _providers(monkeypatch, "anthropic")
    started = _started(monkeypatch)
    monkeypatch.setenv("GOAL_RUNS_PER_DAY", "1")
    first, second = _planned()
    assert business_goals.run_next()["started"] == first
    again = business_goals.run_next()
    assert again["started"] is None and again["reason"] == "the runs of the day are used"
    # The next day the one run of that day goes to the task behind it.
    tomorrow = int(time.time()) + 86400
    assert business_goals.run_next(now=tomorrow)["started"] == second
    assert started == [first, second]


def test_the_work_never_runs_on_the_mock(goals_db, monkeypatch):
    _providers(monkeypatch)                   # only the mock is there
    started = _started(monkeypatch)
    first, _second = _planned()
    out = business_goals.run_next()
    assert out["started"] is None and out["reason"] == business_goals.NO_MODEL
    assert started == [] and dbmod.get_task(first)["status"] == "queued"


def test_a_task_that_cannot_start_does_not_block_the_next(goals_db, monkeypatch):
    from ops_dashboard import orchestrator

    _providers(monkeypatch, "anthropic")
    first, second = _planned()
    monkeypatch.setattr(orchestrator, "run_task",
                        lambda task_id, **kw: {"ok": False, "error": "the seat names no provider"})
    out = business_goals.run_next()
    assert out["started"] is None and out["reason"] == "the seat names no provider"
    assert dbmod.get_task(first)["status"] == "error"
    started = _started(monkeypatch)
    assert business_goals.run_next()["started"] == second and started == [second]


def test_a_task_another_process_started_is_left_running(goals_db, monkeypatch):
    from ops_dashboard import orchestrator

    _providers(monkeypatch, "anthropic")
    first, _second = _planned()

    def claimed_elsewhere(task_id, **kw):
        dbmod.start_run(task_id, "anthropic", "a-model")      # the other ticker won the claim
        return {"ok": False, "error": "task is already running"}
    monkeypatch.setattr(orchestrator, "run_task", claimed_elsewhere)
    assert business_goals.run_next()["started"] is None
    assert dbmod.get_task(first)["status"] == "running"


def test_the_runs_can_be_turned_off(goals_db, monkeypatch):
    _providers(monkeypatch, "anthropic")
    started = _started(monkeypatch)
    monkeypatch.setenv("GOAL_RUNS_PER_DAY", "0")
    _planned()
    assert business_goals.run_next()["reason"] == "the runs are off"
    assert started == []


def test_the_runs_happen_every_hour():
    import datetime as _dt

    from ops_dashboard import scheduler

    jobs = {name: spec for name, spec, _fn in scheduler._system_jobs()}
    assert jobs["goal_runs"] == "23 * * * *"
    assert scheduler.cron_matches(jobs["goal_runs"], _dt.datetime(2027, 1, 4, 9, 23))
    assert scheduler.cron_matches(jobs["goal_runs"], _dt.datetime(2027, 1, 5, 15, 23))
    assert not scheduler.cron_matches(jobs["goal_runs"], _dt.datetime(2027, 1, 4, 9, 24))


# --- 10.3: the goal says what its number did since the work started ---------

def _finish(created: list[dict]) -> None:
    for c in created:
        dbmod.update_task(c["task_id"], status="done")


def test_a_goal_without_done_work_has_no_result(goals_db):
    business_goals.set_goal("acme", "revenue_7d", 50000)
    _money("acme", 32000)
    business_goals.plan_work("acme")
    assert _goal("acme", "revenue_7d")["result"] is None


def test_the_number_that_grew_since_the_work_is_up(goals_db):
    business_goals.set_goal("acme", "revenue_7d", 50000)
    _money("acme", 32000)
    _finish(business_goals.plan_work("acme"))
    _money("acme", 12000, days_ago=0.1)
    assert _goal("acme", "revenue_7d")["result"] == {"done": 2, "start": 32000, "delta": 12000, "moved": "up"}


def test_a_number_that_did_not_change_is_flat(goals_db):
    business_goals.set_goal("acme", "sessions_7d", 1000)
    _sessions("acme", 30, 7)
    created = business_goals.plan_work("acme")
    _finish(created[:1])
    assert _goal("acme", "sessions_7d")["result"] == {"done": 1, "start": 210, "delta": 0, "moved": "flat"}


def test_a_number_that_cannot_be_read_any_more_is_unknown(goals_db):
    business_goals.set_goal("acme", "revenue_7d", 50000)
    _money("acme", 32000)
    _finish(business_goals.plan_work("acme"))
    with dbmod.db() as conn:
        conn.execute("DELETE FROM revenue_sources WHERE project_key = 'acme'")
    result = _goal("acme", "revenue_7d")["result"]
    assert (result["moved"], result["delta"]) == ("unknown", None)
