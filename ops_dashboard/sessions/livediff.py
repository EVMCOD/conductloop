"""The live diff of a session (task #281).

The owner wants to see the work of a session as it stands *now*: the files
it touched in its own worktree and the lines it added and removed. This
module is the part of that answer that does not need the web — it reads the
worktree with git and returns a plain dictionary, which the route turns
into JSON.

The rules of the module:

* it never fails because of the disk: a session without a worktree, a
  worktree that was deleted behind the back of the app, a repository that
  is gone, a git that is not installed, a git that takes too long — all of
  them are an answer with an empty diff, never an exception;
* the git it runs is the git of the sessions (``worktrees._git``): no
  hooks, no credentials, no protocols, and only the commands of the
  allow-list;
* the size of the answer is bounded: ``max_bytes`` says how many bytes of
  diff come back, and a diff that does not fit is cut at a line and says
  so (``truncated``);
* the diff is taken against the base of the session when that base is
  still there, and against ``HEAD`` when it is not (a base that was
  deleted must not turn the answer into an error).
"""
from __future__ import annotations

import os
import re
import subprocess
from typing import Any

from . import worktrees

# The size of the answer, in bytes of diff. The owner asks for a bigger one
# with ``?max_bytes=``; the two limits below are the ones that hold whatever
# he asks for (a diff of a whole repository does not have to fit in a page).
MIN_MAX_BYTES = 1024
MAX_MAX_BYTES = 200_000
DEFAULT_MAX_BYTES = 32_768

# The git of a diff is quick; a repository that hangs must not hold the
# page (the answer of a timeout is an empty diff, not a broken page).
GIT_TIMEOUT = 15

# A number, and only a number: "12" is a size, "12.5", "-1", "1e3", "abc" and
# the digits of another alphabet (which python does not read as a number)
# are not.
_NUMBER = re.compile(r"^[0-9]+$")


class MaxBytesError(ValueError):
    """The size asked for is not a number the API can use."""


def parse_max_bytes(raw: Any) -> int:
    """The size of the diff, in bytes — or a clean refusal.

    Without a size the answer is the default one. A size that is not a
    positive whole number is refused (the route answers a 400, never a 500
    of the server). A size outside the limits is brought back inside them:
    the owner asks for what he wants, the answer stays what the page can
    carry.
    """
    if raw is None:
        return DEFAULT_MAX_BYTES
    if isinstance(raw, bool):
        raise MaxBytesError("max_bytes: must be a positive integer")
    if isinstance(raw, int):
        text = str(raw)
    elif isinstance(raw, str):
        text = raw.strip()
    else:
        raise MaxBytesError("max_bytes: must be a positive integer")
    if not text:
        return DEFAULT_MAX_BYTES
    if not _NUMBER.match(text):
        raise MaxBytesError("max_bytes: must be a positive integer")
    try:
        value = int(text)
    except ValueError:      # a number of thousands of digits: python refuses it
        raise MaxBytesError("max_bytes: must be a positive integer") from None
    if value < 1:
        raise MaxBytesError("max_bytes: must be a positive integer")
    return max(MIN_MAX_BYTES, min(MAX_MAX_BYTES, value))


def clip(text: str, max_bytes: int) -> tuple[str, bool]:
    """The text, cut at ``max_bytes`` and at a line — and whether it was cut.

    The cut is made at the last line that fits, so the diff does not end in
    the middle of a line of code.
    """
    raw = text.encode("utf-8", "replace")
    if len(raw) <= max_bytes:
        return text, False
    cut = raw[:max_bytes]
    end = cut.rfind(b"\n")
    if end >= 0:
        cut = cut[: end + 1]
    return cut.decode("utf-8", "replace"), True


def _git(cwd: str, *args: str) -> subprocess.CompletedProcess:
    """A git of the sessions that never fails the caller.

    The command is not on the allow-list, the git is not installed, the
    repository is gone, the command takes too long: the answer is a failed
    command with no output, and the caller reads an empty diff.
    """
    try:
        return worktrees._git(cwd, *args, check=False, timeout=GIT_TIMEOUT)
    except (worktrees.WorktreeError, OSError, subprocess.SubprocessError):
        return subprocess.CompletedProcess(args=["git", *args], returncode=1,
                                           stdout="", stderr="")


def _git_text(cwd: str, *args: str) -> str:
    done = _git(cwd, *args)
    if done.returncode != 0:
        return ""
    return done.stdout or ""


def _resolves(cwd: str, ref: str) -> bool:
    """Does this ref exist in the repository?"""
    if not ref or ref.startswith("-"):
        return False
    done = _git(cwd, "rev-parse", "--verify", "--quiet", ref + "^{commit}")
    return done.returncode == 0 and bool((done.stdout or "").strip())


def _ref(cwd: str, base: str) -> str:
    """The ref the diff is taken against.

    The base of the session when it is still there (the diff of the work of
    the session against the branch it started from), and ``HEAD`` when it is
    not (a base that was deleted must not turn the answer into an error).
    """
    if _resolves(cwd, base):
        return base
    return "HEAD"


def _entries(names: str) -> list[tuple[str, str]]:
    """The (status, path) of every file the diff touches.

    ``--name-status -z`` writes the status of the file and its path
    separated by a NUL; a rename carries the old name and the new one, and
    the new one is the file that exists now.
    """
    out: list[tuple[str, str]] = []
    tokens = names.split("\0")
    i = 0
    while i < len(tokens):
        status = tokens[i]
        i += 1
        if not status:
            continue
        if i >= len(tokens):
            break
        if status[0] in ("R", "C"):
            i += 1        # the old name of a rename or a copy
        if i >= len(tokens):
            break
        out.append((status, tokens[i]))
        i += 1
    return out


def _counts(numstat: str) -> dict[str, tuple[int, int]]:
    """The lines added and removed, by file (``--numstat -z``)."""
    out: dict[str, tuple[int, int]] = {}
    for token in numstat.split("\0"):
        if not token:
            continue
        parts = token.split("\t")
        if len(parts) < 3:
            continue
        added = parts[0].strip()
        removed = parts[1].strip()
        path = "\t".join(parts[2:])
        out[path] = (int(added) if added.isdigit() else 0,
                     int(removed) if removed.isdigit() else 0)
    return out


def _uncommitted(session: dict) -> list[str]:
    """The paths the session changed and did not commit (the old answer).

    It is the list of the worktree that is still open; it is empty when the
    worktree is not there any more or when it is not ours.
    """
    repo = str(session.get("repo_path") or "").strip()
    worktree = str(session.get("worktree_path") or "").strip()
    base = str(session.get("base_ref") or "").strip()
    if not repo or not worktree or not os.path.isdir(worktree):
        return []
    if str(session.get("status") or "") in ("closed", "failed"):
        return []
    try:
        return list(worktrees.inspect(repo, worktree, base).changed)
    except Exception:       # noqa: BLE001 - a broken worktree is an empty list
        return []


def live_diff(session: dict, *, max_bytes: int = DEFAULT_MAX_BYTES) -> dict:
    """The diff of a session, as it stands now.

    The answer always has the same shape: ``session_id``, ``branch``,
    ``has_worktree``, ``truncated``, ``files`` and ``diff``. A session
    without a worktree (or with a worktree that is gone) is an answer with
    ``has_worktree: false``, an empty list of files and an empty diff — not
    a failure.
    """
    sid = session.get("id")
    branch = str(session.get("branch") or "")
    base = str(session.get("base_ref") or "").strip()
    worktree = str(session.get("worktree_path") or "").strip()
    out: dict[str, Any] = {
        "ok": True,
        "session_id": sid,
        "branch": branch,
        "base_ref": base,
        "has_worktree": False,
        "truncated": False,
        "files": [],
        "file_stats": [],
        "diff": "",
        "stat": "",
        "uncommitted": [],
    }
    if not worktree or not os.path.isdir(worktree):
        return out
    out["has_worktree"] = True
    ref = _ref(worktree, base)
    common = ("diff", "--no-ext-diff", "--no-textconv", "--no-color")
    stat = _git_text(worktree, *common, "--stat", ref, "--")
    raw = _git_text(worktree, *common, ref, "--")
    names = _git_text(worktree, *common, "--name-status", "-z", ref, "--")
    numstat = _git_text(worktree, *common, "--numstat", "-z", ref, "--")
    entries = _entries(names)
    counts = _counts(numstat)
    out["files"] = [path for _status, path in entries]
    out["file_stats"] = [
        dict(path=path, status=(status[:1] or "M"),
             additions=counts.get(path, (0, 0))[0],
             deletions=counts.get(path, (0, 0))[1])
        for status, path in entries
    ]
    out["stat"] = clip(stat, max_bytes)[0]
    text, cut = clip(raw, max_bytes)
    out["diff"] = text
    out["truncated"] = cut
    out["uncommitted"] = _uncommitted(session)
    return out
