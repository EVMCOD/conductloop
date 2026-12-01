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
"""
from __future__ import annotations

import json

from . import db
from . import provider_errors as _pe
from .routing import router


def _doc_id(handler, raw: str) -> int | None:
    """The id of the note, or the answer the old chain gave.

    Returns None when the id is not a number: the answer has already been
    sent, so the caller only has to stop.
    """
    try:
        return int(raw)
    except (TypeError, ValueError):
        if handler.command == "POST":
            handler._send(404, b"not found")
        else:
            handler._send(400, b'{"error":"bad doc id"}', "application/json")
        return None


def _method_not_allowed(handler) -> None:
    """The 405 of the old writers: only a POST writes."""
    handler._send(405, b'{"error":"method not allowed"}', "application/json")


@router.get("/api/notes/<doc_id>")
@router.get("/api/notes/<doc_id>/")
def note_get(handler, doc_id) -> None:
    """The note itself — what the editor opens."""
    doc = _doc_id(handler, doc_id)
    if doc is None:
        return
    row = db.get_document(doc)
    if not row:
        handler._send(404, b'{"error":"not found"}', "application/json")
        return
    # Don't expose huge content in list views; this endpoint is for the
    # editor so size is OK.
    handler._send(200, json.dumps(row, default=str).encode(), "application/json")


@router.get("/api/notes/")
def notes_without_id(handler) -> None:
    """The group without a note: the old chain answered 400 "bad doc id"."""
    handler._send(400, b'{"error":"bad doc id"}', "application/json")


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
    try:
        data = handler._read_json()
    except Exception:
        data = {}
    content = data.get("content") or ""
    if not isinstance(content, str):
        handler._send(400, b'{"error":"content must be a string"}', "application/json")
        return
    ok = db.update_document_content(doc, content)
    if not ok:
        handler._send(404, b'{"error":"doc not found"}', "application/json")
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
    try:
        data = handler._read_json()
    except Exception:
        data = {}
    action = data.get("action") or ""
    target_lang = data.get("lang") or data.get("target_lang") or "en"
    provider = data.get("provider") or None
    from .indexers import note_ai
    result = note_ai.run_action(doc, action, target_lang=target_lang, provider_name=provider)
    _pe.send_result(handler, result, 200, json.dumps(result, default=str).encode())


@router.get("/api/backlinks/stats")
def backlinks_stats(handler) -> None:
    """How many links the library holds."""
    handler._send(200, json.dumps(db.count_links()).encode(), "application/json")
