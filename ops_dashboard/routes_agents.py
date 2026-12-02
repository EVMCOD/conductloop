"""The agents group, out of the monolith (task #31).

One question: *what are the agents doing?* An agent is a member of the org
(the row of ``team_members`` with ``type='ai_agent'``), and this group is
everything the product does with them:

* the agents themselves — ``GET /api/agents`` (the list of them) and
  ``GET /api/agents/<id>`` (the same row as ``/api/members/<id>``);
* what it remembers — ``/memory`` — and what wakes it up — ``/triggers``;
* what it did — ``/logs``, ``/activity`` and the two live streams;
* the tools bound to it — ``/tools``;
* the two local-only writes: create an agent (``/create``) and run one now
  (``/run``).

The group moved here with the same answers, the same status codes and the
same security:

* the GETs go through the same gate as before (the machine itself needs
  nothing; anywhere else needs a session) and the origin guard still refuses
  a page of another site to read them;
* the writes keep the session + CSRF gate every write has, and the two
  local-only ones (``/create`` and ``/run``) still refuse anybody who is not
  at the machine — they spend the provider's tokens;
* the memory of an agent is still only writable by its own owner: a
  ``PUT /api/agents/A/memory/<B's id>`` is still a 404, not a write into
  another agent's head (the fix of 2026-10-23).

Three corners of the old chain are kept on purpose, because a client may
still ask for them:

* a GET on a write path (``/api/agents/7/wake``) is answered 405, not 404 —
  the chain reached the writer and the writer refused the method;
* an id that is not a number is answered 400 "bad id", the same as before;
* a path under ``/api/agents/`` that is not one of these is answered 404
  "unknown agent subpath" (GET and POST) or "unknown subpath" (PUT and
  DELETE) — the same words the old chain used.

The catch-all at the end of this module is registered AFTER the routes of the
other modules that answer under ``/api/agents/`` (the duties of
``routes_duty`` and the skill packs of ``routes_agent_skills``): the router
matches the first route that fits, so a module that owns a path under
``/api/agents/`` has to be imported before this one.
"""
from __future__ import annotations

import json
import os
import time
from typing import Any

from . import (
    db,
    routes_agent_skills,  # noqa: F401  (/api/agents/<id>/skills)
    routes_duty,  # noqa: F401  (/api/agents/duties, /api/agents/<id>/shift)
)
from . import provider_errors as _pe

# The strict policy of the pages that ship no inline code (the same one the
# /sessions, /connectors, /learning and /chat pages use).
from .routes_learning import PAGE_CSP
from .routing import router


def _json(obj) -> str:
    """The JSON of the old chain: indented, and never a surprise."""
    return json.dumps(obj, ensure_ascii=False, default=str, indent=2)


def _qs(handler) -> dict:
    """The query string of the request, read the way the old chain read it."""
    from urllib.parse import parse_qs, urlparse
    return parse_qs(urlparse(handler.path).query)


def _agent_id(handler, raw: Any) -> int | None:
    """The id of the agent, or the answer of the old chain (400 "bad id").

    Returns None when the id is not a number: the answer has already been
    sent, so the caller only has to stop.
    """
    try:
        return int(raw)
    except (TypeError, ValueError):
        handler._send(400, b'{"error":"bad id"}', "application/json")
        return None


def _method_not_allowed(handler) -> None:
    """The 405 of the old writers: only one method writes here."""
    handler._send(405, b'{"error":"method not allowed"}', "application/json")


# ── the activity of every agent ───────────────────────────────────────────

@router.get("/api/agents/activity")
def agents_activity(handler) -> None:
    """GET /api/agents/activity — recent activity across all agents."""
    try:
        hours = int((_qs(handler).get("hours") or ["24"])[0])
    except Exception:
        hours = 24
    rows = db.recent_agent_activity(hours=hours)
    handler._send(200, json.dumps({"rows": rows}).encode(), "application/json")


@router.get("/api/agents/activity/stream")
def agents_activity_stream(handler) -> None:
    """GET /api/agents/activity/stream — SSE stream of activity across all agents."""
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.send_header("Cache-Control", "no-cache")
    handler.send_header("X-Accel-Buffering", "no")
    handler.end_headers()
    recent: list[dict] = []
    try:
        recent = db.recent_agent_activity(hours=24)[:20]
        for r in reversed(recent):
            handler.wfile.write(b"event: log\ndata: " + json.dumps(r).encode() + b"\n\n")
            handler.wfile.flush()
    except Exception:
        pass
    last_seen_id = max((r["id"] for r in recent), default=0)
    for _ in range(1800):  # max ~1h
        time.sleep(2.0)
        try:
            rows = db.recent_agent_activity(hours=24)[:50]
            new_rows = [r for r in rows if r["id"] > last_seen_id]
            for r in sorted(new_rows, key=lambda x: x["id"]):
                handler.wfile.write(b"event: log\ndata: " + json.dumps(r).encode() + b"\n\n")
                handler.wfile.flush()
                last_seen_id = max(last_seen_id, r["id"])
            # Heartbeat
            handler.wfile.write(b": heartbeat\n\n")
            handler.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            break
        except Exception:
            break


# ── the agents of the org ─────────────────────────────────────────────────

@router.get("/api/agents")
def agents_list(handler) -> None:
    """GET /api/agents — the agents of the org.

    An agent is a member of the org (the row of ``team_members`` with
    ``type='ai_agent'``), the same rows ``/api/members`` lists. The group
    had the detail of one agent but no way to ask for all of them, so the
    page had to go through the members API to draw the list.
    """
    agents = [m for m in db.list_members() if m.get("type") == "ai_agent"]
    handler._send(200, _json(agents).encode(), "application/json")


# ── the agent itself ──────────────────────────────────────────────────────

@router.get("/api/agents/<agent_id>")
def agent_detail(handler, agent_id) -> None:
    """GET /api/agents/<id> — the agent (the same row as /api/members/<id>)."""
    mid = _agent_id(handler, agent_id)
    if mid is None:
        return
    m = db.get_member(mid)
    if not m:
        handler._send(404, b'{"error":"not found"}', "application/json")
        return
    handler._send(200, _json(m).encode(), "application/json")


# ── what it remembers ─────────────────────────────────────────────────────

@router.get("/api/agents/<agent_id>/memory")
@router.post("/api/agents/<agent_id>/memory")
def agent_memory(handler, agent_id) -> None:
    """GET /api/agents/<id>/memory — what it remembers (with an optional
    search). POST — one more thing to remember."""
    mid = _agent_id(handler, agent_id)
    if mid is None:
        return
    if handler.command == "GET":
        search = (_qs(handler).get("q") or _qs(handler).get("search") or [None])[0]
        rows = db.list_agent_memory(mid, search=search)
        handler._send(200, json.dumps({"rows": rows}).encode(), "application/json")
        return
    if handler.command == "POST":
        try:
            data = handler._read_json()
        except Exception:
            data = {}
        content = (data.get("content") or "").strip()
        if not content:
            handler._send(400, b'{"error":"content is required"}', "application/json")
            return
        memory_id = db.add_agent_memory(mid, content,
                                        tags=data.get("tags") or [],
                                        importance=int(data.get("importance") or 5))
        db.log_agent_action(mid, "memory_add",
                            summary=content[:200],
                            details={"memory_id": memory_id, "importance": data.get("importance", 5)})
        handler._send(200, json.dumps({"ok": True, "id": memory_id}).encode(), "application/json")
        return
    _method_not_allowed(handler)


@router.get("/api/agents/<agent_id>/memory/<memory_id>")
@router.post("/api/agents/<agent_id>/memory/<memory_id>")
@router.put("/api/agents/<agent_id>/memory/<memory_id>")
@router.delete("/api/agents/<agent_id>/memory/<memory_id>")
def agent_memory_action(handler, agent_id, memory_id) -> None:
    """PUT/DELETE /api/agents/<mid>/memory/<id> — edit or forget one memory."""
    mid = _agent_id(handler, agent_id)
    if mid is None:
        return
    try:
        mem = int(memory_id)
    except (TypeError, ValueError):
        handler._send(400, b'{"error":"bad memory id"}', "application/json")
        return
    # The memory id is a global row id, so the memory must belong to THIS
    # agent. Without this check, PUT /api/agents/A/memory/<B's id> wrote
    # into agent B's memory (and DELETE removed it). Fixed 2026-10-23.
    row = db.get_agent_memory(mem)
    if not row or int(row.get("agent_id") or 0) != int(mid):
        handler._send(404, b'{"error":"not found"}', "application/json")
        return
    if handler.command == "PUT":
        try:
            data = handler._read_json()
        except Exception:
            data = {}
        ok = db.update_agent_memory(mem, **data)
        if not ok:
            handler._send(400, b'{"error":"bad update"}', "application/json")
            return
        handler._send(200, b'{"ok":true}', "application/json")
        return
    if handler.command == "DELETE":
        ok = db.delete_agent_memory(mem)
        if not ok:
            handler._send(404, b'{"error":"not found"}', "application/json")
            return
        handler._send(200, b'{"ok":true}', "application/json")
        return
    _method_not_allowed(handler)


# ── what wakes it up ──────────────────────────────────────────────────────

@router.get("/api/agents/<agent_id>/triggers")
@router.post("/api/agents/<agent_id>/triggers")
def agent_triggers(handler, agent_id) -> None:
    """GET /api/agents/<id>/triggers — what wakes it up. POST — one more
    rule that wakes it up."""
    mid = _agent_id(handler, agent_id)
    if mid is None:
        return
    if handler.command == "GET":
        rows = db.list_triggers(agent_id=mid)
        handler._send(200, json.dumps({"rows": rows}).encode(), "application/json")
        return
    if handler.command == "POST":
        try:
            data = handler._read_json()
        except Exception:
            data = {}
        kind = (data.get("kind") or "").strip()
        spec = (data.get("spec") or "").strip()
        if kind not in ("cron", "webhook", "event") or not spec:
            handler._send(400, b'{"error":"kind in {cron,webhook,event} and spec required"}',
                          "application/json")
            return
        tid = db.add_trigger(mid, kind, spec,
                             prompt=data.get("prompt"),
                             enabled=bool(data.get("enabled", True)))
        handler._send(200, json.dumps({"ok": True, "id": tid}).encode(), "application/json")
        return
    _method_not_allowed(handler)


@router.get("/api/agents/<agent_id>/triggers/<trigger_id>")
@router.post("/api/agents/<agent_id>/triggers/<trigger_id>")
@router.put("/api/agents/<agent_id>/triggers/<trigger_id>")
@router.delete("/api/agents/<agent_id>/triggers/<trigger_id>")
def agent_trigger_action(handler, agent_id, trigger_id) -> None:
    """PUT/DELETE /api/agents/<mid>/triggers/<id> — edit or remove one rule."""
    mid = _agent_id(handler, agent_id)
    if mid is None:
        return
    try:
        tid = int(trigger_id)
    except (TypeError, ValueError):
        handler._send(400, b'{"error":"bad trigger id"}', "application/json")
        return
    if handler.command == "PUT":
        try:
            data = handler._read_json()
        except Exception:
            data = {}
        ok = db.update_trigger(tid, **data)
        if not ok:
            handler._send(400, b'{"error":"bad update"}', "application/json")
            return
        handler._send(200, b'{"ok":true}', "application/json")
        return
    if handler.command == "DELETE":
        ok = db.delete_trigger(tid)
        if not ok:
            handler._send(404, b'{"error":"not found"}', "application/json")
            return
        handler._send(200, b'{"ok":true}', "application/json")
        return
    _method_not_allowed(handler)


# ── what it did ───────────────────────────────────────────────────────────

@router.get("/api/agents/<agent_id>/logs")
def agent_logs(handler, agent_id) -> None:
    """GET /api/agents/<id>/logs — what it did (with an optional limit and
    action filter)."""
    mid = _agent_id(handler, agent_id)
    if mid is None:
        return
    qs = _qs(handler)
    try:
        limit = int((qs.get("limit") or ["100"])[0])
    except Exception:
        limit = 100
    action = (qs.get("action") or [None])[0]
    rows = db.list_agent_logs(mid, limit=limit, action=action)
    handler._send(200, json.dumps({"rows": rows}).encode(), "application/json")


@router.get("/api/agents/<agent_id>/stream")
def agent_stream(handler, agent_id) -> None:
    """GET /api/agents/<id>/stream — SSE stream of new log entries for one agent."""
    mid = _agent_id(handler, agent_id)
    if mid is None:
        return
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.send_header("Cache-Control", "no-cache")
    handler.send_header("X-Accel-Buffering", "no")
    handler.send_header("Connection", "keep-alive")
    handler.end_headers()
    # Initial: send last 5 events
    recent: list[dict] = []
    try:
        recent = db.list_agent_logs(mid, limit=5)
        for r in reversed(recent):
            handler.wfile.write(b"event: log\ndata: " + json.dumps(r).encode() + b"\n\n")
            handler.wfile.flush()
    except Exception:
        pass
    # Poll for new logs every 2s, send via SSE
    last_seen_id = max((r["id"] for r in recent), default=0)
    for _ in range(1800):  # max ~1h
        time.sleep(2.0)
        try:
            rows = db.list_agent_logs(mid, limit=20)
            new_rows = [r for r in rows if r["id"] > last_seen_id]
            for r in sorted(new_rows, key=lambda x: x["id"]):
                handler.wfile.write(b"event: log\ndata: " + json.dumps(r).encode() + b"\n\n")
                handler.wfile.flush()
                last_seen_id = max(last_seen_id, r["id"])
            # Heartbeat
            handler.wfile.write(b": heartbeat\n\n")
            handler.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            break
        except Exception:
            break


@router.get("/api/agents/<agent_id>/wake")
@router.post("/api/agents/<agent_id>/wake")
def agent_wake(handler, agent_id) -> None:
    """POST /api/agents/<id>/wake — wake the agent now, with a prompt."""
    mid = _agent_id(handler, agent_id)
    if mid is None:
        return
    if handler.command != "POST":
        _method_not_allowed(handler)
        return
    try:
        data = handler._read_json()
    except Exception:
        data = {}
    prompt = (data.get("prompt") or "").strip()
    from . import scheduler as sched_mod
    r = sched_mod._wake_agent(mid, prompt or "(manual wake)")
    if r["ok"]:
        handler._send(200, json.dumps({"ok": True, "log_id": r["log_id"], "response": r["response"]}).encode(),
                      "application/json")
    elif r.get("error") == "provider_unavailable":
        _pe.send_result(handler, r, 503, json.dumps(r).encode())
    else:
        handler._send(500, json.dumps({"ok": False, "error": r.get("error")}).encode(), "application/json")


# ── the tools bound to it ─────────────────────────────────────────────────

@router.get("/api/agents/<agent_id>/tools")
@router.post("/api/agents/<agent_id>/tools")
@router.delete("/api/agents/<agent_id>/tools")
def agent_tools(handler, agent_id) -> None:
    """GET /api/agents/<id>/tools — the MCP tools bound to this agent and the
    ones it could bind. POST — bind one. DELETE — unbind one."""
    mid = _agent_id(handler, agent_id)
    if mid is None:
        return
    if handler.command == "GET":
        bound = db.list_agent_tools(mid)
        servers = db.list_mcp_servers(enabled_only=True)
        available = []
        for s in servers:
            try:
                tools = json.loads(s.get("tools_cache") or "[]")
            except Exception:
                tools = []
            available.append({"server": s["name"], "transport": s["transport"],
                              "tools": tools, "cached_at": s.get("tools_cached_at")})
        handler._send(200, json.dumps({"bound": bound, "available": available}).encode(),
                      "application/json")
        return
    if handler.command == "POST":
        # POST /api/agents/<id>/tools — bind a specific MCP tool to the agent.
        # Body: {server: 'name', tool: 'tool_name'}.
        try:
            data = handler._read_json()
        except Exception:
            data = {}
        server = (data.get("server") or "").strip()
        tool = (data.get("tool") or "").strip()
        if not server or not tool:
            handler._send(400, b'{"error":"server and tool required"}', "application/json")
            return
        db.bind_agent_tool(mid, server, tool)
        db.log_agent_action(mid, "memory_add",
                            summary=f"bound tool {server}/{tool}",
                            details={"server": server, "tool": tool})
        handler._send(200, b'{"ok":true}', "application/json")
        return
    if handler.command == "DELETE":
        # DELETE /api/agents/<id>/tools — unbind tool. Body or query: server, tool.
        try:
            data = handler._read_json()
        except Exception:
            data = {}
        server = data.get("server") or ""
        tool = data.get("tool") or ""
        if not server or not tool:
            handler._send(400, b'{"error":"server and tool required"}', "application/json")
            return
        ok = db.unbind_agent_tool(mid, server, tool)
        if not ok:
            handler._send(404, b'{"error":"not bound"}', "application/json")
            return
        handler._send(200, b'{"ok":true}', "application/json")
        return
    _method_not_allowed(handler)


# ── the two local-only writes ─────────────────────────────────────────────

@router.post("/api/agents/create")
def agent_create(handler) -> None:
    """POST /api/agents/create — create an AI agent. LOCAL ONLY.
    Body: {name, role?, model?, capabilities?, team_id?, trigger_cron?, prompt?}.
    Defaults the team to the built-in AI Squad. Optionally adds a cron trigger."""
    if not handler._is_local():
        handler._send(403, b'{"error":"local only"}', "application/json")
        return
    try:
        data = handler._read_json()
    except Exception:
        data = {}
    name = (data.get("name") or "").strip()
    if not name:
        handler._send(400, b'{"error":"name required"}', "application/json")
        return
    # Resolve team: explicit id, else the built-in AI Squad (seed it if needed).
    team_id = data.get("team_id")
    if not team_id:
        db.seed_default_teams()
        squad = next((t for t in db.list_teams() if t.get("key") == "ai-squad"), None)
        if not squad:
            teams = db.list_teams()
            squad = teams[0] if teams else None
        if not squad:
            handler._send(400, b'{"error":"no team available"}', "application/json")
            return
        team_id = squad["id"]
    try:
        new_id = db.add_member(
            team_id=int(team_id), name=name, type="ai_agent",
            role=(data.get("role") or "agent"), status="active",
            capabilities=data.get("capabilities"),
            model=(data.get("model") or "minimax"),
            notes=data.get("notes"), level="agent",
        )
    except Exception as e:
        handler._send(500, _json({"error": str(e)}).encode(), "application/json")
        return
    # Optional: attach a cron trigger so the scheduler wakes it.
    cron = (data.get("trigger_cron") or "").strip()
    prompt = (data.get("prompt") or "").strip()
    if cron and prompt and hasattr(db, "add_trigger"):
        try:
            db.add_trigger(new_id, "cron", cron, prompt=prompt)
        except Exception:
            pass
    handler._send(200, _json({"ok": True, "id": new_id}).encode(), "application/json")


@router.post("/api/agents/run")
def agent_run(handler) -> None:
    """POST /api/agents/run — run an agent on demand. LOCAL ONLY.
    Body: {id, prompt?}. Wakes the agent via the scheduler (uses the
    configured provider + tools) and logs the run."""
    if not handler._is_local():
        handler._send(403, b'{"error":"local only"}', "application/json")
        return
    try:
        data = handler._read_json()
        aid = int(data["id"])
    except Exception:
        handler._send(400, b'{"error":"id required"}', "application/json")
        return
    prompt = (data.get("prompt") or "").strip() or "(manual run)"
    try:
        from . import scheduler as sched_mod
        r = sched_mod._wake_agent(aid, prompt)
    except Exception as e:
        handler._send(500, _json({"ok": False, "error": str(e)}).encode(), "application/json")
        return
    _pe.send_result(handler, r, 200 if r.get("ok") else 500, _json(r).encode())


# ── the paths that are not one of the group's ─────────────────────────────
# The old chain read the id out of the path first: a path that does not start
# with a number is a 400 "bad id", not a 404. And the words of the 404 are
# the ones the chain used: "unknown agent subpath" for the methods it
# dispatched itself, "unknown subpath" for the two it did not.

def _unknown_path(handler, message: bytes) -> None:
    """The 404 of the old chain for a path under /api/agents/ that is not
    one of the group's."""
    handler._send(404, message, "application/json")


@router.get("/api/agents/<rest...>")
def agents_unknown_get(handler, rest) -> None:
    """GET under /api/agents/ that is not one of the group's paths."""
    try:
        int(rest.split("/")[0])
    except (ValueError, IndexError):
        handler._send(400, b'{"error":"bad id"}', "application/json")
        return
    _unknown_path(handler, b'{"error":"unknown agent subpath"}')


@router.post("/api/agents/<rest...>")
def agents_unknown_post(handler, rest) -> None:
    """POST under /api/agents/ that is not one of the group's paths."""
    try:
        int(rest.split("/")[0])
    except (ValueError, IndexError):
        handler._send(400, b'{"error":"bad id"}', "application/json")
        return
    _unknown_path(handler, b'{"error":"unknown agent subpath"}')


@router.put("/api/agents/<rest...>")
def agents_unknown_put(handler, rest) -> None:
    """PUT under /api/agents/ that is not one of the group's paths."""
    try:
        int(rest.split("/")[0])
    except (ValueError, IndexError):
        handler._send(400, b'{"error":"bad id"}', "application/json")
        return
    _unknown_path(handler, b'{"error":"unknown subpath"}')


@router.delete("/api/agents/<rest...>")
def agents_unknown_delete(handler, rest) -> None:
    """DELETE under /api/agents/ that is not one of the group's paths."""
    try:
        int(rest.split("/")[0])
    except (ValueError, IndexError):
        handler._send(400, b'{"error":"bad id"}', "application/json")
        return
    _unknown_path(handler, b'{"error":"unknown subpath"}')


# ── the page (/agents) ─────────────────────────────────────────────────────
# The page of the agents ships no inline code: the script is agents.js and
# the styles are agents.css. So it is served with the strict policy of the
# other pages that do the same (script-src 'self', style-src 'self'): no
# inline script, no inline style, no event handler. The data still comes
# from the API above, with its own gates.
_WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")


def _serve_web(name: str, ctype: str, headers: dict | None = None):
    """Serve a file of the web directory (the page and its two files)."""
    def serve(handler) -> None:
        try:
            with open(os.path.join(_WEB_DIR, name), "rb") as fh:
                body = fh.read()
        except FileNotFoundError:
            handler._send(404, b"not found", "text/plain")
            return
        handler._send(200, body, ctype, headers or None)
    return serve


_CSP_HEADERS = {"Content-Security-Policy": PAGE_CSP}

router.add("GET", "/agents", _serve_web("agents.html", "text/html; charset=utf-8", _CSP_HEADERS))
router.add("GET", "/agents.css", _serve_web("agents.css", "text/css; charset=utf-8"))
router.add("GET", "/agents.js", _serve_web("agents.js", "text/javascript; charset=utf-8"))
