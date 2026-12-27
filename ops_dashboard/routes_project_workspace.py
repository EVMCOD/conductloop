"""The workspace of a project over the wire (task #272).

Two endpoints, and they are the two sides of the same thing:

* ``GET    /api/projects/<project_key>/workspace`` — the workspace of the
  project: its custom instructions, its memory notes and the moment they
  were last written. A project that was never configured answers with two
  empty texts (that is the truth: there is nothing written yet).
* ``PATCH  /api/projects/<project_key>/workspace`` — write one of the two
  texts (or both) and get the workspace back.

Every answer of these routes is JSON and every refusal is a status of its
own: a body that is not JSON, a body that is not an object, a field that is
not text, a text that is too long and a project key that is not a key are
all **400** (``bad_request``). Never a 500: a body that a person (or a
script) wrote wrong is a mistake of the caller, and the app says so in a
clean JSON answer.
"""
from __future__ import annotations

from typing import Any

from . import project_workspace
from .routes_learning import _body, _err, _send_json
from .routing import router


def _csrf_ok(handler) -> bool:
    """The double-submit echo, when the browser has a session.

    Without a session (the desktop app: nobody logs in) there is no cookie
    to echo, and loopback is the trust boundary. With one, the token has to
    come back in the header, or a page from another origin could write the
    instructions of the owner's projects.
    """
    try:
        cookie = handler._get_cookie("ops_csrf", "")
    except Exception:
        return True
    if not cookie:
        return True
    return handler.headers.get("X-CSRF-Token", "") == cookie


@router.get("/api/projects/<project_key>/workspace")
def project_workspace_get(handler: Any, project_key: str) -> None:
    """GET /api/projects/<project_key>/workspace — the workspace of a project.

    The answer carries the key of the project, its custom instructions, its
    memory notes and the moment they were last written. A project without a
    workspace answers with two empty texts and no date.
    """
    try:
        workspace = project_workspace.get_workspace(project_key)
    except project_workspace.WorkspaceError as e:
        _err(handler, e.status, e.code, e.message)
        return
    _send_json(handler, 200, dict(ok=True, **workspace))


@router.patch("/api/projects/<project_key>/workspace")
def project_workspace_patch(handler: Any, project_key: str) -> None:
    """PATCH /api/projects/<project_key>/workspace — write the workspace.

    Body: ``custom_instructions``, ``memory_notes`` or both. A field that is
    not there is left as it was; a field that is there and is not text (or
    is too long) is a 400.
    """
    if not _csrf_ok(handler):
        _err(handler, 403, "csrf_token_missing", "csrf token missing or invalid")
        return
    data = _body(handler)
    if data is None:
        return
    # Only the fields that are in the body are written: a body with just
    # the memory notes leaves the instructions as they were. A field that is
    # there and is not text is a 400 (the module says so).
    changes = {}
    for field in ("custom_instructions", "memory_notes"):
        if field in data:
            changes[field] = data[field]
    try:
        workspace = project_workspace.update_workspace(project_key, **changes)
    except project_workspace.WorkspaceError as e:
        _err(handler, e.status, e.code, e.message)
        return
    _send_json(handler, 200, dict(ok=True, **workspace))
