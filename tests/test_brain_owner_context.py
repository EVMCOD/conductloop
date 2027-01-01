"""The brain sees the decisions and the tasks of the owner when asked.

"What did we decide about the price?" and "what do I have pending today?"
are questions of an assistant: the brain puts the recent decisions, or the
open tasks (with the ones due today and the overdue ones marked), at the top
of its context, and only when the question asks for them.
"""
from __future__ import annotations

import os
import time
from datetime import date, datetime, timedelta
from datetime import time as dtime

import pytest

from ops_dashboard import brain_context
from ops_dashboard.evals import runner


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(tmp_path / "c.db"))
    import ops_dashboard.db as _db
    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "c.db")
    _db.init_db()
    old = os.environ.get("TZ")
    os.environ["TZ"] = "Europe/Madrid"
    time.tzset()
    yield _db
    if old is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = old
    time.tzset()


def _start_of(day: date) -> int:
    return int(datetime.combine(day, dtime.min).astimezone().timestamp())


@pytest.mark.parametrize("question", [
    "What did we decide about the price?", "Which decisions did I take this week?",
    "¿Qué decidimos sobre el precio?", "Recuérdame la decisión del plan Pro",
    "¿Qué acordamos con Ana?",
])
def test_a_question_about_a_decision_asks_for_them(question):
    assert brain_context.DECISION_KEYWORDS.search(question)


@pytest.mark.parametrize("question", [
    "What do I have pending today?", "Show me my tasks", "What is overdue?",
    "¿Qué tareas tengo?", "¿Qué tengo que hacer hoy?", "¿Qué va atrasado?",
])
def test_a_question_about_the_work_asks_for_the_tasks(question):
    assert brain_context.TASK_KEYWORDS.search(question)


@pytest.mark.parametrize("question", ["¿Cuánto he facturado?", "How is the traffic of Acme?"])
def test_other_questions_ask_for_neither(question):
    assert not brain_context.DECISION_KEYWORDS.search(question)
    assert not brain_context.TASK_KEYWORDS.search(question)


def test_the_decisions_are_listed_newest_first_with_what_was_chosen(env):
    from ops_dashboard import db_decisions
    now = int(time.time())
    db_decisions.add_decision("Move Acme to yearly plans", "Yearly plans only", decided_at=now - 5 * 86400)
    db_decisions.add_decision("Raise the price of the Acme Pro plan", "From 29 to 39 euros a month",
                              decided_at=now - 86400)
    block = brain_context._build_decisions_context("what did we decide?")
    assert block.startswith("Recent decisions of the owner (2):")
    assert block.index("Raise the price") < block.index("Move Acme to yearly plans")
    assert "Raise the price of the Acme Pro plan — From 29 to 39 euros a month" in block


def test_no_decisions_is_no_block(env):
    assert brain_context._build_decisions_context("what did we decide?") == ""


def test_the_tasks_are_marked_by_the_local_day_and_the_done_ones_left_out(env):
    from ops_dashboard import db_usertodos
    today = date.today()
    db_usertodos.add_user_todo("Call Ana", due_date=_start_of(today))
    db_usertodos.add_user_todo("Renew the domain", due_date=_start_of(today - timedelta(days=1)))
    db_usertodos.add_user_todo("Pay the hosting", due_date=_start_of(today + timedelta(days=2)))
    db_usertodos.add_user_todo("Write the newsletter")
    done = db_usertodos.add_user_todo("Old chore", due_date=_start_of(today))
    db_usertodos.update_user_todo(done, status="done")
    block = brain_context._build_tasks_context("what is pending?")
    assert block.startswith("Open tasks of the owner (4):")
    assert "Call Ana (due today)" in block
    assert f"Renew the domain (overdue since {(today - timedelta(days=1)).isoformat()})" in block
    assert f"Pay the hosting (due {(today + timedelta(days=2)).isoformat()})" in block
    assert "  - Write the newsletter\n" in block + "\n"
    assert "Old chore" not in block
    # The overdue one first, the one without a day last.
    assert block.index("Renew the domain") < block.index("Call Ana") < block.index("Write the newsletter")


def test_the_tasks_of_one_business_only(env):
    from ops_dashboard import db_usertodos
    db_usertodos.add_user_todo("Call Ana", project_key="acme")
    db_usertodos.add_user_todo("Fix the other shop", project_key="other")
    block = brain_context._build_tasks_context("what is pending?", project_key="acme")
    assert "Call Ana" in block
    assert "Fix the other shop" not in block


def test_a_brain_that_drops_the_blocks_fails_the_exam(monkeypatch):
    """Break the brain: it never builds the two blocks."""
    from ops_dashboard import brain
    monkeypatch.setattr(brain, "_build_decisions_context", lambda *a, **k: "")
    monkeypatch.setattr(brain, "_build_tasks_context", lambda *a, **k: "")
    suite = runner.discover(runner.default_evals_dir(), ["brain-rag"])[0]
    rep = runner.run([suite])
    failed = {c["key"] for c in rep["cases"] if not c["passed"]}
    assert {"rag-decisions-context", "rag-tasks-context"} <= failed
