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
* an id that is not a number (the conversation) is the generic 500 of the
  server — the old chain read the number without a guard;
* a stream without a question is a 400 with the plain body "missing
  question" (not the JSON one of the other routes);
* a provider that is not there answers the same 503 of before, and a
  failure that arrives *after* the stream has started is an SSE ``error``
  event, not a broken response.
"""
from __future__ import annotations

import json
import time
from typing import Any
from urllib.parse import parse_qs, urlparse

from . import db
from . import provider_errors as _pe
from .routing import router


def _json(obj) -> str:
    """The JSON of the old chain: indented, and never a surprise."""
    return json.dumps(obj, ensure_ascii=False, default=str, indent=2)


def _qs(handler) -> dict:
    """The query string of the request, read the way the old chain read it."""
    return parse_qs(urlparse(handler.path).query)


# ── asking the brain ──────────────────────────────────────────────────────

@router.get("/api/brain/ask")
@router.post("/api/brain/ask")
def brain_ask(handler) -> None:
    """GET/POST /api/brain/ask — the question, and the answer of the brain.

    The body is ``{"question": ..., "provider"?: ..., "conversation_id"?:
    ..., "project_key"?: ...}``. The answer carries the citations (the notes
    the answer was built from), the provider that answered, and the id of
    the conversation the turn was saved in.
    """
    from . import brain
    length = int(handler.headers.get("Content-Length", "0"))
    body = handler.rfile.read(length).decode("utf-8") if length else "{}"
    try:
        data = json.loads(body)
    except Exception:
        handler._send(400, b'{"error":"bad json"}', "application/json")
        return
    q = (data.get("question") or "").strip()
    if not q:
        handler._send(400, b'{"error":"question required"}', "application/json")
        return
    conv_id = data.get("conversation_id")
    provider = data.get("provider")
    # Optional: scope the question to one business, so the RAG cannot
    # answer it with another business's files (2026-10-23).
    scope = (data.get("project_key") or data.get("project") or "").strip() or None
    try:
        ans = brain.ask(q, conversation_id=conv_id, provider_name=provider,
                        project_key=scope)
    except _pe.ProviderUnavailableError as e:
        _pe.send(handler, e); return
    except brain.ProviderError as e:
        # User-actionable provider failure — friendly message + stable code (Fix #1)
        handler._send(
            e.status or 502,
            json.dumps({
                "error": e.message,
                "code": e.code,
                "provider": provider or "auto",
                "recoverable": e.code in ("rate_limited", "provider_down", "unreachable", "provider_overloaded"),
            }, ensure_ascii=False).encode(),
            "application/json; charset=utf-8",
        )
        return
    except Exception as e:
        handler._send(500, json.dumps({"error": str(e)}).encode(), "application/json")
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
def brain_ask_tools(handler) -> None:
    """GET/POST /api/brain/ask-tools — the question, answered with the tools
    of the app at hand (the connectors, the browser).

    The answer carries the log of the tools that were called, so the page
    can show what the brain did to answer.
    """
    from . import brain
    from . import tools as brain_tools
    length = int(handler.headers.get("Content-Length", "0"))
    body = handler.rfile.read(length).decode("utf-8") if length else "{}"
    try:
        data = json.loads(body)
    except Exception:
        handler._send(400, b'{"error":"bad json"}', "application/json")
        return
    q = (data.get("question") or "").strip()
    if not q:
        handler._send(400, b'{"error":"question required"}', "application/json")
        return
    provider_name = data.get("provider")
    try:
        provider = brain.resolve_provider(provider_name)
        if not provider.supports_tools():
            handler._send(400, b'{"error":"provider does not support tools"}', "application/json")
            return
        project_key = brain._detect_project(q)
        today = time.strftime("%Y-%m-%d")
        prefs = db.memory_list()
        pref_str = "\n".join(f"- {p['key']}: {p['value']}" for p in prefs) or "(none yet)"
        system = brain.SYSTEM_PROMPT_BASE.format(today=today, preferences=pref_str) + (
            "\n\nThere are no numbered excerpts here: cite facts from tool results by "
            "source, like [obsidian:filename.md] or [repo:name].")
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
            # and _json takes one argument: the call raises a TypeError, so
            # the answer of a provider that fails is the generic 500 of the
            # server (and the message of that error). Moved as it was, on
            # purpose: fixing it would change the answer of this route, and
            # a move does not change answers.
            handler._send(perr.status or 502, _json({  # type: ignore[call-arg]
                "error": perr.message, "code": perr.code,
                "provider": provider.name, "recoverable": perr.code in ("rate_limited", "provider_down", "unreachable", "provider_overloaded"),
            }, ensure_ascii=False).encode(), "application/json; charset=utf-8")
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
    except Exception as e:
        handler._send(500, json.dumps({"error": str(e)}).encode(), "application/json")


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
        system = brain.SYSTEM_PROMPT_BASE.format(today=time.strftime("%Y-%m-%d"), preferences="(none yet)")
        system, lessons_used = brain.apply_lessons(system, q, project_key)  # L4
        system += "\n\nRelevant context (cite with [N]):\n" + (context or "(no matches)") + web_rules
        messages = [{"role": "user", "content": q}]
        provider_obj = brain.resolve_provider(provider)
    except _pe.ProviderUnavailableError as e:
        _pe.send(handler, e); return
    except Exception as _e:
        import sys as _sys
        import traceback as _tb
        _sys.stderr.write(f"[_brain_stream setup] EXC: {type(_e).__name__}: {_e}\n")
        _tb.print_exc(file=_sys.stderr)
        _sys.stderr.flush()
        try:
            handler.send_response(500)
            handler.send_header("Content-Type", "text/plain")
            handler.send_header("Content-Length", str(len(str(_e).encode())))
            handler.end_headers()
            handler.wfile.write(str(_e).encode())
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
def brain_conversations(handler) -> None:
    """GET /api/brain/conversations — the conversations, the newest first.

    ``limit`` says how many, and ``member_id`` asks for the ones of one
    agent only.
    """
    qs = _qs(handler)
    try:
        limit = int((qs.get("limit") or ["50"])[0])
    except Exception:
        limit = 50
    member_id = (qs.get("member_id") or [None])[0]
    agent_key = f"m:{member_id}" if member_id else None
    rows = db.list_conversations(limit=limit, agent_key=agent_key)
    handler._send(200, _json(rows).encode(), "application/json")


@router.get("/api/brain/conversation")
def brain_conversation(handler) -> None:
    """GET /api/brain/conversation?id= — one conversation and its turns."""
    conv_id = int((_qs(handler).get("id") or ["0"])[0])
    data = db.get_conversation(conv_id)
    if not data:
        handler._send(404, b'{"error":"not found"}', "application/json")
        return
    handler._send(200, _json(data).encode(), "application/json")


@router.get("/api/brain/conversation/export")
def brain_conversation_export(handler) -> None:
    """GET /api/brain/conversation/export?id= — the chat as a Markdown file.

    An attachment, so the page can save it with ``<a download>``: the
    desktop window has no tab to open it in (window.open did nothing).
    """
    conv_id = int((_qs(handler).get("id") or ["0"])[0])
    md = db.export_conversation_markdown(conv_id)
    if not md:
        handler._send(404, b'{"error":"not found"}', "application/json")
        return
    handler._send(200, md.encode("utf-8"), "text/markdown; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="conversation-{conv_id}.md"',
    })


# ── what the brain knows about itself ─────────────────────────────────────

@router.get("/api/brain/briefing")
def brain_briefing(handler) -> None:
    """GET /api/brain/briefing — the standing brief of the day."""
    from . import brain
    handler._send(200, _json({"text": brain.briefing()}).encode(), "application/json")


@router.get("/api/brain/providers")
def brain_providers(handler) -> None:
    """GET /api/brain/providers — which provider answers, and whether it has
    a key. Never the key itself."""
    from . import brain
    handler._send(200, _json(brain.list_providers_status()).encode(), "application/json")


@router.get("/api/brain/templates")
def brain_templates(handler) -> None:
    """GET /api/brain/templates — the prompts to start a question from."""
    from . import templates
    handler._send(200, _json(templates.list_templates()).encode(), "application/json")


@router.get("/api/brain/memory")
def brain_memory(handler) -> None:
    """GET /api/brain/memory — the preferences the person wrote down."""
    handler._send(200, _json(db.memory_list()).encode(), "application/json")


@router.post("/api/brain/memory")
def brain_memory_set(handler) -> None:
    """POST /api/brain/memory — set one of the preferences.

    The body is ``{"key": ..., "value": ...}``.
    """
    length = int(handler.headers.get("Content-Length", "0"))
    body = handler.rfile.read(length).decode("utf-8") if length else "{}"
    try:
        data = json.loads(body)
    except Exception:
        handler._send(400, b'{"error":"bad json"}', "application/json")
        return
    key = (data.get("key") or "").strip()
    value = (data.get("value") or "").strip()
    if not key or not value:
        handler._send(400, b'{"error":"key and value required"}', "application/json")
        return
    db.memory_set(key, value)
    handler._send(200, b'{"ok":true}', "application/json")


# ── the map of the brain, and the search over the conversations ───────────

@router.get("/api/brain/grafo")
def brain_grafo(handler) -> None:
    """GET /api/brain/grafo — the radial graph of what the brain holds."""
    handler._send(200, _json(_brain_grafo()).encode(), "application/json")


@router.get("/api/brain/search")
def brain_search(handler) -> None:
    """GET /api/brain/search?q= — the conversations that mention the words.

    The filter is a plain "contains", over the content and the title of
    the conversations; at most fifty rows are answered.
    """
    qs = _qs(handler)
    q = (qs.get("q") or [""])[0].strip()
    # The same read with and without a question, as the old chain did.
    rows = db.list_brain_conversations_text(limit=500)
    # simple filter
    if q:
        ql = q.lower()
        rows = [r for r in rows if ql in (r.get("content") or "").lower() or ql in (r.get("title") or "").lower()]
    handler._send(200, _json({"rows": rows[:50]}).encode(), "application/json")


# ── the key of a provider (BYOK) ──────────────────────────────────────────

@router.post("/api/brain/providers/key")
def brain_provider_set_key(handler) -> None:
    """POST /api/brain/providers/key — BYOK: store a provider API key. LOCAL ONLY.

    Body: {provider, api_key?, model?, base_url?, make_default?}.
    """
    if not handler._is_local():
        handler._send(403, b'{"error":"local only"}', "application/json"); return
    try:
        data = handler._read_json()
    except Exception:
        data = {}
    from . import brain
    try:
        status = brain.set_provider_key(
            data.get("provider", ""),
            api_key=data.get("api_key"),
            model=data.get("model"),
            base_url=data.get("base_url"),
            make_default=bool(data.get("make_default")),
        )
        handler._send(200, _json({"ok": True, "providers": status}).encode(), "application/json")
    except ValueError as e:
        handler._send(400, _json({"error": str(e)}).encode(), "application/json")
    except Exception as e:
        handler._send(500, _json({"error": str(e)}).encode(), "application/json")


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
        title = (d["title"] or d["path"].split("/")[-1] or "(untitled)")[:50]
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
        add(t_id, t["title"][:50], "task", "Tasks", 0)
        edges.append({"from": "center", "to": t_id})

    # Section 4: URLs (live)
    try:
        url_snap = live_urls.latest()
    except Exception:
        url_snap = []
    for u in url_snap:
        ok = u.get("ok", False)
        u_id = f"url:{u['name']}"
        add(u_id, u["name"], "url_" + ("ok" if ok else "down"), "URLs", 0)
        edges.append({"from": "center", "to": u_id})

    # Section 5: Open user todos
    with db.db() as conn:
        todos = conn.execute(
            "SELECT id, content, project_key FROM user_todos WHERE status = 'open' ORDER BY priority DESC, created_at DESC LIMIT 10"
        ).fetchall()
    for t in todos:
        t_id = f"todo:{t['id']}"
        add(t_id, t["content"][:50], "todo", "To do", 0)
        edges.append({"from": "center", "to": t_id})

    # Section 6: People (top active team members)
    with db.db() as conn:
        people = conn.execute(
            "SELECT id, name, type, role, level FROM team_members WHERE status = 'active' ORDER BY level LIMIT 12"
        ).fetchall()
    for p in people:
        p_id = f"person:{p['id']}"
        add(p_id, p["name"], p["type"] or "person", "People", 0)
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
            if any(a.lower() in u.get("name", "").lower() for a in getattr(p, "aliases", []) or [p.key.lower()]):
                edges.append({"from": f"proj:{p.key}", "to": f"url:{u['name']}"})

    return {"center": {"id": "center", "label": "Brain", "type": "center"}, "nodes": nodes, "edges": edges}
