"""Learning routes (PR L3): 👍/👎 feedback, the opt-in failure log and the
"Aprendizaje" page. Registered on the shared route registry (imported from
routes_meta), so server.py does not grow.

All routes are **local-only** (loopback, no X-Forwarded-For/X-Relay): feedback
and failure codes describe how the owner uses the app and never need to be
reachable through a tunnel or from a paired device. Remote requests get 403
``{"ok": false, "error": "local_only"}``.
"""
from __future__ import annotations

import json
import math
import os
from collections.abc import Callable
from typing import Any

from . import learning
from .routing import router

_WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
PAGE_CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; "
            "frame-ancestors 'none'")
MAX_BODY = 256 * 1024

# SQLite keeps 64-bit integers: an id that does not fit is not a row that is
# missing, it is a number the database cannot even be asked about (the query
# of it overflows, and the answer was a 500 of the server).
_MAX_ID = 2 ** 63 - 1


def _send_json(handler, status: int, obj: dict) -> None:
    handler._send(status, json.dumps(obj, ensure_ascii=False, default=str).encode(),
                  "application/json; charset=utf-8")


def _err(handler, status: int, code: str, message: str) -> None:
    _send_json(handler, status, {"ok": False, "error": code, "message": message})


def _local_only(fn: Callable) -> Callable:
    def wrapper(handler, **kwargs) -> None:
        if not handler._is_local():
            _err(handler, 403, "local_only", "learning data is only available on this Mac")
            return
        fn(handler, **kwargs)
    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper


class _NotANumber(ValueError):
    """The body carries ``NaN`` or ``Infinity``: a number that is not one."""


def _reject_constant(name: str) -> Any:
    """A body that carries ``NaN`` or ``Infinity`` is not JSON.

    Python's parser takes them by default; a client that sends them means
    a number the database cannot hold (or a number that is not a number
    at all). The answer is a 400 of the route, never a 500 of the server.
    """
    raise _NotANumber(f"{name} is not a JSON number")


def _finite_float(text: str) -> float:
    """A number of a body, as a number the database can hold.

    ``1e400`` is valid JSON but not a number anybody can keep: Python
    reads it as an infinity, and an infinity in an id is a crash of the
    query that asks for it. It is refused here, at the door of the body.
    """
    value = float(text)
    if not math.isfinite(value):
        raise _NotANumber("the number of the body is too big")
    return value


def _body(handler) -> dict | None:
    """The body of the request, as the object the routes read.

    Everything that is not a JSON object is refused here, once, with a
    code the client can read:

    * a body that is not JSON (or not the UTF-8 of a JSON), a body that
      is JSON but not an object, a body too deep to be read: a 400;
    * a body that carries ``NaN``, ``Infinity`` or a number too big to
      be a number: a 400 (``bad_number``) — those are numbers the
      database cannot hold, and a route that asked for one used to
      answer with a 500 of the server.
    """
    try:
        length = int(handler.headers.get("Content-Length", "0") or 0)
    except (TypeError, ValueError):
        length = -1
    if length < 0 or length > MAX_BODY:
        _err(handler, 413, "body_too_large", f"body must be <= {MAX_BODY} bytes")
        return None
    raw = handler.rfile.read(length) if length else b"{}"
    try:
        data = json.loads(raw.decode("utf-8") or "{}", parse_constant=_reject_constant,
                          parse_float=_finite_float)
    except _NotANumber:
        _err(handler, 400, "bad_number", "body carries a number that is not a number")
        return None
    except (UnicodeDecodeError, ValueError, RecursionError):
        _err(handler, 400, "bad_json", "body must be a JSON object")
        return None
    if not isinstance(data, dict):
        _err(handler, 400, "bad_json", "body must be a JSON object")
        return None
    return data


def _qs(handler) -> dict:
    from urllib.parse import parse_qs, urlparse
    return parse_qs(urlparse(handler.path).query)


def _int_arg(qs: dict, name: str, default: int) -> int:
    try:
        return int((qs.get(name) or [str(default)])[0])
    except (TypeError, ValueError):
        return default


def _opt_id(data: dict, name: str, *, code: str = "bad_id") -> int | None:
    """The id a body carries, as a number the database can hold.

    ``None`` when the body says nothing about it (the caller decides what
    to do then). A value that is not an id — a text, a boolean, a number
    with cents left in it, a number the database cannot hold — is refused
    with a ``LearningError``: the route answers that with a 400 of its
    own, never with a 500 of the server.

    ``code`` is the code of the refusal: an id of a message is a
    ``bad_target`` (the message is not the one the client means), the id
    of a rule is a ``bad_id``.
    """
    value = data.get(name)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise learning.LearningError(code, f"{name} must be an integer")
    if abs(value) > _MAX_ID:
        raise learning.LearningError(code, f"{name} is out of range")
    return value


def _opt_text(data: dict, name: str) -> str | None:
    """The text a body carries, or None when the body carries none.

    A value that is not text (a number, an object, a list) is refused
    with a ``LearningError``: a column of TEXT cannot hold it, and the
    refusal is a 400 of the route — never a 500 of the server, and never
    a value that is quietly dropped.
    """
    value = data.get(name)
    if value is None:
        return None
    if not isinstance(value, str):
        raise learning.LearningError("bad_text", f"{name} must be text")
    return value


# ---------- page ----------

def _serve_web(name: str, ctype: str, headers: dict | None = None) -> Callable:
    @_local_only
    def serve(handler) -> None:
        with open(os.path.join(_WEB_DIR, name), "rb") as fh:
            body = fh.read()
        handler._send(200, body, ctype, headers or None)
    serve.__name__ = f"serve_{name.replace('.', '_').replace('-', '_')}"
    return serve


router.add("GET", "/learning", _serve_web("learning.html", "text/html; charset=utf-8",
                                          {"Content-Security-Policy": PAGE_CSP}))
router.add("GET", "/learning.css", _serve_web("learning.css", "text/css; charset=utf-8"))


# ---------- API ----------

@router.get("/api/learning/summary")
@_local_only
def learning_summary(handler) -> None:
    _send_json(handler, 200, {"ok": True, **learning.summary()})


@router.get("/api/learning/recent-lessons")
@_local_only
def learning_recent_lessons(handler) -> None:
    """The last lessons the code sessions learned (task #16).

    The failure patterns of the sessions that ended blocked or failed, the
    most recent first: the one that keeps coming back is the one to look at.
    Local only, like the rest of /api/learning: it says how the owner works,
    not what the repository contains."""
    _send_json(handler, 200, {"ok": True, **learning.recent_lessons(
        limit=_int_arg(_qs(handler), "limit", learning.observations.RECENT_LIMIT))})


@router.get("/api/learning/impact")
@_local_only
def learning_impact(handler) -> None:
    """Did the rules that went into the prompt actually help? (task #19)

    For every lesson (and every observation that became one): the tasks it
    was in and how many of them came through. The number that tells which
    rules make the sessions succeed.

    Local only, like the rest of /api/learning: it says how the owner's own
    sessions go, not what the repository contains.
    """
    from .learning import impact
    _send_json(handler, 200, {"ok": True, **impact.report()})


@router.get("/api/learning/history")
@_local_only
def learning_history(handler) -> None:
    """The memory of the loop, read over time (task #308).

    The life of the rules that were measured — their verdicts week by week,
    so a rule that used to carry the tasks and stopped carrying them says so
    (the report of the impact pools the whole life of a rule into one
    number) — and the failures of the period, grouped by kind: how many
    times each one repeated, the first time, the last time and the rule it
    became.

    Local only, like the rest of /api/learning: it says how the owner's own
    sessions go, not what the repository contains.
    """
    from .learning import history
    qs = _qs(handler)
    bucket = str((qs.get("bucket") or ["week"])[0] or "week")
    if bucket not in history.BUCKETS:
        _err(handler, 400, "validation_error", "bucket: week or day")
        return
    _send_json(handler, 200, {"ok": True,
                              "rules": history.rule_history(
                                  days=_int_arg(qs, "days", history.DEFAULT_DAYS),
                                  bucket=bucket),
                              "failures": history.failures(
                                  days=_int_arg(qs, "days", history.DEFAULT_DAYS))})


@router.post("/api/learning/impact/retire")
@_local_only
def learning_impact_retire(handler) -> None:
    """Retire now the rules that were measured and did not help (task #174).

    The sweep also runs when a task ends and when the daily maintenance of
    the learning runs; this door is the one the person can push. It says
    which rules were retired and why (the tasks, the rate and the rescues).
    """
    from .learning import impact
    retired = impact.retire_unhelpful()
    _send_json(handler, 200, {"ok": True, "retired": retired, **impact.report()})


def _observation_id(data: dict) -> int:
    """The id of the observation the owner acted on."""
    oid = data.get("id")
    if not isinstance(oid, int) or isinstance(oid, bool) or abs(oid) > _MAX_ID:
        raise learning.LearningError("bad_id", "id must be an integer")
    return oid


@router.post("/api/learning/rules/toggle")
@_local_only
def learning_rule_toggle(handler) -> None:
    """Turn a learning rule on or off with one click (task #185).

    Body: {id, enabled}

    The rule that is turned off stops going into the first prompt of the
    next task, keeps its history and can be turned back on with the same
    click. What happened to it is written down in the timeline of the rule.

    The corners are corners: an id that is not an id is a 400, a rule that
    does not exist is a 404 and a rule that cannot change state is a 409 —
    never a 500 of the server.
    """
    from .learning import lessons as L

    data = _body(handler)
    if data is None:
        return
    rid = data.get("id")
    if not isinstance(rid, int) or isinstance(rid, bool) or abs(rid) > _MAX_ID:
        _err(handler, 400, "bad_id", "id must be an integer")
        return
    enabled = data.get("enabled")
    if not isinstance(enabled, bool):
        _err(handler, 400, "bad_setting", "enabled must be true or false")
        return
    try:
        rule = L.set_enabled(rid, enabled)
    except learning.LearningError as e:
        _err(handler, e.status, e.code, e.message)
        return
    _send_json(handler, 200, {"ok": True, "rule": rule})


@router.post("/api/learning/observations/approve")
@_local_only
def learning_observation_approve(handler) -> None:
    """Turn one observation into an active lesson (the owner's click).

    Body: {id, scope?} — the scope is ``global`` by default.

    The click IS the approval (D3): the lesson is created active, and the
    next session of that repository starts with it.

    The scope is checked before the observation is looked for: a scope that
    is not text is a 400 of the route, never a 500 of the server.
    """
    data = _body(handler)
    if data is None:
        return
    scope = data.get("scope") or "global"
    if not isinstance(scope, str):
        _err(handler, 400, "bad_scope", "scope must be a string")
        return
    try:
        lesson = learning.observations.approve_as_lesson(
            _observation_id(data), scope=scope)
    except learning.LearningError as e:
        _err(handler, e.status, e.code, e.message)
        return
    _send_json(handler, 200, {"ok": True, "lesson": lesson})


@router.post("/api/learning/observations/dismiss")
@_local_only
def learning_observation_dismiss(handler) -> None:
    """Throw an observation away: it was never a lesson.

    Body: {id}
    """
    data = _body(handler)
    if data is None:
        return
    try:
        learning.observations.dismiss(_observation_id(data))
    except learning.LearningError as e:
        _err(handler, e.status, e.code, e.message)
        return
    _send_json(handler, 200, {"ok": True, "dismissed": True})


@router.get("/api/learning/settings")
@_local_only
def learning_settings_get(handler) -> None:
    _send_json(handler, 200, {"ok": True, "failure_log_enabled": learning.failure_log_enabled(),
                              "retention_days": learning.RETENTION_DAYS})


@router.post("/api/learning/settings")
@_local_only
def learning_settings_set(handler) -> None:
    data = _body(handler)
    if data is None:
        return
    v = data.get("failure_log_enabled")
    if not isinstance(v, bool):
        _err(handler, 400, "bad_setting", "failure_log_enabled must be true or false")
        return
    learning.set_failure_log_enabled(v)
    _send_json(handler, 200, {"ok": True, "failure_log_enabled": learning.failure_log_enabled(),
                              "retention_days": learning.RETENTION_DAYS})


@router.post("/api/learning/feedback")
@_local_only
def learning_feedback_post(handler) -> None:
    """Body: {target_kind:'brain_message'|'team_message', message_id | (answer [, conversation_id]),
    rating: 1|-1, reason_code?, comment?}

    Every field of the body is checked before it is used: an id that is
    not an id, a rating that is not 1 or -1, a reason that is not one of
    the reasons, a comment that is not text. Each of them is a 400 of the
    route with its code — never a 500 of the server.
    """
    data = _body(handler)
    if data is None:
        return
    try:
        kind = data.get("target_kind", "brain_message")
        if kind not in learning.store.SUPPORTED_TARGETS:
            raise learning.LearningError("unsupported_target",
                                         f"target_kind must be one of {learning.store.SUPPORTED_TARGETS}")
        rating = data.get("rating")
        if not isinstance(rating, int) or isinstance(rating, bool):
            raise learning.LearningError("bad_rating", "rating must be 1 or -1")
        message_id = _opt_id(data, "message_id", code="bad_target")
        conversation_id = _opt_id(data, "conversation_id", code="bad_target")
        reason_code = _opt_text(data, "reason_code")
        comment = _opt_text(data, "comment")
        target_id = learning.resolve_brain_message(message_id=message_id,
                                                   conversation_id=conversation_id,
                                                   answer=data.get("answer"))
        row = learning.record_feedback(target_kind=kind, target_id=target_id, rating=rating,
                                       reason_code=reason_code or None,
                                       comment=comment)
    except learning.LearningError as e:
        _err(handler, e.status, e.code, e.message)
        return
    _send_json(handler, 200, {"ok": True, "feedback": row})


@router.post("/api/brain/citation-open")
@_local_only
def brain_citation_open(handler) -> None:
    """Record that the user opened one of the citations of an answer.

    Body: {answer, path, source?, conversation_id?, message_id?, event_kind?}

    This is the only signal that says which retrieved document was the useful
    one, so it has to survive the navigation that follows the click. It never
    errors on the UI: an answer that cannot be resolved is still recorded with
    its path, and the response says so.

    What the body carries is checked before it is written: a path that is
    not text, a source that is not text, an id that is not an id and a
    kind of event that is not one of the three. Each of them is a 400 of
    the route with its code — never a 500 of the server.
    """
    from . import db as _db
    from .learning import ranker

    data = _body(handler)
    if data is None:
        data = {}
    path = data.get("path")
    if not isinstance(path, str) or not path.strip():
        _err(handler, 400, "bad_path", "path is required")
        return

    try:
        source = _opt_text(data, "source")
        message_id = _opt_id(data, "message_id", code="bad_target")
        conversation_id = _opt_id(data, "conversation_id", code="bad_target")
    except learning.LearningError as e:
        _err(handler, e.status, e.code, e.message)
        return

    event_kind = data.get("event_kind") or "open"
    if not isinstance(event_kind, str) or event_kind not in ("open", "copy", "followup"):
        _err(handler, 400, "bad_kind", "event_kind must be open, copy or followup")
        return

    try:
        resolved = learning.resolve_brain_message(message_id=message_id,
                                                   conversation_id=conversation_id,
                                                   answer=data.get("answer"))
    except learning.LearningError:
        resolved = None

    # The click belongs to the message that carries the citation list, and that
    # is not always the message the user was reading: in the team chat the
    # citations live on the plan while the click arrives on the agent's reply.
    anchor = ranker.anchor_message(resolved, conversation_id)

    try:
        row = ranker.record_event(path=path, source=source,
                                  message_id=anchor if anchor is not None else resolved,
                                  conversation_id=conversation_id,
                                  event_kind=event_kind)
    except ranker.RankerError as e:
        _err(handler, e.status, e.code, e.message)
        return

    doc_id = None
    try:
        with _db.db() as conn:
            for key in ranker._lookup_keys(path):
                found = conn.execute("SELECT id FROM documents WHERE path = ? LIMIT 1", (key,)).fetchone()
                if found:
                    doc_id = int(found["id"])
                    break
    except Exception:
        doc_id = None

    _send_json(handler, 200, {"ok": True, "doc_id": doc_id, "event_id": row["id"],
                              "resolved": resolved is not None, "message_id": anchor})


@router.get("/api/learning/ranker")
@_local_only
def learning_ranker_status(handler) -> None:
    """What the citation re-ranker knows right now."""
    from .learning import ranker
    _send_json(handler, 200, {"ok": True, **ranker.model_status()})


@router.post("/api/learning/ranker/train")
@_local_only
def learning_ranker_train(handler) -> None:
    """Retrain the citation re-ranker from the collected clicks."""
    from .learning import ranker
    try:
        report = ranker.train()
    except ranker.RankerError as e:
        _err(handler, e.status, e.code, e.message)
        return
    _send_json(handler, 200, {"ok": True, "report": report, **ranker.model_status()})


@router.get("/api/learning/feedback")
@_local_only
def learning_feedback_list(handler) -> None:
    qs = _qs(handler)
    rating = _int_arg(qs, "rating", 0)
    _send_json(handler, 200, {"ok": True, "feedback": learning.list_feedback(
        limit=_int_arg(qs, "limit", 50), rating=rating if rating in (-1, 1) else None)})


@router.post("/api/learning/feedback/delete")
@_local_only
def learning_feedback_delete(handler) -> None:
    data = _body(handler)
    if data is None:
        return
    fid = data.get("id")
    if not isinstance(fid, int) or isinstance(fid, bool) or abs(fid) > _MAX_ID:
        _err(handler, 400, "bad_id", "id must be an integer")
        return
    if not learning.delete_feedback(fid):
        _err(handler, 404, "not_found", "feedback not found")
        return
    _send_json(handler, 200, {"ok": True})


@router.get("/api/learning/failures")
@_local_only
def learning_failures_list(handler) -> None:
    _send_json(handler, 200, {"ok": True, "enabled": learning.failure_log_enabled(),
                              "retention_days": learning.RETENTION_DAYS,
                              "failures": learning.list_failures(limit=_int_arg(_qs(handler), "limit", 100))})


@router.post("/api/learning/failures/clear")
@_local_only
def learning_failures_clear(handler) -> None:
    _send_json(handler, 200, {"ok": True, "deleted": learning.clear_failures()})


@router.post("/api/learning/export")
@_local_only
def learning_export(handler) -> None:
    data = _body(handler)
    if data is None:
        return
    path = learning.export_local(include_comments=data.get("include_comments") is True)
    _send_json(handler, 200, {"ok": True, "path": str(path)})


@router.get("/api/learning/evals")
@_local_only
def learning_evals(handler) -> None:
    from .learning import evals_view  # L7: read-only, never runs the harness
    _send_json(handler, 200, {"ok": True, **evals_view.overview()})


@router.get("/api/learning/evals-history")
@_local_only
def learning_evals_history(handler) -> None:
    """The history of the evals of the product (task #310).

    Every run of the offline suite leaves a small digest in the data
    directory of the machine: the date, the suite, the score and how many
    cases passed. This is that history, run by run and week by week: the
    product knows its score of yesterday and not only the one of today.

    Local only, like the rest of /api/learning.
    """
    from .learning import evals_history
    qs = _qs(handler)
    _send_json(handler, 200, {"ok": True,
                              "runs": evals_history.history(
                                  limit=_int_arg(qs, "limit", evals_history.MAX_RUNS)),
                              "trend": evals_history.trend(
                                  weeks=_int_arg(qs, "weeks", evals_history.MAX_WEEKS))})


@router.get("/api/learning/metrics")
@_local_only
def learning_metrics(handler) -> None:
    from .learning import metrics  # L8
    raw = (_qs(handler).get("days") or ["30"])[0]
    try:
        out = metrics.report(int(raw) if raw.isdigit() else -1)
    except learning.LearningError as e:
        _err(handler, e.status, e.code, e.message)
        return
    _send_json(handler, 200, {"ok": True, **out})


@router.post("/api/learning/metrics/settings")
@_local_only
def learning_metrics_settings(handler) -> None:
    from .learning import metrics  # L8
    data = _body(handler)
    if data is None:
        return
    try:
        out = metrics.update_settings(data)
    except learning.LearningError as e:
        _err(handler, e.status, e.code, e.message)
        return
    _send_json(handler, 200, {"ok": True, "settings": out})


@router.get("/api/learning/trend")
@_local_only
def learning_trend(handler) -> None:
    """The trend of the loop, week by week (task #178).

    The numbers of the loop kept night by night: the share of the tasks that
    came through on their own, the ones a hand had to carry and what the week
    cost. A week with more rescues is a worse week, and a week with nothing
    is a week with nothing (not a rate of zero).

    Local only, like the rest of /api/learning: it says how the loop of the
    owner goes, not what the repository contains.
    """
    from . import trend
    raw = (_qs(handler).get("weeks") or [str(trend.DEFAULT_WEEKS)])[0]
    try:
        weeks = int(raw) if raw.isdigit() else trend.DEFAULT_WEEKS
    except ValueError:
        weeks = trend.DEFAULT_WEEKS
    _send_json(handler, 200, {"ok": True, **trend.weekly_trend(weeks=weeks)})


def _answer_every_method(path: str, gate: Callable | None = None) -> None:
    """Register the methods a path does not have, with a JSON answer.

    The API of the group speaks JSON on every answer: a path that is
    asked with a method it does not have is a 404 of the route (with its
    code), not the plain text of the legacy chain ("not found"), which a
    client cannot read.

    The registration happens at the end of the module, so the route that
    really answers a path always comes first: the registry answers with
    the first route that matches.

    ``gate`` is the door of the group (its own ``_local_only``): a group
    of another module passes its own, so the refusal of a remote request
    says what the group is about.
    """
    for method in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        def handler(h, _method: str = method, _path: str = path, **_kwargs) -> None:
            _err(h, 404, "not_found", f"{_method} {_path} is not an endpoint")
        handler.__name__ = ("no_" + method.lower() + "_"
                            + path.replace("/", "_").replace("<", "").replace(">", "")
                            .replace(".", "_"))
        router.add(method, path, (gate or _local_only)(handler))


# The paths of the group answer JSON on every method (see
# ``_answer_every_method``): the method a path does not have is a 404 of
# the route, not the plain text of the legacy chain.
for _path in (
    "/api/learning/summary",
    "/api/learning/recent-lessons",
    "/api/learning/impact",
    "/api/learning/impact/retire",
    "/api/learning/rules/toggle",
    "/api/learning/observations/approve",
    "/api/learning/observations/dismiss",
    "/api/learning/settings",
    "/api/learning/feedback",
    "/api/learning/feedback/delete",
    "/api/learning/failures",
    "/api/learning/failures/clear",
    "/api/learning/export",
    "/api/learning/ranker",
    "/api/learning/ranker/train",
    "/api/learning/evals",
    "/api/learning/evals-history",
    "/api/learning/metrics",
    "/api/learning/metrics/settings",
    "/api/learning/trend",
    "/api/brain/citation-open",
):
    _answer_every_method(_path)


from . import (
    routes_lessons,  # noqa: E402,F401  (L4: registers /api/learning/lessons*)
    routes_skill_proposals,  # noqa: E402,F401  (L6: registers /api/learning/skills/proposals*)
    routes_skills,  # noqa: E402,F401  (L5: registers /api/learning/skills*)
    routes_skills_from_run,  # noqa: E402,F401  (gap 4 step 1: /api/learning/skills/from-run*)
    routes_skills_url,  # noqa: E402,F401  (gap 3 step 2: /api/learning/skills/import-url*)
)
