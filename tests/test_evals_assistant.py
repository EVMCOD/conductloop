"""The offline evals of the assistant exam (suite ``assistant-morning``).

The suite must pass its required cases, and FAIL when the product breaks: a
briefing that forgets the decisions must turn it red. The two known gaps are
the hours of the calendar."""
from __future__ import annotations

import json
import os
from pathlib import Path

import yaml

from ops_dashboard.evals import runner

ROOT = Path(__file__).resolve().parent.parent
EVALS = ROOT / "evals"
CI = ROOT / ".github" / "workflows" / "ci.yml"


def _suite():
    return runner.discover(runner.default_evals_dir(), ["assistant-morning"])[0]


def _failed(rep) -> set[str]:
    return {c["key"] for c in rep["cases"] if not c["passed"]}


def test_the_suite_is_registered_like_the_others():
    suite = _suite()
    assert suite.target == "assistant.morning"
    assert suite.target in runner.TARGETS
    assert len(suite.cases) == 12


def test_the_required_cases_pass_offline():
    rep = runner.run([_suite()])
    broken = {c["key"] for c in rep["cases"] if c["required"] and not c["passed"]}
    assert broken == set(), broken


def test_the_hours_of_the_calendar_are_required():
    """The two cases about the hour of the calendar were known gaps until the
    agenda moved to the zone of the owner: now every case is required."""
    cases = _suite().cases
    assert all(c.required for c in cases)
    assert not [c.key for c in cases if c.known_gap]


def test_the_exam_asks_no_model():
    def _boom(*a, **k):
        raise AssertionError("the assistant exam must not call a provider")

    rep = runner.run([_suite()], provider_factory=_boom)
    broken = {c["key"] for c in rep["cases"] if c["required"] and not c["passed"]}
    assert broken == set(), broken


def test_a_briefing_without_decisions_fails_the_case(monkeypatch):
    from ops_dashboard import db

    monkeypatch.setattr(db, "list_decisions", lambda **kw: [])
    rep = runner.run([_suite()])
    assert "the-decision-is-in-the-briefing" in _failed(rep)


def test_a_briefing_that_ignores_the_tasks_fails_the_cases(monkeypatch):
    """Break the tasks: the briefing never reads the tasks of the owner."""
    from ops_dashboard import db_usertodos

    monkeypatch.setattr(db_usertodos, "add_user_todo", lambda *a, **k: 0)
    rep = runner.run([_suite()])
    assert {"a-task-due-today-is-in-the-briefing", "an-overdue-task-is-in-the-briefing"} <= _failed(rep)


def test_the_zone_of_the_machine_is_restored():
    before = os.environ.get("TZ")
    runner.run([_suite()])
    assert os.environ.get("TZ") == before


def test_the_ci_runs_the_suite_as_a_blocking_step():
    steps = yaml.safe_load(CI.read_text(encoding="utf-8"))["jobs"]["test"]["steps"]
    found = [s for s in steps if "--suite assistant-morning" in str(s.get("run", ""))]
    assert found, "the CI does not run the assistant exam"
    assert not any(s.get("continue-on-error") for s in found)


def test_the_suite_file_is_valid_json():
    data = json.loads((EVALS / "assistant-morning" / "evals.json").read_text(encoding="utf-8"))
    assert data["conductloop"]["target"] == "assistant.morning"


def test_a_briefing_that_does_not_sort_the_mail_fails_the_cases(monkeypatch):
    """Break the triage: every message is noise, so nothing waits for the owner."""
    from ops_dashboard import email_inbox

    monkeypatch.setattr(email_inbox, "classify_email", lambda *a, **k: email_inbox.NOISE)
    rep = runner.run([_suite()])
    assert {"an-urgent-mail-is-in-the-briefing", "a-newsletter-is-left-out"} <= _failed(rep)


def test_a_tool_that_drops_the_day_fails_the_reminder_case(monkeypatch):
    """Break the reminder: the tool forgets the day it is due."""
    from ops_dashboard import db

    real = db.add_user_todo
    monkeypatch.setattr(db, "add_user_todo", lambda *a, **k: real(*a, **{**k, "due_date": None}))
    rep = runner.run([_suite()])
    assert "a-reminder-of-the-chat-reaches-its-day" in _failed(rep)
