"""The number of the product a task moves (task #158, task #163).

For two months the queue of this repository filled itself with work that moved
no number — "add tests to route X", forty times in a row — because nothing
asked for one. The directive of the loop (docs/SELF-IMPROVEMENT.md) says: one
task, one objective, one number (an eval score, the share of routes that
answer 500, a time). A task that names no number is not started: the session
asks for it in its first turn and the task goes back to the queue.

This module is the one that decides whether a text names a number. It is a
heuristic on purpose: it runs on every message of the chat and on every task
of the queue, and it must never cost a provider round trip. The numbers it
knows are the ones this product keeps (an eval score, the share of routes
that answer 500, a time). A task that names none of them names nothing, and
that is the whole point of the task.

Two channels, and the explicit one comes first:

1. the explicit channel — the label that introduces the number ("METRIC: 0
   routes that answer 500") and the ``metric`` field of the task. What the
   person declares there is the number, and the label is a marker that does
   not travel with it;
2. the heuristic — the piece of the text that says what is measured and how
   much of it ("the evals score goes from 48/48 to 52/52"). A piece that
   names a metric but carries no measurement is not a number: "route 7" and
   "409 platform_unsupported" are not numbers of the product.

Where the number is read from, in this order:

1. the ``metric`` field of the task (what the person answered when the
   session asked, what the runner wrote), as it is: a number that is already
   decided is not decided again;
2. the title of the task;
3. the prompt of the task (the message the person wrote).

So the objective can be written in the task itself, and the session reads it
from there.
"""
from __future__ import annotations

import re
from typing import Any

# How long the number of a task may be: it is a line in a card and a line in
# a prompt, not a paragraph.
MAX_METRIC_CHARS = 200

# The reason a task carries when it goes back to the queue for want of a
# number. It is a marker as well as a message: the chat finds the task that
# is waiting for its answer by it.
MISSING_REASON = "the task names no number of the product"

# The label that introduces the number of a task ("METRIC: 0 routes that
# answer 500"). It is a marker and not part of the number: the number is
# what follows it. The sentence the app writes itself is a label too: "The
# number this task moves:" opens the tasks a goal that is behind creates
# (business_goals), the prompt of a session (runner) and the trace of a
# branch (trace); "El número que mueve esta tarea:" is the same in Spanish.
# Without it a task that declared its number got none, or a line of code of
# its prompt that happened to carry a percentage.
_LABEL = re.compile(r"^[\s>*_#`\-]*(?:metric|m[eé]trica|"
                    r"(?:the\s+)?number(?:\s+(?:this|the)\s+task\s+moves)?|"
                    r"(?:el\s+)?n[uú]mero(?:\s+que\s+mueve(?:\s+(?:esta|la)\s+tarea)?)?)"
                    r"\s*[:：]\s*[*_]*\s*", re.I)

# The things the product keeps: a number in front of one of them is a number
# of the product ("0 routes that answer 500", "44 failures of a job").
_THING = (r"(?:routes?|requests?|endpoints?|pages?|queries|notes?|users?|"
          r"tasks?|branches|sessions?|pull requests?|jobs?|failures?|errors?|cases?)")

# The count or the share of a thing the product keeps ("the count of the
# routes", "the share of the branches of a coding task").
_COUNT_FAMILY = (r"(?:count|number|percentage|ratio|share) of (?:the )?(?:\w+[- ]){0,2}"
                 r"(?:" + _THING + r")\b")
_COUNT_METRIC = re.compile(r"\b" + _COUNT_FAMILY, re.I)

# The words that name a number of the product. Deliberately narrow: "add a
# test to route X" names nothing, and "route 7" is a route, not a number of
# the product. The phrases are the ones the directive names — an eval score,
# the share of routes that answer 500, a time — and the ones the loop of
# this repository keeps: the share of the branches, of the tasks, of the
# sessions or of the pull requests, the count of the routes, the failures of
# a job of the CI, the minutes a session spends idle.
_METRIC_WORD = re.compile(
    r"\b(?:evals?\b|eval[ -]score|benchmark[ -]score|"
    r"(?:routes?|requests?|endpoints?|branches?|tasks?|sessions?|pull requests?) "
    r"(?:that |which )?(?:answer|answers|return|returns)\b|"
    r"(?:share|number|percentage|ratio|count) of (?:the )?500s?\b|"
    + _COUNT_FAMILY + r"|"
    r"\d+\s*%\s+of (?:the )?(?:\w+\s+){0,2}(?:routes?|requests?|endpoints?|branches?|tasks?|"
    r"sessions?|pull requests?|failures?|jobs?)|"
    r"failures? (?:of|in|on) (?:the |a )?(?:\w+ ){0,3}(?:job|workflow|build|CI)\b|"
    r"(?:minutes?|hours?) (?:of|spent|a|the) [^.;]{0,24}(?:session|idle|quiet)\b|"
    r"\d+(?:[.,]\d+)?\s+(?:\w+[- ]){0,2}(?:" + _THING + r")\b|"
    r"zero[- ]?500|error rate|failure rate|crash rate|"
    r"response time|latency\b|ttfb\b|ttft\b|time to first token|"
    r"throughput|startup time|boot time|cold start|build time|"
    r"coverage\b|p95\b|p99\b)\b", re.I)

# A measured number: one with a unit, a share or a fraction ("52/52", "0 %",
# "200 ms"), a fraction of a count ("18 of the 23 blocks") or a count of the
# things the product keeps ("0 routes", "44 failures"). A bare "5" is a
# route, not a number of the product.
_MEASURED = re.compile(r"\d+(?:[.,]\d+)?\s*(?:%|/\d+|ms\b|secs?\b|seconds?\b|mins?\b|"
                       r"minutes?\b|hours?\b|hrs?\b|points?\b)"
                       r"|\d+(?:[.,]\d+)?\s+of\s+(?:the\s+)?(?:\w+\s+){0,2}\d+"
                       r"|\d+(?:[.,]\d+)?\s+(?:\w+[- ]){0,2}(?:" + _THING + r")\b", re.I)

# A bare number that answers a count or a share ("the count of the routes
# that answer 500 goes to 0"). It is the measurement of the count, unless it
# is the number the count is about: the 500 that the routes answer is not a
# measurement of the product, it is the name of the thing they answer.
_COUNTED = re.compile(r"(?<!\d)(?<!answer )(?<!answers )(?<!return )(?<!returns )(?<!respond )"
                      r"(?<!responds )(?<!code )(?<!status )(?<!http )\d+(?:[.,]\d+)?", re.I)

# The pieces of a text: a sentence, a line, a semicolon, and the "so that"
# that joins the task to its number ("add the test so the evals go to 52/52").
# The number of a task is usually in the same piece as the words that name
# it, and when it is not, it is in the next one ("Bring the evals up. Target:
# 52/52.").
_CLAUSE = re.compile(r"[\n\r;]+|(?<=[.!?])\s+|\b(?:so that|so|in order to|because)\b\s+")

# The question the session asks when the task names no number.
QUESTIONS: dict[str, str] = dict()
QUESTIONS["en"] = ("Which number of the product does this task move? An eval score, the "
                   "share of routes that answer 500, a time — say it like \"the evals "
                   "score goes from 48/48 to 52/52\".")
QUESTIONS["es"] = ("¿Qué número del producto mueve esta tarea? Una puntuación de las "
                   "evals, la proporción de rutas que responden 500, un tiempo: dilo "
                   "como «las evals pasan de 48/48 a 52/52».")


def question() -> str:
    """The question the session asks, in the language of the person."""
    from .. import i18n

    try:
        return QUESTIONS[i18n.current_locale()]
    except Exception:
        return QUESTIONS["en"]


def _compact(text: str) -> str:
    """One line, cut at a word."""
    line = " ".join(str(text or "").split())
    if len(line) <= MAX_METRIC_CHARS:
        return line
    cut = line[:MAX_METRIC_CHARS].rsplit(" ", 1)[0].rstrip(" ,;:.-")
    return (cut + "…") if cut else line[:MAX_METRIC_CHARS]


def _clauses(text: str) -> list[str]:
    return [c.strip() for c in _CLAUSE.split(text or "") if c and c.strip()]


def _declared(clause: str) -> str | None:
    """The number a labelled clause declares, without the label."""
    match = _LABEL.match(clause)
    if not match:
        return None
    return clause[match.end():].strip() or None


def _measures(text: str) -> bool:
    """Whether the piece carries a measurement of the product."""
    if _MEASURED.search(text):
        return True
    # The number of a count or of a share may be a bare number ("the count of
    # the routes that answer 500 goes to 0").
    return bool(_COUNT_METRIC.search(text) and _COUNTED.search(text))


def extract(text: str) -> str | None:
    """The number the text names, or None when it names none.

    The explicit channel comes first: a clause that a label introduces
    ("METRIC: 0 routes that answer 500") declares the number, and the label
    is a marker that does not travel with it.

    The heuristic comes second: the number is the piece of the text that says
    both what is measured (an eval score, the share of 500s, a time) and how
    much of it ("from 48/48 to 52/52"). A piece that names the metric but
    carries no measurement is not a number, so "409 platform_unsupported" and
    "a task that is born in the chat must say which number it moves" never
    come back. What comes back is the piece itself, so the card of the task
    and the prompt of the session show the same words the person wrote.
    """
    clauses = _clauses(text)
    for clause in clauses:
        declared = _declared(clause)
        if declared:
            return _compact(declared)
    for i, clause in enumerate(clauses):
        if not _METRIC_WORD.search(clause):
            continue
        window = clause
        if not _measures(window):
            # The number may sit in the piece before or after it.
            for j in (i - 1, i + 1):
                if 0 <= j < len(clauses) and _measures(clauses[j]):
                    window = (clauses[j] + " " + clause) if j < i else (clause + " " + clauses[j])
                    break
        if _measures(window):
            return _compact(window)
    return None


def names_a_number(text: str) -> bool:
    """Whether the text names a number of the product."""
    return extract(text) is not None


def answer_metric(text: str) -> str | None:
    """The number of an answer to the question of the session.

    The answer may be a sentence that names the metric ("the evals score from
    48/48 to 52/52") or the measurement itself ("52/52", "0 %", "200 ms"):
    both are answers. A bare number without a unit is not ("route 5"), and
    neither is a sentence that names no number at all.
    """
    found = extract(text)
    if found:
        return found
    body = " ".join(str(text or "").split())
    if body and len(body) <= 120 and _MEASURED.search(body):
        return _compact(body)
    return None


def from_task(task: dict[str, Any]) -> str | None:
    """The number a task moves, read from the task itself.

    The field first, as it is: the field is the explicit channel (what the
    person answered when the session asked, what the runner wrote), and a
    number that is already decided is not decided again. Then the title, then
    the prompt: the objective can be written in any of them.
    """
    declared = str(task.get("metric") or "").strip()
    if declared:
        return _compact(declared)
    for text in (task.get("title"), task.get("prompt")):
        found = extract(str(text or ""))
        if found:
            return found
    return None


def gate_applies(task: dict[str, Any]) -> bool:
    """Whether this task has to name a number before the session starts.

    The gate is on the tasks the loop creates on its own — the ones born in
    the chat, which is where the queue of cheap work came from. A task the
    person wrote by hand (the sessions page) is their own call: they wrote it,
    they know why.
    """
    return str(task.get("created_by") or "") == "chat"
