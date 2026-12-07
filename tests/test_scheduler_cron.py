"""The cron arithmetic of the scheduler, on its own.

``ops_dashboard/scheduler_cron.py`` holds the two questions the scheduler
asks about a schedule: does this expression match *this* minute, and when
was the last time it fired (so a job that missed its slot can be told
apart from a job that is simply not due yet).

They are pure functions over a string and a ``datetime``, so they can be
read and tested without a database, without a provider and without the
rest of the app. These tests cover the normal cases and the edges: an
expression that cannot be read, a schedule that can never fire, a slot
that is still inside the grace period.

    pytest tests/test_scheduler_cron.py -v
"""
from __future__ import annotations

import ast
from datetime import datetime
from pathlib import Path

import pytest

from ops_dashboard import scheduler, scheduler_cron

ROOT = Path(__file__).resolve().parent.parent

# A fixed moment to judge a schedule by, so the tests say the same thing
# at breakfast and at midnight. 2026-11-10 is a Tuesday.
TUESDAY = datetime(2026, 11, 10, 10, 30)
MONDAY = datetime(2026, 11, 16, 9, 0)
SUNDAY = datetime(2026, 11, 15, 9, 0)


# ── does a schedule match this minute ──────────────────────────────────────


def test_a_schedule_that_runs_every_minute_always_matches():
    assert scheduler_cron.cron_matches("* * * * *", TUESDAY) is True


def test_a_schedule_of_one_minute_matches_only_that_minute():
    assert scheduler_cron.cron_matches("30 10 * * *", TUESDAY) is True
    assert scheduler_cron.cron_matches("31 10 * * *", TUESDAY) is False


def test_a_schedule_of_one_hour_matches_only_that_hour():
    on_the_hour = datetime(2026, 11, 10, 10, 0)
    assert scheduler_cron.cron_matches("0 10 * * *", on_the_hour) is True
    assert scheduler_cron.cron_matches("0 11 * * *", on_the_hour) is False


def test_a_schedule_of_every_five_minutes_matches_on_the_five():
    assert scheduler_cron.cron_matches("*/5 * * * *", datetime(2026, 10, 26, 9, 5)) is True
    assert scheduler_cron.cron_matches("*/5 * * * *", datetime(2026, 10, 26, 9, 6)) is False


def test_a_schedule_of_a_range_of_hours_matches_inside_it():
    assert scheduler_cron.cron_matches("0 9-17 * * *", datetime(2026, 10, 26, 14, 0)) is True
    assert scheduler_cron.cron_matches("0 9-17 * * *", datetime(2026, 10, 26, 18, 0)) is False


def test_a_schedule_of_a_list_of_hours_matches_either():
    assert scheduler_cron.cron_matches("30 8,20 * * *", datetime(2026, 10, 26, 20, 30)) is True
    assert scheduler_cron.cron_matches("30 8,20 * * *", datetime(2026, 10, 26, 12, 30)) is False


def test_a_schedule_of_a_step_inside_a_range_matches_the_step():
    assert scheduler_cron.cron_matches("*/15 9-17 * * *", datetime(2026, 10, 26, 14, 15)) is True
    assert scheduler_cron.cron_matches("*/15 9-17 * * *", datetime(2026, 10, 26, 14, 16)) is False


def test_a_schedule_of_one_day_of_the_month_matches_only_that_day():
    assert scheduler_cron.cron_matches("0 9 15 * *", datetime(2026, 11, 15, 9, 0)) is True
    assert scheduler_cron.cron_matches("0 9 15 * *", datetime(2026, 11, 16, 9, 0)) is False


def test_a_schedule_of_one_month_matches_only_that_month():
    assert scheduler_cron.cron_matches("0 9 * 2 *", datetime(2026, 2, 10, 9, 0)) is True
    assert scheduler_cron.cron_matches("0 9 * 2 *", datetime(2026, 11, 10, 9, 0)) is False


def test_the_name_of_a_month_is_not_understood():
    # Only the day of the week takes names; the months are numbers.
    assert scheduler_cron.cron_matches("0 9 * FEB *", datetime(2026, 2, 10, 9, 0)) is False


# ── the days of the week, in the numbering of cron ─────────────────────────
#
# In cron, 0 and 7 are Sunday and 1 is Monday. Python counts the week from
# Monday, so an expression written anywhere else meant a different day.


def test_one_is_monday_and_zero_is_sunday():
    assert scheduler_cron.cron_matches("0 9 * * 1", MONDAY) is True
    assert scheduler_cron.cron_matches("0 9 * * 1", TUESDAY) is False
    assert scheduler_cron.cron_matches("0 9 * * 0", SUNDAY) is True
    assert scheduler_cron.cron_matches("0 9 * * 0", MONDAY) is False


def test_seven_is_sunday_too():
    assert scheduler_cron.cron_matches("0 9 * * 7", SUNDAY) is True
    assert scheduler_cron.cron_matches("0 9 * * 7", MONDAY) is False


def test_the_name_of_a_day_matches_it():
    assert scheduler_cron.cron_matches("0 9 * * MON", MONDAY) is True
    assert scheduler_cron.cron_matches("0 9 * * MON", TUESDAY) is False


def test_a_range_of_names_matches_the_days_in_it():
    assert scheduler_cron.cron_matches("0 9 * * MON-FRI", MONDAY) is True
    assert scheduler_cron.cron_matches("0 9 * * MON-FRI", SUNDAY) is False


def test_a_list_of_names_matches_the_days_in_it():
    assert scheduler_cron.cron_matches("0 9 * * MON,WED,FRI", MONDAY) is True
    assert scheduler_cron.cron_matches("0 9 * * SAT,SUN", MONDAY) is False


def test_the_day_of_the_week_is_counted_the_way_cron_counts_it():
    assert scheduler_cron.cron_dow_value(MONDAY) == 1
    assert scheduler_cron.cron_dow_value(TUESDAY) == 2
    assert scheduler_cron.cron_dow_value(SUNDAY) == 0


# ── a day of the month and a day of the week, both restricted ─────────────
#
# Standard cron: when both are restricted, the job fires if EITHER of them
# matches. That is what "the 15th or any Monday" means.


def test_a_day_of_the_month_and_a_day_of_the_week_match_either():
    spec = "0 9 15 * MON"
    assert scheduler_cron.cron_matches(spec, MONDAY) is True, "a Monday is enough"
    assert scheduler_cron.cron_matches(spec, SUNDAY) is True, "the 15th is enough"
    assert scheduler_cron.cron_matches(spec, TUESDAY) is False, "neither of them"


def test_a_day_of_the_month_alone_matches_only_that_day():
    spec = "0 9 15 * *"
    assert scheduler_cron.cron_matches(spec, SUNDAY) is True
    assert scheduler_cron.cron_matches(spec, MONDAY) is False


# ── an expression that cannot be read ──────────────────────────────────────


def test_an_empty_expression_matches_nothing():
    assert scheduler_cron.cron_matches("", TUESDAY) is False


def test_an_expression_with_too_few_fields_matches_nothing():
    assert scheduler_cron.cron_matches("0 9 * *", TUESDAY) is False


def test_an_expression_with_too_many_fields_matches_nothing():
    assert scheduler_cron.cron_matches("0 9 * * * *", TUESDAY) is False


def test_a_value_out_of_its_field_matches_nothing():
    assert scheduler_cron.cron_matches("99 99 * * *", TUESDAY) is False


def test_a_step_of_zero_matches_nothing():
    assert scheduler_cron.cron_matches("*/0 * * * *", TUESDAY) is False


def test_a_step_that_is_not_a_number_matches_nothing():
    assert scheduler_cron.cron_matches("*/x * * * *", TUESDAY) is False


def test_a_range_that_goes_backwards_matches_nothing():
    assert scheduler_cron.cron_matches("5-2 * * * *", TUESDAY) is False


def test_a_day_of_the_week_that_is_not_a_day_matches_nothing():
    assert scheduler_cron.cron_matches("0 9 * * FOO", TUESDAY) is False


def test_a_word_instead_of_a_schedule_matches_nothing():
    assert scheduler_cron.cron_matches("not a cron", TUESDAY) is False


# ── the values of a single field ───────────────────────────────────────────


def test_the_values_of_a_field_are_the_ones_that_match_it():
    assert scheduler_cron.allowed("*/15", (0, 59)) == [0, 15, 30, 45]
    assert scheduler_cron.allowed("0,30", (0, 59)) == [0, 30]
    assert scheduler_cron.allowed("50-52", (0, 59)) == [50, 51, 52]


def test_a_field_that_cannot_be_read_has_no_values():
    assert scheduler_cron.allowed("*/x", (0, 59)) == []
    assert scheduler_cron.allowed("nonsense", (0, 59)) == []


def test_a_value_of_a_field_is_a_number_or_the_name_of_a_day():
    assert scheduler_cron.cron_value("5", False) == 5
    assert scheduler_cron.cron_value("MON", True) == 1
    assert scheduler_cron.cron_value("sun", True) == 0
    assert scheduler_cron.cron_value("7", True) == 0, "7 is Sunday too"
    assert scheduler_cron.cron_value("7", False) == 7, "outside the day field it is just a number"


def test_a_value_that_cannot_be_read_is_nothing():
    assert scheduler_cron.cron_value("", False) is None
    assert scheduler_cron.cron_value("   ", False) is None
    assert scheduler_cron.cron_value("nonsense", False) is None


def test_a_field_matches_only_the_values_inside_it():
    assert scheduler_cron.match_field("50-59", 55) is True
    assert scheduler_cron.match_field("50-59", 49) is False
    assert scheduler_cron.match_field("*/10", 30) is True
    assert scheduler_cron.match_field("*/10", 35) is False


def test_a_field_outside_the_bounds_of_its_own_field_matches_nothing():
    # A minute field cannot hold 70, whatever it is compared with.
    assert scheduler_cron.match_field("70", 70, bounds=(0, 59)) is False


# ── when did it last run ───────────────────────────────────────────────────
#
# Guessing the period from the expression is not enough: a monthly job is
# not late because ten days passed, and a job every five minutes is not
# late because an hour passed.


def test_the_last_time_a_daily_job_ran_is_found():
    when = datetime(2026, 11, 10, 10, 0)
    assert scheduler_cron.previous_occurrence("0 8 * * *", when) == datetime(2026, 11, 10, 8, 0)


def test_the_last_time_a_job_of_every_five_minutes_ran_is_found():
    when = datetime(2026, 11, 10, 10, 3)
    assert scheduler_cron.previous_occurrence("*/5 * * * *", when) == datetime(2026, 11, 10, 10, 0)


def test_the_last_time_a_monthly_job_ran_is_found():
    when = datetime(2026, 11, 10, 10, 0)
    assert scheduler_cron.previous_occurrence("0 8 1 * *", when) == datetime(2026, 11, 1, 8, 0)


def test_the_last_time_a_weekly_job_ran_is_found():
    # 2026-11-10 is a Tuesday; the job runs on Mondays.
    when = datetime(2026, 11, 10, 10, 0)
    assert scheduler_cron.previous_occurrence("0 4 * * 1", when) == datetime(2026, 11, 9, 4, 0)


def test_the_last_run_is_never_in_the_future():
    when = datetime(2026, 11, 10, 10, 0)
    found = scheduler_cron.previous_occurrence("0 8 * * *", when)
    assert found is not None and found <= when


def test_a_job_that_fires_exactly_now_fired_at_that_moment():
    when = datetime(2026, 11, 10, 8, 0)
    assert scheduler_cron.previous_occurrence("0 8 * * *", when) == when


def test_a_schedule_that_can_never_fire_says_nothing():
    # The 31st of February: it has never happened and never will.
    when = datetime(2026, 11, 10, 10, 0)
    assert scheduler_cron.previous_occurrence("0 8 31 2 *", when) is None


def test_a_schedule_that_cannot_be_read_says_nothing():
    assert scheduler_cron.previous_occurrence("not a cron", datetime(2026, 11, 10)) is None


def test_an_empty_schedule_says_nothing():
    assert scheduler_cron.previous_occurrence("", datetime(2026, 11, 10)) is None


def test_a_schedule_of_a_yearly_job_is_found_a_year_back():
    when = datetime(2026, 11, 10, 10, 0)
    assert scheduler_cron.previous_occurrence("0 8 1 1 *", when) == datetime(2026, 1, 1, 8, 0)


# ── did the job miss its slot ──────────────────────────────────────────────


def _now(hour: int, minute: int) -> int:
    return int(datetime(2026, 11, 10, hour, minute).timestamp())


def test_a_job_that_ran_in_its_slot_is_not_late():
    now = _now(10, 30)
    ran_at = int(datetime(2026, 11, 10, 8, 0).timestamp())
    assert scheduler_cron.slot_missed("0 8 * * *", ran_at, now) is False


def test_a_job_that_missed_its_slot_is_late():
    now = _now(10, 30)
    ran_at = int(datetime(2026, 11, 9, 8, 0).timestamp())
    assert scheduler_cron.slot_missed("0 8 * * *", ran_at, now) is True


def test_a_job_of_every_five_minutes_is_not_late_because_an_hour_passed():
    # It ran five minutes ago: it is on time, whatever the hour says.
    now = _now(10, 30)
    ran_at = int(datetime(2026, 11, 10, 10, 25).timestamp())
    assert scheduler_cron.slot_missed("*/5 * * * *", ran_at, now) is False


def test_a_job_of_every_five_minutes_is_late_when_it_skipped_a_slot():
    now = _now(10, 30)
    ran_at = int(datetime(2026, 11, 10, 10, 10).timestamp())
    assert scheduler_cron.slot_missed("*/5 * * * *", ran_at, now) is True


def test_a_schedule_that_cannot_be_read_is_never_late():
    now = _now(10, 30)
    assert scheduler_cron.slot_missed("not a cron", 0, now) is False


def test_the_slot_of_a_job_is_the_occurrence_before_the_grace():
    now = _now(10, 30)
    assert scheduler_cron.last_slot("0 8 * * *", now) == datetime(2026, 11, 10, 8, 0)


def test_the_grace_keeps_a_job_that_just_ran_from_being_late():
    # The scheduler ticks every 30 seconds: the grace is there for the tick
    # that arrives late, not for a job that stopped.
    now = _now(10, 5)
    ran_at = int(datetime(2026, 11, 10, 9, 0).timestamp())
    assert scheduler_cron.slot_missed("0 * * * *", ran_at, now) is False


def test_the_grace_ends_and_the_job_is_late_again():
    now = _now(10, 15)
    ran_at = int(datetime(2026, 11, 10, 9, 0).timestamp())
    assert scheduler_cron.slot_missed("0 * * * *", ran_at, now) is True


def test_the_grace_is_ten_minutes():
    assert scheduler_cron.GRACE == 600


# ── the module of the scheduler re-exports the names ───────────────────────
#
# The cron arithmetic moved to its own module. Every caller that reached for
# a name of the scheduler has to keep finding it there, unchanged.


@pytest.mark.parametrize("name", [
    "GRACE",
    "previous_occurrence",
    "slot_missed",
    "last_slot",
    "_CRON_BOUNDS",
    "_CRON_DOW_NAMES",
    "_allowed",
    "_cron_dow_value",
    "_cron_value",
    "_cron_matches",
    "_match_field",
])
def test_the_scheduler_still_exposes_the_name(name: str):
    assert hasattr(scheduler, name), f"scheduler.{name} does not exist any more"


@pytest.mark.parametrize("name", [
    "GRACE",
    "previous_occurrence",
    "slot_missed",
    "last_slot",
    "_CRON_BOUNDS",
    "_CRON_DOW_NAMES",
    "_allowed",
    "_cron_dow_value",
    "_cron_value",
    "_cron_matches",
    "_match_field",
])
def test_the_name_of_the_scheduler_is_the_name_of_the_module(name: str):
    """The same object, not a copy that could drift apart."""
    assert getattr(scheduler, name) is getattr(scheduler_cron, {
        "_CRON_BOUNDS": "CRON_BOUNDS",
        "_CRON_DOW_NAMES": "CRON_DOW_NAMES",
        "_allowed": "allowed",
        "_cron_dow_value": "cron_dow_value",
        "_cron_value": "cron_value",
        "_cron_matches": "cron_matches",
        "_match_field": "match_field",
    }.get(name, name))


def test_the_module_of_the_cron_imports_nothing_of_the_app():
    """A helper module that imports the app can import the app back."""
    source = (ROOT / "ops_dashboard" / "scheduler_cron.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
            imported.update(f"{node.module or ''}.{alias.name}" for alias in node.names)
    assert not any(name.startswith(".") or name.startswith("ops_dashboard")
                   for name in imported), (
        f"the module of the cron imports the app: {sorted(imported)}")
