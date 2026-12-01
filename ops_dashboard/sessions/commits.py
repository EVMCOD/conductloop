"""The message of the automatic commit of a session.

A session commits its own work on its ``cl/`` branch with the message
``cl: task #<id> <title>``. The title comes from the task (written by a
person or by the model) and it may carry the absolute path of the worktree —
``/Users/<name>/…``, ``/home/<name>/…``, ``C:\\Users\\<name>\\…`` — which would
push the name of the developer and the layout of their machine into the git
history of the repository, for everybody who clones it.

``commit_message()`` therefore cleans the title before it becomes a commit:
the local paths are replaced by a placeholder, the credentials are redacted
and the result is shortened to a single clean line of at most
``MAX_SUBJECT`` characters (the git convention for a subject line).
"""
from __future__ import annotations

from typing import Any

from .. import privacy

# The cleaned title on its own.
MAX_TITLE = 72
# The whole subject line ("cl: task #12 <title>"): the git convention.
MAX_SUBJECT = 72


def _task_id(task_id: Any) -> str:
    try:
        return str(int(task_id))
    except (TypeError, ValueError):
        return "?"


def sanitize_title(title: Any, *, max_len: int = MAX_TITLE) -> str:
    """The title of a task, without local paths, credentials or newlines.

    A title that does not fit in ``max_len`` characters is cut at a word
    boundary and ends with an ellipsis, so the commit line stays readable.
    """
    if not isinstance(title, str):
        return ""
    return privacy.shorten(privacy.scrub(title), max_len)


def commit_message(task_id: Any, title: Any, *, max_len: int = MAX_SUBJECT) -> str:
    """``cl: task #<id> <title>``, sanitised and short enough for one line.

    The id always survives: it is what links the commit to the task in the
    app. The title is what may carry a path, so it is the part that is
    cleaned and shortened.
    """
    prefix = f"cl: task #{_task_id(task_id)}"
    clean = sanitize_title(title, max_len=max_len)
    if not clean:
        return prefix
    subject = f"{prefix} {clean}"
    if len(subject) <= max_len:
        return subject
    room = max_len - len(prefix) - 1
    if room <= 0:
        return prefix
    return f"{prefix} {sanitize_title(title, max_len=room)}"
