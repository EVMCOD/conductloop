"""The channels routes over the wire (task #132).

Two families of routes live in ``ops_dashboard/routes_channels.py``, on the
shared route registry: ``/api/channels*`` — the chat channels the chairman
pairs with (Telegram and Discord): their status, the on/off switch, the
pairing code, the default agent and the members of a paired group — and
``/api/discord/*`` and ``/api/slack/*``, the bridges of the Holding CEO.

Every route of the group is asked here over HTTP — the real handler on an
ephemeral port — with the bodies a request can carry: the good ones, the
empty ones, the broken ones (a body that is not JSON, a body that is not an
object) and the names that are not there. Every answer must be a status of
its own (200, 400, 404, 409), never a 500 with the traceback of the server:
the Channels page asks these answers on every visit, and a broken answer
there is a broken page.

The people in the fixtures are fictional on purpose (``alex``, ``northwind``):
no name of the team is used here.
"""
from __future__ import annotations

import json
import socket
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest
from fake_home import fake_home

# The routes of the module, as they are registered on the shared registry.
CHANNEL_ROUTES = (
    ("GET", "/channels"), ("GET", "/channels.css"), ("GET", "/api/channels"),
    ("POST", "/api/channels/telegram/enable"), ("POST", "/api/channels/telegram/disable"),
    ("POST", "/api/channels/telegram/pairing"), ("POST", "/api/channels/telegram/default-agent"),
    ("DELETE", "/api/channels/telegram/peers/<peer_row>"),
    ("POST", "/api/channels/telegram/peers/<peer_row>/members"),
    ("DELETE", "/api/channels/telegram/peers/<peer_row>/members/<user_id>"),
    ("POST", "/api/channels/discord/enable"), ("POST", "/api/channels/discord/disable"),
    ("POST", "/api/channels/discord/pairing"), ("POST", "/api/channels/discord/default-agent"),
    ("DELETE", "/api/channels/discord/peers/<peer_row>"),
    ("POST", "/api/channels/discord/peers/<peer_row>/members"),
    ("DELETE", "/api/channels/discord/peers/<peer_row>/members/<user_id>"),
    ("GET", "/api/discord/status"), ("POST", "/api/discord/test_send"),
    ("POST", "/api/discord/webhook"), ("POST", "/api/discord/broadcast"),
    ("GET", "/api/slack/status"), ("POST", "/api/slack/test_send"),
    ("POST", "/api/slack/webhook"),
)

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = ("Traceback (most recent call last)", "internal server error")

ALEX = "alex"
NORTHWIND = "northwind"        # the names that are not there
API = "/api/channels"


def _req(base: str, path: str, method: str = "GET", *, raw: bytes | None = None,
         headers: dict | None = None):
    """(status, the body, the content type) of a request.

    A 400, a 404 or a 500 is a status and not an exception: the tests are
    about them. ``raw`` is the body of the request as it goes on the wire.
    """
    req = urllib.request.Request(f"{base}{path}", data=raw, method=method)
    if raw is not None:
        req.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read(), r.headers.get("Content-Type")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type")


def _body(payload) -> bytes:
    """The body of a request, as it goes on the wire."""
    return json.dumps(payload).encode()


@pytest.fixture()
def server(tmp_path, monkeypatch):
    """The real handler on an ephemeral port, on a throwaway machine: its own
    database, its own home and its own secrets. The keychain of the machine
    that runs the test is never touched."""
    from ops_dashboard import db as _db
    from ops_dashboard.server import DashboardHandler

    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "channels.db")
    _db.init_db()
    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPS_SECRETS_DIR", str(tmp_path / "secrets"))
    monkeypatch.setenv("OPS_DISABLE_KEYCHAIN", "1")
    fake_home(monkeypatch, tmp_path / "home")
    # The bridges answer the same way on every machine: the secrets of the
    # machine that runs the test are not the ones of the fixtures.
    monkeypatch.delenv("SLACK_SIGNING_SECRET", raising=False)
    monkeypatch.delenv("DISCORD_INBOUND_TOKEN", raising=False)
    (tmp_path / "home").mkdir()
    servers: list[ThreadingHTTPServer] = []

    def start(peer: str | None = None) -> str:
        class Handler(DashboardHandler):
            def setup(self):
                super().setup()
                if peer:
                    self.client_address = (peer, 51000)

            def log_message(self, *args):
                pass

        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        httpd.daemon_threads = True
        servers.append(httpd)
        threading.Thread(target=httpd.serve_forever, kwargs=dict(poll_interval=0.02),
                         daemon=True).start()
        return "http://127.0.0.1:" + str(port)

    yield start
    for httpd in servers:
        httpd.shutdown()


@pytest.fixture()
def agent(server):
    """An agent of the team: the default agent of a channel."""
    from ops_dashboard import db as _db

    team_id = _db.create_team("northwind-team", "Northwind")
    return _db.add_member(team_id, "Alex", type="ai_agent", role="research")


def _turn_on(channel, monkeypatch, username: str = "northwind_bot") -> None:
    """Put a token in the module and turn the channel on.

    The bot APIs are in memory: no network call leaves the machine.
    """
    if channel.CHANNEL == "telegram":
        def transport(url: str, payload: dict, timeout: float) -> dict:
            return dict(ok=True, result=dict(id=1, username=username))
    else:
        def transport(method: str, url: str, payload: dict | None, timeout: float,
                     headers: dict) -> dict:
            return dict(id="1", username=username)

    monkeypatch.setattr(channel, "token", lambda: "fake-token")
    monkeypatch.setattr(channel, "_urllib_transport", transport)


def _pair_a_peer(channel: str, peer_id: str, chat_type: str = "group") -> int:
    """A paired chat, the way the bot writes it when somebody pairs."""
    from ops_dashboard import db as _db

    with _db.db() as conn:
        cur = conn.execute(
            "INSERT INTO channel_peers (channel, peer_id, label, paired_at, last_seen_at, "
            "chat_type) VALUES (?, ?, ?, 0, 0, ?)",
            (channel, peer_id, "Northwind", chat_type))
        return int(cur.lastrowid)


# ── the group is registered, and it is this machine's own ─────────────────

def test_the_channel_routes_are_registered():
    """The group left the if/elif chain: it is on the shared registry now."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router

    registered = set(router.registered())
    for method, path in CHANNEL_ROUTES:
        assert (method, path) in registered, (method, path)


def test_the_group_is_local_only_and_same_origin(server):
    """The channels of the machine are the machine's own: the gate of the
    server answers a request that comes from another machine, and the guard
    of the group refuses a foreign Host (DNS rebinding) and a cross-site
    fetch."""
    st, body, _ = _req(server(peer="192.168.50.7"), API)
    assert st == 401 and json.loads(body)["error"] == "authentication required"
    st, body, _ = _req(server(peer="192.168.50.7"), "/channels")
    assert st == 401 and json.loads(body)["error"] == "authentication required"
    st, body, _ = _req(server(), API, headers=dict(Host="evil.example"))
    assert st == 421 and json.loads(body)["error"] == "invalid_host"
    headers = dict()
    headers["Sec-Fetch-Site"] = "cross-site"
    st, body, _ = _req(server(), API, headers=headers)
    assert st == 403
    assert json.loads(body)["error"] in ("forbidden_origin", "cross_site")


def test_the_page_and_its_stylesheet(server):
    """The page of the channels is a page of this machine only."""
    st, body, ctype = _req(server(), "/channels")
    assert st == 200 and "html" in ctype and b"<html" in body.lower()
    st, body, ctype = _req(server(), "/channels.css")
    assert st == 200 and "css" in ctype and body.strip()


# ── the status of the channels ────────────────────────────────────────────

def test_the_status_answers_with_both_channels_and_never_the_token(server, agent):
    st, body, ctype = _req(server(), API)
    assert st == 200 and "json" in ctype
    data = json.loads(body)
    assert data["ok"] is True
    assert set(data["channels"]) == set(("telegram", "discord"))
    assert [a["id"] for a in data["agents"]] == [agent]
    for name in ("telegram", "discord"):
        channel = data["channels"][name]
        assert channel["token_name"]
        assert ":" not in str(channel.get("token") or "")
        # A channel nobody touched is off.
        assert channel["enabled"] is False


# ── the switch, the pairing code and the default agent ────────────────────

def test_enabling_without_a_token_is_refused(server):
    """No token, no channel: the answer says where the token goes."""
    st, body, _ = _req(server(), f"{API}/telegram/enable", method="POST")
    assert st == 400
    assert json.loads(body)["error"] == "no_token"


def test_enabling_and_disabling_turns_the_channel_on_and_off(server, monkeypatch):
    from ops_dashboard.channels import telegram

    _turn_on(telegram, monkeypatch)
    data = json.loads(_req(server(), f"{API}/telegram/enable", method="POST")[1])
    assert data["ok"] is True and data["enabled"] is True
    assert data["bot_username"] == "northwind_bot"
    data = json.loads(_req(server(), f"{API}/telegram/disable", method="POST")[1])
    assert data["ok"] is True and data["enabled"] is False


def test_a_channel_that_is_off_cannot_be_paired(server):
    st, body, _ = _req(server(), f"{API}/telegram/pairing", method="POST")
    assert st == 409
    assert json.loads(body)["error"] == "disabled"


def test_the_pairing_code_is_answered_when_the_channel_is_on(server, monkeypatch):
    from ops_dashboard.channels import telegram

    _turn_on(telegram, monkeypatch)
    assert _req(server(), f"{API}/telegram/enable", method="POST")[0] == 200
    st, body, _ = _req(server(), f"{API}/telegram/pairing", method="POST")
    assert st == 200
    data = json.loads(body)
    assert data["ok"] is True and len(data["code"]) == 8
    assert data["code"] in data["instructions"]


def test_the_default_agent_of_an_unknown_id_is_refused(server):
    st, body, _ = _req(server(), f"{API}/telegram/default-agent", method="POST",
                       raw=_body(dict(agent_id=999999)))
    assert st == 400
    assert json.loads(body)["error"] == "bad_agent"


def test_the_default_agent_can_be_set_and_cleared(server, agent):
    data = json.loads(_req(server(), f"{API}/telegram/default-agent", method="POST",
                           raw=_body(dict(agent_id=agent)))[1])
    assert data["ok"] is True and data["default_agent_id"] == agent
    data = json.loads(_req(server(), f"{API}/telegram/default-agent", method="POST",
                           raw=_body(dict(agent_id=None)))[1])
    assert data["ok"] is True and data["default_agent_id"] is None


# ── the paired chats and their members ────────────────────────────────────

def test_a_member_is_added_to_a_group_and_removed_from_it(server):
    row_id = _pair_a_peer("telegram", "42", "group")
    data = json.loads(_req(server(), f"{API}/telegram/peers/{row_id}/members", method="POST",
                           raw=_body(dict(user_id=7, username=ALEX)))[1])
    assert data["ok"] is True
    peers = {p["peer_id"]: p for p in data["peers"]}
    assert [m["user_id"] for m in peers["42"]["members"] if m["allowed"]] == ["7"]
    data = json.loads(_req(server(), f"{API}/telegram/peers/{row_id}/members/7",
                           method="DELETE")[1])
    assert data["ok"] is True


def test_a_member_with_a_body_that_is_not_an_object_is_refused(server):
    """A body that is not an object is not a member.

    The guard of the request layer refuses it before the route runs (task
    #159): a 400 that says what is wrong.
    """
    row_id = _pair_a_peer("telegram", "42", "group")
    st, body, _ = _req(server(), f"{API}/telegram/peers/{row_id}/members", method="POST",
                       raw=b"[1, 2]")
    assert st == 400
    assert json.loads(body)["error"] == "body must be a JSON object"


def test_a_private_chat_has_no_list_of_members(server):
    """Only a group has a list of members."""
    row_id = _pair_a_peer("telegram", "42", "private")
    st, body, _ = _req(server(), f"{API}/telegram/peers/{row_id}/members", method="POST",
                       raw=_body(dict(user_id=7)))
    assert st == 400
    assert json.loads(body)["error"] == "not_a_group"


def test_unpairing_a_peer_takes_its_member_list_with_it(server):
    from ops_dashboard.channels import store

    row_id = _pair_a_peer("telegram", "42", "group")
    _req(server(), f"{API}/telegram/peers/{row_id}/members", method="POST",
         raw=_body(dict(user_id=7)))
    st, body, _ = _req(server(), f"{API}/telegram/peers/{row_id}", method="DELETE")
    assert st == 200 and json.loads(body)["ok"] is True
    assert store.members("telegram", "42") == []


# ── the bridges of the Holding CEO ─────────────────────────────────────────

def test_the_bridges_answer_their_status(server):
    for path in ("/api/discord/status", "/api/slack/status"):
        st, body, ctype = _req(server(), path)
        assert st == 200 and "json" in ctype
        data = json.loads(body)
        assert "configured" in data and "last_delivery" in data


def test_the_slack_webhook_fails_closed_without_a_signing_secret(server, monkeypatch):
    """No signing secret: every inbound request is refused."""
    monkeypatch.delenv("SLACK_SIGNING_SECRET", raising=False)
    st, body, _ = _req(server(), "/api/slack/webhook", method="POST",
                       raw=_body(dict(type="url_verification")))
    assert st == 503
    assert json.loads(body)["error"] == "signing_secret_not_configured"


def test_the_discord_webhook_needs_its_token(server, monkeypatch):
    monkeypatch.setenv("DISCORD_INBOUND_TOKEN", "northwind-token")
    st, body, _ = _req(server(), "/api/discord/webhook", method="POST",
                       raw=_body(dict(content="hello")))
    assert st == 403
    assert json.loads(body)["error"] == "unauthorized"


def test_a_failure_nobody_expected_is_not_a_500(server, monkeypatch):
    """A dependency that breaks answers with a status of its own: the reason
    stays in the log of the server, not in the body of the answer."""
    from ops_dashboard.channels import telegram

    def _boom(*args, **kwargs):
        raise RuntimeError("the database of northwind cannot be read")

    monkeypatch.setattr(telegram, "status", _boom)
    st, body, ctype = _req(server(), API)
    assert st == 503 and "json" in ctype
    assert json.loads(body)["error"] == "unavailable"
    assert "northwind" not in body.decode("utf-8")


# ── the sweep: every route of the group, with every body ──────────────────

def _case(label, method, path, raw=None, status=200, error=None, json_body=True):
    """One case of the sweep: what is asked, and what it must answer."""
    return (label, method, path, raw, status, error, json_body)


# Every route of the group with the bodies a request can carry: the good ones,
# the empty ones, the broken ones and the names that are not there. The answer
# of each of them is a status of its own, never the traceback of the server.
SWEEP = (
    _case("the page", "GET", "/channels"),
    _case("the stylesheet", "GET", "/channels.css"),
    _case("the status", "GET", API),
    _case("a name that is not there", "GET", f"{API}/{NORTHWIND}", status=404, error="not found", json_body=False),
    _case("the telegram switch on", "POST", f"{API}/telegram/enable", status=400, error="no_token"),
    _case("the telegram switch off", "POST", f"{API}/telegram/disable"),
    _case("the telegram pairing", "POST", f"{API}/telegram/pairing", status=409, error="disabled"),
    _case("the telegram default agent", "POST", f"{API}/telegram/default-agent", b"{}"),
    _case("the telegram default agent of a stranger", "POST", f"{API}/telegram/default-agent", _body(dict(agent_id=NORTHWIND)), status=400, error="bad_agent"),
    _case("the telegram default agent with a broken body", "POST", f"{API}/telegram/default-agent", b"{not json"),
    _case("the telegram default agent with a body that is not an object", "POST", f"{API}/telegram/default-agent", b"[1, 2]", status=400, error="body must be a JSON object"),
    _case("the telegram peer that is not a number", "DELETE", f"{API}/telegram/peers/{NORTHWIND}", status=400, error="bad_request"),
    _case("the telegram peer that is not there", "DELETE", f"{API}/telegram/peers/999999", status=404, error="not_found"),
    _case("the telegram peer that is too big to be a row", "DELETE", f"{API}/telegram/peers/99999999999999999999", status=404, error="not_found"),
    _case("the telegram member of a stranger", "POST", f"{API}/telegram/peers/999999/members", _body(dict(user_id=7)), status=404, error="not_found"),
    _case("the telegram member of a group that is not there", "POST", f"{API}/telegram/peers/{NORTHWIND}/members", _body(dict(user_id=7)), status=400, error="bad_request"),
    _case("the telegram member without an id", "POST", f"{API}/telegram/peers/1/members", b"{}", status=404, error="not_found"),
    _case("the telegram member with a broken body", "POST", f"{API}/telegram/peers/1/members", b"{not json", status=404, error="not_found"),
    _case("the telegram member with a body that is not an object", "POST", f"{API}/telegram/peers/1/members", b"[1, 2]", status=400, error="body must be a JSON object"),
    _case("the telegram member that is not on the list", "DELETE", f"{API}/telegram/peers/1/members/7", status=404, error="not_found"),
    _case("the discord switch on", "POST", f"{API}/discord/enable", status=400, error="no_token"),
    _case("the discord switch off", "POST", f"{API}/discord/disable"),
    _case("the discord pairing", "POST", f"{API}/discord/pairing", status=409, error="disabled"),
    _case("the discord default agent", "POST", f"{API}/discord/default-agent", b"{}"),
    _case("the discord peer that is not a number", "DELETE", f"{API}/discord/peers/{NORTHWIND}", status=400, error="bad_request"),
    _case("the discord peer that is not there", "DELETE", f"{API}/discord/peers/999999", status=404, error="not_found"),
    _case("the discord peer that is too big to be a row", "DELETE", f"{API}/discord/peers/99999999999999999999", status=404, error="not_found"),
    _case("the discord member of a stranger", "POST", f"{API}/discord/peers/999999/members", _body(dict(user_id=7)), status=404, error="not_found"),
    _case("the discord member without an id", "POST", f"{API}/discord/peers/1/members", b"{}", status=404, error="not_found"),
    _case("the discord member that is not on the list", "DELETE", f"{API}/discord/peers/1/members/7", status=404, error="not_found"),
    _case("the discord bridge status", "GET", "/api/discord/status"),
    _case("the discord test message", "POST", "/api/discord/test_send", b"{}"),
    _case("the discord test message with a broken body", "POST", "/api/discord/test_send", b"{not json"),
    _case("the discord test message with a body that is not an object", "POST", "/api/discord/test_send", b"[1, 2]", status=400, error="body must be a JSON object"),
    _case("the discord webhook", "POST", "/api/discord/webhook", b"{}"),
    _case("the discord webhook with a broken body", "POST", "/api/discord/webhook", b"{not json", status=400),
    _case("the discord webhook with a body that is not an object", "POST", "/api/discord/webhook", b"[1, 2]", status=400, error="body must be a JSON object"),
    _case("the discord broadcast without content", "POST", "/api/discord/broadcast", b"{}", status=400, error="content required"),
    _case("the discord broadcast with a body that is not an object", "POST", "/api/discord/broadcast", b"[1, 2]", status=400, error="body must be a JSON object"),
    _case("the slack bridge status", "GET", "/api/slack/status"),
    _case("the slack test message without a channel", "POST", "/api/slack/test_send", b"{}", status=400, error="channel_id required"),
    _case("the slack test message with a body that is not an object", "POST", "/api/slack/test_send", b"[1, 2]", status=400, error="body must be a JSON object"),
    _case("the slack webhook", "POST", "/api/slack/webhook", b"{}", status=503, error="signing_secret_not_configured"),
)


@pytest.mark.parametrize("label,method,path,raw,status,error,json_body", SWEEP,
                         ids=[s[0] for s in SWEEP])
def test_no_route_of_the_group_answers_with_a_server_error(server, label, method, path,
                                                            raw, status, error, json_body):
    """Every route of the group answers with a status and never with the
    traceback of the server: a 500 in the group is a broken page of the
    channels, and the page asks for these answers on every visit."""
    st, body, ctype = _req(server(), path, method=method, raw=raw)
    text = body.decode("utf-8", "replace")
    assert st == status, f"{method} {path} ({label}) answered {st}: {text[:300]}"
    assert not any(m in text for m in _ERROR_MARKERS), f"{method} {path} ({label}) leaked a traceback"
    assert ctype is not None, f"{method} {path} ({label}) answered without a content type"
    if path.startswith("/api/") and json_body:
        assert "json" in ctype, f"{method} {path} ({label}) answered {ctype}"
        data = json.loads(text)
        assert data is not None, f"{method} {path} ({label}) answered {text[:300]}"
        if error is not None:
            assert data.get("error") == error, f"{method} {path} ({label}) answered {text[:300]}"
