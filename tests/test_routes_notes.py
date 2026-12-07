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

On top of that it locks in the zero-500 stability of the group: every route
of it, with every method and with the bodies a request can carry (the good
ones, the empty ones, the broken ones and the ones of a note that is not
there), answers with a status and never with the traceback of the server.
Three corners of the group are pinned as well, because they used to be an
answer of 500: an id bigger than a row of the library (the database cannot
even hold it), a body that is JSON but not an object (a ``null``, a list, a
string) and a save without a content (the old chain read it as an empty
text and erased the note with it).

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

# The paths of the group that are not a route of it: the group answers a
# clean 404 (in JSON) on them, so a client that asks for a path that does
# not exist reads an answer and not the traceback of the server.
UNKNOWN_ROUTES = (
    ("GET", "/api/notes/<rest...>"),
    ("POST", "/api/notes/<rest...>"),
    ("PUT", "/api/notes/<rest...>"),
    ("PATCH", "/api/notes/<rest...>"),
    ("DELETE", "/api/notes/<rest...>"),
    ("GET", "/api/notes"),
    ("POST", "/api/notes"),
    ("PUT", "/api/notes"),
    ("PATCH", "/api/notes"),
    ("DELETE", "/api/notes"),
)

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = (
    "Traceback (most recent call last)",
    "internal server error",
    "TemplateNotFound",
    "jinja2.exceptions",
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


def _req(base: str, method: str, path: str, body: dict | None = None, *,
         raw: bytes | None = None):
    """(status, the body, the content type) of a request.

    A 400 or a 500 is a status and not an exception: the tests are about
    them. ``raw`` is the body of the request as it goes on the wire, for
    the bodies that are not JSON at all.
    """
    data = raw
    if data is None and body is not None:
        data = json.dumps(body).encode()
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


def _post(base: str, path: str, body: dict | None = None, *, raw: bytes | None = None):
    return _req(base, "POST", path, body, raw=raw)


def _write(base: str, method: str, path: str, body: dict | None = None, *,
           raw: bytes | None = None):
    return _req(base, method, path, body, raw=raw)


def _looks_like_a_server_error(text: str) -> bool:
    """True when the body of the answer carries the traceback of the server."""
    return any(marker in text for marker in _ERROR_MARKERS)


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
    reached a handler and fell through to the generic 404.

    The answer is the same 404, but in JSON: every answer of the group is
    JSON, and a caller of an API cannot read a plain text.
    """
    st, body, ctype = _post(server(), "/api/notes/abc/save", {"content": "x"})
    assert st == 404
    assert ctype == "application/json"
    assert body == b'{"error":"not found"}'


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


def test_the_writes_of_the_group_are_not_public_either(server, notes):
    """Every method that writes answers 401 from another machine.

    The gate is the gate of every write of the app: a session (or the
    machine itself) and the CSRF token. A write of the group that is not
    refused here would write the library of somebody else's machine.
    """
    base = server(peer="192.168.50.7")
    doc_id = notes["northwind"]
    for method, path in (("POST", f"/api/notes/{doc_id}/save"),
                         ("POST", f"/api/notes/{doc_id}/ai-action"),
                         ("PUT", f"/api/notes/{doc_id}"),
                         ("PATCH", f"/api/notes/{doc_id}"),
                         ("DELETE", f"/api/notes/{doc_id}")):
        st, _, _ = _write(base, method, path, {"content": "x"})
        assert st == 401, (method, path, st)


# ── the bodies that are not a body ────────────────────────────────────────

def test_a_body_that_is_not_json_is_refused(server, db, notes):
    """A broken body is a clean 400, and the note is not touched.

    The old chain read a broken body as an empty one and saved it: the
    note was erased by a request that never carried a content.
    """
    base = server()
    doc_id = notes["northwind"]
    for raw in (b"{not json", b"}{", b"\xff\xfe", b"[1, 2", b"{\"content\": "):
        st, body, ctype = _post(base, f"/api/notes/{doc_id}/save", raw=raw)
        assert st == 400, (raw, st, body[:200])
        assert ctype == "application/json", (raw, ctype)
        assert json.loads(body)["error"] == "bad json"
    assert db.get_document(doc_id)["content"] == "the original text"


def test_a_body_that_is_empty_is_refused(server, db, notes):
    """A request without a body is not a save either."""
    base = server()
    doc_id = notes["northwind"]
    st, body, ctype = _post(base, f"/api/notes/{doc_id}/save", raw=b"")
    assert st == 400
    assert ctype == "application/json"
    assert json.loads(body) == {"error": "content required"}
    assert db.get_document(doc_id)["content"] == "the original text"


def test_a_body_that_is_not_an_object_is_refused(server, db, notes):
    """JSON that is not an object is a 400 too: a save is an object."""
    base = server()
    doc_id = notes["northwind"]
    for raw in (b"null", b"[1, 2]", b'"a note"', b"42", b"true"):
        st, body, ctype = _post(base, f"/api/notes/{doc_id}/save", raw=raw)
        assert st == 400, (raw, st, body[:200])
        assert ctype == "application/json"
        assert json.loads(body)["error"] == "body must be a JSON object"
    assert db.get_document(doc_id)["content"] == "the original text"


def test_a_body_that_is_not_json_is_refused_by_the_ai_action_too(server, notes):
    """The AI action reads the body the same way the save does."""
    base = server()
    doc_id = notes["northwind"]
    for raw in (b"{not json", b"null", b"[1, 2]"):
        st, body, ctype = _post(base, f"/api/notes/{doc_id}/ai-action", raw=raw)
        assert st == 400, (raw, st, body[:200])
        assert ctype == "application/json"
        assert "error" in json.loads(body)


def test_a_save_without_a_content_is_refused(server, db, notes):
    """An empty object is not a save: the note keeps its text.

    The old chain read the missing key as an empty text and erased the
    note with it. A save without a content is refused instead.
    """
    base = server()
    doc_id = notes["northwind"]
    st, body, ctype = _post(base, f"/api/notes/{doc_id}/save", {})
    assert st == 400
    assert ctype == "application/json"
    assert json.loads(body) == {"error": "content required"}
    assert db.get_document(doc_id)["content"] == "the original text"


def test_a_save_with_an_empty_content_empties_the_note(server, db, notes):
    """An empty text is a text: the user emptied the note on purpose."""
    base = server()
    doc_id = notes["northwind"]
    st, body, ctype = _post(base, f"/api/notes/{doc_id}/save", {"content": ""})
    assert st == 200
    assert json.loads(body) == {"ok": True, "doc_id": doc_id, "chars": 0}
    assert db.get_document(doc_id)["content"] == ""


def test_a_save_with_a_null_content_empties_the_note(server, db, notes):
    """A null content is an empty note too."""
    base = server()
    doc_id = notes["northwind"]
    st, body, _ = _post(base, f"/api/notes/{doc_id}/save", {"content": None})
    assert st == 200
    assert json.loads(body)["chars"] == 0
    assert db.get_document(doc_id)["content"] == ""


def test_a_save_with_a_content_that_is_not_a_string_is_refused(server, db, notes):
    """A number, a list or an object is not a text."""
    base = server()
    doc_id = notes["northwind"]
    for content in (5, 0, 1.5, True, ["a"], {"a": 1}):
        st, body, ctype = _post(base, f"/api/notes/{doc_id}/save", {"content": content})
        assert st == 400, (content, st)
        assert ctype == "application/json"
        assert json.loads(body) == {"error": "content must be a string"}
    assert db.get_document(doc_id)["content"] == "the original text"


# ── the ids that are not ids ──────────────────────────────────────────────

def test_an_id_that_is_bigger_than_a_row_is_not_found(server, notes):
    """An id bigger than a row of the library is not a note.

    The database holds a signed 64-bit integer: an id beyond it used to
    be an answer of 500 ("integer too large") on every route of the group.
    """
    base = server()
    huge = "9" * 30
    for path in (f"/api/notes/{huge}", f"/api/notes/{huge}/backlinks",
                 f"/api/notes/{huge}/links", f"/api/notes/{huge}/save",
                 f"/api/notes/{huge}/ai-action"):
        st, body, ctype = _get(base, path)
        assert st == 404, (path, st, body[:200])
        assert ctype == "application/json"
        assert json.loads(body) == {"error": "not found"}
    # A write with such an id is a 404 too, and the note is not there.
    st, body, ctype = _post(base, f"/api/notes/{huge}/save", {"content": "x"})
    assert st == 404
    assert ctype == "application/json"
    assert json.loads(body) == {"error": "not found"}


def test_a_negative_id_is_not_found(server, notes):
    """An id that is not a number of a row is not a note either."""
    st, body, ctype = _get(server(), "/api/notes/-1")
    assert st == 404
    assert ctype == "application/json"
    assert json.loads(body) == {"error": "not found"}


def test_an_id_with_spaces_or_zeros_is_the_note(server, notes):
    """The id is read as a number: "007" is the note 7."""
    doc_id = notes["northwind"]
    st, body, _ = _get(server(), f"/api/notes/{doc_id:07d}")
    assert st == 200
    assert json.loads(body)["id"] == doc_id


def test_an_encoded_id_is_not_a_number(server, notes):
    """The path is not decoded: an id that carries letters is not a number."""
    for path in ("/api/notes/7%20", "/api/notes/7%2F8", "/api/notes/abc%20def"):
        st, body, ctype = _get(server(), path)
        assert st == 400, (path, st)
        assert ctype == "application/json"
        assert body == b'{"error":"bad doc id"}'


def test_the_links_of_a_note_that_does_not_exist_are_empty(server, notes):
    """A note that is not there has no links: an empty list, not an error."""
    base = server()
    for path in ("/api/notes/999999/backlinks", "/api/notes/999999/links"):
        st, body, ctype = _get(base, path)
        assert st == 200, (path, st)
        assert ctype == "application/json"
        payload = json.loads(body)
        assert payload["doc_id"] == 999999
        assert payload["count"] == 0
        assert payload["backlinks" if "backlinks" in payload else "links"] == []


def test_the_ai_action_of_a_note_that_does_not_exist_is_answered(server, notes):
    """The action is asked of a note that is not there: an answer, not a 500.

    The note is looked up before the provider is asked, so this needs no
    key and no network.
    """
    st, body, ctype = _post(server(), "/api/notes/999999/ai-action",
                            {"action": "summarize"})
    assert st == 200
    assert ctype == "application/json"
    assert json.loads(body)["error"] == "doc not found"


# ── the paths of the group that are not a route of it ─────────────────────

def test_the_unknown_paths_of_the_group_are_registered():
    """The paths of the notes that are not a route are on the registry too:
    they answer a clean 404 in JSON instead of falling through to the chain
    of the monolith (whose 404 is a plain text)."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router

    registered = set(router.registered())
    for method, path in UNKNOWN_ROUTES:
        assert (method, path) in registered, (method, path)


@pytest.mark.parametrize("method", ["GET", "POST", "PUT", "PATCH", "DELETE"])
@pytest.mark.parametrize("path", [
    "/api/notes",
    "/api/notes/7",
    "/api/notes/7/unknown",
    "/api/notes/7/save/extra",
])
def test_an_unknown_path_of_the_notes_is_a_clean_404(server, notes, method, path):
    """A path of the notes that is not a route of it is a 404 in JSON.

    The generic 404 of the server is a plain text; the group answers in
    JSON on every path, so a client can read the answer of a mistake.
    """
    st, body, ctype = _write(server(), method, path, {"content": "x"})
    assert st == 404, (method, path, st, body[:200])
    assert ctype == "application/json", (method, path, ctype)
    assert json.loads(body) == {"error": "not found"}
    assert not _looks_like_a_server_error(body.decode("utf-8", "replace"))


def test_an_unknown_path_with_an_id_that_is_not_a_number_is_refused(server, notes):
    """The id of the path is read as the chain read it: a bad id is a 400.

    The old chain read the id out of the path of any path under
    /api/notes/ and answered 400 "bad doc id" when it was not a number
    (a GET), and 404 on a POST (the POST chain only matched numeric ids).
    """
    base = server()
    st, body, ctype = _get(base, "/api/notes/abc/unknown")
    assert st == 400
    assert ctype == "application/json"
    assert body == b'{"error":"bad doc id"}'
    st, body, ctype = _post(base, "/api/notes/abc/unknown", {"content": "x"})
    assert st == 404
    assert ctype == "application/json"
    assert body == b'{"error":"not found"}'


def test_the_group_without_a_slash_is_a_clean_404(server, notes):
    """/api/notes (without the slash) is not a route of the group."""
    st, body, ctype = _get(server(), "/api/notes")
    assert st == 404
    assert ctype == "application/json"
    assert json.loads(body) == {"error": "not found"}


# ── the answers of the group are always JSON ──────────────────────────────

def test_every_answer_of_the_group_is_json(server, notes):
    """Whatever the request carries, the answer of the group is JSON.

    A caller of an API parses the body of every answer: a plain text on
    one path is a parse error in the client, and the client does not know
    what happened.
    """
    base = server()
    doc_id = notes["northwind"]
    paths = (f"/api/notes/{doc_id}", f"/api/notes/{doc_id}/",
             f"/api/notes/{doc_id}/backlinks", f"/api/notes/{doc_id}/links",
             f"/api/notes/{doc_id}/save", f"/api/notes/{doc_id}/ai-action",
             f"/api/notes/{doc_id}/unknown", "/api/notes/", "/api/notes",
             "/api/notes/abc", "/api/notes/999999", "/api/backlinks/stats")
    for method in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        for path in paths:
            st, body, ctype = _write(base, method, path, {"content": "x"})
            assert ctype == "application/json", (method, path, ctype)
            assert json.loads(body) is not None, (method, path, body[:200])
            assert st < 500, (method, path, st, body[:200])


# ── the sweep: no route of the group answers with a server error ──────────

# Every route of the group, with every method and with the bodies a request
# can carry: the good ones, the empty ones, the broken ones and the ones of
# a note that is not there. The answer of each of them is a status and never
# a traceback.
#
# The AI action is asked of an action that does not exist and of a note that
# is not there on purpose: the action is checked before the provider is, so
# the sweep needs no key and no network.
SWEEP = (
    ("the note", "GET", "/api/notes/1", None),
    ("the note", "POST", "/api/notes/1", b'{"content": "x"}'),
    ("the note", "PUT", "/api/notes/1", b'{"content": "x"}'),
    ("the note", "PATCH", "/api/notes/1", b'{"content": "x"}'),
    ("the note", "DELETE", "/api/notes/1", None),
    ("the note with a slash", "GET", "/api/notes/1/", None),
    ("the group", "GET", "/api/notes/", None),
    ("the group", "POST", "/api/notes/", b'{"content": "x"}'),
    ("the group without a slash", "GET", "/api/notes", None),
    ("the group without a slash", "POST", "/api/notes", b"{}"),
    ("the backlinks", "GET", "/api/notes/1/backlinks", None),
    ("the links", "GET", "/api/notes/1/links", None),
    ("the save", "GET", "/api/notes/1/save", None),
    ("the save", "POST", "/api/notes/1/save", b'{"content": "x"}'),
    ("the save empty", "POST", "/api/notes/1/save", b"{}"),
    ("the save broken", "POST", "/api/notes/1/save", b"{not json"),
    ("the save list", "POST", "/api/notes/1/save", b"[1, 2]"),
    ("the save null", "POST", "/api/notes/1/save", b"null"),
    ("the save no body", "POST", "/api/notes/1/save", b""),
    ("the save put", "PUT", "/api/notes/1/save", b'{"content": "x"}'),
    ("the save patch", "PATCH", "/api/notes/1/save", b'{"content": "x"}'),
    ("the save delete", "DELETE", "/api/notes/1/save", None),
    ("the ai action", "GET", "/api/notes/1/ai-action", None),
    ("the ai action", "POST", "/api/notes/1/ai-action", b'{"action": "not-an-action"}'),
    ("the ai action empty", "POST", "/api/notes/1/ai-action", b"{}"),
    ("the ai action broken", "POST", "/api/notes/1/ai-action", b"{not json"),
    ("the ai action list", "POST", "/api/notes/1/ai-action", b"[1, 2]"),
    ("the ai action put", "PUT", "/api/notes/1/ai-action", b'{"action": "not-an-action"}'),
    ("the ai action delete", "DELETE", "/api/notes/1/ai-action", None),
    ("the stats", "GET", "/api/backlinks/stats", None),
    ("the stats", "POST", "/api/backlinks/stats", b"{}"),
    ("the unknown path", "GET", "/api/notes/1/unknown", None),
    ("the unknown path", "POST", "/api/notes/1/unknown", b'{"content": "x"}'),
    ("the unknown path", "PUT", "/api/notes/1/unknown", b'{"content": "x"}'),
    ("the unknown path", "PATCH", "/api/notes/1/unknown", b'{"content": "x"}'),
    ("the unknown path", "DELETE", "/api/notes/1/unknown", None),
)


@pytest.mark.parametrize("label,method,path,raw", SWEEP, ids=[s[0] for s in SWEEP])
def test_no_route_of_the_group_answers_with_a_server_error(server, notes, label, method, path, raw):
    """Every route of the group answers with a status and never with the
    traceback of the server.

    A 500 in the group is invisible: the editor of a note asks for the
    note on every keystroke of its title, and a note that cannot be read
    is a note nobody can edit.
    """
    st, body, ctype = _write(server(), method, path, raw=raw)
    text = body.decode("utf-8", "replace")
    assert st < 500, f"{method} {path} ({label}) answered {st}: {text[:300]}"
    assert not _looks_like_a_server_error(text), f"{method} {path} ({label}) leaked a traceback"
    assert ctype == "application/json", f"{method} {path} ({label}) answered {ctype}"
    assert json.loads(text) is not None, f"{method} {path} ({label}) answered {text[:300]}"
