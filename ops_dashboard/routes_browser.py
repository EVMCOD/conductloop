"""In-app browser routes (browser design, PRs 4+).

PR 4 only serves the ``/browser`` page (tab strip + URL bar). The tabs
themselves are native child webviews driven by the desktop app's
``browser_*`` commands; nothing here talks to them.

None of the routes of this module answers with a 500 of the server (task
#288). A body that is not JSON, a body that is JSON but not an object, a
field of the wrong type, an address that is not http(s) and a failure
nobody expected are a 400, a 404 or a clean 503 with the reason — never
a traceback. A 500 in the browser is an empty window with no explanation,
and the browser is the surface of the app a person uses every day.
"""
from __future__ import annotations

import functools
import json
import logging
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .routing import router
from .server_http import MAX_CLIP_BODY

_WEB = Path(__file__).resolve().parent / "web"

log = logging.getLogger(__name__)


def _reply(handler: Any, status: int, obj: dict) -> None:
    """The answer of a route of the browser: JSON, always."""
    handler._send(status, json.dumps(obj, ensure_ascii=False).encode(),
                  "application/json; charset=utf-8")


def _read_body(handler: Any) -> tuple[dict | None, str]:
    """The body of the request as an object — or the reason it is not one.

    The guard of the request layer already read the body and refused the
    ones that are not objects, so this is the second line: a route that
    is called outside the server (the offline evals, a test) still gets
    an answer with a status and never a crash.

    * a body that is not there, or a length that is not a number of bytes:
      "bad_size" (a 400);
    * a body that is bigger than the limit of the route: "too_big" (a 413);
    * a body that is not JSON: "bad_json" (a 400);
    * a body that is JSON but not an object: "bad_payload" (a 400).
    """
    try:
        length = int(handler.headers.get("Content-Length", "0"))
    except (TypeError, ValueError):
        return None, "bad_size"
    if length <= 0:
        return None, "bad_size"
    if length > MAX_CLIP_BODY:
        return None, "too_big"
    try:
        raw = handler.rfile.read(length)
    except (OSError, ValueError):
        return None, "bad_size"
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None, "bad_json"
    if not isinstance(data, dict):
        return None, "bad_payload"
    return data, ""


def _http_url(value: object) -> str:
    """The address of a page of the web, or an empty string.

    Only http(s) is a page of the web: a "javascript:", a "file:" or a
    "ftp:" address is not something the app can read, and it is refused
    with a 400 instead of being handed to the code that reads pages.
    """
    if not isinstance(value, str):
        return ""
    address = value.strip()
    if not address:
        return ""
    try:
        parts = urlsplit(address)
    except ValueError:
        return ""
    if parts.scheme.lower() not in ("http", "https"):
        return ""
    if not parts.hostname:
        return ""
    return address


def _serve_web_file(handler: Any, name: str, content_type: str) -> None:
    """Send a file of the web directory — or a clean 404 when it is gone.

    A file that is renamed (or a build that leaves it out) must not answer
    with the traceback of the server: the page asks for it, and the only
    thing it can do with an error is show an empty window.
    """
    try:
        body = (_WEB / name).read_bytes()
    except OSError:
        handler._send(404, b"not found", "text/plain")
        return
    handler._send(200, body, content_type)


@router.get("/browser")
def browser_page(handler: Any) -> None:
    _serve_web_file(handler, "browser.html", "text/html; charset=utf-8")


@router.get("/browser.css")
def browser_css(handler: Any) -> None:
    """The stylesheet of the page.

    The server serves the scripts of the web directory by themselves, but
    a stylesheet is served by a route of its own (like the ones of the
    other pages). Without this route the page of the browser asks for a
    file that the server does not know: the window opens without a style.
    """
    _serve_web_file(handler, "browser.css", "text/css; charset=utf-8")


@router.post("/api/web/clip")
def web_clip(handler: Any) -> None:
    """Body: the object returned by the desktop app's browser_extract.

    Everything the route cannot use is refused with a 400 that says what
    is wrong: a body that is not JSON ("bad_json"), a body that is not an
    object ("bad_payload"), a body that is not there ("bad_size"), a
    body that does not fit ("bad_size", a 413) and a page that is not a
    page of the web ("bad_url"). A failure nobody expected is a clean
    503: the reason stays in the log of the server.
    """
    from . import web_clip as wc

    payload, error = _read_body(handler)
    if error == "too_big":
        _reply(handler, 413, {"ok": False, "error": "bad_size"})
        return
    if error:
        _reply(handler, 400, {"ok": False, "error": error})
        return
    if payload is None:
        # A body that is not an object is a 400 of the caller, never a 500:
        # the clip was never saved.
        _reply(handler, 400, {"ok": False, "error": "bad_payload"})
        return
    try:
        answer = wc.save_clip(payload)
    except wc.ClipError as e:
        _reply(handler, 400, {"ok": False, "error": e.code, "message": str(e)})
        return
    except Exception:
        # A failure nobody expected is not a 500 of the server.
        log.warning("the route %s failed", getattr(handler, "path", "?"), exc_info=True)
        _reply(handler, 503, {"ok": False, "error": "unavailable"})
        return
    _reply(handler, 200, answer)


@router.post("/api/brain/ask-page")
def brain_ask_page(handler: Any) -> None:
    """Body: {question, page: <browser_extract result>, provider?}. No tools,
    no memory, page wrapped as untrusted (see web_ask).

    The fields are checked before anything is asked of the brain: a
    question that is not a text ("question_required"), a page that is not
    an object ("bad_payload") and a page that is not a page of the web
    ("bad_url") are a 400 with the reason. A failure nobody expected is
    a clean 503, never a 500 of the server.
    """
    from . import brain, web_ask
    from .web_clip import ClipError

    data, error = _read_body(handler)
    if error == "too_big":
        _reply(handler, 413, {"ok": False, "error": "bad_size"})
        return
    if error:
        _reply(handler, 400, {"ok": False, "error": error})
        return
    if data is None:
        # An empty or malformed body is a 400 of the caller: the question is
        # not there, and the route answers with the reason, not a traceback.
        _reply(handler, 400, {"ok": False, "error": "bad_payload"})
        return
    question = data.get("question")
    if not isinstance(question, str) or not question.strip():
        _reply(handler, 400, {"ok": False, "error": "question_required"})
        return
    page = data.get("page")
    if not isinstance(page, dict):
        _reply(handler, 400, {"ok": False, "error": "bad_payload",
                              "message": "page must be an object"})
        return
    if not _http_url(page.get("url")):
        _reply(handler, 400, {"ok": False, "error": "bad_url",
                              "message": "only http(s) pages can be asked about"})
        return
    provider = data.get("provider") if isinstance(data.get("provider"), str) else None
    if provider is not None and len(provider) > 60:
        _reply(handler, 400, {"ok": False, "error": "unknown_provider"})
        return
    try:
        answer = web_ask.ask_page(question, page, provider_name=provider)
    except ClipError as e:
        _reply(handler, 400, {"ok": False, "error": e.code, "message": str(e)})
        return
    except brain.ProviderError as e:
        _reply(handler, e.status or 502, {"ok": False, "error": e.code, "message": e.message})
        return
    except (ValueError, UnicodeDecodeError):
        _reply(handler, 400, {"ok": False, "error": "bad_json"})
        return
    except Exception:
        # A failure nobody expected is not a 500 of the server: the reason
        # stays in the log of the server and the client gets a clean answer.
        log.warning("the route %s failed", getattr(handler, "path", "?"), exc_info=True)
        _reply(handler, 503, {"ok": False, "error": "unavailable"})
        return
    _reply(handler, 200, answer)


# ── Agent browser sessions (browser design PR 8) ─────────────────────────────
# Registered through the sessions API wrapper (same origin check, error
# mapping and secret redaction as /api/sessions/*). Browser sessions have no
# repo; tasks, start/stop/resume/close and events reuse /api/sessions/*.

from . import routes_sessions as _rs  # noqa: E402

# The failures the API of the sessions already knows how to answer: they
# keep their own status (400, 409, 503) and reach the wrapper of the
# sessions untouched.
_MAPPED_ERRORS = (
    _rs.ApiError,
    _rs.SessionValidationError,
    _rs.SessionLimitError,
    _rs.PathConflictError,
    _rs.ResumeBlocked,
    _rs.SupervisorError,
    _rs.platform_caps.PlatformUnsupported,
    _rs.providers.ProviderUnavailable,
    _rs.worktrees.WorktreeError,
)


def _never_500(fn):
    """A browser route that answers with a status and never with a 500.

    The API of the sessions answers with a 500 when a failure nobody
    expected happens. A 500 in the browser is an empty window with no
    explanation at all, so the routes of the browser catch the surprise
    themselves: the reason stays in the log of the server and the client
    gets a clean 503.
    """

    @functools.wraps(fn)
    def wrapper(handler: Any, **kwargs: Any) -> tuple[int, dict]:
        try:
            return fn(handler, **kwargs)
        except _MAPPED_ERRORS:
            raise
        except Exception:
            log.warning("the route %s failed", getattr(handler, "path", "?"), exc_info=True)
            return 503, {"ok": False, "error": "unavailable"}

    return wrapper


@_rs.route("POST", "/api/sessions/browser")
@_never_500
def create_browser_session(handler: Any) -> tuple[int, dict]:
    from .sessions import browser as sb
    from .sessions import providers as sp

    data = _rs._body(handler)
    # Like a code session: the chat's provider, model and key unless the
    # person picks others.
    provider = (_rs._str(data, "provider", required=False, max_len=40) or "").lower()
    if not provider:
        provider = sp.session_defaults()["provider"] or ""
    if not provider:
        raise _rs.ApiError(400, "validation_error",
                           "provider: no AI provider is set up yet; add a key in Credentials",
                           field="provider")
    if provider not in _rs.KNOWN_PROVIDERS:
        raise _rs.ApiError(400, "validation_error", "provider: unknown", field="provider")
    mode = _rs._str(data, "browser_mode", required=False, max_len=10) or "read"
    if mode not in ("read", "act"):
        raise _rs.ApiError(400, "validation_error", "browser_mode: 'read' or 'act'",
                           field="browser_mode")
    kwargs: dict[str, Any] = {}
    if data.get("max_iterations") is not None:
        kwargs["max_iterations"] = _rs._int(data["max_iterations"], "max_iterations")
    st = _rs._store()
    role = _rs._str(data, "role", required=False, max_len=60) or "browser"
    sid = sb.create_browser_session(
        st, name=_rs._str(data, "name", required=False, max_len=80) or "Browser agent",
        role=role, provider=provider,
        model=(_rs._str(data, "model", required=False, max_len=200)
               or sp.default_model(provider)),
        budget_cost_cents=_rs._int(data.get("budget_cost_cents"), "budget_cost_cents", minimum=1,
                                   default=sp.DEFAULT_BUDGET_CENTS),
        browser_mode=mode,
        key_ref=_rs._str(data, "key_ref", required=False, max_len=200),
        **kwargs)
    out: dict[str, Any] = {"ok": True}
    prompt = _rs._str(data, "prompt", required=False, max_len=20_000)
    if prompt:
        tid = st.enqueue_task(title=(_rs._str(data, "title", required=False, max_len=200)
                                     or prompt[:80]), prompt=prompt, assigned_session_id=sid)
        out["task"] = _rs._public_task(st.get_task(tid) or {})
    out["session"] = _rs._public_session(st.get_session(sid) or {})
    out["bridge_available"] = sb.BrowserBridge().available
    return 201, out


@_rs.route("POST", "/api/sessions/<sid>/browser-mode")
@_never_500
def set_browser_mode(handler: Any, sid: str) -> tuple[int, dict]:
    from .sessions import browser as sb

    s = _rs._session_or_404(sid)
    data = _rs._body(handler)
    mode = _rs._str(data, "browser_mode", max_len=10) or ""
    if mode not in ("read", "act"):
        raise _rs.ApiError(400, "validation_error", "browser_mode: 'read' or 'act'",
                           field="browser_mode")
    if not sb.set_browser_mode(_rs._store(), s["id"], mode):
        raise _rs.ApiError(409, "invalid_state", "not a browser session")
    return 200, {"ok": True, "session": _rs._public_session(_rs._store().get_session(s["id"]) or {})}


# PR 9: the agent bar's Approve / Reject for the agent's click/type. Only
# pending approvals of THAT session; the generic /api/approvals also lists
# them. An approval is single use and bound to the DOM it was asked on.

@_rs.route("GET", "/api/sessions/<sid>/browser-approvals")
@_never_500
def list_browser_approvals(handler: Any, sid: str) -> tuple[int, dict]:
    from .sessions import browser as sb

    s = _rs._session_or_404(sid)
    return 200, {"ok": True, "approvals": sb.pending_browser_approvals(_rs._store(), s["id"])}


@_rs.route("POST", "/api/sessions/<sid>/browser-approvals")
@_never_500
def decide_browser_approval(handler: Any, sid: str) -> tuple[int, dict]:
    from .sessions import browser as sb

    s = _rs._session_or_404(sid)
    data = _rs._body(handler)
    decision = _rs._str(data, "decision", max_len=10) or ""
    if decision not in ("approve", "reject"):
        raise _rs.ApiError(400, "validation_error", "decision: 'approve' or 'reject'",
                           field="decision")
    aid = _rs._int(data.get("id"), "id", minimum=1)
    if not sb.resolve_browser_approval(_rs._store(), aid, s["id"], decision):
        raise _rs.ApiError(409, "invalid_state", "no pending approval with that id for this session")
    return 200, {"ok": True, "decision": decision}
