"""The truth of the queue of the loop (task #305).

The loop leaves its work on a branch of the repository and waits for a person.
But the work is integrated in many ways: the person merges the branch with one
click (``apply-local``), the pull request is merged on GitHub, the branch is
deleted by hand, the worktree is pruned. The queue of the app kept saying
"waiting for a review" for work that had landed long before: on the live
database of 31 December 2026, **109 of the 114 tasks that were waiting were
already in ``main``**, the branch of 110 of them was gone, and not one of the
114 carried the commits of its branch — so there was nothing to review and
nothing to see.

This module reconciles the two truths:

* the state of the loop (the tasks that wait);
* the state of the repository (what is integrated, what is still ahead).

Three answers per task:

``applied``
    The base branch already has the work of the task. The task is closed as
    ``done`` with a note that says why: the loop did not approve it, a hand
    integrated it, and the rules that went into it are measured the way they
    are measured everywhere else (a rescue only when the session of the task
    had failed).
``reviewable``
    The branch has commits the base does not have: the work waits for a
    person, and the card says what is waiting and where.
``lost``
    The branch is gone and the base does not have the work: there is nothing
    to review and nothing that will be. The task is ``blocked`` with the
    reason, and the failure goes to the learning system — a work that nobody
    can take is a lesson.

The module never raises and never writes in the repository: it reads the
history (through the allow-list of ``worktrees``) and writes what it finds in
the database of the loop. A run that cannot read the repository says so and
changes nothing.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any

from . import worktrees

log = logging.getLogger("conductloop.reconcile")

# The three answers, and the one that says "the repository could not be read".
APPLIED = "applied"
REVIEWABLE = "reviewable"
LOST = "lost"
UNKNOWN = "unknown"

# How many tasks it reads at a time (the page of the store).
PAGE = 500

# How many tasks the answer names (the rest is a number).
MAX_LISTED = 50

# The note that goes on a task whose work was already in the base.
APPLIED_NOTE = ("already applied: the work of this task was already in {base}"
                "{sha_part}; the reconciliation found it on {date}")
# The reason a task goes to ``blocked``: there is nothing to review.
LOST_NOTE = ("the work of this task is gone: the branch of its session is not "
             "there any more and {base} does not have its commits")

# The marks that the note leaves on the summary of the task. They are stable
# (the report of the night reads them) and they say what happened, in the
# words of the person.
APPLIED_MARKER = "[already applied:"
LOST_MARKER = "[the work of this task is gone:"


def _now() -> int:
    return int(time.time())


def _date(ts: int | None = None) -> str:
    stamp = time.localtime(ts if ts is not None else _now())
    return time.strftime("%Y-%m-%d", stamp)


def _shas_of(task: dict[str, Any]) -> list[str]:
    """The commits recorded on a task (the column ``commits``)."""
    raw = task.get("commits")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw or "[]")
        except (TypeError, ValueError):
            raw = []
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        if isinstance(item, dict) and item.get("sha"):
            out.append(str(item["sha"]))
        elif isinstance(item, str) and item:
            out.append(item)
    return out


def _owner_of(task: dict[str, Any]) -> int | None:
    for key in ("owner_session_id", "assigned_session_id"):
        value = task.get(key)
        try:
            if value:
                return int(value)
        except (TypeError, ValueError):
            continue
    return None


class _Repository:
    """What one repository says about the work, read once.

    The trace of the tasks in the base (``git log``) is read once and kept:
    114 tasks of a queue are 114 questions answered with one read of the
    history.
    """

    def __init__(self, repo_path: str, base_ref: str) -> None:
        self.repo_path = repo_path
        self.base_ref = base_ref
        self._traces: dict[int, list[str]] | None = None

    @property
    def traces(self) -> dict[int, list[str]]:
        if self._traces is None:
            try:
                self._traces = worktrees.task_commits_in_base(self.repo_path, self.base_ref)
            except Exception:
                log.debug("the history of %s could not be read", self.base_ref, exc_info=True)
                self._traces = {}
        return self._traces

    def state(self, branch: str) -> dict[str, Any]:
        try:
            return worktrees.branch_state(self.repo_path, self.base_ref, branch)
        except Exception:
            log.debug("the branch %s could not be read", branch, exc_info=True)
            return {"exists": False, "head": "", "ahead": 0, "integrated": False,
                    "base_exists": False, "repo": ""}


def verdict(repo: _Repository, task: dict[str, Any]) -> dict[str, Any]:
    """What the repository says about the work of a task.

    ``state`` is one of ``applied`` (the base already has the work),
    ``reviewable`` (the branch has commits the base does not have), ``lost``
    (there is nothing to review and nothing in the base) or ``unknown`` (the
    repository could not be read).
    """
    tid = int(task.get("id") or 0)
    branch = str(task.get("branch") or "")
    out: dict[str, Any] = {"task_id": tid, "state": UNKNOWN, "branch": branch,
                           "ahead": 0, "head": "", "sha": "", "detail": ""}
    if not branch or not repo.base_ref:
        out["detail"] = "the task has no branch of its own"
        return out
    state = repo.state(branch)
    out["ahead"] = int(state.get("ahead") or 0)
    out["head"] = str(state.get("head") or "")
    if not state.get("base_exists"):
        out["detail"] = f"the base {repo.base_ref} is not there any more"
        return out
    if state.get("exists") and out["ahead"] > 0:
        # There is something to review: the branch is ahead of the base.
        out["state"] = REVIEWABLE
        out["detail"] = f"{out['ahead']} commit(s) to review on {branch}"
        return out
    # The branch is gone, or it is level with the base: the base may still
    # have the work of the task (the branch was pruned after the merge).
    shas = repo.traces.get(tid) or []
    if shas:
        out["state"] = APPLIED
        out["sha"] = shas[0]
        out["detail"] = f"the work of the task is already in {repo.base_ref}"
        return out
    for sha in _shas_of(task):
        # The commit that the session wrote on the task, and the base has it.
        if worktrees.sha_in_base(repo.repo_path, repo.base_ref, sha):
            out["state"] = APPLIED
            out["sha"] = sha
            out["detail"] = f"the work of the task is already in {repo.base_ref}"
            return out
    if state.get("exists") and state.get("integrated"):
        # The branch is level with the base: the base has every commit the
        # branch has. There is nothing left to review, whatever the session
        # committed: the work of the task is in the base.
        out["state"] = APPLIED
        out["detail"] = (f"the branch {branch} is level with {repo.base_ref}: "
                         "there is nothing left to review")
        return out
    out["state"] = LOST
    out["detail"] = (f"the branch {branch} is not there any more and {repo.base_ref} "
                     "does not have the work of the task")
    return out


def _close_applied(store: Any, task: dict[str, Any], v: dict[str, Any],
                   repo: _Repository, when: int) -> bool:
    """A task whose work is already in the base is closed as done.

    The loop does not approve it: the work was integrated by a hand, and the
    note says so. The rules that went into the task are measured as they are
    measured when a person integrates a branch by hand (``apply-local``).
    """
    tid = int(task.get("id") or 0)
    sid = _owner_of(task)
    if sid is None:
        return False
    sha = str(v.get("sha") or "")
    note = APPLIED_NOTE.format(base=repo.base_ref,
                               sha_part=f" ({sha[:7]})" if sha else "",
                               date=_date(when))
    summary = str(task.get("result_summary") or "").strip()
    text = f"{summary}\n\n[{note}]" if summary else f"[{note}]"
    try:
        changed = store.set_task_status(tid, sid, "done", result_summary=text)
    except Exception:
        log.debug("the task %s could not be closed", tid, exc_info=True)
        return False
    if not changed:
        return False
    try:
        store.observe_lesson_outcome(tid, status="done", session_id=sid, by_hand=True)
        store.record_event(sid, "session.reconciled",
                           {"state": APPLIED, "base": repo.base_ref, "sha": sha,
                            "branch": v.get("branch")}, task_id=tid)
    except Exception:
        log.debug("the outcome of the task %s could not be written", tid, exc_info=True)
    return True


def _mark_lost(store: Any, task: dict[str, Any], v: dict[str, Any],
                repo: _Repository, when: int) -> bool:
    """A task whose work is gone is blocked, and the failure is learned."""
    tid = int(task.get("id") or 0)
    sid = _owner_of(task)
    if sid is None:
        return False
    note = LOST_NOTE.format(base=repo.base_ref)
    summary = str(task.get("result_summary") or "").strip()
    text = f"{summary}\n\n[{note}]" if summary else f"[{note}]"
    try:
        changed = store.set_task_status(tid, sid, "blocked", result_summary=text)
    except Exception:
        log.debug("the task %s could not be marked", tid, exc_info=True)
        return False
    if not changed:
        return False
    try:
        store.observe_failure("blocked", note, session_id=sid, task_id=tid)
        store.record_event(sid, "session.reconciled",
                           {"state": LOST, "base": repo.base_ref,
                            "branch": v.get("branch")}, task_id=tid)
    except Exception:
        log.debug("the failure of the task %s could not be written", tid, exc_info=True)
    return True


def reconcile(store: Any, *, limit: int = PAGE, dry_run: bool = False,
              when: int | None = None) -> dict[str, Any]:
    """Reconcile the tasks that wait for a review with the repository.

    It reads the tasks that are in ``needs_review``, asks the repository what
    happened to the work of each one and writes what it finds:

    * the work that is already in the base is closed (``done``);
    * the work that is still ahead waits (``needs_review``);
    * the work that is gone is blocked, and the failure is learned.

    ``dry_run`` answers the same question and changes nothing. The answer
    never raises: a repository that cannot be read is a note, not a failure.
    """
    when = int(when if when is not None else _now())
    out: dict[str, Any] = {"ok": True, "dry_run": bool(dry_run), "checked": 0,
                           "applied": [], "reviewable": [], "lost": [], "unknown": [],
                           "tasks": [], "notes": []}
    try:
        tasks = store.list_tasks(status="needs_review", limit=max(1, min(int(limit), PAGE)))
    except Exception as e:
        out["ok"] = False
        out["notes"].append(f"the tasks that wait could not be read: {e}")
        return out
    out["checked"] = len(tasks)
    repos: dict[tuple[str, str], _Repository] = {}
    for task in tasks:
        sid = _owner_of(task)
        session = store.get_session(sid) if sid else None
        if not session:
            out["unknown"].append(int(task.get("id") or 0))
            continue
        repo_path = str(session.get("repo_path") or "")
        base_ref = str(session.get("base_ref") or "")
        branch = str(session.get("branch") or "")
        if not repo_path or not base_ref:
            out["unknown"].append(int(task.get("id") or 0))
            continue
        key = (repo_path, base_ref)
        repo = repos.get(key)
        if repo is None:
            repo = _Repository(repo_path, base_ref)
            repos[key] = repo
        item = dict(task)
        item["branch"] = branch
        v = verdict(repo, item)
        state = str(v.get("state") or UNKNOWN)
        out[state if state in out else "unknown"].append(int(task.get("id") or 0))
        if len(out["tasks"]) < MAX_LISTED:
            out["tasks"].append({"id": int(task.get("id") or 0), "state": state,
                                 "branch": branch, "ahead": v.get("ahead", 0),
                                 "detail": v.get("detail", "")})
        if dry_run or state == REVIEWABLE or state == UNKNOWN:
            continue
        try:
            if state == APPLIED:
                _close_applied(store, task, v, repo, when)
            elif state == LOST:
                _mark_lost(store, task, v, repo, when)
        except Exception:
            log.debug("the task %s could not be reconciled", task.get("id"), exc_info=True)
    return out


def summary_line(report: dict[str, Any]) -> str:
    """One line about a run, for the panel of the jobs."""
    if not report.get("ok"):
        return "the queue could not be reconciled"
    return (f"{len(report.get('applied') or [])} already applied, "
            f"{len(report.get('reviewable') or [])} waiting for a person, "
            f"{len(report.get('lost') or [])} gone")
