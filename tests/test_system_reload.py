"""The "Actualizar ahora" button: /api/system/update-status and /api/system/reload.

The reload replaces the running process, so no test may let it near
os.execv: the function that does it is stubbed for the whole file, and the
tests that care about it check that it was called, and with what. The rest
is an ordinary HTTP test against the real server, with the real origin and
CSRF gates in front of the two routes.
"""
from __future__ import annotations

import json
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from ops_dashboard import db, system_update
from ops_dashboard.routing import router

WEB = Path(__file__).resolve().parent.parent / "ops_dashboard" / "web"


@pytest.fixture(autouse=True)
def _never_exec(monkeypatch):
    """No test may replace the process: the exec is stubbed out."""
    monkeypatch.setattr(system_update, "_exec_restart", lambda: None)


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "ops.db")
    db.init_db()
    import ops_dashboard.server as server_mod
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server_mod.DashboardHandler)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield port
    httpd.shutdown()
    httpd.server_close()


def _call(port, path, method="GET", headers=None, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}",
                                 data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            raw = r.read().decode()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, (json.loads(raw) if raw else {})
        except json.JSONDecodeError:
            return e.code, dict(raw=raw)


def _post(port, path, headers=None):
    hdrs = {"Content-Type": "application/json"}
    hdrs.update(headers or {})
    return _call(port, path, method="POST", headers=hdrs, body={})


# -- /api/system/update-status --------------------------------------------

def test_update_status_says_what_is_running_and_what_is_on_disk(server, monkeypatch):
    monkeypatch.setattr(system_update, "BOOT_GIT_SHA", "aaaa111")
    monkeypatch.setattr(system_update, "head_sha", lambda: "bbbb222")
    monkeypatch.setattr(system_update, "can_reload", lambda: True)
    status, data = _call(server, "/api/system/update-status")
    assert status == 200
    assert data["boot_sha"] == "aaaa111"
    assert data["head_sha"] == "bbbb222"
    assert data["can_reload"] is True
    assert data["update_available"] is True


def test_the_same_commit_is_not_an_update(server, monkeypatch):
    monkeypatch.setattr(system_update, "BOOT_GIT_SHA", "aaaa111")
    monkeypatch.setattr(system_update, "head_sha", lambda: "aaaa111")
    status, data = _call(server, "/api/system/update-status")
    assert status == 200
    assert data["update_available"] is False


def test_a_frozen_build_says_it_cannot_reload(server, monkeypatch):
    monkeypatch.setattr(system_update, "BOOT_GIT_SHA", "aaaa111")
    monkeypatch.setattr(system_update, "head_sha", lambda: "bbbb222")
    monkeypatch.setattr(system_update, "is_frozen", lambda: True)
    status, data = _call(server, "/api/system/update-status")
    assert status == 200
    assert data["can_reload"] is False
    # There IS new code on disk; this build just cannot pick it up.
    assert data["update_available"] is True


def test_update_status_is_for_the_owner_at_the_machine(server):
    # A request that came through a relay is not local: no status.
    status, data = _call(server, "/api/system/update-status",
                         headers={"X-Forwarded-For": "10.0.0.9"})
    assert status in (401, 403)
    assert "update_available" not in data


def test_the_boot_commit_is_captured_when_the_process_starts():
    sha = system_update.boot_sha()
    assert sha == "" or all(c in "0123456789abcdef" for c in sha)


# -- /api/system/reload ----------------------------------------------------

def test_reload_answers_and_then_restarts_the_process(server, monkeypatch):
    asked = []
    monkeypatch.setattr(system_update, "can_reload", lambda: True)
    monkeypatch.setattr(system_update, "schedule_restart", lambda *a, **k: asked.append(a))
    status, data = _post(server, "/api/system/reload")
    assert status == 200
    assert data["ok"] is True
    assert data["reloading"] is True
    assert len(asked) == 1


def test_reload_is_refused_for_a_page_from_another_origin(server, monkeypatch):
    asked = []
    monkeypatch.setattr(system_update, "schedule_restart", lambda *a, **k: asked.append(a))
    status, data = _post(server, "/api/system/reload",
                         headers={"Origin": "http://evil.example"})
    assert status == 403
    assert data.get("code") == "forbidden_origin"
    assert asked == []


def test_reload_is_refused_for_a_cross_site_fetch(server, monkeypatch):
    asked = []
    monkeypatch.setattr(system_update, "schedule_restart", lambda *a, **k: asked.append(a))
    status, data = _post(server, "/api/system/reload",
                         headers={"Sec-Fetch-Site": "cross-site"})
    assert status == 403
    assert asked == []


def test_reload_is_refused_when_it_does_not_come_from_this_machine(server, monkeypatch):
    asked = []
    monkeypatch.setattr(system_update, "schedule_restart", lambda *a, **k: asked.append(a))
    status, data = _post(server, "/api/system/reload",
                         headers={"X-Forwarded-For": "10.0.0.9"})
    assert status in (401, 403)
    assert asked == []


def test_a_browser_with_a_session_has_to_echo_the_csrf_token(server, monkeypatch):
    asked = []
    monkeypatch.setattr(system_update, "can_reload", lambda: True)
    monkeypatch.setattr(system_update, "schedule_restart", lambda *a, **k: asked.append(a))
    status, data = _post(server, "/api/system/reload", headers={"Cookie": "ops_csrf=tok123"})
    assert status == 403
    assert asked == []
    status, data = _post(server, "/api/system/reload",
                         headers={"Cookie": "ops_csrf=tok123", "X-CSRF-Token": "tok123"})
    assert status == 200
    assert len(asked) == 1


def test_a_frozen_build_cannot_reload_itself(server, monkeypatch):
    asked = []
    monkeypatch.setattr(system_update, "is_frozen", lambda: True)
    monkeypatch.setattr(system_update, "schedule_restart", lambda *a, **k: asked.append(a))
    status, data = _post(server, "/api/system/reload")
    assert status == 409
    assert asked == []


# -- the restart itself ----------------------------------------------------

def test_the_restart_never_reaches_execv_in_a_test(monkeypatch):
    called = []
    monkeypatch.setattr(system_update, "_exec_restart", lambda: called.append(True))
    system_update.schedule_restart(delay=0.01)
    for _ in range(100):
        if called:
            break
        time.sleep(0.02)
    assert called == [True]


def test_the_restart_command_keeps_the_module_form(monkeypatch):
    # `python -m ops_dashboard` cannot be restarted as a script: the module
    # uses relative imports.
    monkeypatch.setattr(sys, "argv", ["/x/ops_dashboard/__main__.py", "serve", "--port", "7777"])
    monkeypatch.setitem(sys.modules["__main__"].__dict__, "__package__", "ops_dashboard")
    argv = system_update.restart_argv()
    assert argv[1:4] == ["-m", "ops_dashboard", "serve"]
    assert argv[4:] == ["--port", "7777"]


def test_a_plain_script_restarts_as_itself(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["/x/conductloop_server_entry.py", "serve"])
    monkeypatch.setitem(sys.modules["__main__"].__dict__, "__package__", "")
    assert system_update.restart_argv()[1:] == ["/x/conductloop_server_entry.py", "serve"]


def test_the_routes_are_registered():
    registered = set(router.registered())
    assert ("GET", "/api/system/update-status") in registered
    assert ("POST", "/api/system/reload") in registered


# -- the button in the nav bar ---------------------------------------------

def test_the_nav_carries_the_button_and_its_words():
    nav = (WEB / "app-nav.js").read_text(encoding="utf-8")
    assert 'id="update-pill"' in nav
    assert "/api/system/update-status" in nav
    assert "/api/system/reload" in nav
    assert "common.update_now" in nav
    for lang in ("en", "es"):
        words = json.loads((WEB / "i18n" / (lang + ".json")).read_text(encoding="utf-8"))
        assert words["common"]["update_now"]
        assert words["common"]["updating"]
