"""Is the code on disk newer than the code that is running?

While the app is being developed it runs from a git checkout
(``python -m ops_dashboard``); the desktop app runs from a frozen PyInstaller
bundle, which has its own updater and no source tree to reload. So only the
first case can reload itself, and only the first case has a git to ask.

Two commits are compared:

* ``BOOT_GIT_SHA`` — the commit the running code came from, captured when
  this module is imported (the server imports it while it boots, so the
  answer is the commit of the *running* code, not of the disk at the moment
  somebody asks).
* the ``HEAD`` of the checkout on disk, read live with ``git rev-parse``.

When they differ there is new code on disk. The UI shows an "Actualizar
ahora" button, and pressing it restarts the process so the new code is the
one running (``POST /api/system/reload``).
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import TypedDict

# How long the answer of the reload travels before the process is replaced.
# The socket dies with the process, so a browser that never saw the 200
# would think the restart failed and would keep asking.
RESTART_DELAY = 0.3

# How long a git call may take. A hung git must not hang the UI.
GIT_TIMEOUT = 5

# How long the commit on disk is remembered before git is asked again.
HEAD_CACHE_SECONDS = 5.0


class _HeadCache(TypedDict):
    """The last commit read from disk, and when it was read.

    A typed dict (and not a plain one) so the two values keep their own
    type: the clock is a float and the commit is a string.
    """

    at: float
    sha: str


_HEAD_CACHE: _HeadCache = {"at": 0.0, "sha": ""}


def is_frozen() -> bool:
    """True inside a PyInstaller bundle (the packaged desktop app)."""
    return bool(getattr(sys, "frozen", False))


def repo_root() -> Path | None:
    """The checkout this package lives in, when there is one.

    A git worktree has a ``.git`` *file* (not a directory), so both count.
    Inside a frozen bundle there is no checkout at all.
    """
    if is_frozen():
        return None
    root = Path(__file__).resolve().parent.parent
    try:
        if (root / ".git").exists():
            return root
    except OSError:
        return None
    return None


def _git(*args: str, cwd: Path | None = None) -> str:
    """Run a git command in the checkout; "" when it fails."""
    root = cwd if cwd is not None else repo_root()
    if root is None:
        return ""
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    try:
        out = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True, text=True, timeout=GIT_TIMEOUT,
            env=env,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if out.returncode != 0:
        return ""
    return (out.stdout or "").strip()


def _capture_boot_sha() -> str:
    """The commit the process starts from.

    ``CONDUCTLOOP_BOOT_GIT_SHA`` wins when it is set: a wrapper that knows
    the commit (the desktop app knows the version it shipped) can say so
    without asking git.
    """
    env = (os.environ.get("CONDUCTLOOP_BOOT_GIT_SHA") or "").strip()
    if env:
        return env
    root = repo_root()
    if root is None:
        return ""
    return _git("rev-parse", "HEAD", cwd=root)


# The commit the running code came from. Captured at import time on purpose:
# it has to be the commit of the process, not the one on disk when somebody
# asks (otherwise the answer would always be "no update").
BOOT_GIT_SHA = _capture_boot_sha()


def boot_sha() -> str:
    """The commit the running code came from."""
    return BOOT_GIT_SHA


def head_sha() -> str:
    """The commit on disk right now ("" when there is no checkout).

    Cached for a few seconds: every open page asks every 30 seconds, and
    asking git means a subprocess. Five seconds of staleness costs nothing
    (a commit that lands right now is picked up on the next poll).
    """
    root = repo_root()
    if root is None:
        return ""
    now = time.monotonic()
    if now - _HEAD_CACHE["at"] < HEAD_CACHE_SECONDS:
        return _HEAD_CACHE["sha"]
    sha = _git("rev-parse", "HEAD", cwd=root)
    _HEAD_CACHE["at"] = now
    _HEAD_CACHE["sha"] = sha
    return sha


def can_reload() -> bool:
    """True when this process can restart itself into the new code."""
    if is_frozen():
        return False   # a bundle has no source tree; the app updates itself
    return repo_root() is not None


def update_status() -> dict:
    """What the UI needs: is there new code, and can this process pick it up?

    ``update_available`` says whether the code on disk is newer than the code
    running; ``can_reload`` says whether this build is able to restart
    itself. The button asks for both.
    """
    boot = boot_sha()
    head = head_sha()
    return dict(
        update_available=bool(boot and head and boot != head),
        boot_sha=boot,
        head_sha=head,
        can_reload=can_reload(),
    )


def restart_argv() -> list[str]:
    """The command that starts this server again, from scratch.

    ``python -m ops_dashboard`` cannot be restarted as
    ``python ops_dashboard/__main__.py``: that module uses relative imports,
    which only work inside the package. So the module form is kept and the
    original arguments are repeated.
    """
    main = sys.modules.get("__main__")
    package = getattr(main, "__package__", "") or ""
    if package == "ops_dashboard":
        return [sys.executable, "-m", "ops_dashboard", *sys.argv[1:]]
    return [sys.executable, *sys.argv]


def _exec_restart() -> None:
    """Replace this process with a fresh one. Does not return."""
    os.execv(sys.executable, restart_argv())


def _restart_after(delay: float) -> None:
    """Wait a moment, then become the new process."""
    time.sleep(delay)
    _exec_restart()


def schedule_restart(delay: float = RESTART_DELAY) -> None:
    """Restart the process in a daemon thread, ``delay`` seconds from now.

    The delay lets the answer reach the browser first. The thread is a
    daemon: if the restart fails, the server keeps serving.
    """
    threading.Thread(target=_restart_after, args=(delay,), daemon=True).start()
