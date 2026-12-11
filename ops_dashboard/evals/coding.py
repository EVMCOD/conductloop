"""Offline evals for the coding path of a session (claim → write → commit →
dry-merge → diff).

What runs here is the REAL code, not a mock of it:

* a throwaway local git repository, built from the fixture of the case (no
  remote, no network: the git calls go through ``worktrees.git_argv``, so the
  hooks are off, the credentials are dropped and no protocol is allowed);
* a real session with its own worktree, on its own ``cl/<role>/<id>`` branch;
* the real ``CodeTools`` (``claim``, ``write_file``) and the real
  ``SessionRunner``, which commits the work of the session on that branch and
  dry-merges it against the base;
* the real route the chat reads for the changes: ``GET /api/sessions/<id>/diff``.

The model is a **script cassette** (``"kind": "script"``): the turns are written
by hand, so the suite is deterministic, offline and without keys. What the
checks judge is not the model but the state of the repository, of the session
and of the task: the file that was written, the commit on the branch, the
result of the dry-merge and the diff the chat shows.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from . import checks as _checks

# The identity of the commits the harness makes (the fixture repository). The
# commits of the AGENT are made by the product, with its own identity
# (``worktrees.AGENT_EMAIL``): the checks tell the two apart.
EVAL_NAME = "ConductLoop eval"
EVAL_EMAIL = "eval@conductloop.invalid"


def _git(cwd: Path, *args: str) -> str:
    """A local git call with the same safety flags the sessions use."""
    argv = ["-c", f"user.name={EVAL_NAME}", "-c", f"user.email={EVAL_EMAIL}", *args]
    r = subprocess.run(_git_argv(*argv), cwd=str(cwd), env=_env(), capture_output=True,
                       text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"git {args[0]} failed: {(r.stderr or r.stdout).strip()[:300]}")
    return r.stdout


def _git_argv(*args: str) -> list[str]:
    from ..sessions import worktrees

    return worktrees.git_argv(*args)


def _env() -> dict[str, str]:
    from ..sessions import worktrees

    return worktrees._env()


def _build_repo(src: Path, dst: Path) -> None:
    """A fresh git repository with the files of the fixture and one commit."""
    shutil.copytree(src, dst)
    _git(dst, "init", "-q", "-b", "main")
    _git(dst, "add", "-A")
    _git(dst, "commit", "-q", "-m", "fixture")


def _move_base(repo: Path, moves: dict[str, str]) -> None:
    """The base moves while the session works: the person (or another agent)
    commits on ``main`` while the session has its own branch."""
    if not moves:
        return
    for rel, content in moves.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(content), encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "the base moved")


def _tree(root: Path) -> dict[str, str]:
    """Every file of a checkout, by repo-relative path (``.git`` excluded)."""
    out: dict[str, str] = {}
    if not root.is_dir():
        return out
    for p in sorted(root.rglob("*")):
        if not p.is_file() or ".git" in p.relative_to(root).parts:
            continue
        try:
            out[p.relative_to(root).as_posix()] = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
    return out


def _log(repo: Path, rng: str) -> list[dict[str, str]]:
    """The commits of a revision range: sha, subject and author."""
    from ..sessions import worktrees

    out = worktrees._git(repo, "log", "--format=%H%x1f%s%x1f%ae", rng).stdout
    commits = []
    for line in out.splitlines():
        if not line:
            continue
        sha, _, rest = line.partition("\x1f")
        subject, _, email = rest.partition("\x1f")
        commits.append({"sha": sha, "subject": subject, "author": email})
    return commits


class _Handler:
    """The little the routes need: the headers and the answer."""

    def __init__(self) -> None:
        self.headers: dict[str, str] = {}
        self.status = 0
        self.body = b""

    def _send(self, status: int, body: bytes, content_type: str = "application/json") -> None:
        self.status, self.body = status, body


def _event(row: dict) -> dict:
    """One event of the timeline: its kind and its payload (a JSON string in
    the database)."""
    raw = row.get("payload")
    payload: Any = {}
    if isinstance(raw, str) and raw.strip():
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = {"raw": raw}
    elif isinstance(raw, dict):
        payload = raw
    return {"kind": row.get("kind"), "payload": payload if isinstance(payload, dict) else {}}


def run_code_session(suite: Any, case: Any, provider: Any, patches: Any) -> Any:
    """Run one coding case: a session works on a task in its own worktree."""
    from .. import routes_sessions
    from ..sessions import SessionStore, worktrees
    from ..sessions import runner as sr

    fx = case.fixtures
    src = suite.dir / str(fx.get("repo") or "repo")
    if not src.is_dir():
        raise _checks.CheckSpecError(f"{case.key}: session.code needs a fixtures.repo directory")
    role = str(fx.get("role") or "engineer")
    base_ref = str(fx.get("base_ref") or "main")
    title = str(fx.get("title") or case.key)

    with tempfile.TemporaryDirectory(prefix="cl-eval-code-", ignore_cleanup_errors=True) as td:
        root = Path(td).resolve()
        repo = root / "repo"
        _build_repo(src, repo)
        wt_root = root / "worktrees"
        wt_root.mkdir(parents=True, exist_ok=True)
        # The worktrees of a session live outside the repository, under a root
        # of ours: the eval never touches the worktrees of the developer.
        patches.setenv(worktrees.WORKTREES_ENV, str(wt_root))

        store = SessionStore()
        store.mark_repo(str(repo))
        store.set_model_price("openai", "script", in_cents_per_mtok=0, out_cents_per_mtok=1)
        sid = store.create_session(name=str(fx.get("name") or role), role=role, provider="openai",
                                    model="script", repo_path=str(repo), base_ref=base_ref,
                                    budget_cost_cents=10_000)
        info = worktrees.create(repo, base_ref, session_id=sid, role=role, root=wt_root)
        store.set_session_worktree(sid, info.path, info.branch)
        # The base moves while the session works (the fixture says so).
        _move_base(repo, fx.get("base_moves") or {})

        tid = store.enqueue_task(title=title, prompt=case.prompt, assigned_session_id=sid)
        task = store.claim_task(sid)
        if not task or int(task["id"]) != int(tid):
            raise RuntimeError(f"{case.key}: the session could not claim the task")
        outcome = sr.SessionRunner(
            store, sid, provider_factory=lambda s: provider,
            tools_kwargs={"worktrees_root": str(wt_root)}).run_task(task)

        # The diff the chat shows: the same route the chat calls.
        patches.setattr(routes_sessions, "_store", lambda: store)
        handler = _Handler()
        routes_sessions.session_diff(handler, sid=str(sid))
        diff = json.loads(handler.body.decode("utf-8")) if handler.body else {}

        session = store.get_session(sid) or {}
        task_row = store.get_task(tid) or {}
        events = [_event(e) for e in store.list_events(sid)]
        branch_commits = _log(repo, f"{base_ref}..{info.branch}")
        base_commits = _log(repo, base_ref)
        code: dict[str, Any] = {
            "session_id": sid,
            "task_id": tid,
            "role": role,
            "branch": info.branch,
            "base_ref": base_ref,
            "repo_path": str(repo),
            "worktree_path": str(info.path),
            "claims": store.active_claims(sid),
            "files": _tree(Path(info.path)),
            "base_files": _tree(repo),
            "events": events,
            "messages": store.list_session_messages(None),
            "task_status": task_row.get("status"),
            "session_status": session.get("status"),
            "summary": task_row.get("result_summary") or "",
            "commits": branch_commits,
            "base_commits": base_commits,
            "checkout_dirty": worktrees.dirty_paths(repo),
            "diff": diff,
            "outcome": {"task_status": outcome.task_status, "commit": outcome.commit,
                        "conflicts": list(outcome.conflicts or []), "reason": outcome.reason},
        }
    return _checks.Outcome(answer=code["summary"], prompt="", code=code)
