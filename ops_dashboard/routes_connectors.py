"""Conectores page + API (connectors framework). Registered on the shared route
registry (imported from routes_meta), so server.py does not grow.

Every route is **local-only and same-origin**. On ``main`` the server reflects
any ``Origin`` with credentials and loopback POSTs skip CSRF (fixed by #24/#26,
still open), so this module carries its own guard instead of relying on them:

* loopback peer, no ``X-Forwarded-For`` / ``X-Relay`` (``handler._is_local``);
* ``Host`` must be a loopback name (DNS-rebinding);
* ``Origin`` (when sent) must equal ``http://<Host>``; ``Sec-Fetch-Site`` (when
  sent) must be ``same-origin`` or ``none``;
* POST bodies must be ``application/json`` (no simple cross-site form posts).

Confirming a queued write additionally needs the payload hash shown on the
confirmation card, so a stale or tampered request cannot run another payload.
"""
from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs, urlparse

from . import connector_actions as actions
from . import connector_oauth as oauth
from . import connector_registry as registry
from . import connector_store as store
from . import connector_tokens as tokens
from . import db
from .routing import router

_WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
PAGE_CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; "
            "frame-ancestors 'none'")
MAX_BODY = 128 * 1024
_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "[::1]")
_CLIENT_ID_RE = re.compile(r"^[\x21-\x7e]{1,256}$")


def _send_json(handler: Any, status: int, obj: dict) -> None:
    handler._send(status, json.dumps(obj, ensure_ascii=False, default=str).encode(),
                  "application/json; charset=utf-8")


def _err(handler: Any, status: int, code: str, message: str = "") -> None:
    _send_json(handler, status, {"ok": False, "error": code, "message": message or code})


def _host_ok(host: str) -> bool:
    host = (host or "").strip().lower()
    name = host.rsplit(":", 1)[0] if not host.startswith("[") else host.split("]")[0] + "]"
    return name in _LOOPBACK_HOSTS


def guard_failure(handler: Any) -> tuple[int, str] | None:
    """Return (status, code) if the request must be refused, else None."""
    if not handler._is_local():
        return 403, "local_only"
    host = handler.headers.get("Host") or ""
    if not _host_ok(host):
        return 421, "invalid_host"
    origin = handler.headers.get("Origin")
    if origin is not None and origin != f"http://{host}":
        return 403, "cross_origin"
    site = handler.headers.get("Sec-Fetch-Site")
    if site is not None and site not in ("same-origin", "none"):
        return 403, "cross_site"
    if handler.command == "POST":
        ctype = (handler.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            return 415, "json_required"
    return None


def _guarded(fn: Callable) -> Callable:
    def wrapper(handler: Any, **kw: Any) -> None:
        bad = guard_failure(handler)
        if bad:
            _err(handler, bad[0], bad[1], "connectors are only reachable from this Mac's own pages")
            return
        try:
            fn(handler, **kw)
        except (oauth.OAuthError, actions.ActionError) as e:
            _err(handler, e.status, e.code, str(e))
        except tokens.TokenStoreUnavailable as e:
            _err(handler, 503, "keychain_unavailable", str(e))
        except registry.RegistryError as e:
            _err(handler, 400, "bad_request", str(e))
    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper


def _body(handler: Any) -> dict:
    try:
        length = int(handler.headers.get("Content-Length", "0") or 0)
    except ValueError:
        length = -1
    if length < 0 or length > MAX_BODY:
        raise actions.ActionError("body_too_large", f"body must be <= {MAX_BODY} bytes", 413)
    raw = handler.rfile.read(length) if length else b"{}"
    try:
        data = json.loads(raw.decode("utf-8") or "{}")
    except (UnicodeDecodeError, ValueError) as e:
        raise actions.ActionError("bad_json", "body must be a JSON object") from e
    if not isinstance(data, dict):
        raise actions.ActionError("bad_json", "body must be a JSON object")
    return data


def _spec(connector_id: str) -> registry.ConnectorSpec:
    spec = registry.get(connector_id)
    if spec is None:
        raise actions.ActionError("unknown_connector", connector_id, 404)
    return spec


def connector_view(spec: registry.ConnectorSpec) -> dict[str, Any]:
    acc = store.get_account(spec.id)
    # The credential's expiry, so the card can tell the truth instead of
    # failing later. "Connect once" is only true for a personal token; an
    # OAuth credential has a date, and the user should see it.
    try:
        cred = oauth.credential_state(spec.id)
    except Exception:
        cred = {}
    return {**spec.public(), "status": acc["status"], "permission": acc["permission"],
            "granted_scopes": acc["granted_scopes"], "account_label": acc["account_label"],
            "client_id": acc["client_id"] or "", "client_id_set": bool(acc["client_id"] or spec.default_client_id),
            "last_error": acc["last_error"], "connected_at": acc["connected_at"],
            "credential": cred}


# ---------- page ----------

def _serve_web(name: str, ctype: str, headers: dict | None = None) -> Callable:
    @_guarded
    def serve(handler: Any) -> None:
        with open(os.path.join(_WEB_DIR, name), "rb") as fh:
            body = fh.read()
        handler._send(200, body, ctype, headers or None)
    serve.__name__ = f"serve_{name.replace('.', '_').replace('-', '_')}"
    return serve


router.add("GET", "/connectors", _serve_web("connectors.html", "text/html; charset=utf-8",
                                            {"Content-Security-Policy": PAGE_CSP}))
router.add("GET", "/connectors.css", _serve_web("connectors.css", "text/css; charset=utf-8"))


# ---------- API ----------

@router.get("/api/connectors")
@_guarded
def connectors_list(handler: Any) -> None:
    from . import db
    legacy = 0
    try:
        legacy = len(db.list_connections())
    except Exception:
        legacy = 0
    _send_json(handler, 200, {"ok": True, "keychain": tokens.available(),
                              "connectors": [connector_view(s) for s in registry.all_specs() if s.auth != "mcp"],
                              "pending": len(actions.list_actions("pending")),
                              "legacy_token_connections": legacy})


@router.post("/api/connectors/<connector_id>/client")
@_guarded
def connector_client(handler: Any, connector_id: str) -> None:
    """BYOK: save (or clear with "") the user's own OAuth client id, and the
    client secret for providers that require one (keychain only)."""
    spec = _spec(connector_id)
    data = _body(handler)
    cid = data.get("client_id")
    if not isinstance(cid, str) or (cid and not _CLIENT_ID_RE.match(cid.strip())):
        raise actions.ActionError("bad_client_id", "client_id must be printable ASCII (<= 256)")
    cid = cid.strip()
    secret = data.get("client_secret")
    if cid and secret:
        if not isinstance(secret, str) or not _CLIENT_ID_RE.match(secret.strip()):
            raise actions.ActionError("bad_client_secret", "client_secret must be printable ASCII")
        tokens.save_client_secret(spec.id, secret.strip())
    if not cid:
        tokens.delete_client_secret(spec.id)
    store.upsert_account(spec.id, client_id=cid or None)
    store.audit(spec.id, "client_saved" if cid else "client_cleared",
                {"client_secret_set": bool(cid and secret)})
    _send_json(handler, 200, {"ok": True, "connector": connector_view(spec)})


@router.post("/api/connectors/<connector_id>/connect")
@_guarded
def connector_connect(handler: Any, connector_id: str) -> None:
    spec = _spec(connector_id)
    if spec.auth == "token":
        # Token connectors connect through the token kit, never through OAuth.
        raise actions.ActionError("token_connector",
                                  f"{connector_id} uses a token: POST /api/connectors/token/{connector_id}/token")
    data = _body(handler)
    permission = data.get("permission", "read")
    if permission not in registry.PERMISSIONS:
        raise actions.ActionError("bad_permission", "permission must be read or write")
    _send_json(handler, 200, {"ok": True, **oauth.start(connector_id, permission)})


@router.post("/api/connectors/<connector_id>/connect-token")
@_guarded
def connector_connect_token(handler: Any, connector_id: str) -> None:
    """Connect with a personal token instead of an OAuth consent.

    The path to "connect once": a personal token does not expire on the
    provider's schedule, so the user does not have to come back and press
    "Connect" every 30 days (Slack, Microsoft with PKCE) or every 7 (Google in
    *Testing* mode).
    """
    spec = _spec(connector_id)
    data = _body(handler)
    token = str(data.get("token") or "").strip()
    if not token:
        raise actions.ActionError("bad_token", "paste the token without spaces", 400)
    if len(token) > 4096 or any(c.isspace() for c in token):
        raise actions.ActionError("bad_token", "paste the token without spaces", 400)
    if not spec.token_auth:
        raise actions.ActionError("token_not_supported",
                                  f"{connector_id} cannot be connected with a token", 400)
    # Verify with the provider BEFORE storing: a token that does not work
    # must never be saved, or the user believes it is connected and only
    # finds out at the first sync.
    #
    # Two ways to verify, and one of them is NOT optional:
    #   - a connector in the token kit has its own ``whoami``;
    #   - an OAuth connector has a registered token verifier.
    # If neither exists the token is refused rather than stored unverified.
    whoami = None
    try:
        from .connectors_token import base as token_base
        nc = token_base.get(connector_id)
    except Exception:
        nc = None
    if nc is not None:
        def whoami(t: str) -> str:  # noqa: F811
            return token_base.clean_text(nc.whoami(token_base.client_for(nc, t)), 200)
    try:
        out = oauth.connect_with_token(connector_id, token, whoami=whoami)
    except oauth.OAuthError as e:
        raise actions.ActionError(e.code, str(e), e.status) from e
    _send_json(handler, 200, out)


@router.get("/api/connectors/flows/<state>")
@_guarded
def connector_flow(handler: Any, state: str) -> None:
    st = oauth.flow_status(state)
    if st is None:
        raise actions.ActionError("unknown_state", "unknown flow", 404)
    _send_json(handler, 200, {"ok": True, **st})


@router.post("/api/connectors/<connector_id>/disconnect")
@_guarded
def connector_disconnect(handler: Any, connector_id: str) -> None:
    spec = _spec(connector_id)
    _body(handler)
    oauth.disconnect(spec.id)
    _send_json(handler, 200, {"ok": True, "connector": connector_view(spec)})


@router.post("/api/connectors/<connector_id>/permission")
@_guarded
def connector_permission(handler: Any, connector_id: str) -> None:
    """Downgrade to read-only locally (pending writes expire). Upgrading to
    write needs a new consent: POST /connect with permission=write."""
    spec = _spec(connector_id)
    data = _body(handler)
    if data.get("permission") != "read":
        raise actions.ActionError("reconnect_required", "granting write needs a new consent (connect)", 409)
    store.upsert_account(spec.id, permission="read")
    expired = actions.expire_for_connector(spec.id)
    store.audit(spec.id, "permission_changed", {"permission": "read", "pending_expired": expired})
    _send_json(handler, 200, {"ok": True, "connector": connector_view(spec)})


@router.get("/api/connectors/actions")
@_guarded
def connector_actions_list(handler: Any) -> None:
    qs = parse_qs(urlparse(handler.path).query)
    status = (qs.get("status") or ["pending"])[0]
    if status not in ("pending", "done", "failed", "rejected", "expired", "all"):
        raise actions.ActionError("bad_status", status)
    _send_json(handler, 200, {"ok": True, "actions": actions.list_actions(None if status == "all" else status)})


@router.post("/api/connectors/actions/<action_id>/confirm")
@_guarded
def connector_action_confirm(handler: Any, action_id: str) -> None:
    data = _body(handler)
    if not action_id.isdigit():
        raise actions.ActionError("unknown_action_id", action_id, 404)
    _send_json(handler, 200, actions.confirm(int(action_id), str(data.get("payload_hash") or "")))


@router.post("/api/connectors/actions/<action_id>/reject")
@_guarded
def connector_action_reject(handler: Any, action_id: str) -> None:
    _body(handler)
    if not action_id.isdigit():
        raise actions.ActionError("unknown_action_id", action_id, 404)
    _send_json(handler, 200, actions.reject(int(action_id)))


@router.get("/api/connectors/expiring")
@_guarded
def connectors_expiring(handler: Any) -> None:
    """The connected credentials that are about to stop working.

    The user cannot act on a failure they did not see coming. This is
    cheap: it reads the stored records, it does not call any provider.
    """
    _send_json(handler, 200, {"ok": True, "expiring": oauth.expiring_credentials()})


@router.get("/api/connectors/audit")
@_guarded
def connector_audit(handler: Any) -> None:
    qs = parse_qs(urlparse(handler.path).query)
    try:
        limit = int((qs.get("limit") or ["100"])[0])
    except ValueError:
        limit = 100
    _send_json(handler, 200, {"ok": True, "events": store.list_audit(limit)})


# ── the old MCP servers API (/api/mcp/servers) ─────────────────────────────
# The dashboard (web/app.js) still drives the MCP servers through these paths,
# and they answered from server.py's if/elif chain until now (task #37). They
# moved here with the same answers and the same security: unlike the connectors
# API above, these paths are NOT local-only — they keep the gate of the server
# (a session from outside the machine, CSRF for the writes, the origin guard
# for everybody), exactly as they had. Nothing about them is tightened here.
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


def _json(obj: Any) -> str:
    """The JSON of the old chain: indented, and never a surprise."""
    return json.dumps(obj, ensure_ascii=False, default=str, indent=2)


@router.get("/api/mcp/servers")
def mcp_servers_list(handler: Any) -> None:
    """GET /api/mcp/servers — the servers the old dashboard lists."""
    rows = db.list_mcp_servers()
    handler._send(200, json.dumps({"rows": rows}).encode(), "application/json")


@router.get("/api/mcp/servers/<rest...>")
def mcp_servers_get(handler: Any, rest: str) -> None:
    """GET /api/mcp/servers/<name> — one server, or the old 404s."""
    parts = rest.split("/")
    name = parts[0]
    if len(parts) == 1:
        s = db.get_mcp_server(name)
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
    try:
        data = handler._read_json()
    except Exception:
        data = {}
    name = (data.get("name") or "").strip()
    transport = (data.get("transport") or "stdio").strip()
    if not name or transport not in ("stdio", "http", "sse"):
        handler._send(400, b'{"error":"name required, transport in {stdio,http,sse}"}', "application/json")
        return
    command = data.get("command") or []
    if isinstance(command, str):
        command = command.split()
    try:
        sid = db.upsert_mcp_server(name, transport, command=command,
                                    url=data.get("url"), env=data.get("env"))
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
    s = db.get_mcp_server(name)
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
        db.set_mcp_server_error(name, error)
        handler._send(200, json.dumps({"ok": False, "error": error}).encode(), "application/json")
        return
    db.cache_mcp_tools(name, tools or [])
    handler._send(200, json.dumps({"ok": True, "tools": tools or []}).encode(), "application/json")


@router.put("/api/mcp/servers/<rest...>")
def mcp_servers_update(handler: Any, rest: str) -> None:
    """PUT /api/mcp/servers/<name> — trust the server, or change it."""
    if rest.count("/") == 0:
        # The old chain counted the slashes of the whole path: only a path
        # with a single segment after the prefix was taken here.
        name = rest
        try:
            payload = handler._read_json()
        except Exception:
            payload = {}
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
        command = payload.get("command") or []
        if isinstance(command, str):
            command = command.split()
        # Only overwrite the server configuration when the payload actually
        # carries one: a trust-only update must not wipe the command, url or
        # env (2026-10-23).
        if any(k in payload for k in ("command", "url", "env", "transport")):
            db.upsert_mcp_server(name, payload.get("transport", "stdio"),
                                 command=command, url=payload.get("url"),
                                 env=payload.get("env"))
        handler._send(200, b'{"ok":true}', "application/json")
        return
    # The rest of the tails fell through to a branch of the old chain that
    # deleted the row with that whole name.
    ok = db.delete_mcp_server(rest)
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
        raise
    handler._send(200, b'{"ok":true}', "application/json")


# MCP servers section (registers /api/connectors/mcp/*).
# Native connectors (Google, Slack, Notion, Microsoft…): each one registers itself
# from its own module in ops_dashboard/connectors_native/. Appended at EOF on
# purpose so it never collides with other edits to this file.
from . import (
    connectors_native,  # noqa: E402,F401
    routes_mcp,  # noqa: E402,F401
)
