"""From the chat to a code session: paste a coding task in the chat and it runs.

A code session (``ops_dashboard/sessions``) does its work in a copy of the
repository, on its own ``cl/…`` branch, with no network and no way to push.
Starting one used to take the /sessions page: a repository, a form, a task, a
start button. Other agent apps take a pasted prompt in the chat and do it, and
that is what a person expects.

So the chat recognises a request to change code in a repository and, instead of
having the team answer it in words (they cannot see the repository), opens a
code session on a marked repository with the chat's own provider, model and key,
gives it the message as its task and starts it. The chat shows the session as a
card that follows it live; at the end the person reads the report, looks at the
changes and, with one click, pushes the branch and opens the pull request
(``POST /api/sessions/<sid>/publish``). The session itself still never pushes.

Recognising the request takes two steps, so that a normal question is never
turned into a session: a quick textual filter (``looks_like_code``), and only
when it matches, one short question to the model (``is_code_task``). When the
model cannot answer, the message stays a chat message.
"""
from __future__ import annotations

import logging
import os
import re
from typing import Any

from .sessions import objective

log = logging.getLogger("conductloop.code_delegate")

CLASSIFY_DEADLINE_SECONDS = 30.0

# A long session is the point of delegating: the chat does not wait for it.
MAX_ITERATIONS = 120

_FILE = re.compile(r"[\w./-]+\.(?:py|js|mjs|ts|tsx|jsx|rs|go|java|kt|swift|rb|php|cs|c|h|cpp|"
                   r"css|scss|html|md|json|toml|ya?ml|sh|sql|ini|cfg)\b", re.I)
_WORDS = re.compile(r"\b(?:commit|commits|pytest|ruff|lint|unit tests?|tests?|refactor\w*|bug|"
                    r"repo(?:sitory|sitorio)?|pull request|branch|rama|function|función|funcion|"
                    r"fichero|archivo|código|codigo|code|implement\w*|arregl\w*|fix\w*|endpoint|"
                    r"migration|migración|docstring|changelog|readme)\b", re.I)

# The command that hands a task to a code session without asking anyone
# (task #304): "/code <task>". It is deterministic: the person wrote the
# command, so a code session is what they asked for.
CODE_COMMAND = "/code"

CLASSIFY_SYSTEM = (
    "You sort requests sent to a team of AI agents. Answer with exactly one word.\n"
    "CODE: the person asks to change files in a software repository: write or edit "
    "code, fix a bug, add or change tests, update the repository's docs, commit.\n"
    "CHAT: anything else, including questions about code that do not ask to change "
    "it, plans, opinions, and requests about notes, emails or the web."
)


def looks_like_code(message: str) -> bool:
    """A cheap first filter: a file name, or two words of the trade."""
    text = message or ""
    if _FILE.search(text):
        return True
    return len({m.group(0).lower() for m in _WORDS.finditer(text)}) >= 2


def is_code_task(provider: Any, message: str) -> bool:
    """Whether ``message`` asks to change code in a repository.

    Only asks the model when the textual filter matches; if the message
    explicitly names a marked repository path alongside code files, classify
    it directly without risking a slow/flaky classifier round trip.
    """
    if not looks_like_code(message):
        return False
    if getattr(provider, "name", "") == "mock":
        return False
    text = message or ""
    if _FILE.search(text):
        for r in _repos():
            rp = r.get("repo_path") or ""
            if rp and rp in text:
                return True
    from . import brain

    try:
        raw = brain.ask_with_deadline(provider, CLASSIFY_SYSTEM,
                                      [{"role": "user", "content": (message or "")[:6000]}],
                                      CLASSIFY_DEADLINE_SECONDS)
    except Exception:
        log.info("code-task check did not answer; the message stays in the chat", exc_info=True)
        return False
    cleaned = re.sub(r"<think>.*?</think>", " ", raw or "", flags=re.S | re.I)
    words = re.findall(r"[A-Za-z]+", cleaned)
    return bool(words) and words[0].upper() == "CODE"


def _repos() -> list[dict]:
    """The repositories marked for code sessions.

    A database without the sessions tables (an old install, a restore that
    did not finish) must not break the chat: no marked repositories, and the
    message stays a chat message. The chat asks this for every message that
    names a file, so an exception here took the whole turn down.
    """
    from .sessions.store import SessionStore

    try:
        rows = SessionStore().list_repos()
    except Exception:
        log.info("the marked repositories could not be read", exc_info=True)
        return []
    return [r for r in rows if r.get("enabled", 1)]


def _same_path(one: str, other: str) -> bool:
    """Whether two paths are the same folder.

    The path the person typed and the path the repository is marked with
    are rarely written the same way: one is absolute, the other may carry a
    trailing slash or a symlink. The folder they name is what counts.
    """
    def norm(path: str) -> str:
        try:
            return os.path.normcase(os.path.realpath(os.path.abspath(os.path.expanduser(path))))
        except OSError:
            return os.path.normcase(os.path.abspath(path))

    return norm(one) == norm(other)


def find_repo(repo_path: str) -> dict | None:
    """The marked repository of a path, when it is marked.

    A path that is not marked is not a repository of the app: a code
    session works on a copy of a marked repository, and on nothing else.
    """
    wanted = str(repo_path or "").strip()
    if not wanted:
        return None
    for repo in _repos():
        path = str(repo.get("repo_path") or "")
        if path and _same_path(path, wanted):
            return repo
    return None


def code_command_task(message: str) -> str:
    """The task of a ``/code <task>`` message, or an empty string.

    The command is deterministic (task #304): it does not ask the model
    whether the person wants a code session, it opens one. The task is
    what comes after the command; a message that is only the command, or
    that is another word that starts the same way (``/codec``), is not a
    command at all.
    """
    text = str(message or "").strip()
    if not text.startswith(CODE_COMMAND):
        return ""
    rest = text[len(CODE_COMMAND):]
    if not rest or not rest[0].isspace():
        return ""
    return rest.strip()


def pick_repo(message: str) -> dict | None:
    """The marked repository the message is about: the only one, the one whose
    folder name the message mentions, or else the most recently marked."""
    repos = _repos()
    if not repos:
        return None
    if len(repos) == 1:
        return repos[0]
    text = (message or "").lower()
    named = [r for r in repos if os.path.basename(r["repo_path"].rstrip("/")).lower() in text]
    if named:
        return max(named, key=lambda r: len(r["repo_path"]))
    return max(repos, key=lambda r: int(r.get("updated_at") or r.get("created_at") or 0))


def _base_ref(repo_path: str) -> str:
    """``main``, else ``master``, else the branch the repository is on."""
    import subprocess

    def ok(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-C", repo_path, *args], capture_output=True, text=True,
                              timeout=15, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})

    for name in ("main", "master"):
        if ok("rev-parse", "--verify", "--quiet", f"refs/heads/{name}").returncode == 0:
            return name
    head = ok("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    return head if head and head != "HEAD" else "main"


def _title(message: str) -> str:
    for line in (message or "").splitlines():
        line = line.strip().lstrip("#").strip()
        if line:
            return line[:120]
    return "Task from the chat"


def _prune_worktree(store, session_id: int) -> None:
    """Free the worktree of a session that was closed to make room.

    The branch and the copy of the repository are left behind by every
    session; when the session is closed to make room for another one, they
    go too (the same as when the person closes a session by hand).
    """
    session = store.get_session(session_id) or {}
    path, repo = session.get("worktree_path"), session.get("repo_path")
    if not (path and repo):
        return
    try:
        from .sessions import worktrees

        worktrees.prune(repo, path, session.get("base_ref") or "HEAD")
    except Exception as e:
        log.info("the worktree of session %s was kept: %s", session_id, e)


def start(message: str, *, repo_path: str | None = None) -> dict:
    """Open a code session for ``message``, queue it as the task and start it.

    The repository is the one the message is about (``pick_repo``), unless
    the caller names one: a path that is not marked for code sessions is
    refused with ``unknown_repo``, because a code session works on a copy
    of a marked repository and on nothing else.

    Returns ``{"ok": True, session_id, task_id, repo, repo_name, branch,
    base_ref, provider, model, flat_rate}`` or ``{"ok": False, "error",
    "message"}`` with a reason the chat can show.
    """
    from . import platform_caps
    from . import routes_sessions as rs
    from .sessions import providers
    from .sessions.limits import SessionLimitError

    if not platform_caps.code_sessions_supported():
        return {"ok": False, "error": "platform_unsupported",
                "message": "code sessions are not available on Windows yet"}
    if repo_path:
        repo = find_repo(repo_path)
        if repo is None:
            return {"ok": False, "error": "unknown_repo",
                    "message": "that repository is not marked for code sessions"}
    else:
        repo = pick_repo(message)
        if repo is None:
            return {"ok": False, "error": "no_repo",
                    "message": "no repository is marked for code sessions yet"}
    defaults = providers.session_defaults()
    if not defaults["provider"]:
        return {"ok": False, "error": "no_provider", "message": "no AI provider is set up yet"}
    target = repo["repo_path"]
    base = _base_ref(target)
    store = rs._store()

    def _open() -> int:
        return rs.open_code_session(name="From the chat", role="engineer",
                                    provider=defaults["provider"], model=defaults["model"] or "",
                                    repo_path=target, base_ref=base,
                                    budget_cost_cents=defaults["budget_cost_cents"],
                                    max_iterations=MAX_ITERATIONS)

    try:
        sid = _open()
    except SessionLimitError as e:
        # The chat must not be stopped by a session that is not working: the
        # oldest idle one is closed to make room (its task, if it had one,
        # goes back to the queue) and the session is opened again. If there is
        # no idle session to close, the limit is real and the chat says so.
        closed = store.make_room()
        for old in closed:
            _prune_worktree(store, old)
        if not closed:
            return {"ok": False, "error": "session_refused",
                    "message": getattr(e, "message", None) or str(e)}
        try:
            sid = _open()
        except Exception as e2:  # ApiError, SessionValidationError, SessionLimitError…
            return {"ok": False, "error": "session_refused",
                    "message": getattr(e2, "message", None) or str(e2)}
    except Exception as e:  # ApiError, SessionValidationError…
        return {"ok": False, "error": "session_refused",
                "message": getattr(e, "message", None) or str(e)}
    tid = store.enqueue_task(title=_title(message), prompt=message, assigned_session_id=sid,
                             created_by="chat", metric=objective.extract(message))
    session = store.get_session(sid) or {}
    try:
        rs._preflight_provider(session)
        # The cap of the day (task #179): the session starts only if it fits
        # in what is left of the cap of the app. When it does not, it waits:
        # the reason is in its timeline, the task stays in the queue and the
        # work in its worktree is kept.
        started, reason = rs.start_or_wait(sid, stop_when_idle=True)
    except Exception as e:
        store.set_session_status(sid, "waiting_human", last_error=str(e)[:300])
        return {"ok": False, "error": "start_failed", "session_id": sid, "task_id": tid,
                "message": getattr(e, "message", None) or str(e)}
    if not started:
        return {"ok": False, "error": "budget_spent", "session_id": sid, "task_id": tid,
                "message": reason}
    return {"ok": True, "session_id": sid, "task_id": tid, "repo": target,
            "repo_name": os.path.basename(target.rstrip("/")), "branch": session.get("branch"),
            "base_ref": base, "provider": session.get("provider"), "model": session.get("model"),
            "flat_rate": providers.flat_rate(session.get("provider")),
            # The number of the product this task moves (task #158). It is
            # empty when the message names none: the session asks for it in
            # its first turn and the task goes back to the queue.
            "metric": objective.extract(message)}


def set_metric(task_id: int, metric: str, *, resume: bool = True) -> dict:
    """The number a task moves, when the person answers the question.

    The session asked for it in its first turn and the task went back to the
    queue; this is the answer. The number is written in the task itself, so
    the card of the chat shows it and the session reads it from there, and
    the session that asked starts again with that very task.

    Returns a dict with ``ok`` and, when it worked, the task, the metric and
    whether the session started again.
    """
    from . import routes_sessions as rs

    text = objective.answer_metric(str(metric or ""))
    if not text:
        return dict(ok=False, error="no_metric",
                    message="that does not name a number of the product")
    store = rs._store()
    task = store.get_task(int(task_id)) or {}
    if not task:
        return dict(ok=False, error="no_task", message="there is no such task")
    if not store.set_task_metric(int(task_id), text):
        return dict(ok=False, error="invalid_state",
                    message=f"the task is {task.get('status')}")
    out = dict(ok=True, task_id=int(task_id), metric=text, resumed=False)
    sid = task.get("assigned_session_id") or task.get("owner_session_id")
    if resume and sid:
        try:
            rs.supervisor().resume(int(sid))
            out["resumed"] = True
        except Exception as e:
            # The number is written; the session could not start again (it
            # needs a price, a budget or an answer of the owner). The person
            # resumes it by hand, and the task waits in the queue meanwhile.
            out["message"] = getattr(e, "message", None) or str(e)
    return out
