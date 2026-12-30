"""Meta / health routes, migrated off server.py's if/elif onto the route
registry (upgrades #4 + #6). Importing this module registers the routes on the
shared ``router``; server.py imports it once and dispatches through it before
the legacy chain.

It also holds the routes of the brain, of the memory, of the quick-capture
inbox and of the Obsidian vault (``/api/brain/provider-events``,
``/api/brain/analytics``, ``/api/memory/*``, ``/api/capture/*`` and
``/api/obsidian/*``). Those routes never answer with a 500 of the server
(task #274): a body that is not JSON, a body that is JSON but not an object,
a field of the wrong type, a field that is not there, an id that is not a
number and a query parameter that is not a number are all a 400 (or a 404)
with the reason, and a failure nobody expected is a clean 503.
"""
from __future__ import annotations

import functools
import json
import logging
import os

from . import (  # noqa: F401  (importing this module registers the routes)
    db,
    routes_agent_skills,  # per-agent skill packs for the Boardroom (L7)
    routes_agents,  # the agents: memory, triggers, logs and the tools (task #31)
    routes_alerts,  # the alerts: spikes, drops and URLs that stopped (task #28)
    routes_analytics,  # the analytics: revenue, GA, GSC and the digest (task #44)
    routes_backups,  # Setup → Backups: take one, list, restore
    routes_boardroom,  # the Boardroom: the CEOs, their threads and their channels (task #36)
    routes_brain,  # the brain: the questions, the conversations, the providers (task #33)
    routes_channels,  # the channels: the chat channels and the CEO bridges (task #41)
    routes_chat,  # the /chat page and its API
    routes_credentials,  # what the app holds the keys to, and where (2026-10-24)
    routes_duty,  # the standing brief of each agent (2026-11-12)
    routes_email,  # the email connector: the account and the sending of the drafts (task #77)
    routes_health,  # is the app alive? the health check and the stats (task #30)
    routes_holding_ceo,  # Boardroom: choose the Holding CEO (2026-11-06)
    routes_jobs,  # the jobs the app runs on its own, and the scheduler (task #34)
    routes_leads,  # the local Mini-CRM: the prospects of /leads (task #76)
    routes_learning,  # the Aprendizaje page (L3)
    routes_library,  # /setup: indexed folders and "index now"
    routes_locale,  # the language the person chose (2026-11-10)
    routes_marks,  # the marks of the agents (2026-11-12)
    routes_mcp,  # the MCP servers: the old API and the Conectores page (task #39)
    routes_media,  # image / video / speech generation and the voice notes (task #42)
    routes_mobile,  # the mobile companion: /mobile and its overview (task #292)
    routes_night,  # the report of the night: what the loop did while nobody watched (task #177)
    routes_notes,  # the notes: the editor, its links and its AI actions (task #22)
    routes_onboarding,  # /welcome: the first run
    routes_ops_ledger,  # the ledger: the code TODOs, the decisions, the costs, the templates (task #295)
    routes_pairing,  # /pair: pairing a phone with this machine
    routes_project_workspace,  # the workspace of a project: instructions and memory (task #272)
    routes_projects,  # the state of a project: list, rollup and report (task #21)
    routes_safety,  # the safety policy of the agents: the tool allowlist (task #277)
    routes_search,  # the one search of the whole app (task #278)
    routes_servers,  # what the product can talk to, and to whom (2026-10-24)
    routes_settings,  # the settings of the app: the connections and their credentials (task #43)
    routes_skills,  # the skills: the index API and the Aprendizaje page (task #40)
    routes_skills_workshop,  # the Skill Workshop: create, edit and retire a skill (task #271)
    routes_system,  # "Actualizar ahora": new code on disk, and the restart
    routes_taskflows,  # the TaskFlows: the 1-click playbooks of /workflows (task #273)
    routes_teams_org,  # the teams, the members and the organisation (task #296)
    routes_urls,  # the health of the URLs the app watches (task #20)
    routes_vault,  # the vault: the search over the notes (task #29)
    routes_webhooks,  # the signed inbound webhooks that start a TaskFlow (task #283)
    routes_workflows,  # the Business Workflows catalog: /workflows (task #78)
)
from .routing import router
from .server_http import (
    BodyError,
    BodyNotAnObject,
    BodyTooLarge,
    InvalidJsonBody,
    read_json_object,
)

log = logging.getLogger(__name__)

# isort: split
# The import below is deliberately kept out of the block above.
# Connectors framework: importing the module registers the /connectors page and
# /api/connectors/* routes. Placed here (not at EOF / the import line) so it
# does not collide with the other PRs that register route modules.
from . import routes_connectors  # noqa: E402,F401

# ── the shared design system ───────────────────────────────────────────────
# Every page loads /theme.css, so the whole product speaks one design
# language: one palette, one type scale, one spacing scale, one set of
# components. Pages keep their own stylesheets on top of it.
_WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")


@router.get("/theme.css")
def theme_css(handler) -> None:
    """The design system, served to every page."""
    with open(os.path.join(_WEB_DIR, "theme.css"), "rb") as fh:
        body = fh.read()
    handler._send(200, body, "text/css; charset=utf-8")


@router.get("/csrf.js")
def csrf_js(handler) -> None:
    """Echoes the CSRF cookie back on every state-changing API call."""
    with open(os.path.join(_WEB_DIR, "csrf.js"), "rb") as fh:
        body = fh.read()
    handler._send(200, body, "text/javascript; charset=utf-8")


@router.get("/app.css")
def app_css(handler) -> None:
    """The dashboard's stylesheet, extracted from index.html (2026-10-23)."""
    with open(os.path.join(_WEB_DIR, "app.css"), "rb") as fh:
        body = fh.read()
    handler._send(200, body, "text/css; charset=utf-8")


@router.get("/app.js")
def app_js(handler) -> None:
    """The dashboard's script, extracted from index.html (2026-10-23)."""
    with open(os.path.join(_WEB_DIR, "app.js"), "rb") as fh:
        body = fh.read()
    handler._send(200, body, "text/javascript; charset=utf-8")


@router.get("/brain.css")
def brain_css(handler) -> None:
    """The stylesheet of the Brain Hub, a file of its own (task #284).

    The page used to carry its styles in an inline <style> block. It does
    not any more: a file of its own is served by the same origin as the
    page, so the strict policy of the page needs no ``'unsafe-inline'``.
    """
    with open(os.path.join(_WEB_DIR, "brain.css"), "rb") as fh:
        body = fh.read()
    handler._send(200, body, "text/css; charset=utf-8")


@router.get("/confirm.css")
def confirm_css(handler) -> None:
    """The in-page dialog styles (web/confirm.js): the confirmation and the
    text prompt every page that asks the user something uses. A stylesheet
    is served only by an explicit route, so it needs one of its own."""
    with open(os.path.join(_WEB_DIR, "confirm.css"), "rb") as fh:
        body = fh.read()
    handler._send(200, body, "text/css; charset=utf-8")


@router.get("/setup.css")
def setup_css(handler) -> None:
    """The styles of the settings page (web/setup.html). They were inline in
    the page; now the page ships no inline code at all."""
    with open(os.path.join(_WEB_DIR, "setup.css"), "rb") as fh:
        body = fh.read()
    handler._send(200, body, "text/css; charset=utf-8")


# The health check and the stats moved to their own module (task #30): the
# group is in routes_health.py, imported above with the other route modules.


def _json_ok(handler, obj) -> None:
    handler._send(200, json.dumps(obj, default=str).encode(), "application/json")


def _qs(handler) -> dict:
    from urllib.parse import parse_qs, urlparse
    return parse_qs(urlparse(handler.path).query)


# ── the guards of the group ───────────────────────────────────────────────
#
# The routes of the brain, of the memory, of the inbox and of the vault
# answer the pages of the dashboard on every visit. A 500 in one of them
# is a broken page with a traceback in the log and nothing in the screen,
# so every one of them says what is wrong instead of failing:
#
# * what the client sent that cannot be used is a 400 with the reason
#   ("body must be a JSON object", "content must be a string", …);
# * what is not there is a 404 with its reason ("not found");
# * a failure nobody expected (a database that cannot be read, a vault
#   that cannot be written) is a 503 "unavailable": the reason stays in
#   the log of the server, with its traceback, and the client never sees
#   one.

# The biggest body the group reads.
MAX_BODY = 1024 * 1024

# The biggest number SQLite can hold: an id above it is a bad id, not a row.
_MAX_ID = 2 ** 63 - 1


def _error(handler, status: int, message: str) -> None:
    """A refusal of the group: the same shape everywhere."""
    handler._send(status, json.dumps({"ok": False, "error": message}).encode(),
                  "application/json")


def _bad_request(handler, message: str) -> None:
    """The 400 of the group: what the client sent cannot be used."""
    _error(handler, 400, message)


def _not_found(handler, message: str = "not found") -> None:
    """The 404 of the group: what it asks for is not there."""
    _error(handler, 404, message)


def _unavailable(handler) -> None:
    """The 503 of the group: a failure nobody expected."""
    _error(handler, 503, "unavailable")


def _guarded(fn):
    """A failure nobody expected is not a 500 of the server.

    The reason stays in the log of the server (with its traceback) and
    the client gets a clean answer.
    """
    @functools.wraps(fn)
    def wrapper(handler, *args, **kwargs):
        try:
            return fn(handler, *args, **kwargs)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            raise              # the client went away: there is nobody to answer
        except Exception:
            log.warning("the route %s failed", getattr(handler, "path", "?"),
                        exc_info=True)
            _unavailable(handler)
    return wrapper


def _body(handler) -> tuple[dict, str]:
    """The body of the request as an object, or the reason it is not one.

    The routes of the group read the body themselves, so they can say
    what is wrong with it:

    * a body that is not JSON is a 400 ("bad json");
    * a body that is JSON but not an object (a list, a string, a number,
      null) is a 400 too ("body must be a JSON object"): the routes read
      fields of an object, and a list has no fields;
    * a body that is not there is an empty object: the routes say what
      they need of it ("content required").

    Returns ``(data, error)``: the fields of the body (empty when it
    cannot be used) and the reason why it cannot be used otherwise.
    """
    try:
        data = read_json_object(handler.rfile, handler.headers, max_bytes=MAX_BODY)
    except BodyNotAnObject:
        return {}, "body must be a JSON object"
    except BodyTooLarge:
        return {}, "body too large"
    except InvalidJsonBody:
        return {}, "bad json"
    except BodyError:
        return {}, "bad json"
    return data, ""


def _id_of(raw) -> int | None:
    """The id of a row, or None when it is not a number no row can have.

    A number that does not fit in the database (and a number that is not
    a number at all) is a bad id, not a missing row: the two answers are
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


def _query_int(handler, name: str, default: int, *, minimum: int | None = None,
               maximum: int | None = None) -> tuple[int, str]:
    """The number a parameter of the query carries, checked.

    A parameter that is not a number is a 400 of the route: the route
    does not guess what the caller meant (and it never crashes on it). A
    number below the minimum is a 400 as well — a negative number of days
    is not a window of time. A number above the maximum is clamped, as it
    always was.

    Returns ``(value, error)``: the number and the reason why it cannot
    be used otherwise. The number is **always** a number: the default one
    when the parameter is not there, and the default one too when the
    parameter is wrong (the reason is what the route answers with, and the
    route never uses the number of a refused parameter).
    """
    raw = (_qs(handler).get(name) or [None])[0]
    if raw is None or str(raw).strip() == "":
        return default, ""
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return default, f"{name} must be a number"
    if minimum is not None and value < minimum:
        return default, f"{name} must be >= {minimum}"
    if maximum is not None and value > maximum:
        value = maximum
    return value, ""


# Token / no-auth connectors (connectors_token/*): registers
# /api/connectors/token/*. Kept away from the routes_connectors import and
# from EOF so it doesn't collide with other PRs that register route modules.
from . import routes_connectors_token  # noqa: E402,F401


@router.get("/api/brain/provider-events")
@_guarded
def provider_events(handler) -> None:
    """Recent provider fallbacks/refusals (no secrets: names, models, reasons)."""
    from . import brain
    limit, error = _query_int(handler, "limit", 50, minimum=1, maximum=100)
    if error:
        _bad_request(handler, error)
        return
    _json_ok(handler, {"events": brain.recent_provider_events(limit)})


@router.get("/api/tags")
def tags(handler) -> None:
    _json_ok(handler, db.all_tags())


@router.get("/api/playbooks")
def playbooks(handler) -> None:
    _json_ok(handler, db.all_playbooks_summary())


@router.get("/api/activity")
def activity(handler) -> None:
    days = int((_qs(handler).get("days") or ["90"])[0])
    _json_ok(handler, db.activity_by_day(days=days))


@router.get("/api/todos/summary")
def todos_summary(handler) -> None:
    _json_ok(handler, db.todo_summary())


@router.get("/api/tasks/stats")
def tasks_stats(handler) -> None:
    _json_ok(handler, db.task_stats())


@router.get("/api/usage")
def usage(handler) -> None:
    try:
        days = int((_qs(handler).get("days") or ["30"])[0])
    except Exception:
        days = 30
    _json_ok(handler, db.usage_summary(days=days))


# In-app browser (browser design PR 4): importing registers /browser. Placed
# here, away from the import block / EOF lines other PRs touch.
from . import routes_browser  # noqa: E402,F401

# ── Setup checklist + Obsidian memory sync ───────────────────────────────

@router.get("/api/setup/checklist")
def setup_checklist(handler) -> None:
    from . import onboarding
    _json_ok(handler, onboarding.checklist())


@router.get("/api/platform")
def platform_info(handler) -> None:
    """What this OS can do (in-app browser, running code, keychain)."""
    from . import platform_caps
    _json_ok(handler, platform_caps.capabilities())


@router.get("/api/obsidian/status")
@_guarded
def obsidian_status(handler) -> None:
    from . import obsidian_sync
    _json_ok(handler, obsidian_sync.status())


@router.post("/api/obsidian/export")
@_guarded
def obsidian_export(handler) -> None:
    """Write the memory of the brain into the vault of the person.

    A vault that is not there is a 400 (the person has to choose the
    folder of its notes in Setup); a vault that cannot be written is a
    503 of the route, never a 500 of the server.
    """
    from . import obsidian_sync
    try:
        result = obsidian_sync.export_memory()
    except FileNotFoundError as e:
        _bad_request(handler, str(e))
        return
    _json_ok(handler, {"ok": True, **result})


@router.post("/api/obsidian/import")
@_guarded
def obsidian_import(handler) -> None:
    """Read the memory of the vault back into the brain."""
    from . import obsidian_sync
    _json_ok(handler, {"ok": True, **obsidian_sync.import_memory()})


# ── Quick-capture inbox ──────────────────────────────────────────────────

@router.get("/api/capture")
@_guarded
def capture_list(handler) -> None:
    from . import capture
    _json_ok(handler, {"captures": capture.list_captures(), "stats": capture.stats()})


@router.post("/api/capture")
@_guarded
def capture_add(handler) -> None:
    """Throw a note, a link, an idea or a task into the inbox.

    The body is ``{"content": ..., "kind"?: ..., "source"?: ..., "url"?:
    ...}``. Every field of it is checked before it is written: a body that
    is not JSON, a body that is not an object, a content that is not a
    text and a text that is empty are all a 400 of the route, never a
    500 of the server.
    """
    from . import capture
    data, error = _body(handler)
    if error:
        _bad_request(handler, error)
        return
    # The note of the Canvas of the chat (task #270) travels under "text";
    # the inbox has always called the same thing "content". Both names are
    # accepted, so a note never lands empty because of the name it came with.
    content = data.get("content") or data.get("text") or ""
    if not isinstance(content, str):
        _bad_request(handler, "content must be a string")
        return
    if not content.strip():
        _bad_request(handler, "content required")
        return
    kind = data.get("kind") or "note"
    if not isinstance(kind, str):
        _bad_request(handler, "kind must be a string")
        return
    source = data.get("source")
    if source is not None and not isinstance(source, str):
        _bad_request(handler, "source must be a string")
        return
    url = data.get("url")
    if url is not None and not isinstance(url, str):
        _bad_request(handler, "url must be a string")
        return
    try:
        cid = capture.add(content, kind=kind, source=source, url=url)
    except ValueError as e:
        _bad_request(handler, str(e))
        return
    _json_ok(handler, {"ok": True, "id": cid})


@router.post("/api/capture/<capture_id>/process")
@_guarded
def capture_process(handler, capture_id) -> None:
    """Mark a capture as processed (and route it, when it says so).

    The id of the capture is a number: an id that is not one is a 400 of
    the route ("bad capture id"), and an id of a capture that is not there
    is a 404 ("not found"). Both are answers of their own, never a 500.
    """
    from . import capture
    data, error = _body(handler)
    if error:
        _bad_request(handler, error)
        return
    cid = _id_of(capture_id)
    if cid is None:
        _bad_request(handler, "bad capture id")
        return
    route = data.get("route")
    if route is not None and not isinstance(route, str):
        _bad_request(handler, "route must be a string")
        return
    result = capture.process(cid, route=route)
    if not result.get("ok"):
        _not_found(handler, str(result.get("error") or "not found"))
        return
    _json_ok(handler, result)


# ── Smart memory: semantic recall + auto-extraction ──────────────────────

@router.get("/api/memory/recall")
@_guarded
def memory_recall(handler) -> None:
    """The memories that answer a question, best first.

    The window of the recall is a number (``limit``, or its other name
    ``top_k``): a number that is not one is a 400 of the route, never a
    crash of the server.
    """
    from . import memory_ai
    q = (_qs(handler).get("q") or [""])[0]
    limit, error = _query_int(handler, "limit", 5, minimum=1, maximum=50)
    if error:
        _bad_request(handler, error)
        return
    top_k, error = _query_int(handler, "top_k", limit, minimum=1, maximum=50)
    if error:
        _bad_request(handler, error)
        return
    _json_ok(handler, {"query": q, "results": memory_ai.recall(q, limit=top_k)})


@router.post("/api/memory/propose")
@_guarded
def memory_propose(handler) -> None:
    """The facts a text carries, offered to the person to remember them.

    The body is ``{"text": ..., "save"?: bool}``. A text that is not a
    text, a text that is empty and a flag that is not a flag are 400s of
    the route, never 500s of the server.
    """
    from . import memory_ai
    data, error = _body(handler)
    if error:
        _bad_request(handler, error)
        return
    text = data.get("text")
    if text is None:
        text = ""
    if not isinstance(text, str):
        _bad_request(handler, "text must be a string")
        return
    if not text.strip():
        _bad_request(handler, "text required")
        return
    save = data.get("save", False)
    if not isinstance(save, bool):
        _bad_request(handler, "save must be a boolean")
        return
    proposals = memory_ai.propose_from_text(text)
    saved = memory_ai.remember_proposals(proposals) if save else 0
    _json_ok(handler, {"proposals": proposals, "saved": saved})


@router.get("/api/brain/analytics")
@_guarded
def brain_analytics_route(handler) -> None:
    """The self-observability of the brain over the last days."""
    from . import brain_analytics
    days, error = _query_int(handler, "days", 30, minimum=0)
    if error:
        _bad_request(handler, error)
        return
    _json_ok(handler, brain_analytics.analytics(days=days))


@router.get("/api/brain/cache-stats")
@_guarded
def brain_cache_stats_route(handler) -> None:
    """What the prompt cache saved, over the last days.

    ``?days=`` is the window: a number of days, at least one and at most a
    year. A number that is not a number, or a number of days that is not
    one, is a 400 of the route — never a 500 of the server.
    """
    from . import brain_analytics
    days, error = _query_int(handler, "days", 30, minimum=1, maximum=365)
    if error:
        _bad_request(handler, error)
        return
    _json_ok(handler, brain_analytics.cache_stats(days=days))


@router.post("/api/voice/autofile")
def voice_autofile_route(handler) -> None:
    from . import voice_autofile
    try:
        data = handler._read_json()
    except Exception:
        data = {}
    try:
        _json_ok(handler, {"ok": True, **voice_autofile.file_transcript(
            data.get("transcript", ""), kind=data.get("kind"), project_key=data.get("project_key"))})
    except ValueError as e:
        handler._send(400, json.dumps({"ok": False, "error": str(e)}).encode(), "application/json")


# BYOK key-storage routes live in their own module; importing it here registers
# them without touching server.py.
from . import (
    routes_byok,  # noqa: E402,F401
    routes_sessions,  # noqa: E402,F401  (registers the sessions API, PR 7)
)
