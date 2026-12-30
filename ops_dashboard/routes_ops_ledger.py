"""The ledger of the operations: the code TODOs, the decisions, the costs and
the task templates (task #295).

These routes used to live inline in the ``if/elif`` chain of
``ops_dashboard/server.py``. They are here now, on the shared route
registry, and they are **strictly typed**: every field of every body is
checked before it is written, every id is checked before it is asked to the
database, and every parameter of the query is checked before it is used.

Why the move (and why it is not only a move): the inline chain had real
latent 500s, not theoretical ones:

* ``GET /api/templates/by-key/<key>/instantiate`` called
  ``db.get_template_by_key(...)``, a function that does not exist: the
  answer was an ``AttributeError`` and a 500 of the server;
* the same path called ``db.instantiate_template(tpl["id"], ...)`` while
  ``instantiate_template`` looks a template up **by key**: the template was
  never found and the answer was an empty list of todos;
* the streaming chat of a member (``POST /api/members/<id>/chat?stream=1``)
  wrote its SSE frames with ``_json.dumps(...)`` while ``_json`` is the
  *helper function* of server.py and not the ``json`` module: every frame
  was an ``AttributeError: 'function' object has no attribute 'dumps'``.

The names of the functions of the database are checked here too: the
readers of the ledger take ``project=`` (not ``project_key=``), the
templates are looked up by **key** (the id is only a way to find the key)
and the summary of the decisions is ``decisions_summary()`` while the
summary of the costs is ``cost_summary()``.

The group never answers with a 500 of the server:

* a body that is not JSON, a body that is JSON but not an object, a field
  of the wrong type, a field that is not there and an id that is not a
  number are all a **400** with the reason;
* a row that is not there is a **404**;
* a method a path does not have is a **405** (in JSON, like every other
  answer of the group);
* a failure nobody expected is a **503**: the reason stays in the log of
  the server and the client never sees a traceback.

The answers that carry data keep the shape they had (the rows and the
summary of a list, the id of a row that was written, the flag of a row that
was changed), so the dashboard reads them exactly as before.
"""
from __future__ import annotations

import functools
import logging
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs, urlparse

from .routing import router
from .server_http import (
    BodyError,
    BodyNotAnObject,
    BodyTooLarge,
    InvalidJsonBody,
    dump_json,
    json_bytes,
    query_value,
    read_json_object,
)

log = logging.getLogger(__name__)

# The biggest body the routes of the group read. A decision, a cost and a
# template are small: a body bigger than this is not one of them.
MAX_BODY = 256 * 1024

# The biggest number SQLite can hold: an id above it is a bad id, not a row.
_MAX_ID = 2 ** 63 - 1

# The methods of the group that the registry knows about.
_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")


# ── the answers ───────────────────────────────────────────────────────────

def _send_json(handler: Any, status: int, obj: Any, *, compact: bool = False) -> None:
    """The answer of the group: JSON, always.

    The reads keep the readable JSON of before (indented, with the accents
    as they are) and the writes keep the compact one: the bytes the
    dashboard read are the bytes it reads now.
    """
    body = json_bytes(obj) if compact else dump_json(obj).encode("utf-8")
    handler._send(status, body, "application/json")


def _error(handler: Any, status: int, message: str) -> None:
    """A refusal of the group: the same shape everywhere.

    ``{"ok": false, "error": "..."}``: the client reads the reason and
    knows the call did not work.
    """
    handler._send(status, json_bytes({"ok": False, "error": message}), "application/json")


def _bad_request(handler: Any, message: str) -> None:
    """The 400 of the group: what the client sent cannot be used."""
    _error(handler, 400, message)


def _not_found(handler: Any, message: str = "not found") -> None:
    """The 404 of the group: what it asks for is not there."""
    _error(handler, 404, message)


def _not_allowed(handler: Any) -> None:
    """The 405 of the group: the path does not have that method."""
    _error(handler, 405, "method not allowed")


def _unavailable(handler: Any) -> None:
    """The 503 of the group: a failure nobody expected."""
    _error(handler, 503, "unavailable")


def _guarded(fn: Callable) -> Callable:
    """A failure nobody expected is not a 500 of the server.

    The reason stays in the log of the server (with its traceback) and the
    client gets a clean answer.
    """
    @functools.wraps(fn)
    def wrapper(handler: Any, *args: Any, **kwargs: Any) -> None:
        try:
            return fn(handler, *args, **kwargs)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            raise              # the client went away: there is nobody to answer
        except Exception:
            log.warning("the ledger route %s failed", getattr(handler, "path", "?"),
                        exc_info=True)
            _unavailable(handler)
    return wrapper


# ── the bodies and the ids ────────────────────────────────────────────────

def _body(handler: Any) -> tuple[dict, str]:
    """The body of the request as an object, or the reason it is not one.

    * a body that is not JSON is a 400 ("bad json");
    * a body that is JSON but not an object (a list, a string, a number,
      null) is a 400 too ("body must be a JSON object"): the routes read
      fields of an object, and a list has no fields;
    * a body that is not there is an empty object: the route says what it
      needs of it.
    """
    try:
        data = read_json_object(handler.rfile, handler.headers, max_bytes=MAX_BODY)
    except BodyNotAnObject:
        return {}, "body must be a JSON object"
    except BodyTooLarge:
        return {}, "body too large"
    except InvalidJsonBody:
        return {}, "bad json"
    except BodyError:
        return {}, "bad json"
    except Exception:
        return {}, "bad json"
    return data, ""


def _id_of(raw: Any) -> int | None:
    """The id of a row, or None when it is not a number no row can have.

    A number that does not fit in the database (and a number that is not a
    number at all) is a bad id, not a missing row: the two answers are
    different, and neither of them is a crash of the server.
    """
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        value = raw
    elif isinstance(raw, str):
        text = raw.strip()
        digits = text[1:] if text[:1] == "-" else text
        if not (text.isascii() and digits.isdigit()):
            return None
        value = int(text)
    else:
        return None
    if value < -_MAX_ID or value > _MAX_ID:
        return None
    return value


def _text_field(data: dict, name: str, default: str | None = None) -> tuple[Any, str]:
    """A field of the body that must be a text (or nothing).

    Returns ``(value, error)``: the value and the reason why it cannot be
    used otherwise.
    """
    value = data.get(name, default)
    if value is None:
        return None, ""
    if not isinstance(value, str):
        return None, f"{name} must be a string"
    return value, ""


def _list_field(data: dict, name: str) -> tuple[Any, str]:
    """A field of the body that must be a list (or nothing)."""
    value = data.get(name)
    if value is None:
        return None, ""
    if not isinstance(value, list):
        return None, f"{name} must be a list"
    return value, ""


def _amount_cents(data: dict) -> tuple[int, str]:
    """The price of a cost, in cents.

    Two ways to say it: ``amount_cents`` (the number of cents) or
    ``amount`` (the price in the currency of the cost). A number that is
    not a number, and a body that says neither, are a 400 of the route.
    """
    if "amount_cents" in data and data["amount_cents"] is not None:
        value = data["amount_cents"]
        if isinstance(value, bool) or not isinstance(value, int):
            return 0, "amount_cents must be an integer"
        return value, ""
    amount = data.get("amount")
    if amount is None:
        return 0, "amount_cents or amount required"
    if isinstance(amount, bool) or not isinstance(amount, (int, float)):
        return 0, "amount must be a number"
    try:
        return int(round(float(amount) * 100)), ""
    except (OverflowError, ValueError):
        return 0, "amount must be a number"


# ── the query of the request ──────────────────────────────────────────────

def _qs(handler: Any) -> dict:
    return parse_qs(urlparse(handler.path).query)


def _project_of(handler: Any) -> str | None:
    """The project of a request, under either of its two names.

    The readers of the ledger take ``project=``; the clients of the app
    have always used both ``?project=`` and ``?project_key=``, so both are
    read here and the first one wins.
    """
    qs = _qs(handler)
    value = query_value(qs, "project")
    if value is None:
        value = query_value(qs, "project_key")
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _query_int(handler: Any, name: str, default: int, *, minimum: int | None = None,
               maximum: int | None = None) -> tuple[int, str]:
    """The number a parameter of the query carries, checked.

    A parameter that is not a number is a 400 of the route: the route does
    not guess what the caller meant. A number below the minimum is a 400
    as well. A number above the maximum is clamped.

    Returns ``(value, error)``: the number and the reason why it cannot be
    used otherwise.
    """
    raw = (_qs(handler).get(name) or [None])[0]
    if raw is None or str(raw).strip() == "":
        return default, ""
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return default, f"{name} must be a number"
    if minimum is not None and value < minimum:
        return default, f"{name} must be >= {minimum}"
    if maximum is not None and value > maximum:
        value = maximum
    return value, ""


# ── the code TODOs ────────────────────────────────────────────────────────

@router.get("/api/code_todos")
@_guarded
def code_todos_list(handler: Any) -> None:
    """The TODO the code of the projects still carries.

    ``?project=`` (or ``?project_key=``) is the project, ``?priority=`` is
    the priority, ``?all=`` shows the closed ones too and ``?limit=`` is
    how many of them are read (200 by default).
    """
    from . import db_codetodos

    qs = _qs(handler)
    project = _project_of(handler)
    priority = query_value(qs, "priority")
    only_open = query_value(qs, "all") is None
    limit, error = _query_int(handler, "limit", 200, minimum=1, maximum=1000)
    if error:
        _bad_request(handler, error)
        return
    rows = db_codetodos.list_code_todos(project=project, priority=priority,
                                        only_open=only_open, limit=limit)
    _send_json(handler, 200, {"rows": rows, "summary": db_codetodos.code_todo_summary()})


@router.post("/api/code_todos/done")
@_guarded
def code_todo_done(handler: Any) -> None:
    """Close (or open again) a TODO of the code.

    The body is ``{"id": 12, "done": true}``: the id is required and must
    be a number the database can hold, and the flag must be a flag.
    """
    from . import db_codetodos

    data, error = _body(handler)
    if error:
        _bad_request(handler, error)
        return
    if "id" not in data:
        _bad_request(handler, "id required")
        return
    todo_id = _id_of(data.get("id"))
    if todo_id is None:
        _bad_request(handler, "id must be an integer")
        return
    done = data.get("done", True)
    if not isinstance(done, bool):
        _bad_request(handler, "done must be a boolean")
        return
    if not db_codetodos.mark_code_todo_done(todo_id, done=done):
        _not_found(handler)
        return
    _send_json(handler, 200, {"ok": True}, compact=True)


# ── the decisions ─────────────────────────────────────────────────────────

@router.get("/api/decisions")
@_guarded
def decisions_list(handler: Any) -> None:
    """The decisions of the log, the newest first.

    ``?project=`` (or ``?project_key=``) is the project, ``?q=`` is the
    text that is looked for and ``?limit=`` is how many of them are read
    (100 by default).
    """
    from . import db, db_decisions

    qs = _qs(handler)
    project = _project_of(handler)
    search = query_value(qs, "q")
    limit, error = _query_int(handler, "limit", 100, minimum=1, maximum=1000)
    if error:
        _bad_request(handler, error)
        return
    rows = db_decisions.list_decisions(project=project, limit=limit, search=search)
    _send_json(handler, 200, {"rows": rows, "summary": db.decisions_summary()})


@router.post("/api/decision")
@_guarded
def decision_create(handler: Any) -> None:
    """Write a decision in the log.

    The body is ``{"title": ..., "decision": ...}`` and it may carry
    ``project_key``, ``context``, ``consequences``, ``links`` and ``tags``.
    The title and the decision are required.
    """
    from . import db_decisions

    data, error = _body(handler)
    if error:
        _bad_request(handler, error)
        return
    title, error = _text_field(data, "title")
    if error:
        _bad_request(handler, error)
        return
    if not title or not title.strip():
        _bad_request(handler, "title required")
        return
    decision, error = _text_field(data, "decision")
    if error:
        _bad_request(handler, error)
        return
    if not decision or not decision.strip():
        _bad_request(handler, "decision required")
        return
    project_key, error = _text_field(data, "project_key")
    if error:
        _bad_request(handler, error)
        return
    context, error = _text_field(data, "context", "")
    if error:
        _bad_request(handler, error)
        return
    consequences, error = _text_field(data, "consequences")
    if error:
        _bad_request(handler, error)
        return
    links, error = _list_field(data, "links")
    if error:
        _bad_request(handler, error)
        return
    tags, error = _list_field(data, "tags")
    if error:
        _bad_request(handler, error)
        return
    if tags is not None and not all(isinstance(tag, str) for tag in tags):
        _bad_request(handler, "tags must be a list of strings")
        return
    did = db_decisions.add_decision(
        title.strip(),
        decision.strip(),
        project_key=project_key,
        context=context,
        consequences=consequences,
        links=links,
        tags=tags,
    )
    _send_json(handler, 200, {"id": did, "ok": True}, compact=True)


@router.get("/api/decision/<decision_id>")
@_guarded
def decision_get(handler: Any, decision_id: str) -> None:
    """One decision of the log (404 when there is none)."""
    from . import db_decisions

    did = _id_of(decision_id)
    if did is None:
        _bad_request(handler, "bad decision id")
        return
    row = db_decisions.get_decision(did)
    if not row:
        _not_found(handler)
        return
    _send_json(handler, 200, row)


@router.put("/api/decision/<decision_id>")
@_guarded
def decision_update(handler: Any, decision_id: str) -> None:
    """Change a decision of the log.

    The body carries the fields to change (``title``, ``decision``,
    ``context``, ``consequences``, ``project_key``, ``links``, ``tags``);
    the fields it does not carry stay as they were.
    """
    from . import db_codetodos, db_decisions

    did = _id_of(decision_id)
    if did is None:
        _bad_request(handler, "bad decision id")
        return
    data, error = _body(handler)
    if error:
        _bad_request(handler, error)
        return
    if not db_decisions.get_decision(did):
        _not_found(handler)
        return
    fields: dict[str, Any] = {}
    for name in ("title", "decision", "context", "consequences", "project_key"):
        if name not in data:
            continue
        value, error = _text_field(data, name)
        if error:
            _bad_request(handler, error)
            return
        fields[name] = value
    for name in ("links", "tags"):
        if name not in data:
            continue
        value, error = _list_field(data, name)
        if error:
            _bad_request(handler, error)
            return
        fields[name] = value
    if not fields:
        _bad_request(handler, "nothing to update")
        return
    ok = db_codetodos.update_decision(did, **fields)
    _send_json(handler, 200, {"ok": bool(ok)}, compact=True)


@router.delete("/api/decision/<decision_id>")
@_guarded
def decision_delete(handler: Any, decision_id: str) -> None:
    """Take a decision out of the log (404 when there is none)."""
    from . import db_decisions

    did = _id_of(decision_id)
    if did is None:
        _bad_request(handler, "bad decision id")
        return
    if not db_decisions.delete_decision(did):
        _not_found(handler)
        return
    _send_json(handler, 200, {"ok": True}, compact=True)


# ── the costs ─────────────────────────────────────────────────────────────

@router.get("/api/costs")
@_guarded
def costs_list(handler: Any) -> None:
    """The costs of the tracker, the newest first.

    ``?period=`` is the month (``2026-12``), ``?project=`` (or
    ``?project_key=``) is the project, ``?provider=`` is the provider and
    ``?limit=`` is how many of them are read (200 by default).
    """
    from . import db_costs

    qs = _qs(handler)
    period = query_value(qs, "period")
    project = _project_of(handler)
    provider = query_value(qs, "provider")
    limit, error = _query_int(handler, "limit", 200, minimum=1, maximum=1000)
    if error:
        _bad_request(handler, error)
        return
    rows = db_costs.list_costs(period=period, project=project,
                                provider=provider, limit=limit)
    summary = db_costs.cost_summary(period=period)
    _send_json(handler, 200, {"rows": rows, "summary": summary})


@router.post("/api/cost")
@_guarded
def cost_create(handler: Any) -> None:
    """Write a cost in the tracker.

    The body is ``{"provider": ..., "amount": 12.5}`` (the price in the
    currency of the cost) or ``{"provider": ..., "amount_cents": 1250}``
    (the price in cents). It may carry ``currency``, ``project_key``,
    ``category``, ``description`` and ``period``.
    """
    from . import db_costs

    data, error = _body(handler)
    if error:
        _bad_request(handler, error)
        return
    provider, error = _text_field(data, "provider")
    if error:
        _bad_request(handler, error)
        return
    if not provider or not provider.strip():
        _bad_request(handler, "provider required")
        return
    cents, error = _amount_cents(data)
    if error:
        _bad_request(handler, error)
        return
    currency, error = _text_field(data, "currency", "EUR")
    if error:
        _bad_request(handler, error)
        return
    project_key, error = _text_field(data, "project_key")
    if error:
        _bad_request(handler, error)
        return
    category, error = _text_field(data, "category", "infra")
    if error:
        _bad_request(handler, error)
        return
    description, error = _text_field(data, "description")
    if error:
        _bad_request(handler, error)
        return
    period, error = _text_field(data, "period")
    if error:
        _bad_request(handler, error)
        return
    cid = db_costs.add_cost(
        provider=provider.strip(),
        amount_cents=cents,
        currency=currency or "EUR",
        project_key=project_key,
        category=category or "infra",
        description=description,
        period=period,
    )
    _send_json(handler, 200, {"id": cid, "ok": True}, compact=True)


@router.delete("/api/cost/<cost_id>")
@_guarded
def cost_delete(handler: Any, cost_id: str) -> None:
    """Take a cost out of the tracker (404 when there is none)."""
    from . import db_costs

    cid = _id_of(cost_id)
    if cid is None:
        _bad_request(handler, "bad cost id")
        return
    if not db_costs.delete_cost(cid):
        _not_found(handler)
        return
    _send_json(handler, 200, {"ok": True}, compact=True)


@router.post("/api/cost/seed-mock")
@_guarded
def cost_seed_mock(handler: Any) -> None:
    """Fill the tracker with the costs of a demo (the seed of the app).

    The helper lives in server.py (it is the seed of the whole app); the
    route is here, with the rest of the ledger.
    """
    handler._cost_seed_mock()


# ── the task templates ────────────────────────────────────────────────────

@router.get("/api/templates")
@_guarded
def templates_list(handler: Any) -> None:
    """The task templates of the app (the checklists that can be played)."""
    from . import db_tasktemplates

    _send_json(handler, 200, {"rows": db_tasktemplates.list_templates()})


@router.post("/api/templates/<tail...>/instantiate")
@_guarded
def template_instantiate(handler: Any, tail: str) -> None:
    """Play a task template: one todo per item of the template.

    The template is named either by its key (``/api/templates/by-key/<key>
    /instantiate``) or by its id (``/api/templates/<id>/instantiate``). The
    body may carry the ``project_key`` the todos belong to.
    """
    from . import db_tasktemplates

    data, error = _body(handler)
    if error:
        _bad_request(handler, error)
        return
    project_key, error = _text_field(data, "project_key")
    if error:
        _bad_request(handler, error)
        return
    name = (tail or "").strip("/")
    if name.startswith("by-key/"):
        key = name[len("by-key/"):].strip()
        if not key:
            _bad_request(handler, "bad template key")
            return
        template = db_tasktemplates.get_template(key)
        if not template:
            _not_found(handler)
            return
    else:
        tid = _id_of(name)
        if tid is None:
            _bad_request(handler, "bad template id")
            return
        template = next((row for row in db_tasktemplates.list_templates()
                         if row.get("id") == tid), None)
        if not template:
            _not_found(handler)
            return
        key = str(template.get("key") or "")
    ids = db_tasktemplates.instantiate_template(key, project_key=project_key)
    _send_json(handler, 200, {"ok": True, "ids": ids}, compact=True)


# ── the methods a path does not have ──────────────────────────────────────

def _answer_other_methods(path: str, allowed: tuple[str, ...]) -> None:
    """The methods a path does not have answer with a JSON 405.

    The real route of a path is registered before this one, so the
    registry answers with it: the method a path does not have is a 405 of
    the route (in JSON, like every other answer of the group) and never
    the plain text of the legacy chain.
    """
    for method in _METHODS:
        if method in allowed:
            continue

        def handler(h: Any, _method: str = method, **_kwargs: Any) -> None:
            _not_allowed(h)

        handler.__name__ = ("no_" + method.lower() + "_"
                            + path.replace("/", "_").replace("<", "").replace(">", "")
                            .replace(".", "_"))
        router.add(method, path, handler)


# The registration of the wrong methods happens at the end of the module, so
# the route that really answers a path always comes first.
_answer_other_methods("/api/code_todos", ("GET",))
_answer_other_methods("/api/code_todos/done", ("POST",))
_answer_other_methods("/api/decisions", ("GET",))
_answer_other_methods("/api/decision", ("POST",))
_answer_other_methods("/api/decision/<decision_id>", ("GET", "PUT", "DELETE"))
_answer_other_methods("/api/costs", ("GET",))
_answer_other_methods("/api/cost", ("POST",))
_answer_other_methods("/api/cost/<cost_id>", ("DELETE",))
_answer_other_methods("/api/templates", ("GET",))
_answer_other_methods("/api/templates/<tail...>/instantiate", ("POST",))
