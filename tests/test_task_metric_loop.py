"""The number of a task is the number the task declares (task #163).

The loop of this repository wrote seven tasks for itself between the 156 and
the 162, and each of them declares a number under its own "METRIC:" label.
Before this task, one of the seven got its number back (with the label
inside it), three got nothing, and the other three got a sentence that is
not a number of the product. Now the seven get their own number back, and a
piece that names a metric but carries no measurement never comes back.

The seven tasks are the fixtures of tests/loop_task_fixtures.py: the test
does not need the database of the person who runs it.
"""
from __future__ import annotations

import pytest
from loop_task_fixtures import LOOP_TASKS

from ops_dashboard.sessions import objective

IDS = [str(task["id"]) for task in LOOP_TASKS]


@pytest.mark.parametrize("task", LOOP_TASKS, ids=IDS)
def test_the_number_of_a_task_is_the_number_it_declares(task):
    """Each task of the loop gets back exactly the number it declares."""
    assert objective.from_task(dict(task)) == task["number"]


@pytest.mark.parametrize("task", LOOP_TASKS, ids=IDS)
def test_the_label_of_the_number_does_not_travel_with_it(task):
    assert "METRIC:" not in objective.from_task(dict(task))


def test_the_seven_tasks_of_the_loop_are_the_seven():
    """The fixtures are the tasks of the loop, and each of them declares one."""
    assert len(LOOP_TASKS) == 7
    assert all(task["number"] for task in LOOP_TASKS)


# ── the three defects the task names ───────────────────────────────────────

def test_a_number_that_is_already_decided_is_not_decided_again():
    """The field of the task is the number: it comes back as it is."""
    task = dict(title="t", prompt="the evals score goes to 52/52", metric="52/52 of the evals")
    assert objective.from_task(task) == "52/52 of the evals"
    # Even a field that names no measurement is the number: the field is the
    # explicit channel, and nothing decides it again.
    task = dict(title="t", prompt="the evals score goes to 52/52", metric="the number of the task")
    assert objective.from_task(task) == "the number of the task"


def test_a_piece_that_names_the_metric_but_not_its_number_is_not_a_number():
    """The sentence of the task #158 and the answer of the routes (#160)."""
    assert objective.extract(
        "A coding task that is born in the chat must say which number of the "
        "product it moves (an evals score, the share of routes that answer 500, a time)."
    ) is None
    assert objective.extract('those routes answer 409 "platform_unsupported".') is None


def test_the_vocabulary_knows_the_numbers_the_loop_keeps():
    """The numbers of the loop are found without the label that introduces them.

    The task #156 is the one that declares a target and not a number ("the
    suite "coding" exists"), so it has no measurement to be found by: it
    comes back through its label, which is the explicit channel.
    """
    for task in LOOP_TASKS:
        if task["id"] == 156:
            continue
        assert objective.extract(task["number"]) == task["number"], task["id"]


@pytest.mark.parametrize("text", [
    "0 routes that answer 500 to a body that is not a JSON object",
    "0 failures in the Windows job of the CI (today: 44)",
    "0 minutes of a session spent with the CLI quiet while the session has nothing else to do",
    "100% of the branches of a coding task that declares a number carry it (today: 0)",
    "100% of the new coding tasks carry the number they move (today: 0 of the last 40)",
    "0 coding tasks blocked by an environment that could have been checked before the first turn",
    "the count of the routes that answer 500 goes to 0",
    "the share of the sessions that end waiting is 0%",
    "the share of the pull requests that carry the number is 100%",
])
def test_the_numbers_of_the_product_are_numbers(text):
    assert objective.extract(text) == text


@pytest.mark.parametrize("text", [
    "add a test to route 7",
    "those routes answer 409 platform_unsupported",
    "a task that is born in the chat must say which number of the product it moves",
    "fix the bug in app.py",
])
def test_the_words_that_name_no_number_of_the_product_are_not_numbers(text):
    assert objective.extract(text) is None


def test_a_label_in_the_middle_of_a_sentence_is_not_a_declaration():
    """The label of the task #163 is quoted in a sentence: it declares nothing."""
    assert objective.extract(
        '1 of the 7 gets back the number it declares, and even that one comes '
        'back with the label "METRIC:" inside it.'
    ) is None


def test_the_sentence_the_app_writes_is_a_label():
    """The tasks of a goal that is behind open with "The number this task moves:"."""
    prompt = ("The number this task moves: Revenue, last 7 days (320 of 500).\n\n"
              "Find what moved the number this week.\n\nBusiness: acme.")
    assert objective.extract(prompt) == "Revenue, last 7 days (320 of 500)."
    assert objective.extract("El número que mueve esta tarea: las ventas de la semana (320 de 500).") \
        == "las ventas de la semana (320 de 500)."


def test_a_line_of_code_of_the_prompt_is_not_the_number():
    """A task that declares its number is not given a line of its code instead.

    The steps of a task dictated to an agent carry code; a line of it that
    names the evals next to a line with a percentage used to be taken as the
    number of the task, and the trace of the branch said so.
    """
    prompt = ("The number this task moves: the things the assistant tells the owner go from 0 to "
              "every new one.\n\nSTEP 1\n~~~~\nfrom ops_dashboard.evals import checks\n"
              'outcome = checks.Outcome(assistant={"beats": [["Acme GA users -60%"]]})\n~~~~')
    assert objective.extract(prompt) == "the things the assistant tells the owner go from 0 to every new one."


def test_the_trace_of_a_branch_reads_back_its_number():
    """The trace writes "**The number this task moves:** X": reading it gives X."""
    from ops_dashboard.sessions import trace
    task = {"id": 7, "title": "Raise the evals", "prompt": "METRIC: the evals score goes to 52/52"}
    text = trace.render(task)
    assert text is not None
    assert objective.extract(text) == "the evals score goes to 52/52"


def test_the_number_of_a_task_is_a_line_and_not_a_paragraph():
    long = "the evals score goes from 48/48 to 52/52 " + "and more " * 40
    number = objective.from_task(dict(metric=long))
    assert len(number) <= objective.MAX_METRIC_CHARS
    assert number.startswith("the evals score goes from 48/48 to 52/52")
