"""The notes group, out of the monolith (task #22).

One question: *what does this note say, and what is around it?* The note
itself (what the editor opens), the notes that link TO it (its backlinks),
the notes it links TO (its links), the save of an edited note, the AI
actions on it (summarize, expand, translate, key points, action items) and
the count of the links the library holds.

The group moved here with the same answers, the same status codes and the
same security: the GETs go through the same gate as before (the machine
itself needs nothing; anywhere else needs a session) and the writes keep
the session + CSRF gate every write has — the origin guard refuses a
cross-site write before the route is even reached.

Three corners of the old chain are kept on purpose, because a client may
still ask for them:

* a GET on a write path ("/api/notes/7/save") is answered 405, not 404 —
  the chain reached the writer and the writer refused the method;
* an id that is not a number is answered 400 "bad doc id" on a GET, and 404
  on a POST: the POST chain only matched numeric ids, so anything else
  never reached a handler and fell through to the generic 404;
* a trailing slash on the note itself ("/api/notes/7/") is the same note:
  the chain read the id out of the path and ignored what came after it.

Two rules the group keeps on top of that, whatever the request carries:

* no answer of the group carries the traceback of the server. An id bigger
  than a row of the library (a number a client writes by accident) is not
  handed to the database — the database cannot even hold it — and a body
  that is not JSON, or a save without a content, is a 400 and not an
  exception (the old chain read both as an empty text and erased the note
  with it);
* every answer of the group is JSON, the errors and the unknown paths
  included: the caller of an API deserves JSON on every path, and the plain
  text of the generic 404 of the server is not an answer an API can read.
"""
from __future__ import annotations

import json

from . import db
from . import provider_errors as _pe
from .routing import router

# The biggest id a row of the library can have: SQLite holds a signed
# 64-bit integer, and an id beyond it is not a note (it is a number a
# client wrote by accident).
_MAX_DOC_ID = 2**63 - 1


def _err(handler, status: int, body: bytes) -> None:
    """Every answer of the group is JSON, the errors included."""
    handler._send(status, body, "application/json")


def _doc_id(handler, raw: str) -> int | None:
    """The id of the note, or the answer the old chain gave.

    Returns None when the id cannot be the id of a note: the answer has
    already been sent, so the caller only has to stop.
    """
    try:
        doc = int(raw)
    except (TypeError, ValueError):
        if handler.command == "POST":
            _err(handler, 404, b'{"error":"not found"}')
        else:
            _err(handler, 400, b'{"error":"bad doc id"}')
        return None
    if doc > _MAX_DOC_ID or doc < -_MAX_DOC_ID:
        # An id that big is not a row of the library. Handing it to the
        # database was an answer of 500 ("integer too large"), so it is
        # refused here, as the note that is not there.
        _err(handler, 404, b'{"error":"not found"}')
        return None
    return doc


def _body(handler) -> tuple[dict | None, bytes | None]:
    """The body of the request, as an object.

    Returns ``(data, None)`` when the body is a JSON object, and
    ``(None, error)`` when it is not: a body that is not JSON at all, or a
    JSON that is not an object (``null``, a list, a string), is a 400 and
    never an exception. The body is read here and not with
    ``handler._read_json()`` because that one cannot tell a broken body
    from an empty one — and a broken body must not look like the save of
    an empty note.
    """
    try:
        length = int(handler.headers.get("Content-Length", "0") or 0)
    except (TypeError, ValueError):
        length = 0
    raw = handler.rfile.read(length) if length > 0 else b""
    if not raw.strip():
        return {}, None
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        return None, b'{"error":"bad json"}'
    if not isinstance(data, dict):
        return None, b'{"error":"body must be a JSON object"}'
    return data, None


def _method_not_allowed(handler) -> None:
    """The 405 of the old writers: only a POST writes."""
    _err(handler, 405, b'{"error":"method not allowed"}')


@router.get("/api/notes/<doc_id>")
@router.get("/api/notes/<doc_id>/")
def note_get(handler, doc_id) -> None:
    """The note itself — what the editor opens."""
    doc = _doc_id(handler, doc_id)
    if doc is None:
        return
    row = db.get_document(doc)
    if not row:
        _err(handler, 404, b'{"error":"not found"}')
        return
    # Don't expose huge content in list views; this endpoint is for the
    # editor so size is OK.
    handler._send(200, json.dumps(row, default=str).encode(), "application/json")


@router.get("/api/notes/")
def notes_without_id(handler) -> None:
    """The group without a note: the old chain answered 400 "bad doc id"."""
    _err(handler, 400, b'{"error":"bad doc id"}')


@router.get("/api/notes/<doc_id>/backlinks")
def note_backlinks(handler, doc_id) -> None:
    """The notes that link TO this one."""
    doc = _doc_id(handler, doc_id)
    if doc is None:
        return
    links = db.get_backlinks(doc)
    handler._send(200, json.dumps({"doc_id": doc, "backlinks": links, "count": len(links)}).encode(),
                  "application/json")


@router.get("/api/notes/<doc_id>/links")
def note_links(handler, doc_id) -> None:
    """The notes this one links TO."""
    doc = _doc_id(handler, doc_id)
    if doc is None:
        return
    links = db.get_outgoing_links(doc)
    handler._send(200, json.dumps({"doc_id": doc, "links": links, "count": len(links)}).encode(),
                  "application/json")


@router.get("/api/notes/<doc_id>/save")
@router.post("/api/notes/<doc_id>/save")
def note_save(handler, doc_id) -> None:
    """Save the edited note. Only a POST writes; a GET is refused."""
    doc = _doc_id(handler, doc_id)
    if doc is None:
        return
    if handler.command != "POST":
        _method_not_allowed(handler)
        return
    data, error = _body(handler)
    if error is not None:
        _err(handler, 400, error)
        return
    if "content" not in data:
        # A save without a content is not a save: the old chain read the
        # missing key as an empty text and erased the note with it.
        _err(handler, 400, b'{"error":"content required"}')
        return
    content = data.get("content")
    if content is None:
        content = ""  # an explicit null is an empty note
    if not isinstance(content, str):
        _err(handler, 400, b'{"error":"content must be a string"}')
        return
    ok = db.update_document_content(doc, content)
    if not ok:
        _err(handler, 404, b'{"error":"doc not found"}')
        return

    try:
        db.add_activity("note_saved", f"Doc {doc} updated via dashboard")
    except Exception:
        pass
    handler._send(200, json.dumps({"ok": True, "doc_id": doc, "chars": len(content)}).encode(),
                  "application/json")


@router.get("/api/notes/<doc_id>/ai-action")
@router.post("/api/notes/<doc_id>/ai-action")
def note_ai_action(handler, doc_id) -> None:
    """Run an AI transformation on the note (summarize, expand, translate...)."""
    doc = _doc_id(handler, doc_id)
    if doc is None:
        return
    if handler.command != "POST":
        _method_not_allowed(handler)
        return
    data, error = _body(handler)
    if error is not None:
        _err(handler, 400, error)
        return
    action = data.get("action") or ""
    target_lang = data.get("lang") or data.get("target_lang") or "en"
    provider = data.get("provider") or None
    from .indexers import note_ai
    try:
        result = note_ai.run_action(doc, action, target_lang=target_lang, provider_name=provider)
    except Exception as e:
        # An AI action that could not run is an answer, not the traceback
        # of the server: the shape is the one of the errors the action
        # itself returns.
        result = {"error": f"AI action failed: {e}", "doc_id": doc, "action": action}
    _pe.send_result(handler, result, 200, json.dumps(result, default=str).encode())


@router.get("/api/backlinks/stats")
def backlinks_stats(handler) -> None:
    """How many links the library holds."""
    handler._send(200, json.dumps(db.count_links()).encode(), "application/json")


@router.post("/api/backlinks/stats")
@router.put("/api/backlinks/stats")
@router.patch("/api/backlinks/stats")
@router.delete("/api/backlinks/stats")
def backlinks_stats_no_write(handler) -> None:
    """The count of the links is read-only: a write on it is a clean 404."""
    _err(handler, 404, b'{"error":"not found"}')


# ── the paths of the group that are not a route of it ─────────────────────
# The catch-all comes last on purpose: every route of the group above is
# registered before it, so it only answers what none of them answered.

@router.get("/api/notes/<rest...>")
@router.post("/api/notes/<rest...>")
def notes_unknown_read(handler, rest) -> None:
    """A path under /api/notes/ that is not one of the group's paths.

    The old chain read the id out of the path and answered the note
    itself ("/api/notes/7/whatever" was the note 7); the group answers a
    404 for a path that is not a route of it, and keeps the answer of the
    chain for an id that is not a number (400 "bad doc id" on a GET, 404 on
    a POST — the POST chain of before only matched numeric ids).
    """
    if _doc_id(handler, rest.split("/")[0]) is None:
        return  # the answer is already sent
    _err(handler, 404, b'{"error":"not found"}')


@router.put("/api/notes/<rest...>")
@router.patch("/api/notes/<rest...>")
@router.delete("/api/notes/<rest...>")
def notes_unknown_write(handler, rest) -> None:
    """A write under /api/notes/ that is not one of the group's paths.

    The group writes on two paths only ("/save" and "/ai-action"); the
    rest of the paths are read-only, so a write on them is a clean 404.
    """
    _err(handler, 404, b'{"error":"not found"}')


@router.get("/api/notes")
@router.post("/api/notes")
@router.put("/api/notes")
@router.patch("/api/notes")
@router.delete("/api/notes")
def notes_root(handler) -> None:
    """The group without its slash: not a route either."""
    _err(handler, 404, b'{"error":"not found"}')
