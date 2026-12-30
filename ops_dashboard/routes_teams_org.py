"""The teams, the members and the organisation (task #296).

These routes used to live inline in the ``if/elif`` chain of
``ops_dashboard/server.py``: the teams, the members, the chat with a
member, the org chart and the tree of the organisation. They are here
now, on the shared route registry, and they are **strictly typed**:
every field of every body is checked before it is written, every id is
checked before it is asked to the database, and every parameter of the
query is checked before it is used.

Why the move (and why it is not only a move): the inline chain had
real latent 500s, not theoretical ones:

* ``GET /api/hierarchy?root=abc`` did ``int(root)`` without a guard: the
  answer was a ``ValueError`` and a 500 of the server;
* ``POST /api/members`` did ``int(team_id)`` without a guard: a team id
  that was not a number was a 500 of the server;
* ``POST /api/teams`` did ``(data.get("key") or "").strip()``: a key that
  was not a text was an ``AttributeError`` and a 500 of the server;
* the optional fields of a team (``description``, ``color``, ``icon``)
  and of a member (``role``, ``contact``, ``capabilities``, ``model``,
  ``notes``) went to the database as they came: a number went to a text
  column and an object was a 500 of the server;
* an id bigger than the biggest number SQLite can hold was an
  ``OverflowError`` and a 500 of the server;
* the same ``/api/teams`` and ``/api/members`` blocks were written three
  times in the chain of the POST (and twice in the chain of the GET): the
  dead copies were the ones the reader had to skip to find the live one.

The group never answers with a 500 of the server:

* a body that is not JSON, a body that is JSON but not an object, a
  field of the wrong type, a field that is not there and an id that is
  not a number are all a **400** with the reason;
* a row that is not there is a **404**;
* a method a path does not have is a **405** (in JSON, like every other
  answer of the group);
* a failure nobody expected is a **503**: the reason stays in the log of
  the server and the client never sees a traceback.

The answers that carry data keep the shape they had (the rows of a list,
the row of a team, the row of a member with its ``mark``, the tree of the
organisation with its suggestions, the id of a row that was written), so
the dashboard reads them exactly as before.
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

# The biggest body the routes of the group read. A team and a member are
# small: a body bigger than this is not one of them.
MAX_BODY = 256 * 1024

# The biggest number SQLite can hold: an id above it is a bad id, not a row.
_MAX_ID = 2 ** 63 - 1

# The methods of the group that the registry knows about.
_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")

# The fields a team carries (the ones the database lets a client change).
_TEAM_FIELDS = ("name", "description", "type", "color", "icon")

# The fields a member carries. The manager is not one of them: it is
# checked against the tree before it is written (a loop is a 409).
_MEMBER_FIELDS = ("name", "type", "role", "status", "contact", "capabilities",
                  "model", "notes", "level", "team_id")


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
            log.warning("the teams route %s failed", getattr(handler, "path", "?"),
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
    used otherwise. A field that is not there is the default one; a field
    that is null is nothing (the column keeps its null).
    """
    value = data.get(name, default)
    if value is None:
        return None, ""
    if not isinstance(value, str):
        return None, f"{name} must be a string"
    return value, ""


def _manager_of(data: dict) -> tuple[int | None, str]:
    """The manager of a member, checked.

    No manager at all (nothing, an empty text, null) is no manager. A
    manager that is not a number is a 400 ("bad manager_id") and a manager
    that is not a member of the organisation is a 400 too ("manager not
    found"): both were a crash of the server before.
    """
    from . import db

    raw = data.get("manager_id")
    if raw is None or raw == "":
        return None, ""
    manager = _id_of(raw)
    if manager is None:
        return None, "bad manager_id"
    if not db.get_member(manager):
        return None, "manager not found"
    return manager, ""


def _qs(handler: Any) -> dict:
    return parse_qs(urlparse(handler.path).query)


# ── the teams ─────────────────────────────────────────────────────────────

@router.get("/api/teams")
@_guarded
def teams_list(handler: Any) -> None:
    """The teams of the organisation, with the count of their members.

    The teams of the first run are planted here, as they always were: the
    panel of the teams is empty on a fresh install until it is opened.
    """
    from . import db

    db.seed_default_teams()
    _send_json(handler, 200, db.list_teams())


@router.post("/api/teams")
@_guarded
def teams_create(handler: Any) -> None:
    """Write a team.

    The body is ``{"key": ..., "name": ...}`` (both required) and it may
    carry ``description``, ``type``, ``color`` and ``icon``.
    """
    data, error = _body(handler)
    if error:
        _bad_request(handler, error)
        return
    key, error = _text_field(data, "key")
    if error:
        _bad_request(handler, error)
        return
    name, error = _text_field(data, "name")
    if error:
        _bad_request(handler, error)
        return
    key = (key or "").strip()
    name = (name or "").strip()
    if not key or not name:
        _bad_request(handler, "key and name required")
        return
    fields: dict[str, Any] = {}
    for field in ("description", "type", "color", "icon"):
        value, error = _text_field(data, field)
        if error:
            _bad_request(handler, error)
            return
        fields[field] = value
    new_id = handler._teams_create(
        key=key,
        name=name,
        description=fields["description"],
        type=fields["type"] or "mixed",
        color=fields["color"],
        icon=fields["icon"],
    )
    _send_json(handler, 200, {"ok": True, "id": new_id}, compact=True)


@router.get("/api/teams/<team_id>")
@_guarded
def teams_get(handler: Any, team_id: str) -> None:
    """One team, with the members of it (404 when there is none)."""
    from . import db

    tid = _id_of(team_id)
    if tid is None:
        _bad_request(handler, "bad id")
        return
    team = db.get_team(tid)
    if not team:
        _not_found(handler)
        return
    _send_json(handler, 200, team)


@router.put("/api/teams/<team_id>")
@_guarded
def teams_update(handler: Any, team_id: str) -> None:
    """Change a team.

    The body carries the fields to change (``name``, ``description``,
    ``type``, ``color``, ``icon``); the fields it does not carry stay as
    they were. A team that is not there (and a body with nothing to
    change in it) is a 404, as it always was.
    """
    from . import db

    tid = _id_of(team_id)
    if tid is None:
        _bad_request(handler, "bad id")
        return
    data, error = _body(handler)
    if error:
        _bad_request(handler, error)
        return
    fields: dict[str, Any] = {}
    for field in _TEAM_FIELDS:
        if field not in data:
            continue
        value, error = _text_field(data, field)
        if error:
            _bad_request(handler, error)
            return
        fields[field] = value
    if not db.update_team(tid, **fields):
        _not_found(handler)
        return
    _send_json(handler, 200, {"ok": True}, compact=True)


@router.delete("/api/teams/<team_id>")
@_guarded
def teams_delete(handler: Any, team_id: str) -> None:
    """Take a team out of the organisation (404 when there is none)."""
    from . import db

    tid = _id_of(team_id)
    if tid is None:
        _bad_request(handler, "bad id")
        return
    if not db.delete_team(tid):
        _not_found(handler)
        return
    _send_json(handler, 200, {"ok": True}, compact=True)


# ── the members ───────────────────────────────────────────────────────────

@router.get("/api/members")
@_guarded
def members_list(handler: Any) -> None:
    """The members of the organisation, with the mark of their role.

    The mark is what the panel of the agents draws next to the name of
    each one of them.
    """
    from . import db, team_chat

    members = db.list_members()
    for member in members:
        member["mark"] = team_chat.mark_for(member.get("role") or "")
    _send_json(handler, 200, members)


@router.get("/api/members/<member_id>")
@_guarded
def members_get(handler: Any, member_id: str) -> None:
    """One member of the organisation (404 when there is none)."""
    from . import db

    mid = _id_of(member_id)
    if mid is None:
        _bad_request(handler, "bad id")
        return
    member = db.get_member(mid)
    if not member:
        _not_found(handler)
        return
    _send_json(handler, 200, member)


@router.post("/api/members")
@_guarded
def members_create(handler: Any) -> None:
    """Add a member to a team.

    The body is ``{"team_id": ..., "name": ...}`` (both required) and it
    may carry ``type``, ``role``, ``status``, ``contact``,
    ``capabilities``, ``model``, ``notes`` and ``manager_id`` (the agent
    the new one reports to).
    """
    from . import db

    data, error = _body(handler)
    if error:
        _bad_request(handler, error)
        return
    raw_team = data.get("team_id")
    if raw_team is None or raw_team == "":
        _bad_request(handler, "team_id and name required")
        return
    team_id = _id_of(raw_team)
    if team_id is None or team_id <= 0:
        _bad_request(handler, "team_id must be a number")
        return
    name, error = _text_field(data, "name")
    if error:
        _bad_request(handler, error)
        return
    name = (name or "").strip()
    if not name:
        _bad_request(handler, "team_id and name required")
        return
    fields: dict[str, Any] = {}
    for field in ("type", "role", "status", "contact", "capabilities", "model", "notes"):
        value, error = _text_field(data, field)
        if error:
            _bad_request(handler, error)
            return
        fields[field] = value
    manager, error = _manager_of(data)
    if error:
        _bad_request(handler, error)
        return
    # The team is asked for once the body is known to be usable: what the
    # client sent is checked before what it asks for is looked for.
    if not db.get_team(team_id):
        _not_found(handler, "team not found")
        return
    new_id = handler._members_create(
        team_id=team_id,
        name=name,
        type=fields["type"] or "human",
        role=fields["role"],
        status=fields["status"] or "active",
        contact=fields["contact"],
        capabilities=fields["capabilities"],
        model=fields["model"],
        notes=fields["notes"],
        manager_id=manager,
    )
    _send_json(handler, 200, {"ok": True, "id": new_id}, compact=True)


@router.put("/api/members/<member_id>")
@_guarded
def members_update(handler: Any, member_id: str) -> None:
    """Change a member.

    The body carries the fields to change (``name``, ``type``, ``role``,
    ``status``, ``contact``, ``capabilities``, ``model``, ``notes``,
    ``level``, ``team_id``) and, when the reporting line changes, the
    ``manager_id`` of the new manager (null takes the member out of the
    line). A manager that would close a loop is a 409.
    """
    from . import db

    mid = _id_of(member_id)
    if mid is None:
        _bad_request(handler, "bad id")
        return
    data, error = _body(handler)
    if error:
        _bad_request(handler, error)
        return
    if not db.get_member(mid):
        _not_found(handler)
        return
    manager, error = _manager_of(data)
    if error:
        _bad_request(handler, error)
        return
    if "manager_id" in data:
        # A new manager goes through the loop check: dragging a manager onto
        # someone in its own branch used to write A→B→A, and the tree lost both.
        if not db.set_member_manager(mid, manager):
            _error(handler, 409, "that would make a loop")
            return
    fields: dict[str, Any] = {}
    for field in _MEMBER_FIELDS:
        if field not in data:
            continue
        value, error = _text_field(data, field)
        if error:
            _bad_request(handler, error)
            return
        if field == "team_id":
            tid = _id_of(value)
            if tid is None or tid <= 0:
                _bad_request(handler, "team_id must be a number")
                return
            fields[field] = tid
            continue
        fields[field] = value
    if fields and not db.update_member(mid, **fields):
        _not_found(handler)
        return
    _send_json(handler, 200, {"ok": True}, compact=True)


@router.delete("/api/members/<member_id>")
@_guarded
def members_delete(handler: Any, member_id: str) -> None:
    """Take a member out of the organisation (404 when there is none)."""
    from . import db

    mid = _id_of(member_id)
    if mid is None:
        _bad_request(handler, "bad id")
        return
    if not db.delete_member(mid):
        _not_found(handler)
        return
    _send_json(handler, 200, {"ok": True}, compact=True)


@router.post("/api/members/<member_id>/chat")
@_guarded
def members_chat(handler: Any, member_id: str) -> None:
    """The chat with a member (the agent).

    The answer is the one of the agent: the frames of a stream (SSE) when
    the request asks for ``?stream=1``, and a JSON with the text of the
    answer otherwise. The chat itself lives in server.py (the prompt of
    the agent is built there); the route is here, with the rest of the
    group.
    """
    mid = _id_of(member_id)
    if mid is None:
        _bad_request(handler, "bad id")
        return
    handler._member_chat(mid)


@router.post("/api/members/<member_id>/reports")
@_guarded
def members_report(handler: Any, member_id: str) -> None:
    """Add a sub-agent that reports to a member.

    The helper lives in server.py (it writes the row and plants the
    playbook of the role); the route is here, with the rest of the group.
    """
    mid = _id_of(member_id)
    if mid is None:
        _bad_request(handler, "bad id")
        return
    handler._add_report(f"/api/members/{mid}/reports")


# ── the organisation ──────────────────────────────────────────────────────

def _orgchart() -> dict:
    """The chart of the organisation: the projects, their teams and their
    members, with the numbers of the panel.

    The shape is the one the panel of the organisation has always read:
    the statistics, the projects (with the teams of each one) and the
    teams and the members that belong to no project.
    """
    from . import db
    from . import projects as proj_registry

    # Index all members by team
    all_teams = db.list_teams()
    members_by_team: dict[int, list[dict]] = {}
    for t in all_teams:
        members_by_team[t["id"]] = db.list_members(team_id=t["id"])

    # Map each team to a project via team.key (teams seeded as example-team,
    # acme, etc.). If a team key matches a project, attach; otherwise it
    # goes to "orphans".
    proj_by_key = {p.key: p for p in proj_registry.PROJECTS}
    teams_per_project: dict[str, list[dict]] = {}
    orphan_teams: list[dict] = []
    for t in all_teams:
        enriched = dict(t)
        enriched["members"] = members_by_team.get(t["id"], [])
        proj = proj_by_key.get(t["key"])
        if proj:
            teams_per_project.setdefault(proj.key, []).append(enriched)
        else:
            orphan_teams.append(enriched)

    # Build the projects list
    projects_out = []
    for p in proj_registry.PROJECTS:
        teams = teams_per_project.get(p.key, [])
        member_count = sum(len(t["members"]) for t in teams)
        projects_out.append({
            "key": p.key,
            "name": p.name,
            "color": getattr(p, "color", "cyan"),
            "team_count": len(teams),
            "member_count": member_count,
            "teams": teams,
        })

    # Stats
    all_members = [m for ms in members_by_team.values() for m in ms]
    humans = [m for m in all_members if m["type"] == "human"]
    ai_agents = [m for m in all_members if m["type"] == "ai_agent"]
    systems = [m for m in all_members if m["type"] == "system"]
    active = [m for m in all_members if m.get("status") == "active"]
    paused = [m for m in all_members if m.get("status") == "paused"]
    workloads = [m.get("workload") or 0 for m in all_members]
    avg_wl = sum(workloads) / len(workloads) if workloads else 0
    max_wl = max(workloads) if workloads else 0
    return {
        "stats": {
            "total_projects": len(proj_registry.PROJECTS),
            "total_teams": len(all_teams),
            "total_members": len(all_members),
            "humans": len(humans),
            "ai_agents": len(ai_agents),
            "systems": len(systems),
            "active": len(active),
            "paused": len(paused),
            "avg_workload": round(avg_wl, 1),
            "max_workload": max_wl,
        },
        "projects": projects_out,
        "orphans": {"teams": orphan_teams, "members": []},
    }


@router.get("/api/orgchart")
@_guarded
def orgchart(handler: Any) -> None:
    """The chart of the organisation: the projects, their teams, their members."""
    _send_json(handler, 200, _orgchart())


@router.get("/api/hierarchy")
@_guarded
def hierarchy(handler: Any) -> None:
    """The tree of the organisation, with the suggestions of the balance.

    ``?root=`` is the member the tree hangs from: a number, or nothing
    for the whole tree. A root that is not a number is a 400 of the route
    (it used to be a 500 of the server).
    """
    from . import db

    root = query_value(_qs(handler), "root")
    root_id = None
    if root not in (None, ""):
        root_id = _id_of(root)
        if root_id is None:
            _bad_request(handler, "root must be a number")
            return
    tree = db.get_org_tree(root_id=root_id)
    tree["balance_suggestions"] = db.hierarchy_balance_suggestions()
    _send_json(handler, 200, tree)


@router.get("/api/hierarchy/balance-suggestions")
@_guarded
def hierarchy_balance_suggestions(handler: Any) -> None:
    """The suggestions of the balance of the tree, on their own."""
    from . import db

    _send_json(handler, 200, db.hierarchy_balance_suggestions())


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
_answer_other_methods("/api/teams", ("GET", "POST"))
_answer_other_methods("/api/teams/<team_id>", ("GET", "PUT", "DELETE"))
_answer_other_methods("/api/members", ("GET", "POST"))
_answer_other_methods("/api/members/<member_id>", ("GET", "PUT", "DELETE"))
_answer_other_methods("/api/members/<member_id>/chat", ("POST",))
_answer_other_methods("/api/members/<member_id>/reports", ("POST",))
_answer_other_methods("/api/orgchart", ("GET",))
_answer_other_methods("/api/hierarchy", ("GET",))
_answer_other_methods("/api/hierarchy/balance-suggestions", ("GET",))
