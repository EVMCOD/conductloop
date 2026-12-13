"""What a session leaves when it cannot go on (task #180).

Three reasons end a session before its work is done, and none of them is a
reason to lose the work:

* the **cap of iterations**: the session ran out of turns (120 by default)
  with the work half done in the worktree;
* the **quota of the provider**, spent: the session stopped with an error of
  the provider, not with its work finished;
* a **CLI that could not be resumed**: the task was started again from zero
  and the context of the run that failed was lost with it.

On the night of 12 to 13 December 2026 it happened three times in one night,
and 25 of the 75 tasks the loop had measured ended with the session failed
and a hand carrying it: the owner, or the director, finishing in the worktree
what the agent had started.

This module is the other half of that:

* the work of a session that cannot go on is **left ready to be taken** — the
  branch with its commits and a summary that says what the session did and
  what it did not (``summary()``, ``what_it_did()``);
* a task that is started again **carries the context** of the run that failed
  (``context_block()``).

The words live here and not in the runners because the two runners (the
built-in one and Claude Code) have to say the same thing: a person who reads
the summary of a task must not have to guess which one of them wrote it.

Nothing here touches the database, git or the provider: this is the
vocabulary of the handover. The mechanics live in ``runner.SessionRunner``
(``_leave_work``) and in the store (``set_task_commits``, ``task_handover``).
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Any

# How many files the summary of a handover names: enough to see what the
# session touched, not a chapter.
MAX_FILES = 12
# How long the report of the agent may be inside the summary or the context.
MAX_REPORT_CHARS = 600
# How long the summary of the task may be inside the context of a restart.
MAX_SUMMARY_CHARS = 800


def _sha(entry: Any) -> str:
    """The sha of a commit of the ``commits`` column of a task."""
    if isinstance(entry, dict):
        return str(entry.get("sha") or "")
    return str(entry or "")


def _branch(entry: Any) -> str:
    """The branch a commit of the ``commits`` column of a task was made on."""
    if isinstance(entry, dict):
        return str(entry.get("branch") or "")
    return ""


def what_it_did(*, sha: str | None = None, files: Sequence[str] = (),
                report: str = "", branch: str = "", commits: int = 0) -> list[str]:
    """What the session did, in words.

    The person reads it without opening the diff: the commits it made, the
    files it changed and what it said. It never says more than it knows: a
    session that committed nothing says so.
    """
    out: list[str] = []
    if sha:
        where = f" on {branch}" if branch else ""
        out.append(f"it committed {sha[:8]}{where}")
    elif commits:
        where = f" on {branch}" if branch else ""
        out.append(f"it left {commits} commit(s){where}")
    else:
        out.append("it committed nothing")
    touched = [str(f) for f in files if str(f)]
    if touched:
        more = f" (+{len(touched) - MAX_FILES} more)" if len(touched) > MAX_FILES else ""
        out.append("it changed " + ", ".join(touched[:MAX_FILES]) + more)
    else:
        out.append("it changed no file")
    said = str(report or "").strip()
    if said:
        out.append("it said: " + said[:MAX_REPORT_CHARS])
    return out


def summary(*, reason: str, did: Sequence[str] = (), left: str = "") -> str:
    """The summary of a task whose session left its work ready to be taken.

    It says what the session did and what it did not: the reason of the stop
    is written down with the work, and nobody has to guess why the task is
    waiting for a person.
    """
    lines = [f"The session stopped: {reason}."]
    if did:
        lines.append("What it did: " + "; ".join(str(d) for d in did) + ".")
    if left:
        lines.append(f"What it did not: {left}")
    return "\n\n".join(lines)


def context_block(*, reason: str, changed: Sequence[str] = (), report: str = "",
                  commits: Sequence[Any] = (), summary: str = "") -> str:
    """The context a task carries when it is started again.

    A task that starts again from zero loses the work of the run before it:
    the agent reads the same files, writes the same lines and does not know
    that the work is already there. This block is what the new run reads
    first.

    It is empty when there is nothing to carry: a task that never did
    anything has no context, and the block would only be noise.
    """
    lines = [f"AN EARLIER RUN OF THIS TASK COULD NOT GO ON ({reason}).",
             "This run continues it: what it left is below, and it is not to be done again."]
    touched = [str(f) for f in changed if str(f)]
    if touched:
        more = f" (+{len(touched) - MAX_FILES} more)" if len(touched) > MAX_FILES else ""
        lines.append("- it changed: " + ", ".join(touched[:MAX_FILES]) + more
                     + " (they are in the worktree: start with git diff)")
    shas = [s for s in (_sha(c) for c in commits) if s]
    if shas:
        where = _branch(commits[0]) if commits else ""
        more = f" (on {where})" if where else ""
        lines.append("- it left these commits: "
                     + ", ".join(s[:8] for s in shas[:MAX_FILES]) + more)
    said = str(report or "").strip()
    if said:
        lines.append("- it said: " + said[:MAX_REPORT_CHARS])
    text = str(summary or "").strip()
    if text:
        lines.append("- its summary: " + text[:MAX_SUMMARY_CHARS])
    lines.append("Do not start from zero: continue from what it left.")
    return "\n".join(lines)
