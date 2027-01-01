"""HTTP routes for the team chat page (/chat). Logic lives in team_chat.py.

Local only, like the Aprendizaje routes: conversations are private data.
POST /api/chat/send answers with Server-Sent Events, one ``data:`` frame per
team_chat event.
"""
from __future__ import annotations

import json

from . import brain, chat_projects, project_workspace, team_chat
from . import provider_errors as _pe
from .routes_learning import PAGE_CSP, _body, _err, _qs, _send_json, _serve_web
from .routing import router

# The biggest number SQLite can hold: an id above it is a bad id, not a row.
_MAX_ID = 2 ** 63 - 1

# The longest prompt of a delegation (task #304): the same size a message of
# the chat accepts, so a long spec fits.
_MAX_PROMPT = 8000


def _local_only(fn):
    """403 unless the request comes from this Mac; passes route params through."""
    def wrapper(handler, **params) -> None:
        if not handler._is_local():
            _err(handler, 403, "local_only", "chat is only available on this Mac")
            return
        fn(handler, **params)
    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper


@_local_only
def agents(handler) -> None:
    info = team_chat.roster()
    try:
        providers = brain.list_providers_status()
    except Exception:
        providers = []
    # The projects the picker of the page offers: the ones of the registry
    # and the repositories marked for code sessions (task #272).
    try:
        projects = chat_projects.known_groups()
    except Exception:
        projects = []
    _send_json(handler, 200, {"ok": True, **info, "providers": providers,
                              "projects": projects})


@_local_only
def threads(handler) -> None:
    agent = (_qs(handler).get("agent") or [""])[0] or None
    query = (_qs(handler).get("q") or [""])[0] or ""
    # A search looks in every conversation: the person is looking for a topic,
    # not for a chat of one agent. Without a search, the sidebar shows the
    # chats of the agent in use.
    scope = None if query else agent
    found = team_chat.list_threads(scope, query=query)
    _send_json(handler, 200, {"ok": True, "threads": found,
                              "groups": team_chat.thread_groups(found),
                              "query": query})


@_local_only
def search(handler) -> None:
    """The instant search of the sidebar: every chat that says the word.

    ``?q=`` is the word and ``?limit=`` how many conversations come back
    (from 1 to 50, 20 by default). An empty or missing word is not an error:
    it is a search with nothing to look for, and it answers with no results.
    A limit that is not a number, or a negative one, is a mistake of the
    caller: it is a clean 400, never a 500 of the server.
    """
    qs = _qs(handler)
    query = str((qs.get("q") or [""])[0] or "").strip()
    if not query:
        _send_json(handler, 200, {"ok": True, "query": "", "results": []})
        return
    raw_limit = (qs.get("limit") or [""])[0]
    limit = 20
    # A limit that is not there is not a mistake: the default one is used.
    # A limit that is there and is not a number is a mistake of the caller.
    if str(raw_limit) != "":
        try:
            limit = int(str(raw_limit).strip())
        except (TypeError, ValueError):
            _err(handler, 400, "bad_request", "limit must be a number")
            return
        if limit < 0:
            _err(handler, 400, "bad_request", "limit must not be negative")
            return
        # A limit that is too big is not an error: it is a limit.
        limit = max(1, min(limit, 50))
    try:
        results = team_chat.search_threads(query, limit=limit)
    except Exception:
        # The search is a convenience of the sidebar: it never crashes the
        # server, not even when the database is not there.
        results = []
    _send_json(handler, 200, {"ok": True, "query": query, "results": results})


def _thread_id(raw: str) -> int | None:
    """The id of a conversation, or None when the path cannot be one.

    A name, a float or a number too big for SQLite is not a conversation:
    the answer is a 404, never a crash of the server (SQLite cannot even
    hold a number that big, and it says so with an OverflowError).
    """
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    if value < -_MAX_ID or value > _MAX_ID:
        return None
    return value


@_local_only
def thread(handler, thread_id) -> None:
    tid = _thread_id(thread_id)
    data = team_chat.get_thread(tid) if tid is not None else None
    if data is None:
        _err(handler, 404, "not_found", "no such conversation")
        return
    _send_json(handler, 200, {"ok": True, "thread": data})


@_local_only
def delete_thread(handler, thread_id) -> None:
    tid = _thread_id(thread_id)
    if tid is None or not team_chat.delete_thread(tid):
        _err(handler, 404, "not_found", "no such conversation")
        return
    _send_json(handler, 200, {"ok": True})


def _csrf_ok(handler) -> bool:
    """The double-submit echo, when the browser has a session.

    Without a session (the desktop app: nobody logs in) there is no cookie
    to echo, and loopback is the trust boundary. With one, the token has to
    come back in the header, or a page from another origin could pin the
    owner's conversations through the owner's own browser.
    """
    try:
        cookie = handler._get_cookie("ops_csrf", "")
    except Exception:
        return True
    if not cookie:
        return True
    return handler.headers.get("X-CSRF-Token", "") == cookie


@_local_only
def pin_thread(handler, thread_id) -> None:
    """Keep a conversation at the top of the sidebar (or let it go again).

    The conversations are private data of the owner, so the write is only
    for the machine itself and it has to bring the CSRF token back.
    """
    if not _csrf_ok(handler):
        _err(handler, 403, "csrf_token_missing", "csrf token missing or invalid")
        return
    tid = _thread_id(thread_id)
    if tid is None:
        _err(handler, 404, "not_found", "no such conversation")
        return
    data = _body(handler)
    if data is None:
        return
    wanted = data.get("pinned")
    if wanted is not None and not isinstance(wanted, bool):
        _err(handler, 400, "bad_request", "pinned must be true or false")
        return
    state = team_chat.set_pinned(tid, wanted)
    if state is None:
        _err(handler, 404, "not_found", "no such conversation")
        return
    _send_json(handler, 200, {"ok": True, "pinned": state})


@_local_only
def fork_thread(handler, thread_id) -> None:
    """Branch a conversation: copy it (or the part of it up to a message)
    into a new one.

    The body is optional: without it the whole conversation is copied, with
    ``{"message_id": 12}`` the messages up to that one are, and with
    ``{"title": "..."}`` the branch gets the name the person wrote.

    The conversations are private data of the owner, so the write is only
    for the machine itself and it has to bring the CSRF token back.
    """
    if not _csrf_ok(handler):
        _err(handler, 403, "csrf_token_missing", "csrf token missing or invalid")
        return
    tid = _thread_id(thread_id)
    if tid is None:
        _err(handler, 404, "not_found", "no such conversation")
        return
    data = _body(handler)
    if data is None:
        return
    message_id = data.get("message_id")
    if message_id is not None:
        if isinstance(message_id, bool) or not isinstance(message_id, int):
            _err(handler, 400, "bad_request", "message_id must be an integer")
            return
        if message_id < -_MAX_ID or message_id > _MAX_ID:
            # An id no row of the database can ever have is a message that is
            # not there, not a crash of the server.
            _err(handler, 404, "not_found", "no such message")
            return
    title = data.get("title")
    if title is not None and not isinstance(title, str):
        _err(handler, 400, "bad_request", "title must be a string")
        return
    branch = team_chat.fork_thread(tid, message_id=message_id, title=title)
    if branch is None:
        # There is no such conversation, or the message is not one of it.
        _err(handler, 404, "not_found", "no such conversation")
        return
    _send_json(handler, 200, {"ok": True, **branch})


@_local_only
def set_thread_project(handler, thread_id) -> None:
    """Put a conversation in a project (or take it out of it).

    The project of a conversation is what says which instructions and
    which memory of the project go in the prompt of its turns (task #272).
    The body carries the key: ``{"project_key": "mosaic"}``. An empty key
    takes the conversation out of its project.
    """
    if not _csrf_ok(handler):
        _err(handler, 403, "csrf_token_missing", "csrf token missing or invalid")
        return
    tid = _thread_id(thread_id)
    if tid is None:
        _err(handler, 404, "not_found", "no such conversation")
        return
    data = _body(handler)
    if data is None:
        return
    key = data.get("project_key")
    if key is None:
        key = ""
    if not isinstance(key, str):
        _err(handler, 400, "bad_request", "project_key must be text")
        return
    project = None
    try:
        project = team_chat.set_project(tid, key)
    except project_workspace.WorkspaceError as e:
        _err(handler, e.status, e.code, e.message)
        return
    if project is None:
        _err(handler, 404, "not_found", "no such conversation")
        return
    _send_json(handler, 200, {"ok": True, "project_key": project,
                              "project_name": chat_projects.group_name(project)})


@_local_only
def delegate(handler) -> None:
    """Open a code session for a prompt (task #304).

    The handoff of the Canvas and of the answers of the team: the text
    goes to a code session of the app and the answer of the route says
    what happened.

    The body is ``{"prompt": str, "repo_path"?: str, "thread_id"?: int}``.
    The prompt is required and cannot be empty; the repository is the one
    marked for code sessions when the caller does not name one; the
    conversation is the one the card of the session is written in, so the
    history of the chat shows it like any other.

    The answer is:

    * ``200`` with the card of the session (``session_id``, ``task_id``,
      ``repo``, ``repo_name``, ``branch``, ``base_ref``, ``provider``,
      ``model``, ``flat_rate``, ``metric``) when it opened;
    * ``409`` with ``{"ok": false, "error": ..., "message": ...}`` when it
      did not: no repository marked (``no_repo``), a repository that is
      not marked (``unknown_repo``), no provider (``no_provider``), the
      cap of the day spent (``budget_spent``), a session that could not
      open (``session_refused``) or one that could not start
      (``start_failed``);
    * ``400`` when the body is not what it says it is, and ``403`` when
      the caller is not this Mac.

    It is never a 500 of the server: a failure of the delegation is a
    clean answer.
    """
    if not _csrf_ok(handler):
        _err(handler, 403, "csrf_token_missing", "csrf token missing or invalid")
        return
    data = _body(handler)
    if data is None:
        return
    prompt = data.get("prompt")
    if prompt is None:
        _err(handler, 400, "bad_request", "prompt is required")
        return
    if not isinstance(prompt, str):
        _err(handler, 400, "bad_request", "prompt must be text")
        return
    prompt = prompt.strip()
    if not prompt:
        _err(handler, 400, "bad_request", "prompt cannot be empty")
        return
    if len(prompt) > _MAX_PROMPT:
        _err(handler, 400, "bad_request",
             f"prompt is longer than {_MAX_PROMPT} characters")
        return
    repo_path = data.get("repo_path")
    if repo_path is not None:
        if not isinstance(repo_path, str):
            _err(handler, 400, "bad_request", "repo_path must be text")
            return
        repo_path = repo_path.strip() or None
    thread_id = data.get("thread_id")
    if thread_id is not None:
        if isinstance(thread_id, bool) or not isinstance(thread_id, int):
            _err(handler, 400, "bad_request", "thread_id must be an integer")
            return
        if thread_id < -_MAX_ID or thread_id > _MAX_ID:
            # An id no row of the database can ever have is a conversation
            # that is not there, not a crash of the server.
            _err(handler, 404, "not_found", "no such conversation")
            return
    from . import code_delegate

    try:
        result = code_delegate.start(prompt, repo_path=repo_path)
    except Exception as e:
        # The handoff must never take the server down: a failure of the
        # delegation is a clean answer, not a 500.
        _err(handler, 409, "delegate_failed", f"{type(e).__name__}: {e}")
        return
    if not result.get("ok"):
        _err(handler, 409, str(result.get("error") or "delegate_refused"),
             str(result.get("message") or "the code session did not open"))
        return
    card = {k: result.get(k) for k in ("session_id", "task_id", "repo", "repo_name",
                                       "branch", "base_ref", "provider", "model",
                                       "flat_rate", "metric")}
    if thread_id is not None:
        team_chat.record_code_session(int(thread_id), card)
    _send_json(handler, 200, {"ok": True, **card})


@_local_only
def send(handler) -> None:
    data = _body(handler)
    if data is None:
        return
    thread_id = data.get("thread_id")
    if thread_id is not None and not isinstance(thread_id, int):
        _err(handler, 400, "bad_request", "thread_id must be an integer")
        return
    if thread_id is not None and (thread_id < -_MAX_ID or thread_id > _MAX_ID):
        # An id no row of the database can ever have is a conversation that is
        # not there, not a crash of the server.
        _err(handler, 404, "not_found", "no such conversation")
        return
    # The context the person attached to the turn (task #303): a list of
    # pieces of context (a note of the vault, a page of a connector, a
    # local file). A body that is not a list is a clean 400, never a 500.
    attachments = data.get("attachments")
    if attachments is not None and not isinstance(attachments, list):
        _err(handler, 400, "bad_request", "attachments must be a list")
        return
    try:
        turn = team_chat.ChatTurn(
            str(data.get("agent") or ""), str(data.get("message") or ""),
            thread_id=thread_id, team=data.get("team", True) is not False,
            provider=(str(data["provider"]) if data.get("provider") else None),
            project_key=(str(data.get("project_key") or "") or None),
            attachments=attachments,
        )
    except _pe.ProviderUnavailableError as e:
        _pe.send(handler, e)
        return
    except ValueError as e:
        _err(handler, 400, "bad_request", str(e))
        return
    except LookupError as e:
        _err(handler, 404, "not_found", str(e))
        return

    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
    handler.send_header("Cache-Control", "no-cache")
    handler.send_header("X-Accel-Buffering", "no")
    handler.end_headers()
    try:
        for event in turn.events():
            handler.wfile.write(b"data: " + json.dumps(event, ensure_ascii=False).encode() + b"\n\n")
            handler.wfile.flush()
    except (BrokenPipeError, ConnectionResetError):
        return    # the page went away; agent threads finish on their own
    except Exception as e:
        frame = {"type": "error", "code": "internal", "message": f"{type(e).__name__}: {e}"}
        try:
            handler.wfile.write(b"data: " + json.dumps(frame).encode() + b"\n\n")
            handler.wfile.flush()
        except OSError:
            pass


router.add("GET", "/chat", _serve_web("chat.html", "text/html; charset=utf-8",
                                      {"Content-Security-Policy": PAGE_CSP}))
router.add("GET", "/chat.css", _serve_web("chat.css", "text/css; charset=utf-8"))
router.add("GET", "/chat.js", _serve_web("chat.js", "text/javascript; charset=utf-8"))
router.add("GET", "/api/chat/agents", agents)
router.add("GET", "/api/chat/threads", threads)
router.add("GET", "/api/chat/search", search)
router.add("GET", "/api/chat/threads/<thread_id>", thread)
router.add("POST", "/api/chat/threads/<thread_id>/delete", delete_thread)
router.add("POST", "/api/chat/threads/<thread_id>/pin", pin_thread)
router.add("POST", "/api/chat/threads/<thread_id>/fork", fork_thread)
router.add("POST", "/api/chat/threads/<thread_id>/project", set_thread_project)
router.add("POST", "/api/chat/delegate", delegate)
router.add("POST", "/api/chat/send", send)
