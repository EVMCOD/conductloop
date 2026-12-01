"""The quick button: close every session that is waiting for a human.

``POST /api/sessions/close-idle`` closes, in one go, the sessions that are
``idle``, ``stalled`` or ``waiting_human`` and have no task ``claimed`` or
``running``: the same thing as closing them one by one, with the same events
and the same worktree pruning.

What this file pins:

* the sessions that are waiting are closed, and the answer says how many;
* the sessions that are working, paused or already finished are left alone;
* only the owner at this machine may do it (loopback);
* a browser with a session has to echo the CSRF token;
* the page carries the button without breaking the strict CSP of /sessions.

The people in the fixtures are fictional on purpose (``alex``, ``northwind``):
no name of the team is used here.
"""
from __future__ import annotations

import json
import re
import socket
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parent.parent / "ops_dashboard" / "web"


# ── the environment: a store of its own and the real handler ───────────────

@pytest.fixture()
def env(tmp_path, monkeypatch):
    from ops_dashboard import db, routes_sessions
    path = tmp_path / "sessions.db"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(path))
    monkeypatch.setattr(db, "DB_PATH", path)
    db.init_db()
    routes_sessions.configure()          # a supervisor of its own for this test
    store = routes_sessions.supervisor().store
    repo = store.mark_repo(str(tmp_path / "repo"), project_key="northwind")
    yield store, repo
    routes_sessions.configure()


def _session(store, repo, *, status: str, name: str = "alex") -> int:
    """A session in a given status (the store creates them as ``created``)."""
    sid = store.create_session(name=name, role="backend", provider="openai", model="gpt-x",
                               repo_path=repo, base_ref="main", budget_cost_cents=200,
                               max_active=8)
    if status != "created":
        store.set_session_status(sid, status)
    return sid


def _busy_task(store, sid: int, *, status: str = "claimed") -> int:
    """A task in flight for a session.

    The session has to be able to claim it (``created``, ``provisioning``,
    ``idle`` or ``running``), so this is called before the session is put in
    the status it will be waiting in.
    """
    tid = store.enqueue_task(title="t", prompt="p", assigned_session_id=sid)
    assert store.claim_task(sid, tid) is not None
    if status == "running":
        assert store.set_task_status(tid, sid, "running")
    return tid


@pytest.fixture()
def server(env):
    """The real handler on a real port."""
    from ops_dashboard.server import DashboardHandler

    class Quiet(DashboardHandler):
        def log_message(self, *args):
            pass

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Quiet)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{port}"
    httpd.shutdown()


def _post(base: str, path: str, headers=None):
    """A POST with the given headers (a list of pairs)."""
    hdrs = dict()
    hdrs["Content-Type"] = "application/json"
    for name, value in (headers or []):
        hdrs[name] = value
    req = urllib.request.Request(base + path, data=b"{}", method="POST", headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, dict(raw=raw.decode("utf-8", "replace"))


def _expect(data, closed: int) -> None:
    assert data["ok"] is True
    assert data["closed"] == closed
    assert sorted(data.keys()) == ["closed", "ok"]


# ── the route exists and is where it says it is ───────────────────────────

def test_the_route_is_registered():
    from ops_dashboard import routes_meta  # noqa: F401  (it registers the routes)
    from ops_dashboard.routing import router
    assert ("POST", "/api/sessions/close-idle") in set(router.registered())


def test_the_button_answers_with_the_number_of_closed_sessions(server, env):
    store, repo = env
    _session(store, repo, status="idle", name="alex")
    _session(store, repo, status="stalled", name="northwind")
    _session(store, repo, status="waiting_human", name="alex-2")
    st, data = _post(server, "/api/sessions/close-idle")
    assert st == 200
    _expect(data, 3)
    assert all(s["status"] == "closed" for s in store.list_sessions())


def test_nothing_to_close_is_not_an_error(server, env):
    store, repo = env
    _session(store, repo, status="created", name="alex")
    st, data = _post(server, "/api/sessions/close-idle")
    assert st == 200
    _expect(data, 0)
    assert store.list_sessions()[0]["status"] == "created"


def test_the_sessions_that_are_working_are_left_alone(server, env):
    """A session with a task in flight is working, whatever its status says."""
    store, repo = env
    busy = _session(store, repo, status="created", name="alex")
    _busy_task(store, busy, status="running")
    store.set_session_status(busy, "idle")
    working = _session(store, repo, status="created", name="northwind")
    _busy_task(store, working, status="claimed")
    store.set_session_status(working, "running")
    paused = _session(store, repo, status="paused", name="alex-2")
    st, data = _post(server, "/api/sessions/close-idle")
    assert st == 200
    _expect(data, 0)
    by_id = dict((s["id"], s) for s in store.list_sessions())
    assert by_id[busy]["status"] == "idle"
    assert by_id[working]["status"] == "running"
    assert by_id[paused]["status"] == "paused"


def test_a_claimed_task_is_not_closed_under_the_session(server, env):
    """The task of a closed session goes back to the queue, so a session with
    a task in flight must survive the sweep."""
    store, repo = env
    sid = _session(store, repo, status="created", name="alex")
    tid = _busy_task(store, sid)
    store.set_session_status(sid, "waiting_human")
    st, data = _post(server, "/api/sessions/close-idle")
    assert st == 200
    _expect(data, 0)
    assert store.get_session(sid)["status"] == "waiting_human"
    assert store.get_task(tid)["status"] == "claimed"


def test_the_sessions_that_are_closed_are_the_ones_that_were_waiting(server, env):
    store, repo = env
    idle = _session(store, repo, status="idle", name="alex")
    waiting = _session(store, repo, status="waiting_human", name="northwind")
    done = _session(store, repo, status="closed", name="alex-2")
    st, data = _post(server, "/api/sessions/close-idle")
    assert st == 200
    _expect(data, 2)
    by_id = dict((s["id"], s) for s in store.list_sessions())
    assert by_id[idle]["status"] == "closed"
    assert by_id[waiting]["status"] == "closed"
    assert by_id[done]["status"] == "closed"
    # The event says who closed it, like the close of one session does.
    events = store.list_events(idle, after_id=0, limit=50)
    closed = [e for e in events if e["kind"] == "session.closed"]
    assert closed and json.loads(closed[-1]["payload"])["by"] == "user"


# ── the same security: only the owner at the machine, and no CSRF ─────────

class _FakeHandler:
    """Just enough of the request handler to call the route directly."""

    def __init__(self, *, local: bool = True, headers=None) -> None:
        self.local = local
        self.headers = headers or {}
        self.path = "/api/sessions/close-idle"
        self.command = "POST"
        self.status = None
        self.body = b""

    def _is_local(self) -> bool:
        return self.local

    def _get_cookie(self, name: str, default: str = "") -> str:
        raw = self.headers.get("Cookie", "") or ""
        for part in raw.split(";"):
            part = part.strip()
            if part.startswith(name + "="):
                return part[len(name) + 1:]
        return default

    def _send(self, status, body, content_type="text/html", headers=None) -> None:
        self.status = status
        self.body = body

    def _send_500(self, e, what: str = "") -> None:
        self.status = 500
        self.body = b""


def test_a_request_that_is_not_from_this_machine_is_refused(env):
    from ops_dashboard import routes_sessions
    store, repo = env
    sid = _session(store, repo, status="idle", name="alex")
    handler = _FakeHandler(local=False)
    routes_sessions.close_idle_sessions(handler)
    assert handler.status == 403
    assert json.loads(handler.body)["error"] == "local_only"
    assert store.get_session(sid)["status"] == "idle"


def test_a_request_from_another_machine_is_refused(server, env):
    store, repo = env
    sid = _session(store, repo, status="idle", name="alex")
    st, data = _post(server, "/api/sessions/close-idle",
                     headers=[("X-Forwarded-For", "10.0.0.9")])
    assert st in (401, 403)
    assert store.get_session(sid)["status"] == "idle"


def test_a_browser_with_a_session_has_to_echo_the_csrf_token(server, env):
    store, repo = env
    sid = _session(store, repo, status="idle", name="alex")
    st, data = _post(server, "/api/sessions/close-idle",
                     headers=[("Cookie", "ops_csrf=tok123")])
    assert st == 403
    assert data.get("error") == "csrf_token_missing"
    assert store.get_session(sid)["status"] == "idle"
    # With the token echoed back, it goes through.
    st, data = _post(server, "/api/sessions/close-idle",
                     headers=[("Cookie", "ops_csrf=tok123"), ("X-CSRF-Token", "tok123")])
    assert st == 200
    _expect(data, 1)
    assert store.get_session(sid)["status"] == "closed"


def test_a_cross_site_request_is_refused(server, env):
    store, repo = env
    sid = _session(store, repo, status="idle", name="alex")
    st, data = _post(server, "/api/sessions/close-idle",
                     headers=[("Sec-Fetch-Site", "cross-site")])
    assert st == 403
    assert data.get("error") == "forbidden_origin"
    assert store.get_session(sid)["status"] == "idle"


# ── the button on the page ───────────────────────────────────────────────

def test_the_page_has_the_button_and_the_script_calls_the_route():
    html = (WEB / "sessions.html").read_text(encoding="utf-8")
    js = (WEB / "sessions.js").read_text(encoding="utf-8")
    assert 'id="close-idle"' in html
    assert 'data-i18n="sessions.close_idle"' in html
    assert "'/api/sessions/close-idle'" in js
    assert "close-idle').addEventListener" in js


def test_the_button_breaks_no_rule_of_the_strict_policy():
    """/sessions is served with a strict CSP: no inline script, no inline
    handler, no inline style. The button is wired from sessions.js."""
    html = (WEB / "sessions.html").read_text(encoding="utf-8")
    assert not re.search(r"\son[a-z]+\s*=", html, re.I)
    assert not re.search(r"\sstyle\s*=", html, re.I)
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html)


def test_the_words_of_the_button_are_in_both_languages():
    en = json.loads((WEB / "i18n" / "sessions.en.json").read_text())["sessions"]
    es = json.loads((WEB / "i18n" / "sessions.es.json").read_text())["sessions"]
    assert "close_idle" in en and "close_idle" in es
    assert en["close_idle"] and es["close_idle"]
    assert "close_idle_confirm" in en and "close_idle_confirm" in es
    assert "closed_n" in en and "closed_n" in es
