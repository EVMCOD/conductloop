"""The number of the task, in the deliverable (task #162).

The deliverable of a coding task is a branch: the pull request the owner
opens on GitHub, or the merge into the repository they already have. The
number of the task — what it moves of the product — used to stop at the
database (``session_tasks.metric``), so the branch said nothing about what
the task was for.

This module carries it:

* ``pull_title()`` and ``pull_body()`` are what the comparison URL of the
  pull request carries: GitHub pre-fills the form with them, so the owner
  only has to click;
* ``write()`` leaves the number and the summary of the task in a file of the
  branch, so a pull request opened by hand — or by another tool — shows it
  too, and the merge of the branch (``apply-local``) leaves it in the local
  repository.

The number is never invented here: it is the one ``objective.from_task()``
reads from the task (its ``metric`` field, its title, its prompt). A task
that names no number writes nothing at all — the answer there is the
question the session already asks.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .. import privacy
from . import objective, worktrees

# Where the trace of a task lives in the repository: one file per task, in
# the branch, with the number it moves and its summary.
TRACE_DIR = ".conductloop"

# How long the parts of the trace may be: it is a card in a pull request,
# not a chapter.
MAX_SUMMARY_CHARS = 160
MAX_REQUEST_CHARS = 600
MAX_NUMBER_CHARS = 120


def trace_path(task_id: Any) -> str:
    """The path of the trace of the task, inside the repository."""
    try:
        tid = int(task_id)
    except (TypeError, ValueError):
        tid = 0
    return f"{TRACE_DIR}/task-{tid}.md"


# ── the text of the trace ──────────────────────────────────────────────────

def number_of(task: dict[str, Any]) -> str | None:
    """The number the task moves, or None when it names none."""
    return objective.from_task(task)


def summary_of(task: dict[str, Any]) -> str:
    """The summary of the task: its title, in one clean line."""
    return privacy.shorten(privacy.scrub(task.get("title")), MAX_SUMMARY_CHARS)


def request_of(task: dict[str, Any]) -> str:
    """What the task asked for: its prompt, in one clean paragraph."""
    return privacy.shorten(privacy.scrub(task.get("prompt")), MAX_REQUEST_CHARS)


def render(task: dict[str, Any]) -> str | None:
    """The content of the trace of the task.

    None when the task names no number: nothing is written that pretends to
    be one.
    """
    number = number_of(task)
    if not number:
        return None
    tid = task.get("id")
    summary = summary_of(task)
    lines = [f"# Task #{tid}", ""]
    lines.append(f"**The number this task moves:** {number}")
    if summary:
        lines += ["", f"**The task:** {summary}"]
    request = request_of(task)
    if request:
        lines += ["", f"**What was asked:** {request}"]
    return "\n".join(lines) + "\n"


# ── the trace in the repository ────────────────────────────────────────────

def write(root: str | Path, task: dict[str, Any]) -> str | None:
    """Leave the trace of the task in the repository at ``root``.

    The path of the file it wrote, or None when the task names no number
    (nothing is written that pretends to be one) or when the file could not
    be written.
    """
    content = render(task)
    if content is None:
        return None
    path = trace_path(task.get("id"))
    try:
        target = Path(root) / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    except OSError:
        return None
    return path


def carries(repo_path: str | Path, branch: str, task_id: Any) -> bool:
    """Whether the branch already carries the trace of the task."""
    if not repo_path or not branch:
        return False
    try:
        r = worktrees._git(repo_path, "show", f"{branch}:{trace_path(task_id)}", check=False)
    except worktrees.WorktreeError:
        return False
    return r.returncode == 0


# ── the pull request ───────────────────────────────────────────────────────

def pull_title(task: dict[str, Any]) -> str:
    """The title GitHub pre-fills in the pull request of the task.

    It carries the number of the task: the pull request says what it is
    for before anybody reads the diff.
    """
    tid = task.get("id")
    summary = summary_of(task) or f"task #{tid}"
    title = f"task #{tid}: {summary}"
    number = number_of(task)
    if number:
        title = f"{title} ({privacy.shorten(number, MAX_NUMBER_CHARS)})"
    return title


def pull_body(task: dict[str, Any]) -> str:
    """The body GitHub pre-fills in the pull request of the task."""
    tid = task.get("id")
    summary = summary_of(task)
    lines: list[str] = []
    number = number_of(task)
    if number:
        lines += [f"**The number this task moves:** {number}", ""]
    lines.append(f"**Task:** #{tid}" + (f" — {summary}" if summary else ""))
    request = request_of(task)
    if request:
        lines += ["", request]
    return "\n".join(lines)
