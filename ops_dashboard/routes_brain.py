"""The brain group, out of the monolith (task #33).

One question: *what do I know about this?* The brain is the second brain of
the app: the notes, the files and the conversations of the person, indexed
and searchable, and the provider (the LLM) that answers over them. This
group is everything the product does with it:

* asking — ``/ask`` (the question and its answer), ``/ask-tools`` (the same
  with the tools of the app at hand) and ``/stream`` (the same answer, but
  as it is written, letter by letter);
* the conversations — ``/conversations``, ``/conversation`` and
  ``/conversation/export`` (the chat as a Markdown file to keep);
* what the brain knows about itself — ``/providers`` (which provider answers
  and whether it has a key), ``/templates`` (the prompts to start from) and
  ``/memory`` (the preferences the person wrote down);
* the standing brief — ``/briefing`` — and the map of the brain — ``/grafo``
  (the radial graph of what it holds);
* the search over the conversations — ``/search``;
* the one local-only write that is left — ``/providers/key`` (BYOK: store
  the key of a provider).

The group moved here with the same answers, the same status codes and the
same security:

* the GETs go through the same gate as before (the machine itself needs
  nothing; anywhere else needs a session) and the origin guard still refuses
  a page of another site to read them;
* the writes keep the session + CSRF gate every write has — with the one
  exception the old chain had: ``/api/brain/providers/key`` is on the list
  of the public POSTs, so it reaches its handler without a session, and the
  handler itself refuses anybody who is not at the machine (403 "local
  only"): a key must never be set from the network;
* the errors of the provider keep their wire format: the 503 of
  ``ProviderUnavailableError`` with its ``Retry-After``, and the friendly
  message with its stable code (``rate_limited``, ``provider_down``, …) for
  the failures the person can act on.

The corners of the old chain are kept on purpose, because a client may
still ask for them:

* a question that is not there is a 400 "question required", and a body
  that is not JSON is a 400 "bad json";
* an id that is not a number (the conversation) is a 400 "bad id" — the old
  chain read the number without a guard, and a bad id was the generic 500
  of the server;
* a stream without a question is a 400 with the plain body "missing
  question" (not the JSON one of the other routes);
* a provider that is not there answers the same 503 of before, and a
  failure that arrives *after* the stream has started is an SSE ``error``
  event, not a broken response.

On top of that (task #137), the group never answers with the 500 of the
server: a body that is not JSON (or that is JSON but not an object), a
field that carries a number where a name belongs, an id that is not a
number and a failure nobody expected (a database that cannot be read) are
a 400 and a 503 "unavailable". The reason stays in the log of the server
and the client never sees a traceback.
"""
from __future__ import annotations

import functools
import json
import logging
import time
from typing import Any
from urllib.parse import parse_qs, urlparse

from . import brain_documents, db, relpaths
from . import provider_errors as _pe
from .routing import router

log = logging.getLogger(__name__)

# The biggest body the group reads: a question and its fields are small.
MAX_BODY = 1024 * 1024
# The biggest number SQLite can hold: an id above it is a bad id, not a row.
_MAX_ID = 2 ** 63 - 1


def _json(obj) -> str:
    """The JSON of the old chain: indented, and never a surprise."""
    return json.dumps(obj, ensure_ascii=False, default=str, indent=2)


def _qs(handler) -> dict:
    """The query string of the request, read the way the old chain read it."""
    return parse_qs(urlparse(handler.path).query)


def _guarded(fn):
    """A failure nobody expected is not a 500 of the server.

    The reason stays in the log of the server (with its traceback) and the
    client gets a clean answer: the brain is asked on every visit of the
    dashboard, and a traceback in one of its answers is a broken page.
    """
    @functools.wraps(fn)
    def wrapper(handler, *args, **kwargs):
        try:
            return fn(handler, *args, **kwargs)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            raise              # the client went away: there is nobody to answer
        except Exception as e:
            log.warning("the brain route %s failed: %s: %s",
                        getattr(handler, "path", "?"), type(e).__name__, e, exc_info=True)
            handler._send(503, _error_body("unavailable"), "application/json")
    return wrapper


def _error_body(message: str) -> bytes:
    """The body of an error of the group: the same shape as before."""
    return json.dumps({"error": message}, separators=(",", ":")).encode()


def _bad_request(handler, message: str) -> None:
    """The 400 of the group: the client sent something the route cannot read.

    The body carries the flag that says it did not work (``ok: false``)
    next to the reason, like the answers of the other groups of the app.
    """
    handler._send(400, json.dumps({"ok": False, "error": message},
                                 separators=(",", ":")).encode(), "application/json")


def _not_found(handler, message: str = "not found") -> None:
    """The 404 of the group: what it asks for is not there."""
    handler._send(404, json.dumps({"ok": False, "error": message},
                                 separators=(",", ":")).encode(), "application/json")


def _refusal(handler, message: str) -> None:
    """The 400 of a refusal of the brain itself (an unknown provider).

    It keeps the wire format it has always had (``{"error": ...}``): the
    clients of the page read that body, and a refusal of the brain is not
    a bad request of the client.
    """
    handler._send(400, _error_body(message), "application/json")


def _body(handler) -> tuple[dict, str]:
    """The body of the request, as a JSON object.

    Returns ``(data, error)``: the fields of the body (empty when it cannot
    be used) and the reason why it cannot be used otherwise. A body that is
    not JSON at all is the old 400 "bad json"; a body that is JSON but not
    an object (a list, a number, a string) is a body the route cannot read
    — the routes read the fields of an object, and a list has no fields.
    """
    try:
        length = int(handler.headers.get("Content-Length", "0") or 0)
    except (TypeError, ValueError):
        return {}, "bad json"
    if length <= 0:
        return {}, ""
    if length > MAX_BODY:
        return {}, "body too large"
    try:
        raw = handler.rfile.read(length).decode("utf-8")
    except Exception:
        return {}, "bad json"
    try:
        data = json.loads(raw)
    except Exception:
        return {}, "bad json"
    if not isinstance(data, dict):
        return {}, "body must be a JSON object"
    return data, ""


def _text(value) -> str:
    """A string the client sent, trimmed (an empty string when it is not one).

    A JSON body can carry a list or a number where a name belongs: that is
    a body the route cannot read, not a crash of the server.
    """
    return value.strip() if isinstance(value, str) else ""


def _id_of(raw) -> int | None:
    """The id of a row, or None when it is not a number no row can ever have.

    A number that does not fit in the database (and a number that is not a
    number at all) is a bad id, not a missing row: the two answers are
    different, and neither of them is a crash of the server.
    """
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        value = raw
    elif isinstance(raw, str):
        raw = raw.strip()
        if not raw.lstrip("-").isdigit():
            return None
        value = int(raw)
    else:
        return None
    if value < -_MAX_ID or value > _MAX_ID:
        return None
    return value


def _provider_status(err) -> int:
    """The status of a failure of a provider.

    The provider is the one that is down, not the server of the app: a 5xx
    of the provider is a 502 here, so the dashboard never reads the answer
    of the brain as a crash of its own server. Only our own bug (the code
    "internal") keeps its 500.
    """
    status = err.status or 502
    if status >= 500 and err.code != "internal":
        return 502
    return status


# ── asking the brain ──────────────────────────────────────────────────────

@router.get("/api/brain/ask")
@router.post("/api/brain/ask")
@_guarded
def brain_ask(handler) -> None:
    """GET/POST /api/brain/ask — the question, and the answer of the brain.

    The body is ``{"question": ..., "provider"?: ..., "conversation_id"?:
    ..., "project_key"?: ...}``. The answer carries the citations (the notes
    the answer was built from), the provider that answered, and the id of
    the conversation the turn was saved in.
    """
    from . import brain
    data, error = _body(handler)
    if error:
        _bad_request(handler, error)
        return
    q = _text(data.get("question"))
    if not q:
        _bad_request(handler, "question required")
        return
    conv_id = data.get("conversation_id")
    if conv_id is not None:
        conv_id = _id_of(conv_id)
        if conv_id is None:
            _bad_request(handler, "bad conversation_id")
            return
    provider = _text(data.get("provider")) or None
    # Optional: scope the question to one business, so the RAG cannot
    # answer it with another business's files (2026-10-23).
    scope = _text(data.get("project_key")) or _text(data.get("project")) or None
    try:
        ans = brain.ask(q, conversation_id=conv_id, provider_name=provider,
                        project_key=scope)
    except _pe.ProviderUnavailableError as e:
        _pe.send(handler, e); return
    except brain.ProviderError as e:
        # User-actionable provider failure — friendly message + stable code (Fix #1)
        handler._send(
            _provider_status(e),
            json.dumps({
                "error": e.message,
                "code": e.code,
                "provider": provider or "auto",
                "recoverable": e.code in ("rate_limited", "provider_down", "unreachable", "provider_overloaded"),
            }, ensure_ascii=False).encode(),
            "application/json; charset=utf-8",
        )
        return
    if not conv_id:
        conv_id = db.save_conversation_turn(
            title=q[:80], user_content=q, assistant_content=ans.answer,
            citations=ans.citations, provider=ans.provider, model=ans.model,
        )
    handler._send(200, _json({
        "conversation_id": conv_id,
        "answer": ans.answer,
        "citations": ans.citations,
        "provider": ans.provider,
        "model": ans.model,
        "project_key": ans.project_key,
        "duration_ms": ans.duration_ms,
        "memory_proposals": ans.memory_proposals,
    }).encode(), "application/json")


@router.get("/api/brain/ask-tools")
@router.post("/api/brain/ask-tools")
@_guarded
def brain_ask_tools(handler) -> None:
    """GET/POST /api/brain/ask-tools — the question, answered with the tools
    of the app at hand (the connectors, the browser).

    The answer carries the log of the tools that were called, so the page
    can show what the brain did to answer.
    """
    from . import brain
    from . import tools as brain_tools
    data, error = _body(handler)
    if error:
        _bad_request(handler, error)
        return
    q = _text(data.get("question"))
    if not q:
        _bad_request(handler, "question required")
        return
    provider_name = _text(data.get("provider")) or None
    try:
        provider = brain.resolve_provider(provider_name)
        if not provider.supports_tools():
            _bad_request(handler, "provider does not support tools")
            return
        project_key = brain._detect_project(q)
        today = time.strftime("%Y-%m-%d")
        # The pinned memories of the owner are always in the prompt (task #299).
        pinned_block, pref_str = brain._memory_prompt_parts()
        system = brain.SYSTEM_PROMPT_BASE.format(today=today, preferences=pref_str) + (
            "\n\nThere are no numbered excerpts here: cite facts from tool results by "
            "source, like [obsidian:filename.md] or [repo:name].")
        if pinned_block:
            system += "\n\n" + pinned_block
        messages = [{"role": "user", "content": q}]
        tool_log = []

        def on_call(name, args, result):
            tool_log.append({"name": name, "args": args, "ok": result.get("ok", False)})
        prov_tools = brain_tools.tools_for_anthropic() if provider.name == "anthropic" else brain_tools.tools_for_openai()
        # The tools are in the API call; the prompt is what tells the
        # model what they are and when a question needs one.
        from .connector_tools import prompt_block as _connector_prompt
        try:
            answer = provider.ask_with_tools(
                system + _connector_prompt(), messages, prov_tools, on_tool_call=on_call)
        except Exception as e:
            perr = brain._translate_provider_error(e, provider.name)
            # The old chain sent this body with _json(..., ensure_ascii=False)
            # and _json takes one argument: the call raised a TypeError, so
            # the answer of a provider that fails was the generic 500 of the
            # server (and the message of that error). The body is the same as
            # before — the friendly message and the stable code of the
            # provider — but it is a 502/503 of the provider, never a 500.
            handler._send(_provider_status(perr), _json({
                "error": perr.message, "code": perr.code,
                "provider": provider.name, "recoverable": perr.code in ("rate_limited", "provider_down", "unreachable", "provider_overloaded"),
            }).encode(), "application/json; charset=utf-8")
            return
        conv_id = db.save_conversation_turn(
            title=q[:80], user_content=q, assistant_content=answer,
            provider=provider.name, model=getattr(provider, "model", None),
        )
        handler._send(200, _json({
            "conversation_id": conv_id,
            "answer": answer,
            "provider": provider.name,
            "model": getattr(provider, "model", None),
            "project_key": project_key,
            "tool_log": tool_log,
        }).encode(), "application/json")
    except _pe.ProviderUnavailableError as e:
        _pe.send(handler, e)


@router.get("/api/brain/stream")
def brain_stream(handler) -> None:
    """GET /api/brain/stream — the answer of the brain, as it is written.

    Server-Sent Events: a ``meta`` event with the citations, then the
    ``delta`` events of the answer, then ``done``. A provider that fails
    *after* the stream has started answers an ``error`` event, not a
    broken response.
    """
    try:
        qs = _qs(handler)
        q = (qs.get("question") or [""])[0].strip()
        if not q:
            handler._send(400, b"missing question")
            return
        provider = (qs.get("provider") or [None])[0]
        from . import brain
        # Build context (retrieval) BEFORE sending headers
        project_key = brain._detect_project(q)
        docs = brain._retrieve(q, k=8, project_key=project_key)
        from .web_ask import guard_web_docs  # browser PR 7: web clips are untrusted
        docs, web_rules = guard_web_docs(docs)
        context, citations = brain._format_context(docs)
        # The memories of the owner: the pinned ones are always in the prompt
        # (task #299).
        pinned_block, pref_str = brain._memory_prompt_parts()
        system = brain.SYSTEM_PROMPT_BASE.format(today=time.strftime("%Y-%m-%d"), preferences=pref_str)
        if pinned_block:
            system += "\n\n" + pinned_block
        system, lessons_used = brain.apply_lessons(system, q, project_key)  # L4
        system += "\n\nRelevant context (cite with [N]):\n" + (context or "(no matches)") + web_rules
        messages = [{"role": "user", "content": q}]
        provider_obj = brain.resolve_provider(provider)
    except _pe.ProviderUnavailableError as e:
        _pe.send(handler, e); return
    except Exception as _e:
        # The stream has not started yet: the client still gets a clean
        # answer (the reason stays in the log of the server).
        log.warning("the brain stream %s failed: %s: %s",
                    getattr(handler, "path", "?"), type(_e).__name__, _e, exc_info=True)
        try:
            handler._send(503, _error_body("unavailable"), "application/json")
        except Exception:
            pass
        return
    # Send SSE headers
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.send_header("Cache-Control", "no-cache")
    handler.send_header("X-Accel-Buffering", "no")
    handler.end_headers()
    import json as _json
    meta: dict[str, Any] = {
        "type": "meta",
        "citations": citations,
        "provider": provider_obj.name,
        "model": getattr(provider_obj, "model", None),
        "project_key": project_key,
        "lessons_used": lessons_used,
    }
    try:
        handler.wfile.write(b"data: " + _json.dumps(meta).encode() + b"\n\n")
        handler.wfile.flush()
    except Exception:
        return
    # Stream the LLM (Fix #1: if provider fails AFTER meta is sent, we still
    # emit a structured error event so the client shows a useful message)
    try:
        full = []
        _stream_iter = provider_obj.stream(system, messages)
    except Exception as _stream_setup_err:
        from . import brain as _brain_err
        _perr = _brain_err._translate_provider_error(_stream_setup_err, provider_obj.name)
        try:
            handler.wfile.write(b"data: " + _json.dumps({
                "type": "error",
                "code": _perr.code,
                "error": _perr.message,
                "recoverable": _perr.code in ("rate_limited", "provider_down", "unreachable", "provider_overloaded"),
            }, ensure_ascii=False).encode() + b"\n\n")
            handler.wfile.flush()
        except Exception:
            pass
        return
    try:
        for chunk in _stream_iter:
            full.append(chunk)
            evt = {"type": "delta", "content": chunk}
            handler.wfile.write(b"data: " + _json.dumps(evt, ensure_ascii=False).encode() + b"\n\n")
            handler.wfile.flush()
        handler.wfile.write(b"data: " + _json.dumps({"type": "done"}).encode() + b"\n\n")
        handler.wfile.flush()
        brain.mark_lessons_used(lessons_used, "".join(full))  # L4
        # Persist (best-effort, atomic via save_conversation_turn — audit 2026-06-23)
        try:
            db.save_conversation_turn(
                title=q[:80], user_content=q,
                assistant_content="".join(full),
                citations=citations, provider=meta["provider"], model=meta["model"],
            )
        except Exception:
            pass  # best-effort; the SSE response was already sent
    except (BrokenPipeError, ConnectionResetError):
        pass
    except Exception as e:
        try:
            handler.wfile.write(b"data: " + _json.dumps({"type": "error", "message": str(e)}).encode() + b"\n\n")
        except Exception:
            pass


# ── the conversations ─────────────────────────────────────────────────────

@router.get("/api/brain/conversations")
@_guarded
def brain_conversations(handler) -> None:
    """GET /api/brain/conversations — the conversations, the newest first.

    ``limit`` says how many, and ``member_id`` asks for the ones of one
    agent only.
    """
    qs = _qs(handler)
    limit = _id_of((qs.get("limit") or ["50"])[0])
    if limit is None:
        # A limit that is not a number at all is the default one: the
        # clients of the page have always sent what they wanted, and a
        # limit they cannot read is not an error of theirs.
        limit = 50
    elif limit < 0:
        # A negative limit is a number, and a wrong one: it is a 400 of
        # the route, never a page that answers with every conversation.
        _bad_request(handler, "limit must be a positive number")
        return
    member_id = (qs.get("member_id") or [None])[0]
    agent_key = f"m:{member_id}" if member_id else None
    rows = db.list_conversations(limit=limit, agent_key=agent_key)
    handler._send(200, _json(rows).encode(), "application/json")


@router.get("/api/brain/conversation")
@_guarded
def brain_conversation(handler) -> None:
    """GET /api/brain/conversation?id= — one conversation and its turns."""
    conv_id = _id_of((_qs(handler).get("id") or [None])[0])
    if conv_id is None:
        _bad_request(handler, "bad id")
        return
    data = db.get_conversation(conv_id)
    if not data:
        _not_found(handler)
        return
    handler._send(200, _json(data).encode(), "application/json")


@router.get("/api/brain/conversation/export")
@_guarded
def brain_conversation_export(handler) -> None:
    """GET /api/brain/conversation/export?id= — the chat as a Markdown file.

    An attachment, so the page can save it with ``<a download>``: the
    desktop window has no tab to open it in (window.open did nothing).
    """
    conv_id = _id_of((_qs(handler).get("id") or [None])[0])
    if conv_id is None:
        _bad_request(handler, "bad id")
        return
    md = db.export_conversation_markdown(conv_id)
    if not md:
        _not_found(handler)
        return
    handler._send(200, md.encode("utf-8"), "text/markdown; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="conversation-{conv_id}.md"',
    })


# ── what the brain knows about itself ─────────────────────────────────────

@router.get("/api/brain/briefing")
@_guarded
def brain_briefing(handler) -> None:
    """GET /api/brain/briefing — the standing brief of the day."""
    from . import brain
    handler._send(200, _json({"text": brain.briefing()}).encode(), "application/json")


@router.get("/api/brain/providers")
@_guarded
def brain_providers(handler) -> None:
    """GET /api/brain/providers — which provider answers, and whether it has
    a key. Never the key itself."""
    from . import brain
    handler._send(200, _json(brain.list_providers_status()).encode(), "application/json")


@router.get("/api/brain/templates")
@_guarded
def brain_templates(handler) -> None:
    """GET /api/brain/templates — the prompts to start a question from."""
    from . import templates
    handler._send(200, _json(templates.list_templates()).encode(), "application/json")


@router.get("/api/brain/memory")
@_guarded
def brain_memory(handler) -> None:
    """GET /api/brain/memory — the preferences the person wrote down."""
    handler._send(200, _json(db.memory_list()).encode(), "application/json")


@router.post("/api/brain/memory")
@_guarded
def brain_memory_set(handler) -> None:
    """POST /api/brain/memory — set one of the preferences.

    The body is ``{"key": ..., "value": ...}``.
    """
    data, error = _body(handler)
    if error:
        _bad_request(handler, error)
        return
    key = _text(data.get("key"))
    value = _text(data.get("value"))
    if not key or not value:
        _bad_request(handler, "key and value required")
        return
    db.memory_set(key, value)
    handler._send(200, b'{"ok":true}', "application/json")


# ── the saved memories (task #299) ─────────────────────────────────────────
#
# The manager of /brain: the memories the owner saved, with their category
# and their pinned flag. The two routes above stay exactly as they were —
# the old chain keeps its answers — and these four are the new ones.
#
# They are local-only, like every other write that touches the owner's own
# data: the memories of a person never travel through a tunnel.
#
#   GET    /api/brain/memories            ?q= &category= &pinned=1
#   POST   /api/brain/memories            {"key","value","category","pinned"}
#   POST   /api/brain/memories/from-message  {"text","key"?,"category"?,"pinned"?}
#   PATCH  /api/brain/memories/<key>      {"value"?,"category"?,"pinned"?}
#   DELETE /api/brain/memories/<key>
#
# A body that is not JSON, a body that is not an object, a field of the
# wrong type, an empty key, a value that is too long: every one of them is
# a 400 with a reason, and never a 500 of the server.

def _local_only(handler) -> bool:
    """True when the caller is on this machine.

    A caller that is not is refused with a 403 "local_only". A handler that
    is not the one of the server (the offline evals call the routes in this
    very process) is local by definition: it reads the disk of this
    machine, like the owner does.
    """
    probe = getattr(handler, "_is_local", None)
    if probe is None:
        return True
    try:
        if probe():
            return True
    except Exception:
        return False
    handler._send(403, json.dumps({"ok": False, "error": "local_only"},
                                 separators=(",", ":")).encode(), "application/json")
    return False


def _memory_key(raw: str) -> str:
    """The key of a memory, as it comes in the path of the request.

    The key travels URL-encoded (``a%20b``), so it is decoded here: the
    owner writes ``a b`` and the manager stores ``a b``.
    """
    from urllib.parse import unquote
    try:
        return unquote(raw or "")
    except Exception:
        return str(raw or "")


def _pinned_from_query(raw: str) -> bool:
    """The ``pinned`` parameter of the query: a yes or a no.

    Anything else is a bad request, not a silent "no".
    """
    text = str(raw or "").strip().lower()
    if text in ("", "0", "false", "no"):
        return False
    if text in ("1", "true", "yes"):
        return True
    raise ValueError("pinned must be 1 or 0")


@router.get("/api/brain/memories")
@_guarded
def brain_memories_list(handler) -> None:
    """GET /api/brain/memories — the saved memories and a summary of them.

    ``?q=`` filters on the key and on the value, ``?category=`` keeps one
    category and ``?pinned=1`` keeps only the pinned ones.
    """
    if not _local_only(handler):
        return
    from . import brain_memories
    qs = _qs(handler)
    q = _text((qs.get("q") or [""])[0])
    category = _text((qs.get("category") or [""])[0])
    pinned_raw = (qs.get("pinned") or [""])[0]
    try:
        pinned_only = _pinned_from_query(pinned_raw)
    except ValueError as e:
        _bad_request(handler, str(e))
        return
    try:
        answer = brain_memories.list_memories(q=q, category=category,
                                              pinned_only=pinned_only)
    except brain_memories.MemoryValidationError as e:
        _bad_request(handler, str(e))
        return
    handler._send(200, _json({"ok": True, **answer}).encode(), "application/json")


@router.post("/api/brain/memories")
@_guarded
def brain_memories_create(handler) -> None:
    """POST /api/brain/memories — save a memory.

    The body is ``{"key": ..., "value": ..., "category"?: ...,
    "pinned"?: ...}``. The answer is the memory itself (201).
    """
    if not _local_only(handler):
        return
    data, error = _body(handler)
    if error:
        _bad_request(handler, error)
        return
    from . import brain_memories
    key = data.get("key")
    value = data.get("value")
    if not isinstance(key, str) or not isinstance(value, str):
        _bad_request(handler, "key and value must be strings")
        return
    try:
        memory = brain_memories.upsert_memory(
            key, value,
            category=data.get("category") or brain_memories.DEFAULT_CATEGORY,
            pinned=data.get("pinned"),
        )
    except brain_memories.MemoryValidationError as e:
        _bad_request(handler, str(e))
        return
    handler._send(201, _json({"ok": True, "memory": memory}).encode(),
                  "application/json")


@router.post("/api/brain/memories/from-message")
@_guarded
def brain_memories_from_message(handler) -> None:
    """POST /api/brain/memories/from-message — remember a message of the chat.

    The body is ``{"text": ..., "key"?: ..., "category"?: ...,
    "pinned"?: ...}``. The key is optional: without one the server reads a
    readable name out of the text itself (the name of the first fact of the
    text, or of its first clause, plus a short hash of it), so the same
    message always lands on the same memory and two different messages
    never land on the same one.

    A text that is not a text, an empty text, a category that does not
    exist and a pinned flag that is not a yes or a no are 400s of the
    route; a caller that is not on this machine is a 403. Never a 500.
    """
    if not _local_only(handler):
        return
    data, error = _body(handler)
    if error:
        _bad_request(handler, error)
        return
    from . import brain_memories
    text = data.get("text")
    if not isinstance(text, str):
        _bad_request(handler, "text must be a string")
        return
    if not text.strip():
        _bad_request(handler, "text is required")
        return
    key = data.get("key")
    if key is not None and not isinstance(key, str):
        _bad_request(handler, "key must be a string")
        return
    category = data.get("category")
    if category is None:
        category = brain_memories.DEFAULT_CATEGORY
    if not isinstance(category, str) or \
            category.strip().lower() not in brain_memories.CATEGORIES:
        _bad_request(handler, "category must be one of "
                    + ", ".join(brain_memories.CATEGORIES))
        return
    pinned = data.get("pinned")
    if pinned is None:
        pinned = False
    if not isinstance(pinned, bool):
        _bad_request(handler, "pinned must be true or false")
        return
    value = text.strip()[:brain_memories.MAX_VALUE]
    if not key or not key.strip():
        key = brain_memories.derive_key(text)
    try:
        memory = brain_memories.upsert_memory(
            key.strip(), value,
            category=category.strip().lower(),
            pinned=pinned,
        )
    except brain_memories.MemoryValidationError as e:
        _bad_request(handler, str(e))
        return
    handler._send(201, _json({"ok": True, "memory": memory}).encode(),
                  "application/json")


@router.patch("/api/brain/memories/<key>")
@_guarded
def brain_memories_update(handler, key: str) -> None:
    """PATCH /api/brain/memories/<key> — change one memory.

    Only the fields of the body are changed: the value, the category and
    the pinned flag. A memory that is not there is a 404.
    """
    if not _local_only(handler):
        return
    data, error = _body(handler)
    if error:
        _bad_request(handler, error)
        return
    from . import brain_memories
    try:
        memory = brain_memories.update_memory(
            _memory_key(key),
            value=data.get("value"),
            category=data.get("category"),
            pinned=data.get("pinned"),
        )
    except brain_memories.MemoryValidationError as e:
        _bad_request(handler, str(e))
        return
    except brain_memories.MemoryNotFound:
        _not_found(handler, "memory not found")
        return
    handler._send(200, _json({"ok": True, "memory": memory}).encode(),
                  "application/json")


@router.delete("/api/brain/memories/<key>")
@_guarded
def brain_memories_delete(handler, key: str) -> None:
    """DELETE /api/brain/memories/<key> — forget a memory.

    A memory that is not there is a 404.
    """
    if not _local_only(handler):
        return
    from . import brain_memories
    try:
        forgotten = brain_memories.forget_memory(_memory_key(key))
    except brain_memories.MemoryValidationError as e:
        _bad_request(handler, str(e))
        return
    if not forgotten:
        _not_found(handler, "memory not found")
        return
    handler._send(200, _json({"ok": True, "key": _memory_key(key)}).encode(),
                  "application/json")


# ── the map of the brain, and the search over the conversations ───────────

@router.get("/api/brain/grafo")
@_guarded
def brain_grafo(handler) -> None:
    """GET /api/brain/grafo — the radial graph of what the brain holds."""
    handler._send(200, _json(_brain_grafo()).encode(), "application/json")


@router.get("/api/brain/search")
@_guarded
def brain_search(handler) -> None:
    """GET /api/brain/search?q= — the conversations that mention the words.

    The filter is a plain "contains", over the content and the title of
    the conversations; at most fifty rows are answered.
    """
    qs = _qs(handler)
    q = _text((qs.get("q") or [""])[0])
    # The same read with and without a question, as the old chain did.
    rows = db.list_brain_conversations_text(limit=500)
    # simple filter
    if q:
        ql = q.lower()
        rows = [r for r in rows if ql in (r.get("content") or "").lower() or ql in (r.get("title") or "").lower()]
    handler._send(200, _json({"rows": rows[:50]}).encode(), "application/json")


# ── the key of a provider (BYOK) ──────────────────────────────────────────

@router.post("/api/brain/providers/key")
@_guarded
def brain_provider_set_key(handler) -> None:
    """POST /api/brain/providers/key — BYOK: store a provider API key. LOCAL ONLY.

    Body: {provider, api_key?, model?, base_url?, make_default?}.
    """
    if not handler._is_local():
        handler._send(403, b'{"error":"local only"}', "application/json"); return
    data, error = _body(handler)
    if error:
        _bad_request(handler, error)
        return
    provider = _text(data.get("provider"))
    if not provider:
        _bad_request(handler, "provider required")
        return
    from . import brain
    try:
        status = brain.set_provider_key(
            provider,
            api_key=_optional_text(data.get("api_key")),
            model=_optional_text(data.get("model")),
            base_url=_optional_text(data.get("base_url")),
            make_default=bool(data.get("make_default")),
        )
        handler._send(200, _json({"ok": True, "providers": status}).encode(), "application/json")
    except ValueError as e:
        _refusal(handler, str(e))


def _optional_text(value) -> str | None:
    """A field of the body that may be there or not — but that is a string
    when it is there (None when it is not a string at all: a key that is a
    number is not a key, and the route does not guess)."""
    return value if isinstance(value, str) else None


# ── the documents of the brain ─────────────────────────────────────────────

def _limit_of(qs: dict) -> tuple[int | None, str]:
    """The number of documents the caller asks for, checked.

    A limit that is not there is not a mistake: the default one is used.
    A limit that is there and is not a number, or that is zero or negative,
    is a mistake of the caller, and the route says so with a clean 400.
    """
    raw = (qs.get("limit") or [""])[0]
    if str(raw).strip() == "":
        return brain_documents.DEFAULT_LIMIT, ""
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return None, "limit must be a number"
    if value <= 0:
        return None, "limit must be greater than zero"
    return min(value, brain_documents.MAX_LIMIT), ""


@router.get("/api/brain/documents")
@_guarded
def brain_documents_route(handler) -> None:
    """GET /api/brain/documents — the documents of the brain, by source.

    The explorer of ``/brain``: every note of the vault and every page the
    connectors have synced, in one list, with the word of the person as a
    filter (``?q=``), the source as another one (``?source=``) and the
    number of documents as a third (``?limit=``, from 1 to 50, twenty by
    default).

    The answer is always the same shape::

        {"ok": true, "query": "…", "source": "…", "total": 12,
         "sources": [{"source": "obsidian", "count": 7}, …],
         "documents": [{"id": 1, "title": "…", "source": "…", "url": "…",
                        "snippet": "…", "updated_at": 1730000000}, …]}

    * a ``limit`` that is not a number, or that is zero or negative, is a
      clean 400 — never a 500 of the server;
    * a store that cannot be read is a clean 503 ("unavailable"), never a
      500 with a traceback in the screen of the person;
    * no credential ever leaves: the metadata of a document (which may hold
      what the connector knows about the item) is never in the answer.
    """
    if not handler._is_local():
        handler._send(403, json.dumps({"ok": False, "error": "local_only"},
                                      separators=(",", ":")).encode(), "application/json")
        return
    qs = _qs(handler)
    limit, error = _limit_of(qs)
    if error or limit is None:
        _bad_request(handler, error or "limit must be a number")
        return
    query = str((qs.get("q") or [""])[0] or "").strip()[:brain_documents.MAX_QUERY]
    source = str((qs.get("source") or [""])[0] or "").strip()[:brain_documents.MAX_SOURCE]
    answer = brain_documents.search(query=query, source=source, limit=limit)
    handler._send(200, json.dumps(dict(ok=True, **answer), ensure_ascii=False,
                                  default=str).encode(), "application/json")


@router.get("/api/brain/documents/<doc_id>")
@_guarded
def brain_document_route(handler, doc_id) -> None:
    """GET /api/brain/documents/<doc_id> — one document, with its text.

    The other half of the explorer of ``/brain``: the list tells the person
    what the index holds, this door gives him the note itself. It is what
    the ``@`` mentions of the chat (task #303) read, so a person can put a
    note of the vault (or a page of a connector) into a request.

    The answer is always the same shape::

        {"ok": true, "document": {"id": 12, "title": "Pricing",
                                   "source": "obsidian", "path": "…",
                                   "content": "…", "truncated": false}}

    * an id that is not a number is a clean 400 — never a 500 of the server;
    * an id that no row can hold (too big for SQLite) or a document that is
      not there is a clean 404;
    * the text is cut to a size a prompt can carry, and it is redacted
      before it travels: the vault holds pasted keys more often than not;
    * the door is for this Mac only: the notes of the owner are private
      data (403 "local_only" for anybody else).
    """
    if not handler._is_local():
        handler._send(403, json.dumps({"ok": False, "error": "local_only"},
                                      separators=(",", ":")).encode(), "application/json")
        return
    try:
        wanted = int(str(doc_id).strip())
    except (TypeError, ValueError):
        _bad_request(handler, "doc_id must be an integer")
        return
    if wanted < 0 or wanted > _MAX_ID:
        _not_found(handler, "no such document")
        return
    document = brain_documents.get_document(wanted)
    if not document:
        _not_found(handler, "no such document")
        return
    handler._send(200, json.dumps({"ok": True, "document": document},
                                  ensure_ascii=False, default=str).encode(), "application/json")


# ── the graph of the brain ────────────────────────────────────────────────

def _brain_grafo() -> dict:
    """Return a radial graph of the brain's contents.

    Returns:
      {
        center: {id, label, type},
        sections: [
          {id, label, type, color, count, items: [{id, label, type, sub, count}]}
        ],
        edges: [{from, to}],   # from = section id or center; to = item id
      }
    """
    from . import projects as proj_registry
    from .indexers import live_urls

    nodes: list[dict] = []
    edges: list[dict] = []
    seen: set[str] = set()

    def add(node_id: str, label: str, type_: str, sub: str = "", count: int = 0) -> None:
        if node_id in seen: return
        seen.add(node_id)
        nodes.append({"id": node_id, "label": label, "type": type_, "sub": sub, "count": count})

    # Center node
    add("center", "Brain", "center")

    # Section 1: Projects
    for p in proj_registry.PROJECTS:
        add(f"proj:{p.key}", p.name, "project", "Projects", len(getattr(p, "aliases", []) or []))
        edges.append({"from": "center", "to": f"proj:{p.key}"})

    # Section 2: Recent documents (top 20 by mtime)
    with db.db() as conn:
        docs = conn.execute(
            "SELECT id, source, path, title, mtime FROM documents ORDER BY mtime DESC LIMIT 20"
        ).fetchall()
    for d in docs:
        title = (d["title"] or relpaths.name(d["path"] or "") or "(untitled)")[:50]
        doc_id = f"doc:{d['id']}"
        add(doc_id, title, d["source"] or "doc", "Recent", 0)
        edges.append({"from": "center", "to": doc_id})

    # Section 3: Open tasks
    tasks = db.list_tasks(status="running", limit=10) + db.list_tasks(status="queued", limit=10)
    # also include done tasks from last 7 days
    with db.db() as conn:
        from time import time as _now
        done_recent = conn.execute(
            "SELECT * FROM tasks WHERE status = 'done' AND updated_at > ? ORDER BY updated_at DESC LIMIT 10",
            (_now() - 7 * 86400,),
        ).fetchall()
    for t in list(tasks) + [dict(r) for r in done_recent]:
        t_id = f"task:{t['id']}"
        add(t_id, (t["title"] or "")[:50], "task", "Tasks", 0)
        edges.append({"from": "center", "to": t_id})

    # Section 4: URLs (live)
    try:
        url_snap = live_urls.latest()
    except Exception:
        url_snap = []
    for u in url_snap:
        ok = u.get("ok", False)
        u_id = f"url:{u.get('name') or '(unnamed)'}"
        add(u_id, u.get("name") or "(unnamed)", "url_" + ("ok" if ok else "down"), "URLs", 0)
        edges.append({"from": "center", "to": u_id})

    # Section 5: Open user todos
    with db.db() as conn:
        todos = conn.execute(
            "SELECT id, content, project_key FROM user_todos WHERE status = 'open' ORDER BY priority DESC, created_at DESC LIMIT 10"
        ).fetchall()
    for t in todos:
        t_id = f"todo:{t['id']}"
        add(t_id, (t["content"] or "")[:50], "todo", "To do", 0)
        edges.append({"from": "center", "to": t_id})

    # Section 6: People (top active team members)
    with db.db() as conn:
        people = conn.execute(
            "SELECT id, name, type, role, level FROM team_members WHERE status = 'active' ORDER BY level LIMIT 12"
        ).fetchall()
    for p in people:
        p_id = f"person:{p['id']}"
        add(p_id, p["name"] or "(unnamed)", p["type"] or "person", "People", 0)
        edges.append({"from": "center", "to": p_id})

    # Cross-links: project -> recent docs that mention it
    for d in docs:
        doc_id = f"doc:{d['id']}"
        dpath = (d["path"] or "").lower()
        for p in proj_registry.PROJECTS:
            if p.key.lower() in dpath:
                edges.append({"from": f"proj:{p.key}", "to": doc_id})

    # Cross-links: project -> its tasks
    for t in list(tasks):
        if t.get("project_key"):
            edges.append({"from": f"proj:{t['project_key']}", "to": f"task:{t['id']}"})

    # Cross-links: project -> its URLs (by name match)
    for u in url_snap:
        for p in proj_registry.PROJECTS:
            if any(a.lower() in (u.get("name") or "").lower() for a in getattr(p, "aliases", []) or [p.key.lower()]):
                edges.append({"from": f"proj:{p.key}", "to": f"url:{u.get('name') or '(unnamed)'}"})

    return {"center": {"id": "center", "label": "Brain", "type": "center"}, "nodes": nodes, "edges": edges}
