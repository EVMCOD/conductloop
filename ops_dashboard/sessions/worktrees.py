"""Git worktrees for multi-agent sessions (multi-agent PR 4).

One worktree per session, OUTSIDE the user's repo, at
``<root>/<repo-slug>/<session-id>`` (root defaults to ``<data dir>/worktrees``,
override with ``CONDUCTLOOP_WORKTREES_DIR``), on its own branch
``cl/<role>/<session-id>`` created from ``base_ref``.

Hard rules enforced here (design doc §3/§6):

* never push / fetch / talk to a remote: git runs through an allow-list of
  local subcommands, with ``GIT_TERMINAL_PROMPT=0`` and no credential helper;
* never touch ``main``/``master`` or the base branch, never check out a branch
  that isn't ``cl/…``, never operate on the main checkout or on a worktree
  that isn't ours (under the root, registered in ``git worktree list``);
* repo hooks never run (``core.hooksPath`` → empty dir), API-key env vars are
  dropped from git's environment;
* a worktree is only removed when it is clean AND its branch has no commits
  beyond the base — work is never deleted.

``dry_merge`` simulates integration with ``git merge-tree --write-tree``
(git >= 2.38) without touching any checkout.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import relpaths

PROTECTED_BRANCHES = ("main", "master")
BRANCH_PREFIX = "cl/"
WORKTREES_ENV = "CONDUCTLOOP_WORKTREES_DIR"
MIN_MERGE_TREE_GIT = (2, 38)

# Local-only subcommands this module may run. Anything else (push, fetch,
# pull, remote, clone, submodule, config, gc…) is refused before exec.
_ALLOWED_GIT = frozenset({"rev-parse", "worktree", "status", "rev-list", "diff",
                          "merge-tree", "branch", "check-ref-format", "version",
                          "show-ref", "symbolic-ref", "ls-files", "grep", "log", "show",
                          "blame", "apply",
                          "update-ref"})  # only prune(): compare-and-delete of a cl/ branch
# Only commit_paths() may stage/commit, and only on a session's cl/ branch.
_COMMIT_GIT = frozenset({"add", "commit"})
# Env vars that could redirect git to another repo/index or leak secrets.
_DROP_ENV = re.compile(r"^(GIT_(DIR|WORK_TREE|INDEX_FILE|OBJECT_DIRECTORY|"
                       r"ALTERNATE_OBJECT_DIRECTORIES|COMMON_DIR|NAMESPACE|CEILING_DIRECTORIES|"
                       r"CONFIG.*|ASKPASS|SSH.*|EXEC_PATH|PROXY_COMMAND)|SSH_ASKPASS|"
                       r".*_API_KEY|.*_TOKEN|.*_SECRET.*)$")
_EMPTY_HOOKS = Path(tempfile.gettempdir()) / "conductloop-no-hooks"


class WorktreeError(RuntimeError):
    """A refused or failed worktree operation (message is safe to show)."""


@dataclass
class WorktreeInfo:
    path: str
    branch: str
    base_ref: str
    head: str = ""
    dirty: bool = False
    changed: list[str] = field(default_factory=list)   # uncommitted (porcelain paths)
    ahead: int = 0                                       # commits on branch beyond base
    files_vs_base: list[str] = field(default_factory=list)


@dataclass
class PruneResult:
    removed: bool
    reason: str
    info: WorktreeInfo | None = None


@dataclass
class DryMergeResult:
    clean: bool
    conflicts: list[str]
    tree: str | None = None


@dataclass
class ApplyResult:
    """What happened when a branch was merged into the base branch.

    ``ok`` says it happened and ``commit`` is the commit the base branch
    points at now. When it did not, ``error`` is the machine-readable reason
    (``repo_dirty``, ``merge_conflict``, ``not_on_base``, ``no_branch``,
    ``merge_failed``) and ``message`` says it in words.
    """
    ok: bool
    commit: str = ""
    fast_forward: bool = False
    error: str = ""
    message: str = ""
    files: list[str] = field(default_factory=list)


# ── git plumbing ────────────────────────────────────────────────────────────

def _env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not _DROP_ENV.match(k)}
    env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"})
    return env


def git_argv(*args: str) -> list[str]:
    """A git command with the flags a session may never do without.

    No hooks (a repository could carry one that runs anything), no
    credential helper, no network protocol, no external diff driver: the
    agent may read the history of the repository, and nothing else.
    """
    _EMPTY_HOOKS.mkdir(exist_ok=True)
    return ["git", "-c", f"core.hooksPath={_EMPTY_HOOKS}", "-c", "credential.helper=",
            "-c", "protocol.allow=never", "-c", "core.fsmonitor=false",
            "-c", "diff.external=", *args]


def _git(cwd: str | Path, *args: str, check: bool = True, timeout: int = 60,
         config: tuple[str, ...] = (),
         _commit: bool = False, stdin: str | None = None,
         extra: frozenset[str] = frozenset()) -> subprocess.CompletedProcess[str]:
    allowed = _ALLOWED_GIT | _COMMIT_GIT if _commit else _ALLOWED_GIT
    allowed = allowed | extra
    if not args or args[0] not in allowed:
        raise WorktreeError(f"git {args[0] if args else ''} is not allowed for sessions")
    cmd = git_argv(*[x for kv in config for x in ("-c", kv)], *args)
    r = subprocess.run(cmd, cwd=str(cwd), env=_env(), capture_output=True, text=True,
                       timeout=timeout, input=stdin)
    if check and r.returncode != 0:
        raise WorktreeError(f"git {args[0]} failed: {(r.stderr or r.stdout).strip()[:300]}")
    return r


def git_version(cwd: str | Path = ".") -> tuple[int, ...]:
    out = _git(cwd, "version").stdout
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", out)
    if not m:
        raise WorktreeError(f"unrecognised git version: {out.strip()}")
    return tuple(int(x) for x in m.groups(default="0"))


# ── naming & layout ────────────────────────────────────────────────────────

def default_root() -> Path:
    env = os.environ.get(WORKTREES_ENV)
    if env:
        return Path(env).expanduser()
    from .. import db  # lazy: reuse the resolved data dir
    return Path(db._DB_DIR) / "worktrees"


def _slug(text: str, fallback: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:40]
    return s or fallback


def repo_toplevel(repo_path: str | Path) -> Path:
    p = Path(repo_path).expanduser()
    if not p.is_dir():
        raise WorktreeError(f"repo not found: {repo_path}")
    top = _git(p, "rev-parse", "--show-toplevel").stdout.strip()
    return Path(top).resolve()


def branch_name(role: str, session_id: int) -> str:
    if not isinstance(session_id, int) or session_id < 1:
        raise WorktreeError("session_id must be a positive integer")
    return f"{BRANCH_PREFIX}{_slug(role, 'agent')}/{session_id}"


def worktree_path(repo_path: str | Path, session_id: int, root: str | Path | None = None) -> Path:
    top = repo_toplevel(repo_path)
    base = Path(root).expanduser() if root else default_root()
    return (base.resolve() / _slug(top.name, "repo") / str(session_id))


def _check_branch(repo: Path, branch: str, base_ref: str) -> None:
    short = branch.removeprefix("refs/heads/")
    if not short.startswith(BRANCH_PREFIX) or short in PROTECTED_BRANCHES \
            or short == base_ref.removeprefix("refs/heads/"):
        raise WorktreeError(f"refusing branch {short!r}: sessions only use {BRANCH_PREFIX}* branches")
    _git(repo, "check-ref-format", "--branch", short)


def _check_outside_repo(repo: Path, path: Path) -> None:
    rp, p = repo.resolve(), path.resolve()
    if _same_path(p, rp) or _under(rp, p) or _under(p, rp):
        raise WorktreeError("worktrees must live outside the repo and never be the main checkout")


def _registered(repo: Path) -> list[dict[str, str]]:
    """``git worktree list --porcelain`` as dicts; the first is the main checkout."""
    out = _git(repo, "worktree", "list", "--porcelain").stdout
    items: list[dict[str, str]] = []
    cur: dict[str, str] = {}
    for line in out.splitlines():
        if not line:
            if cur:
                items.append(cur)
            cur = {}
            continue
        k, _, v = line.partition(" ")
        cur[k] = v
    if cur:
        items.append(cur)
    return items


def _same_path(one: Path, other: Path) -> bool:
    """Two paths are the same path, however the platform spells them.

    Windows spells a path with backslashes and does not care about the case
    of its letters, so ``C:\\Users\\Ana\\repo`` and ``c:/users/ana/repo`` are
    the same directory there. ``os.path.normcase`` is the way the platform
    says it; on macOS and Linux it changes nothing.
    """
    return os.path.normcase(str(one)) == os.path.normcase(str(other))


def _under(base: Path, path: Path) -> bool:
    """Is this path strictly under that folder? The spelling is the platform's.

    The folder of the worktrees and the worktree itself are written by
    different hands (the app and git), and Windows does not care about the
    case of the letters of a path: the answer is the platform's, not the
    product's. ``relpaths.is_under`` asks it the way the platform answers.
    """
    if _same_path(base, path):
        return False
    return relpaths.is_under(str(base), str(path))


def _registration(repo: Path, path: Path) -> dict[str, str] | None:
    """The ``git worktree list`` entry of ``path`` (None when there is none).

    The main checkout is never a candidate: it is the person's own working
    tree, not one of ours.
    """
    for wt in _registered(repo)[1:]:
        if _same_path(Path(wt.get("worktree", "")).resolve(), path):
            return wt
    return None


def _is_main_checkout(repo: Path, path: Path) -> bool:
    reg = _registered(repo)
    return bool(reg) and _same_path(Path(reg[0].get("worktree", "")).resolve(), path)


def _ours(repo: Path, path: str | Path, root: str | Path | None) -> tuple[Path, dict[str, str]]:
    p = Path(path).expanduser().resolve()
    base = (Path(root).expanduser() if root else default_root()).resolve()
    if not _under(base, p):
        raise WorktreeError("not a session worktree (outside the worktrees root)")
    if _is_main_checkout(repo, p):
        raise WorktreeError("refusing to operate on the main checkout")
    wt = _registration(repo, p)
    if wt is None:
        raise WorktreeError("not a registered worktree of this repo")
    branch = wt.get("branch", "").removeprefix("refs/heads/")
    if not branch.startswith(BRANCH_PREFIX):
        raise WorktreeError(f"worktree is on {branch or 'a detached HEAD'}, not a session branch")
    return p, wt


def assert_session_worktree(repo_path: str | Path, path: str | Path, *,
                            root: str | Path | None = None) -> tuple[Path, str]:
    """Raise unless ``path`` is one of OUR session worktrees of ``repo_path``
    (under the root, registered, on a ``cl/`` branch). Returns (path, branch)."""
    p, wt = _ours(repo_toplevel(repo_path), path, root)
    return p, wt.get("branch", "").removeprefix("refs/heads/")


def _require_dir(path: str | Path) -> Path:
    """The directory of a worktree that must still be there.

    A worktree whose directory was deleted behind our back is not an
    accident of the caller: it is a fact of the disk. Every operation that
    needs the directory says so with a ``WorktreeError`` — never with the
    ``FileNotFoundError`` of a subprocess that could not start.
    """
    p = Path(path)
    if not p.is_dir():
        raise WorktreeError(f"the worktree directory is gone: {p}")
    return p


def _cleanup_empty_parent(path: str | Path) -> None:
    """Remove the empty directory a session worktree lived in.

    A session worktree is ``<root>/<slug>/<id>``: git removes the ``<id>``
    directory, and the ``<slug>`` one would stay behind as an empty shell for
    every repository that ever ran a session. Only an empty directory is
    removed — a repository with other sessions keeps its own.
    """
    parent = Path(path).parent
    try:
        if parent.is_dir() and not any(parent.iterdir()):
            parent.rmdir()
    except OSError:
        pass            # a directory that will not go is not a reason to fail


def head_file(worktree: str | Path, rel: str) -> tuple[bytes, bool] | None:
    """HEAD's ``(content, executable)`` for ``rel``, or None if HEAD has no such
    file. Read-only; bytes, so binary files survive (``_git`` is text-mode)."""
    if not Path(worktree).is_dir():
        return None
    _EMPTY_HOOKS.mkdir(exist_ok=True)
    base = ["git", "-c", f"core.hooksPath={_EMPTY_HOOKS}", "-c", "core.fsmonitor=false"]
    r = subprocess.run([*base, "cat-file", "blob", f"HEAD:{rel}"], cwd=str(worktree),  # noqa: S603
                       env=_env(), capture_output=True, timeout=60)
    if r.returncode != 0:
        return None
    mode = _git(worktree, "ls-files", "-s", "--", rel, check=False).stdout.split(" ", 1)[0]
    return r.stdout, mode == "100755"


def list_files(path: str | Path) -> list[str]:
    """Tracked + untracked-not-ignored files of a worktree (repo-relative)."""
    out = _git(_require_dir(path), "ls-files", "-z", "--cached", "--others",
               "--exclude-standard").stdout
    return sorted({f for f in out.split("\0") if f})


AGENT_NAME = "ConductLoop agent"
AGENT_EMAIL = "agent@conductloop.invalid"


def _stageable(wt: Path, path: str) -> bool:
    """True when ``git add`` can stage ``path`` without failing.

    A path the agent created and then deleted is neither tracked nor on disk,
    and ``git add`` refuses it: "fatal: pathspec '…' did not match any files".
    That single unusable path used to fail the whole commit and therefore the
    whole task — the work was done and lost. A tracked path stays stageable
    even when it is gone from disk: there the deletion is what gets staged.
    """
    if _git(wt, "ls-files", "--error-unmatch", "--", path, check=False).returncode == 0:
        return True
    return (wt / path).exists()


def commit_paths(worktree: str | Path, paths_: list[str], message: str) -> str | None:
    """Commit exactly ``paths_`` on the worktree's own ``cl/`` branch (local
    only: never push, never merge). Author/committer is the agent identity —
    never the user's — with signing and hooks off. Returns the new commit SHA,
    or None when there was nothing to commit. Callers pass a worktree already
    verified with ``assert_session_worktree``."""
    wt = _require_dir(worktree)
    branch = _git(wt, "symbolic-ref", "--short", "HEAD").stdout.strip()
    if not branch.startswith(BRANCH_PREFIX):
        raise WorktreeError(f"refusing to commit on {branch!r}")
    clean = [p for p in paths_ if p and not p.startswith("-")]
    if not clean:
        return None
    clean = [p for p in clean if _stageable(wt, p)]
    if not clean:
        return None
    _git(wt, "add", "-A", "--", *clean, _commit=True)
    if _git(wt, "diff", "--cached", "--quiet", check=False).returncode == 0:
        return None
    ident = (f"user.name={AGENT_NAME}", f"user.email={AGENT_EMAIL}", "commit.gpgsign=false")
    _git(wt, "commit", "-q", "--no-verify", "-m", message, config=ident, _commit=True)
    return _git(wt, "rev-parse", "HEAD").stdout.strip()


# ── operations ─────────────────────────────────────────────────────────────

def create(repo_path: str | Path, base_ref: str, *, session_id: int, role: str,
           root: str | Path | None = None) -> WorktreeInfo:
    """``git worktree add -b cl/<role>/<id> <root>/<slug>/<id> <base_ref>``."""
    repo = repo_toplevel(repo_path)
    if not base_ref or base_ref.startswith("-"):
        raise WorktreeError("base_ref is required")
    base_commit = _git(repo, "rev-parse", "--verify", "--quiet", f"{base_ref}^{{commit}}",
                       check=False)
    if base_commit.returncode != 0:
        raise WorktreeError(f"base_ref not found: {base_ref}")
    branch = branch_name(role, session_id)
    _check_branch(repo, branch, base_ref)
    if _git(repo, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}",
            check=False).returncode == 0:
        raise WorktreeError(f"branch {branch} already exists")
    path = worktree_path(repo, session_id, root)
    _check_outside_repo(repo, path)
    if path.exists():
        raise WorktreeError(f"worktree path already exists: {path}")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        # Something that is not a directory sits in the way: the worktree
        # cannot be created, and the app says so instead of crashing.
        raise WorktreeError(f"could not create the worktree directory: {e}") from None
    try:
        # Git is given the path with "/" as the separator: it is the spelling
        # git itself uses on every platform, and a path of Windows with
        # backslashes is a path git has to unescape before it can use it.
        _git(repo, "worktree", "add", "-b", branch, relpaths.posix(path),
             base_commit.stdout.strip())
    except WorktreeError:
        # The worktree was not created: the directory it would have lived in
        # must not stay behind as an empty shell for every failed session.
        _cleanup_empty_parent(path)
        raise
    return inspect(repo, path, base_ref, root=root)


def inspect(repo_path: str | Path, path: str | Path, base_ref: str, *,
            root: str | Path | None = None) -> WorktreeInfo:
    repo = repo_toplevel(repo_path)
    p, wt = _ours(repo, path, root)
    _require_dir(p)
    branch = wt.get("branch", "").removeprefix("refs/heads/")
    status = _git(p, "status", "--porcelain=v1", "-z", "--untracked-files=all").stdout
    changed = [e[3:] for e in status.split("\0") if len(e) > 3]
    ahead = int(_git(p, "rev-list", "--count", f"{base_ref}..HEAD").stdout.strip() or 0)
    files = [f for f in _git(p, "diff", "--name-only", "-z", f"{base_ref}...HEAD")
             .stdout.split("\0") if f]
    # The path of the worktree is the same on every platform: the separator
    # is always "/", so the session, the database and the page that shows it
    # say the same thing everywhere.
    return WorktreeInfo(path=relpaths.posix(p), branch=branch, base_ref=base_ref,
                        head=wt.get("HEAD", ""), dirty=bool(changed), changed=changed,
                        ahead=ahead, files_vs_base=files)


def prune(repo_path: str | Path, path: str | Path, base_ref: str, *,
          root: str | Path | None = None) -> PruneResult:
    """Remove the worktree and its branch ONLY if it is clean and has no commits
    beyond ``base_ref``; otherwise keep both and say why ("para revisar").

    Cleaning up twice is not an error: a worktree that is already gone is
    reported as removed, so the caller can prune again without a try/except.
    """
    repo = repo_toplevel(repo_path)
    p = Path(path).expanduser().resolve()
    base = (Path(root).expanduser() if root else default_root()).resolve()
    if not _under(base, p):
        raise WorktreeError("not a session worktree (outside the worktrees root)")
    if _is_main_checkout(repo, p):
        raise WorktreeError("refusing to operate on the main checkout")
    wt = _registration(repo, p)
    if wt is None:
        # Not registered: either it was already pruned (nothing is left to do)
        # or it is a directory that is not ours — that one is never touched.
        if not p.exists():
            return PruneResult(True, "removed: already gone")
        raise WorktreeError("not a registered worktree of this repo")
    branch = wt.get("branch", "").removeprefix("refs/heads/")
    if not branch.startswith(BRANCH_PREFIX):
        raise WorktreeError(f"worktree is on {branch or 'a detached HEAD'}, not a session branch")
    if not p.is_dir():
        # The directory was deleted behind our back: the registration and the
        # branch are still there, and the branch may still hold work.
        return _prune_gone_dir(repo, p, wt, branch, base_ref)
    info = inspect(repo, p, base_ref, root=root)
    if info.dirty:
        return PruneResult(False, "kept: uncommitted changes", info)
    if info.ahead:
        return PruneResult(False, f"kept: {info.ahead} commit(s) to review on {info.branch}", info)
    _git(repo, "worktree", "remove", info.path)          # no --force: git refuses if dirty
    # Delete the branch only if it still points at the commit inspected above
    # (ahead == 0): a commit made in between makes update-ref refuse, and the
    # branch is kept for review instead of being lost.
    _check_branch(repo, info.branch, base_ref)
    if _git(repo, "update-ref", "-d", f"refs/heads/{info.branch}", info.head,
            check=False).returncode != 0:
        return PruneResult(False, f"kept: {info.branch} moved while pruning", info)
    _cleanup_empty_parent(info.path)
    return PruneResult(True, "removed: clean and no commits", info)


def _branch_ahead(repo: Path, base_ref: str, branch: str) -> int:
    """How many commits ``branch`` has beyond ``base_ref`` (0 when it cannot be
    told: the branch is gone, or the base is not there any more)."""
    out = _git(repo, "rev-list", "--count", f"{base_ref}..{branch}", check=False).stdout.strip()
    try:
        return int(out or 0)
    except ValueError:
        return 0


def _prune_gone_dir(repo: Path, path: Path, wt: dict[str, str], branch: str,
                    base_ref: str) -> PruneResult:
    """Prune a worktree whose directory was deleted behind our back.

    The work is gone from the disk, but the branch may still hold commits
    nobody reviewed: those are kept — a deleted directory is never a reason to
    lose work. Only a branch that is level with the base is deleted, and the
    stale registration of the worktree goes with it.
    """
    ahead = _branch_ahead(repo, base_ref, branch)
    info = WorktreeInfo(path=relpaths.posix(path), branch=branch, base_ref=base_ref,
                        head=wt.get("HEAD", ""), dirty=False, changed=[],
                        ahead=ahead, files_vs_base=[])
    if ahead:
        return PruneResult(False, f"kept: {ahead} commit(s) to review on {branch}", info)
    # --force: there is no directory left for git to check whether it is dirty.
    _git(repo, "worktree", "remove", "--force", relpaths.posix(path))
    _check_branch(repo, branch, base_ref)
    if _git(repo, "update-ref", "-d", f"refs/heads/{branch}", info.head,
            check=False).returncode != 0:
        return PruneResult(False, f"kept: {branch} moved while pruning", info)
    _cleanup_empty_parent(path)
    return PruneResult(True, "removed: the worktree directory was already gone", info)


def dry_merge(repo_path: str | Path, base_ref: str, branch: str) -> DryMergeResult:
    """Simulate merging ``branch`` into ``base_ref`` without touching anything."""
    repo = repo_toplevel(repo_path)
    if git_version(repo) < MIN_MERGE_TREE_GIT:
        raise WorktreeError("git >= 2.38 is required for merge-tree --write-tree")
    for ref in (base_ref, branch):
        if not ref or ref.startswith("-"):
            raise WorktreeError("refs are required")
    r = _git(repo, "merge-tree", "--write-tree", "--name-only", "--no-messages",
             base_ref, branch, check=False)
    if r.returncode not in (0, 1):
        raise WorktreeError(f"git merge-tree failed: {r.stderr.strip()[:300]}")
    lines = [ln for ln in r.stdout.splitlines() if ln]
    tree = lines[0] if lines else None
    conflicts = sorted(set(lines[1:])) if r.returncode == 1 else []
    return DryMergeResult(clean=r.returncode == 0, conflicts=conflicts, tree=tree)


# ── the state of a branch, read from the repository (task #305) ─────────────
# The worktree of a session is pruned when its work is integrated, so the
# worktree is not where the truth about the work is: the repository is. These
# two readers answer with the history of the repository and with nothing else.

# The subject of a commit that carries the work of a task: "cl: task #305 …"
# (the message of a session) or "task #305: …" (the title of its pull
# request). The number of the task is what makes the commit traceable.
_TASK_SUBJECT = re.compile(r"^(?:cl:\s*)?task #(\d+)\b")

def branch_state(repo_path: str | Path, base_ref: str, branch: str) -> dict[str, Any]:
    """What the branch of a session has, read from the repository itself.

    Four facts, and none of them is an error: a repository that is gone, a
    branch that does not exist and a base that is not there any more are
    answers, not failures.

    * ``exists`` — the branch is there;
    * ``head`` — the commit it points at (empty when it is not there);
    * ``ahead`` — how many commits it has that the base does not have;
    * ``integrated`` — the base already has everything the branch has, so
      the work of the branch is already in the base.

    It never raises: a state of the machine is not a failure of the server.
    """
    out = {"exists": False, "head": "", "ahead": 0, "integrated": False,
           "base_exists": False, "repo": ""}
    if not base_ref or not branch:
        return out
    try:
        repo = repo_toplevel(repo_path)
    except (WorktreeError, OSError):
        return out
    out["repo"] = str(repo)
    base = _git(repo, "rev-parse", "--verify", "--quiet", base_ref, check=False)
    if base.returncode != 0:
        return out
    out["base_exists"] = True
    ref = f"refs/heads/{branch.removeprefix('refs/heads/')}"
    head = _git(repo, "rev-parse", "--verify", "--quiet", ref, check=False)
    if head.returncode != 0:
        return out
    out["exists"] = True
    out["head"] = head.stdout.strip()
    count = _git(repo, "rev-list", "--count", f"{base_ref}..{ref}", check=False)
    try:
        out["ahead"] = int(count.stdout.strip() or 0)
    except ValueError:
        out["ahead"] = 0
    # No commit of the branch that the base does not have: the base already
    # has the work of the branch (it was merged, or it was pushed and the
    # pull request was merged).
    out["integrated"] = out["ahead"] == 0
    return out


def sha_in_base(repo_path: str | Path, base_ref: str, sha: str) -> bool:
    """Whether the base branch already has a commit.

    A commit that the base has is a commit that is already integrated, even
    when the branch that carried it is gone. It never raises: a commit that
    is not there (a rewritten history, a garbage-collected object) is not in
    the base.
    """
    if not base_ref or not sha:
        return False
    try:
        repo = repo_toplevel(repo_path)
    except (WorktreeError, OSError):
        return False
    out = _git(repo, "rev-list", "--count", f"{base_ref}..{sha}", check=False)
    if out.returncode != 0:
        return False
    try:
        return int(out.stdout.strip() or 0) == 0
    except ValueError:
        return False


def task_commits_in_base(repo_path: str | Path, base_ref: str) -> dict[int, list[str]]:
    """The commits of the base that carry the work of each task.

    A session commits its work with the message ``cl: task #<id> <title>``
    (``sessions.commits``), and the pull request of the task carries
    ``task #<id>: <what it is for>`` (``sessions.trace``). So the history of
    the base says which tasks are already in it — even when the branch of the
    session is gone, which is what happens when the branch is pruned or
    deleted after the merge.

    It is a trace, not a proof: a task that is not in the map may still be in
    the base under a message this reader does not know. It never raises.
    """
    out: dict[int, list[str]] = {}
    if not base_ref:
        return out
    try:
        repo = repo_toplevel(repo_path)
    except (WorktreeError, OSError):
        return out
    log = _git(repo, "log", "--format=%H%x1f%s", base_ref, check=False)
    if log.returncode != 0:
        return out
    for line in log.stdout.splitlines():
        sha, _, subject = line.partition("\x1f")
        if not sha or not subject:
            continue
        match = _TASK_SUBJECT.match(subject)
        if not match:
            continue
        out.setdefault(int(match.group(1)), []).append(sha.strip())
    return out


def list_session_worktrees(repo_path: str | Path, *,
                           root: str | Path | None = None) -> list[dict[str, str]]:
    repo = repo_toplevel(repo_path)
    base = (Path(root).expanduser() if root else default_root()).resolve()
    out = []
    for wt in _registered(repo)[1:]:
        p = Path(wt.get("worktree", "")).resolve()
        if _under(base, p) and wt.get("branch", "").removeprefix("refs/heads/").startswith(BRANCH_PREFIX):
            out.append({"path": relpaths.posix(p), "branch": wt["branch"].removeprefix("refs/heads/"),
                        "head": wt.get("HEAD", "")})
    return out


# ── applying a branch to the local repository ──────────────────────────────
# The person's own repository, their own branch, their own git: the merge
# happens in the checkout they already have, on their click. "merge" is NOT in
# the allow-list the agents use (they never merge anything): it is allowed
# here, and only here.

_MERGE_GIT = frozenset({"merge"})


def current_branch(repo_path: str | Path) -> str:
    """The branch the main checkout is on ('' when it is a detached HEAD)."""
    repo = repo_toplevel(repo_path)
    return _git(repo, "symbolic-ref", "--short", "HEAD", check=False).stdout.strip()


def dirty_paths(repo_path: str | Path) -> list[str]:
    """The paths that make the main checkout dirty (empty = a clean tree)."""
    repo = repo_toplevel(repo_path)
    out = _git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=all").stdout
    return [e[3:] for e in out.split("\0") if len(e) > 3]


def apply_branch(repo_path: str | Path, base_ref: str, branch: str) -> ApplyResult:
    """Merge ``branch`` into ``base_ref`` in the local repository. Never pushes.

    The merge only happens when the checkout is on the base branch and its
    working tree is clean: the person's repository is not touched while it
    holds work of their own. A fast-forward is preferred; a clean merge is
    allowed; a conflict aborts the merge and leaves the repository exactly as
    it was (nothing is half-merged, nothing is lost).
    """
    repo = repo_toplevel(repo_path)
    if not base_ref or base_ref.startswith("-") or not branch or branch.startswith("-"):
        raise WorktreeError("refs are required")
    base = base_ref.removeprefix("refs/heads/")
    head = current_branch(repo)
    if head != base:
        return ApplyResult(False, error="not_on_base",
                           message=(f"the repository is on {head or 'a detached HEAD'}, "
                                    f"not on {base}"))
    dirty = dirty_paths(repo)
    if dirty:
        return ApplyResult(False, error="repo_dirty",
                           message="the repository has changes it has not committed",
                           files=dirty[:20])
    if _git(repo, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}",
            check=False).returncode != 0:
        return ApplyResult(False, error="no_branch", message=f"the branch {branch} is gone")
    # A fast-forward moves the base branch to the branch and nothing else.
    ff = _git(repo, "merge", "--ff-only", branch, check=False, extra=_MERGE_GIT)
    if ff.returncode == 0:
        return ApplyResult(True, commit=_git(repo, "rev-parse", "HEAD").stdout.strip(),
                           fast_forward=True)
    # Not a fast-forward: a clean merge is allowed, a conflict is not.
    merge = _git(repo, "merge", "--no-edit", branch, check=False, extra=_MERGE_GIT)
    if merge.returncode == 0:
        return ApplyResult(True, commit=_git(repo, "rev-parse", "HEAD").stdout.strip())
    conflicts = _git(repo, "diff", "--name-only", "--diff-filter=U",
                     check=False).stdout.split()
    _git(repo, "merge", "--abort", check=False, extra=_MERGE_GIT)
    if conflicts:
        return ApplyResult(False, error="merge_conflict",
                           message="the branch conflicts with the local repository",
                           files=conflicts[:20])
    return ApplyResult(False, error="merge_failed",
                       message=(merge.stderr or merge.stdout or "git merge failed").strip()[:300])
