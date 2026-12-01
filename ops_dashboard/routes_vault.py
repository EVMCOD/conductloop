"""The vault: the search over the notes, out of the monolith (task #29).

One question: *what did I write about this?* The vault is the library the
app indexes — the notes of the person, the files of the projects, the clips
of the web — and the search is how you ask it. This route answers with the
notes that are *close* to the question, not with the ones that merely
contain its words: the vector of the question is compared with the vector
of every note (the semantic search).

The group moved here with the same answers, the same status codes and the
same security: this is a GET, so it goes through the same gate as before
(the machine itself needs nothing; anywhere else needs a session, and a
page from another origin may not read it either). Nothing here writes: the
search only reads the vectors the indexer wrote.

The corners of the old chain are kept on purpose, because a client may
still ask for them:

* a question that is not there ("?q=") is answered 400 "missing q";
* a number that is not a number ("?n=abc") is answered 500, as before:
  the old chain read the number without a guard, and the answer was the
  generic 500 of the server, not a body of our own;
* an engine that is not in this build answers an empty list, not an
  error: the search degrades to the keyword search of /api/find.
"""
from __future__ import annotations

import json
from urllib.parse import parse_qs, urlparse

from .routing import router


def _json(obj) -> str:
    # The same serialization server.py used for this answer (indent 2,
    # ensure_ascii=False): the reader gets the same bytes as before.
    return json.dumps(obj, ensure_ascii=False, default=str, indent=2)


def _qs(handler) -> dict:
    """The query string of the request, read the way server.py read it."""
    return parse_qs(urlparse(handler.path).query)


@router.get("/api/search/semantic")
def search_semantic(handler) -> None:
    """The notes of the vault that are closest to the question.

    ``q`` is the question; ``n`` is how many notes to answer with (15 by
    default).
    """
    from . import embeddings

    qs = _qs(handler)
    q = (qs.get("q") or [""])[0]
    if not q:
        handler._send(400, b'{"error":"missing q"}', "application/json")
        return
    # Read without a guard, exactly as the old chain did: a number that is
    # not a number is the generic 500 of the server, not a body of our own.
    limit = int((qs.get("n") or ["15"])[0])
    try:
        rows = embeddings.search(q, limit=limit)
    except Exception as e:
        handler._send(500, json.dumps({"error": str(e)}).encode(), "application/json")
        return
    handler._send(200, _json(rows).encode(), "application/json")
