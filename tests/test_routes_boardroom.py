"""The Boardroom group, out of the monolith (task #36).

``/api/boardroom/*`` (and the todos of the panel) moved onto the shared route
registry (``ops_dashboard/routes_boardroom.py``). This file pins what the move
must not change:

* the same routes, with the same methods;
* the same answers: the same status codes and the same bodies (the inbox, the
  recap, the vault, the directory, the portfolio, the tools, the summary, the
  starter pack, the detail of a CEO, its channels, its autonomy, the wizard,
  the chat and the todos);
* the same corners of the old chain: an id that is not a number is a 400
  "bad ceo id", the words "chat" and "events" are not CEOs, and the tail of
  a path is still ignored where the old chain ignored it;
* the same security: the reads need a session from outside the machine, the
  writes need one too, and the inbox and the wizard are still the chairman's.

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
from pathlib import Path

import pytest

BOARDROOM_ROUTES = (
    ("GET", "/api/boardroom/inbox"),
    ("GET", "/api/boardroom/recap"),
    ("GET", "/api/boardroom/recap/refresh"),
    ("POST", "/api/boardroom/recap/refresh"),
    ("GET", "/api/boardroom/vault"),
    ("GET", "/api/boardroom/directory"),
    ("GET", "/api/boardroom/portfolio"),
    ("GET", "/api/boardroom/tools"),
    ("GET", "/api/boardroom/tools/suggest"),
    ("GET", "/api/boardroom/summary"),
    ("GET", "/api/boardroom/starter-pack"),
    ("GET", "/api/boardroom/ceo/<ceo_id>"),
    ("GET", "/api/boardroom/ceo/<ceo_id>/channels"),
    ("GET", "/api/boardroom/ceo/<ceo_id>/channels/stats"),
    ("GET", "/api/boardroom/ceo/<ceo_id>/events"),
    ("GET", "/api/boardroom/autonomy/<rest...>"),
    ("POST", "/api/boardroom/ceo/<ceo_id>/channels"),
    ("POST", "/api/boardroom/ceo/<ceo_id>/channels/test"),
    ("POST", "/api/boardroom/ceo/<ceo_id>/channels/inbound"),
    ("POST", "/api/boardroom/ceo/<ceo_id>/channels/<channel_id>"),
    ("POST", "/api/boardroom/ceo/<ceo_id>/<mid>/<channel_id>"),
    ("DELETE", "/api/boardroom/ceo/<ceo_id>/channels/<channel_id>"),
    ("DELETE", "/api/boardroom/ceo/<ceo_id>/<mid>/<channel_id>"),
    ("POST", "/api/boardroom/channels/route-inbound"),
    ("POST", "/api/boardroom/channels/stats"),
    ("POST", "/api/boardroom/seed-starter"),
    ("POST", "/api/boardroom/create"),
    ("POST", "/api/boardroom/ceo/<ceo_id>/chat"),
    ("POST", "/api/boardroom/ceo/<ceo_id>/<rest...>"),
    ("PUT", "/api/boardroom/autonomy/<rest...>"),
    ("GET", "/api/todos"),
)


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture()
def db(tmp_path, monkeypatch):
    from ops_dashboard import db as _db
    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "boardroom.db")
    _db.init_db()
    # The panel needs a team: the chairman's team owns the new CEOs.
    _db.create_team("panel", "The panel of the company")
    return _db


@pytest.fixture()
def server(db, tmp_path, monkeypatch):
    """The real handler on a real port; ``peer`` fakes where the request came
    from (another machine on the LAN)."""
    from ops_dashboard.server import DashboardHandler

    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path))
    # No provider, no network: the recap falls back to its static synthesis.
    monkeypatch.setenv("BRAIN_PROVIDER", "mock")
    servers: list[ThreadingHTTPServer] = []

    def start(peer: str | None = None) -> str:
        class Handler(DashboardHandler):
            def setup(self):
                super().setup()
                if peer:
                    self.client_address = (peer, 51000)

            def log_message(self, *args):
                pass

        port = _free_port()
        httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        servers.append(httpd)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{port}"

    yield start
    for httpd in servers:
        httpd.shutdown()


def _req(base: str, path: str, method: str = "GET", body=None, headers: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    hdrs = {"Content-Type": "application/json"}
    hdrs.update(headers or {})
    req = urllib.request.Request(f"{base}{path}", data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read(), r.headers.get("Content-Type")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type")


def _ceo(db, name: str = "alex") -> int:
    """One CEO of the panel."""
    from ops_dashboard import boardroom
    row = boardroom.create_ceo(name=name, project_slug=None,
                               persona_summary=f"{name} runs the panel")
    return int(row["id"])


def _session(db, *, chairman: bool = False, email: str = "alex@example.com") -> str:
    """A session of a user (the chairman, or a plain member of the staff)."""
    from ops_dashboard import db as _db
    user = _db.create_user(email=email, name="alex")
    uid = int(user["id"])
    if chairman:
        with _db.get_connection() as conn:
            conn.execute("UPDATE users SET is_chairman = 1 WHERE id = ?", (uid,))
            conn.commit()
    return _db.create_session(uid)


def _login(base: str, db, *, chairman: bool = False,
           email: str = "alex@example.com") -> tuple[str, str]:
    """A real login: the session cookie and the CSRF token that comes with it.

    The wizard is a write, and a write from another machine carries the CSRF
    double-submit (the cookie and the header). Logging in is the honest way
    to get both.
    """
    from ops_dashboard import db as _db
    _db.create_user(email=email, password="boardroom-pass", name="alex")
    if chairman:
        with _db.get_connection() as conn:
            conn.execute("UPDATE users SET is_chairman = 1 WHERE email = ?", (email,))
            conn.commit()
    req = urllib.request.Request(
        f"{base}/api/auth/login",
        data=json.dumps({"email": email, "password": "boardroom-pass"}).encode(),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        cookies = r.headers.get_all("Set-Cookie") or []
    jar: dict[str, str] = {}
    for cookie in cookies:
        name, _, rest = cookie.partition("=")
        jar[name.strip()] = rest.split(";")[0]
    return jar.get("ops_session", ""), jar.get("ops_csrf", "")


# ── the group is registered, not in the if/elif anymore ───────────────────

def test_the_boardroom_routes_are_registered():
    """The group left the if/elif chain: it is on the shared registry now."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router
    registered = set(router.registered())
    for method, path in BOARDROOM_ROUTES:
        assert (method, path) in registered, (method, path)


def test_the_monolith_does_not_grow_the_boardroom_group_back():
    """The point of the move: server.py does not answer the Boardroom group
    any more."""
    src = (Path(__file__).resolve().parent.parent / "ops_dashboard" / "server.py").read_text(
        encoding="utf-8")
    for gone in ('path == "/api/boardroom/inbox"', 'path == "/api/boardroom/recap"',
                 'path == "/api/boardroom/vault"', 'path == "/api/boardroom/directory"',
                 'path == "/api/boardroom/portfolio"', 'path == "/api/boardroom/tools"',
                 'path == "/api/boardroom/summary"', 'path == "/api/boardroom/starter-pack"',
                 'path == "/api/boardroom/create"', 'path == "/api/boardroom/seed-starter"',
                 'path == "/api/boardroom/channels/route-inbound"',
                 'path == "/api/boardroom/channels/stats"',
                 'path == "/api/todos"',
                 'path.startswith("/api/boardroom/")'):
        assert gone not in src, gone
    for gone in ("_boardroom_ceo_stream", "_boardroom_create", "_boardroom_chat",
                 "_boardroom_set_autonomy"):
        assert f"def {gone}" not in src, gone
        assert f"self.{gone}(" not in src, gone


# ── the panel: the inbox, the recap, the vault ────────────────────────────

def test_the_inbox_lists_the_panel(server, db):
    """GET /api/boardroom/inbox — the CEO that waits for the chairman."""
    cid = _ceo(db)
    st, body, ctype = _req(server(), "/api/boardroom/inbox")
    assert st == 200
    assert ctype == "application/json"
    items = json.loads(body)["items"]
    assert [c["id"] for c in items] == [cid]
    assert items[0]["name"] == "alex"


def test_the_recap_is_answered(server, db):
    """GET /api/boardroom/recap — the recap of the panel."""
    _ceo(db)
    st, body, ctype = _req(server(), "/api/boardroom/recap")
    assert st == 200
    assert ctype == "application/json"
    data = json.loads(body)
    assert data["ceos"]
    assert data["synthesis"]["text"]


def test_the_recap_can_be_regenerated(server, db):
    """GET /api/boardroom/recap/refresh — force a new synthesis (no cache)."""
    _ceo(db)
    st, body, ctype = _req(server(), "/api/boardroom/recap/refresh")
    assert st == 200
    assert ctype == "application/json"
    data = json.loads(body)
    assert data["synthesis"]["text"]
    assert data["regenerated_at"] > 0
    # The POST alias answers the same thing.
    st, body, _ = _req(server(), "/api/boardroom/recap/refresh", "POST", {})
    assert st == 200
    assert json.loads(body)["synthesis"]["text"]


def test_the_vault_is_answered(server, db):
    """GET /api/boardroom/vault — the files of the panel, with their filters."""
    _ceo(db)
    st, body, ctype = _req(server(), "/api/boardroom/vault?kind=note&member_id=0")
    assert st == 200
    assert ctype == "application/json"
    data = json.loads(body)
    assert "items" in data and "kinds" in data
    assert data["filters"]["kind"] == "note"
    assert data["filters"]["member_id"] is None


def test_the_vault_ignores_a_member_id_that_is_not_a_number(server, db):
    """The old chain read the filters with a guard: a bad one is no filter."""
    st, body, _ = _req(server(), "/api/boardroom/vault?member_id=northwind&since=northwind")
    assert st == 200
    filters = json.loads(body)["filters"]
    assert filters["member_id"] is None and filters["since"] is None


def test_the_directory_and_the_portfolio_are_answered(server, db):
    _ceo(db)
    st, body, ctype = _req(server(), "/api/boardroom/directory")
    assert st == 200
    assert ctype == "application/json"
    assert [c["name"] for c in json.loads(body)["items"]] == ["alex"]
    st, body, ctype = _req(server(), "/api/boardroom/portfolio")
    assert st == 200
    assert ctype == "application/json"
    assert "kpis" in json.loads(body)


def test_the_tools_of_the_panel_are_answered(server, db):
    """GET /api/boardroom/tools — the catalog, and what a project would want."""
    st, body, ctype = _req(server(), "/api/boardroom/tools")
    assert st == 200
    assert ctype == "application/json"
    assert isinstance(json.loads(body)["tools"], list)
    st, body, ctype = _req(server(), "/api/boardroom/tools/suggest?slug=northwind")
    assert st == 200
    assert ctype == "application/json"
    assert "tools" in json.loads(body)


def test_the_summary_counts_the_panel(server, db):
    """GET /api/boardroom/summary — the counters of the activity-bar badge."""
    _ceo(db)
    st, body, ctype = _req(server(), "/api/boardroom/summary")
    assert st == 200
    assert ctype == "application/json"
    data = json.loads(body)
    assert data["ceos_total"] == 1
    assert data["blocked"] == 0 and data["waiting"] == 0


def test_the_starter_pack_is_listed(server, db):
    """GET /api/boardroom/starter-pack — the curated CEOs of a fresh install."""
    st, body, ctype = _req(server(), "/api/boardroom/starter-pack")
    assert st == 200
    assert ctype == "application/json"
    assert isinstance(json.loads(body)["items"], list)


# ── one CEO ────────────────────────────────────────────────────────────────

def test_the_ceo_is_answered(server, db):
    """GET /api/boardroom/ceo/<id> — the thread, the tools and the state."""
    cid = _ceo(db)
    st, body, ctype = _req(server(), f"/api/boardroom/ceo/{cid}")
    assert st == 200
    assert ctype == "application/json"
    data = json.loads(body)
    assert data["id"] == cid and data["name"] == "alex"
    assert data["messages"] == []
    assert data["autonomy"]["default_tier"] == 2


def test_a_ceo_that_does_not_exist_is_a_404(server, db):
    st, body, ctype = _req(server(), "/api/boardroom/ceo/424242")
    assert st == 404
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "not found"


def test_a_ceo_id_that_is_not_a_number_is_a_400(server, db):
    """The old chain read the id out of the path first: "bad ceo id"."""
    st, body, ctype = _req(server(), "/api/boardroom/ceo/northwind")
    assert st == 400
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "bad ceo id"


def test_the_channels_of_a_ceo_are_answered(server, db):
    """GET /api/boardroom/ceo/<id>/channels — and their stats."""
    cid = _ceo(db)
    st, body, ctype = _req(server(), f"/api/boardroom/ceo/{cid}/channels")
    assert st == 200
    assert ctype == "application/json"
    assert json.loads(body)["items"] == []
    st, body, ctype = _req(server(), f"/api/boardroom/ceo/{cid}/channels/stats")
    assert st == 200
    assert ctype == "application/json"
    stats = json.loads(body)
    assert stats["ceo_id"] == cid and stats["total"] == 0
    assert stats["by_platform"] == {"telegram": 0, "discord": 0, "slack": 0}


def test_the_autonomy_of_a_ceo_is_answered(server, db):
    """GET /api/boardroom/autonomy/<id>."""
    cid = _ceo(db)
    st, body, ctype = _req(server(), f"/api/boardroom/autonomy/{cid}")
    assert st == 200
    assert ctype == "application/json"
    data = json.loads(body)
    assert data["id"] == cid
    assert data["autonomy"]["maturity_stage"] == "traction"


def test_the_autonomy_of_a_ceo_that_does_not_exist_is_a_404(server, db):
    st, body, ctype = _req(server(), "/api/boardroom/autonomy/424242")
    assert st == 404
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "not found"


# ── the channels of a CEO ─────────────────────────────────────────────────

def test_a_channel_is_bound_and_listed(server, db):
    """POST /api/boardroom/ceo/<id>/channels — bind a channel to a CEO."""
    cid = _ceo(db)
    st, body, ctype = _req(server(), f"/api/boardroom/ceo/{cid}/channels", "POST",
                            {"platform": "slack", "target_id": "C123",
                             "target_name": "northwind", "direction": "both"})
    assert st == 200
    assert ctype == "application/json"
    assert json.loads(body)["ok"] is True
    st, body, _ = _req(server(), f"/api/boardroom/ceo/{cid}/channels")
    items = json.loads(body)["items"]
    assert [c["target_id"] for c in items] == ["C123"]
    assert items[0]["enabled"] is True


def test_binding_a_channel_without_a_target_is_a_400(server, db):
    cid = _ceo(db)
    st, body, ctype = _req(server(), f"/api/boardroom/ceo/{cid}/channels", "POST",
                            {"platform": "slack"})
    assert st == 400
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "platform and target_id required"


def test_binding_a_channel_of_an_unknown_platform_is_a_400(server, db):
    cid = _ceo(db)
    st, body, ctype = _req(server(), f"/api/boardroom/ceo/{cid}/channels", "POST",
                            {"platform": "northwind", "target_id": "C123"})
    assert st == 400
    assert ctype == "application/json"
    assert "platform" in json.loads(body)["error"]


def test_a_channel_is_turned_off_and_unbound(server, db):
    """POST (toggle) and DELETE (unbind) of a bound channel."""
    cid = _ceo(db)
    _req(server(), f"/api/boardroom/ceo/{cid}/channels", "POST",
         {"platform": "slack", "target_id": "C123"})
    st, body, _ = _req(server(), f"/api/boardroom/ceo/{cid}/channels")
    chid = json.loads(body)["items"][0]["id"]
    st, body, ctype = _req(server(), f"/api/boardroom/ceo/{cid}/channels/{chid}", "POST",
                            {"enabled": False})
    assert st == 200
    assert ctype == "application/json"
    assert json.loads(body)["enabled"] is False
    st, body, ctype = _req(server(), f"/api/boardroom/ceo/{cid}/channels/{chid}", "DELETE")
    assert st == 200
    assert ctype == "application/json"
    assert json.loads(body)["ok"] is True
    st, body, _ = _req(server(), f"/api/boardroom/ceo/{cid}/channels")
    assert json.loads(body)["items"] == []


def test_unbinding_a_channel_that_is_not_bound_is_a_404(server, db):
    """The unbind of the old chain answered 404 (not 400) when it failed."""
    cid = _ceo(db)
    st, body, ctype = _req(server(), f"/api/boardroom/ceo/{cid}/channels/424242", "DELETE")
    assert st == 404
    assert ctype == "application/json"
    assert json.loads(body)["ok"] is False


def test_the_unbind_ignores_the_middle_segment(server, db):
    """The old chain only counted the slashes: the segment in the middle was
    never checked, so a path with six slashes unbound the same channel."""
    cid = _ceo(db)
    _req(server(), f"/api/boardroom/ceo/{cid}/channels", "POST",
         {"platform": "slack", "target_id": "C123"})
    st, body, _ = _req(server(), f"/api/boardroom/ceo/{cid}/channels")
    chid = json.loads(body)["items"][0]["id"]
    st, body, ctype = _req(server(), f"/api/boardroom/ceo/{cid}/northwind/{chid}", "DELETE")
    assert st == 200
    assert ctype == "application/json"
    assert json.loads(body)["ok"] is True
    st, body, _ = _req(server(), f"/api/boardroom/ceo/{cid}/channels")
    assert json.loads(body)["items"] == []


def test_the_toggle_ignores_the_middle_segment(server, db):
    """The same shape on a POST: the old chain toggled the channel of the
    last segment, whatever said the segment before it."""
    cid = _ceo(db)
    _req(server(), f"/api/boardroom/ceo/{cid}/channels", "POST",
         {"platform": "slack", "target_id": "C123"})
    st, body, _ = _req(server(), f"/api/boardroom/ceo/{cid}/channels")
    chid = json.loads(body)["items"][0]["id"]
    st, body, ctype = _req(server(), f"/api/boardroom/ceo/{cid}/northwind/{chid}",
                            "POST", {"enabled": False})
    assert st == 200
    assert ctype == "application/json"
    assert json.loads(body)["enabled"] is False


def test_a_channel_id_that_is_not_a_number_is_a_400(server, db):
    """Both ids are read together, as the old chain read them."""
    cid = _ceo(db)
    st, body, ctype = _req(server(), f"/api/boardroom/ceo/{cid}/channels/northwind", "POST",
                            {"enabled": False})
    assert st == 400
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "bad ceo id or channel id"


def test_a_message_arrives_from_a_channel(server, db):
    """POST /api/boardroom/ceo/<id>/channels/inbound — it lands in the thread."""
    cid = _ceo(db)
    st, body, ctype = _req(server(), f"/api/boardroom/ceo/{cid}/channels/inbound", "POST",
                            {"platform": "slack", "target_id": "C123",
                             "text": "northwind ships on friday", "author": "alex"})
    assert st == 200
    assert ctype == "application/json"
    data = json.loads(body)
    assert data["ok"] is True
    assert data["appended"]["content"] == "[alex] northwind ships on friday"


def test_a_message_without_a_text_is_a_400(server, db):
    cid = _ceo(db)
    st, body, ctype = _req(server(), f"/api/boardroom/ceo/{cid}/channels/inbound", "POST",
                            {"platform": "slack", "target_id": "C123"})
    assert st == 400
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "platform, target_id, text required"


def test_the_test_message_of_a_ceo_is_answered(server, db):
    """POST /api/boardroom/ceo/<id>/channels/test — no channel, nothing sent."""
    cid = _ceo(db)
    st, body, ctype = _req(server(), f"/api/boardroom/ceo/{cid}/channels/test", "POST", {})
    assert st == 200
    assert ctype == "application/json"
    data = json.loads(body)
    assert data["ok"] is True and data["deliveries"] == []


def test_the_inbound_router_is_answered(server, db):
    """POST /api/boardroom/channels/route-inbound — the multi-CEO router."""
    st, body, ctype = _req(server(), "/api/boardroom/channels/route-inbound", "POST",
                            {"platform": "slack", "target_id": "C123", "text": "hello"})
    assert st == 200
    assert ctype == "application/json"
    data = json.loads(body)
    assert data["ok"] is True and data["ceos_notified"] == []
    # A platform that is not one of ours is refused by the router itself.
    st, body, _ = _req(server(), "/api/boardroom/channels/route-inbound", "POST",
                        {"platform": "northwind", "target_id": "C123", "text": "hello"})
    assert st == 200
    assert json.loads(body)["ok"] is False


def test_the_stats_of_the_channels_are_answered(server, db):
    st, body, ctype = _req(server(), "/api/boardroom/channels/stats", "POST", {})
    assert st == 200
    assert ctype == "application/json"
    assert "total" in json.loads(body)


# ── the writes of the panel ───────────────────────────────────────────────

def test_the_starter_pack_is_seeded(server, db):
    """POST /api/boardroom/seed-starter — idempotent."""
    st, body, ctype = _req(server(), "/api/boardroom/seed-starter", "POST", {})
    assert st == 200
    assert ctype == "application/json"
    summary = json.loads(body)
    assert summary["ran"] is True
    assert summary["action"] == "seeded"
    assert summary["created"]
    # The second run does not duplicate anybody.
    st, body, _ = _req(server(), "/api/boardroom/seed-starter", "POST", {})
    assert st == 200
    assert json.loads(body)["created"] == []


def test_the_starter_pack_demands_a_confirmation_to_wipe(server, db):
    """The old chain asked for the token before it deleted any row."""
    _ceo(db)
    st, body, ctype = _req(server(), "/api/boardroom/seed-starter", "POST", {"force": True})
    assert st == 400
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "confirmation_required"
    # The CEO is still there.
    st, body, _ = _req(server(), "/api/boardroom/directory")
    assert len(json.loads(body)["items"]) == 1


def test_a_ceo_is_created_by_the_wizard(server, db):
    """POST /api/boardroom/create — Identity → Tools → Autonomy."""
    st, body, ctype = _req(server(), "/api/boardroom/create", "POST",
                            {"name": "northwind", "project_slug": "northwind",
                             "persona_summary": "northwind runs the north", "tier": 3})
    assert st == 200
    assert ctype == "application/json"
    data = json.loads(body)
    assert data["ok"] is True
    assert data["ceo"]["name"] == "northwind"
    assert db.get_member(data["ceo"]["id"])["is_ceo"] == 1


def test_creating_a_ceo_without_a_name_is_a_400(server, db):
    st, body, ctype = _req(server(), "/api/boardroom/create", "POST", {"name": "  "})
    assert st == 400
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "name required"


def test_the_chairman_sends_a_message_to_a_ceo(server, db):
    """POST /api/boardroom/ceo/<id>/chat — 202, the reply comes later."""
    cid = _ceo(db)
    st, body, ctype = _req(server(), f"/api/boardroom/ceo/{cid}/chat", "POST",
                            {"content": "northwind ships on friday"})
    assert st == 202
    assert ctype == "application/json"
    data = json.loads(body)
    assert data["ok"] is True and data["status"] == "thinking"
    assert data["message"]["content"] == "northwind ships on friday"


def test_a_message_without_content_is_a_400(server, db):
    cid = _ceo(db)
    st, body, ctype = _req(server(), f"/api/boardroom/ceo/{cid}/chat", "POST", {"content": " "})
    assert st == 400
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "content required"


def test_a_message_to_a_ceo_that_does_not_exist_is_a_404(server, db):
    st, body, ctype = _req(server(), "/api/boardroom/ceo/424242/chat", "POST",
                            {"content": "hello"})
    assert st == 404
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "ceo not found"


def test_the_autonomy_of_a_ceo_is_saved(server, db):
    """PUT /api/boardroom/autonomy/<id> — and the audit row is written."""
    cid = _ceo(db)
    st, body, ctype = _req(server(), f"/api/boardroom/autonomy/{cid}", "PUT",
                            {"default_tier": 4, "maturity_stage": "scale",
                             "per_action": {"search": 1}})
    assert st == 200
    assert ctype == "application/json"
    assert json.loads(body) == {"ok": True, "member_id": cid}
    st, body, _ = _req(server(), f"/api/boardroom/autonomy/{cid}")
    autonomy = json.loads(body)["autonomy"]
    assert autonomy["default_tier"] == 4
    assert autonomy["maturity_stage"] == "scale"


def test_saving_the_autonomy_of_a_ceo_that_does_not_exist_is_a_404(server, db):
    st, body, ctype = _req(server(), "/api/boardroom/autonomy/424242", "PUT", {"default_tier": 2})
    assert st == 404
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "ceo not found"


def test_an_autonomy_id_that_is_not_a_number_is_a_400(server, db):
    st, body, ctype = _req(server(), "/api/boardroom/autonomy/northwind", "PUT",
                            {"default_tier": 2})
    assert st == 400
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "bad ceo id"


# ── the todos of the panel ────────────────────────────────────────────────

def test_the_todos_are_listed(server, db):
    """GET /api/todos — the agenda of the dashboard."""
    db.replace_todos("northwind", [{"project_key": "northwind", "doc_id": "1",
                                     "content": "ship the release", "done": False}])
    st, body, ctype = _req(server(), "/api/todos")
    assert st == 200
    assert ctype == "application/json"
    rows = json.loads(body)
    assert [r["content"] for r in rows] == ["ship the release"]
    # The closed ones are hidden unless "all" is asked for.
    db.replace_todos("northwind", [{"project_key": "northwind", "doc_id": "1",
                                     "content": "ship the release", "done": True}])
    st, body, _ = _req(server(), "/api/todos")
    assert json.loads(body) == []
    st, body, _ = _req(server(), "/api/todos?all=1")
    assert len(json.loads(body)) == 1


# ── the corners of the old chain ──────────────────────────────────────────

def test_the_words_chat_and_events_are_not_a_ceo(server, db):
    """The old chain excluded them from the path of a CEO: they are the plain
    404 of the server, not a 400."""
    for word in ("chat", "events"):
        st, body, ctype = _req(server(), f"/api/boardroom/ceo/{word}")
        assert st == 404, (word, st)
        assert body == b"not found"


def test_the_tail_of_the_autonomy_is_still_ignored(server, db):
    """The old chain only read the segment after "autonomy"."""
    cid = _ceo(db)
    st, body, _ = _req(server(), f"/api/boardroom/autonomy/{cid}/northwind")
    assert st == 200
    assert json.loads(body)["id"] == cid


def test_a_path_that_ends_like_a_chat_is_still_a_chat(server, db):
    """The old chain answered the paths that end like one of its endpoints
    with that endpoint, whatever is in between."""
    cid = _ceo(db)
    st, body, ctype = _req(server(), f"/api/boardroom/ceo/{cid}/chat", "POST",
                            {"content": "hello"})
    assert st == 202
    assert ctype == "application/json"
    assert json.loads(body)["ok"] is True
    # With more slashes the old chain still ended in the chat... unless the
    # path had six slashes: that shape was the channel of a CEO and it came
    # first in the chain.
    st, body, ctype = _req(server(), f"/api/boardroom/ceo/{cid}/northwind/more/chat",
                            "POST", {"content": "hello"})
    assert st == 202
    assert ctype == "application/json"
    assert json.loads(body)["ok"] is True
    st, body, ctype = _req(server(), f"/api/boardroom/ceo/{cid}/northwind/chat", "POST",
                            {"content": "hello"})
    assert st == 400
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "bad ceo id or channel id"


def test_a_path_under_the_panel_that_is_not_one_of_ours_is_a_404(server, db):
    st, body, _ = _req(server(), "/api/boardroom/ceo/1/northwind", "POST", {})
    assert st == 404
    assert body == b"not found"


# ── the same security ─────────────────────────────────────────────────────

def test_the_reads_need_a_session_from_outside(server, db):
    """Before the move these were ordinary GETs: from another machine they
    need a session, and they still do."""
    cid = _ceo(db)
    base = server(peer="192.168.50.7")
    for path in ("/api/boardroom/inbox", "/api/boardroom/recap", "/api/boardroom/vault",
                 "/api/boardroom/directory", "/api/boardroom/portfolio",
                 "/api/boardroom/tools", "/api/boardroom/summary",
                 "/api/boardroom/starter-pack", f"/api/boardroom/ceo/{cid}",
                 f"/api/boardroom/ceo/{cid}/channels", "/api/todos"):
        st, _, _ = _req(base, path)
        assert st == 401, (path, st)
    # From the machine itself there is nothing to ask for.
    for path in ("/api/boardroom/inbox", "/api/boardroom/directory", "/api/todos"):
        st, _, _ = _req(server(), path)
        assert st == 200, (path, st)


def test_the_writes_need_a_session_from_outside(server, db):
    """The writes keep the session + CSRF gate every write has."""
    cid = _ceo(db)
    base = server(peer="192.168.50.7")
    st, _, _ = _req(base, "/api/boardroom/create", "POST", {"name": "northwind"})
    assert st == 401
    st, _, _ = _req(base, f"/api/boardroom/ceo/{cid}/chat", "POST", {"content": "x"})
    assert st == 401
    st, _, _ = _req(base, f"/api/boardroom/autonomy/{cid}", "PUT", {"default_tier": 2})
    assert st == 401
    st, _, _ = _req(base, f"/api/boardroom/ceo/{cid}/channels", "POST",
                     {"platform": "slack", "target_id": "C123"})
    assert st == 401
    st, _, _ = _req(base, f"/api/boardroom/ceo/{cid}/channels/1", "DELETE")
    assert st == 401


def test_the_inbox_is_the_chairmans(server, db):
    """From outside the machine, only the chairman reads the inbox."""
    _ceo(db)
    base = server(peer="192.168.50.7")
    token = _session(db)
    st, body, ctype = _req(base, "/api/boardroom/inbox",
                            headers={"Cookie": f"ops_session={token}"})
    assert st == 403
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "chairman only"
    # The chairman may read it.
    token = _session(db, chairman=True, email="northwind@example.com")
    st, body, _ = _req(base, "/api/boardroom/inbox",
                        headers={"Cookie": f"ops_session={token}"})
    assert st == 200


def test_the_wizard_is_the_chairmans(server, db):
    """From outside the machine, only the chairman creates a CEO."""
    base = server(peer="192.168.50.7")
    session, csrf = _login(base, db)
    st, body, ctype = _req(base, "/api/boardroom/create", "POST", {"name": "northwind"},
                            headers={"Cookie": f"ops_session={session}; ops_csrf={csrf}",
                                     "X-CSRF-Token": csrf})
    assert st == 403
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "chairman only"
    # The chairman may: the wizard answers with the new CEO.
    session, csrf = _login(base, db, chairman=True, email="northwind@example.com")
    st, body, _ = _req(base, "/api/boardroom/create", "POST", {"name": "northwind"},
                       headers={"Cookie": f"ops_session={session}; ops_csrf={csrf}",
                                "X-CSRF-Token": csrf})
    assert st == 200
    assert json.loads(body)["ceo"]["name"] == "northwind"
