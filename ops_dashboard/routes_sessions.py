"""Multi-agent sessions API (multi-agent PR 7). No UI here (PR 8).

Registered on the shared route registry (``routing.router``); importing this
module registers the routes (``routes_meta`` imports it, so server.py is
untouched).

Protection — the SAME gate every local write route uses today (server.py):
  * GET goes through ``do_GET`` → ``_get_allowed``: loopback is trusted;
    anything else needs a paired-device Bearer token or a session cookie.
  * POST goes through ``do_POST``'s gate (none of these paths is in
    ``_PUBLIC_POSTS``): loopback trusted; otherwise authentication AND the
    double-submit CSRF token (Bearer clients are exempt from CSRF).
  * Extra, only for these routes (defence in depth, because loopback trust +
    the server's permissive CORS would otherwise let any web page open in the
    user's browser drive this API): requests carrying a cross-site
    ``Origin`` / ``Sec-Fetch-Site`` are refused with 403 ``forbidden_origin``.

``POST /api/sessions/close-idle`` is stricter than the rest: it closes every
session that is waiting for a human, so it is for the owner at the machine
alone (loopback; 403 ``local_only`` otherwise) and a browser with a session
has to echo the CSRF token (403 ``csrf_token_missing`` otherwise).

``GET /api/sessions/<id>/diff`` is strict in the other direction: the diff of
a session is the work of the owner, read from the worktree on the disk of
this machine, so it is only read here (loopback; 403 ``local_only``
otherwise).

Responses never contain key values (sessions only store ``key_ref``) and every
JSON body is passed through ``limits.redact`` as a last line of defence.
Errors are stable JSON: ``{"ok": false, "error": <code>, "message": …}``;
``provider_unavailable`` uses the same shape as #15.
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import shutil
import subprocess
import threading
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

from . import loop_budget, platform_caps
from .routing import router
from .sessions import (
    checkpoints,
    commits,
    limits,
    livediff,
    objective,
    preview,
    price,
    providers,
    reconcile,
    spans,
    trace,
    worktrees,
)
from .sessions.limits import SessionLimitError, SessionValidationError
from .sessions.paths import PathConflictError
from .sessions.store import SessionStore, empty_handover
from .sessions.supervisor import ResumeBlocked, Supervisor, SupervisorError

log = logging.getLogger("conductloop.routes_sessions")

KNOWN_PROVIDERS = ("anthropic", "openai", "minimax", "gateway", "ollama", "mock")
KEYED_PROVIDERS = ("anthropic", "openai", "minimax", "gateway")   # take a key (key_ref optional)
MAX_BODY = 1024 * 1024

# SQLite keeps 64-bit integers: an id that does not fit is not a row that is
# missing, it is a number the database cannot even be asked about (the query
# of it overflows, and the answer was a 500 of the server).
_MAX_ID = 2 ** 63 - 1

# ── process-wide supervisor ─────────────────────────────────────────────────

_LOCK = threading.Lock()
_STATE: dict[str, Any] = {"sup": None, "factory": None, "tools_kwargs": None}


def configure(*, provider_factory: providers.ProviderFactory | None = None,
              tools_kwargs: dict | None = None) -> None:
    """Replace the supervisor (tests / embedding). Stops the current one."""
    with _LOCK:
        old = _STATE["sup"]
        _STATE.update(sup=None, factory=provider_factory, tools_kwargs=tools_kwargs)
    if old is not None:
        old.shutdown(timeout=10)


def supervisor() -> Supervisor:
    with _LOCK:
        if _STATE["sup"] is None:
            sup = Supervisor(SessionStore(),
                             provider_factory=_STATE["factory"] or providers.resolve_for_session,
                             tools_kwargs=_STATE["tools_kwargs"])
            sup.recover()  # sessions left live by a previous process → stalled
            _STATE["sup"] = sup
        return _STATE["sup"]


def _store() -> SessionStore:
    return supervisor().store


# ── plumbing ────────────────────────────────────────────────────────────────

class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, **extra: Any):
        super().__init__(message)
        self.status, self.code, self.message, self.extra = status, code, message, extra


def _send(handler, status: int, obj: Any) -> None:
    body = limits.redact(json.dumps(obj, default=str, ensure_ascii=False))
    handler._send(status, body.encode("utf-8"), "application/json")


class _Raw:
    """An answer that is not JSON: a file the browser downloads.

    The patch of a session (``GET /api/sessions/<id>/patch?raw=1``) is
    one: a ``text/x-diff`` with a ``Content-Disposition`` that says its
    name. The route returns it and the wrapper sends it as it is — the
    JSON of the other routes is never built around it.
    """

    def __init__(self, body: bytes, content_type: str,
                 headers: dict[str, str] | None = None):
        self.body = body
        self.content_type = content_type
        self.headers = headers or {}


def _send_raw(handler, status: int, raw: _Raw) -> None:
    """The raw answer of a route (a file, not a JSON body)."""
    try:
        handler._send(status, raw.body, raw.content_type, raw.headers)
    except TypeError:
        # A handler that does not take extra headers (the offline evals).
        handler._send(status, raw.body, raw.content_type)


def _error(handler, e: ApiError) -> None:
    _send(handler, e.status, {"ok": False, "error": e.code, "code": e.code,
                              "message": e.message, **e.extra})


def _origin_ok(handler) -> bool:
    if (handler.headers.get("Sec-Fetch-Site") or "").lower() == "cross-site":
        return False
    origin = handler.headers.get("Origin")
    if origin is None:
        return True
    if origin == "null":
        return False
    host = (handler.headers.get("Host") or "").lower()
    return bool(host) and urlparse(origin).netloc.lower() == host


def _is_local(handler) -> bool:
    """True when the request comes from this machine (loopback).

    The same test every other local-only write uses (``routes_system``):
    a header that says otherwise (``X-Forwarded-For`` / ``X-Relay``) makes the
    request remote, whatever the socket says.
    """
    try:
        return bool(handler._is_local())
    except Exception:
        return False


def _local_call(handler) -> bool:
    """True when the caller of a route is on this machine.

    The server answers ``handler._is_local()``. A caller that is not the
    server — the offline evals call the routes in this very process, on this
    very machine — has no such method, and it is local by definition: it
    reads the disk of this machine, like the owner does.
    """
    probe = getattr(handler, "_is_local", None)
    if probe is None:
        return True
    try:
        return bool(probe())
    except Exception:
        return False


def _csrf_ok(handler) -> bool:
    """The double-submit echo, when the browser has a session.

    Without a session (the desktop app: nobody logs in) there is no cookie to
    echo and loopback is the trust boundary. With one, the token has to come
    back in the header, or a page from another origin could close the
    sessions through the owner's own browser.
    """
    try:
        cookie = handler._get_cookie("ops_csrf", "")
    except Exception:
        return True
    if not cookie:
        return True
    return handler.headers.get("X-CSRF-Token", "") == cookie


class _NotANumber(ValueError):
    """The body carries ``NaN`` or ``Infinity``: a number that is not a number."""


def _reject_constant(name: str) -> Any:
    """A body that carries ``NaN`` or ``Infinity`` is not JSON.

    Python's parser takes them by default; a client that sends them means a
    number the database cannot hold (or a number that is not a number at
    all). The answer is a 400 of the route, never a 500 of the server.
    """
    raise _NotANumber(f"{name} is not a JSON number")


def _body(handler) -> dict:
    try:
        n = int(handler.headers.get("Content-Length") or 0)
    except (TypeError, ValueError):
        raise ApiError(400, "bad_request", "invalid Content-Length") from None
    if n < 0:
        raise ApiError(400, "bad_request", "invalid Content-Length")
    if n > MAX_BODY:
        raise ApiError(413, "payload_too_large", "request body too large")
    raw = handler.rfile.read(n) if n else b""
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw, parse_constant=_reject_constant)
    except _NotANumber:
        raise ApiError(400, "validation_error",
                       "the body carries a number that is not a number") from None
    except (ValueError, RecursionError):
        # Not JSON at all, or JSON too deep to be read: a body nobody meant.
        raise ApiError(400, "invalid_json", "body must be a JSON object") from None
    if not isinstance(data, dict):
        raise ApiError(400, "invalid_json", "body must be a JSON object")
    return data


def _qs(handler) -> dict[str, str]:
    """The query of the request.

    A caller that is not the server (the offline evals call the routes in
    this very process) has no path at all: the query of such a caller is
    empty, and the route uses its defaults.
    """
    path = getattr(handler, "path", "") or ""
    return {k: v[0] for k, v in parse_qs(urlparse(path).query).items()}


def _int(value: Any, field: str, *, minimum: int | None = None, maximum: int | None = None,
         default: int | None = None, from_query: bool = False) -> int:
    """The number of a request, as a whole number — or a clean 400.

    A body that carries something that is not a number (a word, a boolean,
    a list, ``NaN``, ``Infinity``, a number with cents left in it) is a body
    nobody meant: the answer is a 400 of the route, never a 500 of the
    server. The number that comes out of here always fits in the database
    (64 bits), because a number the database cannot hold is not a row.
    """
    if value is None or value == "":
        if default is not None:
            return default
        raise ApiError(400, "validation_error", f"{field}: required", field=field)
    if isinstance(value, bool):
        raise ApiError(400, "validation_error", f"{field}: must be an integer",
                       field=field)
    if isinstance(value, str):
        if not from_query:
            raise ApiError(400, "validation_error", f"{field}: must be an integer",
                           field=field)   # JSON bodies must carry real numbers
        try:
            out = int(value.strip())
        except (TypeError, ValueError):
            raise ApiError(400, "validation_error", f"{field}: must be an integer",
                           field=field) from None
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise ApiError(400, "validation_error", f"{field}: must be a finite number",
                           field=field)
        if value != int(value):
            raise ApiError(400, "validation_error", f"{field}: must be a whole number",
                           field=field)
        out = int(value)
    elif isinstance(value, int):
        out = value
    else:
        raise ApiError(400, "validation_error", f"{field}: must be an integer",
                       field=field)
    if maximum is None:
        maximum = _MAX_ID   # a number the database cannot hold is not one
    if (minimum is not None and out < minimum) or out > maximum:
        raise ApiError(400, "validation_error", f"{field}: out of range", field=field)
    return out


def _str(data: dict, field: str, *, required: bool = True, max_len: int = 500) -> str | None:
    v = data.get(field)
    if v is None or (isinstance(v, str) and not v.strip()):
        if required:
            raise ApiError(400, "validation_error", f"{field}: required", field=field)
        return None
    if not isinstance(v, str) or len(v) > max_len:
        raise ApiError(400, "validation_error", f"{field}: must be a string (max {max_len})",
                       field=field)
    return v.strip()


def _page(handler) -> tuple[int, int]:
    q = _qs(handler)
    return (_int(q.get("after_id"), "after_id", minimum=0, default=0, from_query=True),
            _int(q.get("limit"), "limit", minimum=1, maximum=500, default=100, from_query=True))


def _paged(items: list[dict], after_id: int) -> dict:
    return {"ok": True, "items": items,
            "next_after_id": items[-1]["id"] if items else after_id}


def route(method: str, path: str) -> Callable:
    def deco(fn: Callable) -> Callable:
        def wrapped(handler, **kw: str) -> None:
            try:
                if not _origin_ok(handler):
                    raise ApiError(403, "forbidden_origin", "cross-site requests are not allowed")
                status, obj = fn(handler, **kw)
                if isinstance(obj, _Raw):
                    _send_raw(handler, status, obj)
                else:
                    _send(handler, status, obj)
            except ApiError as e:
                _error(handler, e)
            except SessionValidationError as e:
                # SessionValidationError messages never echo the submitted value.
                _error(handler, ApiError(400, "validation_error", str(e), field=e.field))
            except SessionLimitError as e:
                _error(handler, ApiError(409, "limit_reached", str(e)))
            except PathConflictError as e:
                _error(handler, ApiError(409, "path_conflict", str(e), conflicts=e.conflicts))
            except platform_caps.PlatformUnsupported as e:
                _error(handler, ApiError(409, e.code, str(e), capability=e.capability))
            except ResumeBlocked as e:
                _error(handler, ApiError(409, e.code, str(e)))
            except SupervisorError as e:
                _error(handler, ApiError(409, "invalid_state", str(e)))
            except worktrees.WorktreeError as e:
                _error(handler, ApiError(400, "worktree_error", str(e)))
            except providers.ProviderUnavailable as e:
                _error(handler, ApiError(503, "provider_unavailable", str(e),
                                         provider=e.provider, model=None,
                                         retry_after=e.retry_after, reason=e.reason))
            except Exception as e:  # pragma: no cover - generic 500, no details leaked
                handler._send_500(e, "sessions api")
        router.add(method, path, wrapped)
        return wrapped
    return deco


def _id_of(raw: str, what: str) -> int:
    """The id of a row, or the 404 of a row that is not there.

    A path segment carries whatever the client sends: a name is not an id,
    and a number too big for the database cannot be a row (SQLite would
    answer the query of it with an overflow). Neither of them is a failure
    of the server.
    """
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise ApiError(404, "not_found", f"no such {what}") from None
    if abs(value) > _MAX_ID:
        raise ApiError(404, "not_found", f"no such {what}") from None
    return value


def _session_or_404(sid: str) -> dict:
    n = _id_of(sid, "session")
    s = _store().get_session(n)
    if s is None:
        raise ApiError(404, "not_found", "no such session")
    return s


def _task_or_404(tid: str) -> dict:
    n = _id_of(tid, "task")
    t = _store().get_task(n)
    if t is None:
        raise ApiError(404, "not_found", "no such task")
    return t


def _preflight_provider(s: dict) -> None:
    """Resolve the session's provider (explicit, no fallback) before starting or
    resuming, so a missing key / provider in cooldown fails fast as
    ``provider_unavailable`` (503) instead of inside the thread."""
    supervisor().provider_factory(s)


def _public_session(s: dict) -> dict:
    """The session of the wire.

    It never raises: a row that is not there (or a row of an old copy of the
    app, without every column) is a card with the numbers it has, not a 500
    of the server.
    """
    out = dict(s)
    sid = s.get("id")
    out["running"] = sid in supervisor().running() if sid is not None else False
    out["budget_eur"] = round(float(s.get("budget_cost_cents") or 0) / 100, 2)
    out["spent_eur_est"] = round(float(s.get("cost_cents_est") or 0) / 100, 4)
    # Which runner takes the turns of this session: the card shows the count
    # of steps of the built-in one, and only the steps of Claude Code (its
    # turns are not the iterations of the session).
    out["runner"] = _runner_of(s)
    for k in ("scope_globs",):
        try:
            out[k] = json.loads(out.get(k) or "[]")
        except ValueError:
            pass
    return out


def _runner_of(s: dict) -> str:
    """The runner that takes the turns of a session: ours or Claude Code."""
    try:
        from .sessions.agent_cli import should_use
        return "claude-code" if should_use(s) else "builtin"
    except Exception:  # noqa: BLE001 - the card must not break on a session row
        return "builtin"


def _public_task(t: dict) -> dict:
    out = dict(t)
    for k in ("paths_hint", "depends_on", "commits"):
        try:
            out[k] = json.loads(out.get(k) or "[]")
        except ValueError:
            pass
    # The task is waiting for the number it moves (task #158): the card of
    # the chat says so, and the person answers there.
    out["needs_metric"] = objective.MISSING_REASON in str(t.get("result_summary") or "")
    return out


def _handover_of(st: SessionStore, session_id: int) -> dict:
    """What a session left ready to be taken (task #183).

    It never raises: a session with nothing left has an empty handover, and
    a card that cannot be built is not a 500 of the server.
    """
    try:
        hand = st.session_handover(int(session_id))
    except Exception:
        log.warning("the handover of the session %s could not be read", session_id,
                    exc_info=True)
        return empty_handover()
    return hand or empty_handover()


def _handover_map(st: SessionStore, session_ids: list[int]) -> dict[int, dict]:
    """The handover of every session of a list (task #183)."""
    try:
        return st.handover_map(session_ids)
    except Exception:
        log.warning("the handovers of the sessions could not be read", exc_info=True)
        return {}


def _decode_payload(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        r = dict(r)
        if isinstance(r.get("payload"), str):
            try:
                r["payload"] = json.loads(r["payload"])
            except ValueError:
                pass
        out.append(r)
    return out


# ── repos ───────────────────────────────────────────────────────────────────

@route("GET", "/api/sessions/repos")
def list_repos(handler):
    return 200, {"ok": True, "items": _store().list_repos()}


@route("POST", "/api/sessions/repos")
def mark_repo(handler):
    data = _body(handler)
    path = _str(data, "path", max_len=4096) or ""
    p = os.path.realpath(os.path.expanduser(path))
    if not os.path.isdir(p):
        raise ApiError(400, "validation_error", "path: directory not found", field="path")
    try:
        top = str(worktrees.repo_toplevel(p))
    except (worktrees.WorktreeError, OSError):
        raise ApiError(400, "not_a_repo", "path is not a git repository", field="path") from None
    if os.path.realpath(top) != p:
        raise ApiError(400, "not_a_repo", f"path must be the repository root ({top})", field="path")
    rp = _store().mark_repo(top, project_key=_str(data, "project_key", required=False, max_len=100))
    return 201, {"ok": True, "repo_path": rp}


@route("POST", "/api/sessions/repos/unmark")
def unmark_repo(handler):
    data = _body(handler)
    path = _str(data, "path", max_len=4096) or ""
    st = _store()
    rp = os.path.normpath(os.path.abspath(os.path.expanduser(path)))
    known = {r["repo_path"] for r in st.list_repos()}
    if rp not in known:
        rp = os.path.realpath(rp)
        if rp not in known:
            raise ApiError(404, "not_found", "repo is not marked")
    if st.active_sessions_on_repo(rp):
        raise ApiError(409, "invalid_state", "close the repo's active sessions first")
    st.mark_repo(rp, enabled=False)
    return 200, {"ok": True, "repo_path": rp, "enabled": False}


# ── prices ──────────────────────────────────────────────────────────────────

@route("GET", "/api/sessions/defaults")
def session_defaults(handler):
    """GET /api/sessions/defaults — what a new session uses when the person
    does not say: the chat's provider and model, with the chat's key, and a
    budget. The form starts filled in with the provider and the model; its
    budget starts at 0 (no limit, token plan)."""
    return 200, {"ok": True, **providers.session_defaults()}


@route("GET", "/api/sessions/prices")
def list_prices(handler):
    return 200, {"ok": True, "items": _store().list_model_prices(), "currency": "EUR"}


@route("POST", "/api/sessions/prices")
def set_price(handler):
    data = _body(handler)
    provider = (_str(data, "provider", max_len=40) or "").lower()
    if provider not in KNOWN_PROVIDERS:
        raise ApiError(400, "validation_error", "provider: unknown", field="provider")
    model = _str(data, "model", max_len=200) or ""
    currency = _str(data, "currency", required=False, max_len=10) or "EUR"
    vals = {}
    for f in ("in_cents_per_mtok", "out_cents_per_mtok"):
        v = data.get(f)
        if not isinstance(v, (int, float)) or isinstance(v, bool) or v < 0 or v > 10_000_000:
            raise ApiError(400, "validation_error", f"{f}: must be a number >= 0", field=f)
        if isinstance(v, float) and not math.isfinite(v):
            # NaN is not a price (and it is not even JSON: it would break the
            # answer of the route on the way back).
            raise ApiError(400, "validation_error", f"{f}: must be a finite number >= 0",
                           field=f)
        vals[f] = float(v)
    _store().set_model_price(provider, model, currency=currency, **vals)
    return 200, {"ok": True, "price": _store().model_price(provider, model)}


# ── sessions ────────────────────────────────────────────────────────────────

@route("GET", "/api/sessions")
def list_sessions(handler):
    active = _qs(handler).get("active") in ("1", "true")
    st = _store()
    sessions = st.list_sessions(active_only=active)
    # The handover of every session that left work ready (task #183): one
    # query for the whole list, not one per session.
    hands = _handover_map(st, [s["id"] for s in sessions])
    items = []
    for s in sessions:
        pub = _public_session(s)
        pub["handover"] = hands.get(s["id"]) or empty_handover()
        items.append(pub)
    return 200, {"ok": True, "items": items, "max_running": supervisor().max_running}


@route("POST", "/api/sessions")
def create_session(handler):
    platform_caps.require_code_sessions()  # Windows: refuse before anything is created
    data = _body(handler)
    # Only the repository and the base branch have to be given: the rest is
    # what the chat already uses (provider, model, its key) and a budget.
    role = _str(data, "role", required=False, max_len=60) or "engineer"
    provider = (_str(data, "provider", required=False, max_len=40) or "").lower()
    if not provider:
        provider = providers.session_defaults()["provider"] or ""
    if not provider:
        raise ApiError(400, "validation_error",
                       "provider: no AI provider is set up yet; add a key in Credentials",
                       field="provider")
    if provider not in KNOWN_PROVIDERS:
        raise ApiError(400, "validation_error", "provider: unknown", field="provider")
    model = _str(data, "model", required=False, max_len=200) or providers.default_model(provider)
    repo = _str(data, "repo_path", max_len=4096) or ""
    base_ref = _str(data, "base_ref", max_len=200) or ""
    if base_ref.startswith("-"):
        raise ApiError(400, "validation_error", "base_ref: invalid", field="base_ref")
    # No key_ref: the session uses the key the chat uses (Credentials). A
    # key_ref only picks another saved key for this one session.
    key_ref = _str(data, "key_ref", required=False, max_len=200)
    budget = _int(data.get("budget_cost_cents"), "budget_cost_cents", minimum=0,
                  default=0)
    kwargs: dict[str, Any] = {}
    if data.get("max_iterations") is not None:
        kwargs["max_iterations"] = _int(data["max_iterations"], "max_iterations")
    scope = data.get("scope_globs") or []
    if not isinstance(scope, list) or not all(isinstance(x, str) for x in scope):
        raise ApiError(400, "validation_error", "scope_globs: list of strings", field="scope_globs")
    sid = open_code_session(name=_str(data, "name", required=False, max_len=80) or role,
                            role=role, provider=provider, model=model, repo_path=repo,
                            base_ref=base_ref, budget_cost_cents=budget, key_ref=key_ref,
                            scope_globs=scope, **kwargs)
    return 201, {"ok": True, "session": _public_session(_store().get_session(sid) or {})}


def open_code_session(*, name: str, role: str, provider: str, model: str, repo_path: str,
                      base_ref: str, budget_cost_cents: int, key_ref: str | None = None,
                      scope_globs: list[str] | None = None, **kwargs: Any) -> int:
    """Create a code session and its worktree; returns its id.

    The API and the chat (``code_delegate``) both open sessions through here,
    so a session started from a chat message is the same as one started from
    the form: same checks, same worktree, same branch.

    **The session carries the budget of the app** (task #179): the cap of
    the day is the cap of every session of the loop, and a session that
    comes with no budget of its own (0 means "no limit") carries what is
    left of that cap. The day cannot cost more than the person allowed.
    """
    st = _store()
    sid = st.create_session(name=name, role=role, provider=provider, model=model,
                            repo_path=repo_path, base_ref=base_ref,
                            budget_cost_cents=loop_budget.budget_for(budget_cost_cents),
                            key_ref=key_ref,
                            scope_globs=scope_globs or [], **kwargs)
    try:
        info = worktrees.create(st.get_session(sid)["repo_path"], base_ref,  # type: ignore[index]
                                session_id=sid, role=role)
    except (worktrees.WorktreeError, OSError) as e:
        st.set_session_status(sid, "failed", last_error=f"worktree: {e}"[:300])
        raise ApiError(400, "worktree_error", str(e), session_id=sid) from None
    st.set_session_worktree(sid, info.path, info.branch)
    st.record_event(sid, "session.created", {"provider": provider, "model": model,
                                             "branch": info.branch})
    return sid


def start_or_wait(session_id: int, *, stop_when_idle: bool = False) -> tuple[bool, str]:
    """Start a session of the loop, or make it wait for the cap of the day.

    The cap of the app is the cap of the day (task #179): a session that
    does not fit in what is left of it does not start. It **waits**: the
    reason is in its timeline, its task stays in the queue and the work in
    its worktree is kept. It is not a failure — the loop waits for the
    money of the next day.

    Returns ``(started, reason)``: the reason is empty when the session
    started.
    """
    st = _store()
    session = st.get_session(int(session_id)) or {}
    session = _cap_of_the_day(st, session)
    reason = loop_budget.reason_for(session)
    if reason:
        state = loop_budget.state()
        try:
            st.record_event(int(session_id), "budget.exhausted", {
                "reason": reason,
                "budget_cents": int(session.get("budget_cost_cents") or 0),
                "cap_cents": state["cap_cents"],
                "spent_cents": state["spent_cents"],
                "left_cents": state["left_cents"],
            })
            st.set_session_status(int(session_id), "paused", last_error=reason)
        except Exception:
            log.warning("the wait of the session %s could not be written", session_id,
                        exc_info=True)
        return False, reason
    supervisor().start(int(session_id), stop_when_idle=stop_when_idle)
    return True, ""


def _cap_of_the_day(st: SessionStore, session: dict) -> dict:
    """Give a session that carries no budget the cap of the day.

    A session opened before the person set the cap carries none (a budget of
    zero means "no limit"), and it would spend without a cap. It gets what
    is left of the cap of the day before it starts, so every session that
    runs spends inside the cap — the sessions of today and the ones of
    yesterday alike.

    The session is returned as it is now: the one that was given the cap, or
    the same one when it could not be given one (it already spent more than
    what is left of the day: it waits).
    """
    if int(session.get("budget_cost_cents") or 0) > 0:
        return session          # it already carries a budget of its own
    if loop_budget.cap_cents() <= 0:
        return session          # the person set no cap: nothing is capped
    left = int(loop_budget.left_cents())
    if left <= 0:
        return session          # the day is over: it waits, with the reason
    try:
        st.update_session_limits(int(session["id"]), budget_cost_cents=left)
    except Exception:
        log.warning("the cap of the day could not be given to the session %s",
                    session.get("id"), exc_info=True)
        return session
    return st.get_session(int(session["id"])) or session


@route("GET", "/api/sessions/inbox")
def inbox(handler):
    after, limit = _page(handler)
    return 200, _paged(_store().list_session_messages(None, after_id=after, limit=limit), after)


# tasks & claims are registered before /api/sessions/<sid> so the literal
# segments win the first-match dispatch.

@route("GET", "/api/sessions/tasks")
def list_tasks(handler):
    q = _qs(handler)
    after, limit = _page(handler)
    sid = _int(q["session_id"], "session_id", minimum=1, from_query=True) if q.get("session_id") else None
    status = q.get("status")
    if status is not None and status not in limits.TASK_STATUSES:
        raise ApiError(400, "validation_error", "status: unknown", field="status")
    items = _store().list_tasks(session_id=sid, status=status, after_id=after, limit=limit)
    # The price of every task (task #309): what it cost in cents and in
    # minutes. The session is read once for the whole list.
    prices = price.prices_of_session(_store(), sid) if sid else {}
    out = []
    for t in items:
        card = _public_task(t)
        card["price"] = prices.get(int(t.get("id") or 0), dict(price.EMPTY))
        out.append(card)
    return 200, _paged(out, after)


@route("GET", "/api/sessions/tasks/<tid>/price")
def task_price(handler, tid):
    """GET /api/sessions/tasks/<tid>/price — what a task cost (task #309).

    The cents it cost and the minutes it took, and the cents per minute:
    two tasks that cost the same money are not the same task when one of
    them took forty minutes.
    """
    t = _task_or_404(tid)
    answer = price.price_of_task(_store(), int(t["id"]),
                                  session_id=t.get("owner_session_id")
                                  or t.get("assigned_session_id"))
    return 200, {"ok": True, "task_id": int(t["id"]), "price": answer}


@route("POST", "/api/sessions/tasks")
def create_task(handler):
    data = _body(handler)
    sid = _int(data.get("session_id"), "session_id", minimum=1)
    s = _store().get_session(sid)
    if s is None or s["status"] not in limits.ACTIVE_SESSION_STATUSES:
        raise ApiError(400, "validation_error", "session_id: no such active session",
                       field="session_id")
    hints = data.get("paths_hint") or []
    deps = data.get("depends_on") or []
    if not isinstance(hints, list) or not all(isinstance(h, str) for h in hints):
        raise ApiError(400, "validation_error", "paths_hint: list of strings", field="paths_hint")
    if not isinstance(deps, list) or not all(isinstance(d, int) and not isinstance(d, bool)
                                             and abs(d) <= _MAX_ID for d in deps):
        raise ApiError(400, "validation_error", "depends_on: list of task ids", field="depends_on")
    tid = _store().enqueue_task(title=_str(data, "title", max_len=200) or "",
                                prompt=_str(data, "prompt", required=False, max_len=20_000) or "",
                                assigned_session_id=sid, paths_hint=hints, depends_on=deps,
                                priority=_int(data.get("priority"), "priority", minimum=-100,
                                              maximum=100, default=0),
                                metric=_str(data, "metric", required=False, max_len=500) or None)
    return 201, {"ok": True, "task": _public_task(_store().get_task(tid) or {})}


@route("POST", "/api/sessions/tasks/<tid>/metric")
def set_task_metric(handler, tid):
    """The number of the product the task moves (task #158).

    What the person answered when the session asked for it in its first turn.
    The number is written in the task itself, so the card of the chat shows
    it and the session reads it from there, and the session that asked starts
    again with that very task.
    """
    from . import code_delegate

    t = _task_or_404(tid)
    data = _body(handler)
    metric = _str(data, "metric", max_len=500)
    out = code_delegate.set_metric(t["id"], metric)
    if not out.get("ok"):
        raise ApiError(409 if out.get("error") == "invalid_state" else 400,
                       out.get("error") or "validation_error",
                       out.get("message") or "the number could not be set")
    return 200, {"ok": True, "task": _public_task(_store().get_task(t["id"]) or {}),
                 "metric": out.get("metric"), "resumed": bool(out.get("resumed"))}


@route("POST", "/api/sessions/tasks/<tid>/cancel")
def cancel_task(handler, tid):
    t = _task_or_404(tid)
    if t["status"] in ("done", "cancelled"):
        raise ApiError(409, "invalid_state", f"task is already {t['status']}")
    owner = t["owner_session_id"]
    sup = supervisor()
    stopped = True
    if owner and owner in sup.running():
        stopped = sup.stop(owner)    # the runner gives the task back cleanly
    # Cancelling is final even if the runner is still inside a slow provider
    # call: it re-checks the task before acting and cannot change its state.
    if not _store().cancel_task(t["id"]):
        raise ApiError(409, "invalid_state", "task could not be cancelled")
    return 200, {"ok": True, "runner_stopped": stopped,
                 "task": _public_task(_store().get_task(t["id"]) or {})}


@route("POST", "/api/sessions/tasks/<tid>/review")
def review_task(handler, tid):
    t = _task_or_404(tid)
    data = _body(handler)
    decision = data.get("decision")
    if decision not in ("accept", "reject"):
        raise ApiError(400, "validation_error", "decision: 'accept' or 'reject'", field="decision")
    if t["status"] != "needs_review":
        raise ApiError(409, "invalid_state", f"task is {t['status']}, not needs_review")
    _store().review_task(t["id"], accept=decision == "accept",
                         note=_str(data, "note", required=False, max_len=2000))
    if t["owner_session_id"]:
        _store().record_event(t["owner_session_id"], "task.reviewed",
                              {"decision": decision}, task_id=t["id"])
    # Accepting never merges: the branch/diff stay for the human to integrate.
    return 200, {"ok": True, "merged": False, "task": _public_task(_store().get_task(t["id"]) or {})}


@route("GET", "/api/sessions/claims")
def list_claims(handler):
    q = _qs(handler)
    sid = _int(q["session_id"], "session_id", minimum=1, from_query=True) if q.get("session_id") else None
    return 200, {"ok": True, "items": _store().active_claims(session_id=sid)}


@route("POST", "/api/sessions/claims/release")
def release_claims(handler):
    data = _body(handler)
    sid = _int(data.get("session_id"), "session_id", minimum=1)
    ids = data.get("claim_ids")
    if ids is not None and (not isinstance(ids, list) or not all(
            isinstance(i, int) and not isinstance(i, bool) and abs(i) <= _MAX_ID
            for i in ids)):
        raise ApiError(400, "validation_error", "claim_ids: list of ids", field="claim_ids")
    n = _store().release_paths(sid, claim_ids=ids)
    return 200, {"ok": True, "released": n}


def _cli_alive(sup: Any, session_id: int) -> bool:
    """Whether the CLI of that session is still running.

    The supervisor knows it (it holds the runner, which holds the process).
    A supervisor that does not know it is a supervisor without a CLI: it has
    no CLI that could be alive.
    """
    fn = getattr(sup, "cli_alive", None)
    if fn is None:
        return False
    try:
        return bool(fn(session_id))
    except Exception:
        return False


def _close_one(st: SessionStore, s: dict, *, event: dict | None = None) -> dict:
    """Close one session: stop it, give its task back, close it, prune its
    worktree. The answer says what happened to the worktree.

    Shared by the close of one session and the close of all the idle ones, so
    both leave the same things behind (and clean the same worktrees).
    """
    sup = supervisor()
    if _cli_alive(sup, s["id"]):
        # The CLI of this session is alive: it is working on its task. A
        # session must not close while its CLI is alive — the work it leaves
        # behind would be lost, and the verdict of the session would be said
        # before the agent finished (task #164). The person stops the session
        # first, and the close goes through.
        raise ApiError(409, "cli_alive",
                       "the CLI of this session is still running; stop the session first")
    if not sup.stop(s["id"]):
        raise ApiError(409, "invalid_state", "session did not stop in time; retry")
    t = st.in_flight_task(s["id"])
    if t is not None and t["status"] in ("claimed", "running"):
        st.set_task_status(t["id"], s["id"], "queued",
                           result_summary="returned to the queue: session closed")
    st.set_session_status(s["id"], "closed")
    st.record_event(s["id"], "session.closed", event or {"by": "user"})
    # Prune the worktree when it is clean and has no commits to review.
    # Without this, every session left a full clone and a cl/<role>/<id>
    # branch behind, forever (worktrees.prune had no caller at all).
    worktree_kept = s["worktree_path"]
    pruned = None
    if s.get("worktree_path") and s.get("repo_path"):
        try:
            # The module is already imported at the top of this file: a
            # relative import of "..sessions" from here is beyond the top
            # level package, and it raised ImportError — swallowed by the
            # except below, so the worktree was never pruned.
            res = worktrees.prune(s["repo_path"], s["worktree_path"],
                                   s.get("base_ref") or "HEAD")
            pruned = res.reason
            if res.removed:
                worktree_kept = None
        except Exception as e:
            pruned = f"kept: {e}"
    # The transcripts of Claude Code of the session go with it: the session is
    # closed and its task is back in the queue, so nothing can be continued
    # with them (task #161).
    claude_home_kept = None
    try:
        # A relative import of "..sessions" from here is beyond the top level
        # package, and it raised ImportError (the same bug the worktree
        # pruning above had).
        from .sessions import agent_cli
        home = agent_cli.claude_home_path(s["id"])
        if home.is_dir():
            shutil.rmtree(home, ignore_errors=True)
        claude_home_kept = str(home) if home.is_dir() else None
    except Exception:
        claude_home_kept = None
    return {"worktree_kept": worktree_kept, "worktree_prune": pruned,
            "claude_home_kept": claude_home_kept}


# The sessions that are waiting for a human: they hold nothing and work on
# nothing, so they can be closed all at once.
IDLE_CLOSABLE_STATUSES = ("idle", "stalled", "waiting_human")


@route("POST", "/api/sessions/close-idle")
def close_idle_sessions(handler):
    """POST /api/sessions/close-idle — close every session that is waiting
    for a human and has nothing running.

    One click instead of one click per session: the sessions that are
    ``idle``, ``stalled`` or ``waiting_human`` and have no task ``claimed``
    or ``running`` are closed, exactly as if each one had been closed by
    hand (the same events, the same worktree pruning). The ones that are
    working are left alone: a session with a task in flight is not idle.

    Only the owner at this machine may do it (loopback), and a browser with
    a session has to echo the CSRF token: closing sessions is a write.
    """
    if not _is_local(handler):
        raise ApiError(403, "local_only", "only the owner at this machine can close sessions")
    if not _csrf_ok(handler):
        raise ApiError(403, "csrf_token_missing", "csrf token missing or invalid")
    st = _store()
    working = st.sessions_with_working_tasks()
    closed = 0
    for s in st.list_sessions():
        if s["status"] not in IDLE_CLOSABLE_STATUSES:
            continue
        if int(s["id"]) in working:
            continue        # it has a task in flight: it is not idle
        try:
            _close_one(st, s, event={"by": "user", "bulk": "close_idle"})
        except ApiError:
            continue        # it did not stop in time: it stays as it was
        closed += 1
    return 200, {"ok": True, "closed": closed}


@route("POST", "/api/sessions/reconcile")
def reconcile_queue(handler):
    """POST /api/sessions/reconcile — the truth of the queue (task #305).

    The tasks that wait for a review are compared with the repository: the
    work that is already in the base is closed as done (a hand integrated it,
    not the loop), the work that is still ahead waits for a person, and the
    work that is gone is blocked and learned from.

    It changes the state of the loop, so it is for the owner at the machine
    alone (loopback; 403 ``local_only`` otherwise), and a browser with a
    session has to echo the CSRF token. The body may carry ``dry_run``: the
    same question, answered and written nowhere.
    """
    if not _is_local(handler):
        raise ApiError(403, "local_only",
                       "only the owner at this machine can reconcile the queue")
    if not _csrf_ok(handler):
        raise ApiError(403, "csrf_token_missing", "csrf token missing or invalid")
    data = _body(handler)
    dry = data.get("dry_run")
    if dry is not None and not isinstance(dry, bool):
        raise ApiError(400, "validation_error", "dry_run: must be a boolean",
                       field="dry_run")
    report = reconcile.reconcile(_store(), dry_run=bool(dry))
    return 200, {"ok": bool(report.get("ok")), "summary": reconcile.summary_line(report),
                 **report}


@route("POST", "/api/sessions/preview")
def preview_task(handler):
    """POST /api/sessions/preview — what a task would touch and cost (task #307).

    The preview of a task before it is queued: the files it names (do they
    exist, does another session hold them, does the policy forbid them),
    the cap of the day and what is left of it, and the gates the session
    would have to pass.

    It reads the disk of the machine (the files of the repository), so it is
    for the owner at the machine alone (loopback; 403 ``local_only``
    otherwise). It changes nothing.
    """
    if not _is_local(handler):
        raise ApiError(403, "local_only",
                       "only the owner at this machine can preview a task")
    data = _body(handler)
    title = _str(data, "title", required=False, max_len=200) or ""
    prompt = _str(data, "prompt", required=False, max_len=20_000) or ""
    wanted = data.get("paths")
    if wanted is None:
        wanted = []
    if not isinstance(wanted, list) or not all(isinstance(p, str) for p in wanted):
        raise ApiError(400, "validation_error", "paths: list of strings", field="paths")
    session = None
    sid = data.get("session_id")
    if sid not in (None, ""):
        session = _session_or_404(str(sid))
    repo = str((session or {}).get("repo_path") or "") or \
        (_str(data, "repo_path", required=False, max_len=500) or "")
    answer = preview.preview(_store(), title=title, prompt=prompt,
                             path_list=[p for p in wanted if p.strip()][:50],
                             repo_path=repo or None, session=session)
    return 200, {"ok": True, "preview": answer}


@route("GET", "/api/sessions/<sid>/spans")
def session_spans(handler, sid):
    """GET /api/sessions/<sid>/spans — the trace of the session (task #306).

    What it did, how long it took and what it cost: the spans of the
    timeline (a turn of the model, a tool) with the time between them, the
    totals of the session and the spans that took the most time.

    The times are derived: an event does not know how long it lasted, so
    the time of a span is the time until the next thing happened. The answer
    says so.
    """
    s = _session_or_404(sid)
    trace = spans.of_session(_store(), int(s["id"]))
    return 200, {"ok": True, "trace": trace}


@route("GET", "/api/sessions/<sid>")
def session_detail(handler, sid):
    s = _session_or_404(sid)
    st = _store()
    wt: dict[str, Any] | None = None
    if s["worktree_path"] and s["status"] not in ("closed", "failed"):
        try:
            info = worktrees.inspect(s["repo_path"], s["worktree_path"], s["base_ref"])
            wt = {"path": info.path, "branch": info.branch, "dirty": info.dirty,
                  "changed": info.changed, "ahead": info.ahead,
                  "files_vs_base": info.files_vs_base}
        except (worktrees.WorktreeError, OSError) as e:
            wt = {"error": str(e)}
    task = st.in_flight_task(s["id"])
    return 200, {"ok": True, "session": _public_session(s),
                 "task": _public_task(task) if task else None,
                 "handover": _handover_of(st, s["id"]),
                 "claims": st.active_claims(session_id=s["id"]), "worktree": wt}


@route("POST", "/api/sessions/<sid>/start")
def start_session(handler, sid):
    """POST /api/sessions/<sid>/start — start a session, or make it wait.

    The cap of the app is the cap of the day (task #179): a session that
    does not fit in what is left of it does not start. It waits, and the
    answer says so (``started`` is false and ``reason`` says why): the work
    is kept, and the session starts when there is money again.
    """
    s = _session_or_404(sid)
    _preflight_provider(s)
    started, reason = start_or_wait(s["id"])
    out: dict[str, Any] = {"ok": True, "started": started,
                            "session": _public_session(_store().get_session(s["id"]) or {})}
    if not started:
        out["reason"] = reason
    return 200, out


@route("POST", "/api/sessions/<sid>/stop")
def stop_session(handler, sid):
    s = _session_or_404(sid)
    stopped = supervisor().stop(s["id"])
    return 200, {"ok": True, "stopped": stopped,
                 "session": _public_session(_store().get_session(s["id"]) or {})}


@route("POST", "/api/sessions/<sid>/close")
def close_session(handler, sid):
    s = _session_or_404(sid)
    if s["status"] in ("closed", "failed"):
        raise ApiError(409, "invalid_state", f"session is already {s['status']}")
    st = _store()
    out = _close_one(st, s)
    return 200, {"ok": True, "session": _public_session(st.get_session(s["id"]) or {}), **out}


@route("POST", "/api/sessions/<sid>/resume")
def resume_session(handler, sid):
    s = _session_or_404(sid)
    data = _body(handler)
    budget = data.get("budget_cost_cents")
    iters = data.get("max_iterations")
    if budget is not None or iters is not None:
        _store().update_session_limits(
            s["id"],
            budget_cost_cents=_int(budget, "budget_cost_cents", minimum=0) if budget is not None else None,
            max_iterations=_int(iters, "max_iterations", minimum=1) if iters is not None else None)
    confirm = data.get("confirm_stalled") is True
    _preflight_provider(s)
    supervisor().resume(s["id"], confirm_stalled=confirm)
    return 200, {"ok": True, "session": _public_session(_store().get_session(s["id"]) or {})}


@route("POST", "/api/sessions/<sid>/handover/resume")
def resume_with_context(handler, sid):
    """POST /api/sessions/<sid>/handover/resume — the 1-click of the card.

    The task that carries the work goes back to the queue and the session
    starts again. The runner reads the handover — the files it wrote, the
    commits it left and its summary — as the context of the new run: the
    work is continued, not done again from zero (task #180, task #183).

    The task goes back to the queue before the session is resumed, so a
    session that cannot start yet (its cap of turns is spent, its budget is
    gone) leaves the work waiting instead of losing it.
    """
    s = _session_or_404(sid)
    data = _body(handler)
    st = _store()
    hand = _handover_of(st, s["id"])
    task_id = hand.get("task_id")
    if data.get("task_id") is not None:
        task_id = _int(data["task_id"], "task_id", minimum=1)
    if not task_id:
        raise ApiError(409, "invalid_state", "this session left no work to resume")
    task = st.get_task(int(task_id))
    if task is None:
        raise ApiError(404, "not_found", "no such task")
    if int(task.get("assigned_session_id") or 0) != int(s["id"]) \
            and int(task.get("owner_session_id") or 0) != int(s["id"]):
        raise ApiError(404, "not_found", "no such task")
    if not st.requeue_task(int(task_id)):
        raise ApiError(409, "invalid_state",
                       f"task {task_id} is not waiting for a person")
    try:
        st.record_event(s["id"], "handover.resumed",
                        {"task_id": int(task_id), "kind": hand.get("kind") or ""},
                        task_id=int(task_id))
    except Exception:
        log.warning("the handover of the session %s could not be written", s["id"],
                    exc_info=True)
    status = str(s.get("status") or "")
    if status in ("paused", "waiting_human", "stalled"):
        supervisor().resume(s["id"], confirm_stalled=(status == "stalled"
                                                       and data.get("confirm_stalled") is True))
    elif status in ("created", "idle"):
        supervisor().start(s["id"])
    else:
        raise ApiError(409, "invalid_state", f"session is {status}")
    return 200, {"ok": True, "task_id": int(task_id),
                 "session": _public_session(st.get_session(s["id"]) or {}),
                 "handover": _handover_of(st, s["id"])}


@route("GET", "/api/sessions/<sid>/events")
def session_events(handler, sid):
    s = _session_or_404(sid)
    after, limit = _page(handler)
    items = _decode_payload(_store().list_events(s["id"], after_id=after, limit=limit))
    return 200, _paged(items, after)


@route("GET", "/api/sessions/<sid>/messages")
def session_messages(handler, sid):
    s = _session_or_404(sid)
    after, limit = _page(handler)
    return 200, _paged(_store().list_session_messages(s["id"], after_id=after, limit=limit), after)


@route("POST", "/api/sessions/<sid>/messages")
def post_message(handler, sid):
    s = _session_or_404(sid)
    if s["status"] not in limits.ACTIVE_SESSION_STATUSES:
        raise ApiError(409, "invalid_state", f"session is {s['status']}")
    body = _str(_body(handler), "body", max_len=4000) or ""
    mid = _store().post_message(kind="info", body=body, from_session=None, to_session=s["id"])
    return 201, {"ok": True, "id": mid}


# ── steering: the course correction of the owner, in the middle of the run ──

# How long a steering note may be: it is a course correction, not a novel.
MAX_STEER_CHARS = 2000


@route("POST", "/api/sessions/<sid>/steer")
def steer_session(handler, sid):
    """Correct the course of a session that is working (task #269).

    The note is queued as a high-priority message of the session: the runner
    reads the inbox of the session at the beginning of every iteration, so a
    running session takes it on its next turn, and a session that is waiting
    for the person takes it when it goes on again. The session is never
    stopped and never restarted: the point is to change its course, not to
    begin it again.

    Every answer is a clean JSON one: a body that is not JSON, a note that is
    not a string, a session that does not exist and a session that is over
    are 400 / 404 / 409, never a 500 of the server.
    """
    s = _session_or_404(sid)
    if s["status"] not in limits.ACTIVE_SESSION_STATUSES:
        raise ApiError(409, "invalid_state", f"session is {s['status']}")
    data = _body(handler)
    message = _str(data, "message", max_len=MAX_STEER_CHARS) or ""
    if not message:
        raise ApiError(400, "validation_error", "message: required", field="message")
    st = _store()
    mid = st.post_message(kind="steer", body=message, from_session=None, to_session=s["id"])
    # The timeline of the session says it too: the correction is part of the
    # story of the run, and it can be read without opening the messages.
    st.record_event(s["id"], "steer", {"message_id": mid, "message": message})
    running = s["id"] in supervisor().running()
    return 200, {"ok": True, "id": mid, "session_id": s["id"], "kind": "steer",
                 "status": "queued", "delivered": False, "running": running}


@route("GET", "/api/sessions/<sid>/steerings")
def session_steerings(handler, sid):
    """The corrections the owner sent to a session, and whether they were
    taken: a note is delivered when the runner reads the inbox of the session
    (its ``read_at`` is set), which happens at the beginning of its next
    turn."""
    s = _session_or_404(sid)
    rows = _store().list_session_messages(s["id"], after_id=0, limit=500)
    items = [{"id": m["id"], "message": m["body"], "created_at": m["created_at"],
              "delivered": bool(m.get("read_at")), "read_at": m.get("read_at")}
             for m in rows if m.get("kind") == "steer"]
    return 200, {"ok": True, "items": items, "pending": sum(1 for i in items if not i["delivered"])}


@route("GET", "/api/sessions/<sid>/diff")
def session_diff(handler, sid):
    """The live diff of a session (task #281): the files it changed and the
    lines it added and removed, read from its own worktree.

    The answer is always a clean JSON one:

    * a session that is not there (or an id that is not a number) is a 404
      ``not_found``;
    * a ``max_bytes`` that is not a positive whole number is a 400
      ``validation_error`` (a size outside the limits is brought back
      inside them);
    * a session without a worktree, or with a worktree that was deleted
      behind the back of the app, is a 200 with ``has_worktree: false``, no
      files and an empty diff — not a failure;
    * a git that fails, a repository that is gone, a timeout: the answer is
      an empty diff, never a 500 of the server.

    The diff is read on this machine only: it is the work of the owner, on
    the disk of this machine. From another machine the answer is a 403
    ``local_only``.
    """
    if not _local_call(handler):
        raise ApiError(403, "local_only",
                       "the diff of a session is only read on this machine")
    try:
        max_bytes = livediff.parse_max_bytes(_qs(handler).get("max_bytes"))
    except livediff.MaxBytesError as e:
        raise ApiError(400, "validation_error", str(e), field="max_bytes") from None
    s = _session_or_404(sid)
    return 200, livediff.live_diff(s, max_bytes=max_bytes)


# ── the patch and the checkpoints of a session (task #298) ───────────────────

@route("GET", "/api/sessions/<sid>/patch")
def session_patch(handler, sid):
    """GET /api/sessions/<id>/patch — the work of the session as a .patch.

    The patch is a standard unified diff (``git apply`` reads it): the
    tracked files of the worktree of the session against the base of the
    session (``HEAD`` when the base is gone), and the untracked files as
    the additions they are. The secrets it may carry are redacted before
    it leaves the app, and it is cut at its limit — the answer says so
    with ``truncated``.

    With ``?raw=1`` the answer is the file itself: ``text/x-diff`` with a
    ``Content-Disposition`` that says its name, so the browser (or a
    ``curl``) saves it as ``cl-session-<id>.patch``.

    A session without a worktree, or with a worktree that is gone, is a
    200 with an empty patch — not a failure. The patch is read on this
    machine only: from another machine the answer is a 403
    ``local_only``.
    """
    if not _local_call(handler):
        raise ApiError(403, "local_only",
                       "the patch of a session is only read on this machine")
    s = _session_or_404(sid)
    out = checkpoints.build_session_patch(s)
    if (_qs(handler).get("raw") or "").strip() == "1":
        name = str(out.get("filename") or "session.patch")
        headers = {"Content-Disposition": f'attachment; filename="{name}"'}
        return 200, _Raw(str(out.get("patch") or "").encode("utf-8"),
                         "text/x-diff; charset=utf-8", headers)
    return 200, {"ok": True,
                 "filename": out.get("filename"),
                 "patch": out.get("patch"),
                 "truncated": out.get("truncated"),
                 "base_ref": out.get("base_ref"),
                 "branch": out.get("branch")}


@route("GET", "/api/sessions/<sid>/checkpoints")
def session_checkpoints(handler, sid):
    """GET /api/sessions/<id>/checkpoints — the checkpoints of a session.

    The newest first, with their metadata only: the patch of a checkpoint
    is big, and the list of the page does not need it.

    The checkpoints are read on this machine only: from another machine
    the answer is a 403 ``local_only``.
    """
    if not _local_call(handler):
        raise ApiError(403, "local_only",
                       "the checkpoints of a session are only read on this machine")
    s = _session_or_404(sid)
    return 200, {"ok": True, "items": checkpoints.list_checkpoints(s["id"])}


@route("POST", "/api/sessions/<sid>/checkpoints")
def create_session_checkpoint(handler, sid):
    """POST /api/sessions/<id>/checkpoints — save a checkpoint of the session.

    The body is ``{"label": "…"}``: the name the owner gives the
    checkpoint. The answer is the checkpoint itself (201).

    A session without a worktree is a 404 (``no_worktree``), a closed
    session a 409 (``session_closed``): nothing is saved in either case.
    """
    if not _local_call(handler):
        raise ApiError(403, "local_only",
                       "the checkpoints of a session are only written on this machine")
    s = _session_or_404(sid)
    data = _body(handler)
    label = _str(data, "label", required=False, max_len=120) or ""
    try:
        cp = checkpoints.create_checkpoint(s, label=label)
    except checkpoints.CheckpointError as e:
        raise ApiError(e.status, e.code, str(e)) from None
    return 201, {"ok": True, "checkpoint": cp}


@route("POST", "/api/sessions/<sid>/checkpoints/<cid>/restore")
def restore_session_checkpoint(handler, sid, cid):
    """POST /api/sessions/<id>/checkpoints/<checkpoint_id>/restore — rewind.

    The worktree of the session goes back to the state of the checkpoint.
    A checkpoint of the current state is taken first ("Auto-backup before
    restore"), so the work is never lost.

    The answer is a 409 when the session is working (``session_running``)
    or when the ``HEAD`` of its worktree moved to another commit since
    the checkpoint was taken (``head_changed``), and a 404 when the
    checkpoint is not one of this session.
    """
    if not _local_call(handler):
        raise ApiError(403, "local_only",
                       "the checkpoints of a session are only written on this machine")
    s = _session_or_404(sid)
    n = _id_of(cid, "checkpoint")
    running = s["id"] in supervisor().running()
    try:
        out = checkpoints.restore_checkpoint(s, n, is_running=running)
    except checkpoints.CheckpointError as e:
        raise ApiError(e.status, e.code, str(e)) from None
    return 200, {"ok": True,
                 "restored": out.get("restored"),
                 "backup_checkpoint": out.get("backup_checkpoint")}


# ── publish: the one step the person takes (chat → code session) ────────────

_GITHUB_REMOTE = re.compile(r"^(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
                            r"([\w.-]+)/([\w.-]+?)(?:\.git)?/?$")


def compare_url(remote_url: str, base_ref: str, branch: str, *,
                title: str | None = None, body: str | None = None) -> str | None:
    """The GitHub page that opens a pull request from ``branch`` into
    ``base_ref``; None for a remote that is not on GitHub.

    The title and the body of the pull request, when they are given, travel
    in the query string: GitHub pre-fills the form with them, so the owner
    only has to click (task #162).
    """
    m = _GITHUB_REMOTE.match((remote_url or "").strip())
    if not m:
        return None
    url = f"https://github.com/{m.group(1)}/{m.group(2)}/compare/{base_ref}...{branch}?expand=1"
    params = {k: v for k, v in (("title", title), ("body", body)) if v}
    if params:
        url += "&" + urlencode(params)
    return url


def _worked_task(sid: int) -> dict | None:
    """The task the session worked on: the one in flight, or the last one it
    finished. None when the session never had a task."""
    st = _store()
    task = st.in_flight_task(sid)
    if task is not None:
        return task
    tasks = [t for t in st.list_tasks(session_id=sid, limit=500)
             if t.get("owner_session_id") == sid]
    return tasks[-1] if tasks else None


def _pull_request_text(sid: int) -> dict[str, str]:
    """The title and the body of the pull request of the session's task.

    They carry the number of the task, so GitHub pre-fills them and the
    owner only has to click (task #162). A session with no task has no
    title and no body: nothing is invented.
    """
    task = _worked_task(sid)
    if task is None:
        return {}
    return {"title": trace.pull_title(task), "body": trace.pull_body(task)}


def _carry_trace(s: dict, task: dict | None) -> None:
    """Leave the trace of the task on the branch of the session, when it is
    not there yet (task #162).

    The session writes the trace when it commits its work; a branch whose
    work was committed by hand does not have it, and the local repository
    would keep no trace of what the task was for.
    """
    if task is None:
        return
    wt_path = s.get("worktree_path") or ""
    repo = s.get("repo_path") or ""
    if not wt_path or not repo or not os.path.isdir(wt_path):
        return
    written: str | None = None
    try:
        # A branch with no work has no deliverable to carry the trace.
        info = worktrees.inspect(repo, wt_path, s.get("base_ref") or "")
        if not info.ahead:
            return
        if trace.carries(repo, s.get("branch") or "", task.get("id")):
            return
        written = trace.write(wt_path, task)
        if not written:
            return
        worktrees.commit_paths(wt_path, [written],
                               commits.commit_message(task.get("id"), task.get("title")))
    except (worktrees.WorktreeError, OSError):
        # The trace is a note, not the work: a branch that refuses it is
        # still applied, and the file left behind is taken away.
        if written:
            try:
                os.unlink(os.path.join(wt_path, written))
            except OSError:
                pass


@route("POST", "/api/sessions/<sid>/publish")
def publish_session(handler, sid):
    """POST /api/sessions/<sid>/publish — push the session's branch to the
    repository's ``origin`` and say where to open the pull request.

    A session never talks to a remote: its git runs through an allow-list
    with no credentials (``worktrees``). Pushing is the person's step, so it
    happens here, on their click, with their own git credentials, and only
    for a session's own ``cl/…`` branch once it has stopped working and has
    committed something. Nothing is merged.
    """
    s = _session_or_404(sid)
    branch, base, repo = s.get("branch") or "", s.get("base_ref") or "", s.get("repo_path") or ""
    if not branch.startswith(worktrees.BRANCH_PREFIX) or not s.get("worktree_path"):
        raise ApiError(409, "invalid_state", "this session has no branch of its own to publish")
    if s["status"] == "running":
        raise ApiError(409, "still_running", "the session is still working; wait until it stops")
    try:
        info = worktrees.inspect(repo, s["worktree_path"], base)
    except (worktrees.WorktreeError, OSError) as e:
        # A repository that is gone (or a git that is not there) is a state of
        # the machine, not a failure of the server.
        raise ApiError(409, "invalid_state", f"worktree: {e}") from None
    if info.dirty:
        raise ApiError(409, "uncommitted", "the session left changes it did not commit",
                       files=info.changed[:20])
    if not info.ahead:
        raise ApiError(409, "nothing_to_publish", "the session has not committed anything")
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    try:
        remote = subprocess.run(["git", "-C", repo, "remote", "get-url", "origin"], env=env,
                                capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ApiError(502, "push_failed", f"git: {e}") from None
    if remote.returncode != 0:
        raise ApiError(409, "no_remote", "the repository has no remote called origin")
    try:
        push = subprocess.run(["git", "-C", repo, "push", "origin",
                               f"refs/heads/{branch}:refs/heads/{branch}"],
                              env=env, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ApiError(502, "push_failed", f"git push: {e}") from None
    if push.returncode != 0:
        raise ApiError(502, "push_failed", (push.stderr or push.stdout or "git push failed")[-600:])
    url = compare_url(remote.stdout.strip(), base, branch, **_pull_request_text(s["id"]))
    _store().record_event(s["id"], "session.published", {"branch": branch, "commits": info.ahead})
    return 200, {"ok": True, "branch": branch, "commits": info.ahead, "compare_url": url}


# ── apply locally: the branch, into the repository the person already has ──

@route("POST", "/api/sessions/<sid>/apply-local")
def apply_local(handler, sid):
    """POST /api/sessions/<sid>/apply-local — integrate the session's branch
    into the base branch of the local repository, with one click.

    The person's step, on their click, in their own repository: the merge is
    local (nothing is pushed and nothing is fetched) and it only happens when
    the repository is on the base branch with a clean working tree — their own
    uncommitted work is never touched. A fast-forward is preferred and a clean
    merge is allowed; a conflict aborts the merge and leaves the repository
    exactly as it was.

    When the merge works, the task is done, the session is closed (that frees
    its slot) and the event says which commit the base branch points at now.
    """
    s = _session_or_404(sid)
    branch, base, repo = s.get("branch") or "", s.get("base_ref") or "", s.get("repo_path") or ""
    if not branch.startswith(worktrees.BRANCH_PREFIX) or not repo or not base:
        raise ApiError(409, "invalid_state", "this session has no branch of its own to apply")
    if s["status"] == "running":
        raise ApiError(409, "still_running", "the session is still working; wait until it stops")
    # The worktree must have committed its work: what is not committed is not
    # in the branch, so the merge would apply half of the task.
    if s.get("worktree_path") and os.path.isdir(s["worktree_path"]):
        try:
            info = worktrees.inspect(repo, s["worktree_path"], base)
        except (worktrees.WorktreeError, OSError):
            info = None
        if info is not None and info.dirty:
            raise ApiError(409, "uncommitted", "the session left changes it did not commit",
                           files=info.changed[:20])
    st = _store()
    task = _worked_task(s["id"])
    # The number of the task travels with the deliverable (task #162): the
    # branch carries the trace of the task, so the merge leaves it in the
    # local repository too.
    _carry_trace(s, task)
    try:
        res = worktrees.apply_branch(repo, base, branch)
    except (worktrees.WorktreeError, OSError) as e:
        # The repository of the session cannot be merged into (it is gone, or
        # git is not there): the answer is a state of the machine, not a 500.
        raise ApiError(409, "invalid_state", f"worktree: {e}") from None
    if not res.ok:
        raise ApiError(409, res.error, res.message, files=res.files)
    if task is not None and task["status"] == "needs_review":
        summary = (task.get("result_summary") or "").strip()
        note = f"applied locally: {res.commit[:7]}"
        st.set_task_status(task["id"], s["id"], "done",
                           result_summary=(summary + "\n\n" + note) if summary else note)
        # The work was integrated: the rules that went into it helped
        # (task #155). The verdict of the owner is the authoritative one.
        # It comes from a hand, though (task #167): when the session of the
        # task had failed and somebody committed the work by hand, the rules
        # did not carry it — the failure stands and the rescue is written
        # down as its own fact.
        st.observe_lesson_outcome(task["id"], status="done", session_id=s["id"], by_hand=True)
    # The session is closed: its work is integrated, so it must not keep a
    # concurrency slot while it waits for a review that is not coming.
    st.set_session_status(s["id"], "closed")
    st.record_event(s["id"], "session.applied_local",
                    {"commit": res.commit, "branch": base, "session_branch": branch,
                     "fast_forward": res.fast_forward})
    return 200, {"ok": True, "commit": res.commit, "branch": base}


# ── page (multi-agent PR 8) ─────────────────────────────────────────────────
# /sessions serves web/sessions.html with a strict CSP: no inline script or
# style, same-origin fetches only. All server data is rendered with
# textContent by sessions.js, the CSP is a second line of defence.

_WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
PAGE_CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; "
            "frame-ancestors 'none'")


def _serve_web(name: str, ctype: str, extra: dict[str, str] | None = None) -> Callable:
    def serve(handler) -> None:
        try:
            with open(os.path.join(_WEB_DIR, name), "rb") as f:
                body = f.read()
        except FileNotFoundError:
            handler._send(404, b"not found", "text/plain")
            return
        handler._send(200, body, ctype, headers=extra)
    return serve


router.add("GET", "/sessions", _serve_web("sessions.html", "text/html; charset=utf-8",
                                          {"Content-Security-Policy": PAGE_CSP}))
router.add("GET", "/sessions.css", _serve_web("sessions.css", "text/css; charset=utf-8"))
