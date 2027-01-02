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

On top of that (task #124), the group never answers with the traceback of the
server: every route, with every method and with the bodies a request can
carry (the good ones, the empty ones, the broken ones, the ones that are not
an object at all and the ones of a CEO or of a channel that does not exist)
answers with a status of its own — 200, 201, 202, 400, 403, 404 — and never
with a 500.

The people in the fixtures are fictional on purpose (``alex``, ``northwind``):
no name of the team is used here.
"""
from __future__ import annotations

import json
import socket
import threading
import time
import urllib.error
import urllib.parse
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
    ("GET", "/api/boardroom/goals"),
    ("POST", "/api/boardroom/goals"),
    ("POST", "/api/boardroom/goals/plan"),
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


def _req(base: str, path: str, method: str = "GET", body=None, headers: dict | None = None,
         *, raw: bytes | None = None):
    """(status, the body, the content type) of a request.

    A 400 or a 500 is a status and not an exception: the tests are about
    them. ``raw`` is the body of the request as it goes on the wire, for the
    bodies that are not JSON at all.
    """
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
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


def test_a_goal_is_set_read_and_removed(server, db):
    """POST /api/boardroom/goals sets a goal, GET reads where it stands, and a
    target of null removes it (plan step 5)."""
    goal = {"project": "northwind", "metric": "revenue_7d", "target": 50000}
    st, body, _ = _req(server(), "/api/boardroom/goals", method="POST", body=goal)
    assert st == 200, body
    assert json.loads(body)["goal"] == {"project_key": "northwind", "metric": "revenue_7d", "target": 50000}
    st, body, _ = _req(server(), "/api/boardroom/goals?project=northwind")
    assert st == 200
    goals = json.loads(body)["goals"]
    assert [(g["metric"], g["target"], g["status"]) for g in goals] == [("revenue_7d", 50000, "no_data")]
    st, body, _ = _req(server(), "/api/boardroom/goals", method="POST", body=goal | {"target": None})
    assert st == 200
    assert json.loads(body) == {"removed": True, "goals": []}


def test_a_behind_goal_is_planned_into_queued_tasks(server, db):
    """POST /api/boardroom/goals/plan turns a goal the business is behind on
    into one queued task per role, and asking again adds none (plan step 5)."""
    from ops_dashboard import db_revenue
    source = db_revenue.add_revenue_source("northwind stripe", "stripe", "northwind")
    db_revenue.insert_revenue_event(
        source_id=source, source_type="stripe", project_key="northwind", external_id="nw-1",
        event_type="payment_succeeded", amount_cents=32000, currency="eur", status="succeeded",
        occurred_at=int(time.time()) - 86400)
    goal = {"project": "northwind", "metric": "revenue_7d", "target": 50000}
    st, body, _ = _req(server(), "/api/boardroom/goals", method="POST", body=goal)
    assert st == 200, body
    st, body, _ = _req(server(), "/api/boardroom/goals/plan", method="POST", body={"project": "northwind"})
    assert st == 200, body
    data = json.loads(body)
    assert [c["role"] for c in data["created"]] == ["researcher", "writer"]
    assert [t["status"] for t in data["goals"][0]["tasks"]] == ["queued", "queued"]
    st, body, _ = _req(server(), "/api/boardroom/goals/plan", method="POST", body={"project": "northwind"})
    assert st == 200
    assert json.loads(body)["created"] == []


def test_planning_without_a_business_is_a_400(server, db):
    st, body, ctype = _req(server(), "/api/boardroom/goals/plan", method="POST", body={})
    assert st == 400, body
    assert ctype == "application/json"


@pytest.mark.parametrize("bad", [
    {"project": "northwind", "metric": "visits", "target": 5},
    {"project": "northwind", "metric": "revenue_7d", "target": 0},
    {"project": "northwind", "metric": "revenue_7d", "target": "500"},
    {"metric": "revenue_7d", "target": 500},
])
def test_a_bad_goal_is_a_400(server, db, bad):
    st, body, ctype = _req(server(), "/api/boardroom/goals", method="POST", body=bad)
    assert st == 400, body
    assert ctype == "application/json"
    assert json.loads(body)["error"]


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


# ── the group never answers with the traceback of the server ──────────────
#
# The panel is read on every visit of the dashboard: a route of the group
# that answers with a 500 is a panel nobody can act on. Whatever a request
# carries — a body that is not an object, a field of the wrong shape, an id
# that is not a number, an id too big for the database — the answer of the
# group is a status of its own and a body a client can read.

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = (
    "Traceback (most recent call last)",
    "internal server error",
    "OverflowError",
    "AttributeError",
    "TypeError",
    "ValueError",
    "KeyError",
    "sqlite3.",
)

# A number that is too big for a row of the database.
HUGE_ID = "99999999999999999999"

# The statuses a route of the group may answer with: a status of its own, and
# never the 500 of the server.
_CLEAN_STATUSES = (200, 201, 202, 400, 403, 404, 405)


def _looks_like_a_server_error(text: str) -> bool:
    """True when the body of the answer carries the traceback of the server."""
    return any(marker in text for marker in _ERROR_MARKERS)


def _is_json(body: bytes) -> bool:
    """True when the body of the answer is a JSON document."""
    try:
        json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        return False
    return True


@pytest.fixture()
def ceo(db):
    """One CEO of the panel (alex)."""
    return _ceo(db)


# Every route of the group, with every method and with the bodies a request
# can carry: the good ones, the empty ones, the broken ones, the ones that
# are not an object at all and the ones of a CEO or of a channel that does
# not exist. The answer of each of them is a status and never a traceback.
#
# The live stream of a thread (``/events``) is not in this sweep: it is a
# stream that stays open on purpose, and it has a test of its own below.
SWEEP = (
    # the panel
    ("the inbox", "GET", "/api/boardroom/inbox", None),
    ("the inbox with a post", "POST", "/api/boardroom/inbox", b"{}"),
    ("the inbox with a delete", "DELETE", "/api/boardroom/inbox", None),
    ("the inbox with a patch", "PATCH", "/api/boardroom/inbox", b"{}"),
    ("the recap", "GET", "/api/boardroom/recap", None),
    ("the recap with a post", "POST", "/api/boardroom/recap", b"{}"),
    ("the recap refresh", "GET", "/api/boardroom/recap/refresh", None),
    ("the recap refresh with a post", "POST", "/api/boardroom/recap/refresh", b"{}"),
    ("the recap refresh with a patch", "PATCH", "/api/boardroom/recap/refresh", b"{}"),
    ("the vault", "GET", "/api/boardroom/vault", None),
    ("the vault with a filter", "GET", "/api/boardroom/vault?kind=note&member_id=1&since=1", None),
    ("the vault with a filter that is not a number", "GET",
     "/api/boardroom/vault?member_id=northwind&since=northwind", None),
    ("the vault with a filter too big for the database", "GET",
     f"/api/boardroom/vault?member_id={HUGE_ID}&since={HUGE_ID}", None),
    ("the vault with a post", "POST", "/api/boardroom/vault", b"{}"),
    ("the directory", "GET", "/api/boardroom/directory", None),
    ("the directory with a delete", "DELETE", "/api/boardroom/directory", None),
    ("the portfolio", "GET", "/api/boardroom/portfolio", None),
    ("the goals", "GET", "/api/boardroom/goals", None),
    ("the goals of a business", "GET", "/api/boardroom/goals?project=northwind", None),
    ("a goal is set", "POST", "/api/boardroom/goals",
     b'{"project": "northwind", "metric": "revenue_7d", "target": 50000}'),
    ("a goal is removed", "POST", "/api/boardroom/goals",
     b'{"project": "northwind", "metric": "revenue_7d", "target": null}'),
    ("a goal of an unknown metric", "POST", "/api/boardroom/goals",
     b'{"project": "northwind", "metric": "visits", "target": 5}'),
    ("a goal with a target that is not a number", "POST", "/api/boardroom/goals",
     b'{"project": "northwind", "metric": "revenue_7d", "target": "northwind"}'),
    ("a goal without a project", "POST", "/api/boardroom/goals", b"{}"),
    ("the goals with a delete", "DELETE", "/api/boardroom/goals", None),
    ("the work of a business is planned", "POST", "/api/boardroom/goals/plan", b'{"project": "northwind"}'),
    ("the work of no business is planned", "POST", "/api/boardroom/goals/plan", b"{}"),
    ("the tools", "GET", "/api/boardroom/tools", None),
    ("the tools with a post", "POST", "/api/boardroom/tools", b"{}"),
    ("the tools of a project", "GET", "/api/boardroom/tools/suggest?slug=northwind", None),
    ("the summary", "GET", "/api/boardroom/summary", None),
    ("the starter pack", "GET", "/api/boardroom/starter-pack", None),
    # one CEO
    ("a ceo", "GET", "/api/boardroom/ceo/{ceo}", None),
    ("a ceo with a post", "POST", "/api/boardroom/ceo/{ceo}", b"{}"),
    ("a ceo with a delete", "DELETE", "/api/boardroom/ceo/{ceo}", None),
    ("a ceo that is not there", "GET", "/api/boardroom/ceo/424242", None),
    ("a ceo whose id is not a number", "GET", "/api/boardroom/ceo/northwind", None),
    ("a ceo whose id is too big for the database", "GET", f"/api/boardroom/ceo/{HUGE_ID}", None),
    ("the words chat and events are not a ceo", "GET", "/api/boardroom/ceo/chat", None),
    ("the channels of a ceo", "GET", "/api/boardroom/ceo/{ceo}/channels", None),
    ("the channels of a ceo that is not there", "GET", "/api/boardroom/ceo/424242/channels", None),
    ("the stats of the channels of a ceo", "GET", "/api/boardroom/ceo/{ceo}/channels/stats", None),
    ("the autonomy of a ceo", "GET", "/api/boardroom/autonomy/{ceo}", None),
    ("the autonomy of a ceo that is not there", "GET", "/api/boardroom/autonomy/424242", None),
    ("the autonomy whose id is not a number", "GET", "/api/boardroom/autonomy/northwind", None),
    # the channels of a CEO
    ("a channel is bound", "POST", "/api/boardroom/ceo/{ceo}/channels",
     b'{"platform": "slack", "target_id": "C123", "target_name": "northwind"}'),
    ("a channel is bound empty", "POST", "/api/boardroom/ceo/{ceo}/channels", b"{}"),
    ("a channel is bound broken", "POST", "/api/boardroom/ceo/{ceo}/channels", b"{not json"),
    ("a channel is bound to a ceo that is not there", "POST",
     "/api/boardroom/ceo/424242/channels", b'{"platform": "slack", "target_id": "C123"}'),
    ("a channel is bound to an unknown platform", "POST",
     "/api/boardroom/ceo/{ceo}/channels", b'{"platform": "northwind", "target_id": "C123"}'),
    ("the test message of a ceo", "POST", "/api/boardroom/ceo/{ceo}/channels/test", b"{}"),
    ("the test message of a ceo that is not there", "POST",
     "/api/boardroom/ceo/424242/channels/test", b"{}"),
    ("a message arrives from a channel", "POST", "/api/boardroom/ceo/{ceo}/channels/inbound",
     b'{"platform": "slack", "target_id": "C123", "text": "northwind ships on friday"}'),
    ("a message arrives without a text", "POST", "/api/boardroom/ceo/{ceo}/channels/inbound", b"{}"),
    ("a channel is turned off", "POST", "/api/boardroom/ceo/{ceo}/channels/1", b'{"enabled": false}'),
    ("a channel that is not there is turned off", "POST",
     "/api/boardroom/ceo/{ceo}/channels/424242", b'{"enabled": false}'),
    ("a channel whose id is not a number is turned off", "POST",
     "/api/boardroom/ceo/{ceo}/channels/northwind", b'{"enabled": false}'),
    ("the turn off that ignores the middle segment", "POST",
     "/api/boardroom/ceo/{ceo}/northwind/1", b'{"enabled": false}'),
    ("a channel is unbound", "DELETE", "/api/boardroom/ceo/{ceo}/channels/1", None),
    ("a channel that is not there is unbound", "DELETE",
     "/api/boardroom/ceo/{ceo}/channels/424242", None),
    ("a channel whose id is not a number is unbound", "DELETE",
     "/api/boardroom/ceo/{ceo}/channels/northwind", None),
    ("the unbind that ignores the middle segment", "DELETE",
     "/api/boardroom/ceo/{ceo}/northwind/1", None),
    ("the inbound router", "POST", "/api/boardroom/channels/route-inbound",
     b'{"platform": "slack", "target_id": "C123", "text": "hello"}'),
    ("the inbound router without a text", "POST", "/api/boardroom/channels/route-inbound", b"{}"),
    ("the stats of the channels", "POST", "/api/boardroom/channels/stats", b"{}"),
    # the writes of the panel
    ("the starter pack is seeded", "POST", "/api/boardroom/seed-starter", b"{}"),
    ("the starter pack is seeded again", "POST", "/api/boardroom/seed-starter",
     b'{"force": true, "confirm": "delete"}'),
    ("the starter pack without the token", "POST", "/api/boardroom/seed-starter",
     b'{"force": true}'),
    ("a ceo is created", "POST", "/api/boardroom/create",
     b'{"name": "northwind", "project_slug": "northwind", "tier": 3}'),
    ("a ceo is created without a name", "POST", "/api/boardroom/create", b"{}"),
    ("the chairman writes to a ceo", "POST", "/api/boardroom/ceo/{ceo}/chat",
     b'{"content": "northwind ships on friday"}'),
    ("the chairman writes without a content", "POST", "/api/boardroom/ceo/{ceo}/chat", b"{}"),
    ("the chairman writes to a ceo that is not there", "POST",
     "/api/boardroom/ceo/424242/chat", b'{"content": "hello"}'),
    ("the autonomy of a ceo is saved", "PUT", "/api/boardroom/autonomy/{ceo}",
     b'{"default_tier": 4, "maturity_stage": "scale", "per_action": {"search": 1}}'),
    ("the autonomy of a ceo that is not there", "PUT", "/api/boardroom/autonomy/424242", b"{}"),
    ("the autonomy whose id is not a number", "PUT", "/api/boardroom/autonomy/northwind", b"{}"),
    # the corners of the old chain
    ("a path that ends like a chat", "POST", "/api/boardroom/ceo/{ceo}/northwind/chat",
     b'{"content": "hello"}'),
    ("a path under the panel that is not one of ours", "POST",
     "/api/boardroom/ceo/{ceo}/northwind", b"{}"),
    ("a put on a ceo", "PUT", "/api/boardroom/ceo/{ceo}", b"{}"),
    ("a patch on a ceo", "PATCH", "/api/boardroom/ceo/{ceo}", b"{}"),
    ("a delete on a ceo", "DELETE", "/api/boardroom/ceo/{ceo}", None),
    # the agenda of the panel
    ("the todos", "GET", "/api/todos", None),
    ("the todos of a project", "GET", "/api/todos?project=northwind&all=1", None),
    ("the todos with a number that is not a number", "GET", "/api/todos?n=northwind", None),
    ("the todos with a number too big for the database", "GET", f"/api/todos?n={HUGE_ID}", None),
)


@pytest.mark.parametrize("label,method,path,raw", SWEEP, ids=[s[0] for s in SWEEP])
def test_no_route_of_the_group_answers_with_a_server_error(server, db, ceo,
                                                           label, method, path, raw):
    """Every route of the group answers with a status and never with the
    traceback of the server.

    A 500 in the group is invisible: the dashboard asks for the panel on
    every visit, and a panel that cannot be read is a panel nobody can act
    on.
    """
    st, body, ctype = _req(server(), path.format(ceo=ceo), method=method, raw=raw)
    text = body.decode("utf-8", "replace")
    assert st < 500, f"{method} {path} ({label}) answered {st}: {text[:300]}"
    assert st in _CLEAN_STATUSES, f"{method} {path} ({label}) answered {st}: {text[:300]}"
    assert not _looks_like_a_server_error(text), f"{method} {path} ({label}) leaked a traceback"


# The routes that read a body: a body that is not an object at all is a
# clean 400, and nothing is written.
BODY_ROUTES = (
    ("a channel is bound", "POST", "/api/boardroom/ceo/{ceo}/channels"),
    ("a test message", "POST", "/api/boardroom/ceo/{ceo}/channels/test"),
    ("a message arrives", "POST", "/api/boardroom/ceo/{ceo}/channels/inbound"),
    ("a channel is turned off", "POST", "/api/boardroom/ceo/{ceo}/channels/1"),
    ("the inbound router", "POST", "/api/boardroom/channels/route-inbound"),
    ("the starter pack is seeded", "POST", "/api/boardroom/seed-starter"),
    ("a ceo is created", "POST", "/api/boardroom/create"),
    ("the chairman writes", "POST", "/api/boardroom/ceo/{ceo}/chat"),
    ("the autonomy is saved", "PUT", "/api/boardroom/autonomy/{ceo}"),
    ("a goal is set", "POST", "/api/boardroom/goals"),
    ("the work is planned", "POST", "/api/boardroom/goals/plan"),
)


@pytest.mark.parametrize("label,method,path", BODY_ROUTES, ids=[s[0] for s in BODY_ROUTES])
@pytest.mark.parametrize("raw", [b"[1, 2]", b"null", b'"northwind"', b"7", b"true"])
def test_a_body_that_is_not_an_object_is_refused(server, db, ceo, label, method, path, raw):
    """A body that is not a JSON object is a clean 400, never a 500.

    The group reads data, and data it does not understand is refused: a
    list, a text, a number or null is not a body the group can read.
    """
    st, body, ctype = _req(server(), path.format(ceo=ceo), method=method, raw=raw)
    text = body.decode("utf-8", "replace")
    assert st == 400, (label, raw, st, text[:200])
    assert ctype == "application/json", (label, ctype)
    assert json.loads(text)["error"], (label, text[:200])
    assert not _looks_like_a_server_error(text), (label, text[:200])


@pytest.mark.parametrize("raw", [b"{not json", b"", b"\xff\xfe"])
def test_a_body_the_group_cannot_read_is_refused_the_same_way(server, db, ceo, raw):
    """A body that is broken (or empty) is refused the way the route refuses
    an empty one: a 400 with a body of its own."""
    st, body, ctype = _req(server(), f"/api/boardroom/ceo/{ceo}/channels", method="POST", raw=raw)
    text = body.decode("utf-8", "replace")
    assert st == 400, (raw, st, text[:200])
    assert ctype == "application/json", (raw, ctype)
    assert json.loads(text)["error"] == "platform and target_id required"
    assert not _looks_like_a_server_error(text), (raw, text[:200])


# The routes that read an id: an id too big for a row of the database is a
# bad id, not a crash of the server.
HUGE_ID_ROUTES = (
    ("a ceo", "GET", "/api/boardroom/ceo/{big}"),
    ("the channels of a ceo", "GET", "/api/boardroom/ceo/{big}/channels"),
    ("the stats of the channels of a ceo", "GET", "/api/boardroom/ceo/{big}/channels/stats"),
    ("the autonomy of a ceo", "GET", "/api/boardroom/autonomy/{big}"),
    ("a channel is bound", "POST", "/api/boardroom/ceo/{big}/channels"),
    ("a test message", "POST", "/api/boardroom/ceo/{big}/channels/test"),
    ("a message arrives", "POST", "/api/boardroom/ceo/{big}/channels/inbound"),
    ("the chairman writes", "POST", "/api/boardroom/ceo/{big}/chat"),
    ("the autonomy is saved", "PUT", "/api/boardroom/autonomy/{big}"),
    ("a channel is turned off", "POST", "/api/boardroom/ceo/{ceo}/channels/{big}"),
    ("a channel is unbound", "DELETE", "/api/boardroom/ceo/{ceo}/channels/{big}"),
)


@pytest.mark.parametrize("label,method,path", HUGE_ID_ROUTES, ids=[s[0] for s in HUGE_ID_ROUTES])
def test_an_id_too_big_for_the_database_is_a_bad_id(server, db, ceo, label, method, path):
    """A number too big for a row of the database is a bad id (400).

    The database cannot hold it, and the group does not pass it on: the
    answer is the same 400 of a wrong id, never a 500.
    """
    st, body, ctype = _req(server(), path.format(ceo=ceo, big=HUGE_ID), method=method, raw=b"{}")
    text = body.decode("utf-8", "replace")
    assert st == 400, (label, st, text[:200])
    assert ctype == "application/json", (label, ctype)
    assert json.loads(text)["error"] in ("bad ceo id", "bad ceo id or channel id"), (label, text[:200])
    assert not _looks_like_a_server_error(text), (label, text[:200])


def test_a_number_of_todos_that_is_not_a_number_is_refused(server, db):
    """The number of todos read ("n") is read with a guard."""
    for value in ("northwind", HUGE_ID, "-1"):
        st, body, ctype = _req(server(), f"/api/todos?n={value}")
        text = body.decode("utf-8", "replace")
        assert st == 400, (value, st, text[:200])
        assert ctype == "application/json", (value, ctype)
        assert json.loads(text)["error"] == "bad n", (value, text[:200])


# A field of the wrong shape: the route refuses it with the answer it
# already had, or reads it as an empty one. Never a crash.
WRONG_SHAPE_REFUSED = (
    ("a ceo without a name", "POST", "/api/boardroom/create", b'{"name": 5}', "name required"),
    ("a ceo with a tier that is not a number", "POST", "/api/boardroom/create",
     b'{"name": "northwind", "tier": "abc"}', "bad tier"),
    ("a ceo with tools that are not a list", "POST", "/api/boardroom/create",
     b'{"name": "northwind", "tools": 5}', "tools must be a list"),
    ("a channel without a platform", "POST", "/api/boardroom/ceo/{ceo}/channels",
     b'{"platform": 5, "target_id": "C123"}', "platform and target_id required"),
    ("a message without a text", "POST", "/api/boardroom/ceo/{ceo}/channels/inbound",
     b'{"platform": "slack", "target_id": "C123", "text": 5}',
     "platform, target_id, text required"),
    ("the inbound router without a platform", "POST", "/api/boardroom/channels/route-inbound",
     b'{"platform": 5, "target_id": "C123", "text": "hello"}',
     "platform, target_id, text required"),
    ("the chairman writes without a content", "POST", "/api/boardroom/ceo/{ceo}/chat",
     b'{"content": 5}', "content required"),
    ("the autonomy with a tier that is not a number", "PUT", "/api/boardroom/autonomy/{ceo}",
     b'{"default_tier": "abc"}', "bad tier"),
    ("the autonomy with a chairman that is not a number", "PUT", "/api/boardroom/autonomy/{ceo}",
     b'{"require_chairman": "abc"}', "bad require_chairman"),
)


@pytest.mark.parametrize("label,method,path,raw,error", WRONG_SHAPE_REFUSED,
                         ids=[s[0] for s in WRONG_SHAPE_REFUSED])
def test_a_field_of_the_wrong_shape_is_refused(server, db, ceo, label, method, path, raw, error):
    """A field that should be a text (or a number) but is not is refused by
    the route, with the answer the route already had."""
    st, body, ctype = _req(server(), path.format(ceo=ceo), method=method, raw=raw)
    text = body.decode("utf-8", "replace")
    assert st == 400, (label, st, text[:200])
    assert ctype == "application/json", (label, ctype)
    assert json.loads(text)["error"] == error, (label, text[:200])
    assert not _looks_like_a_server_error(text), (label, text[:200])


WRONG_SHAPE_READ_AS_EMPTY = (
    ("a ceo with a project that is not a text", "POST", "/api/boardroom/create",
     b'{"name": "northwind", "project_slug": 5, "persona_summary": 7, "maturity": 5}'),
    ("a ceo with tools that are not texts", "POST", "/api/boardroom/create",
     b'{"name": "northwind", "tools": [1, "read_file"]}'),
    ("the autonomy with a per-action map that is not a map", "PUT", "/api/boardroom/autonomy/{ceo}",
     b'{"per_action": 5}'),
    ("the autonomy with a per-action map that is a list", "PUT", "/api/boardroom/autonomy/{ceo}",
     b'{"per_action": [1, 2]}'),
    ("the autonomy with a per-action map that is not JSON", "PUT",
     "/api/boardroom/autonomy/{ceo}", b'{"per_action": "northwind"}'),
    ("the autonomy with a maturity that is not a text", "PUT", "/api/boardroom/autonomy/{ceo}",
     b'{"maturity_stage": 5}'),
)


@pytest.mark.parametrize("label,method,path,raw", WRONG_SHAPE_READ_AS_EMPTY,
                         ids=[s[0] for s in WRONG_SHAPE_READ_AS_EMPTY])
def test_a_field_of_the_wrong_shape_is_read_as_an_empty_one(server, db, ceo,
                                                            label, method, path, raw):
    """A field the route can still make sense of is read as an empty one.

    The route answers with its own body, and the server never crashes on
    data it does not understand.
    """
    st, body, ctype = _req(server(), path.format(ceo=ceo), method=method, raw=raw)
    text = body.decode("utf-8", "replace")
    assert st in (200, 202), (label, st, text[:200])
    assert ctype == "application/json", (label, ctype)
    assert _is_json(body), (label, text[:200])
    assert not _looks_like_a_server_error(text), (label, text[:200])


# ── the answers of the group are JSON ────────────────────────────────────

# The routes of the group answer with a body of their own: a client of the
# API parses the body of every answer.
JSON_ROUTES = (
    "/api/boardroom/inbox",
    "/api/boardroom/recap",
    "/api/boardroom/recap/refresh",
    "/api/boardroom/vault",
    "/api/boardroom/directory",
    "/api/boardroom/portfolio",
    "/api/boardroom/tools",
    "/api/boardroom/tools/suggest",
    "/api/boardroom/summary",
    "/api/boardroom/starter-pack",
    "/api/boardroom/ceo/{ceo}",
    "/api/boardroom/ceo/{ceo}/channels",
    "/api/boardroom/ceo/{ceo}/channels/stats",
    "/api/boardroom/autonomy/{ceo}",
    "/api/boardroom/ceo/424242",
    "/api/boardroom/autonomy/424242",
    "/api/todos",
)


@pytest.mark.parametrize("path", JSON_ROUTES, ids=[p for p in JSON_ROUTES])
def test_the_answers_of_the_group_are_json(server, db, ceo, path):
    """Whatever the request carries, the answer of the group is JSON.

    The plain 404 of the corners of the old chain ("not found", the answer
    of the server itself) is the one exception, and it is pinned on purpose
    above.
    """
    for method in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        st, body, ctype = _req(server(), path.format(ceo=ceo), method=method, body={})
        assert st < 500, (method, path, st, body[:200])
        if body == b"not found":
            continue
        assert ctype == "application/json", (method, path, ctype)
        assert _is_json(body), (method, path, body[:200])


def test_the_live_stream_of_a_thread_answers_with_its_headers(server, db, ceo):
    """GET /api/boardroom/ceo/<id>/events — the stream of a thread.

    The stream stays open on purpose, so the test reads the head of the
    answer and closes the connection: what is pinned here is the status and
    the content type, not the stream itself.
    """
    import http.client

    base = server()
    port = urllib.parse.urlparse(base).port
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    try:
        conn.request("GET", f"/api/boardroom/ceo/{ceo}/events")
        resp = conn.getresponse()
        assert resp.status == 200
        assert resp.getheader("Content-Type") == "text/event-stream"
    finally:
        conn.close()


def test_the_live_stream_of_a_ceo_that_is_not_there_is_a_404(server, db):
    """The stream of a CEO that does not exist is a clean 404."""
    st, body, ctype = _req(server(), "/api/boardroom/ceo/424242/events")
    assert st == 404
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "ceo not found"
