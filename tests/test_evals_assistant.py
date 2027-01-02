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
    assert len(suite.cases) == 17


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


def test_a_heartbeat_that_repeats_itself_fails_the_case(monkeypatch):
    """Break the memory of the heartbeat: every beat tells everything again."""
    from ops_dashboard import db, nudges

    real = nudges.beat

    def forgetful(now=None):
        with db.get_connection() as conn:
            conn.execute("DELETE FROM nudges")
            conn.commit()
        return real(now)

    monkeypatch.setattr(nudges, "beat", forgetful)
    rep = runner.run([_suite()])
    assert "the-drop-is-told-once" in _failed(rep)


def test_a_heartbeat_without_a_night_fails_the_case(monkeypatch):
    """Break the night: the heartbeat speaks at any hour."""
    from ops_dashboard import nudges

    monkeypatch.setattr(nudges, "quiet", lambda ts: False)
    rep = runner.run([_suite()])
    assert "the-night-waits-for-the-morning" in _failed(rep)
    assert "the-drop-is-told-once" not in _failed(rep)


def test_a_heartbeat_blind_to_the_writes_and_the_agenda_fails_the_cases(monkeypatch):
    """Break two sources: the writes waiting and the events about to start."""
    from ops_dashboard import nudges

    monkeypatch.setattr(nudges, "_writes", lambda ts: [])
    monkeypatch.setattr(nudges, "_events", lambda ts: [])
    rep = runner.run([_suite()])
    assert {"a-write-waiting-is-told", "an-event-soon-is-told"} <= _failed(rep)
    assert "a-quiet-day-says-nothing" not in _failed(rep)


def test_the_checks_of_the_heartbeat():
    from ops_dashboard.evals import checks

    outcome = checks.Outcome(assistant={"briefing": "", "beats": [["Acme Shop GA users ↓ -60%"], []]})

    def run(spec: dict) -> bool:
        return checks.run_check(outcome, spec).passed

    assert run({"type": "assistant_nudges", "beat": 0, "contains": ["Acme Shop", "↓"]})
    assert not run({"type": "assistant_nudges", "beat": 0, "contains": ["sessions"]})
    assert not run({"type": "assistant_nudges", "beat": 0, "not_contains": ["Acme"]})
    assert run({"type": "assistant_nudges", "beat": 1, "count": 0})
    assert not run({"type": "assistant_nudges", "beat": 0, "count": 0})
    assert not run({"type": "assistant_nudges", "beat": 2, "count": 0})
