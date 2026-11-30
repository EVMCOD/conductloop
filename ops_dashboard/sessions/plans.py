"""The plan of a task as a list of steps, and how far along it is.

A session that works on a task usually says what it is going to do before it
does it: Claude Code writes a todo list (``TodoWrite``), the built-in runner
answers the first turn with a short plan in plain text. Both are the same
thing for the person watching: a checklist that moves.

This module turns either of those into the same shape — a list of steps with a
status — and answers the two questions the card in the chat asks: how much is
left (percent) and how long it will take (an estimate, from the pace of the
steps already finished).

The rules are deliberately simple, so the same plan always gives the same
numbers:

* a step is ``done``, ``in_progress`` or ``pending``;
* the percent is ``round(done / total * 100)``;
* the estimate is the mean time per finished step multiplied by the steps
  that are left. With no finished step there is no pace, and no estimate:
  saying "2 minutes left" without knowing anything would be a lie.
"""
from __future__ import annotations

import re

STEP_STATUSES = ("pending", "in_progress", "done")

# A line of a plan that is one step: "- [ ] do this", "1. do this", "* do this".
_CHECKBOX = re.compile(r"^\s*(?:[-*•]\s*)?\[([ xX~>-])\]\s*(.+?)\s*$")
_NUMBERED = re.compile(r"^\s*(?:\d+[.)]|[-*•])\s+(.+?)\s*$")


def _status_of(mark: str) -> str:
    if mark in ("x", "X"):
        return "done"
    if mark in ("~", ">"):
        return "in_progress"
    return "pending"


def parse_plan_steps(text: str) -> list[dict]:
    """The steps of a plan written as plain text.

    Lines with a checkbox (``- [ ]``, ``- [x]``, ``- [~]``) are steps with a
    known status; the other list lines (``1.``, ``-``) are steps that are
    still pending. Everything that is not a list line is ignored: a plan is
    usually a short prose answer with a list inside it.
    """
    steps: list[dict] = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        m = _CHECKBOX.match(line)
        if m:
            title = m.group(2).strip()
            if title:
                steps.append({"title": title, "status": _status_of(m.group(1))})
            continue
        m = _NUMBERED.match(line)
        if m:
            title = m.group(1).strip()
            # A line that is only a word or two is prose, not a step.
            if len(title) > 2:
                steps.append({"title": title, "status": "pending"})
    return steps


def normalize_todos(todos: object) -> list[dict]:
    """The todo list of a coding agent as steps.

    Claude Code sends a list of objects with a content, a status and an
    activeForm. Anything unexpected is dropped: a checklist with a broken
    step is worse than no checklist.
    """
    steps: list[dict] = []
    if not isinstance(todos, list):
        return steps
    for item in todos:
        if not isinstance(item, dict):
            continue
        title = str(item.get("content") or item.get("activeForm") or "").strip()
        if not title:
            continue
        raw = str(item.get("status") or "").strip().lower()
        if raw in ("completed", "complete", "done"):
            status = "done"
        elif raw in ("in_progress", "in progress", "active", "doing"):
            status = "in_progress"
        else:
            status = "pending"
        steps.append({"title": title[:200], "status": status})
    return steps


def normalize_steps(steps: object) -> list[dict]:
    """Steps that come from a stored event, whatever shape they have."""
    if not isinstance(steps, list):
        return []
    out: list[dict] = []
    for item in steps:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or item.get("content") or "").strip()
        if not title:
            continue
        raw = str(item.get("status") or "").strip().lower()
        status = raw if raw in STEP_STATUSES else "pending"
        out.append({"title": title[:200], "status": status})
    return out


def progress(steps: list[dict]) -> dict:
    """How far along the steps are: the counters the card shows."""
    total = len(steps)
    done = sum(1 for s in steps if s.get("status") == "done")
    active = next((s for s in steps if s.get("status") == "in_progress"), None)
    percent = int(round(done * 100 / total)) if total else 0
    return {"total": total, "done": done, "percent": percent,
            "active": active["title"] if active else None}


def estimate_eta(steps: list[dict], elapsed_s: float) -> int | None:
    """Seconds left, from the pace of the steps already finished.

    ``None`` when there is nothing to learn from: no step is finished yet (no
    pace) or there is nothing left to do (no time left).
    """
    info = progress(steps)
    if not info["total"]:
        return None
    if info["done"] >= info["total"]:
        return 0
    if not info["done"] or elapsed_s <= 0:
        return None
    pace = elapsed_s / info["done"]
    return int(round(pace * (info["total"] - info["done"])))
