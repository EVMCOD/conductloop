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
* a number that is not a number ("?n=abc") is answered 400 "bad n": the
  old chain read the number without a guard, so the answer was the generic
  500 of the server — here the bad number is refused with a body of our
  own, and a page of the dashboard cannot be taken down by a typo in a
  query string;
* an engine that is not in this build answers an empty list, not an
  error: the search degrades to the keyword search of /api/find.

Two rules the group keeps on top of that, whatever the request carries:

* no answer of the group carries the traceback of the server. A failure of
  the engine is the empty list of notes and a line in the log — never a
  500, and never the text of the exception (which can carry a path, a
  query or a secret of the machine);
* every answer of the group is JSON, the errors and the unknown paths
  included: the plain text of the generic 404 of the server is not an
  answer a client of an API can read. The group reads only, so a write on
  its paths is a clean 404, and a path of the group that is not a route of
  it (a path that tries to walk out of it) is the same 404.
"""
from __future__ import annotations

import json
import logging
from urllib.parse import parse_qs, urlparse

from .routing import router

log = logging.getLogger(__name__)

# The answer of a path that is not a route of the group: the same JSON the
# server answers on a path it does not know, so a client of the API reads
# it like any other answer.
_NOT_FOUND = b'{"error":"not found"}'


def _err(handler, status: int, body: bytes) -> None:
    """Every answer of the group is JSON, the errors included."""
    handler._send(status, body, "application/json")


def _json(obj) -> str:
    # The same serialization server.py used for this answer (indent 2,
    # ensure_ascii=False): the reader gets the same bytes as before.
    return json.dumps(obj, ensure_ascii=False, default=str, indent=2)


def _qs(handler) -> dict:
    """The query string of the request, read the way server.py read it."""
    return parse_qs(urlparse(handler.path).query)


def _limit(raw) -> int | None:
    """The number of notes to answer with, or None when it is not one.

    The number is a whole number of notes: a number that is not a number
    (and a negative one) is a bad request, and the client is told so
    instead of the server falling over on it. Zero is a number of notes:
    it answers the empty list, as it always did.
    """
    try:
        n = int(raw)
    except (TypeError, ValueError):
        return None
    return n if n >= 0 else None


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
        _err(handler, 400, b'{"error":"missing q"}')
        return
    limit = _limit((qs.get("n") or ["15"])[0])
    if limit is None:
        _err(handler, 400, b'{"error":"bad n"}')
        return
    try:
        rows = embeddings.search(q, limit=limit)
    except Exception as e:
        # An engine that does not answer is not a crash of the server: the
        # search degrades to the keyword search of /api/find (as it does in
        # a build without the engine), and the log keeps the reason.
        log.warning("the semantic search failed: %s", e)
        rows = []
    handler._send(200, _json(rows).encode(), "application/json")


# ── the group does not write ──────────────────────────────────────────────
# The search reads the vectors the indexer wrote: it never writes one.

@router.post("/api/search/semantic")
@router.put("/api/search/semantic")
@router.patch("/api/search/semantic")
@router.delete("/api/search/semantic")
def search_no_write(handler) -> None:
    """The search is read-only: a write on it is a clean 404."""
    _err(handler, 404, _NOT_FOUND)


# ── the paths of the group that are not a route of it ─────────────────────
# The catch-all comes last on purpose: every route of the group above is
# registered before it, so it only answers what none of them answered.

@router.get("/api/search/<rest...>")
@router.post("/api/search/<rest...>")
@router.put("/api/search/<rest...>")
@router.patch("/api/search/<rest...>")
@router.delete("/api/search/<rest...>")
def search_unknown(handler, rest) -> None:
    """A path under /api/search/ that is not a route of the group.

    There is no second route to ask for under the search: a path that tries
    to walk out of the group (a "..", a file name) is the same clean 404,
    in JSON like every other answer of the group.
    """
    _err(handler, 404, _NOT_FOUND)
