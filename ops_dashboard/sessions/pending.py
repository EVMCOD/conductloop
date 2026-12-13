"""The work of the loop that waits for a decision (task #181).

Every piece of work of the loop ends in a pull request (the branch
``cl/<role>/<session id>``), and every pull request is reviewed on GitHub:
the person has to go and look for it. The app knew the sessions, the tasks,
the commits, the cost and the number each task moves, and it said **nothing
about the work that was waiting for a decision**.

This module is what the app says now:

* ``waiting_work()`` — the pieces of work whose branch has commits that the
  base does not have (``ahead > 0``) and that have not been integrated yet
  (no ``session.applied_local`` event). A branch with nothing ahead of the
  base is not waiting for a decision: it is not listed. Everything is derived
  from the sessions, the tasks and the events that already exist — no table
  of its own;
* ``read_pull_request()`` — the pull request of a branch, read with the
  **local** ``gh`` of the person (their own binary, their own credentials:
  the product keeps no token of its own and never talks to GitHub by
  itself). When ``gh`` is not there, or it is not signed in, or it fails,
  the answer says so plainly and the work is still there: it never fails and
  it never invents the number of a pull request.

The number of the task travels with the work: it is the ``metric`` of the
task (``objective.from_task()``), the same number the pull request carries
in its title and its body (``trace.pull_title()`` / ``trace.pull_body()``).
"""
from __future__ import annotations

import json
import os
import subprocess
from typing import Any

from . import objective, trace, worktrees

# How long ``gh`` may take. It is an external binary on the machine of the
# person: it may be slow (it asks GitHub), and it may never take the page
# down with it.
GH_TIMEOUT = 20

# How many files of the branch the card names. The rest is a number.
MAX_FILES = 20

# Why the pull request could not be read. The page turns these into words.
PULL_OK = "ok"                      # it was read (and there is one)
PULL_NONE = "no_pull_request"       # it was read: there is no open pull request
PULL_GH_MISSING = "gh_missing"      # gh is not installed on this machine
PULL_GH_NOT_SIGNED_IN = "gh_not_signed_in"   # gh is not signed in
PULL_GH_FAILED = "gh_failed"        # gh failed for another reason
PULL_GH_TIMEOUT = "gh_timeout"      # gh took too long

# The words ``gh`` uses when it is not signed in.
_NOT_SIGNED_IN = ("auth login", "not logged in", "authentication required")


def pull_card(status: str, number: Any = None, url: Any = None, title: Any = None,
             state: Any = None) -> dict[str, Any]:
    """The shape of the answer about a pull request."""
    return dict(status=status, number=number, url=url, title=title, state=state)


def worked_task(store: Any, session_id: int) -> dict[str, Any] | None:
    """The task the session worked on: the one in flight, or the last one it
    finished. None when the session never had a task."""
    task = store.in_flight_task(session_id)
    if task is not None:
        return task
    tasks = [t for t in store.list_tasks(session_id=session_id, limit=500)
             if t.get("owner_session_id") == session_id]
    return tasks[-1] if tasks else None


def _state(repo: str, worktree: str, base: str, branch: str) -> dict[str, Any]:
    """What the branch has and what is left in the worktree.

    The worktree is asked first (it knows what is not committed); when it is
    not there any more, the repository is asked instead: the branch may still
    hold work nobody reviewed, and that work is what waits for a decision.
    """
    if worktree and os.path.isdir(worktree):
        try:
            info = worktrees.inspect(repo, worktree, base)
            return dict(ahead=int(info.ahead), files=list(info.files_vs_base),
                        dirty=bool(info.dirty), changed=list(info.changed))
        except worktrees.WorktreeError:
            pass
    return dict(ahead=worktrees.branch_ahead(repo, base, branch),
                files=worktrees.branch_files(repo, base, branch),
                dirty=False, changed=[])


def waiting_work(store: Any, *,
                 sessions: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """The work of the loop that waits for a decision, newest first.

    A piece of work waits when its branch has commits that the base does not
    have (``ahead > 0``) and it has not been integrated yet (no
    ``session.applied_local`` event): the person still has to say what to do
    with it. A branch with nothing ahead of the base is not waiting for
    anything, and it is not listed.
    """
    rows = sessions if sessions is not None else store.list_sessions()
    out: list[dict[str, Any]] = []
    for session in rows:
        card = _card(store, session)
        if card is not None:
            out.append(card)
    # The newest first: the work that arrived last is the one the person is
    # most likely to decide about.
    out.sort(key=lambda c: (-int(c.get("updated_at") or 0), -int(c.get("session_id") or 0)))
    return out


def _card(store: Any, session: dict[str, Any]) -> dict[str, Any] | None:
    """The card of one piece of work, or None when it is not waiting."""
    try:
        session_id = int(session.get("id") or 0)
    except (TypeError, ValueError):
        return None
    branch = str(session.get("branch") or "")
    repo = str(session.get("repo_path") or "")
    base = str(session.get("base_ref") or "")
    if not session_id or not branch or not repo or not base:
        return None
    try:
        if store.has_event(session_id, "session.applied_local"):
            return None        # the work is already integrated: it waits for nobody
    except Exception:  # noqa: BLE001 - the card must not break on a session row
        pass
    state = _state(repo, str(session.get("worktree_path") or ""), base, branch)
    ahead = int(state["ahead"])
    if ahead <= 0:
        return None            # nothing ahead of the base: nothing to decide
    task = worked_task(store, session_id)
    metric = objective.from_task(task) if task else None
    cost_cents = 0.0
    if task is not None:
        try:
            cost_cents = float(store.task_cost(int(task["id"])).get("cents") or 0.0)
        except Exception:  # noqa: BLE001 - the cost is a nicety, not the card
            cost_cents = 0.0
    else:
        cost_cents = float(session.get("cost_cents_est") or 0.0)
    try:
        published = bool(store.has_event(session_id, "session.published"))
    except Exception:  # noqa: BLE001 - the card must not break on a session row
        published = False
    files = list(state["files"])
    return dict(
        session_id=session_id,
        session_name=str(session.get("name") or ""),
        role=str(session.get("role") or ""),
        status=str(session.get("status") or ""),
        repo_path=repo,
        worktree_path=str(session.get("worktree_path") or ""),
        branch=branch,
        base_ref=base,
        task_id=int(task["id"]) if task else None,
        task_title=str((task or {}).get("title") or ""),
        metric=metric,
        # What GitHub pre-fills in the pull request of this task: the title
        # and the body carry the number it moves (task #162), so the person
        # only has to click.
        pull_title=trace.pull_title(task) if task else "",
        pull_body=trace.pull_body(task) if task else "",
        commits=ahead,
        files=len(files),
        file_paths=files[:MAX_FILES],
        dirty=bool(state["dirty"]),
        changed=list(state["changed"])[:MAX_FILES],
        cost_cents=cost_cents,
        cost_eur=round(cost_cents / 100.0, 4),
        session_cost_cents=float(session.get("cost_cents_est") or 0.0),
        updated_at=int(session.get("updated_at") or 0),
        published=published,
    )


# ── the pull request, read with the gh of the person ───────────────────────

def gh_run(repo_path: str, branch: str) -> subprocess.CompletedProcess[str]:
    """``gh pr list`` for the branch, in the repository of the session.

    The binary of the person, with their credentials, on their machine: the
    product does not keep a token of its own. No shell, a timeout, and no
    prompt (the answers of ``gh`` are never asked for).
    """
    cmd = ["gh", "pr", "list", "--head", branch, "--state", "open",
           "--json", "number,url,state,title"]
    env = dict(os.environ)
    env.update({"GH_PROMPT_DISABLED": "1", "NO_COLOR": "1"})
    return subprocess.run(cmd, cwd=repo_path or None, env=env, capture_output=True,
                          text=True, timeout=GH_TIMEOUT, stdin=subprocess.DEVNULL)


def read_pull_request(repo_path: str, branch: str, *, run: Any = None) -> dict[str, Any]:
    """The pull request of the branch, read with ``gh``.

    The answer is always a card: the status says what happened, and the rest
    is what the pull request is (empty when it could not be read):

    * ``ok`` — the pull request was read;
    * ``no_pull_request`` — ``gh`` answered: there is no open pull request
      for this branch;
    * ``gh_missing`` / ``gh_not_signed_in`` / ``gh_failed`` / ``gh_timeout`` —
      the pull request could not be read, and the page says so plainly.

    It never raises and it never invents a number: a pull request that could
    not be read has no number.
    """
    if not branch:
        return pull_card(PULL_NONE)
    if not repo_path:
        return pull_card(PULL_GH_FAILED)
    runner = run or gh_run
    try:
        done = runner(repo_path, branch)
    except FileNotFoundError:
        return pull_card(PULL_GH_MISSING)
    except subprocess.TimeoutExpired:
        return pull_card(PULL_GH_TIMEOUT)
    except OSError:
        return pull_card(PULL_GH_FAILED)
    code = int(getattr(done, "returncode", 1) or 0)
    out = str(getattr(done, "stdout", "") or "")
    err = str(getattr(done, "stderr", "") or "")
    if code != 0:
        low = err.lower()
        status = PULL_GH_NOT_SIGNED_IN if any(w in low for w in _NOT_SIGNED_IN) \
            else PULL_GH_FAILED
        return pull_card(status)
    try:
        rows = json.loads(out or "[]")
    except ValueError:
        return pull_card(PULL_GH_FAILED)
    if not isinstance(rows, list) or not rows:
        return pull_card(PULL_NONE)
    first = rows[0] if isinstance(rows[0], dict) else {}
    number = first.get("number")
    try:
        number = int(number) if number is not None else None
    except (TypeError, ValueError):
        number = None
    url = first.get("url")
    title = first.get("title")
    state = first.get("state")
    return pull_card(PULL_OK, number=number,
                 url=str(url) if url else None,
                 title=str(title) if title else None,
                 state=str(state) if state else None)
