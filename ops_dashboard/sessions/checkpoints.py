"""The checkpoints of a session and the .patch export of its work (task #298).

Two things the owner of a session needs, and both of them have to be safe:

* the **.patch** of the session: the changes of its worktree as a
  standard unified patch (``git apply`` reads it), so the work can leave
  the app — a pull request, a colleague, a copy of the disk;
* the **checkpoints** of the session: a snapshot of its worktree that can
  be restored later — the ``/rewind`` of Claude Code, the checkpoints of
  Cursor — so a wrong turn is one click away from being undone.

The rules of the module:

* it never fails because of the disk: a session without a worktree, a
  worktree that was deleted behind the back of the app, a repository
  that is gone, a git that is not installed — all of them are an answer
  with an empty patch, never an exception;
* it never touches ``main`` and never touches a checkout that is not
  ours: the worktree of the session is checked with the rules of
  ``worktrees`` (under the worktrees root, registered in the repository,
  on a ``cl/`` branch) before a byte of it is read or written;
* the work is never lost: a restore takes a checkpoint of the current
  state first ("Auto-backup before restore"), and it refuses itself
  when the ``HEAD`` of the worktree moved to another commit
  (``head_changed``) instead of resetting anything;
* the answer is bounded (``max_bytes``) and the secrets of the patch are
  redacted (``limits.redact``) before the patch leaves the app.
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from . import limits, livediff, worktrees

# The size of the patch that comes back, in bytes.
MAX_PATCH_BYTES = 200_000
# The size of one untracked file that a checkpoint keeps, the size of all
# of them together and how many of them there may be: a checkpoint is a
# safety net, not a copy of the disk.
MAX_UNTRACKED_FILE_BYTES = 256_000
MAX_UNTRACKED_TOTAL_BYTES = 1_000_000
MAX_UNTRACKED_FILES = 200
# The git of a checkpoint is quick; a repository that hangs must not hold
# the page (the answer of a timeout is an empty patch, not a broken page).
GIT_TIMEOUT = 30
# The label of the checkpoint that is taken before a restore, so the work
# that is being rewound is never lost.
BACKUP_LABEL = "Auto-backup before restore"
# The line git writes when a file does not end with a newline.
NO_NEWLINE = "\\" + " No newline at end of file\n"


class CheckpointError(RuntimeError):
    """A refused checkpoint operation (the message is safe to show).

    ``code`` says what happened (``no_worktree``, ``not_found``,
    ``session_running``, ``head_changed``...) and ``status`` is the answer
    the route gives: a 404 for a checkpoint that is not there, a 409 for
    a state that does not allow the operation.
    """

    def __init__(self, code: str, message: str, *, status: int = 409):
        super().__init__(message)
        self.code = code
        self.status = status


# ── git plumbing ────────────────────────────────────────────────────────────

def _git(cwd: str | Path, *args: str,
         stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    """A git of the sessions that never fails the caller.

    The command is not on the allow-list, the git is not installed, the
    repository is gone, the command takes too long: the answer is a
    failed command with no output, and the caller reads an empty patch.
    """
    try:
        return worktrees._git(cwd, *args, check=False, timeout=GIT_TIMEOUT, stdin=stdin)
    except (worktrees.WorktreeError, OSError, subprocess.SubprocessError):
        return subprocess.CompletedProcess(args=["git", *args], returncode=1,
                                           stdout="", stderr="")


def _git_text(cwd: str | Path, *args: str, stdin: str | None = None) -> str:
    """The output of a git of the sessions ("" when it failed)."""
    done = _git(cwd, *args, stdin=stdin)
    if done.returncode != 0:
        return ""
    return done.stdout or ""


def _resolves(worktree: Path, ref: str) -> bool:
    """Does this ref exist in the repository?"""
    if not ref or ref.startswith("-"):
        return False
    done = _git(worktree, "rev-parse", "--verify", "--quiet", ref + "^{commit}")
    return done.returncode == 0 and bool((done.stdout or "").strip())


def _ref(worktree: Path, base: str) -> str:
    """The ref the patch is taken against.

    The base of the session when it is still there (the work of the
    session against the branch it started from), and ``HEAD`` when it is
    not (a base that was deleted must not turn the answer into an error).
    """
    if base and _resolves(worktree, base):
        return base
    return "HEAD"


# ── the worktree of the session ─────────────────────────────────────────────

def _session_id(session: dict) -> int:
    """The id of the session (or a clean refusal)."""
    try:
        sid = int(session.get("id") or 0)
    except (TypeError, ValueError):
        sid = 0
    if sid < 1:
        raise CheckpointError("not_found", "no such session", status=404)
    return sid


def _worktree_of(session: dict) -> Path:
    """The worktree of the session, when it is still there.

    A session without a worktree, or with one that was deleted behind the
    back of the app, is a clean refusal (404) — not a failure of the
    server.
    """
    worktree = str(session.get("worktree_path") or "").strip()
    if not worktree:
        raise CheckpointError("no_worktree", "this session has no worktree", status=404)
    path = Path(worktree)
    if not path.is_dir():
        raise CheckpointError("no_worktree",
                              "the worktree of this session is gone", status=404)
    return path


def _assert_ours(session: dict, path: Path) -> str:
    """The branch of the worktree of the session — or a refusal.

    The worktree is checked with the rules of ``worktrees``: under the
    worktrees root, registered in the repository and on a ``cl/`` branch.
    The main checkout of the person is never one of them, so it is never
    read and never written.
    """
    repo = str(session.get("repo_path") or "").strip()
    if not repo:
        raise CheckpointError("no_worktree", "this session has no repository", status=404)
    try:
        _path, branch = worktrees.assert_session_worktree(repo, path)
    except (worktrees.WorktreeError, OSError) as e:
        raise CheckpointError("not_a_worktree", str(e), status=409) from None
    return branch


def _safe_relative(worktree: Path, rel: str) -> Path | None:
    """The path of ``rel`` inside the worktree — or None when it escapes it.

    A path of a worktree is relative and stays inside it: a path with
    ``..`` in it, an absolute path, or a path that leaves the worktree
    once it is resolved (a symlink that points out of it) is refused. The
    checkpoint of a session never writes outside its own worktree.
    """
    if not rel or rel.startswith("/") or "\\" in rel:
        return None
    parts = [part for part in rel.split("/") if part]
    if not parts or any(part in (".", "..") for part in parts):
        return None
    try:
        root = worktree.resolve()
        target = (worktree / rel).resolve()
    except OSError:
        return None
    if target != root and root not in target.parents:
        return None
    return worktree / rel


def _patchable(rel: str) -> bool:
    """Can this path be written in a patch?

    A space or a quote in the path would break the header of the patch
    (``git apply`` reads the paths of it), so a file with such a path is
    left out of the patch instead of breaking it.
    """
    return not any(char in rel for char in (" ", '"', "\t", "\\", "\n", "\r"))


# ── the files of the worktree ───────────────────────────────────────────────

def _untracked_paths(worktree: Path) -> list[str]:
    """The untracked files of the worktree (the ones git does not ignore)."""
    out = _git_text(worktree, "ls-files", "--others", "--exclude-standard", "-z")
    parts = out.split("\0")
    return [path for path in parts if path]


def _untracked_map(worktree: Path) -> dict[str, str]:
    """The untracked files of the worktree: their path and their content.

    Only text: a binary file (or a file that is too big) is left out of
    the checkpoint — it is not work that can be written back as text.
    """
    out: dict[str, str] = {}
    total = 0
    for rel in _untracked_paths(worktree):
        if len(out) >= MAX_UNTRACKED_FILES:
            break
        target = _safe_relative(worktree, rel)
        if target is None or not target.is_file():
            continue
        try:
            raw = target.read_bytes()
        except OSError:
            continue
        if len(raw) > MAX_UNTRACKED_FILE_BYTES:
            continue
        if total + len(raw) > MAX_UNTRACKED_TOTAL_BYTES:
            continue
        if b"\0" in raw:
            continue        # a binary file: not text
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        out[rel] = text
        total += len(raw)
    return out


def _new_file_patch(rel: str, content: str) -> str:
    """The patch that adds a file: the shape ``git apply`` reads."""
    lines = content.splitlines(keepends=True)
    body = []
    for line in lines:
        body.append("+" + line)
        if not line.endswith("\n"):
            body.append(NO_NEWLINE)
    header = (f"diff --git a/{rel} b/{rel}\n"
              f"new file mode 100644\n"
              f"--- /dev/null\n"
              f"+++ b/{rel}\n")
    if not lines:
        return header
    return header + f"@@ -0,0 +1,{len(lines)} @@\n" + "".join(body)


def _new_files_of(patch_text: str) -> list[str]:
    """The paths of the files that the patch adds.

    Only the files the patch creates (the ones whose old side is
    ``/dev/null``): a file that the patch changes is not one of them, and
    taking it away would break the patch.
    """
    out = []
    added = False
    for line in patch_text.splitlines():
        if line.startswith("--- "):
            added = line[4:].strip() == "/dev/null"
        elif line.startswith("+++ ") and added:
            rel = line[4:].strip()
            if rel and rel != "/dev/null":
                out.append(rel)
            added = False
    return out


def _changed_files(worktree: Path, head_sha: str) -> int:
    """How many files the worktree holds that ``HEAD`` does not."""
    names = _git_text(worktree, "diff", "--name-only", "--no-ext-diff",
                      head_sha or "HEAD", "-z", "--")
    parts = names.split("\0")
    files = {name for name in parts if name}
    files.update(_untracked_paths(worktree))
    return len(files)


# ── the database ────────────────────────────────────────────────────────────

def _connect() -> sqlite3.Connection:
    """A connection of the database of the app."""
    from .. import db as _db

    return _db.get_connection()


@contextmanager
def _tx() -> Iterator[sqlite3.Connection]:
    """A write transaction of the app (one writer at a time)."""
    conn = _connect()
    conn.isolation_level = None
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")
    finally:
        conn.close()


def _decode_untracked(raw: Any) -> dict[str, str]:
    """The untracked files of a checkpoint: the map of path to text."""
    if isinstance(raw, dict):
        return {str(k): str(v) for k, v in raw.items()}
    try:
        data = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items()}


def _checkpoint(session_id: int, checkpoint_id: int) -> dict | None:
    """The checkpoint of the session — or None when it is not its own."""
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT id, session_id, label, base_ref, head_sha, patch_text, "
            "untracked_json, files_count, created_at FROM session_checkpoints "
            "WHERE id = ?", (int(checkpoint_id),)).fetchone()
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    if row is None:
        return None
    checkpoint = dict(row)
    if int(checkpoint.get("session_id") or 0) != int(session_id):
        # It belongs to another session: it is not the checkpoint of this one.
        return None
    return checkpoint


# ── the patch of a session ──────────────────────────────────────────────────

def build_session_patch(session: dict, *, max_bytes: int = MAX_PATCH_BYTES) -> dict:
    """The work of a session as a unified patch (``git apply`` reads it).

    The answer always has the same shape: ``filename``, ``patch``,
    ``truncated``, ``base_ref`` and ``branch``. A session without a
    worktree (or with a worktree that is gone) is an answer with an empty
    patch — not a failure.

    The patch holds the tracked files of the worktree against the base of
    the session (``HEAD`` when the base is gone) and the untracked files
    as the additions they are. It is cut at ``max_bytes`` and says so
    (``truncated``), and the secrets it may carry are redacted before it
    leaves the app.
    """
    sid = session.get("id")
    branch = str(session.get("branch") or "")
    base_ref = str(session.get("base_ref") or "").strip()
    out: dict[str, Any] = {}
    out["filename"] = f"cl-session-{sid}.patch"
    out["patch"] = ""
    out["truncated"] = False
    out["base_ref"] = base_ref
    out["branch"] = branch
    worktree = str(session.get("worktree_path") or "").strip()
    if not worktree or not os.path.isdir(worktree):
        return out
    path = Path(worktree)
    ref = _ref(path, base_ref)
    out["base_ref"] = ref
    text = _git_text(path, "diff", "--binary", "--no-ext-diff", "--no-textconv",
                     "--no-color", ref, "--")
    for rel, content in _untracked_map(path).items():
        if _patchable(rel):
            text += _new_file_patch(rel, content)
    text = limits.redact(text)
    clipped, cut = livediff.clip(text, max_bytes)
    out["patch"] = clipped
    out["truncated"] = cut
    return out


# ── the checkpoints of a session ─────────────────────────────────────────────

def create_checkpoint(session: dict, *, label: str = "") -> dict:
    """Take a checkpoint of the worktree of a session.

    The checkpoint holds the ``HEAD`` of the worktree, the patch of the
    tracked files against it and the content of the untracked files, so
    the state of the work can be restored later.

    It raises a ``CheckpointError`` when the session has no worktree
    (404), when the session is closed (409) or when the worktree is not
    ours (409) — nothing is written in any of those cases.
    """
    sid = _session_id(session)
    status = str(session.get("status") or "")
    if status in ("closed", "failed"):
        raise CheckpointError("session_closed", f"this session is {status}", status=409)
    path = _worktree_of(session)
    _assert_ours(session, path)
    head_sha = _git_text(path, "rev-parse", "HEAD").strip()
    patch_text = _git_text(path, "diff", "--binary", "--no-ext-diff", "--no-textconv",
                           "--no-color", head_sha or "HEAD", "--")
    untracked = _untracked_map(path)
    files_count = _changed_files(path, head_sha)
    base_ref = str(session.get("base_ref") or "")
    now = int(time.time())
    try:
        with _tx() as conn:
            cur = conn.execute(
                "INSERT INTO session_checkpoints (session_id, label, base_ref, head_sha, "
                "patch_text, untracked_json, files_count, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (sid, label, base_ref, head_sha, patch_text,
                 json.dumps(untracked, ensure_ascii=False), files_count, now))
            row_id = int(cur.lastrowid or 0)
    except sqlite3.Error as e:
        raise CheckpointError("not_saved",
                              f"the checkpoint could not be saved: {e}", status=409) from None
    out: dict[str, Any] = {}
    out["id"] = row_id
    out["session_id"] = sid
    out["label"] = label
    out["base_ref"] = base_ref
    out["head_sha"] = head_sha
    out["files_count"] = files_count
    out["created_at"] = now
    out["patch_bytes"] = len(patch_text)
    out["untracked_count"] = len(untracked)
    return out


def list_checkpoints(session_id: int) -> list[dict]:
    """The checkpoints of a session, the newest first.

    The metadata only: the patch and the untracked files of a checkpoint
    are big, and the list of the page does not need them.
    """
    try:
        conn = _connect()
    except Exception:       # noqa: BLE001 - no database, no checkpoints
        return []
    try:
        rows = conn.execute(
            "SELECT id, session_id, label, base_ref, head_sha, files_count, created_at, "
            "LENGTH(patch_text) AS patch_bytes, LENGTH(untracked_json) AS untracked_bytes "
            "FROM session_checkpoints WHERE session_id = ? ORDER BY id DESC",
            (int(session_id),)).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    return [dict(row) for row in rows]


def restore_checkpoint(session: dict, checkpoint_id: int, *,
                       is_running: bool = False) -> dict:
    """Put the worktree of a session back to the state of a checkpoint.

    It refuses itself when the session is working (409 ``session_running``),
    when the checkpoint is not one of this session (404 ``not_found``),
    when the session has no worktree (404) and when the ``HEAD`` of the
    worktree moved to another commit since the checkpoint was taken
    (409 ``head_changed``): the work of the session is never reset by
    accident.

    Before anything is written, a checkpoint of the current state is
    taken ("Auto-backup before restore"): the work is never lost.

    The tracked files go back to ``HEAD`` and the patch of the checkpoint
    is applied on top of them; the untracked files of the checkpoint are
    written back. The files that were created after the checkpoint are
    left where they are — they are in the backup checkpoint.
    """
    sid = _session_id(session)
    if is_running or str(session.get("status") or "") == "running":
        raise CheckpointError("session_running",
                              "this session is working: stop it before rewinding it",
                              status=409)
    checkpoint = _checkpoint(sid, checkpoint_id)
    if checkpoint is None:
        raise CheckpointError("not_found", "no such checkpoint", status=404)
    path = _worktree_of(session)
    _assert_ours(session, path)
    head = _git_text(path, "rev-parse", "HEAD").strip()
    head_sha = str(checkpoint.get("head_sha") or "")
    if head_sha and head != head_sha:
        raise CheckpointError(
            "head_changed",
            "the worktree moved to another commit since the checkpoint was taken: "
            "the checkpoint cannot be restored", status=409)
    # The safety net: the work that is about to be rewound is kept.
    backup = create_checkpoint(session, label=BACKUP_LABEL)
    patch_text = str(checkpoint.get("patch_text") or "")
    untracked = _decode_untracked(checkpoint.get("untracked_json"))

    # 1. The tracked files back to HEAD: the patch of the current state is
    #    undone (git does it, binary files included).
    current = _git_text(path, "diff", "--binary", "--no-ext-diff", "--no-textconv",
                        "--no-color", head or "HEAD", "--")
    if current.strip():
        done = _git(path, "apply", "--reverse", "--whitespace=nowarn", "-", stdin=current)
        if done.returncode != 0:
            raise CheckpointError("restore_failed",
                                  "the changes of the worktree could not be undone",
                                  status=409)
    # 2. The patch of the checkpoint on top of HEAD.
    if patch_text.strip():
        _remove_new_files(path, _new_files_of(patch_text))
        done = _git(path, "apply", "--whitespace=nowarn", "-", stdin=patch_text)
        if done.returncode != 0:
            raise CheckpointError("restore_failed",
                                  "the checkpoint could not be applied to the worktree",
                                  status=409)
    # 3. The untracked files of the checkpoint.
    written = _write_untracked(path, untracked)
    restored: dict[str, Any] = {}
    restored["checkpoint_id"] = int(checkpoint_id)
    restored["head_sha"] = head
    restored["files"] = written
    restored["patch_bytes"] = len(patch_text)
    out: dict[str, Any] = {}
    out["restored"] = restored
    out["backup_checkpoint"] = backup
    return out


def _remove_new_files(worktree: Path, rels: list[str]) -> None:
    """Take away the files that the patch is going to add.

    ``git apply`` refuses to add a file that is already there. A file
    that the patch adds and that the worktree still holds is taken away
    first — the content of the checkpoint is written in its place, and the
    backup checkpoint holds what was there.
    """
    for rel in rels:
        if not _patchable(rel):
            continue
        target = _safe_relative(worktree, rel)
        if target is None or not target.is_file():
            continue
        try:
            target.unlink()
        except OSError:
            continue


def _write_untracked(worktree: Path, files: dict[str, str]) -> list[str]:
    """Write the untracked files of a checkpoint back into the worktree."""
    written: list[str] = []
    for rel, content in files.items():
        target = _safe_relative(worktree, rel)
        if target is None:
            continue
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        except OSError:
            continue
        written.append(rel)
    return written
