"""Offline evals for the path the owner walks (chat → task → session →
branch → pull request → local apply).

The offline suites measure the inside of a session (claim, write, commit,
dry-merge, diff: the suite ``coding``). The path the owner walks is longer,
and it is the thing the product promises: the chat that asks for the work,
the task that says which number it moves, the session that claims it, the
branch that carries it, the comparison URL the owner opens in GitHub and the
merge into the repository he already has.

What runs here is the REAL code, not a mock of it:

* the real path of the chat: ``code_delegate.start()`` — the call the chat
  makes — opens the code session and queues the task with the number of the
  product it moves;
* the real route that creates a task (``POST /api/sessions/tasks``);
* a real session with its own worktree, on its own ``cl/<role>/<id>`` branch,
  run by the real supervisor and the real runner;
* the real route that publishes the branch (``POST /api/sessions/<sid>/publish``),
  whose comparison URL is the one the owner opens in GitHub;
* the real route that applies the branch into the repository of the owner
  (``POST /api/sessions/<sid>/apply-local``).

The repository is a throwaway local one: the push of the publish route goes
to a bare repository of the case (``pushInsteadOf`` rewrites the push, not the
URL the owner reads), so the run is offline, deterministic and without keys.

The model is a **script cassette** (``"kind": "script"``): the turns are
written by hand, so the suite is deterministic, offline and without keys.
What the checks judge is not the model but the state of the path: the number
the task carries, the branch that was worked on, the trace it leaves, the URL
the owner gets and what the local apply leaves in the repository of the owner.
"""
from __future__ import annotations

import io
import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from . import checks as _checks
from . import coding as _coding

# The provider the sessions of the suite use: the name is only a name (the
# model is a script), but the product needs one to open a session.
PROVIDER = "openai"

# The remote of the owner: the URL of the comparison is the GitHub one, and
# the push goes to a bare repository of the case (never to the network).
REMOTE_URL = "git@github.com:acme/mosaic.git"


class _Handler:
    """The little the routes need: the headers, the body and the answer."""

    def __init__(self, body: bytes = b"") -> None:
        self.headers: dict[str, str] = {"Content-Length": str(len(body))}
        self.rfile = io.BytesIO(body)
        self.path = "/"
        self.status = 0
        self.body = b""

    def _send(self, status: int, body: bytes, content_type: str = "application/json",
              headers: dict[str, str] | None = None) -> None:
        self.status, self.body = status, body

    def _send_500(self, exc: BaseException, where: str = "") -> None:
        self.status = 500
        self.body = b'{"ok": false, "error": "internal_error"}'


def _call(fn: Any, *args: Any, **kw: Any) -> tuple[int, dict]:
    """Call a route of the product and read its answer."""
    handler = _Handler()
    fn(handler, *args, **kw)
    try:
        body = json.loads(handler.body.decode("utf-8")) if handler.body else {}
    except ValueError:
        body = {}
    return handler.status, body if isinstance(body, dict) else {}


def _call_with_body(fn: Any, payload: dict, **kw: Any) -> tuple[int, dict]:
    """Call a route of the product with a JSON body."""
    handler = _Handler(json.dumps(payload).encode("utf-8"))
    fn(handler, **kw)
    try:
        body = json.loads(handler.body.decode("utf-8")) if handler.body else {}
    except ValueError:
        body = {}
    return handler.status, body if isinstance(body, dict) else {}


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def _git_show(repo: Path, ref: str, path: str) -> str:
    """The content of a file in a revision, or nothing when it is not there."""
    from ..sessions import worktrees

    try:
        r = worktrees._git(repo, "show", f"{ref}:{path}", check=False)
    except worktrees.WorktreeError:
        return ""
    return r.stdout if r.returncode == 0 else ""


def _add_remote(repo: Path, root: Path) -> None:
    """The remote of the owner: a GitHub URL the comparison is built from, and
    a bare repository of the case the push goes to. No network, no keys."""
    from ..sessions import worktrees

    remote = root / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True,
                   env=worktrees._env(), capture_output=True, timeout=60)
    _coding._git(repo, "remote", "add", "origin", REMOTE_URL)
    # ``pushInsteadOf`` rewrites where the branch is pushed to, not the URL the
    # owner reads: the comparison is the GitHub one, the push is local.
    _coding._git(repo, "config", "url." + str(remote) + ".pushInsteadOf", REMOTE_URL)


def run_owner_path(suite: Any, case: Any, provider: Any, patches: Any) -> Any:
    """Walk the path of the owner: chat, task, session, branch, pull request
    and local apply — with the real code of the product."""
    from .. import brain, routes_sessions
    from ..sessions import SessionStore, providers, worktrees

    fx = case.fixtures
    src = suite.dir / str(fx.get("repo") or "repo")
    if not src.is_dir():
        raise _checks.CheckSpecError(f"{case.key}: owner.path needs a fixtures.repo directory")
    message = str(fx.get("message") or case.prompt)
    number = str(fx.get("number") or "")

    with tempfile.TemporaryDirectory(prefix="cl-eval-owner-", ignore_cleanup_errors=True) as td:
        root = Path(td).resolve()
        repo = root / "repo"
        _coding._build_repo(src, repo)
        wt_root = root / "worktrees"
        wt_root.mkdir(parents=True, exist_ok=True)
        # The worktrees of a session live outside the repository, under a root
        # of ours: the eval never touches the worktrees of the developer.
        patches.setenv(worktrees.WORKTREES_ENV, str(wt_root))

        # The provider the session uses: a name the product knows, with a
        # price, and no configuration of the developer in the way.
        model = str(brain.DEFAULT_MODELS[PROVIDER])
        patches.setenv("BRAIN_PROVIDER", PROVIDER)
        patches.setattr(brain, "_load_config", lambda: {})
        providers.reset_cooldowns()
        providers.reset_quotas()

        store = SessionStore()
        store.mark_repo(str(repo))
        store.set_model_price(PROVIDER, model, in_cents_per_mtok=0, out_cents_per_mtok=1)

        # The supervisor of the product, with the script of the case as its
        # provider: the session runs in its own thread, as it runs in the app.
        patches.setattr(routes_sessions, "_STATE",
                        {"sup": None, "factory": None, "tools_kwargs": None})
        routes_sessions.configure(provider_factory=lambda s: provider,
                                  tools_kwargs={"worktrees_root": str(wt_root)})
        sup = routes_sessions.supervisor()
        try:
            code = _walk(sup, store, case, repo, root, message, number, fx)
        finally:
            # The session runs in a thread: it must not outlive the case.
            sup.shutdown(timeout=10)
    return _checks.Outcome(answer=code["metric"], prompt="", code=code)


def _walk(sup: Any, store: Any, case: Any, repo: Path, root: Path,
          message: str, number: str, fx: dict) -> dict[str, Any]:
    """The path itself: the chat, the task, the session, the branch, the pull
    request and the merge into the repository of the owner."""
    from .. import code_delegate, routes_sessions
    from ..sessions import trace, worktrees

    # ── the chat asks for the work ─────────────────────────────────
    started = code_delegate.start(message)
    if not started.get("ok"):
        raise RuntimeError(f"{case.key}: the chat did not open the session: {started}")
    sid = int(started["session_id"])
    tid = int(started["task_id"])
    sup.wait(sid, timeout=180)

    task = store.get_task(tid) or {}

    # ── the route that creates a task carries the number too ───────
    route_metric = ""
    if fx.get("route_task"):
        status, body = _call_with_body(
            routes_sessions.create_task,
            {"session_id": sid, "title": str(fx.get("route_title") or task.get("title") or ""),
             "prompt": message, "metric": number or None})
        if status != 201:
            raise RuntimeError(f"{case.key}: the route did not create the task: {body}")
        route_task = body.get("task") or {}
        route_metric = str(route_task.get("metric") or "")

    # ── the pull request the owner opens ────────────────────────────
    compare_url = ""
    if fx.get("publish"):
        _add_remote(repo, root)
        status, body = _call(routes_sessions.publish_session, sid=str(sid))
        if status != 200:
            raise RuntimeError(f"{case.key}: the branch was not published: {body}")
        compare_url = str(body.get("compare_url") or "")

    # ── the merge into the repository of the owner ──────────────────
    applied: dict[str, Any] = {}
    if fx.get("apply_local"):
        status, body = _call(routes_sessions.apply_local, sid=str(sid))
        if status != 200:
            raise RuntimeError(f"{case.key}: the branch was not applied: {body}")
        applied = body

    session = store.get_session(sid) or {}
    task = store.get_task(tid) or {}
    base = str(session.get("base_ref") or "main")
    branch = str(session.get("branch") or "")
    worktree = Path(str(session.get("worktree_path") or ""))
    trace_path = trace.trace_path(tid)
    code: dict[str, Any] = {
        "session_id": sid,
        "task_id": tid,
        "role": str(session.get("role") or "engineer"),
        "branch": branch,
        "base_ref": base,
        "repo_path": str(repo),
        "worktree_path": str(worktree),
        "claims": store.active_claims(sid),
        "files": _coding._tree(worktree),
        "base_files": _coding._tree(repo),
        "events": [_coding._event(e) for e in store.list_events(sid)],
        "messages": store.list_session_messages(None),
        "task_status": task.get("status"),
        "session_status": session.get("status"),
        "summary": str(task.get("result_summary") or ""),
        "commits": _coding._log(repo, f"{base}..{branch}") if branch else [],
        "base_commits": _coding._log(repo, base),
        "checkout_dirty": worktrees.dirty_paths(repo),
        # the number of the task, and where it came from
        "metric": str(task.get("metric") or ""),
        "task_created_by": str(task.get("created_by") or ""),
        "task_owner": task.get("owner_session_id"),
        "route_metric": route_metric,
        # the deliverable the owner opens
        "compare_url": compare_url,
        "applied": applied,
        # the trace of the task, in the three places it can be
        "trace_path": trace_path,
        "trace_branch": _git_show(repo, branch, trace_path) if branch else "",
        "trace_worktree": _read(worktree / trace_path),
        "trace_base": _read(repo / trace_path),
    }
    return code
