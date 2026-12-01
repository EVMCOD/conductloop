"""The two routes behind the "Actualizar ahora" button.

* ``GET /api/system/update-status`` — is there a commit on disk that the
  running process did not boot from?
* ``POST /api/system/reload`` — restart the process into that commit.

Both are for the owner at the machine: the first one only says what is on
disk, the second one restarts the app under their feet. So both refuse
anything that is not loopback, and the POST goes through the same
origin/CSRF gate as every other write (see server.do_POST and
origin_guard): a page from another origin cannot restart the app.
"""
from __future__ import annotations

import json

from . import system_update
from .routing import router


def _send(handler, status: int, payload: dict) -> None:
    handler._send(status, json.dumps(payload).encode(), "application/json")


def _is_local(handler) -> bool:
    """True when the request comes from this machine (loopback)."""
    try:
        return bool(handler._is_local())
    except Exception:
        return False


def _csrf_ok(handler) -> bool:
    """The double-submit echo, when the browser has a session.

    Without a session (the desktop app: nobody logs in) there is no cookie
    to echo, and loopback is the trust boundary. With one, the token has to
    come back in the header, or a page from another origin could restart
    the app through the owner's own browser.
    """
    cookie = handler._get_cookie("ops_csrf", "")
    if not cookie:
        return True
    return handler.headers.get("X-CSRF-Token", "") == cookie


@router.get("/api/system/update-status")
def update_status(handler) -> None:
    """Is there new code on disk? (the owner at the machine only)"""
    if not _is_local(handler):
        _send(handler, 403, dict(ok=False, error="local only"))
        return
    _send(handler, 200, system_update.update_status())


@router.post("/api/system/reload")
def reload_process(handler) -> None:
    """Restart the process, so the code on disk is the code running."""
    if not _is_local(handler):
        _send(handler, 403, dict(ok=False, error="local only"))
        return
    if not _csrf_ok(handler):
        _send(handler, 403, dict(ok=False, error="csrf token missing or invalid"))
        return
    if not system_update.can_reload():
        _send(handler, 409, dict(ok=False, error="this build cannot reload itself"))
        return
    # The answer goes out first; the restart happens a moment later, in a
    # daemon thread, so the browser sees the 200 before the socket dies.
    _send(handler, 200, dict(ok=True, reloading=True))
    system_update.schedule_restart()
