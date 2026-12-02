"""The channels of the app: the chat channels and the CEO channels.

Two families of routes live here, on the shared route registry:

* the **chat channels** — the Telegram and Discord bots the chairman pairs
  with (``/api/channels*``): their status, the on/off switch, the pairing and
  the list of the members of a paired group;
* the **CEO channels** — the bridges the Holding CEO talks through, Discord
  and Slack (``/api/discord/*`` and ``/api/slack/*``). They answered from
  server.py's if/elif chain until task #41.

Nothing is tightened by the move: the routes keep the answers they had (the
same status codes and the same bodies) and the gate of the server (a session
from outside the machine, the origin guard for everybody).

GET    /channels                              the page (strict CSP, this machine only)

GET    /api/channels                          every channel's status — never a token
POST   /api/channels/<telegram|discord>/enable|disable|pairing|default-agent
DELETE /api/channels/<telegram|discord>/peers/<id>
POST   /api/channels/<telegram|discord>/peers/<id>/members
DELETE /api/channels/<telegram|discord>/peers/<id>/members/<uid>

GET    /api/discord/status                    the Discord bridge of the Holding CEO
POST   /api/discord/test_send                 a test message through the bridge
POST   /api/discord/webhook                   the inbound webhook of the bridge
POST   /api/discord/broadcast                 a message to the bridge
GET    /api/slack/status                      the Slack bridge of the Holding CEO
POST   /api/slack/test_send                   a test message through the bridge
POST   /api/slack/webhook                     the Slack Events API webhook

Bot tokens go in through Credentials (``channel.telegram.bot_token``,
``channel.discord.bot_token``).
"""
from __future__ import annotations

import json

from .channels import discord, store, telegram
from .routes_learning import PAGE_CSP, _serve_web
from .routing import router

router.add("GET", "/channels", _serve_web("channels.html", "text/html; charset=utf-8",
                                          {"Content-Security-Policy": PAGE_CSP}))
router.add("GET", "/channels.css", _serve_web("channels.css", "text/css; charset=utf-8"))


def _send(handler, code: int, obj: dict) -> None:
    handler._send(code, json.dumps(obj).encode(), "application/json")


def _err(handler, code: int, error: str, message: str) -> None:
    _send(handler, code, {"ok": False, "error": error, "message": message})


def _body(handler) -> dict:
    try:
        data = handler._read_json()
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


@router.get("/api/channels")
def channels_status(handler) -> None:
    agents = [{"id": a["id"], "name": a.get("name") or str(a["id"]), "role": a.get("role") or ""}
              for a in telegram._agents()]
    _send(handler, 200, {
        "ok": True,
        "channels": {"telegram": telegram.status(), "discord": discord.status()},
        "agents": agents,
    })


@router.post("/api/channels/telegram/enable")
def telegram_enable(handler) -> None:
    out = telegram.enable()
    if not out.get("ok"):
        _err(handler, 400, out["error"], out["message"])
        return
    _send(handler, 200, out)


@router.post("/api/channels/telegram/disable")
def telegram_disable(handler) -> None:
    _send(handler, 200, telegram.disable())


@router.post("/api/channels/telegram/pairing")
def telegram_pairing(handler) -> None:
    if not store.settings(telegram.CHANNEL).get("enabled"):
        _err(handler, 409, "disabled", "Turn the Telegram channel on first.")
        return
    code = store.new_pairing_code(telegram.CHANNEL)
    bot = store.settings(telegram.CHANNEL).get("bot_username")
    _send(handler, 200, {"ok": True, **code, "bot_username": bot,
                         "instructions": f"Send /pair {code['code']} to "
                                         f"{'@' + bot if bot else 'your bot'} within 10 minutes."})


@router.post("/api/channels/telegram/default-agent")
def telegram_default_agent(handler) -> None:
    raw = _body(handler).get("agent_id")
    agent_id = None
    if raw not in (None, ""):
        try:
            agent_id = int(raw)
        except (TypeError, ValueError):
            agent_id = -1
        if telegram._agent(agent_id) is None:
            _err(handler, 400, "bad_agent", "No agent with that id.")
            return
    store.update(telegram.CHANNEL, default_agent_id=agent_id)
    _send(handler, 200, {"ok": True, **telegram.status()})


@router.delete("/api/channels/telegram/peers/<peer_row>")
def telegram_unpair(handler, peer_row: str) -> None:
    try:
        row_id = int(peer_row)
    except ValueError:
        _err(handler, 400, "bad_request", "peer id must be a number")
        return
    if not store.unpair(telegram.CHANNEL, row_id):
        _err(handler, 404, "not_found", "no such paired chat")
        return
    _send(handler, 200, {"ok": True, **telegram.status()})


def _group(handler, peer_row: str) -> dict | None:
    """The paired group with that row id, or None after sending the error."""
    try:
        row_id = int(peer_row)
    except ValueError:
        _err(handler, 400, "bad_request", "peer id must be a number")
        return None
    peer = store.peer_by_row(telegram.CHANNEL, row_id)
    if peer is None:
        _err(handler, 404, "not_found", "no such paired chat")
        return None
    if peer.get("chat_type") not in telegram.GROUP_TYPES:
        _err(handler, 400, "not_a_group", "only groups have a list of members")
        return None
    return peer


@router.post("/api/channels/telegram/peers/<peer_row>/members")
def telegram_allow_member(handler, peer_row: str) -> None:
    peer = _group(handler, peer_row)
    if peer is None:
        return
    body = _body(handler)
    user_id = body.get("user_id")
    if isinstance(user_id, bool) or not isinstance(user_id, (str, int)) or \
            not store.allow_member(telegram.CHANNEL, peer["peer_id"], user_id,
                                   body.get("username"), by="app"):
        _err(handler, 400, "bad_user_id",
             "user_id: the person's Telegram user id (a positive number)")
        return
    _send(handler, 200, {"ok": True, **telegram.status()})


@router.delete("/api/channels/telegram/peers/<peer_row>/members/<user_id>")
def telegram_remove_member(handler, peer_row: str, user_id: str) -> None:
    peer = _group(handler, peer_row)
    if peer is None:
        return
    if not store.remove_member(telegram.CHANNEL, peer["peer_id"], user_id):
        _err(handler, 404, "not_found", "that person is not on this group's list")
        return
    _send(handler, 200, {"ok": True, **telegram.status()})


# ── Discord (same shape as Telegram; inbound Gateway is step 2) ───────────

@router.post("/api/channels/discord/enable")
def discord_enable(handler) -> None:
    out = discord.enable()
    if not out.get("ok"):
        _err(handler, 400, out["error"], out["message"])
        return
    _send(handler, 200, out)


@router.post("/api/channels/discord/disable")
def discord_disable(handler) -> None:
    _send(handler, 200, discord.disable())


@router.post("/api/channels/discord/pairing")
def discord_pairing(handler) -> None:
    if not store.settings(discord.CHANNEL).get("enabled"):
        _err(handler, 409, "disabled", "Turn the Discord channel on first.")
        return
    code = store.new_pairing_code(discord.CHANNEL)
    bot = store.settings(discord.CHANNEL).get("bot_username")
    _send(handler, 200, {"ok": True, **code, "bot_username": bot,
                         "instructions": f"Send /pair {code['code']} to "
                                         f"{'@' + bot if bot else 'your Discord bot'} within 10 minutes."})


@router.post("/api/channels/discord/default-agent")
def discord_default_agent(handler) -> None:
    raw = _body(handler).get("agent_id")
    agent_id = None
    if raw not in (None, ""):
        try:
            agent_id = int(raw)
        except (TypeError, ValueError):
            agent_id = -1
        if discord._agent(agent_id) is None:
            _err(handler, 400, "bad_agent", "No agent with that id.")
            return
    store.update(discord.CHANNEL, default_agent_id=agent_id)
    _send(handler, 200, {"ok": True, **discord.status()})


@router.delete("/api/channels/discord/peers/<peer_row>")
def discord_unpair(handler, peer_row: str) -> None:
    try:
        row_id = int(peer_row)
    except ValueError:
        _err(handler, 400, "bad_request", "peer id must be a number")
        return
    if not store.unpair(discord.CHANNEL, row_id):
        _err(handler, 404, "not_found", "no such paired chat")
        return
    _send(handler, 200, {"ok": True, **discord.status()})


def _discord_group(handler, peer_row: str) -> dict | None:
    try:
        row_id = int(peer_row)
    except ValueError:
        _err(handler, 400, "bad_request", "peer id must be a number")
        return None
    peer = store.peer_by_row(discord.CHANNEL, row_id)
    if peer is None:
        _err(handler, 404, "not_found", "no such paired chat")
        return None
    if peer.get("chat_type") not in discord.GROUP_TYPES:
        _err(handler, 400, "not_a_group", "only server channels have a list of members")
        return None
    return peer


@router.post("/api/channels/discord/peers/<peer_row>/members")
def discord_allow_member(handler, peer_row: str) -> None:
    peer = _discord_group(handler, peer_row)
    if peer is None:
        return
    body = _body(handler)
    user_id = body.get("user_id")
    if isinstance(user_id, bool) or not isinstance(user_id, (str, int)) or \
            not store.allow_member(discord.CHANNEL, peer["peer_id"], user_id,
                                   body.get("username"), by="app"):
        _err(handler, 400, "bad_user_id",
             "user_id: the person's Discord user id (a snowflake)")
        return
    _send(handler, 200, {"ok": True, **discord.status()})


@router.delete("/api/channels/discord/peers/<peer_row>/members/<user_id>")
def discord_remove_member(handler, peer_row: str, user_id: str) -> None:
    peer = _discord_group(handler, peer_row)
    if peer is None:
        return
    if not store.remove_member(discord.CHANNEL, peer["peer_id"], user_id):
        _err(handler, 404, "not_found", "that person is not on this channel's list")
        return
    _send(handler, 200, {"ok": True, **discord.status()})


# ── the CEO channels: the Discord and the Slack bridges ──────────────────
# These answered from server.py's if/elif chain until task #41. The move
# changes nothing: the same status codes, the same bodies and the same gate
# of the server (the registry answers after the auth gate of do_POST and
# after the origin guard, exactly where the chain did).


def _raw_body(handler) -> dict:
    """The body, read the way the chain read it.

    The chain read the JSON and used it as a dict without checking its type:
    a body that is a JSON array raised, and the server answered 500. That is
    kept here, so the move does not change a single answer.
    """
    try:
        return handler._read_json()
    except Exception:
        return {}


@router.get("/api/discord/status")
def discord_bridge_status(handler) -> None:
    """GET /api/discord/status — the Discord bridge of the Holding CEO."""
    from . import discord_bridge
    handler._send(200, json.dumps(discord_bridge.status(), default=str).encode(),
                  "application/json")


@router.get("/api/slack/status")
def slack_bridge_status(handler) -> None:
    """GET /api/slack/status — the Slack bridge of the Holding CEO."""
    from . import slack_bridge
    handler._send(200, json.dumps(slack_bridge.status(), default=str).encode(),
                  "application/json")


@router.post("/api/slack/test_send")
def slack_test_send(handler) -> None:
    """POST /api/slack/test_send — a test message through the Slack bridge."""
    from . import slack_bridge
    payload = _raw_body(handler)
    target_id = (payload.get("channel_id") or payload.get("target_id") or "").strip()
    text = (payload.get("text") or "👋 test from ConductLoop").strip()
    if not target_id:
        handler._send(400, b'{"error":"channel_id required"}', "application/json")
        return
    out = slack_bridge.send_message(target_id, text)
    handler._send(200, json.dumps(out, default=str).encode(), "application/json")


@router.post("/api/slack/webhook")
def slack_webhook(handler) -> None:
    """POST /api/slack/webhook — the Slack Events API webhook.

    Fail closed: every request is refused unless SLACK_SIGNING_SECRET is
    configured and X-Slack-Signature verifies over the raw body. Without the
    secret the answer is 503; a signature that does not verify is 401.
    """
    from urllib.parse import parse_qs, urlparse

    from . import slack_bridge
    query = urlparse(handler.path).query
    secret = None
    if query:
        secret = (parse_qs(query).get("secret") or [None])[0]
    try:
        length = int(handler.headers.get("Content-Length", "0") or 0)
    except ValueError:
        length = -1
    if length < 0 or length > 1024 * 1024:
        handler._send(413, b'{"error":"body too large"}', "application/json")
        return
    raw = handler.rfile.read(length) if length else b""
    ok, reason = slack_bridge.authorize_request(
        body=raw, timestamp=handler.headers.get("X-Slack-Request-Timestamp"),
        signature=handler.headers.get("X-Slack-Signature"), query_secret=secret)
    if not ok:
        status = 503 if reason == "signing_secret_not_configured" else 401
        handler._send(status, json.dumps({"error": reason}).encode(), "application/json")
        return
    try:
        payload = json.loads(raw.decode("utf-8") or "{}")
    except Exception:
        payload = {}
    if isinstance(payload, dict) and payload.get("type") == "url_verification":
        handler._send(200, json.dumps({"challenge": str(payload.get("challenge") or "")}).encode(),
                      "application/json")
        return
    out = slack_bridge.handle_event(payload if isinstance(payload, dict) else {})
    handler._send(200, json.dumps(out, default=str).encode(), "application/json")


@router.post("/api/discord/test_send")
def discord_test_send(handler) -> None:
    """POST /api/discord/test_send — a test message through the Discord bridge."""
    from . import discord_bridge
    payload = _raw_body(handler)
    content = (payload.get("content") or "👋 Holding CEO bridge online (test).").strip()
    username = (payload.get("username") or "ConductLoop Holding CEO").strip()
    out = discord_bridge.send_message(content, username=username)
    handler._send(200, json.dumps(out, default=str).encode(), "application/json")


@router.post("/api/discord/webhook")
def discord_webhook(handler) -> None:
    """POST /api/discord/webhook — the inbound webhook of the Discord bridge.

    The token of the bridge (``X-Discord-Token``) is the only credential:
    without it the answer is 403.
    """
    from . import discord_bridge
    token_header = handler.headers.get("X-Discord-Token")
    if not discord_bridge._authorized(token_header):
        handler._send(403, b'{"error":"unauthorized"}', "application/json")
        return
    try:
        length = int(handler.headers.get("Content-Length", "0"))
        body = handler.rfile.read(length).decode("utf-8") if length else ""
        update = json.loads(body) if body else {}
    except Exception as e:
        handler._send(400, json.dumps({"error": f"bad json: {e}"}).encode(), "application/json")
        return
    try:
        result = discord_bridge.handle_update(update)
        handler._send(200, json.dumps(result, default=str).encode(), "application/json")
    except Exception as e:
        handler._send(500, json.dumps({"error": str(e)}).encode(), "application/json")


@router.post("/api/discord/broadcast")
def discord_broadcast(handler) -> None:
    """POST /api/discord/broadcast — a message to the Discord bridge."""
    from . import discord_bridge
    payload = _raw_body(handler)
    content = (payload.get("content") or "").strip()
    if not content:
        handler._send(400, b'{"error":"content required"}', "application/json")
        return
    out = discord_bridge.send_message(content)
    handler._send(200, json.dumps(out, default=str).encode(), "application/json")

