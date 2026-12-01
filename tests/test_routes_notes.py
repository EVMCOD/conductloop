"""The notes group, out of the monolith (task #22).

``/api/notes/<id>``, ``/api/notes/<id>/backlinks``, ``/api/notes/<id>/links``,
``/api/notes/<id>/save``, ``/api/notes/<id>/ai-action`` and
``/api/backlinks/stats`` moved from server.py's if/elif onto the shared route
registry (``ops_dashboard/routes_notes.py``). This file pins what the move
must not change:

* the same routes, with the same methods;
* the same answers: the same status codes and the same bodies (including the
  corners — a GET on a write path is still a 405, and an id that is not a
  number is still a 400 on a GET);
* the same security: a GET from outside the machine needs a session, and a
  write needs one too (plus the CSRF token), exactly as before the move.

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

NOTE_ROUTES = (
    ("GET", "/api/notes/<doc_id>"),
    ("GET", "/api/notes/<doc_id>/"),
    ("GET", "/api/notes/"),
    ("GET", "/api/notes/<doc_id>/backlinks"),
    ("GET", "/api/notes/<doc_id>/links"),
    ("GET", "/api/notes/<doc_id>/save"),
    ("POST", "/api/notes/<doc_id>/save"),
    ("GET", "/api/notes/<doc_id>/ai-action"),
    ("POST", "/api/notes/<doc_id>/ai-action"),
    ("GET", "/api/backlinks/stats"),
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
    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "notes.db")
    _db.init_db()
    return _db


@pytest.fixture()
def notes(db):
    """Two fictional notes, and a link from one to the other."""
    northwind = db.create_document(source="note", path="northwind/note.md",
                                   title="Northwind note", content="the original text")
    alex = db.create_document(source="note", path="alex/other.md",
                              title="Alex other", content="another note")
    db.add_note_link(alex, northwind, link_type="mention", context="see this")
    return {"northwind": northwind, "alex": alex}


@pytest.fixture()
def server(db, notes, tmp_path, monkeypatch):
    """The real handler on a real port; ``peer`` fakes where the request came
    from (another machine on the LAN)."""
    from ops_dashboard.server import DashboardHandler

    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path))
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


def _req(base: str, method: str, path: str, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"{base}{path}", data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read(), r.headers.get("Content-Type")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type")


def _get(base: str, path: str):
    return _req(base, "GET", path)


def _post(base: str, path: str, body: dict | None = None):
    return _req(base, "POST", path, body)


# ── the group is registered, not in the if/elif anymore ───────────────────

def test_the_note_routes_are_registered():
    """The group left server.py: it is on the shared registry now."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router
    registered = set(router.registered())
    for method, path in NOTE_ROUTES:
        assert (method, path) in registered, (method, path)


def test_the_monolith_does_not_grow_the_notes_group_back():
    """The point of the move: server.py does not answer the notes any more."""
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "ops_dashboard" / "server.py").read_text(
        encoding="utf-8")
    assert 'path.startswith("/api/notes/")' not in src
    assert 'path == "/api/backlinks/stats"' not in src
    assert "def _notes_get(" not in src
    assert "def _notes_save(" not in src
    assert "def _notes_ai_action(" not in src
    assert "def _notes_backlinks(" not in src
    assert "def _notes_links(" not in src


# ── the same answers as before ────────────────────────────────────────────

def test_the_note_itself(server, notes):
    st, body, ctype = _get(server(), f"/api/notes/{notes['northwind']}")
    assert st == 200
    assert ctype == "application/json"
    row = json.loads(body)
    assert row["id"] == notes["northwind"]
    assert row["path"] == "northwind/note.md"
    assert row["title"] == "Northwind note"
    assert row["content"] == "the original text"


def test_the_note_with_a_trailing_slash_is_the_same_note(server, notes):
    """The old chain read the id out of the path, so the slash was ignored."""
    st, body, _ = _get(server(), f"/api/notes/{notes['northwind']}/")
    assert st == 200
    assert json.loads(body)["id"] == notes["northwind"]


def test_the_backlinks_of_a_note(server, notes):
    st, body, ctype = _get(server(), f"/api/notes/{notes['northwind']}/backlinks")
    assert st == 200
    assert ctype == "application/json"
    payload = json.loads(body)
    assert payload["doc_id"] == notes["northwind"]
    assert payload["count"] == 1
    assert payload["backlinks"][0]["source_doc_id"] == notes["alex"]
    assert payload["backlinks"][0]["source_path"] == "alex/other.md"


def test_the_links_of_a_note(server, notes):
    st, body, _ = _get(server(), f"/api/notes/{notes['alex']}/links")
    assert st == 200
    payload = json.loads(body)
    assert payload["doc_id"] == notes["alex"]
    assert payload["count"] == 1
    assert payload["links"][0]["target_doc_id"] == notes["northwind"]


def test_the_count_of_the_links_of_the_library(server, notes):
    st, body, ctype = _get(server(), "/api/backlinks/stats")
    assert st == 200
    assert ctype == "application/json"
    payload = json.loads(body)
    assert payload["total"] == 1
    assert payload["docs_with_outgoing"] == 1
    assert payload["by_type"] == [{"link_type": "mention", "cnt": 1}]


def test_a_note_that_does_not_exist_is_not_found(server, notes):
    st, body, ctype = _get(server(), "/api/notes/999999")
    assert st == 404
    assert ctype == "application/json"
    assert body == b'{"error":"not found"}'


def test_an_id_that_is_not_a_number_is_refused(server, notes):
    st, body, ctype = _get(server(), "/api/notes/abc")
    assert st == 400
    assert ctype == "application/json"
    assert body == b'{"error":"bad doc id"}'


def test_the_group_without_a_note_is_refused(server, notes):
    st, body, _ = _get(server(), "/api/notes/")
    assert st == 400
    assert body == b'{"error":"bad doc id"}'


def test_a_get_on_a_write_path_is_not_allowed(server, notes):
    """A GET reached the writer before the move, and the writer refused it."""
    for path in (f"/api/notes/{notes['northwind']}/save",
                 f"/api/notes/{notes['northwind']}/ai-action"):
        st, body, ctype = _get(server(), path)
        assert st == 405, (path, st)
        assert ctype == "application/json"
        assert body == b'{"error":"method not allowed"}'


# ── the same writes ───────────────────────────────────────────────────────

def test_saving_a_note(server, db, notes):
    st, body, ctype = _post(server(), f"/api/notes/{notes['northwind']}/save",
                            {"content": "the new text"})
    assert st == 200
    assert ctype == "application/json"
    assert json.loads(body) == {"ok": True, "doc_id": notes["northwind"], "chars": len("the new text")}
    # The text is really in the library now.
    assert db.get_document(notes["northwind"])["content"] == "the new text"


def test_saving_a_note_without_a_string_is_refused(server, db, notes):
    st, body, ctype = _post(server(), f"/api/notes/{notes['northwind']}/save", {"content": 5})
    assert st == 400
    assert ctype == "application/json"
    assert body == b'{"error":"content must be a string"}'
    # The note was not touched.
    assert db.get_document(notes["northwind"])["content"] == "the original text"


def test_saving_a_note_that_does_not_exist_is_not_found(server, notes):
    st, body, ctype = _post(server(), "/api/notes/999999/save", {"content": "x"})
    assert st == 404
    assert ctype == "application/json"
    assert body == b'{"error":"doc not found"}'


def test_saving_a_note_with_an_id_that_is_not_a_number_is_not_found(server, notes):
    """The POST chain of before only matched numeric ids: the rest never
    reached a handler and fell through to the generic 404."""
    st, body, ctype = _post(server(), "/api/notes/abc/save", {"content": "x"})
    assert st == 404
    assert body == b"not found"


def test_an_unknown_ai_action_is_answered(server, notes):
    """The action is checked before the provider is asked, so this needs no
    key and no network."""
    st, body, ctype = _post(server(), f"/api/notes/{notes['northwind']}/ai-action",
                            {"action": "not-an-action"})
    assert st == 200
    assert ctype == "application/json"
    payload = json.loads(body)
    assert "unknown action" in payload["error"]


# ── the same security: outside the machine needs a session ───────────────

def test_the_note_routes_are_not_public(server, notes):
    """Before the move these were ordinary routes: from another machine they
    need a session, and they still do."""
    base = server(peer="192.168.50.7")
    doc_id = notes["northwind"]
    for path in (f"/api/notes/{doc_id}", f"/api/notes/{doc_id}/backlinks",
                 f"/api/notes/{doc_id}/links", "/api/backlinks/stats"):
        st, _, _ = _get(base, path)
        assert st == 401, (path, st)
    # A write needs one too.
    st, _, _ = _post(base, f"/api/notes/{doc_id}/save", {"content": "x"})
    assert st == 401
    # From the machine itself there is nothing to ask for.
    for path in (f"/api/notes/{doc_id}", f"/api/notes/{doc_id}/backlinks",
                 f"/api/notes/{doc_id}/links", "/api/backlinks/stats"):
        st, _, _ = _get(server(), path)
        assert st == 200, (path, st)
