"""The MCP routes of the app: the old servers API and the Conectores page.

Two groups of paths live here, and they are not the same thing:

* ``/api/mcp/servers*`` — the API the old dashboard (web/app.js) still drives.
  It answered from server.py's if/elif chain until task #37, and it has a
  module of its own now (task #39). These paths are **not** local-only: they
  keep the gate of the server (a session from outside the machine, CSRF for
  the writes, the origin guard for everybody), exactly as they had.
* ``/api/connectors/mcp/*`` — the MCP servers section of the Conectores page.
  Same guard as the rest of the connectors API (local-only, same-origin, JSON
  POSTs — see ``routes_connectors``). Secret values (bearer token, secret env
  vars) are accepted on write and never returned.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any

from . import connector_actions as actions
from . import connector_tokens as tokens
from . import db
from . import mcp_hub as hub
from .routes_connectors import _body, _dict_field, _guarded, _send_json, _text_field
from .routing import router

log = logging.getLogger(__name__)


def _hub(handler: Any, fn: Callable[..., Any], *args: Any, **kw: Any) -> Any:
    """Call the hub and answer a clean error when it breaks.

    The hub has its own codes: a ``HubError`` is an ``ActionError``, and the
    guard of the group turns it into a status of its own. A hub that breaks
    for another reason — a database that cannot be read, a keychain that is
    not there — is not a 500 of the server: the answer says that the servers
    are not available, and the text of the failure stays in the log.
    """
    try:
        return fn(*args, **kw)
    except actions.ActionError:
        raise          # the guard of the group answers it with its own code
    except Exception as e:
        log.warning("the MCP hub could not answer: %s", e)
        _send_json(handler, 503, {"ok": False, "error": "unavailable",
                                   "message": "the MCP servers are not available"})
        return None


@router.get("/api/connectors/mcp")
@_guarded
def mcp_list(handler: Any) -> None:
    try:
        hub.ensure_registered()
        servers = hub.list_servers()
    except actions.ActionError:
        raise
    except Exception as e:
        # A list that cannot be read is an empty list: the page of the
        # Connectors shows nothing, and it is not a 500 of the server.
        log.warning("the MCP servers could not be listed: %s", e)
        servers = []
    _send_json(handler, 200, {"ok": True, "keychain": tokens.available(), "servers": servers})


@router.post("/api/connectors/mcp/servers")
@_guarded
def mcp_save(handler: Any) -> None:
    d = _body(handler)
    name = _text_field(d, "name", code="bad_name", max_len=64)
    transport = _text_field(d, "transport", code="bad_transport", max_len=16)
    for k in ("env", "secret_env"):
        _dict_field(d, k, code="bad_env")
    token = d.get("token")
    if token is not None and not isinstance(token, str):
        raise hub.HubError("bad_token", "token must be a string")
    url = d.get("url")
    if url is not None and not isinstance(url, str):
        raise hub.HubError("bad_url", "url must be a string")
    view = _hub(handler, hub.save_server, name or "", transport or "",
                command=d.get("command"), url=url, env=d.get("env"),
                secret_env=d.get("secret_env"), token=token)
    if view is None:
        return
    _send_json(handler, 200, {"ok": True, "server": view})


@router.post("/api/connectors/mcp/servers/<name>/refresh")
@_guarded
def mcp_refresh(handler: Any, name: str) -> None:
    _body(handler)
    server = _hub(handler, hub.refresh, name)
    if server is None:
        return
    _send_json(handler, 200, {"ok": True, "server": server})


@router.post("/api/connectors/mcp/servers/<name>/permission")
@_guarded
def mcp_permission(handler: Any, name: str) -> None:
    d = _body(handler)
    permission = d.get("permission")
    if permission is not None and not isinstance(permission, str):
        raise hub.HubError("bad_permission", "permission must be a string")
    server = _hub(handler, hub.set_permission, name, str(permission or ""))
    if server is None:
        return
    _send_json(handler, 200, {"ok": True, "server": server})


@router.post("/api/connectors/mcp/servers/<name>/tools/<tool>/mode")
@_guarded
def mcp_tool_mode(handler: Any, name: str, tool: str) -> None:
    d = _body(handler)
    mode = d.get("mode")
    if mode is not None and not isinstance(mode, str):
        raise hub.HubError("bad_mode", "mode must be a string")
    server = _hub(handler, hub.set_tool_mode, name, tool, str(mode or ""))
    if server is None:
        return
    _send_json(handler, 200, {"ok": True, "server": server})


@router.post("/api/connectors/mcp/servers/<name>/tools/<tool>/call")
@_guarded
def mcp_tool_call(handler: Any, name: str, tool: str) -> None:
    """Read tools run now (result is untrusted data); write tools are queued
    and must be confirmed via /api/connectors/actions/<id>/confirm."""
    d = _body(handler)
    raw_args = d.get("arguments")
    if raw_args is None:
        args = {}
    elif not isinstance(raw_args, dict):
        # An empty list is not an object either: the arguments of a tool are
        # a map, whatever it holds.
        raise hub.HubError("bad_arguments", "arguments must be an object")
    else:
        args = raw_args
    result = _hub(handler, hub.invoke, name, tool, args)
    if result is None:
        return
    _send_json(handler, 200, result)


@router.post("/api/connectors/mcp/servers/<name>/remove")
@_guarded
def mcp_remove(handler: Any, name: str) -> None:
    _body(handler)
    try:
        hub.remove_server(name)
    except actions.ActionError:
        raise
    except Exception as e:
        log.warning("the MCP server %s could not be removed: %s", name, e)
        _send_json(handler, 503, {"ok": False, "error": "unavailable",
                                   "message": "the server could not be removed"})
        return
    _send_json(handler, 200, {"ok": True})


# ── the old MCP servers API (/api/mcp/servers) ─────────────────────────────
# The dashboard (web/app.js) still drives the MCP servers through these paths,
# and they answered from server.py's if/elif chain until task #37. They moved
# here with the same answers and the same security: unlike the Connectors-page
# section above, these paths are NOT local-only — they keep the gate of the
# server (a session from outside the machine, CSRF for the writes, the origin
# guard for everybody), exactly as they had. Nothing about them is tightened
# here.
#
# The corners of the old chain are kept on purpose, because a client may still
# ask for them:
#
# * the list is a compact ``{"rows": [...]}`` (not the indented JSON of a
#   single server) and the single server is the indented one;
# * a name that does not exist is 404 ``{"error":"not found"}``, and a tail
#   that is not a known subpath is 404 ``{"error":"unknown subpath"}``;
# * a GET on ".../discover" is 405 "method not allowed": only a POST discovers;
# * a POST that is not a discovery fell through to the plain 404 of the server
#   (not a JSON one);
# * a PUT only took the paths with a single segment; the ones with more fell
#   through to a branch that deleted the row with that whole name;
# * a DELETE takes the first segment of the tail, so ".../name/anything" still
#   removes the server "name" — and through the hub, so its secrets, its
#   policies and its pending actions go too.
#
# A body that is not an object (a list, a string, a number, null) is refused
# by the guard of the request layer (the server), before this group runs: a
# 400 that says what is wrong, and never a crash of the server. These routes
# do not check the shape of the body: the shape is the rule of the wire
# format, and it is said once, in one place.


def _json(obj: Any) -> str:
    """The JSON of the old chain: indented, and never a surprise."""
    return json.dumps(obj, ensure_ascii=False, default=str, indent=2)


def _payload(handler: Any) -> dict:
    """The body of a request, as an object.

    The guard of the request layer (the server) refused a body that is not
    an object before this route ran: what arrives here is an object, or
    nothing at all (a body that is not JSON, which the route answers as it
    always did).
    """
    try:
        return handler._read_json()
    except Exception:
        return {}


def _text(value: Any) -> str:
    """A field of the body as text: a number or a list is not a name."""
    return value.strip() if isinstance(value, str) else ""


def _server(name: str) -> dict | None:
    """The row of a server — or nothing.

    A database that cannot be read is a server that is not there: the answer
    is a clean 404, never a 500 of the server.
    """
    try:
        return db.get_mcp_server(name)
    except Exception as e:
        log.warning("the MCP server %s could not be read: %s", name, e)
        return None


@router.get("/api/mcp/servers")
def mcp_servers_list(handler: Any) -> None:
    """GET /api/mcp/servers — the servers the old dashboard lists."""
    try:
        rows = db.list_mcp_servers()
    except Exception as e:
        # A database that cannot be read is an empty list: the page shows
        # nothing, and it is not a 500 of the server.
        log.warning("the MCP servers could not be read: %s", e)
        rows = []
    handler._send(200, json.dumps({"rows": rows}).encode(), "application/json")


@router.get("/api/mcp/servers/<rest...>")
def mcp_servers_get(handler: Any, rest: str) -> None:
    """GET /api/mcp/servers/<name> — one server, or the old 404s."""
    parts = rest.split("/")
    name = parts[0]
    if len(parts) == 1:
        s = _server(name)
        if not s:
            handler._send(404, b'{"error":"not found"}', "application/json")
            return
        handler._send(200, _json(s).encode(), "application/json")
        return
    if len(parts) == 2 and parts[1] == "discover":
        # The old chain sent the discovery of a GET to the same helper that
        # discovers on a POST, and that helper refuses anything but a POST.
        handler._send(405, b'{"error":"method not allowed"}', "application/json")
        return
    handler._send(404, b'{"error":"unknown subpath"}', "application/json")


@router.post("/api/mcp/servers")
def mcp_servers_create(handler: Any) -> None:
    """POST /api/mcp/servers — add (or replace) a server."""
    data = _payload(handler)
    name = _text(data.get("name"))
    raw_transport = data.get("transport")
    # A transport that is not text is not a transport: it is refused, like a
    # transport that is not one of the three of the old chain.
    transport = "stdio" if raw_transport in (None, "") else _text(raw_transport)
    if not name or transport not in ("stdio", "http", "sse"):
        handler._send(400, b'{"error":"name required, transport in {stdio,http,sse}"}', "application/json")
        return
    if len(name) > 64:
        handler._send(400, b'{"error":"name must be at most 64 characters"}', "application/json")
        return
    command = data.get("command")
    if command is None:
        command = []
    elif isinstance(command, str):
        command = command.split()
    elif not isinstance(command, list) or not all(isinstance(c, str) for c in command):
        # A command that is not a program plus arguments is not a command.
        handler._send(400, b'{"error":"command must be a list of strings"}', "application/json")
        return
    url = data.get("url")
    if url is not None and not isinstance(url, str):
        handler._send(400, b'{"error":"url must be a string"}', "application/json")
        return
    env = data.get("env")
    if env is not None and not isinstance(env, dict):
        handler._send(400, b'{"error":"env must be an object"}', "application/json")
        return
    try:
        sid = db.upsert_mcp_server(name, transport, command=command,
                                    url=url, env=env)
    except Exception as e:
        handler._send(400, json.dumps({"error": str(e)}).encode(), "application/json")
        return
    handler._send(200, json.dumps({"ok": True, "id": sid}).encode(), "application/json")


@router.post("/api/mcp/servers/<rest...>")
def mcp_servers_discover(handler: Any, rest: str) -> None:
    """POST /api/mcp/servers/<name>/discover — connect and list the tools."""
    # The old chain only answered the paths that end in "/discover"; the rest
    # fell through the whole chain to the plain 404 of the server.
    if not (rest.endswith("/discover") or rest == "discover"):
        handler._send(404, b"not found")
        return
    name = rest[:-len("/discover")].rstrip("/")
    s = _server(name)
    if not s:
        handler._send(404, b'{"error":"not found"}', "application/json")
        return
    from . import mcp as mcp_mod
    try:
        tools, error = mcp_mod.discover_tools(name, s["transport"],
                                               command=s.get("command"),
                                               url=s.get("url"),
                                               env=s.get("env"))
    except Exception as e:
        error = f"discover exception: {type(e).__name__}: {e}"
        tools = None
    if error:
        try:
            db.set_mcp_server_error(name, error)
        except Exception as e:
            log.warning("the error of the MCP server %s could not be kept: %s", name, e)
        handler._send(200, json.dumps({"ok": False, "error": error}).encode(), "application/json")
        return
    try:
        db.cache_mcp_tools(name, tools or [])
    except Exception as e:
        log.warning("the tools of the MCP server %s could not be kept: %s", name, e)
    handler._send(200, json.dumps({"ok": True, "tools": tools or []}).encode(), "application/json")


@router.put("/api/mcp/servers/<rest...>")
def mcp_servers_update(handler: Any, rest: str) -> None:
    """PUT /api/mcp/servers/<name> — trust the server, or change it."""
    if rest.count("/") == 0:
        # The old chain counted the slashes of the whole path: only a path
        # with a single segment after the prefix was taken here.
        name = rest
        payload = _payload(handler)
        # The user can decide to trust this server's own read-only
        # annotations; until then every auto tool needs approval.
        if "trust_readonly" in payload:
            try:
                from . import mcp_hub
                mcp_hub.set_server_trust(name, bool(payload.get("trust_readonly")))
            except mcp_hub.HubError as e:
                handler._send(e.status if hasattr(e, "status") else 400,
                              _json({"error": e.code, "message": str(e)}).encode(),
                              "application/json")
                return
            except Exception as e:
                log.warning("the trust of the MCP server %s could not be set: %s", name, e)
                handler._send(503, _json({"error": "unavailable",
                                          "message": "the server could not be updated"}).encode(),
                              "application/json")
                return
        command = payload.get("command")
        if command is None:
            command = []
        elif isinstance(command, str):
            command = command.split()
        elif not isinstance(command, list) or not all(isinstance(c, str) for c in command):
            handler._send(400, b'{"error":"command must be a list of strings"}', "application/json")
            return
        url = payload.get("url")
        if url is not None and not isinstance(url, str):
            handler._send(400, b'{"error":"url must be a string"}', "application/json")
            return
        env = payload.get("env")
        if env is not None and not isinstance(env, dict):
            handler._send(400, b'{"error":"env must be an object"}', "application/json")
            return
        # Only overwrite the server configuration when the payload actually
        # carries one: a trust-only update must not wipe the command, url or
        # env (2026-10-23).
        if any(k in payload for k in ("command", "url", "env", "transport")):
            transport = payload.get("transport", "stdio")
            if not isinstance(transport, str):
                transport = "stdio"
            elif transport not in ("stdio", "http", "sse"):
                handler._send(400, b'{"error":"transport in {stdio,http,sse}"}', "application/json")
                return
            try:
                db.upsert_mcp_server(name, transport, command=command, url=url, env=env)
            except Exception as e:
                log.warning("the MCP server %s could not be saved: %s", name, e)
                handler._send(400, b'{"error":"the server could not be saved"}', "application/json")
                return
        handler._send(200, b'{"ok":true}', "application/json")
        return
    # The rest of the tails fell through to a branch of the old chain that
    # deleted the row with that whole name.
    try:
        ok = db.delete_mcp_server(rest)
    except Exception as e:
        log.warning("the MCP server %s could not be removed: %s", rest, e)
        handler._send(503, b'{"error":"unavailable"}', "application/json")
        return
    if not ok:
        handler._send(404, b'{"error":"not found"}', "application/json")
        return
    handler._send(200, b'{"ok":true}', "application/json")


@router.delete("/api/mcp/servers/<rest...>")
def mcp_servers_delete(handler: Any, rest: str) -> None:
    """DELETE /api/mcp/servers/<name> — remove a server and its secrets."""
    name = rest.split("/")[0]
    if not name:
        handler._send(400, b'{"error":"bad name"}', "application/json")
        return
    # Through the hub, so keychain secrets, policies, the connector account
    # and pending actions go too (not just the row).
    from . import mcp_hub
    try:
        mcp_hub.remove_server(name)
    except mcp_hub.HubError as e:
        if e.status == 404:
            handler._send(404, b'{"error":"not found"}', "application/json")
            return
        handler._send(e.status, _json({"error": e.code, "message": str(e)}).encode(),
                      "application/json")
        return
    except Exception as e:
        log.warning("the MCP server %s could not be removed: %s", name, e)
        handler._send(503, b'{"error":"unavailable"}', "application/json")
        return
    handler._send(200, b'{"ok":true}', "application/json")
