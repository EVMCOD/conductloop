"""The channels group, out of the monolith (task #42).

Two families of routes live in ``ops_dashboard/routes_channels.py``, on the
shared route registry:

* ``/api/channels*`` — the chat channels the chairman pairs with (Telegram
  and Discord): their status, the on/off switch, the pairing code, the
  default agent and the list of the members of a paired group;
* ``/api/discord/*`` and ``/api/slack/*`` — the bridges the Holding CEO
  talks through.

This file pins what the extraction must not change:

* the same routes, with the same methods;
* the same answers: the same status codes and the same bodies (the status of
  both channels, the pairing code and its instructions, the default agent,
  the members of a group, the answers of the bridges);
* the same rules: a channel that is off cannot be paired, a peer id that is
  not a number is refused, a private chat has no list of members, and the
  Slack webhook fails closed without a signing secret;
* the same security: the page is local-only, and the Discord webhook needs
  its token.

The people in the fixtures are fictional on purpose (``alex``, ``northwind``):
no name of the team is used here.
"""
from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

# The routes of the module, as they are registered on the shared registry.
CHANNEL_ROUTES = (
    # the page
    ("GET", "/channels"),
    ("GET", "/channels.css"),
    # the chat channels
    ("GET", "/api/channels"),
    ("POST", "/api/channels/telegram/enable"),
    ("POST", "/api/channels/telegram/disable"),
    ("POST", "/api/channels/telegram/pairing"),
    ("POST", "/api/channels/telegram/default-agent"),
    ("DELETE", "/api/channels/telegram/peers/<peer_row>"),
    ("POST", "/api/channels/telegram/peers/<peer_row>/members"),
    ("DELETE", "/api/channels/telegram/peers/<peer_row>/members/<user_id>"),
    ("POST", "/api/channels/discord/enable"),
    ("POST", "/api/channels/discord/disable"),
    ("POST", "/api/channels/discord/pairing"),
    ("POST", "/api/channels/discord/default-agent"),
    ("DELETE", "/api/channels/discord/peers/<peer_row>"),
    ("POST", "/api/channels/discord/peers/<peer_row>/members"),
    ("DELETE", "/api/channels/discord/peers/<peer_row>/members/<user_id>"),
    # the bridges of the Holding CEO
    ("GET", "/api/discord/status"),
    ("POST", "/api/discord/test_send"),
    ("POST", "/api/discord/webhook"),
    ("POST", "/api/discord/broadcast"),
    ("GET", "/api/slack/status"),
    ("POST", "/api/slack/test_send"),
    ("POST", "/api/slack/webhook"),
)


class FakeHandler:
    """The part of ``DashboardHandler`` that the channels routes use.

    The routes are called through the shared registry, so the paths and their
    patterns are tested too; this object only stands in for the request.
    """

    def __init__(self, method: str = "GET", path: str = "/api/channels", *,
                 body: bytes = b"", headers: dict | None = None, local: bool = True):
        self.command = method
        self.path = path
        self.headers = {"Host": "127.0.0.1:7777", "Content-Type": "application/json"}
        self.headers.update(headers or {})
        if body:
            self.headers["Content-Length"] = str(len(body))
        self.rfile = io.BytesIO(body)
        self._local = local
        self.sent: tuple | None = None

    def _is_local(self) -> bool:
        return self._local

    def _send(self, status: int, body: bytes, content_type: str = "text/html",
              headers: dict | None = None) -> None:
        self.sent = (status, body, content_type, headers)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            return json.loads(raw or b"{}")
        except Exception:
            return {}


def _call(method: str, path: str, *, body: bytes = b"", headers: dict | None = None,
          local: bool = True) -> tuple:
    """Send a request to the registry and return what was answered."""
    from ops_dashboard.routing import router

    handler = FakeHandler(method, path, body=body, headers=headers, local=local)
    # The server dispatches on the path without the query; the route reads the
    # query out of ``handler.path``.
    assert router.dispatch(handler, method, path.split("?", 1)[0]), (method, path)
    assert handler.sent is not None, (method, path)
    return handler.sent


def _get(path: str, **kw) -> tuple:
    return _call("GET", path, **kw)


def _post(path: str, body: dict | None = None, **kw) -> tuple:
    raw = b"" if body is None else json.dumps(body).encode()
    return _call("POST", path, body=raw, **kw)


def _raw_post(path: str, raw: bytes, **kw) -> tuple:
    """A POST whose body is exactly these bytes (not JSON-encoded first)."""
    return _call("POST", path, body=raw, **kw)


def _delete(path: str, **kw) -> tuple:
    return _call("DELETE", path, **kw)


def _json(sent: tuple) -> dict:
    return json.loads(sent[1] or b"{}")


@pytest.fixture()
def db(tmp_path, monkeypatch):
    """A throwaway database with the channel tables."""
    from ops_dashboard import db as _db
    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "channels.db")
    _db.init_db()
    return _db


@pytest.fixture()
def agent(db):
    """An agent of the team: the default agent of a channel."""
    team_id = db.create_team("northwind-team", "Northwind")
    return db.add_member(team_id, "Alex", type="ai_agent", role="research")


def _fake_telegram_transport(username: str):
    """The Telegram Bot API, in memory: only ``getMe`` is answered."""
    def transport(url: str, payload: dict, timeout: float) -> dict:
        assert url.startswith("https://api.telegram.org/bot")
        assert url.rsplit("/", 1)[1] == "getMe"
        return {"ok": True, "result": {"id": 1, "username": username}}
    return transport


def _fake_discord_transport(username: str):
    """The Discord REST API, in memory: only ``/users/@me`` is answered."""
    def transport(method: str, url: str, payload: dict | None, timeout: float,
                  headers: dict) -> dict:
        assert method == "GET"
        assert url.startswith("https://discord.com/api/v10/")
        assert url.endswith("/users/@me")
        return {"id": "1", "username": username}
    return transport


def _fake_token(channel) -> str:
    """A token of the shape the vault expects (never a real one)."""
    if channel.TOKEN_NAME.endswith("telegram.bot_token"):
        return "123456789:" + "fakefakefake" * 3
    return "northwind" + "a" * 20 + "." + "b" * 8 + "." + "c" * 25


def _turn_on(channel, monkeypatch, username: str = "northwind_bot") -> None:
    """Put a token in the vault and turn the channel on."""
    from ops_dashboard import credentials

    credentials.set_secret(channel.TOKEN_NAME, _fake_token(channel))
    if channel.CHANNEL == "telegram":
        monkeypatch.setattr(channel, "_urllib_transport", _fake_telegram_transport(username))
    else:
        monkeypatch.setattr(channel, "_urllib_transport", _fake_discord_transport(username))
    assert channel.enable()["ok"] is True


# ── the group is registered, not in the if/elif anymore ───────────────────

def test_the_channel_routes_are_registered():
    """The group left the if/elif chain: it is on the shared registry now."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router
    registered = set(router.registered())
    for method, path in CHANNEL_ROUTES:
        assert (method, path) in registered, (method, path)


def test_the_monolith_does_not_grow_the_channels_group_back():
    """The point of the move: server.py does not answer the group any more."""
    src = (Path(__file__).resolve().parent.parent / "ops_dashboard" / "server.py").read_text(
        encoding="utf-8")
    for gone in ('path == "/api/channels"',
                 'path == "/api/discord/status"',
                 'path == "/api/slack/status"',
                 'path == "/api/discord/webhook"',
                 'path == "/api/slack/webhook"',
                 'path == "/api/discord/test_send"',
                 'path == "/api/slack/test_send"',
                 'path == "/api/discord/broadcast"'):
        assert gone not in src, gone


# ── the status of the channels (/api/channels) ────────────────────────────

def test_the_status_answers_with_both_channels(db):
    sent = _get("/api/channels")
    assert sent[0] == 200
    body = _json(sent)
    assert body["ok"] is True
    assert set(body["channels"]) == {"telegram", "discord"}


def test_the_status_never_shows_the_token(db):
    """The status says where the token is, never what it is."""
    body = _json(_get("/api/channels"))
    for name in ("telegram", "discord"):
        channel = body["channels"][name]
        assert channel["token_name"]
        assert ":" not in str(channel.get("token") or "")


def test_the_status_lists_the_agents(db, agent):
    body = _json(_get("/api/channels"))
    assert [a["id"] for a in body["agents"]] == [agent]
    assert body["agents"][0]["name"] == "Alex"


def test_a_channel_that_was_never_touched_is_off(db):
    body = _json(_get("/api/channels"))
    assert body["channels"]["telegram"]["enabled"] is False
    assert body["channels"]["discord"]["enabled"] is False


# ── the on/off switch ─────────────────────────────────────────────────────

def test_enabling_without_a_token_is_refused(db):
    """No token, no channel: the answer says where the token goes."""
    sent = _post("/api/channels/telegram/enable")
    assert sent[0] == 400
    body = _json(sent)
    assert body["ok"] is False
    assert body["error"] == "no_token"


def test_enabling_turns_the_channel_on(db, monkeypatch):
    from ops_dashboard.channels import telegram

    _turn_on(telegram, monkeypatch)
    body = _json(_post("/api/channels/telegram/enable"))
    assert body["ok"] is True
    assert body["enabled"] is True
    assert body["bot_username"] == "northwind_bot"


def test_disabling_turns_the_channel_off(db, monkeypatch):
    from ops_dashboard.channels import telegram

    _turn_on(telegram, monkeypatch)
    body = _json(_post("/api/channels/telegram/disable"))
    assert body["ok"] is True
    assert body["enabled"] is False


def test_the_discord_channel_turns_on_and_off(db, monkeypatch):
    from ops_dashboard.channels import discord

    _turn_on(discord, monkeypatch, username="northwind_discord")
    body = _json(_post("/api/channels/discord/enable"))
    assert body["ok"] is True
    assert body["enabled"] is True
    body = _json(_post("/api/channels/discord/disable"))
    assert body["enabled"] is False


# ── the pairing code ──────────────────────────────────────────────────────

def test_a_channel_that_is_off_cannot_be_paired(db):
    """The pairing code is refused while the channel is off."""
    sent = _post("/api/channels/telegram/pairing")
    assert sent[0] == 409
    body = _json(sent)
    assert body["ok"] is False
    assert body["error"] == "disabled"


def test_the_pairing_code_is_answered_when_the_channel_is_on(db, monkeypatch):
    from ops_dashboard.channels import telegram

    _turn_on(telegram, monkeypatch)
    sent = _post("/api/channels/telegram/pairing")
    assert sent[0] == 200
    body = _json(sent)
    assert body["ok"] is True
    assert len(body["code"]) == 8
    assert body["bot_username"] == "northwind_bot"
    assert body["code"] in body["instructions"]


def test_the_discord_pairing_code_needs_the_channel_on(db):
    sent = _post("/api/channels/discord/pairing")
    assert sent[0] == 409
    assert _json(sent)["error"] == "disabled"


def test_the_pairing_code_is_never_stored_in_the_clear(db, monkeypatch):
    """Only the hash of the code is kept: the code itself is shown once."""
    from ops_dashboard.channels import store, telegram

    _turn_on(telegram, monkeypatch)
    code = _json(_post("/api/channels/telegram/pairing"))["code"]
    settings = store.settings(telegram.CHANNEL)
    assert settings["pairing_hash"]
    assert code not in str(settings["pairing_hash"])
    assert code not in json.dumps(settings, default=str)


# ── the default agent of a channel ────────────────────────────────────────

def test_the_default_agent_of_an_unknown_id_is_refused(db):
    sent = _post("/api/channels/telegram/default-agent", {"agent_id": 999999})
    assert sent[0] == 400
    body = _json(sent)
    assert body["ok"] is False
    assert body["error"] == "bad_agent"


def test_an_agent_that_is_not_an_agent_is_refused(db):
    """A human of the team is not an agent: the channel would have nobody."""
    from ops_dashboard.channels import telegram

    team_id = db.create_team("northwind-team", "Northwind")
    human = db.add_member(team_id, "Northwind Human", type="human")
    sent = _post("/api/channels/telegram/default-agent", {"agent_id": human})
    assert sent[0] == 400
    assert _json(sent)["error"] == "bad_agent"
    assert telegram.status()["default_agent_id"] is None


def test_the_default_agent_is_stored(db, agent):
    body = _json(_post("/api/channels/telegram/default-agent", {"agent_id": agent}))
    assert body["ok"] is True
    assert body["default_agent_id"] == agent
    assert body["default_agent"] == "Alex"


def test_the_default_agent_can_be_cleared(db, agent):
    _post("/api/channels/telegram/default-agent", {"agent_id": agent})
    body = _json(_post("/api/channels/telegram/default-agent", {"agent_id": None}))
    assert body["ok"] is True
    assert body["default_agent_id"] is None


def test_a_default_agent_that_is_not_a_number_is_refused(db):
    sent = _post("/api/channels/telegram/default-agent", {"agent_id": "northwind"})
    assert sent[0] == 400
    assert _json(sent)["error"] == "bad_agent"


# ── the paired chats (peers) ──────────────────────────────────────────────

def _pair_a_peer(channel: str, peer_id: str, chat_type: str = "group") -> int:
    """A paired chat, the way the bot writes it when somebody pairs."""
    from ops_dashboard import db as _db

    with _db.db() as conn:
        cur = conn.execute(
            "INSERT INTO channel_peers (channel, peer_id, label, paired_at, last_seen_at, "
            "chat_type) VALUES (?, ?, ?, 0, 0, ?)",
            (channel, peer_id, "Northwind", chat_type))
        return int(cur.lastrowid)


def test_unpairing_a_peer_that_is_not_a_number_is_refused(db):
    sent = _delete("/api/channels/telegram/peers/northwind")
    assert sent[0] == 400
    assert _json(sent)["error"] == "bad_request"


def test_unpairing_a_peer_that_does_not_exist_is_a_404(db):
    sent = _delete("/api/channels/telegram/peers/999999")
    assert sent[0] == 404
    assert _json(sent)["error"] == "not_found"


def test_unpairing_removes_the_paired_chat(db):
    row_id = _pair_a_peer("telegram", "42", "private")
    body = _json(_delete("/api/channels/telegram/peers/" + str(row_id)))
    assert body["ok"] is True
    assert body["peers"] == []


def test_a_private_chat_has_no_list_of_members(db):
    """Only a group has a list of members."""
    row_id = _pair_a_peer("telegram", "42", "private")
    sent = _post("/api/channels/telegram/peers/" + str(row_id) + "/members", {"user_id": 7})
    assert sent[0] == 400
    body = _json(sent)
    assert body["ok"] is False
    assert body["error"] == "not_a_group"


# ── the members of a paired group ─────────────────────────────────────────

def test_a_member_is_added_to_the_group(db):
    row_id = _pair_a_peer("telegram", "42", "group")
    body = _json(_post("/api/channels/telegram/peers/" + str(row_id) + "/members",
                       {"user_id": 7, "username": "alex"}))
    assert body["ok"] is True
    peers = {p["peer_id"]: p for p in body["peers"]}
    assert [m["user_id"] for m in peers["42"]["members"] if m["allowed"]] == ["7"]


def test_a_member_that_is_not_a_number_is_refused(db):
    row_id = _pair_a_peer("telegram", "42", "group")
    sent = _post("/api/channels/telegram/peers/" + str(row_id) + "/members",
                 {"user_id": "northwind"})
    assert sent[0] == 400
    body = _json(sent)
    assert body["ok"] is False
    assert body["error"] == "bad_user_id"


def test_a_member_whose_id_is_a_boolean_is_refused(db):
    """``True`` is an int in Python, but it is not a Telegram user id."""
    row_id = _pair_a_peer("telegram", "42", "group")
    sent = _post("/api/channels/telegram/peers/" + str(row_id) + "/members", {"user_id": True})
    assert sent[0] == 400
    assert _json(sent)["error"] == "bad_user_id"


def test_a_member_of_a_group_that_does_not_exist_is_a_404(db):
    sent = _post("/api/channels/telegram/peers/999999/members", {"user_id": 7})
    assert sent[0] == 404
    assert _json(sent)["error"] == "not_found"


def test_a_member_is_removed_from_the_group(db):
    row_id = _pair_a_peer("telegram", "42", "group")
    _post("/api/channels/telegram/peers/" + str(row_id) + "/members", {"user_id": 7})
    body = _json(_delete("/api/channels/telegram/peers/" + str(row_id) + "/members/7"))
    assert body["ok"] is True
    peers = {p["peer_id"]: p for p in body["peers"]}
    assert [m for m in peers["42"]["members"] if m["allowed"]] == []


def test_removing_somebody_who_is_not_on_the_list_is_a_404(db):
    row_id = _pair_a_peer("telegram", "42", "group")
    sent = _delete("/api/channels/telegram/peers/" + str(row_id) + "/members/7")
    assert sent[0] == 404
    assert _json(sent)["error"] == "not_found"


def test_the_discord_channel_has_the_same_shape(db):
    """Discord answers like Telegram: same rules, same answers."""
    row_id = _pair_a_peer("discord", "42", "group")
    body = _json(_post("/api/channels/discord/peers/" + str(row_id) + "/members",
                       {"user_id": 7, "username": "alex"}))
    assert body["ok"] is True
    peers = {p["peer_id"]: p for p in body["peers"]}
    assert [m["user_id"] for m in peers["42"]["members"] if m["allowed"]] == ["7"]
    body = _json(_delete("/api/channels/discord/peers/" + str(row_id) + "/members/7"))
    assert body["ok"] is True


def test_the_discord_channel_refuses_a_private_chat(db):
    row_id = _pair_a_peer("discord", "42", "private")
    sent = _post("/api/channels/discord/peers/" + str(row_id) + "/members", {"user_id": 7})
    assert sent[0] == 400
    assert _json(sent)["error"] == "not_a_group"


def test_unpairing_a_group_takes_its_member_list_with_it(db):
    from ops_dashboard.channels import store

    row_id = _pair_a_peer("telegram", "42", "group")
    _post("/api/channels/telegram/peers/" + str(row_id) + "/members", {"user_id": 7})
    _delete("/api/channels/telegram/peers/" + str(row_id))
    assert store.members("telegram", "42") == []


# ── the bridges of the Holding CEO ─────────────────────────────────────────

def test_the_discord_bridge_answers_its_status(db):
    sent = _get("/api/discord/status")
    assert sent[0] == 200
    body = _json(sent)
    assert "configured" in body
    assert "last_delivery" in body


def test_the_slack_bridge_answers_its_status(db):
    sent = _get("/api/slack/status")
    assert sent[0] == 200
    body = _json(sent)
    assert "configured" in body
    assert "signing_secret_configured" in body


def test_a_slack_test_message_without_a_channel_is_refused(db):
    sent = _post("/api/slack/test_send", {"text": "hello"})
    assert sent[0] == 400
    assert _json(sent)["error"] == "channel_id required"


def test_a_slack_test_message_is_sent(db, monkeypatch):
    from ops_dashboard import slack_bridge

    seen: list[tuple] = []
    monkeypatch.setattr(slack_bridge, "send_message",
                        lambda channel_id, text: seen.append((channel_id, text))
                        or {"ok": True, "ts": "1"})
    body = _json(_post("/api/slack/test_send", {"channel_id": "C123", "text": "hello"}))
    assert body["ok"] is True
    assert seen == [("C123", "hello")]


def test_the_slack_webhook_fails_closed_without_a_signing_secret(db, monkeypatch):
    """No signing secret: every inbound request is refused."""
    monkeypatch.delenv("SLACK_SIGNING_SECRET", raising=False)
    sent = _post("/api/slack/webhook", {"type": "url_verification"})
    assert sent[0] == 503
    assert _json(sent)["error"] == "signing_secret_not_configured"


def test_the_slack_webhook_refuses_a_signature_that_does_not_verify(db, monkeypatch):
    import time

    monkeypatch.setenv("SLACK_SIGNING_SECRET", "northwind-secret")
    ts = str(int(time.time()))
    sent = _post("/api/slack/webhook", {"type": "url_verification"},
                 headers={"X-Slack-Request-Timestamp": ts, "X-Slack-Signature": "v0=nope"})
    assert sent[0] == 401
    assert _json(sent)["error"] == "bad_signature"


def test_the_slack_webhook_refuses_a_stale_timestamp(db, monkeypatch):
    """Slack's replay window: an old request is refused even with a good body."""
    monkeypatch.setenv("SLACK_SIGNING_SECRET", "northwind-secret")
    sent = _post("/api/slack/webhook", {"type": "url_verification"},
                 headers={"X-Slack-Request-Timestamp": "1", "X-Slack-Signature": "v0=nope"})
    assert sent[0] == 401
    assert _json(sent)["error"] == "stale_timestamp"


def test_the_slack_webhook_answers_the_url_verification(db, monkeypatch):
    import hashlib
    import hmac
    import time

    monkeypatch.setenv("SLACK_SIGNING_SECRET", "northwind-secret")
    body = json.dumps({"type": "url_verification", "challenge": "northwind"}).encode()
    ts = str(int(time.time()))
    digest = hmac.new(b"northwind-secret", b"v0:" + ts.encode() + b":" + body,
                       hashlib.sha256).hexdigest()
    sent = _raw_post("/api/slack/webhook", body,
                      headers={"X-Slack-Request-Timestamp": ts,
                               "X-Slack-Signature": "v0=" + digest})
    assert sent[0] == 200
    assert _json(sent)["challenge"] == "northwind"


def test_a_discord_message_without_content_is_refused(db):
    sent = _post("/api/discord/broadcast", {"content": "   "})
    assert sent[0] == 400
    assert _json(sent)["error"] == "content required"


def test_a_discord_broadcast_is_sent(db, monkeypatch):
    from ops_dashboard import discord_bridge

    seen: list[str] = []
    monkeypatch.setattr(discord_bridge, "send_message",
                        lambda content, **kw: seen.append(content) or {"ok": True})
    body = _json(_post("/api/discord/broadcast", {"content": "hello"}))
    assert body["ok"] is True
    assert seen == ["hello"]


def test_the_discord_webhook_needs_its_token(db, monkeypatch):
    monkeypatch.setenv("DISCORD_INBOUND_TOKEN", "northwind-token")
    sent = _post("/api/discord/webhook", {"content": "hello"})
    assert sent[0] == 403
    assert _json(sent)["error"] == "unauthorized"


def test_the_discord_webhook_answers_with_its_token(db, monkeypatch):
    from ops_dashboard import discord_bridge

    monkeypatch.setenv("DISCORD_INBOUND_TOKEN", "northwind-token")
    seen: list[dict] = []
    monkeypatch.setattr(discord_bridge, "handle_update",
                        lambda update: seen.append(update) or {"ok": True})
    sent = _post("/api/discord/webhook", {"content": "hello"},
                 headers={"X-Discord-Token": "northwind-token"})
    assert sent[0] == 200
    assert _json(sent)["ok"] is True
    assert seen == [{"content": "hello"}]


def test_the_discord_webhook_refuses_a_body_that_is_not_json(db, monkeypatch):
    monkeypatch.delenv("DISCORD_INBOUND_TOKEN", raising=False)
    sent = _call("POST", "/api/discord/webhook", body=b"not json")
    assert sent[0] == 400
    assert "bad json" in _json(sent)["error"]


# ── the page ──────────────────────────────────────────────────────────────

def test_the_channels_page_is_local_only(db):
    """The page shows the channels of this machine: only this machine."""
    sent = _get("/channels", local=False)
    assert sent[0] == 403
    assert _json(sent)["error"] == "local_only"


def test_the_channels_page_answers_with_its_strict_csp(db):
    sent = _get("/channels")
    assert sent[0] == 200
    headers = sent[3] or {}
    assert "default-src 'self'" in headers["Content-Security-Policy"]


def test_the_stylesheet_of_the_page_is_served(db):
    sent = _get("/channels.css")
    assert sent[0] == 200
    assert sent[2] == "text/css; charset=utf-8"
