"""The mobile companion of ConductLoop (task #292): the cockpit of the phone.

The phone that paired with this machine (the QR of /pair) gets a remote
control of its own: ``/mobile``, a page built for a thumb, and one endpoint
that answers with everything the page shows.

What is checked here:

* the four routes exist, and they live on the shared registry (not in the
  if/elif of server.py);
* the snapshot carries the four blocks it promises (``active_sessions``,
  ``recent_taskflows``, ``connector_health``, ``recent_captures``), each one
  wrapped: a block that cannot be read degrades and the other three still
  answer (never a 500);
* who may read it: this machine and the devices that paired with it. A
  stranger gets a clean 401 in JSON, never a 500 and never a page of text;
* no secret travels in it: not the key of a session, not the token of a
  device, and a capture that quotes a key is redacted on the way out;
* the page itself: no inline code (no ``<script>`` block, no ``style=``, no
  ``on*=``), only the tokens of the design system, a narrow block of its
  own, and its words in the two languages.

The people in the fixtures are fictional on purpose (``iPhone``, ``alpha``).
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

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"
I18N = WEB / "i18n"

MOBILE_ROUTES = (
    ("GET", "/api/mobile/overview"),
    ("GET", "/mobile"),
    ("GET", "/mobile.css"),
    ("GET", "/mobile.js"),
)

# The four blocks of the snapshot: each one wrapped, each one able to fail
# on its own.
BLOCKS = ("active_sessions", "recent_taskflows", "connector_health", "recent_captures")

# The six fields a session shows on the phone. Nothing else.
SESSION_FIELDS = {"id", "name", "status", "model", "branch", "updated_at"}


# ── the fixtures ───────────────────────────────────────────────────────────

def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture()
def db(tmp_path, monkeypatch):
    from ops_dashboard import db as _db
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(tmp_path / "mobile.db"))
    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "mobile.db")
    _db.init_db()
    return _db


@pytest.fixture()
def server(db, tmp_path, monkeypatch):
    """The real handler on a real port. ``peer`` fakes where the request
    came from: a phone on the network is not this machine."""
    from ops_dashboard.server import DashboardHandler

    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPS_ALLOW_MOBILE", "setting")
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


def _call(base: str, method: str = "GET", path: str = "/", body: dict | None = None,
          token: str | None = None):
    """A request, and the answer of the server: the status, the body and
    the headers."""
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        f"{base}{path}", method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def _session(tmp_path, name: str = "alpha", status: str = "created",
             model: str = "sonnet", branch: str = "main") -> int:
    """A session of the machine, the way the store makes one."""
    from ops_dashboard import db as _db
    from ops_dashboard.sessions.store import SessionStore

    store = SessionStore()
    store.mark_repo(str(tmp_path))
    sid = store.create_session(name=name, role="engineer", provider="anthropic",
                               model=model, repo_path=str(tmp_path), base_ref="main",
                               budget_cost_cents=500)
    if status != "created":
        store.set_session_status(sid, status)
    if branch:
        with _db.get_connection() as conn:
            conn.execute("UPDATE agent_sessions SET branch = ? WHERE id = ?", (branch, sid))
            conn.commit()
    return sid


# ── the routes ─────────────────────────────────────────────────────────────

def test_the_mobile_routes_are_registered():
    """They are on the shared registry: the dispatcher finds them before
    the if/elif of server.py."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router
    registered = set(router.registered())
    for method, path in MOBILE_ROUTES:
        assert (method, path) in registered, (method, path)


def test_the_monolith_does_not_answer_the_mobile_paths():
    """The point of the registry: server.py does not answer /mobile nor the
    overview any more."""
    src = (ROOT / "ops_dashboard" / "server.py").read_text(encoding="utf-8")
    assert 'path == "/api/mobile/overview"' not in src
    assert 'path == "/mobile"' not in src


def test_the_module_is_in_the_hidden_imports_of_the_desktop_app():
    """The frozen app (PyInstaller) has to know the module, or the page is
    a 404 in the app."""
    spec = (ROOT / "desktop" / "conductloop_server.spec").read_text(encoding="utf-8")
    assert '"ops_dashboard.routes_mobile"' in spec
    ratchet = (ROOT / "scripts" / "mypy-ratchet.txt").read_text(encoding="utf-8")
    assert "ops_dashboard/routes_mobile.py" in ratchet


# ── the snapshot, unit by unit ─────────────────────────────────────────────

def test_the_snapshot_has_the_four_blocks(db):
    from ops_dashboard import routes_mobile
    overview = routes_mobile.build_overview(now=1700000000.0, caller="iPhone", local=False)
    assert overview["ok"] is True
    assert overview["generated_at"] == 1700000000
    assert overview["caller"] == {"name": "iPhone", "local": False}
    for name in BLOCKS:
        assert overview[name]["ok"] is True, name
    assert overview["active_sessions"]["items"] == []
    assert overview["recent_taskflows"]["runs"] == []
    # The library of the playbooks is the one of the app: the phone gets
    # the first five of it, and no more.
    templates = overview["recent_taskflows"]["templates"]
    assert len(templates) <= 5
    assert all(t["id"] and t["name"] for t in templates)
    assert overview["connector_health"]["healthy"] == 0
    assert overview["recent_captures"]["items"] == []


def test_a_block_that_cannot_be_read_degrades(monkeypatch, db):
    """One block that breaks is one block that says so: the other three
    still answer, and the answer is still a 200."""
    from ops_dashboard import routes_mobile

    def boom():
        raise RuntimeError("the disk is on fire")

    monkeypatch.setattr(routes_mobile, "_sessions_block", boom)
    overview = routes_mobile.build_overview()
    assert overview["ok"] is True
    assert overview["active_sessions"]["ok"] is False
    assert overview["active_sessions"]["error"] == "unavailable"
    assert overview["active_sessions"]["items"] == []
    assert overview["active_sessions"]["count"] == 0
    for name in ("recent_taskflows", "connector_health", "recent_captures"):
        assert overview[name]["ok"] is True, name


def test_the_snapshot_carries_the_sessions_of_the_machine(db, tmp_path):
    from ops_dashboard import routes_mobile
    _session(tmp_path, name="alpha", status="waiting_human", model="sonnet", branch="main")
    overview = routes_mobile.build_overview()
    items = overview["active_sessions"]["items"]
    assert len(items) == 1
    item = items[0]
    assert set(item) == SESSION_FIELDS
    assert item["name"] == "alpha"
    assert item["status"] == "waiting_human"
    assert item["model"] == "sonnet"
    assert item["branch"] == "main"
    assert overview["active_sessions"]["count"] == 1


def test_a_finished_session_is_not_in_the_snapshot(db, tmp_path):
    from ops_dashboard import routes_mobile
    _session(tmp_path, name="alpha", status="closed")
    overview = routes_mobile.build_overview()
    assert overview["active_sessions"]["items"] == []


def test_the_snapshot_carries_the_captures_of_the_inbox(db):
    from ops_dashboard import capture, routes_mobile
    capture.add("a note from the phone", kind="note", source="mobile")
    overview = routes_mobile.build_overview()
    items = overview["recent_captures"]["items"]
    assert len(items) == 1
    assert items[0]["content"] == "a note from the phone"
    assert overview["recent_captures"]["count"] == 1


def test_a_capture_of_the_snapshot_is_cut_short(db):
    """The snapshot is small on purpose: a long note does not travel whole."""
    from ops_dashboard import capture, routes_mobile
    capture.add("x" * 900, kind="note", source="mobile")
    overview = routes_mobile.build_overview()
    content = overview["recent_captures"]["items"][0]["content"]
    assert len(content) <= 241
    assert content.endswith("…")


def test_the_snapshot_carries_no_key_of_a_session(db, tmp_path):
    """A session stores the *name* of a key, never the key. The phone does
    not get the name either: six fields and nothing else."""
    from ops_dashboard import db as _db
    from ops_dashboard import routes_mobile
    sid = _session(tmp_path, name="alpha")
    with _db.get_connection() as conn:
        conn.execute("UPDATE agent_sessions SET key_ref = 'byok.anthropic.default' "
                     "WHERE id = ?", (sid,))
        conn.commit()
    overview = routes_mobile.build_overview()
    body = json.dumps(overview)
    assert "byok.anthropic.default" not in body
    assert "key_ref" not in body


# ── who may read the snapshot ──────────────────────────────────────────────

class _StubHandler:
    """A caller that is neither this machine nor a paired device."""

    def __init__(self, local: bool = False, user: dict | None = None):
        self.local = local
        self.user = user
        self.sent: list[tuple] = []

    def _is_local(self) -> bool:
        return self.local

    def _current_user(self):
        return self.user

    def _send(self, status, body, content_type, headers=None):
        self.sent.append((status, body, content_type))


def test_the_gate_of_the_route_opens_for_this_machine():
    from ops_dashboard import routes_mobile
    assert routes_mobile._may_read(_StubHandler(local=True)) is True


def test_the_gate_of_the_route_opens_for_a_paired_device():
    from ops_dashboard import routes_mobile
    handler = _StubHandler(local=False, user={"name": "iPhone", "device": True})
    assert routes_mobile._may_read(handler) is True


def test_the_gate_of_the_route_closes_for_a_stranger():
    from ops_dashboard import routes_mobile
    assert routes_mobile._may_read(_StubHandler(local=False, user=None)) is False


def test_the_route_refuses_a_stranger_by_itself():
    """Even if the gate of the server let the call through, the route says
    no: and it says it in JSON."""
    from ops_dashboard import routes_mobile
    handler = _StubHandler()
    routes_mobile.mobile_overview(handler)
    assert handler.sent
    status, body, content_type = handler.sent[0]
    assert status == 401
    assert "json" in content_type
    assert json.loads(body)["error"] == "unauthorized"


# ── the snapshot over HTTP ─────────────────────────────────────────────────

def test_the_overview_answers_200_on_this_machine(server, db):
    st, body, _ = _call(server(), "GET", "/api/mobile/overview")
    assert st == 200
    data = json.loads(body)
    assert data["ok"] is True
    assert data["caller"]["local"] is True
    for name in BLOCKS:
        assert data[name]["ok"] is True, name


def test_a_stranger_gets_a_clean_401(server, db):
    """A phone on the network that did not pair gets a JSON answer, not a
    500 and not a page of text."""
    st, body, headers = _call(server(peer="192.168.50.7"), "GET", "/api/mobile/overview")
    assert st == 401
    assert "json" in headers.get("Content-Type", "")
    assert json.loads(body)["error"]


def test_a_paired_phone_reads_the_snapshot(server, db):
    """The phone that paired with this machine is exactly the caller this
    endpoint is for: it reads the snapshot."""
    token = db.create_device_token(name="iPhone")
    base = server(peer="192.168.50.7")
    st, body, _ = _call(base, "GET", "/api/mobile/overview", token=token)
    assert st == 200
    data = json.loads(body)
    assert data["caller"]["name"] == "iPhone"
    assert data["caller"]["local"] is False


def test_a_revoked_phone_gets_a_401(server, db):
    token = db.create_device_token(name="iPhone")
    db.revoke_device_token(db.list_device_tokens()[0]["id"])
    st, body, _ = _call(server(peer="192.168.50.7"), "GET", "/api/mobile/overview", token=token)
    assert st == 401
    assert json.loads(body)["error"]


def test_a_broken_block_does_not_break_the_answer(server, db, monkeypatch):
    """The Zero-500 promise, over HTTP: a block that cannot be read is a
    200 with the other three."""
    from ops_dashboard import routes_mobile

    def boom():
        raise RuntimeError("the disk is on fire")

    monkeypatch.setattr(routes_mobile, "_sessions_block", boom)
    st, body, _ = _call(server(), "GET", "/api/mobile/overview")
    assert st == 200
    data = json.loads(body)
    assert data["active_sessions"]["ok"] is False
    assert data["active_sessions"]["error"] == "unavailable"
    assert data["recent_taskflows"]["ok"] is True


def test_the_answer_carries_no_secret(server, db, tmp_path):
    """A capture that quotes a key is redacted on the way out."""
    from ops_dashboard import capture
    secret = "sk-ant-abcdefghijklmnopqrstuvwxyz"
    capture.add(f"the key of the machine is {secret}", kind="note", source="mobile")
    st, body, _ = _call(server(), "GET", "/api/mobile/overview")
    assert st == 200
    assert secret.encode() not in body
    assert b"REDACTED" in body


# ── the page, its stylesheet and its script ────────────────────────────────

def test_the_phone_reaches_the_page_without_a_token(server, db):
    """A browser cannot send a header with a page: the shell of the
    companion is open (it carries no data of the app), and the data asks
    for the token."""
    st, body, headers = _call(server(peer="192.168.50.7"), "GET", "/mobile")
    assert st == 200
    assert b"<html" in body.lower()
    csp = headers.get("Content-Security-Policy", "")
    assert "script-src 'self'" in csp
    assert "style-src 'self'" in csp
    assert "'unsafe-inline'" not in csp


def test_the_stylesheet_and_the_script_are_served(server, db):
    st, body, headers = _call(server(), "GET", "/mobile.css")
    assert st == 200
    assert "text/css" in headers.get("Content-Type", "")
    assert b"--cl-" in body
    st, body, headers = _call(server(), "GET", "/mobile.js")
    assert st == 200
    assert "javascript" in headers.get("Content-Type", "")
    assert b"/api/mobile/overview" in body


def test_the_page_carries_no_inline_code():
    """The strict policy of the server (script-src 'self') allows no inline
    script, no inline style and no inline handler."""
    page = (WEB / "mobile.html").read_text(encoding="utf-8")
    for tag in re.findall(r"<script\b[^>]*>", page, re.I):
        assert "src=" in tag, tag
    assert not re.search(r"<style\b", page, re.I)
    assert not re.search(r"""\sstyle\s*=""", page, re.I)
    assert not re.search(r"""\son[a-z]+\s*=""", page, re.I)


def test_the_script_of_the_page_writes_no_style_and_no_handler():
    """The script may not write a style of its own either: the look of the
    page lives in the stylesheet."""
    script = (WEB / "mobile.js").read_text(encoding="utf-8")
    assert not re.search(r"\.style\s*=", script)
    assert not re.search(r"""setAttribute\(\s*["'](?:style|on)""", script, re.I)
    assert "@media" not in script


def test_the_stylesheet_uses_only_the_tokens_of_the_design_system():
    """No colour of its own: the page reads the same in light and in dark."""
    css = (WEB / "mobile.css").read_text(encoding="utf-8")
    tokens = set(re.findall(r"var\((--[a-z0-9-]+)", css))
    assert tokens, "the stylesheet asks for no token at all"
    assert all(token.startswith("--cl-") for token in tokens), sorted(tokens)
    theme = (WEB / "theme.css").read_text(encoding="utf-8")
    declared = set(re.findall(r"(--[a-z0-9-]+)\s*:", theme))
    unknown = tokens - declared
    assert not unknown, "the design system does not declare: " + ", ".join(sorted(unknown))
    # No colour written down: a #hex or a rgb() belongs to one appearance.
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", css)
    assert not re.search(r"\b(?:rgba?|hsla?)\s*\(", css, re.I)


def test_the_stylesheet_has_a_narrow_block_of_its_own():
    """A phone is a narrow screen: the counters wrap, the search takes a
    line of its own, the long texts break."""
    css = (WEB / "mobile.css").read_text(encoding="utf-8")
    match = re.search(r"@media\s*\(max-width:\s*768px\)\s*\{", css)
    assert match, "no (max-width: 768px) breakpoint"
    body = _block_body(css, match.end() - 1)
    rules = len(re.findall(r"\{", body))
    assert rules >= 8, "the narrow block has only " + str(rules) + " rules"


def _block_body(src: str, start: int) -> str:
    """The body of the block whose brace is at ``start``."""
    depth = 0
    for index in range(start, len(src)):
        char = src[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return src[start + 1:index]
    raise AssertionError("the braces are not balanced")


# ── the words ──────────────────────────────────────────────────────────────

def _leaves(obj: dict, prefix: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in obj.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            out.update(_leaves(value, path))
        else:
            out[path] = value
    return out


def test_the_two_languages_say_the_same_thing():
    english = json.loads((I18N / "mobile.en.json").read_text(encoding="utf-8"))
    spanish = json.loads((I18N / "mobile.es.json").read_text(encoding="utf-8"))
    en_words = _leaves(english)
    es_words = _leaves(spanish)
    assert set(en_words) == set(es_words), (
        "only in English: " + str(sorted(set(en_words) - set(es_words)))
        + "; only in Spanish: " + str(sorted(set(es_words) - set(en_words))))
    for key, value in en_words.items():
        assert value.strip(), key + " is empty"
        assert es_words[key].strip(), key + " is empty in Spanish"


def test_every_word_the_page_asks_for_is_written():
    """A word that nobody wrote is shown as the key itself."""
    page = (WEB / "mobile.html").read_text(encoding="utf-8")
    script = (WEB / "mobile.js").read_text(encoding="utf-8")
    asked = set(re.findall(r"""data-i18n(?!-pages\b)(?:-[a-z]+)?\s*=\s*["']([^"']+)["']""", page))
    asked |= set(re.findall(r"""tr\(\s*["']([^"']+)["']""", script))
    asked = {key for key in asked if key}
    assert asked, "the page asks for no word at all"
    for locale in ("en", "es"):
        words = _leaves(json.loads((I18N / f"mobile.{locale}.json").read_text(encoding="utf-8")))
        for key in sorted(asked):
            assert key in words, f"mobile.{locale}.json has no {key}"


def test_the_shared_dictionary_knows_the_companion():
    """The bar of the app links the companion: the word is in the shared
    dictionary of the two languages."""
    for locale, word in (("en", "Mobile companion"), ("es", "Compañero móvil")):
        words = _leaves(json.loads((I18N / f"{locale}.json").read_text(encoding="utf-8")))
        assert words.get("nav.mobile") == word


# ── the pairing ────────────────────────────────────────────────────────────

def test_the_qr_carries_the_cockpit_of_the_phone(server, db):
    """The link of the pairing opens the companion on the device that just
    paired, with its token in the *fragment*: a fragment never reaches the
    server, so the token does not end up in the log."""
    st, body, _ = _call(server(), "POST", "/api/pair/start", {"name": "iPhone"})
    assert st == 200
    data = json.loads(body)
    mobile = data["mobile"]
    assert mobile.endswith("#token=" + data["token"])
    assert "/mobile" in mobile
    assert "?" not in mobile, "the token must not travel in the query"
    payload = json.loads(data["qr_payload"])
    assert payload["mobile"] == mobile
