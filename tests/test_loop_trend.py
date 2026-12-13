"""The loop is measured over time (task #178).

Every number of the loop was a snapshot: the share of the tasks that came
through on their own (66.7 %), the evals that pass (60/60), the rules that
are active (5). They were true today, and there was no number of a month ago
next to them, so nobody could say whether the loop was getting better or
worse — and a loop that cannot be measured over time cannot be improved on
purpose.

This file pins the four cases of the trend:

* **two nights in a row** — the first night writes its numbers down and the
  next night finds them: the trend has two points;
* **a week with rescues** — the share of the tasks that came through on their
  own and the rescues are in the trend, and a week with more rescues than the
  one before is a worse week;
* **a week with nothing** — it is a week with nothing: not a rate of zero,
  and not left out of the trend either;
* **the numbers of the past are not rewritten** — a night that is written
  twice keeps the numbers it had the first time.

And the two rules around the writing: the tick that already runs writes the
numbers of the night, and a night that cannot be written says so.

    pytest tests/test_loop_trend.py -v
"""
from __future__ import annotations

import datetime as dt

import pytest

# Two Mondays, a week apart: the nights of two weeks in a row.
NIGHT_ONE = dt.date(2026, 12, 7)
NIGHT_TWO = dt.date(2026, 12, 14)


@pytest.fixture()
def tmpdb(tmp_path, monkeypatch):
    """A database of its own, with the schema of the product."""
    from ops_dashboard import db
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "trend.db")
    db.init_db()
    return db


def _night_window(day: dt.date) -> tuple[int, int]:
    from ops_dashboard import night
    return night.window_of(day)


def _write_session(db, day: dt.date, *, cost_cents: float = 0.0) -> int:
    """A session that ran during the night, with what it cost."""
    start, end = _night_window(day)
    with db.db() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO session_repos (repo_path, created_at, updated_at) "
            "VALUES (?, ?, ?)", ("/Users/alex/repo", start, end))
        cur = conn.execute(
            "INSERT INTO agent_sessions (name, role, provider, model, repo_path, "
            "base_ref, status, budget_cost_cents, created_at, updated_at, "
            "cost_cents_est) VALUES ('the night', 'worker', 'test', 'test', "
            "'/Users/alex/repo', 'main', 'closed', 0, ?, ?, ?)",
            (start, end, cost_cents))
        session_id = int(cur.lastrowid)
        conn.execute(
            "INSERT INTO session_events (session_id, kind, payload, cost_cents_est, "
            "created_at) VALUES (?, 'run.finished', '{}', ?, ?)",
            (session_id, cost_cents, start + 60))
    return session_id


def _write_task(db, day: dt.date, *, rescued: bool = False) -> int:
    """A task that closed during the night (and that a hand carried, maybe)."""
    start, end = _night_window(day)
    with db.db() as conn:
        cur = conn.execute(
            "INSERT INTO session_tasks (title, prompt, status, created_at, updated_at) "
            "VALUES ('a task of the night', 'do the thing', 'done', ?, ?)",
            (start, start + 60))
        task_id = int(cur.lastrowid)
        if rescued:
            # The learning says a hand carried it: the rules did not.
            conn.execute(
                "INSERT INTO learning_outcomes (kind, ref_id, outcome, session_id, "
                "task_id, rescued, created_at) VALUES ('lesson', 1, 'neutral', 0, ?, 1, ?)",
                (task_id, start + 60))
    return task_id


def _week_of(trend: dict, start: str) -> dict:
    """The week of the trend that starts on a day."""
    for week in trend["weeks"]:
        if week["start"] == start:
            return week
    raise AssertionError("the trend does not speak of the week of " + start)


def _week_start(day: dt.date) -> str:
    return (day - dt.timedelta(days=day.weekday())).isoformat()


# ── 1. two nights in a row ─────────────────────────────────────────────────

def test_two_nights_in_a_row_and_the_trend_has_two_points(tmpdb):
    """The night writes its numbers down and the next night finds them."""
    from ops_dashboard import trend

    _write_session(tmpdb, NIGHT_ONE, cost_cents=120.0)
    _write_task(tmpdb, NIGHT_ONE)
    _write_task(tmpdb, NIGHT_ONE, rescued=True)

    first = trend.record_night(NIGHT_ONE)
    assert first["written"] is True
    assert first["tasks_closed"] == 2
    assert first["tasks_rescued"] == 1
    assert first["sessions_ran"] == 1
    assert first["cost_cents"] == 120.0

    # The next night finds the one of the last.
    assert trend.last_recorded_night() == NIGHT_ONE
    _write_session(tmpdb, NIGHT_TWO, cost_cents=80.0)
    _write_task(tmpdb, NIGHT_TWO)
    second = trend.record_night(NIGHT_TWO)
    assert second["written"] is True

    report = trend.weekly_trend()
    assert report["nights_count"] == 2
    assert report["has_trend"] is True
    assert len(report["weeks"]) == 2
    # The two weeks in a row, from the oldest to the newest.
    assert [w["start"] for w in report["weeks"]] == [_week_start(NIGHT_ONE),
                                                      _week_start(NIGHT_TWO)]
    first_week = report["weeks"][0]
    assert first_week["closed"] == 2
    assert first_week["rescued"] == 1
    assert first_week["share"] == 50.0
    assert first_week["cost_cents"] == 120.0


def test_the_night_that_is_over_is_written_by_the_tick(tmpdb, monkeypatch):
    """The tick of the night writes the night that is over, and catches up."""
    from ops_dashboard import trend

    _write_task(tmpdb, NIGHT_ONE)
    out = trend.record_missing_nights(today=NIGHT_ONE + dt.timedelta(days=1))
    assert out["written"] == 1
    assert out["nights"][0]["night"] == NIGHT_ONE.isoformat()
    assert trend.last_recorded_night() == NIGHT_ONE

    # The next tick: the night of yesterday is written, and the nights in
    # between (the ticks that did not run) are caught up with, one by one.
    out = trend.record_missing_nights(today=NIGHT_TWO + dt.timedelta(days=1))
    assert [n["night"] for n in out["nights"]] == [
        (NIGHT_ONE + dt.timedelta(days=1 + i)).isoformat() for i in range(7)]
    assert out["written"] == 7
    assert out["already"] == 0
    assert trend.last_recorded_night() == NIGHT_TWO

    # A tick that finds every night written down writes nothing new.
    out = trend.record_missing_nights(today=NIGHT_TWO + dt.timedelta(days=1))
    assert out["written"] == 0
    assert out["nights"] == []


# ── 2. a week with rescues ────────────────────────────────────────────────

def test_a_week_with_more_rescues_is_a_worse_week(tmpdb):
    """More rescues than the week before: the trend says the week is worse."""
    from ops_dashboard import trend

    for _ in range(4):
        _write_task(tmpdb, NIGHT_ONE)
    for _ in range(2):
        _write_task(tmpdb, NIGHT_TWO)
    _write_task(tmpdb, NIGHT_TWO, rescued=True)
    _write_task(tmpdb, NIGHT_TWO, rescued=True)

    trend.record_night(NIGHT_ONE)
    trend.record_night(NIGHT_TWO)

    report = trend.weekly_trend()
    first_week = report["weeks"][0]
    second_week = report["weeks"][1]
    assert first_week["rescued"] == 0
    assert first_week["share"] == 100.0
    assert second_week["rescued"] == 2
    assert second_week["share"] == 50.0
    # The week with more rescues is the worse week, and the trend says why.
    assert second_week["direction"] == "worse"
    assert second_week["reason"] == "more_rescues"
    assert second_week["rescued_previous"] == 0


def test_a_week_with_fewer_rescues_is_a_better_week(tmpdb):
    """The other side of the same rule: fewer rescues is a better week."""
    from ops_dashboard import trend

    for _ in range(4):
        _write_task(tmpdb, NIGHT_ONE)
    _write_task(tmpdb, NIGHT_ONE, rescued=True)
    _write_task(tmpdb, NIGHT_ONE, rescued=True)
    for _ in range(4):
        _write_task(tmpdb, NIGHT_TWO)

    trend.record_night(NIGHT_ONE)
    trend.record_night(NIGHT_TWO)

    report = trend.weekly_trend()
    assert report["weeks"][0]["rescued"] == 2
    assert report["weeks"][1]["rescued"] == 0
    assert report["weeks"][1]["direction"] == "better"
    assert report["weeks"][1]["reason"] == "fewer_rescues"


# ── 3. a week with nothing ────────────────────────────────────────────────

def test_a_week_with_nothing_is_not_a_rate_of_zero(tmpdb):
    """A week with nothing is a week with nothing, and it is in the trend."""
    from ops_dashboard import trend

    for _ in range(2):
        _write_task(tmpdb, NIGHT_ONE)
    trend.record_night(NIGHT_ONE)
    # The second night happened and nothing happened in it.
    empty = trend.record_night(NIGHT_TWO)
    assert empty["written"] is True
    assert empty["empty"] is True
    assert empty["tasks_closed"] == 0

    report = trend.weekly_trend()
    assert len(report["weeks"]) == 2
    nothing = report["weeks"][1]
    # It is in the trend, with its numbers at zero...
    assert nothing["closed"] == 0
    assert nothing["rescued"] == 0
    # ...and without a rate: it is not a rate of zero.
    assert nothing["share"] is None
    assert nothing["direction"] == "nothing"
    assert nothing["nothing"] is True


def test_a_night_that_could_not_be_written_is_not_a_night_with_nothing(tmpdb):
    """The night that is missing is said out loud, not hidden as a zero."""
    from ops_dashboard import trend

    for _ in range(2):
        _write_task(tmpdb, NIGHT_ONE)
    trend.record_night(NIGHT_ONE)
    trend.record_night(NIGHT_TWO)     # the nights in between were never written

    report = trend.weekly_trend()
    week = report["weeks"][0]
    # The nights that are missing are named: they are not nights with nothing.
    assert week["missing_nights"] == [
        (NIGHT_ONE + dt.timedelta(days=1 + i)).isoformat() for i in range(6)]
    assert week["nothing"] is False
    assert week["share"] == 100.0

    # The second week had a night written down and nothing in it: it is a
    # week with nothing (no rate at all), and it is in the trend.
    second = report["weeks"][1]
    assert second["share"] is None
    assert second["direction"] == "nothing"


# ── 4. the numbers of the past are not rewritten ───────────────────────────

def test_the_numbers_of_the_past_are_not_rewritten(tmpdb):
    """A night that is written twice keeps the numbers it had the first time."""
    from ops_dashboard import trend

    _write_task(tmpdb, NIGHT_ONE)
    _write_task(tmpdb, NIGHT_ONE, rescued=True)
    first = trend.record_night(NIGHT_ONE)
    assert first["written"] is True
    assert first["tasks_closed"] == 2
    assert first["tasks_rescued"] == 1

    # The same night is written again, with other numbers (a task that was
    # rescued by hand the week before last is still a rescue).
    again = trend.record_night(NIGHT_ONE, report={
        "date": NIGHT_ONE.isoformat(), "empty": False,
        "sessions": {"ran": 9, "closed": 0, "failed": 0},
        "tasks": {"closed": 7, "rescued": 0, "failed": 0, "waiting": 0},
        "rules": {"retired": 0, "measured": 0},
        "jobs": {"ran": 0, "failed": 0},
        "cost_cents": 999.0,
    })
    assert again["written"] is False
    assert again["already_written"] is True
    # The numbers of the night are the ones it had.
    assert again["tasks_closed"] == 2
    assert again["tasks_rescued"] == 1
    assert again["cost_cents"] == 0.0

    stored = trend.stored_nights()
    assert len(stored) == 1
    assert stored[0]["tasks_closed"] == 2
    assert stored[0]["tasks_rescued"] == 1


def test_a_night_that_cannot_be_written_says_so(tmpdb):
    """The night does not become a chore that can fail: it says what happened."""
    from ops_dashboard import trend

    class _Broken:
        @staticmethod
        def db():
            raise RuntimeError("the disk is full")

    from ops_dashboard import db as db_module
    original = db_module.db
    db_module.db = _Broken.db
    try:
        out = trend.record_night(NIGHT_ONE)
    finally:
        db_module.db = original
    assert out["written"] is False
    assert "the disk is full" in out["note"]


def test_the_tick_of_the_app_writes_the_numbers_and_says_what_failed(tmpdb, monkeypatch):
    """The tick that already runs writes the numbers, and a failure says so."""
    from ops_dashboard import scheduler, trend

    jobs = {name: fn for name, _cron, fn in scheduler._system_jobs()}
    job = jobs["learning_maintenance"]

    called: list = []
    monkeypatch.setattr(trend, "record_missing_nights",
                        lambda **kw: called.append(kw) or {"written": 1, "nights": []})
    out = job()
    assert called, "the tick of the night did not write the numbers"
    assert out["night"]["written"] == 1

    def _broken(**_kw):
        raise RuntimeError("the database will not answer")

    monkeypatch.setattr(trend, "record_missing_nights", _broken)
    out = job()      # the tick does not fail because of the numbers
    assert out["night"]["written"] is False
    assert "the database will not answer" in out["night"]["note"]
