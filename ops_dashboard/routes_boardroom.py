"""The Boardroom, out of the monolith (task #36).

One question: *who runs the company?* The Boardroom is the panel of AI
agents the chairman commands — the CEOs, their threads, their autonomy and
the channels they talk to the outside world from. This module is the HTTP
face of that panel, and of the list of todos the panel works through
(``/api/todos``, the agenda of the dashboard).

The group moved here with the same answers, the same status codes and the
same security:

* the reads go through the same gate as before (the machine itself needs
  nothing; anywhere else needs a session) and the origin guard still refuses
  a page of another site to read them;
* the writes keep the session + CSRF gate every write has;
* the inbox is still the chairman's: from outside the machine a caller that
  is not the chairman is refused with 403;
* creating a CEO is still refused (403) to anybody who is neither at the
  machine nor the chairman;
* the starter pack is still not public: ``force`` still demands the
  explicit ``{"confirm": "delete"}`` token before it wipes the panel.

The corners of the old chain are kept on purpose, because a client may
still ask for them:

* an id that is not a number is answered 400 "bad ceo id" (and 400 "bad ceo
  id or channel id" where the old chain said that);
* ``GET /api/boardroom/ceo/chat`` and ``GET /api/boardroom/ceo/events`` are
  not CEOs called "chat" or "events" — the old chain excluded those two
  words from this path — so they are still the plain 404 of the server;
* ``/api/boardroom/autonomy/<id>/<anything>`` is still the autonomy of the
  CEO ``<id>``: the old chain only read the segment after "autonomy" and
  ignored the rest;
* a path under ``/api/boardroom/ceo/`` with six slashes is still the
  channel of a CEO (a POST turns it on or off, a DELETE unbinds it): the old
  chain only counted the slashes and never looked at the segment in the
  middle, and that branch came *before* the one that looked at the end of
  the path;
* the paths under ``/api/boardroom/ceo/`` that end the way one of the
  endpoints ends (a "chat", a "channels/test", a "channels/inbound") are
  still answered by that endpoint, whatever is in between — as long as they
  are not the six-slash shape above, which the old chain took first.

The catch-all at the end of this module is registered AFTER the routes
above it, and it only answers the paths under ``/api/boardroom/ceo/``: the
router matches the first route that fits, so the module that owns
``/api/boardroom/holding-ceo`` (routes_holding_ceo) keeps its own paths.

On top of that, the group never answers with the traceback of the server
(task #124). Whatever a request carries — a body that is not an object, a
field of the wrong shape, an id that is not a number, an id too big for the
database — the answer of the group is a status and a body of its own:

* a body that is not a JSON object is refused with 400 "body must be an
  object", and nothing is written;
* a field that should be a text but is not reads as an empty one, so the
  route refuses it with the answer it already had;
* an id that is not a number, or one too big for a row of the database, is a
  bad id (400), never a crash of the server.
"""
from __future__ import annotations

import json
import time
from typing import Any
from urllib.parse import parse_qs, urlparse

from . import boardroom as _boardroom
from . import ceo_channels as _cc
from . import db
from .routing import router


def _json(obj) -> str:
    """The JSON of the old chain: indented, and never a surprise."""
    return json.dumps(obj, ensure_ascii=False, default=str, indent=2)


def _qs(handler) -> dict:
    """The query string of the request, read the way the old chain read it."""
    return parse_qs(urlparse(handler.path).query)


def _object_body(handler) -> dict | None:
    """The JSON body of the request, or None when it is not an object.

    A body that cannot be read reads as an empty object, exactly as the old
    chain read it. A body that is a list, a text, a number or null is not
    something the group can read at all: the route answers 400 and nothing
    is written.
    """
    try:
        data = handler._read_json()
    except Exception:
        return {}
    return data if isinstance(data, dict) else None


def _not_found(handler) -> None:
    """The 404 of the old chain for a path that is not one of ours."""
    handler._send(404, b"not found")


# The biggest number the database can hold: an id bigger than that is not an
# id of a row, it is a bad id (and SQLite would raise on it).
_MAX_ID = 2 ** 63 - 1


def _int_or_none(raw: Any) -> int | None:
    """The value as a number the database can hold, or None.

    None means two things, and both are the same thing for the caller: the
    value is not a number at all, or it is a number too big (or too small)
    for a row of the database. A number that does not fit is a bad id, not a
    crash of the server.
    """
    try:
        number = int(raw)
    except (TypeError, ValueError):
        return None
    if number < -_MAX_ID - 1 or number > _MAX_ID:
        return None
    return number


def _text(raw: Any) -> str:
    """The value as a trimmed text.

    A value that is not a text (a number, a list, a dict) is not a text at
    all: it reads as an empty one, so the route refuses it with its own
    answer instead of crashing on it.
    """
    return raw.strip() if isinstance(raw, str) else ""


def _ceo_id(handler, raw: Any) -> int | None:
    """The id of the CEO, or the answer of the old chain (400 "bad ceo id").

    Returns None when the id is not a number — or not a number the database
    can hold: the answer has already been sent, so the caller only has to
    stop.
    """
    cid = _int_or_none(raw)
    if cid is None:
        handler._send(400, b'{"error":"bad ceo id"}', "application/json")
        return None
    return cid


def _ids(handler, raw_ceo: Any, raw_channel: Any) -> tuple[int, int] | None:
    """The id of the CEO and the id of its channel, read together.

    The old chain read them together, so a wrong one is the same 400:
    "bad ceo id or channel id". None means the answer has already been sent.
    """
    cid = _int_or_none(raw_ceo)
    chid = _int_or_none(raw_channel)
    if cid is None or chid is None:
        handler._send(400, b'{"error":"bad ceo id or channel id"}', "application/json")
        return None
    return cid, chid


# ── the panel: the inbox, the recap, the vault ───────────────────────────

@router.get("/api/boardroom/inbox")
def boardroom_inbox(handler) -> None:
    """GET /api/boardroom/inbox — the panel: what waits for the chairman.

    From outside the machine only the chairman may read it.
    """
    user = handler._current_user()
    ok, err = _boardroom.require_chairman(user if user else {"is_admin": 1, "is_chairman": 1})
    if not ok and not handler._is_local():
        handler._send(403, json.dumps({"error": err}).encode(), "application/json"); return
    handler._send(200, json.dumps(_boardroom.inbox(), default=str).encode(), "application/json")


@router.get("/api/boardroom/recap")
def boardroom_recap(handler) -> None:
    """GET /api/boardroom/recap — the recap of the panel."""
    handler._send(200, json.dumps(_boardroom.recap(), default=str).encode(), "application/json")


@router.get("/api/boardroom/recap/refresh")
def boardroom_recap_refresh_get(handler) -> None:
    """GET /api/boardroom/recap/refresh — regenerate the Holding CEO
    synthesis (bypasses the cache)."""
    _recap_refresh(handler)


@router.post("/api/boardroom/recap/refresh")
def boardroom_recap_refresh_post(handler) -> None:
    """POST /api/boardroom/recap/refresh — the same answer as the GET above."""
    _recap_refresh(handler)


def _recap_refresh(handler) -> None:
    """Force-regenerate the Holding CEO synthesis (bypass cache)."""
    payload = _boardroom._recap_payload()
    synthesis = _boardroom.recap_synthesis(payload, force=True)
    handler._send(200, json.dumps({"synthesis": synthesis, "regenerated_at": int(time.time())}, default=str).encode(), "application/json")


@router.get("/api/boardroom/vault")
def boardroom_vault(handler) -> None:
    """GET /api/boardroom/vault — the vault of the panel: what the agents
    filed, filtered by kind, by member and by time."""
    qs = _qs(handler)
    kind = (qs.get("kind") or [None])[0]
    # A filter that is not a number the database can hold is no filter: the
    # old chain read the filters with a guard, and a number too big for a row
    # is a bad filter too.
    mid = _int_or_none((qs.get("member_id") or ["0"])[0]) or None
    since = _int_or_none((qs.get("since") or ["0"])[0]) or None
    items = _boardroom.vault_feed(limit=100, kind=kind, member_id=mid, since=since)
    kinds = _boardroom.vault_kinds()
    handler._send(200, json.dumps({"items": items, "kinds": kinds, "filters": {"kind": kind, "member_id": mid, "since": since}}, default=str).encode(), "application/json")


@router.get("/api/boardroom/directory")
def boardroom_directory(handler) -> None:
    """GET /api/boardroom/directory — the directory of the panel."""
    handler._send(200, json.dumps(_boardroom.directory(), default=str).encode(), "application/json")


@router.get("/api/boardroom/portfolio")
def boardroom_portfolio(handler) -> None:
    """GET /api/boardroom/portfolio — the portfolio of the panel."""
    handler._send(200, json.dumps(_boardroom.portfolio(), default=str).encode(), "application/json")


@router.get("/api/boardroom/goals")
def boardroom_goals(handler) -> None:
    """GET /api/boardroom/goals?project=KEY — the goals of a business and
    where each one stands (all the goals when no project is given)."""
    from . import business_goals as _goals
    key = ((_qs(handler).get("project") or [""])[0] or "").strip()
    goals = _goals.progress(key) if key else _goals.list_goals()
    handler._send(200, json.dumps({"project": key or None, "goals": goals,
                                   "metrics": _goals.METRICS}).encode(), "application/json")


@router.post("/api/boardroom/goals")
def boardroom_goals_set(handler) -> None:
    """POST /api/boardroom/goals — set the goal of a business for a metric.

    Body: {project, metric, target}. A ``target`` of null removes the goal.
    From outside the machine only the chairman may change it.
    """
    from . import business_goals as _goals
    user = handler._current_user()
    ok, err = _boardroom.require_chairman(user if user else {"is_admin": 1, "is_chairman": 1})
    if not ok and not handler._is_local():
        handler._send(403, json.dumps({"error": err}).encode(), "application/json"); return
    body = _object_body(handler)
    if body is None:
        handler._send(400, b'{"error":"the body must be an object"}', "application/json"); return
    key = str(body.get("project") or "").strip()
    metric = str(body.get("metric") or "")
    target = body.get("target")
    if not key:
        handler._send(400, b'{"error":"project is required"}', "application/json"); return
    if metric not in _goals.METRICS:
        handler._send(400, json.dumps({"error": "unknown metric " + repr(metric)}).encode(),
                      "application/json"); return
    result: dict[str, Any]
    try:
        if target is None:
            result = {"removed": _goals.remove_goal(key, metric)}
        else:
            result = {"goal": _goals.set_goal(key, metric, target)}
    except ValueError as e:
        handler._send(400, json.dumps({"error": str(e)}).encode(), "application/json"); return
    result["goals"] = _goals.progress(key)
    handler._send(200, json.dumps(result).encode(), "application/json")


@router.post("/api/boardroom/goals/plan")
def boardroom_goals_plan(handler) -> None:
    """POST /api/boardroom/goals/plan — turn the goals a business is behind on into tasks.

    Body: {project}. One queued task per role for each goal that is behind
    and has no open task for that role yet; nothing is run. From outside the
    machine only the chairman may ask for it.
    """
    from . import business_goals as _goals
    user = handler._current_user()
    ok, err = _boardroom.require_chairman(user if user else {"is_admin": 1, "is_chairman": 1})
    if not ok and not handler._is_local():
        handler._send(403, json.dumps({"error": err}).encode(), "application/json"); return
    body = _object_body(handler)
    if body is None:
        handler._send(400, b'{"error":"the body must be an object"}', "application/json"); return
    key = str(body.get("project") or "").strip()
    if not key:
        handler._send(400, b'{"error":"project is required"}', "application/json"); return
    created = _goals.plan_work(key)
    handler._send(200, json.dumps({"project": key, "created": created,
                                   "goals": _goals.progress(key)}).encode(), "application/json")


@router.post("/api/boardroom/businesses")
def boardroom_add_business(handler) -> None:
    """POST /api/boardroom/businesses — add a business to the portfolio.

    Body: {name, site?}. The key comes from the name. The site, when there is
    one, is watched like the other sites of the business and shows under its
    name. From outside the machine only the chairman may add one.
    """
    from . import projects as _projects
    user = handler._current_user()
    ok, err = _boardroom.require_chairman(user if user else {"is_admin": 1, "is_chairman": 1})
    if not ok and not handler._is_local():
        handler._send(403, json.dumps({"error": err}).encode(), "application/json"); return
    body = _object_body(handler)
    if body is None:
        handler._send(400, b'{"error":"the body must be an object"}', "application/json"); return
    site = _text(body.get("site"))
    if site and "://" not in site:
        site = "https://" + site
    if site and (len(site) > 300 or any(c.isspace() for c in site) or not urlparse(site).netloc
                 or urlparse(site).scheme not in ("http", "https")):
        handler._send(400, b'{"error":"the site must be a web address"}', "application/json"); return
    try:
        project = _projects.add_business(_text(body.get("name")))
    except ValueError as e:
        handler._send(400, json.dumps({"error": str(e)}).encode(), "application/json"); return
    if site:
        from .indexers import live_urls
        live_urls.upsert_url(f"{project.key} site", site, project=project.key, kind="marketing")
    handler._send(200, json.dumps({"ok": True, "business": {"key": project.key, "name": project.name,
                                                             "site": site or None}}).encode(),
                  "application/json")


@router.get("/api/boardroom/tools")
def boardroom_tools(handler) -> None:
    """GET /api/boardroom/tools — every tool a CEO may be given."""
    handler._send(200, json.dumps({"tools": _boardroom.all_tool_catalog()}).encode(), "application/json")


@router.get("/api/boardroom/tools/suggest")
def boardroom_tools_suggest(handler) -> None:
    """GET /api/boardroom/tools/suggest — the tools a project would want."""
    slug = (_qs(handler).get("slug") or [""])[0]
    handler._send(200, json.dumps({"tools": _boardroom.suggest_tools_for_project(slug)}).encode(), "application/json")


@router.get("/api/boardroom/summary")
def boardroom_summary(handler) -> None:
    """GET /api/boardroom/summary — the counters of the activity-bar badge."""
    inbox_data = _boardroom.inbox()
    blocked = sum(1 for c in inbox_data["items"] if c["status"] == "blocked")
    waiting = sum(1 for c in inbox_data["items"] if c["status"] == "waiting")
    dormant = sum(1 for c in inbox_data["items"] if c["status"] == "dormant")
    handler._send(200, json.dumps({
        "ceos_total": len(inbox_data["items"]),
        "blocked": blocked,
        "waiting": waiting,
        "dormant": dormant,
    }).encode(), "application/json")


@router.get("/api/boardroom/starter-pack")
def boardroom_starter_pack(handler) -> None:
    """GET /api/boardroom/starter-pack — the curated set of CEOs that ship
    with a fresh install."""
    from .seed_agents import STARTER_PACK
    handler._send(200, json.dumps({"items": STARTER_PACK}).encode(), "application/json")


# ── one CEO: its thread, its channels, its autonomy ──────────────────────

@router.get("/api/boardroom/ceo/<ceo_id>")
def boardroom_ceo_detail(handler, ceo_id) -> None:
    """GET /api/boardroom/ceo/<id> — one CEO: its thread, its tools, its
    state."""
    # The old chain excluded two words from this path ("chat" and "events"):
    # they are the other endpoints, not a CEO called "chat" or "events".
    if ceo_id in ("chat", "events"):
        _not_found(handler); return
    cid = _ceo_id(handler, ceo_id)
    if cid is None: return
    data = _boardroom.ceo_detail(cid)
    if not data:
        handler._send(404, b'{"error":"not found"}', "application/json"); return
    handler._send(200, json.dumps(data, default=str).encode(), "application/json")


@router.get("/api/boardroom/ceo/<ceo_id>/channels")
def boardroom_ceo_channels(handler, ceo_id) -> None:
    """GET /api/boardroom/ceo/<id>/channels — the channels bound to a CEO."""
    cid = _ceo_id(handler, ceo_id)
    if cid is None: return
    handler._send(200, json.dumps({"items": _cc.list_channels(cid)}, default=str).encode(), "application/json")


@router.get("/api/boardroom/ceo/<ceo_id>/channels/stats")
def boardroom_ceo_channels_stats(handler, ceo_id) -> None:
    """GET /api/boardroom/ceo/<id>/channels/stats — how many channels a CEO
    has, how many of them are on, and how many per platform."""
    cid = _ceo_id(handler, ceo_id)
    if cid is None: return
    chs = _cc.list_channels(cid)
    handler._send(200, json.dumps({
        "ceo_id": cid,
        "total": len(chs),
        "enabled": sum(1 for c in chs if c["enabled"]),
        "by_platform": {p: sum(1 for c in chs if c["platform"] == p) for p in ("telegram", "discord", "slack")},
    }).encode(), "application/json")


@router.get("/api/boardroom/ceo/<ceo_id>/events")
def boardroom_ceo_events(handler, ceo_id) -> None:
    """GET /api/boardroom/ceo/<id>/events — Server-Sent Events stream of the
    new messages (role=ceo or role=system) since the connection opens.
    The from_id query param lets the client resume from a known position."""
    cid = _ceo_id(handler, ceo_id)
    if cid is None: return
    from_id = _int_or_none((_qs(handler).get("from_id") or ["0"])[0]) or 0
    _ceo_stream(handler, cid, from_id=from_id)


@router.get("/api/boardroom/autonomy/<rest...>")
def boardroom_autonomy(handler, rest) -> None:
    """GET /api/boardroom/autonomy/<id> — the autonomy of one CEO.

    The old chain only read the segment after "autonomy" and ignored the
    rest of the path, so the tail is part of the pattern here.
    """
    cid = _ceo_id(handler, rest.split("/")[0] if rest else "")
    if cid is None: return
    data = _boardroom.get_autonomy(cid)
    if not data:
        handler._send(404, b'{"error":"not found"}', "application/json"); return
    handler._send(200, json.dumps(data, default=str).encode(), "application/json")


# ── the agenda of the panel: the todos ───────────────────────────────────

@router.get("/api/todos")
def todos_list(handler) -> None:
    """GET /api/todos — the todos of the projects, the open ones by default.

    The number of todos read ("n") is read with a guard: a number that is
    not a number (or one too big for the database) is a clean 400, not the
    generic 500 of the server.
    """
    qs = _qs(handler)
    project = qs.get("project", [None])[0]
    only_open = qs.get("all", [None])[0] is None
    limit = _int_or_none((qs.get("n") or ["80"])[0])
    if limit is None or limit < 0:
        handler._send(400, b'{"error":"bad n"}', "application/json"); return
    rows = db.list_todos(project=project, only_open=only_open, limit=limit)
    handler._send(200, _json([dict(r) for r in rows]).encode(), "application/json")


# ── the channels of a CEO ────────────────────────────────────────────────

@router.post("/api/boardroom/ceo/<ceo_id>/channels")
def boardroom_bind_channel(handler, ceo_id) -> None:
    """POST /api/boardroom/ceo/<id>/channels — bind a channel to a CEO.

    Body: {platform, target_id, target_name?, direction?}.
    """
    cid = _ceo_id(handler, ceo_id)
    if cid is None: return
    payload = _object_body(handler)
    if payload is None:
        handler._send(400, b'{"error":"body must be an object"}', "application/json"); return
    platform = _text(payload.get("platform"))
    target_id = _text(payload.get("target_id"))
    target_name = _text(payload.get("target_name")) or None
    direction = _text(payload.get("direction")) or "both"
    if not platform or not target_id:
        handler._send(400, b'{"error":"platform and target_id required"}', "application/json"); return
    out = _cc.bind_channel(cid, platform, target_id, target_name, direction)
    status = 200 if out.get("ok") else 400
    handler._send(status, json.dumps(out, default=str).encode(), "application/json")


@router.post("/api/boardroom/ceo/<ceo_id>/channels/test")
def boardroom_test_channel(handler, ceo_id) -> None:
    """POST /api/boardroom/ceo/<id>/channels/test — send a test message from
    the CEO to all its bound outbound channels."""
    cid = _ceo_id(handler, ceo_id)
    if cid is None: return
    payload = _object_body(handler)
    if payload is None:
        handler._send(400, b'{"error":"body must be an object"}', "application/json"); return
    text = _text(payload.get("text")) or "👋 test from ConductLoop"
    handler._send(200, json.dumps(_cc.publish_outbound(cid, text, kind="test"), default=str).encode(), "application/json")


@router.post("/api/boardroom/ceo/<ceo_id>/channels/inbound")
def boardroom_inbound_channel(handler, ceo_id) -> None:
    """POST /api/boardroom/ceo/<id>/channels/inbound — a message arrived from a
    bound channel: it is routed to the CEO thread as a chairman message."""
    cid = _ceo_id(handler, ceo_id)
    if cid is None: return
    payload = _object_body(handler)
    if payload is None:
        handler._send(400, b'{"error":"body must be an object"}', "application/json"); return
    platform = _text(payload.get("platform"))
    target_id = str(payload.get("target_id") or "")
    text = _text(payload.get("text"))
    author = _text(payload.get("author")) or None
    if not platform or not target_id or not text:
        handler._send(400, b'{"error":"platform, target_id, text required"}', "application/json"); return
    body = f"[{author}] {text}" if author else text
    msg = _boardroom.append_ceo_message(cid, None, "chairman", body)
    handler._send(200, json.dumps({"ok": True, "appended": msg}, default=str).encode(), "application/json")


@router.post("/api/boardroom/ceo/<ceo_id>/channels/<channel_id>")
def boardroom_toggle_channel(handler, ceo_id, channel_id) -> None:
    """POST /api/boardroom/ceo/<id>/channels/<channel_id> — turn a bound
    channel on or off.

    Body: {enabled?}. The id of the CEO and the id of the channel are read
    together, as the old chain read them: a wrong one is the same 400.
    """
    ids = _ids(handler, ceo_id, channel_id)
    if ids is None: return
    cid, chid = ids
    payload = _object_body(handler)
    if payload is None:
        handler._send(400, b'{"error":"body must be an object"}', "application/json"); return
    out = _cc.toggle_channel(chid, bool(payload.get("enabled", True)), ceo_id=cid)
    status = 200 if out.get("ok") else 400
    handler._send(status, json.dumps(out).encode(), "application/json")


@router.post("/api/boardroom/ceo/<ceo_id>/<mid>/<channel_id>")
def boardroom_toggle_channel_loose(handler, ceo_id, mid, channel_id) -> None:
    """The old chain counted the slashes and never looked at the middle
    segment: any path with six slashes under /api/boardroom/ceo/ toggled the
    channel of its last segment. It is kept, so a client that learned that
    shape still gets the same answer.

    Registered after the route above, so the documented path is answered by
    it: the router calls the first route that fits.
    """
    boardroom_toggle_channel(handler, ceo_id, channel_id)


@router.delete("/api/boardroom/ceo/<ceo_id>/channels/<channel_id>")
def boardroom_unbind_channel(handler, ceo_id, channel_id) -> None:
    """DELETE /api/boardroom/ceo/<id>/channels/<channel_id> — unbind a
    channel from a CEO."""
    ids = _ids(handler, ceo_id, channel_id)
    if ids is None: return
    cid, chid = ids
    out = _cc.unbind_channel(chid, ceo_id=cid)
    status = 200 if out.get("ok") else 404
    handler._send(status, json.dumps(out).encode(), "application/json")


@router.delete("/api/boardroom/ceo/<ceo_id>/<mid>/<channel_id>")
def boardroom_unbind_channel_loose(handler, ceo_id, mid, channel_id) -> None:
    """The old chain did not check that the middle segment said "channels":
    any path with six slashes under /api/boardroom/ceo/ unbound the channel
    of the last segment (the middle one was ignored). It is kept, so a client
    that learned that shape still gets the same answer.

    Registered after the route above, so the documented path is answered by
    it: the router calls the first route that fits.
    """
    boardroom_unbind_channel(handler, ceo_id, channel_id)


@router.post("/api/boardroom/channels/route-inbound")
def boardroom_route_inbound(handler) -> None:
    """POST /api/boardroom/channels/route-inbound — the multi-CEO inbound
    router (called by the Telegram/Discord webhooks)."""
    payload = _object_body(handler)
    if payload is None:
        handler._send(400, b'{"error":"body must be an object"}', "application/json"); return
    platform = _text(payload.get("platform"))
    target_id = str(payload.get("target_id") or "")
    text = _text(payload.get("text"))
    author = _text(payload.get("author")) or None
    if not platform or not target_id or not text:
        handler._send(400, b'{"error":"platform, target_id, text required"}', "application/json"); return
    out = _cc.route_inbound(platform, target_id, text, author)
    handler._send(200, json.dumps(out, default=str).encode(), "application/json")


@router.post("/api/boardroom/channels/stats")
def boardroom_channels_stats(handler) -> None:
    """POST /api/boardroom/channels/stats — the stats of every channel."""
    handler._send(200, json.dumps(_cc.stats()).encode(), "application/json")


# ── the writes of the panel ──────────────────────────────────────────────

@router.post("/api/boardroom/seed-starter")
def boardroom_seed_starter(handler) -> None:
    """POST /api/boardroom/seed-starter — idempotent seed of the curated CEO
    starter pack.

    Pass {"force": true} to wipe the non-Holding CEOs first; that needs the
    explicit {"confirm": "delete"} token too, because it deletes rows.
    """
    payload = _object_body(handler)
    if payload is None:
        handler._send(400, b'{"error":"body must be an object"}', "application/json"); return
    force = bool(payload.get("force"))
    if force and payload.get("confirm") != "delete":
        # force wipes every non-Holding CEO/VP/director: demand an
        # explicit confirmation token, not just a boolean.
        handler._send(400, json.dumps({
            "ok": False, "error": "confirmation_required", "code": "confirmation_required",
            "message": 'force deletes existing AI CEOs; send {"force": true, "confirm": "delete"}',
        }).encode(), "application/json"); return
    from .seed_agents import seed_starter_pack
    with db.get_connection() as conn:
        if force:
            conn.execute("""
                DELETE FROM team_members WHERE type='ai_agent'
                AND level IN ('ceo','vp','director')
                AND id NOT IN (SELECT id FROM team_members WHERE manager_id IS NULL)
            """)
        summary = seed_starter_pack(
            conn,
            chairman_user_id=(handler._current_user() or {}).get("id", 0) or 0,
        )
        conn.commit()
    handler._send(200, json.dumps(summary, default=str).encode(), "application/json")


@router.post("/api/boardroom/create")
def boardroom_create(handler) -> None:
    """POST /api/boardroom/create — the wizard (Identity → Tools → Autonomy).

    Body: {name, project_slug, persona_summary, tier, maturity, tools[]}.
    Returns the new CEO row (with id). Persists the audit decision.
    """
    user = handler._current_user()
    if not handler._is_local():
        ok, err = _boardroom.require_chairman(user)
        if not ok:
            handler._send(403, json.dumps({"error": err}).encode(), "application/json"); return
    payload = _object_body(handler)
    if payload is None:
        handler._send(400, json.dumps({"error": "body must be an object"}).encode(), "application/json"); return
    name = _text(payload.get("name"))
    if not name:
        handler._send(400, json.dumps({"error": "name required"}).encode(), "application/json"); return
    tier = payload.get("tier")
    if tier is None or tier == "":
        tier = 2
    else:
        tier = _int_or_none(tier)
        if tier is None:
            handler._send(400, json.dumps({"error": "bad tier"}).encode(), "application/json"); return
    tools = payload.get("tools")
    if tools is None:
        tools = []
    elif not isinstance(tools, list):
        handler._send(400, json.dumps({"error": "tools must be a list"}).encode(), "application/json"); return
    else:
        tools = [t for t in tools if isinstance(t, str)]
    try:
        ceo = _boardroom.create_ceo(
            name=name,
            project_slug=_text(payload.get("project_slug")) or None,
            persona_summary=_text(payload.get("persona_summary")),
            tier=tier,
            maturity=_text(payload.get("maturity")) or "traction",
            tools=tools,
            chairman_user_id=user["id"] if user else None,
        )
        handler._send(200, json.dumps({"ok": True, "ceo": ceo}, default=str).encode(), "application/json")
    except ValueError as e:
        handler._send(400, json.dumps({"error": str(e)}).encode(), "application/json")
    except Exception as e:
        # A real failure of the server: the traceback goes to the log, the
        # answer does not carry it.
        handler._send_500(e, "boardroom create")


@router.post("/api/boardroom/ceo/<ceo_id>/chat")
def boardroom_chat(handler, ceo_id) -> None:
    """POST /api/boardroom/ceo/<id>/chat — the chairman sends a message to a
    CEO thread.

    Body: {content}. Returns 202 immediately with the persisted chairman
    row; a background LLM call writes the CEO reply under role='ceo'.
    """
    cid = _ceo_id(handler, ceo_id)
    if cid is None: return
    payload = _object_body(handler)
    if payload is None:
        handler._send(400, b'{"error":"body must be an object"}', "application/json"); return
    content = _text(payload.get("content"))
    if not content:
        handler._send(400, b'{"error":"content required"}', "application/json"); return
    user = handler._current_user()
    # Verify the CEO exists before writing (don't leak 500 instead of 404).
    with db.get_connection() as conn:
        row = conn.execute("SELECT id FROM team_members WHERE id = ? AND is_ceo = 1", (cid,)).fetchone()
    if not row:
        handler._send(404, json.dumps({"error": "ceo not found"}).encode(), "application/json"); return
    try:
        msg = _boardroom.append_ceo_message(cid, user["id"] if user else None, "chairman", content)
        # Spawn background LLM call so the CEO auto-replies.
        _boardroom.spawn_ceo_reply(cid, msg["id"])
        # 202 Accepted: chairman row persisted, CEO reply coming async.
        handler._send(202, json.dumps({
            "ok": True,
            "message": msg,
            "status": "thinking",
            "note": "ceo reply is being generated in the background — refresh the thread in a few seconds",
        }, default=str).encode(), "application/json")
    except Exception as e:
        # A real failure of the server: the traceback goes to the log, the
        # answer does not carry it.
        handler._send_500(e, "boardroom chat")


@router.put("/api/boardroom/autonomy/<rest...>")
def boardroom_set_autonomy(handler, rest) -> None:
    """PUT /api/boardroom/autonomy/<id> — save the autonomy config of a CEO.

    Body: {default_tier, maturity_stage, per_action, require_chairman}.
    Persists an audit decision row.
    """
    cid = _int_or_none(rest.split("/")[0] if rest else "")
    if cid is None:
        handler._send(400, b'{"error":"bad ceo id"}', "application/json"); return
    payload = _object_body(handler)
    if payload is None:
        handler._send(400, b'{"error":"body must be an object"}', "application/json"); return
    tier = payload.get("default_tier")
    if tier is None or tier == "":
        tier = 2
    else:
        tier = _int_or_none(tier)
        if tier is None:
            handler._send(400, b'{"error":"bad tier"}', "application/json"); return
    require_chairman = payload.get("require_chairman")
    if require_chairman is None or require_chairman == "":
        require_chairman = 0
    else:
        require_chairman = _int_or_none(require_chairman)
        if require_chairman is None:
            handler._send(400, b'{"error":"bad require_chairman"}', "application/json"); return
    user = handler._current_user()
    try:
        maturity = _text(payload.get("maturity_stage")) or "traction"
        # The per-action map is stored as a JSON text: a map that is not a map
        # (a list, a number, a text that is not JSON) is an empty map.
        per_action = payload.get("per_action")
        per_action_obj: Any = {}
        if isinstance(per_action, dict):
            per_action_obj = per_action
        elif isinstance(per_action, str):
            try:
                loaded = json.loads(per_action)
            except ValueError:
                loaded = None
            if isinstance(loaded, dict):
                per_action_obj = loaded
        per_action = json.dumps(per_action_obj)
        now = int(time.time())
        with db.get_connection() as conn:
            exists = conn.execute(
                "SELECT name FROM team_members WHERE id = ? AND is_ceo = 1", (cid,)
            ).fetchone()
            if not exists:
                handler._send(404, json.dumps({"error": "ceo not found"}).encode(), "application/json"); return
            cur = conn.execute(
                "SELECT 1 FROM autonomy_config WHERE member_id = ?", (cid,)
            ).fetchone()
            if cur:
                conn.execute(
                    "UPDATE autonomy_config SET default_tier=?, maturity_stage=?, per_action=?, require_chairman=?, updated_at=? "
                    "WHERE member_id = ?",
                    (tier, maturity, per_action, require_chairman, now, cid),
                )
            else:
                conn.execute(
                    "INSERT INTO autonomy_config (member_id, default_tier, maturity_stage, per_action, require_chairman, updated_at) "
                    "VALUES (?,?,?,?,?,?)",
                    (cid, tier, maturity, per_action, require_chairman, now),
                )
            ceo_name = conn.execute("SELECT name FROM team_members WHERE id=?", (cid,)).fetchone()
            ceo_name_str = ceo_name["name"] if ceo_name else f"#{cid}"
            # Fall back to the configured chairman when no session — keeps the
            # audit log populated in local dev too.
            audit_uid = (user.get("id") if (user and user.get("id")) else None)
            if audit_uid is None:
                settings_row = conn.execute(
                    "SELECT chairman_user_id FROM boardroom_settings WHERE id = 1"
                ).fetchone()
                audit_uid = settings_row["chairman_user_id"] if settings_row else None
            if audit_uid:
                conn.execute(
                    "INSERT INTO boardroom_decisions (user_id, member_id, kind, title, body, created_at) "
                    "VALUES (?, ?, 'autonomy_changed', ?, ?, ?)",
                    (
                        audit_uid, cid,
                        f"Autonomy updated: {ceo_name_str}",
                        json.dumps({"tier": tier, "maturity": maturity, "per_action_count": len(per_action_obj)}),
                        now,
                    ),
                )
            conn.commit()
        handler._send(200, json.dumps({"ok": True, "member_id": cid}).encode(), "application/json")
    except Exception as e:
        # A real failure of the server: the traceback goes to the log, the
        # answer does not carry it.
        handler._send_500(e, "boardroom autonomy")


# ── the corners of the old chain ─────────────────────────────────────────

@router.post("/api/boardroom/ceo/<ceo_id>/<rest...>")
def boardroom_ceo_tail(handler, ceo_id, rest) -> None:
    """The paths under /api/boardroom/ceo/ that end the way one of the
    endpoints ends, whatever is in between.

    The old chain answered them with the same three endpoints (a chat, a
    channels/test, a channels/inbound); the router cannot say "ends with",
    so the tail is matched here instead.

    The six-slash shape (a channel of a CEO) does not come here: it was
    answered before this rule in the old chain, and the route that answers
    it is registered before this one.
    """
    tail = rest.rsplit("/", 1)[-1]
    if tail == "chat":
        boardroom_chat(handler, ceo_id); return
    if tail == "test" and rest.endswith("/channels/test"):
        boardroom_test_channel(handler, ceo_id); return
    if tail == "inbound" and rest.endswith("/channels/inbound"):
        boardroom_inbound_channel(handler, ceo_id); return
    _not_found(handler)


# ── the live stream of a thread ──────────────────────────────────────────

def _ceo_stream(handler, ceo_id: int, from_id: int = 0) -> None:
    """Server-Sent Events for live CEO replies.

    Polls ceo_messages every 1s; emits a data event with the new row payload
    when role != 'chairman' (i.e. ceo / system). Sends a heartbeat ping every
    15s so proxies don't time out the connection. Closes on 90s idle or when
    the client disconnects.
    """
    with db.get_connection() as conn:
        row = conn.execute("SELECT id, name FROM team_members WHERE id = ? AND is_ceo = 1", (ceo_id,)).fetchone()
    if not row:
        handler._send(404, b'{"error":"ceo not found"}', "application/json"); return
    # Write SSE response headers
    try:
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.send_header("Cache-Control", "no-cache, no-transform")
        handler.send_header("Connection", "keep-alive")
        handler.send_header("X-Accel-Buffering", "no")  # nginx hint
        handler.end_headers()
    except Exception:
        return
    last_id = from_id
    last_ping = time.time()
    start = time.time()
    conn = db.get_connection()
    try:
        while True:
            if time.time() - start > 600:
                # Hard cap 10 min to avoid zombie connections
                break
            # Poll for new messages
            rows = conn.execute(
                "SELECT id, role, content, created_at, user_id FROM ceo_messages "
                "WHERE member_id = ? AND id > ? AND role != 'chairman' "
                "ORDER BY id ASC LIMIT 5",
                (ceo_id, last_id),
            ).fetchall()
            for r in rows:
                last_id = max(last_id, int(r["id"]))
                payload = json.dumps(dict(r), default=str)
                msg = f"event: message\ndata: {payload}\n\n"
                try: handler.wfile.write(msg.encode("utf-8"))
                except Exception: return
                try: handler.wfile.flush()
                except Exception: return
            # Heartbeat
            if time.time() - last_ping > 15:
                try:
                    handler.wfile.write(b": heartbeat\n\n")
                    handler.wfile.flush()
                except Exception: return
                last_ping = time.time()
            # Cooperative shutdown check (peer closed)
            if hasattr(handler, "wfile") and handler.wfile.closed:
                return
            time.sleep(1.0)
    finally:
        try: conn.close()
        except Exception: pass
