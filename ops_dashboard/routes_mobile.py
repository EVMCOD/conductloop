"""The mobile companion of ConductLoop (task #292): the cockpit of the phone
and the one endpoint that fills it.

The phone that paired with this machine (the QR of /pair) gets a remote
control of its own: ``/mobile``, a page built for a thumb, and one endpoint
that answers with everything the page shows.

    GET  /mobile               the page (a shell: no data of its own)
    GET  /mobile.css           its stylesheet
    GET  /mobile.js            its script
    GET  /api/mobile/overview  the snapshot of the machine

**Who may read the snapshot.** The same callers as the rest of the API of the
app: this machine (loopback) and the devices that paired with it (the Bearer
token of a paired device, or the session cookie of a browser). It is *not*
local-only: a phone on the network is exactly the caller this endpoint is
for, and blocking it with ``local_only`` would leave the pairing with
nothing to pair *for*. A caller that is neither gets a clean **401** in JSON
(never a 500, never a page of text).

**Why it never fails.** The snapshot is four blocks (the sessions, the
TaskFlows, the health of the connectors, the captures of the inbox) and each
one is wrapped: a block that cannot be read says so (``ok: false``) and
carries nothing, and the other three still answer. A failure nobody
expected is a 200 with the blocks that are there, never a 500 of the server.

**No secret travels in it.** The snapshot is made of names, states, counters
and moments; the body goes through the redaction of the app before it is
sent, so a capture that quotes a key does not quote it twice.
"""
from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import redact
from .routes_learning import PAGE_CSP
from .routing import router

log = logging.getLogger(__name__)

WEB_DIR = Path(__file__).resolve().parent / "web"

# The shell of the companion: the page, its stylesheet and its script. They
# carry no data of the app - every number the page shows comes from
# /api/mobile/overview, which asks the caller for its token - so a phone
# that paired with this machine can load them without one. The data itself
# is never public: the overview asks for the caller (see _may_read).
MOBILE_SHELL_PATHS = ("/mobile", "/mobile.css", "/mobile.js")

# How many of each thing the snapshot carries: a phone pays for every byte.
MAX_SESSIONS = 12
MAX_RUNS = 5
MAX_TEMPLATES = 5
MAX_CAPTURES = 5
MAX_CONNECTORS = 20
# How much of a text (the content of a capture) travels in the snapshot.
MAX_TEXT = 240


# ── the answers ─────────────────────────────────────────────────────────────

def _send_json(handler, status: int, obj: dict) -> None:
    """A JSON answer, with the secrets of the app taken out of it.

    The redaction happens on the body itself (not on the fields): a text
    that quotes a key is quoted by the person, not by the app, and the
    phone must not carry it any further than the app does.
    """
    body = redact.redact_secrets(json.dumps(obj, ensure_ascii=False, default=str))
    handler._send(status, body.encode("utf-8"), "application/json; charset=utf-8")


def _may_read(handler) -> bool:
    """True when the caller may read the snapshot.

    This machine (loopback) may; a device that paired with this machine may
    (the Bearer token of the device or the session of the browser, the same
    check the server does for every other GET); a stranger may not.
    """
    try:
        if handler._is_local():
            return True
        return bool(handler._current_user())
    except Exception:  # noqa: BLE001 - a gate that cannot answer says no
        log.warning("the caller of the mobile overview could not be resolved",
                    exc_info=True)
        return False


def _caller_name(handler) -> str:
    """The name of the caller (the device that paired, or the owner)."""
    try:
        user = handler._current_user()
    except Exception:  # noqa: BLE001 - the name is a nicety, never a reason to fail
        user = None
    if not user:
        return ""
    return str(user.get("name") or "")


def _caller_is_local(handler) -> bool:
    """True when the caller is this machine (loopback)."""
    try:
        return bool(handler._is_local())
    except Exception:  # noqa: BLE001 - the answer is a nicety, never a reason to fail
        return False


# ── the blocks of the snapshot ──────────────────────────────────────────────

def _short(text: Any) -> str:
    """A text cut short: the snapshot is small on purpose."""
    value = str(text or "").strip()
    if len(value) <= MAX_TEXT:
        return value
    return value[:MAX_TEXT].rstrip() + "…"


def _sessions_block() -> dict:
    """The sessions that are alive: the ones a person can act on.

    Six fields each (``id``, ``name``, ``status``, ``model``, ``branch``,
    ``updated_at``): what the card of the phone shows, and nothing else.
    The key of a session is never here (a session stores the *name* of a
    key, not the key).
    """
    from .sessions import SessionStore
    rows = SessionStore().list_sessions(active_only=True)
    rows = sorted(rows, key=lambda r: int(r.get("updated_at") or 0), reverse=True)
    items = [{
        "id": row.get("id"),
        "name": str(row.get("name") or ""),
        "status": str(row.get("status") or ""),
        "model": str(row.get("model") or ""),
        "branch": str(row.get("branch") or ""),
        "updated_at": row.get("updated_at"),
    } for row in rows[:MAX_SESSIONS]]
    return {"items": items, "count": len(items)}


def _taskflows_block() -> dict:
    """The last runs of the TaskFlows and the playbooks to launch.

    The runs are the last five (the most recent first) and the templates
    are the first five of the library: the buttons of the phone.
    """
    from . import taskflows
    from .i18n import current_locale
    locale = current_locale()
    runs = [{
        "run_id": run.get("run_id"),
        "template_id": str(run.get("template_id") or ""),
        "status": str(run.get("status") or ""),
        "project_key": run.get("project_key"),
        "created_at": run.get("created_at"),
    } for run in taskflows.list_runs(MAX_RUNS)]
    templates = [{
        "id": template.id,
        "name": template.name(locale),
        "category": template.category,
    } for template in taskflows.list_taskflows(None)[:MAX_TEMPLATES]]
    return {"runs": runs, "templates": templates}


def _connectors_block() -> dict:
    """The health of the connectors: how many are well, how many lost their
    token and how many failed for another reason.

    It reads the local history of the syncs: it calls no provider, so it is
    cheap and it never fails because a provider is down.
    """
    from . import connector_health
    answer = connector_health.health(MAX_CONNECTORS)
    summary = answer.get("summary") or {}
    connectors = [{
        "slug": str(row.get("slug") or ""),
        "status": str(row.get("status") or ""),
        "synced_at": row.get("synced_at"),
    } for row in (answer.get("connectors") or [])]
    return {
        "healthy": int(summary.get("healthy") or 0),
        "auth_errors": int(summary.get("auth_errors") or 0),
        "errors": int(summary.get("errors") or 0),
        "total_tracked": int(summary.get("total_tracked") or 0),
        "connectors": connectors,
    }


def _captures_block() -> dict:
    """The last captures of the inbox: what the phone threw at the app."""
    from . import capture
    rows = capture.list_captures(only_open=True, limit=MAX_CAPTURES)
    items = [{
        "id": row.get("id"),
        "kind": str(row.get("kind") or ""),
        "created_at": row.get("created_at"),
        "content": _short(row.get("content")),
    } for row in rows]
    return {"items": items, "count": len(items)}


def _block(fn: Callable[[], dict], empty: dict) -> dict:
    """One block of the snapshot, wrapped so it never breaks the others.

    A block that cannot be read is a block that says so: the page paints
    what it has and the person sees why a card is empty. It is never a 500
    of the server.
    """
    try:
        data = fn()
    except Exception:  # noqa: BLE001 - the point of the wrapper is exactly this
        log.warning("the block %s of the mobile overview could not be read",
                    getattr(fn, "__name__", "?"), exc_info=True)
        return {"ok": False, "error": "unavailable", **empty}
    return {"ok": True, **data}


def build_overview(*, now: float | None = None, caller: str = "",
                   local: bool = True) -> dict:
    """The snapshot of the machine, for the phone.

    Four blocks, each one wrapped, and never a failure of the server: a
    block that cannot be read degrades and the others still answer.

    ``local`` says whether the caller is this machine: some things (a
    TaskFlow) only start here, and the page says so instead of offering a
    button that cannot work.
    """
    return {
        "ok": True,
        "generated_at": int(now if now is not None else time.time()),
        "caller": {"name": str(caller or ""), "local": bool(local)},
        "active_sessions": _block(_sessions_block, {"items": [], "count": 0}),
        "recent_taskflows": _block(_taskflows_block, {"runs": [], "templates": []}),
        "connector_health": _block(_connectors_block, {
            "healthy": 0, "auth_errors": 0, "errors": 0,
            "total_tracked": 0, "connectors": [],
        }),
        "recent_captures": _block(_captures_block, {"items": [], "count": 0}),
    }


# ── the routes ─────────────────────────────────────────────────────────────

@router.get("/api/mobile/overview")
def mobile_overview(handler) -> None:
    """GET /api/mobile/overview - the snapshot of the machine.

    This machine and the devices that paired with it may read it; anybody
    else gets a clean 401 in JSON. The answer is always a 200 with the
    blocks it could read: a failure nobody expected is not a 500 of the
    server (see _block).
    """
    if not _may_read(handler):
        _send_json(handler, 401, {
            "ok": False,
            "error": "unauthorized",
            "message": "this overview is for this machine and for the devices paired with it",
        })
        return
    _send_json(handler, 200, build_overview(caller=_caller_name(handler),
                                            local=_caller_is_local(handler)))


@router.get("/mobile")
def mobile_page(handler) -> None:
    """The page of the phone.

    It ships no inline code of its own (the styles are mobile.css and the
    script is mobile.js), so it is served with the strict policy of the
    app: ``style-src 'self'`` and ``script-src 'self'``, with nothing to
    allow.
    """
    page = WEB_DIR / "mobile.html"
    if not page.exists():
        handler._send(404, b"not found", "text/plain")
        return
    handler._send(200, page.read_bytes(), "text/html; charset=utf-8",
                  headers={"Content-Security-Policy": PAGE_CSP})


@router.get("/mobile.css")
def mobile_css(handler) -> None:
    """The styles of the page of the phone (a file of their own)."""
    path = WEB_DIR / "mobile.css"
    if not path.exists():
        handler._send(404, b"not found", "text/plain")
        return
    handler._send(200, path.read_bytes(), "text/css; charset=utf-8")


@router.get("/mobile.js")
def mobile_js(handler) -> None:
    """The script of the page of the phone (a file of its own)."""
    path = WEB_DIR / "mobile.js"
    if not path.exists():
        handler._send(404, b"not found", "text/plain")
        return
    handler._send(200, path.read_bytes(), "application/javascript; charset=utf-8")
