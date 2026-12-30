"""Local web dashboard.

Serves a single-page dashboard at http://localhost:7777/ backed by JSON.
Run with:  python -m ops_dashboard serve [--port 7777]
"""
from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import typer
from rich.console import Console

from . import (
    db,
    system_update,  # noqa: F401  (captures the commit this process boots from)
)
from . import provider_errors as _pe
from .indexers import live_urls
from .logging_setup import get_logger
from .routing import router as _router

# The rules of the trust (the loopback addresses, the session cookie, the
# bearer token, the CSRF token) live in their own module now: they are the
# rules of who may do what, not plumbing, and they were buried in the middle
# of the request router.
from .server_auth import (
    CSRF_COOKIE,
    CSRF_HEADER,
    CSRF_TOKENS,
    SESSION_COOKIE,
    bearer_token,
    cookie_value,
    csrf_valid,
    forget_csrf_token,
    is_local_request,
    issue_csrf_token,
    peer_is_loopback,
    session_token,
)

# The rules of the startup (the address to bind, the socket, the options of
# the command line) live in their own module now: they are the rules of what
# the app exposes to the network, not plumbing, and they were buried at the
# bottom of the request router.
from .server_boot import (
    LocalHTTPServer,
    bind_server,
    exclusive_bind,
    host_option,
    port_option,
    resolve_bind,
    scheduler_interval_option,
    scheduler_option,
)

# The JSON of the requests and of the answers (the body of a request, the
# query of a request, the shape of a refusal) live in their own module
# now: they are the rules of the wire format, not plumbing, and they were
# buried in the middle of the request router.
from .server_http import (
    BODY_LIMIT_BY_PATH,
    BODY_READ_TIMEOUT,
    MAX_BODY_BYTES,
    BodyError,
    BodyNotAnObject,
    BodyReplay,
    BodyTooLarge,
    InvalidContentLength,
    InvalidJsonBody,
    body_length,
    check_body_length,
    dump_json,
    error_body,
    internal_error_body,
    json_bytes,
    parse_json_object,
    path_of,
    query_bool,
    query_int,
    query_of,
    query_value,
    read_json_body,
    split_target,
)

# The rules of the static assets (the MIME types, the paths a request may
# read, the security headers) live in their own module now: they are rules,
# not plumbing, and they were buried in the middle of the request router.
# The policy of the pages and the headers of the answers are re-exported
# here: the callers (the tests, the routes) import them from this module.
from .server_static import (
    LEGACY_PAGE_CSP,
    SECURITY_HEADERS,  # noqa: F401  (re-exported)
    STATIC_DIR,
    STATIC_PAGES,
    content_type_for,
    send_security_headers,
    static_file_for,
    static_page_for,
)

_log = get_logger(__name__)


app = typer.Typer(help="Run the local web dashboard.")
console = Console()

# The old private name of the pages of the dashboard, kept so that nothing
# that used it breaks.
_STATIC_PAGES = STATIC_PAGES

# In-memory rate limiter for login attempts (audit 2026-06-23).
# Maps client IP → list of recent failure timestamps (sliding 5-min window).
_LOGIN_FAILS: dict[str, list[float]] = {}

# CSRF token store (audit 2026-06-23): double-submit cookie pattern.
# Maps session token → bound CSRF token. Tokens are issued when a session is
# created and must match the value sent by the client in X-CSRF-Token header
# on every state-changing request.
# The store itself lives in ops_dashboard/server_auth.py now (the rule of the
# CSRF token is there too); the name stays here, because the server and the
# tests know it. It is the same object, not a copy.
_CSRF_TOKENS: dict[str, str] = CSRF_TOKENS


def _json(obj) -> str:
    """The JSON of an answer, as text (the old name of the helper).

    The rule itself lives in ``ops_dashboard/server_http.py`` now; the
    name stays here, because the routes and the tests know it.
    """
    return dump_json(obj)


def _ts(ts: int | None) -> str:
    if not ts:
        return "—"
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def _optional_run_id(raw: object) -> int | None:
    """A JSON run id: absent, a non-negative int, or a string of digits."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool) or isinstance(raw, float):
        raise ValueError
    if isinstance(raw, int):
        if raw < 0:
            raise ValueError
        return raw
    if isinstance(raw, str) and raw.strip().isdigit():
        return int(raw.strip())
    raise ValueError


class DashboardHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # Route the stdlib request log (method/path/status) through our logger
        # at DEBUG — off by default at INFO, but captured to the rotating file
        # when OPS_LOG_LEVEL=DEBUG, instead of the old raw-stderr spam.
        try:
            _log.debug("%s %s", self.address_string(), format % args)
        except Exception:
            pass

    def _send_security_headers(self) -> None:
        """The security headers of the server, on the answer being written.

        The answers that go through _send() carry them already; the ones
        the handler writes by hand (the preflight of the CORS, the streams
        of the events) carry them too, so the policy of the server is the
        same on every answer it sends.
        """
        send_security_headers(self.send_header)

    def do_OPTIONS(self) -> None:
        """Handle CORS preflight (audit 2026-06-23).
        Marketing site (conductloop.com) needs to call /api/pricing-tier
        cross-origin, which the browser preflights with OPTIONS."""
        # 2026-10-21: CORS only for the allowlisted app origins (origin_guard);
        # foreign origins get no Allow-Origin, so their preflight fails.
        from . import origin_guard as _og  # CORS allowlist + cross-site write guard
        cors = _og.cors_headers(self, path_of(self.path))
        self.send_response(204)
        for k, v in cors.items():
            self.send_header(k, v)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-CSRF-Token")
        self.send_header("Access-Control-Max-Age", "86400")
        # The preflight is an answer of the server like any other: it carries
        # the security headers too (nosniff, no frame, no referrer).
        self._send_security_headers()
        self.end_headers()

    def _send(self, status: int, body: bytes, content_type: str = "text/html", headers: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        if content_type.startswith("text/html") and not any(
                k.lower() == "content-security-policy" for k in (headers or {})):
            # Baseline CSP for the pages that still use inline <script>,
            # onclick= and style= (see LEGACY_PAGE_CSP). Pages that ship their
            # own strict CSP (sessions, connectors, learning, chat) keep only
            # theirs: one header, not two.
            self.send_header("Content-Security-Policy", LEGACY_PAGE_CSP)
        self.send_header("Content-Length", str(len(body)))
        # Security headers (applied to every response, audit 2026-07-16).
        self._send_security_headers()
        if headers:
            for k, v in headers.items():
                self.send_header(k, v)
        # CORS (2026-10-21, origin_guard): credentials only for the allowlisted
        # app origins; the public pricing/health GETs keep `*` without
        # credentials for the marketing site; any other origin gets nothing.
        from . import origin_guard as _og  # CORS allowlist + cross-site write guard
        for k, v in _og.cors_headers(self, path_of(getattr(self, "path", "/"))).items():
            self.send_header(k, v)
        # If the handler queued extra headers (e.g. Set-Cookie from auth), apply them
        extras = getattr(self, "_extra_headers", None)
        if extras:
            for k, v in extras.items():
                self.send_header(k, v)
            self._extra_headers = None  # reset for next request
        # Multiple Set-Cookie headers (session + CSRF): send each on its own
        # line. Headers dict can't dedupe Set-Cookie properly when there are
        # multiple values for the same name.
        cookies = getattr(self, "_pending_cookies", None)
        if cookies:
            for c in cookies:
                self.send_header("Set-Cookie", c)
            self._pending_cookies = None  # reset for next request
        self.end_headers()
        self.wfile.write(body)

    def _send_500(self, exc: Exception, context: str = "") -> None:
        """Top-level 500 handler. Logs the full traceback server-side (visible in
        the server log) and returns a generic body so raw exception text — which
        can leak file paths, SQL, or secrets — never reaches the client.
        Security: replaces the old `self._send(500, str(e).encode())` leak."""
        import time as _time
        where = context or getattr(self, "path", "?")
        if isinstance(exc, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)):
            # The client went away (a closed tab, a health check that gave up)
            # while we answered. Not a server error, and there is nobody left
            # to send a 500 to: the log used to call it one, with a traceback.
            _log.debug("client went away: %s %s: %s", self.command, where, type(exc).__name__)
            return
        err_id = format(int(_time.time() * 1000) & 0xFFFFFF, "06x")
        _log.error("[500 %s] %s %s: %s: %s", err_id, self.command, where,
                   type(exc).__name__, exc, exc_info=exc)
        from .logging_setup import report_exception
        report_exception(exc)
        self._send(
            500,
            internal_error_body(err_id),
            "application/json",
        )

    def _check_body(self) -> bool:
        """Refuse a request whose body the server cannot use.

        Three refusals, all said out loud, and all before any route sees
        the request:

        * a ``Content-Length`` that is not a number of bytes (or that is
          negative) is a broken header: a 400, because the caller
          promised a body the server cannot read;
        * a body bigger than the limit of the server is a body the
          server does not hold: a 413, because a body it is going to
          refuse must not be waited for;
        * a body that is JSON but not an object (a list, a string, a
          number, null) is not a body the routes can read: a 400, with
          the message that says what is wrong. The routes read the body
          as an object, and the shape of the body is the rule of the wire
          format: it is said here, once, and no route has to know it.

        The body is read here, once, and the routes read it again (the
        bytes are given back to them), so the guard knows what the body
        is without any route knowing that it was checked.

        A caller that promises a hundred megabytes and sends nothing used
        to keep a thread of the server busy until the socket gave up; now
        the request is refused at once, and the answer says why. The read
        of a body that fits has a deadline too: a caller that promises a
        few bytes and sends nothing is refused, not waited for.
        """
        try:
            # A path that says it takes a bigger body (a clip of a page) is
            # held to its own limit: the guard reads the body (it has to know
            # what it is), so it refuses the body that does not fit, and it
            # refuses it before reading it.
            limit = BODY_LIMIT_BY_PATH.get(path_of(self.path), MAX_BODY_BYTES)
            length = check_body_length(self.headers, max_bytes=limit)
        except InvalidContentLength as exc:
            self._send(400, error_body(str(exc)), "application/json")
            return False
        except BodyTooLarge as exc:
            self._send(413, error_body(str(exc)), "application/json")
            return False
        try:
            raw = self._read_body_bytes(length)
        except BodyError as exc:
            self._send(400, error_body(str(exc)), "application/json")
            return False
        # The routes read the body the way they always did: the bytes are
        # given back to the stream of the request.
        self.rfile = BodyReplay(raw, self.rfile)
        try:
            parse_json_object(raw)
        except BodyNotAnObject as exc:
            # The guard of the family of the 500s of December 2026: a body
            # that is not an object never reaches a route. The answer keeps
            # the shape of the answers it replaces (an error, and the flag
            # that says it did not work).
            self._send(400, error_body(str(exc), ok=False), "application/json")
            return False
        except InvalidJsonBody:
            # A body that is not JSON at all is the business of the route:
            # each route says what it needs of it (a 400, its own).
            pass
        return True

    def _read_body_bytes(self, length: int) -> bytes:
        """The bytes of the body of the request, read once.

        The length was checked before (a body bigger than the limit is
        refused without being read), so the read is bounded. A caller
        that promises bytes it never sends does not keep a thread of the
        server busy for ever: the read has a deadline, and a body that
        does not arrive in time is a bad request, said out loud.
        """
        if length <= 0:
            return b""
        connection = getattr(self, "connection", None)
        previous = None
        if connection is not None:
            try:
                previous = connection.gettimeout()
                connection.settimeout(BODY_READ_TIMEOUT)
            except OSError:  # pragma: no cover - the socket is going away
                connection = None
        try:
            return self.rfile.read(length)
        except (TimeoutError, OSError) as exc:
            raise InvalidJsonBody("the body of the request did not arrive") from exc
        finally:
            if connection is not None:
                try:
                    connection.settimeout(previous)
                except OSError:  # pragma: no cover - the socket is going away
                    pass

    def _route(self) -> None:
        path, qs = split_target(self.path)

        # The language of this request: until somebody chooses one, the
        # server speaks the language the browser asked for, so the page and
        # the server's own words (the roles, the answers) say the same thing.
        from . import i18n as _i18n
        _i18n.set_request_language(self.headers.get("Accept-Language"))

        # ── Route registry (upgrades #4/#6): registered routes (health, ...)
        # are matched here before the legacy if/elif below. Registering routes
        # in one enumerable place is what turns a "declared but unhandled"
        # endpoint — the /api/health 404 bug — into a testable assertion.
        from . import routes_meta  # noqa: F401  (import registers its routes)
        if _router.dispatch(self, self.command, path):
            return

        # ── Boardroom (2026-07-01): chairman-only section. Routed first so
        # it doesn't get shadowed by the generic `/something` patterns below.
        # The API of the Boardroom (/api/boardroom/*) answers on the route
        # registry: it lives in routes_boardroom.py now (task #36).

        def _serve_boardroom_html(name: str):
            """Serve a boardroom HTML page by filename. Returns 404 if file missing
            (so 'not yet built' becomes a clean 404, not a 500 traceback)."""
            page = static_file_for(name)
            if page is None:
                self._send(404, f"boardroom page '{name}' not built yet".encode(), "text/plain")
                return
            self._send(200, page.read_bytes(), content_type_for(page))

        if path == "/boardroom" or path == "/boardroom/" or path == "/boardroom/inbox" or path == "/boardroom/index.html":
            _serve_boardroom_html("boardroom.html"); return
        if path == "/boardroom/recap" or path == "/boardroom/recap.html":
            _serve_boardroom_html("boardroom-recap.html"); return
        if path == "/boardroom/vault" or path == "/boardroom/vault.html":
            _serve_boardroom_html("boardroom-vault.html"); return
        if path == "/boardroom/directory" or path == "/boardroom/directory.html":
            _serve_boardroom_html("boardroom-directory.html"); return
        if path == "/boardroom/portfolio" or path == "/boardroom/portfolio.html":
            _serve_boardroom_html("boardroom-portfolio.html"); return
        if path == "/boardroom/create" or path == "/boardroom/create.html":
            _serve_boardroom_html("boardroom-create.html"); return
        if path.startswith("/boardroom/ceo/") and path.endswith(".html") is False and path.count("/") == 3:
            # /boardroom/ceo/<id> → boardroom-thread.html (with id in URL so JS can pick it up)
            _serve_boardroom_html("boardroom-thread.html"); return
        if path.startswith("/boardroom/autonomy/") and path.endswith(".html") is False and path.count("/") == 3:
            # /boardroom/autonomy/<id> → boardroom-autonomy.html
            _serve_boardroom_html("boardroom-autonomy.html"); return
        # ── Discord bridge (2026-07-01) ───────────────────────────────
        # The bridges of the Holding CEO (Discord, Slack) answer on the
        # route registry: they live in routes_channels.py now (task #41).

        if path in ("/", "/index.html"):
            html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
            self._send(200, html.encode())
        elif path.endswith(".js") and (asset := static_file_for(path)) is not None:
            # The path may only read inside the static folder: a path that
            # climbs out of it ("../") is not a file of the dashboard.
            content = asset.read_text(encoding="utf-8")
            self._send(200, content.encode(), content_type_for(asset))
        elif path.startswith("/i18n/") and path.endswith(".json") and (asset := static_file_for(path)) is not None:
            content = asset.read_text(encoding="utf-8")
            self._send(200, content.encode(), content_type_for(asset),
                       headers={"Cache-Control": "public, max-age=300"})
        elif path == "/manifest.json":
            mp = (STATIC_DIR / "manifest.json").read_text(encoding="utf-8")
            self._send(200, mp.encode(), "application/manifest+json")
        elif path == "/sw.js":
            sw = (STATIC_DIR / "sw.js").read_text(encoding="utf-8")
            self._send(200, sw.encode(), content_type_for("sw.js"))
        elif path == "/tour":
            # The quick tour of the product. The first run is /wizard (and
            # /welcome, which redirects to it).
            tp = STATIC_DIR / "tour.html"
            if tp.exists():
                self._send(200, tp.read_bytes(), "text/html; charset=utf-8")
            else:
                self._send(404, b"not found", "text/plain")
        elif path == "/changelog" or path == "/changelog.html":
            self._changelog_page()
        elif path == "/api/changelog":
            self._send(200, json.dumps(_changelog_data()).encode(), "application/json")
        elif path.startswith("/note/") and not path.endswith(".html"):
            # Serve the note editor for /note/<id>
            note_path = STATIC_DIR / "note.html"
            if not note_path.exists():
                self._send(404, b"note editor not found", "text/plain"); return
            body = note_path.read_bytes()
            self._send(200, body, "text/html; charset=utf-8")
        elif path == "/note.html":
            note_path = STATIC_DIR / "note.html"
            if note_path.exists():
                self._send(200, note_path.read_bytes(), "text/html; charset=utf-8")
            else:
                self._send(404, b"not found", "text/plain")
        elif path.startswith("/icons/"):
            # Serve inline SVG icons
            self._send(404, b"not found")
        elif (page_name := static_page_for(path)) is not None:
            # /agents is not here: it is served by routes_agents.py with the
            # strict policy (the page ships no inline code).
            page = static_file_for(page_name)
            if page is not None:
                self._send(200, page.read_bytes(), content_type_for(page))
            else:
                self._send(404, b"not found", "text/plain")
        elif path == "/api/playbook":
            name = query_value(qs, "name", "")
            if not name:
                self._send(400, error_body("missing name"), "application/json")
                return
            data = db.get_playbook(name)
            if not data["entries"]:
                self._send(404, error_body("not found"), "application/json")
                return
            self._send(200, _json(data).encode(), "application/json")
        elif path == "/api/stream":
            self._unified_stream(); return
        # The brain group (the questions, the conversations, the providers,
        # the map of the brain) answers on the route registry: it lives in
        # routes_brain.py now (task #33).
        elif path == "/api/snapshot/diff":
            from . import snapshots
            d = snapshots.diff(day=query_value(qs, "day"))
            self._send(200, _json(d).encode(), "application/json")
        elif path == "/api/snapshot/weekly":
            from . import snapshots
            self._send(200, _json({"text": snapshots.render_weekly()}).encode(), "application/json")
        elif path.startswith("/api/tags/by/"):
            tag = path[len("/api/tags/by/"):]
            self._send(200, _json(db.docs_by_tag(tag)).encode(), "application/json")
        elif path == "/api/user_todos":
            self._user_todos_list()
        elif path.startswith("/api/user_todos/"):
            self._user_todo_action(path[len("/api/user_todos/"):])
        elif path == "/api/ideas":
            self._ideas_list()
        elif path == "/api/docs/create":
            self._docs_create()
        elif path == "/api/activity_feed":
            from . import db as _db
            qs = query_of(self.path)
            try: limit = query_int(qs, "limit", 50)
            except Exception: limit = 50
            self._send(200, _json(_db.recent_activity(limit=limit)).encode(), "application/json")
        elif path == "/api/calendar":
            from . import db as _db
            qs = query_of(self.path)
            from datetime import datetime
            today = datetime.now().date()
            start = int(datetime(today.year, today.month, 1).timestamp())
            end = int(datetime(today.year, today.month + 1, 1).timestamp()) if today.month < 12 else int(datetime(today.year + 1, 1, 1).timestamp())
            with _db.db() as conn:
                rows = conn.execute(
                    "SELECT id, content, project_key, due_date, status, priority, completed_at "
                    "FROM user_todos WHERE due_date >= ? AND due_date < ? "
                    "ORDER BY due_date, priority DESC, id",
                    (start, end),
                ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                if d.get("due_date"):
                    d["due_date_iso"] = datetime.fromtimestamp(d["due_date"]).strftime("%Y-%m-%d")
                out.append(d)
            self._send(200, _json({"rows": out, "month": today.strftime("%Y-%m")}).encode(), "application/json")
        elif path == "/api/approvals":
            self._approvals()
            return
        elif path == "/api/now":
            self._now()
            return
        elif path.startswith("/api/webhook/"):
            token = path[len("/api/webhook/"):]
            self._webhook_dispatch(token)
            return
        elif path == "/api/sentry/projects":
            self._sentry_projects(); return
        elif path == "/api/sentry/issues":
            self._sentry_issues(); return
        elif path == "/api/sentry/summary":
            self._sentry_summary(); return
        elif path == "/api/sentry/seed-mock":
            self._sentry_seed_mock(); return
        elif path.startswith("/api/sentry/projects/"):
            tail = path[len("/api/sentry/projects/"):]
            parts = tail.split("/")
            try: sid = int(parts[0])
            except (ValueError, IndexError):
                self._send(400, error_body("bad id"), "application/json"); return
            if len(parts) == 1:
                self._sentry_project_action(sid); return
            if len(parts) == 2 and parts[1] == "test":
                self._sentry_project_test(sid); return
            if len(parts) == 2 and parts[1] == "poll":
                self._sentry_project_poll(sid); return
            self._send(404, error_body("unknown subpath"), "application/json"); return
        elif path == "/api/cost/seed-mock":
            self._cost_seed_mock(); return
        elif path == "/api/risk":
            from .indexers import risk as risk_mod
            qs = query_of(self.path)
            project = query_value(qs, "project")
            result = risk_mod.run_assessment(project_key=project)
            self._send(200, json.dumps(result, default=str).encode(), "application/json")
            return
        # The analytics (the revenue, the GA4 properties, the Search Console
        # properties and the daily digest) answer on the route registry: they
        # live in routes_analytics.py now (task #44).
        # The settings of the app (the connections it holds and their
        # credentials) answer on the route registry: they live in
        # routes_settings.py now (task #43).
        elif path == "/api/teams":
            from . import db as _db
            qs = query_of(self.path)
            _db.seed_default_teams()
            self._send(200, _json(_db.list_teams()).encode(), "application/json")
        elif path.startswith("/api/teams/"):
            from . import db as _db
            qs = query_of(self.path)
            try: tid = int(path[len("/api/teams/"):])
            except ValueError: self._send(400, error_body("bad id"), "application/json"); return
            t = _db.get_team(tid)
            if not t: self._send(404, error_body("not found"), "application/json"); return
            self._send(200, _json(t).encode(), "application/json")
        elif path == "/api/members":
            from . import db as _db
            from . import team_chat as _team_chat
            members = _db.list_members()
            for m in members:
                m["mark"] = _team_chat.mark_for(m.get("role") or "")
            self._send(200, _json(members).encode(), "application/json")
        elif path.startswith("/api/members/"):
            from . import db as _db
            try: mid = int(path[len("/api/members/"):])
            except ValueError: self._send(400, error_body("bad id"), "application/json"); return
            m = _db.get_member(mid)
            if not m: self._send(404, error_body("not found"), "application/json"); return
            self._send(200, _json(m).encode(), "application/json")
        elif path == "/api/teams":
            from . import db as _db
            _db.seed_default_teams()
            self._send(200, _json(_db.list_teams()).encode(), "application/json")
        elif path.startswith("/api/teams/"):
            from . import db as _db
            try: tid = int(path[len("/api/teams/"):])
            except ValueError: self._send(400, error_body("bad id"), "application/json"); return
            t = _db.get_team(tid)
            if not t: self._send(404, error_body("not found"), "application/json"); return
            self._send(200, _json(t).encode(), "application/json")
        elif path == "/api/members":
            from . import db as _db
            self._send(200, _json(_db.list_members()).encode(), "application/json")
        elif path.startswith("/api/members/"):
            from . import db as _db
            try: mid = int(path[len("/api/members/"):])
            except ValueError: self._send(400, error_body("bad id"), "application/json"); return
            m = _db.get_member(mid)
            if not m: self._send(404, error_body("not found"), "application/json"); return
            self._send(200, _json(m).encode(), "application/json")
        elif path == "/api/code_todos":
            from . import db as _db
            qs = query_of(self.path)
            project = query_value(qs, "project")
            priority = query_value(qs, "priority")
            only_open = query_value(qs, "all") is None
            try: limit = query_int(qs, "limit", 200)
            except Exception: limit = 200
            rows = _db.list_code_todos(project_key=project, priority=priority,
                                       only_open=only_open, limit=limit)
            self._send(200, _json({"rows": rows, "summary": _db.code_todo_summary()}).encode(), "application/json")
        elif path == "/api/code_todos/done" and self.command == "POST":
            from . import db as _db
            try:
                payload = self._read_json()
                _db.mark_code_todo_done(int(payload["id"]), done=bool(payload.get("done", True)))
                self._send(200, b'{"ok":true}', "application/json")
            except Exception as e:
                self._send(400, error_body(str(e)), "application/json")
        elif path == "/api/decisions":
            from . import db as _db
            qs = query_of(self.path)
            project = query_value(qs, "project")
            search = query_value(qs, "q")
            try: limit = query_int(qs, "limit", 100)
            except Exception: limit = 100
            rows = _db.list_decisions(project_key=project, search=search, limit=limit)
            self._send(200, _json({"rows": rows, "summary": _db.decisions_summary()}).encode(), "application/json")
        elif path == "/api/decision":
            from . import db as _db
            try:
                payload = self._read_json()
                did = _db.create_decision(
                    project_key=payload.get("project_key"),
                    title=payload["title"],
                    context=payload.get("context", ""),
                    decision=payload["decision"],
                    consequences=payload.get("consequences"),
                    links=payload.get("links"),
                    tags=payload.get("tags"),
                )
                self._send(200, json_bytes({"id": did, "ok": True}), "application/json")
            except Exception as e:
                self._send(400, error_body(str(e)), "application/json")
        elif path.startswith("/api/decision/"):
            from . import db as _db
            try:
                did = int(path[len("/api/decision/"):])
            except ValueError:
                self._send(400, error_body("bad id"), "application/json"); return
            if self.command == "DELETE":
                ok = _db.delete_decision(did)
                self._send(200, json_bytes({"ok": ok}), "application/json")
            elif self.command == "PUT":
                try:
                    payload = self._read_json()
                    ok = _db.update_decision(did, **payload)
                    self._send(200, json_bytes({"ok": ok}), "application/json")
                except Exception as e:
                    self._send(400, error_body(str(e)), "application/json")
            else:
                d = _db.get_decision(did)
                if not d:
                    self._send(404, error_body("not found"), "application/json"); return
                self._send(200, _json(d).encode(), "application/json")
        elif path == "/api/costs":
            from . import db as _db
            qs = query_of(self.path)
            period = query_value(qs, "period")
            project = query_value(qs, "project")
            provider = query_value(qs, "provider")
            self._send(200, _json({"rows": _db.list_costs(period=period, project_key=project, provider=provider),
                                   "summary": _db.costs_summary(period=period)}).encode(), "application/json")
        elif path == "/api/cost":
            from . import db as _db
            if self.command == "POST":
                try:
                    payload = self._read_json()
                    cid = _db.add_cost(
                        provider=payload["provider"],
                        amount_cents=int(payload.get("amount_cents") or round(float(payload["amount"]) * 100)),
                        currency=payload.get("currency", "EUR"),
                        project_key=payload.get("project_key"),
                        category=payload.get("category", "infra"),
                        description=payload.get("description"),
                        period=payload.get("period"),
                    )
                    self._send(200, json_bytes({"id": cid, "ok": True}), "application/json")
                except Exception as e:
                    self._send(400, error_body(str(e)), "application/json")
            else:
                self._send(405, error_body("use POST"), "application/json")
        elif path.startswith("/api/cost/") and self.command == "DELETE":
            from . import db as _db
            try:
                cid = int(path[len("/api/cost/"):])
            except ValueError:
                self._send(400, error_body("bad id"), "application/json"); return
            ok = _db.delete_cost(cid)
            self._send(200, json_bytes({"ok": ok}), "application/json")
        elif path == "/api/templates":
            from . import db as _db
            self._send(200, _json({"rows": _db.list_templates()}).encode(), "application/json")
        elif path.startswith("/api/i18n/") and path.endswith(".json"):
            self._i18n_serve(path); return
        elif path == "/api/auth/signup":
            self._auth_signup(); return
        elif path == "/api/auth/login":
            self._auth_login(); return
        elif path == "/api/auth/logout":
            self._auth_logout(); return
        elif path == "/api/auth/me":
            self._auth_me(); return
        elif path.startswith(("/api/auth/", "/api/system/")):
            # A path of the auth or the system group that is not one of them
            # (the wrong method, a name that does not exist) is a clean JSON
            # 404: the browser reads it as JSON, not as a page of text.
            self._send(404, error_body("not found"), "application/json"); return
        elif path.startswith("/api/templates/") and path.endswith("/instantiate"):
            from . import db as _db
            if self.command != "POST":
                self._send(405, error_body("use POST"), "application/json"); return
            try:
                tail = path[len("/api/templates/"):-len("/instantiate")]
                # Either int id or "by-key/<key>"
                if tail.startswith("by-key/"):
                    tpl = _db.get_template_by_key(tail[len("by-key/"):])
                    if not tpl:
                        self._send(404, error_body("not found"), "application/json"); return
                    payload = self._read_json() if int(self.headers.get("Content-Length", 0)) > 0 else {}
                    ids = _db.instantiate_template(tpl["id"], project_key=payload.get("project_key"))
                else:
                    tid = int(tail)
                    payload = self._read_json() if int(self.headers.get("Content-Length", 0)) > 0 else {}
                    ids = _db.instantiate_template(tid, project_key=payload.get("project_key"))
                self._send(200, json_bytes({"ok": True, "ids": ids}), "application/json")
            except Exception as e:
                self._send(400, error_body(str(e)), "application/json")
        elif path == "/api/github":
            from . import db as _db
            qs = query_of(self.path)
            repo = query_value(qs, "repo")
            item_type = query_value(qs, "type")
            state = query_value(qs, "state")
            try: limit = query_int(qs, "limit", 100)
            except Exception: limit = 100
            rows = _db.list_github_items(repo=repo, item_type=item_type, state=state, limit=limit)
            self._send(200, _json({"rows": rows, "summary": _db.github_summary()}).encode(), "application/json")
        elif path == "/api/github/sync" and self.command == "POST":
            from . import db as _db
            from .indexers import github as gh
            try:
                counters = gh.run()
                self._send(200, _json({"ok": True, "counters": counters,
                                        "summary": _db.github_summary()}).encode(), "application/json")
            except Exception as e:
                self._send(500, error_body(str(e)), "application/json")
        elif path.startswith("/api/ideas/"):
            self._idea_action(path[len("/api/ideas/"):])
        elif path == "/api/graph":
            # A limit that is not a number is not a limit: the default one
            # is used (a broken parameter is not a broken server).
            try: limit = query_int(qs, "limit", 500)
            except Exception: limit = 500
            self._send(200, _json(db.build_relations(limit=limit)).encode(), "application/json")
        elif path == "/api/webhooks/status":
            from . import webhooks
            self._send(200, _json(webhooks.status()).encode(), "application/json")
        elif path == "/api/webhooks/test":
            from . import webhooks
            # The detail, so the person sees why it did not go (a webhook
            # that is not there is not the same as one that answers 404).
            results = webhooks.notify_detailed("test notification from ops-dashboard",
                                               severity="info")
            self._send(200, _json(results).encode(), "application/json")
        elif path == "/api/find/recent":
            since_q = query_value(qs, "when", "esta_semana")
            date_range = db.parse_date_range(since_q) or (0, int(time.time()))
            # A number that is not a number is not a number of documents:
            # the default one is used (a broken parameter is not a broken
            # server).
            try: n_recent = query_int(qs, "n", 30)
            except Exception: n_recent = 30
            with db.db() as conn:
                rows = conn.execute(
                    "SELECT id, source, path, title, mtime FROM documents "
                    "WHERE mtime >= ? AND mtime <= ? ORDER BY mtime DESC LIMIT ?",
                    (date_range[0], date_range[1], n_recent),
                ).fetchall()
            self._send(200, _json([dict(r) for r in rows]).encode(), "application/json")
        elif path == "/api/find":
            exact = query_value(qs, "path", "")
            if exact:
                # Exact path lookup (vault clicks): a URL-backed web clip has no
                # usable basename to search for.
                self._send(200, _json(db.documents_by_path(exact)).encode(), "application/json")
                return
            q = query_value(qs, "q", "")
            if not q:
                self._send(400, error_body("missing q"), "application/json")
                return
            # A number that is not a number is not a number of documents:
            # the default one is used (a broken parameter is not a broken
            # server).
            try: limit = query_int(qs, "n", 15)
            except Exception: limit = 15
            mode = query_value(qs, "mode", "text")   # 'text' | 'semantic' | 'hybrid'
            fuzzy = query_value(qs, "fuzzy", "1") not in ("0", "false", "")
            # Project prefix filter (e.g. ":acme verifactu")
            project_prefix, q = db.parse_project_prefix(q)
            # Date range filter (e.g. "qué hice ayer")
            date_range = db.parse_date_range(q)
            since_ts = date_range[0] if date_range else None
            until_ts = date_range[1] if date_range else None
            if mode == "semantic":
                try:
                    from . import embeddings
                    if not q and project_prefix:
                        # Just project filter, no text
                        with db.db() as conn:
                            rows = [dict(r) for r in conn.execute(
                                "SELECT id, source, path, title, mtime FROM documents "
                                "WHERE LOWER(path) LIKE ? OR LOWER(IFNULL(title, '')) LIKE ? "
                                "ORDER BY mtime DESC LIMIT ?",
                                (f"%{project_prefix}%", f"%{project_prefix}%", limit)
                            ).fetchall()]
                    else:
                        rows = embeddings.search(q, limit=limit * 2)
                        if project_prefix:
                            rows = [r for r in rows if project_prefix in r["path"].lower()
                                    or project_prefix in (r["title"] or "").lower()]
                    out = [dict(r) for r in rows[:limit]]
                    # Which engine answered, so the UI can say "semantic search is
                    # off in this build" instead of showing an empty result as
                    # if there were no matches (2026-10-23).
                    try:
                        from . import embeddings as _emb
                        engine = _emb.engine()
                    except Exception:
                        engine = "unknown"
                    self._send(200, _json(out).encode(), "application/json",
                               headers={"X-Embeddings-Engine": engine})
                    return
                except Exception as e:
                    self._send(500, error_body(str(e)), "application/json")
                    return
            if not q and project_prefix:
                # Project-only search: get all docs that mention the project alias
                with db.db() as conn:
                    raw = conn.execute(
                        "SELECT id, source, path, title, mtime, content, metadata "
                        "FROM documents ORDER BY mtime DESC LIMIT 2000"
                    ).fetchall()
                rows = []
                for r in raw:
                    if project_prefix in r["path"].lower() or project_prefix in (r["title"] or "").lower():
                        rows.append({"id": r["id"], "source": r["source"], "path": r["path"],
                                     "title": r["title"], "mtime": r["mtime"], "excerpt": "",
                                     "metadata": r["metadata"]})
                rows = rows[:limit]
            else:
                # Resolve the ':alias' to the real project and filter on
                # project_key. Matching the alias against the path afterwards
                # returned documents from any other business whose path
                # happened to contain the word. 2026-10-23.
                project_key_filter = None
                if project_prefix:
                    try:
                        from .projects import find_project
                        hit = find_project(project_prefix)
                        if hit is not None:
                            project_key_filter = hit.key
                    except Exception:
                        project_key_filter = None
                rows = db.search(q, limit=limit * 3 if fuzzy else limit, fuzzy=fuzzy,
                                 project_key=project_key_filter)
                if project_prefix and project_key_filter is None:
                    # Unknown alias: fall back to matching it in the text, which
                    # is looser but better than silently returning another
                    # project's documents.
                    rows = [r for r in rows if project_prefix in r["path"].lower()
                            or project_prefix in (r["title"] or "").lower()]
            if since_ts is not None:
                rows = [r for r in rows if r["mtime"] is not None and since_ts <= r["mtime"] <= until_ts]
            out = [dict(r) if not isinstance(r, dict) else r for r in rows[:limit]]
            self._send(200, _json(out).encode(), "application/json")
        elif path == "/api/orgchart":
            self._send(200, _json(self._orgchart()).encode(), "application/json")
        elif path == "/api/hierarchy":
            qs = query_of(self.path)
            root = query_value(qs, "root")
            root_id = int(root) if root else None
            tree = db.get_org_tree(root_id=root_id)
            tree["balance_suggestions"] = db.hierarchy_balance_suggestions()
            self._send(200, _json(tree).encode(), "application/json")
        elif path == "/api/hierarchy/balance-suggestions":
            self._send(200, _json(db.hierarchy_balance_suggestions()).encode(), "application/json")
        elif path == "/api/tasks" or (path.startswith("/api/tasks/") and re.match(r"^/api/tasks/\d+(?:/runs)?/?$", path)):
            qs = query_of(self.path)
            project = query_value(qs, "project")
            status  = (qs.get("status")  or [None])[0]
            try: limit = query_int(qs, "limit", 100)
            except Exception: limit = 100
            tail = path[len("/api/tasks"):]
            # /api/tasks/123 or /api/tasks/123/runs
            m = re.match(r"^/(\d+)(?:/(runs))?/?$", tail)
            if m:
                task_id = int(m.group(1))
                if m.group(2) == "runs":
                    self._send(200, _json(db.list_runs(task_id)).encode(), "application/json")
                else:
                    task = db.get_task(task_id)
                    if not task:
                        self._send(404, error_body("not found"), "application/json")
                        return
                    task["runs"] = db.list_runs(task_id)
                    self._send(200, _json(task).encode(), "application/json")
            else:
                rows = db.list_tasks(project_key=project, status=status, limit=limit)
                self._send(200, _json({"rows": rows, "summary": db.task_stats()}).encode(), "application/json")
        elif re.match(r"^/api/tasks/\d+/run$", path):
            # /run is POST-only (start/re-run a task). GET returns 405.
            if self.command != "POST":
                self._send(405, error_body("use POST"), "application/json")
                return
            m = re.match(r"^/api/tasks/(\d+)/run$", path)
            if m:
                from . import orchestrator
                tid = int(m.group(1))
                qs = query_of(self.path)
                sync = query_bool(qs, "sync", True)
                result = orchestrator.run_task(tid, sync=sync)
                _pe.send_result(self, result, 200 if result.get("ok") else 400, _json(result).encode())
            else:
                self._send(404, b"not found")
        elif re.match(r"^/api/tasks/\d+/stream$", path):
            self._task_stream(path)
        elif re.match(r"^/api/tasks/\d+/approve$", path):
            # /approve is POST-only.
            if self.command != "POST":
                self._send(405, error_body("use POST"), "application/json")
                return
            m = re.match(r"^/api/tasks/(\d+)/approve$", path)
            if m:
                self._approve_task_run(int(m.group(1)))
            else:
                self._send(404, b"not found")
        else:
            self._send(404, b"not found")

    # GET endpoints reachable without auth from a NON-local origin (phone/relay).
    # Localhost (the desktop webview) is always allowed. Everything else over the
    # network requires a paired-device Bearer token or a logged-in session.
    #
    # The shell of the mobile companion (task #292) is in here too: the page
    # of the phone, its stylesheet, its script and the two shared assets it
    # loads (the design system and the loader of the words). None of them
    # carries data of the app: every number the page shows comes from
    # /api/mobile/overview, which asks the caller for its token. Without
    # these a phone that paired with this machine could not open the cockpit
    # in its own browser (a browser cannot send a Bearer header with a page,
    # so the shell has to load without one).
    _PUBLIC_GET_PATHS = {
        "/api/health", "/health",
        "/mobile", "/mobile.css", "/mobile.js", "/theme.css", "/i18n.js", "/appearance.js",
    }

    def _get_allowed(self) -> bool:
        if self._is_local():
            return True
        path = path_of(self.path)
        if path in self._PUBLIC_GET_PATHS:
            return True
        return bool(self._current_user())

    def do_GET(self) -> None:
        try:
            if not self._get_allowed():
                self._send(401, error_body("authentication required"), "application/json")
                return
            # GETs with side effects get the same Origin check as writes.
            from . import origin_guard as _og  # CORS allowlist + cross-site write guard
            if not _og.guard(self, "GET", path_of(self.path)):
                return
            self._route()
        except Exception as e:
            self._send_500(e)

    def _task_stream(self, path: str) -> None:
        """Server-Sent Events stream of a task run.

        Replays the latest finished run, or waits for the current run
        (or starts a new one) and streams events until 'done'.
        """
        import json as _json
        import threading as _threading
        m = re.match(r"^/api/tasks/(\d+)/stream$", path)
        if not m:
            self._send(404, b"not found"); return
        task_id = int(m.group(1))
        task = db.get_task(task_id)
        if not task:
            self._send(404, error_body("task not found"), "application/json"); return

        # If the task has a finished run, replay it
        runs = db.list_runs(task_id, limit=1)
        if runs and runs[0]["status"] in ("done", "error", "needs_approval"):
            r = runs[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Accel-Buffering", "no")
            self._send_security_headers()
            self.end_headers()
            try:
                self.wfile.write(b"data: " + _json.dumps({
                    "type": "start",
                    "run_id": r["id"],
                    "provider": r["provider"],
                    "model": r["model"],
                    "replay": True,
                }).encode() + b"\n\n")
                tcs = []
                try: tcs = _json.loads(r.get("tool_calls") or "[]")
                except Exception: tcs = []
                for t in tcs:
                    self.wfile.write(b"data: " + _json.dumps({
                        "type": "tool_call",
                        "name": t.get("name"),
                        "args": t.get("args"),
                        "ok": t.get("ok"),
                    }).encode() + b"\n\n")
                if r.get("output_text"):
                    self.wfile.write(b"data: " + _json.dumps({
                        "type": "text", "text": r["output_text"],
                    }).encode() + b"\n\n")
                if r.get("artifact_doc_id"):
                    self.wfile.write(b"data: " + _json.dumps({
                        "type": "artifact",
                        "doc_id": r["artifact_doc_id"],
                        "path": r.get("output_path"),
                    }).encode() + b"\n\n")
                self.wfile.write(b"data: " + _json.dumps({
                    "type": "done",
                    "status": r["status"],
                    "duration_ms": r.get("duration_ms", 0),
                    "artifact_doc_id": r.get("artifact_doc_id"),
                    "output_path": r.get("output_path"),
                    "error": r.get("error"),
                }).encode() + b"\n\n")
                self.wfile.flush()
            except Exception: pass
            return

        # Otherwise: start a run and stream
        from . import orchestrator
        # Send SSE headers
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self._send_security_headers()
        self.end_headers()

        done_event = _threading.Event()
        events_buffer: list[dict] = []
        finish_lock = _threading.Lock()

        def _on_event(event: dict) -> None:
            with finish_lock:
                events_buffer.append(event)
            try:
                self.wfile.write(b"data: " + _json.dumps(event, default=str).encode() + b"\n\n")
                self.wfile.flush()
            except Exception:
                pass
            if event.get("type") == "done":
                done_event.set()

        # Run synchronously in this request thread (BaseHTTPRequestHandler is
        # already threaded, one request per thread). The handler blocks until
        # the LLM finishes, which is fine for local Ollama.
        try:
            result = orchestrator.run_task(task_id, sync=True, on_event=_on_event)
            # A refused start (already running, unknown task) emits nothing,
            # which used to leave the stream open with no explanation.
            if not result.get("ok") and not done_event.is_set():
                self.wfile.write(b"data: " + _json.dumps({
                    "type": "error",
                    "message": result.get("error") or result.get("message") or "task did not start",
                }).encode() + b"\n\n")
                self.wfile.flush()
        except Exception as e:
            try:
                self.wfile.write(b"data: " + _json.dumps({"type": "error", "message": str(e)}).encode() + b"\n\n")
                self.wfile.flush()
            except Exception: pass
        return

    def _approve_task_run(self, task_id: int) -> None:
        """Record approval of one run of this task. Does not write the artifact."""
        from . import orchestrator
        data = self._read_json()
        try:
            run_id = _optional_run_id(data.get("run_id"))
        except ValueError:
            self._send(400, _json({"ok": False, "error": "run_id must be an integer"}).encode(),
                       "application/json")
            return
        result = orchestrator.approve_run(run_id=run_id, task_id=task_id)
        status = 200 if result.get("ok") else 400
        self._send(status, _json(result).encode(), "application/json")

    def do_POST(self) -> None:
        """POST handlers."""
        path = path_of(self.path)
        # Same auth gate as do_PUT/do_DELETE — see security note there.
        # Public POSTs: signup/login.
        # Pairing POSTs skip session+CSRF but are hard-gated to localhost inside
        # their handlers (only someone at the machine can pair a new device).
        # /api/brain/providers/key answers on the route registry now
        # (routes_brain.py, task #33) but keeps its place here: the key of a
        # provider is stored by the machine itself, never from the network.
        _PUBLIC_POSTS = {"/api/auth/signup", "/api/auth/login",
                         "/api/pair/start", "/api/pair/revoke",
                         "/api/brain/providers/key", "/api/agents/create", "/api/agents/run"}
        # Agent webhooks carry their own credential: the trigger token in the
        # path identifies the trigger and nothing else is accepted. They are
        # called by external systems (server-to-server, no session, no CSRF
        # cookie), so they skip the session gate — the same posture the origin
        # guard already gives the Telegram webhooks. The token is a
        # secret, and origin_guard still refuses browser cross-site writes.
        _is_webhook = path.startswith("/api/webhook/")
        # The signed inbound webhooks (task #283) carry their own credential
        # too: the HMAC-SHA256 signature of the body, in the header
        # X-Webhook-Signature-V2, is what opens the door. They are called by
        # external services (server-to-server, no session, no CSRF cookie),
        # so they skip the session gate like the agent webhooks do. The
        # routes that read and write the webhooks (without a slug) stay
        # local-only, so only the delivery itself is reachable from outside.
        if path.startswith("/api/webhooks/inbound/"):
            _is_webhook = True
        # Cross-site / foreign-Origin writes are refused for every path, public or
        # not, loopback included (origin_guard, 2026-10-21). seed-starter is no
        # longer public: it gets the normal write gate.
        from . import origin_guard as _og  # CORS allowlist + cross-site write guard
        if not _og.guard(self, "POST", path):
            return
        # Local-first trust: loopback requests (the desktop owner at the machine)
        # may mutate without a session. Remote (LAN/relay) still needs a bearer
        # token — _is_local() returns False when X-Forwarded-For/X-Relay is set.
        if path not in _PUBLIC_POSTS and not _is_webhook and not self._is_local() and not self._current_user():
            self._send(401, error_body("authentication required"), "application/json"); return
        if path not in _PUBLIC_POSTS and not _is_webhook and not self._is_local() and not self._check_csrf():
            self._send(403, error_body("csrf token missing or invalid"), "application/json"); return
        # A body the server cannot read is refused before any route sees it.
        if not self._check_body():
            return
        try:
            path = path_of(self.path)
            # Route registry (#4/#6): registered POST routes run after the auth
            # gate above, before the legacy chain.
            from . import routes_meta  # noqa: F401  (import registers routes)
            if _router.dispatch(self, "POST", path):
                return
            # ── Agent webhooks: external systems wake an agent ────────────
            # The route used to live only in the GET chain (_route), so a
            # real POST fell through to 404 — the documented webhook in
            # AGENTS.md could never be called. Fixed 2026-10-23.
            if path.startswith("/api/webhook/"):
                token = path[len("/api/webhook/"):]
                self._webhook_dispatch(token)
                return
            # ── Per-CEO channel bindings (2026-07-16) ─────────────────────
            # The Boardroom's own endpoints (/api/boardroom/*) answer on the
            # route registry: they live in routes_boardroom.py now (task #36).
            if path.startswith("/api/approvals/"):
                m = re.match(r"^/api/approvals/(\d+)/(approve|reject)$", path)
                if m and self.command == "POST":
                    self._approval_action(int(m.group(1)))
                    return
                self._send(404, error_body("not found"), "application/json"); return
            # ── Discord bridge POST endpoints (2026-07-01) ────────────────────
            # The bridges of the Holding CEO (Discord, Slack) answer on the
            # route registry: they live in routes_channels.py now (task #41).
            if path == "/api/code_todos/done":
                from . import db as _db
                try:
                    payload = self._read_json()
                    _db.mark_code_todo_done(int(payload["id"]), done=bool(payload.get("done", True)))
                    self._send(200, b'{"ok":true}', "application/json")
                except Exception as e:
                    self._send(400, error_body(str(e)), "application/json")
            if path == "/api/backlinks/scan":
                from .indexers import backlinks
                doc_id = None
                try: payload = self._read_json()
                except Exception: payload = {}
                if payload.get("doc_id"):
                    try: doc_id = int(payload["doc_id"])
                    except Exception: pass
                result = backlinks.run(doc_id=doc_id)
                self._send(200, json.dumps(result).encode(), "application/json"); return
            if path == "/api/sentry/projects":
                self._sentry_projects(); return
            if path == "/api/sentry/seed-mock":
                self._sentry_seed_mock(); return
            if path.startswith("/api/sentry/projects/"):
                tail = path[len("/api/sentry/projects/"):]
                parts = tail.split("/")
                try: sid = int(parts[0])
                except (ValueError, IndexError):
                    self._send(400, error_body("bad id"), "application/json"); return
                if len(parts) == 2 and parts[1] == "test":
                    self._sentry_project_test(sid); return
                if len(parts) == 2 and parts[1] == "poll":
                    self._sentry_project_poll(sid); return
                self._send(404, error_body("unknown subpath"), "application/json"); return
            if path == "/api/cost/seed-mock":
                self._cost_seed_mock(); return
            if path == "/api/auth/signup":
                self._auth_signup(); return
            if path == "/api/auth/login":
                self._auth_login(); return
            if path == "/api/auth/logout":
                self._auth_logout(); return
            if path.startswith(("/api/auth/", "/api/system/")):
                # The other method of a path of the auth or the system group
                # is a clean JSON 404 (see the read chain above).
                self._send(404, error_body("not found"), "application/json"); return
            # The analytics (the revenue, the GA4 properties, the Search
            # Console properties and the daily digest) answer on the route
            # registry: they live in routes_analytics.py now (task #44).
            # The settings of the app (the connections it holds and their
            # credentials) answer on the route registry: they live in
            # routes_settings.py now (task #43).
            if path == "/api/decision":
                from . import db as _db
                try:
                    payload = self._read_json()
                    did = _db.create_decision(
                        project_key=payload.get("project_key"),
                        title=payload["title"],
                        context=payload.get("context", ""),
                        decision=payload["decision"],
                        consequences=payload.get("consequences"),
                        links=payload.get("links"),
                        tags=payload.get("tags"),
                    )
                    self._send(200, json_bytes({"id": did, "ok": True}), "application/json")
                except Exception as e:
                    self._send(400, error_body(str(e)), "application/json")
                return
            if path == "/api/cost":
                from . import db as _db
                try:
                    payload = self._read_json()
                    cents = int(payload.get("amount_cents") or round(float(payload["amount"]) * 100))
                    cid = _db.add_cost(
                        provider=payload["provider"],
                        amount_cents=cents,
                        currency=payload.get("currency", "EUR"),
                        project_key=payload.get("project_key"),
                        category=payload.get("category", "infra"),
                        description=payload.get("description"),
                        period=payload.get("period"),
                    )
                    self._send(200, json_bytes({"id": cid, "ok": True}), "application/json")
                except Exception as e:
                    self._send(400, error_body(str(e)), "application/json")
                return
            if path.startswith("/api/templates/") and path.endswith("/instantiate"):
                from . import db as _db
                try:
                    tail = path[len("/api/templates/"):-len("/instantiate")]
                    try:
                        payload = self._read_json()
                    except Exception:
                        payload = {}
                    if tail.startswith("by-key/"):
                        key = tail[len("by-key/"):]
                        ids = _db.instantiate_template(key, project_key=payload.get("project_key"))
                    else:
                        # by id - find key first
                        try: tid = int(tail)
                        except ValueError:
                            self._send(400, error_body("bad id"), "application/json"); return
                        rows = _db.list_templates()
                        tpl = next((t for t in rows if t["id"] == tid), None)
                        if not tpl:
                            self._send(404, error_body("not found"), "application/json"); return
                        ids = _db.instantiate_template(tpl["key"], project_key=payload.get("project_key"))
                    self._send(200, json_bytes({"ok": True, "ids": ids}), "application/json")
                except Exception as e:
                    self._send(400, error_body(str(e)), "application/json")
                return
            if path == "/api/github/sync":
                from . import db as _db
                from .indexers import github as gh
                try:
                    counters = gh.run()
                    self._send(200, json_bytes({"ok": True, "counters": counters,
                                                "summary": _db.github_summary()}), "application/json")
                except Exception as e:
                    self._send(500, error_body(str(e)), "application/json")
                return
            # The transcription of a recording (/api/voice/transcribe)
            # answers on the route registry: it lives in routes_media.py
            # now (task #42).
            if path == "/api/tasks":
                # Create a task + (optionally) trigger a run
                data = self._read_json()
                title = (data.get("title") or "").strip()
                prompt = (data.get("prompt") or "").strip()
                if not title or not prompt:
                    self._send(400, error_body("title and prompt are required"), "application/json")
                    return
                task_id = db.create_task(
                    project_key=(data.get("project_key") or "").strip() or None,
                    title=title,
                    prompt=prompt,
                    agent_member_id=data.get("agent_member_id"),
                    provider=data.get("provider"),
                    model=data.get("model"),
                    created_by=data.get("created_by") or "ui",
                )
                # Trigger a run by default (sync=False so the API responds fast)
                run_result = None
                if data.get("auto_run", True):
                    from . import orchestrator
                    run_result = orchestrator.run_task(task_id, sync=False)
                resp = {"ok": True, "id": task_id, "task": db.get_task(task_id)}
                if run_result:
                    resp["run"] = run_result
                self._send(200, _json(resp).encode(), "application/json")
                return
            m = re.match(r"^/api/members/(\d+)/chat$", path)
            if m:
                self._member_chat(int(m.group(1)))
                return
            if re.match(r"^/api/members/\d+/reports$", path):
                self._add_report(path)
                return
            # POST /api/tasks/<id>/run
            m = re.match(r"^/api/tasks/(\d+)/run$", path)
            if m:
                from . import orchestrator
                tid = int(m.group(1))
                try: data = self._read_json()
                except Exception: data = {}
                sync = bool(data.get("sync", False))
                result = orchestrator.run_task(tid, sync=sync)
                _pe.send_result(self, result, 200 if result.get("ok") else 400, _json(result).encode())
                return
            # POST /api/tasks/<id>/approve  (the <id> is a task_id; body may name the run)
            m = re.match(r"^/api/tasks/(\d+)/approve$", path)
            if m:
                self._approve_task_run(int(m.group(1)))
                return
            if path == "/api/tags":
                self._tags_action()
                return
            if path == "/api/user_todos":
                self._user_todos_create()
                return
            if path.startswith("/api/user_todos/"):
                self._user_todo_delete(int(path[len("/api/user_todos/"):]))
                return
            if path == "/api/ideas":
                self._ideas_create()
                return
            if path == "/api/docs/create":
                self._docs_create()
                return
            if path == "/api/teams":
                self._teams_create()
                return
            if path.startswith("/api/teams/"):
                self._team_action(path[len("/api/teams/"):])
                return
            if path == "/api/members":
                self._members_create()
                return
            if path.startswith("/api/members/"):
                self._member_action(path[len("/api/members/"):])
                return
            if path == "/api/teams":
                self._teams_create()
                return
            if path.startswith("/api/teams/"):
                self._team_action(path[len("/api/teams/"):])
                return
            if path == "/api/members":
                self._members_create()
                return
            if path.startswith("/api/members/"):
                self._member_action(path[len("/api/members/"):])
                return
            if path == "/api/teams":
                self._teams_create()
                return
            if path.startswith("/api/teams/"):
                self._team_action(path[len("/api/teams/"):])
                return
            if path == "/api/members":
                self._members_create()
                return
            if path.startswith("/api/members/"):
                self._member_action(path[len("/api/members/"):])
                return
            if path.startswith("/api/ideas/"):
                self._idea_delete(int(path[len("/api/ideas/"):]))
                return
            # /api/playbook/<key>/entry
            if not path.startswith("/api/playbook/"):
                self._send(404, b"not found")
                return
            parts = path.split("/")
            if len(parts) != 5 or parts[4] != "entry":
                self._send(404, b"not found")
                return
            key = parts[3]
            try:
                data = read_json_body(self.rfile, self.headers, max_bytes=MAX_BODY_BYTES)
            except BodyTooLarge:
                self._send(413, error_body("body too large"), "application/json")
                return
            except BodyError:
                self._send(400, error_body("bad json"), "application/json")
                return
            content = (data.get("content") or "").strip()
            if not content:
                self._send(400, error_body("content required"), "application/json")
                return
            kind = data.get("kind") or "agent_in_use"
            done = bool(data.get("done", False))
            self._add_entry(key, kind, content, done)
            self._send(200, b'{"ok":true}', "application/json")
        except Exception as e:
            self._send_500(e)

    def do_PUT(self) -> None:
        """PUT /api/playbook/<key>/entry/<id>  PUT /api/user_todos/<id>  PUT /api/ideas/<id>  PUT /api/decision/<id>  PUT /api/members/<id>  PUT /api/teams/<id>  (the agents group answers on the route registry, task #31; the MCP servers too, task #37; the settings of the app, task #43)"""
        # CRITICAL: every state-changing request must be authenticated.
        # Audit 2026-06-23 found unauthenticated PUT could rewrite any
        # team_members row (IDOR). Reject anonymous mutations globally.
        from . import origin_guard as _og  # CORS allowlist + cross-site write guard
        if not _og.guard(self, "PUT", path_of(self.path)):
            return
        if not self._is_local() and not self._current_user():
            self._send(401, error_body("authentication required"), "application/json"); return
        # CSRF check (double-submit cookie) — skipped for loopback (local owner).
        if not self._is_local() and not self._check_csrf():
            self._send(403, error_body("csrf token missing or invalid"), "application/json"); return
        # A body the server cannot read is refused before any route sees it.
        if not self._check_body():
            return
        try:
            path = path_of(self.path)
            # Route registry: registered PUT routes run after the auth gate
            # above, before the legacy chain (the same place the POST routes
            # run). The agents group (task #31) is the first one to answer a
            # PUT from here.
            from . import routes_meta  # noqa: F401  (import registers routes)
            if _router.dispatch(self, "PUT", path):
                return
            if path == "/api/docs/save":
                self._docs_save(); return
            if path == "/api/docs/rename":
                self._docs_rename(); return
            if path.startswith("/api/user_todos/"):
                self._user_todo_action(path[len("/api/user_todos/"):])
                return
            if path.startswith("/api/ideas/"):
                self._idea_action(path[len("/api/ideas/"):])
                return
            # ── Boardroom (2026-07-01): PUT autonomy
            # (/api/boardroom/autonomy/<id> answers on the route registry:
            # routes_boardroom.py, task #36.)
            if path.startswith("/api/members/"):
                # One path for every member update, so a manager change always
                # goes through the loop check in _member_action.
                try:
                    self._member_action(path[len("/api/members/"):])
                except Exception as e:
                    self._send(400, error_body(str(e)), "application/json")
                return
            if path.startswith("/api/teams/"):
                try:
                    tid = int(path[len("/api/teams/"):])
                    payload = self._read_json()
                    ok = db.update_team(tid, **payload)
                    if not ok: self._send(404, error_body("not found"), "application/json"); return
                    self._send(200, b'{"ok":true}', "application/json")
                except ValueError:
                    self._send(400, error_body("bad id"), "application/json")
                except Exception as e:
                    self._send(400, error_body(str(e)), "application/json")
                return
            if path == "/api/docs/delete":
                self._docs_delete()
                return
            if path.startswith("/api/decision/"):
                from . import db as _db
                try:
                    did = int(path[len("/api/decision/"):])
                    payload = self._read_json()
                    ok = _db.update_decision(did, **payload)
                    self._send(200, json_bytes({"ok": ok}), "application/json")
                except Exception as e:
                    self._send(400, error_body(str(e)), "application/json")
                return
            if not path.startswith("/api/playbook/"):
                self._send(404, b"not found")
                return
            parts = path.split("/")
            if len(parts) != 6 or parts[4] != "entry":
                self._send(404, b"not found")
                return
            key, entry_id = parts[3], int(parts[5])
            try:
                data = read_json_body(self.rfile, self.headers, max_bytes=MAX_BODY_BYTES)
            except BodyTooLarge:
                self._send(413, error_body("body too large"), "application/json")
                return
            except BodyError:
                self._send(400, error_body("bad json"), "application/json")
                return
            self._update_entry(key, entry_id, data)
            self._send(200, b'{"ok":true}', "application/json")
        except Exception as e:
            self._send_500(e)

    def _orgchart(self) -> dict:
        """Return the agent org chart: projects → teams → members + cross-links.

        Layout:
          {
            stats: {total_projects, total_teams, total_members, humans, ai, systems, active, paused, avg_workload},
            projects: [
              {
                key, name, color,
                teams: [
                  {id, name, key, type, icon, member_count, members: [...]},
                ],
              },
            ],
            orphans: { teams: [...], members: [...] },  // teams/members not in any project
          }
        """
        from . import projects as proj_registry
        # Index all members by team
        all_teams = db.list_teams()
        members_by_team: dict[int, list[dict]] = {}
        for t in all_teams:
            members_by_team[t["id"]] = db.list_members(team_id=t["id"])

        # Map each team to a project via team.key (teams seeded as example-team, acme, etc.)
        # If a team key matches a project, attach; otherwise it goes to "orphans".
        proj_by_key = {p.key: p for p in proj_registry.PROJECTS}
        teams_per_project: dict[str, list[dict]] = {}
        orphan_teams: list[dict] = []
        for t in all_teams:
            enriched = dict(t)
            enriched["members"] = members_by_team.get(t["id"], [])
            proj = proj_by_key.get(t["key"])
            if proj:
                teams_per_project.setdefault(proj.key, []).append(enriched)
            else:
                orphan_teams.append(enriched)

        # Build the projects list
        projects_out = []
        for p in proj_registry.PROJECTS:
            teams = teams_per_project.get(p.key, [])
            member_count = sum(len(t["members"]) for t in teams)
            projects_out.append({
                "key": p.key,
                "name": p.name,
                "color": getattr(p, "color", "cyan"),
                "team_count": len(teams),
                "member_count": member_count,
                "teams": teams,
            })

        # Stats
        all_members = [m for ms in members_by_team.values() for m in ms]
        humans    = [m for m in all_members if m["type"] == "human"]
        ai_agents = [m for m in all_members if m["type"] == "ai_agent"]
        systems   = [m for m in all_members if m["type"] == "system"]
        active    = [m for m in all_members if m.get("status") == "active"]
        paused    = [m for m in all_members if m.get("status") == "paused"]
        workloads = [m.get("workload") or 0 for m in all_members]
        avg_wl    = sum(workloads) / len(workloads) if workloads else 0
        max_wl    = max(workloads) if workloads else 0
        return {
            "stats": {
                "total_projects": len(proj_registry.PROJECTS),
                "total_teams": len(all_teams),
                "total_members": len(all_members),
                "humans": len(humans),
                "ai_agents": len(ai_agents),
                "systems": len(systems),
                "active": len(active),
                "paused": len(paused),
                "avg_workload": round(avg_wl, 1),
                "max_workload": max_wl,
            },
            "projects": projects_out,
            "orphans": {"teams": orphan_teams, "members": []},
        }

    def do_PATCH(self) -> None:
        """PATCH /api/leads/<id> — change one row and leave the rest alone.

        The Mini-CRM (the prospects of /leads) answers its changes here:
        a PATCH is a write like a POST, a PUT or a DELETE, so it goes
        through the same gate (the origin guard, the session and the CSRF
        token) before the route registry is asked.
        """
        # Same auth gate as do_PUT — loopback (local owner) bypasses; remote needs bearer.
        from . import origin_guard as _og  # CORS allowlist + cross-site write guard
        if not _og.guard(self, "PATCH", path_of(self.path)):
            return
        if not self._is_local() and not self._current_user():
            self._send(401, error_body("authentication required"), "application/json"); return
        if not self._is_local() and not self._check_csrf():
            self._send(403, error_body("csrf token missing or invalid"), "application/json"); return
        # A body the server cannot read is refused before any route sees it.
        if not self._check_body():
            return
        try:
            path = path_of(self.path)
            # Route registry: the registered PATCH routes run after the auth
            # gate above, before the legacy chain (the same place the other
            # methods run).
            from . import routes_meta  # noqa: F401  (import registers routes)
            if _router.dispatch(self, "PATCH", path):
                return
            self._send(404, error_body("not found"), "application/json")
        except Exception as e:
            self._send(500, error_body(str(e)), "application/json")

    def do_DELETE(self) -> None:
        """DELETE /api/user_todos/<id>  DELETE /api/ideas/<id>  DELETE /api/decision/<id>  DELETE /api/cost/<id>  DELETE /api/members/<id>  DELETE /api/teams/<id>  DELETE /api/revenue/sources/<id>  DELETE /api/ga/sites/<id>  (the agents group answers on the route registry, task #31; the MCP servers too, task #37; the settings of the app, task #43; the analytics, task #44)"""
        # Same auth gate as do_PUT — loopback (local owner) bypasses; remote needs bearer.
        from . import origin_guard as _og  # CORS allowlist + cross-site write guard
        if not _og.guard(self, "DELETE", path_of(self.path)):
            return
        if not self._is_local() and not self._current_user():
            self._send(401, error_body("authentication required"), "application/json"); return
        if not self._is_local() and not self._check_csrf():
            self._send(403, error_body("csrf token missing or invalid"), "application/json"); return
        # A body the server cannot read is refused before any route sees it.
        if not self._check_body():
            return
        try:
            path = path_of(self.path)
            # Per-CEO channel bindings (2026-07-16):
            # DELETE /api/boardroom/ceo/<id>/channels/<channel_id> answers on
            # the route registry (routes_boardroom.py, task #36).
            # The settings of the app (the connections it holds and their
            # credentials) answer on the route registry too: they live in
            # routes_settings.py now (task #43).
            # The analytics (the revenue, the GA4 properties, the Search
            # Console properties and the daily digest) answer on the route
            # registry too: they live in routes_analytics.py now (task #44).
            if path.startswith("/api/sentry/projects/"):
                tail = path[len("/api/sentry/projects/"):].split("/")
                try: sid = int(tail[0])
                except (ValueError, IndexError):
                    self._send(400, error_body("bad id"), "application/json"); return
                self._sentry_project_action(sid); return
            if path.startswith("/api/user_todos/"):
                self._user_todo_delete(int(path[len("/api/user_todos/"):]))
                return
            if path.startswith("/api/ideas/"):
                self._idea_delete(int(path[len("/api/ideas/"):]))
                return
            if path.startswith("/api/members/"):
                try:
                    mid = int(path[len("/api/members/"):])
                    ok = db.delete_member(mid)
                    if not ok: self._send(404, error_body("not found"), "application/json"); return
                    self._send(200, b'{"ok":true}', "application/json")
                except ValueError:
                    self._send(400, error_body("bad id"), "application/json")
                return
            if path.startswith("/api/teams/"):
                try:
                    tid = int(path[len("/api/teams/"):])
                    ok = db.delete_team(tid)
                    if not ok: self._send(404, error_body("not found"), "application/json"); return
                    self._send(200, b'{"ok":true}', "application/json")
                except ValueError:
                    self._send(400, error_body("bad id"), "application/json")
                return
            if path.startswith("/api/decision/"):
                from . import db as _db
                try:
                    did = int(path[len("/api/decision/"):])
                    ok = _db.delete_decision(did)
                    self._send(200, json_bytes({"ok": ok}), "application/json")
                except Exception as e:
                    self._send(400, error_body(str(e)), "application/json")
                return
            if path.startswith("/api/cost/"):
                from . import db as _db
                try:
                    cid = int(path[len("/api/cost/"):])
                    ok = _db.delete_cost(cid)
                    self._send(200, json_bytes({"ok": ok}), "application/json")
                except Exception as e:
                    self._send(400, error_body(str(e)), "application/json")
                return
            # Registered DELETE routes (media assets, 2026-10-23). The legacy
            # chain above still answers everything it already handled.
            if _router.dispatch(self, "DELETE", path):
                return
            self._send(404, error_body("not found"), "application/json")
        except Exception as e:
            self._send(500, error_body(str(e)), "application/json")

    def _tags_action(self) -> None:
        """POST /api/tags  body: {doc_id, tag, action: 'add'|'remove'}"""
        try:
            data = read_json_body(self.rfile, self.headers, max_bytes=MAX_BODY_BYTES)
        except BodyTooLarge:
            self._send(413, error_body("body too large"), "application/json")
            return
        except BodyError:
            self._send(400, error_body("bad json"), "application/json")
            return
        doc_id = data.get("doc_id")
        tag = (data.get("tag") or "").strip()
        action = data.get("action", "add")
        if not doc_id or not tag:
            self._send(400, error_body("doc_id and tag required"), "application/json")
            return
        if action == "remove":
            db.remove_tag(int(doc_id), tag)
        else:
            db.add_tag(int(doc_id), tag)
        self._send(200, _json({"ok": True, "tags": db.tags_for_doc(int(doc_id))}).encode(), "application/json")

    # ---- docs (files) handlers ----
    # These power the manual editing of indexed documents from the Files view.
    # Auth gate is the global do_POST/do_PUT/do_DELETE one — see notes there.

    def _docs_create(self) -> None:
        """POST /api/docs/create  body: {source, path, title, content}
        Creates a new indexed document. Returns {ok, id}."""
        try:
            data = self._read_json()
        except Exception:
            self._send(400, error_body("bad json"), "application/json"); return
        source = (data.get("source") or "").strip()
        path = (data.get("path") or "").strip()
        title = (data.get("title") or "").strip() or None
        content = data.get("content") or ""
        if not source or not path:
            self._send(400, error_body("source and path required"), "application/json"); return
        try:
            new_id = db.create_document(source=source, path=path, title=title, content=content)
        except Exception as e:
            self._send(400, _json({"error": str(e)}).encode(), "application/json"); return
        self._send(200, _json({"ok": True, "id": new_id}).encode(), "application/json")

    def _docs_save(self) -> None:
        """PUT /api/docs/save  body: {doc_id, content}
        Updates an existing document's content. Returns {ok, mtime}."""
        try:
            data = self._read_json()
        except Exception:
            self._send(400, error_body("bad json"), "application/json"); return
        doc_id = data.get("doc_id")
        content = data.get("content") or ""
        if not doc_id:
            self._send(400, error_body("doc_id required"), "application/json"); return
        ok = db.update_document_content(int(doc_id), content)
        if not ok:
            self._send(404, error_body("not found"), "application/json"); return
        # Touch indexed_at via rename trick would be cleaner, but update_document_content
        # already sets indexed_at to now(), so the next indexer run will skip this file
        # (mtime unchanged). That's fine: re-running the indexer will reload content
        # from disk and re-upsert.
        self._send(200, _json({"ok": True}).encode(), "application/json")

    def _docs_rename(self) -> None:
        """PUT /api/docs/rename  body: {doc_id, title?, path?, source?}
        Updates title and/or path (move between projects by changing source).
        Returns {ok}."""
        try:
            data = self._read_json()
        except Exception:
            self._send(400, error_body("bad json"), "application/json"); return
        doc_id = data.get("doc_id")
        if not doc_id:
            self._send(400, error_body("doc_id required"), "application/json"); return
        ok = db.rename_document(
            int(doc_id),
            title=data.get("title"),
            path=data.get("path"),
        )
        if not ok:
            self._send(404, error_body("not found or no change"), "application/json"); return
        self._send(200, _json({"ok": True}).encode(), "application/json")

    def _docs_delete(self) -> None:
        """DELETE /api/docs/delete  body: {doc_id}  (in query string)
        Removes the document from the index. The original file on disk is NOT
        touched — only the indexed row. This is intentional: index = cache."""
        qs = query_of(self.path)
        try:
            doc_id = query_int(qs, "doc_id", 0)
        except Exception:
            self._send(400, error_body("bad doc_id"), "application/json"); return
        ok = db.delete_document(doc_id)
        if not ok:
            self._send(404, error_body("not found"), "application/json"); return
        self._send(200, _json({"ok": True}).encode(), "application/json")

    # ---- user_todos handlers ----

    def _read_json(self) -> dict:
        """The JSON of the body of the request, or an empty object.

        A body that is not JSON is not a failure of the server: the
        routes that need a field of it say what is missing (a 400). The
        reading of the body itself is the rule of
        ``ops_dashboard/server_http.py``.
        """
        try:
            return read_json_body(self.rfile, self.headers)
        except BodyError:
            return {}

    # ============================================================
    # Auth
    # ============================================================

    def _session_token(self) -> str | None:
        """Extract session token from Cookie header (format: ops_session=<token>)."""
        return session_token(self.headers.get("Cookie", "") or "")

    def _bearer_token(self) -> str | None:
        return bearer_token(self.headers.get("Authorization", "") or "")

    def _current_user(self) -> dict | None:
        """Resolve the caller from (a) a paired-device Bearer token, or
        (b) a session cookie. Returns a user dict, a synthetic device dict, or None."""
        # (a) Mobile / API client: paired device bearer token
        raw = self._bearer_token()
        if raw:
            dev = db.get_device_token(raw)
            if dev:
                try: db.touch_device_token(raw)
                except Exception: pass
                uid = dev.get("user_id")
                if uid:
                    u = db.get_user(uid)
                    if u: return u
                # Single-user local install: no user row — return a device principal
                return {"id": None, "device": True, "name": dev.get("name") or "device"}
            return None
        # (b) Browser session cookie
        tok = self._session_token()
        if not tok:
            return None
        sess = db.get_session(tok)
        if not sess:
            return None
        return db.get_user(sess["user_id"])

    def parse_request(self) -> bool:
        """Stdlib hook run before every do_* method (also OPTIONS): reject
        loopback requests whose Host is not this server (DNS rebinding; see
        host_guard), then, inside the desktop app, require the per-launch app
        cookie on browser-engine loopback requests (see app_token_guard)."""
        if not super().parse_request():
            return False
        from . import app_token_guard, host_guard
        return host_guard.check(self) and app_token_guard.check(self)

    def _is_local(self) -> bool:
        """True if the request comes from the same machine (loopback).

        NOTE: when a relay is added (step 2), the relay must forward an
        X-Forwarded-For/Origin so we DON'T treat relayed traffic as local."""
        return is_local_request(
            self.client_address,
            forwarded_for=self.headers.get("X-Forwarded-For") or "",
            relay=self.headers.get("X-Relay") or "",
        )

    def _peer_is_loopback(self) -> bool:
        """True when the request came from THIS machine (socket address only).

        ``_is_local()`` also refuses to call a request local when it carries
        X-Forwarded-For/X-Relay: a relay forwards somebody else's request, so
        the header is a reason to distrust the request. For "may this request
        create an account" the opposite reading is the right one: the question
        is whether the PEER is this machine, and a header cannot answer it --
        anybody on the LAN can send any header it likes. So this looks at the
        socket address only. 2026-11-09.
        """
        return peer_is_loopback(self.client_address)

    # ── Boardroom (2026-07-01) handlers ─────────────────────────────────
    # The Boardroom's own endpoints (/api/boardroom/*) answer on the route
    # registry: they live in routes_boardroom.py now (task #36).

    def _set_session_cookie(self, token: str, *, max_age_days: int = 30) -> None:
        """Add Set-Cookie headers to the next response. Call BEFORE self._send.

        Audit 2026-06-23: also issue a CSRF token (double-submit cookie pattern).
        The CSRF cookie is HttpOnly=False so JS can read it and send it back in
        X-CSRF-Token header. The session cookie remains HttpOnly for XSS protection.

        Uses _pending_cookies list (not dict) so multiple Set-Cookie headers
        can coexist in one response — previously both cookies collapsed onto
        the same key in _extra_headers and only the last survived.
        """
        max_age = max_age_days * 86400
        if not hasattr(self, "_pending_cookies"):
            self._pending_cookies = []
        # Session cookie (HttpOnly, not readable by JS)
        self._pending_cookies.append(
            f"{SESSION_COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={max_age}"
        )
        # CSRF token (NOT HttpOnly, so JS can echo it back; tied to session in-memory)
        csrf = issue_csrf_token(token, _CSRF_TOKENS)
        self._pending_cookies.append(
            f"{CSRF_COOKIE}={csrf}; Path=/; SameSite=Lax; Max-Age={max_age}"
        )

    def _check_csrf(self) -> bool:
        """Validate CSRF token for state-changing requests.

        Double-submit cookie pattern: client must send the same token both as
        a cookie (ops_csrf, set by us, readable by JS) and as a request header
        (X-CSRF-Token). If they match AND the token is bound to the current
        session, the request is allowed. This protects against CSRF attacks
        because an attacker on a different origin can't read our cookie value.

        Exceptions (no CSRF needed):
          - GET / HEAD / OPTIONS (read-only or preflight)
          - requests authenticated by Authorization header (API clients)

        The rule itself lives in ``ops_dashboard/server_auth.py`` now.
        """
        # Audit 2026-06-23 fix: was only checking for POST, which meant PUT
        # and DELETE requests always passed CSRF (security hole).
        return csrf_valid(
            self.command,
            cookie_header=self.headers.get("Cookie", "") or "",
            csrf_header=self.headers.get(CSRF_HEADER, "") or "",
            authorization=self.headers.get("Authorization", "") or "",
            tokens=_CSRF_TOKENS,
        )

    def _get_cookie(self, name: str, default: str = "") -> str:
        """Extract a single cookie value from the Cookie header."""
        return cookie_value(self.headers.get("Cookie", "") or "", name, default)

    def _clear_session_cookie(self) -> None:
        if not hasattr(self, "_pending_cookies"):
            self._pending_cookies = []
        # Clear both cookies
        self._pending_cookies.append(
            "ops_session=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"
        )
        self._pending_cookies.append(
            "ops_csrf=; Path=/; SameSite=Lax; Max-Age=0"
        )
        # Invalidate any bound CSRF tokens for this session
        session = self._session_token()
        if session:
            forget_csrf_token(session, _CSRF_TOKENS)

    def _clear_session_cookie(self) -> None:
        if not hasattr(self, "_extra_headers"):
            self._extra_headers = {}
        self._extra_headers["Set-Cookie"] = (
            "ops_session=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"
        )

    def _auth_body(self) -> tuple[dict, str | None]:
        """The body of an auth request, as an object of strings.

        A body that is not JSON reads as an empty body (the fields the
        request asks for are missing, and the answer says so). A body that
        is JSON but not an object — a list, a text, a number, ``null`` — and
        a field that is not a string are a 400 and never an exception: the
        sign-in page must not answer with the traceback of the server.

        Returns ``(fields, problem)``: the fields of the body, and the
        reason the body cannot be read (None when it can).
        """
        try:
            data = self._read_json()
        except Exception:
            data = {}
        if not isinstance(data, dict):
            return {}, "body must be a JSON object"
        fields: dict = {}
        for key in ("email", "password", "name", "locale"):
            value = data.get(key)
            if value is None:
                continue
            if not isinstance(value, str):
                return {}, f"{key} must be a string"
            fields[key] = value
        return fields, None

    def _auth_signup(self) -> None:
        """POST /api/auth/signup — create account, start session.

        Only the machine itself may create an account. The desktop app serves
        the LAN/Tailscale now (the companion iPhone app pairs over the
        network), and account creation was the one door with no lock on it: a
        stranger who could reach the port could sign up and then read and
        write the whole dashboard. The phone does not need this -- it pairs
        with a QR and carries a device token. 2026-11-09.
        """
        if self.command != "POST":
            self._send(405, error_body("method not allowed"), "application/json"); return
        if not self._peer_is_loopback():
            self._send(403, error_body("account creation is only allowed on the machine that runs ConductLoop"), "application/json"); return
        data, problem = self._auth_body()
        if problem:
            self._send(400, error_body(problem), "application/json"); return
        email = (data.get("email") or "").strip().lower()
        password = data.get("password") or ""
        name = (data.get("name") or "").strip() or email.split("@")[0]
        locale = data.get("locale") or "en"
        if not email or "@" not in email:
            self._send(400, error_body("invalid email"), "application/json"); return
        if len(password) < 8:
            self._send(400, error_body("password too short (min 8 chars)"), "application/json"); return
        existing = db.get_user_by_email(email)
        if existing:
            self._send(409, error_body("email already registered"), "application/json"); return
        user = db.create_user(email=email, password=password, name=name, locale=locale, email_verified=False)
        if not user:
            self._send(500, error_body("could not create user"), "application/json"); return
        # Issue session
        token = db.create_session(user["id"], ip=self.client_address[0] if self.client_address else None,
                                  user_agent=(self.headers.get("User-Agent") or "")[:200])
        self._set_session_cookie(token)
        db.update_user(user["id"], last_login_at=int(time.time()))
        body = json.dumps({"ok": True, "user": {"id": user["id"], "email": user["email"], "name": user["name"], "locale": user["locale"]}}, default=str).encode()
        self._send(200, body, "application/json")

    def _auth_login(self) -> None:
        """POST /api/auth/login — verify password, issue session.

        Audit 2026-06-23: added in-memory rate limiting — max 5 failed
        attempts per IP per 5 minutes (sliding window). After the limit,
        requests are rejected with 429 even for valid credentials to
        slow down brute-force scans. Counter clears on success.
        """
        if self.command != "POST":
            self._send(405, error_body("method not allowed"), "application/json"); return
        # Rate limit check by client IP
        client_ip = (self.client_address[0] if self.client_address else "unknown")
        now = time.time()
        window = _LOGIN_FAILS.get(client_ip, [])
        # Drop entries older than 5 minutes
        window = [t for t in window if now - t < 300]
        if len(window) >= 5:
            self._send(429, error_body("too many login attempts, try again in 5 minutes"), "application/json"); return
        data, problem = self._auth_body()
        if problem:
            self._send(400, error_body(problem), "application/json"); return
        email = (data.get("email") or "").strip().lower()
        password = data.get("password") or ""
        if not email or not password:
            self._send(400, error_body("email and password required"), "application/json"); return
        user = db.get_user_by_email(email)
        if not user or not db.verify_password(user, password):
            window.append(now)
            _LOGIN_FAILS[client_ip] = window
            self._send(401, error_body("invalid credentials"), "application/json"); return
        # Success: clear the failure window for this IP
        _LOGIN_FAILS.pop(client_ip, None)
        token = db.create_session(user["id"], ip=client_ip,
                                  user_agent=(self.headers.get("User-Agent") or "")[:200])
        self._set_session_cookie(token)
        db.update_user(user["id"], last_login_at=int(time.time()))
        body = json.dumps({"ok": True, "user": {"id": user["id"], "email": user["email"], "name": user["name"], "locale": user["locale"]}}, default=str).encode()
        self._send(200, body, "application/json")

    def _auth_logout(self) -> None:
        """POST /api/auth/logout — kill session."""
        if self.command != "POST":
            self._send(405, error_body("method not allowed"), "application/json"); return
        tok = self._session_token()
        if tok:
            db.delete_session(tok)
        self._clear_session_cookie()
        self._send(200, b'{"ok":true}', "application/json")

    def _auth_me(self) -> None:
        """GET /api/auth/me — current user (or null if not logged in)."""
        if self.command != "GET":
            self._send(405, error_body("method not allowed"), "application/json"); return
        user = self._current_user()
        if not user:
            self._send(200, json_bytes({"user": None}), "application/json"); return
        body = json.dumps({
            "user": {"id": user["id"], "email": user["email"], "name": user["name"], "locale": user.get("locale") or "en"},
        }, default=str).encode()
        self._send(200, body, "application/json")

    # The transcription of a recording (/api/voice/transcribe) answers on
    # the route registry: it lives in routes_media.py now (task #42).

    def _user_todos_list(self) -> None:
        qs = query_of(self.path)
        status = query_value(qs, "status", "open")
        project = query_value(qs, "project")
        assignee = query_value(qs, "assignee")
        try: limit = query_int(qs, "limit", 200)
        except Exception: limit = 200
        if assignee:
            with db.db() as conn:
                rows = [dict(r) for r in conn.execute(
                    "SELECT * FROM user_todos WHERE status = ? AND assignee_id = ? ORDER BY priority DESC, created_at DESC LIMIT ?",
                    (status, int(assignee), limit),
                ).fetchall()]
        else:
            rows = db.list_user_todos(status=status, project_key=project, limit=limit)
        self._send(200, _json({"rows": rows, "summary": db.user_todo_summary()}).encode(), "application/json")

    def _user_todo_action(self, tail: str) -> None:
        try:
            todo_id = int(tail)
        except ValueError:
            self._send(400, error_body("bad id"), "application/json")
            return
        data = self._read_json()
        ok = db.update_user_todo(todo_id, **data)
        if not ok:
            self._send(404, error_body("not found"), "application/json")
            return
        try: db.recompute_member_workload()
        except Exception: pass
        self._send(200, _json({"ok": True, "id": todo_id}).encode(), "application/json")

    def _user_todos_create(self) -> None:
        data = self._read_json()
        content = (data.get("content") or "").strip()
        if not content:
            self._send(400, error_body("content required"), "application/json")
            return
        # due_date can be YYYY-MM-DD or unix timestamp
        due = data.get("due_date")
        if due and isinstance(due, str):
            try:
                from datetime import datetime
                due = int(datetime.strptime(due, "%Y-%m-%d").timestamp())
            except Exception: due = None
        new_id = db.add_user_todo(
            content=content,
            project_key=data.get("project_key"),
            tags=data.get("tags") or [],
            priority=(int(data["priority"]) if data.get("priority") is not None and str(data["priority"]).lstrip("-").isdigit() else 0),
            due_date=due,
            assignee_id=data.get("assignee_id"),
        )
        db.add_activity("todo_added", content[:100], data.get("project_key"))
        try: db.recompute_member_workload()
        except Exception: pass
        self._send(200, _json({"ok": True, "id": new_id}).encode(), "application/json")

    def _user_todo_delete(self, todo_id: int) -> None:
        ok = db.delete_user_todo(todo_id)
        if not ok:
            self._send(404, error_body("not found"), "application/json")
            return
        self._send(200, b'{"ok": true}', "application/json")

    # ---- ideas handlers ----

    def _ideas_list(self) -> None:
        qs = query_of(self.path)
        status = query_value(qs, "status")
        project = query_value(qs, "project")
        try: limit = query_int(qs, "limit", 200)
        except Exception: limit = 200
        rows = db.list_ideas(status=status, project_key=project, limit=limit)
        self._send(200, _json({"rows": rows, "summary": db.idea_summary()}).encode(), "application/json")

    def _idea_action(self, tail: str) -> None:
        try:
            idea_id = int(tail)
        except ValueError:
            self._send(400, error_body("bad id"), "application/json")
            return
        data = self._read_json()
        ok = db.update_idea(idea_id, **data)
        if not ok:
            self._send(404, error_body("not found"), "application/json")
            return
        self._send(200, _json({"ok": True, "id": idea_id}).encode(), "application/json")

    def _ideas_create(self) -> None:
        data = self._read_json()
        content = (data.get("content") or "").strip()
        if not content:
            self._send(400, error_body("content required"), "application/json")
            return
        new_id = db.add_idea(
            content=content,
            project_key=data.get("project_key"),
            tags=data.get("tags") or [],
        )
        self._send(200, _json({"ok": True, "id": new_id}).encode(), "application/json")

    def _idea_delete(self, idea_id: int) -> None:
        ok = db.delete_idea(idea_id)
        if not ok:
            self._send(404, error_body("not found"), "application/json")
            return
        self._send(200, b'{"ok": true}', "application/json")

    def _teams_create(self) -> None:
        data = self._read_json()
        key = (data.get("key") or "").strip()
        name = (data.get("name") or "").strip()
        if not key or not name:
            self._send(400, error_body("key and name required"), "application/json")
            return
        new_id = db.create_team(
            key=key, name=name, description=data.get("description"),
            type=data.get("type", "mixed"), color=data.get("color"), icon=data.get("icon"),
        )
        self._send(200, _json({"ok": True, "id": new_id}).encode(), "application/json")

    def _team_action(self, tail: str) -> None:
        try: tid = int(tail)
        except ValueError: self._send(400, error_body("bad id"), "application/json"); return
        if self.command == "PUT":
            data = self._read_json()
            if not db.update_team(tid, **data): self._send(404, error_body("not found"), "application/json"); return
            self._send(200, b'{"ok": true}', "application/json")
        elif self.command == "DELETE":
            if not db.delete_team(tid): self._send(404, error_body("not found"), "application/json"); return
            self._send(200, b'{"ok": true}', "application/json")

    def _members_create(self) -> None:
        data = self._read_json()
        team_id = data.get("team_id")
        name = (data.get("name") or "").strip()
        if not team_id or not name:
            self._send(400, error_body("team_id and name required"), "application/json")
            return
        # The new agent may report to somebody from the start: the form for a
        # new agent asks for it (prompt-minimax-2026-11-15 P1-1).
        manager = data.get("manager_id")
        if manager in (None, ""):
            manager = None
        else:
            try:
                manager = int(manager)
            except (TypeError, ValueError):
                self._send(400, error_body("bad manager_id"), "application/json")
                return
            if not db.get_member(manager):
                self._send(400, error_body("manager not found"), "application/json")
                return
        new_id = db.add_member(
            team_id=int(team_id), name=name, type=data.get("type", "human"),
            role=data.get("role"), status=data.get("status", "active"),
            contact=data.get("contact"), capabilities=data.get("capabilities"),
            model=data.get("model"), notes=data.get("notes"),
            manager_id=manager,
        )
        self._send(200, _json({"ok": True, "id": new_id}).encode(), "application/json")

    def _member_action(self, tail: str) -> None:
        try: mid = int(tail)
        except ValueError: self._send(400, error_body("bad id"), "application/json"); return
        if self.command == "PUT":
            data = self._read_json()
            if not db.get_member(mid): self._send(404, error_body("not found"), "application/json"); return
            # A new manager goes through the loop check: dragging a manager onto
            # someone in its own branch used to write A→B→A, and the tree lost both.
            if "manager_id" in data:
                mgr = data.pop("manager_id")
                try:
                    mgr = None if mgr in (None, "") else int(mgr)
                except (TypeError, ValueError):
                    self._send(400, error_body("bad manager_id"), "application/json"); return
                if mgr is not None and not db.get_member(mgr):
                    self._send(400, error_body("manager not found"), "application/json"); return
                if not db.set_member_manager(mid, mgr):
                    self._send(409, error_body("that would make a loop"), "application/json"); return
            if data and not db.update_member(mid, **data):
                self._send(404, error_body("not found"), "application/json"); return
            self._send(200, b'{"ok": true}', "application/json")
        elif self.command == "DELETE":
            if not db.delete_member(mid): self._send(404, error_body("not found"), "application/json"); return
            self._send(200, b'{"ok": true}', "application/json")

    def _member_chat(self, member_id: int) -> None:
        """Chat with a team member (the agent). Uses brain.ask() with a
        member-specific system prompt. Optionally streams via SSE if the
        request has ?stream=1.
        """
        member = db.get_member(member_id) if hasattr(db, "get_member") else None
        if not member:
            # Fallback: get from list_members
            with db.db() as conn:
                row = conn.execute("SELECT * FROM team_members WHERE id = ?", (member_id,)).fetchone()
            if not row:
                self._send(404, error_body("member not found"), "application/json"); return
            member = dict(row)
        data = self._read_json()
        message = (data.get("message") or "").strip()
        if not message:
            self._send(400, error_body("message is required"), "application/json"); return
        from . import brain as brain_mod

        # Build the agent's system prompt
        level = member.get("level") or "agent"
        role  = member.get("role")  or "agent"
        name  = member.get("name")  or "Agent"
        caps  = member.get("capabilities") or ""
        model = member.get("model")
        chain = db.get_member_chain(member_id)  # [self, parent, grandparent, ...]
        chain_str = " → ".join(m.get("name") for m in chain) or name

        owner = os.environ.get("OPS_OWNER_NAME", "the operator")
        system_prompt = (
            f"You are {name}, role={role}, level={level} in {owner}'s ops organization.\n"
            f"Reporting chain (self → top): {chain_str}\n"
            f"Capabilities: {caps or '(none specified)'}\n"
            f"Model: {model or 'auto'}\n"
            f"\n"
            f"You are chatting directly with {owner}. Be concise, opinionated, and "
            f"action-oriented. Reference the org structure when relevant ('I'll loop "
            f"in my director' or 'this should go through Marketing'). If the user "
            f"asks you to do something outside your capabilities, say so and suggest "
            f"who in the org should handle it. Today's date: "
            f"{__import__('time').strftime('%Y-%m-%d')}"
        )

        qs = query_of(self.path)
        stream = query_value(qs, "stream", "0") in ("1", "true")

        # Persist the conversation + message
        conv_id = data.get("conversation_id")
        if not conv_id:
            conv_id = db.create_conversation(title=f"Chat with {name}")
        db.add_message(conv_id, "user", message)

        # Build messages: include prior history (last 10)
        with db.db() as conn:
            prior = conn.execute(
                "SELECT role, content FROM messages WHERE conversation_id = ? ORDER BY created_at DESC LIMIT 20",
                (conv_id,),
            ).fetchall()
        msgs = []
        for m in reversed(prior):
            msgs.append({"role": m["role"], "content": m["content"]})

        provider_name = query_value(qs, "provider") or data.get("provider") or None
        if not provider_name and model and ":" in model:
            provider_name = model.split(":", 1)[0]
        try:
            prov = brain_mod.resolve_provider(provider_name)  # before any SSE header
        except _pe.ProviderUnavailableError as e:
            _pe.send(self, e); return
        except Exception as e:
            self._send(500, _json({"ok": False, "error": str(e)}).encode(), "application/json"); return
        try:
            if stream:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("X-Accel-Buffering", "no")
                self._send_security_headers()
                self.end_headers()
                meta = {"type": "meta", "conversation_id": conv_id, "agent_id": member_id, "agent_name": name}
                self.wfile.write(b"data: " + _json.dumps(meta).encode() + b"\n\n")
                self.wfile.flush()
                # Fallback to mock if requested provider is unavailable (no API key)
                if not prov.available():
                    prov = brain_mod.resolve_provider("mock")
                    self.wfile.write(b"data: " + _json.dumps({"type": "meta", "fallback": True, "requested": provider_name}).encode() + b"\n\n")
                    self.wfile.flush()
                if hasattr(prov, "stream"):
                    full = []
                    try:
                        for chunk in prov.stream(system_prompt, msgs):
                            full.append(chunk)
                            self.wfile.write(b"data: " + _json.dumps({"type": "delta", "text": chunk}).encode() + b"\n\n")
                            self.wfile.flush()
                    except Exception as e:
                        self.wfile.write(b"data: " + _json.dumps({"type": "error", "message": str(e)}).encode() + b"\n\n")
                    text = "".join(full)
                else:
                    text = brain_mod.ask_with_deadline(prov, system_prompt, msgs)
                    self.wfile.write(b"data: " + _json.dumps({"type": "delta", "text": text}).encode() + b"\n\n")
                db.add_message(conv_id, "assistant", text)
                self.wfile.write(b"data: " + _json.dumps({"type": "done", "text": text, "conversation_id": conv_id}).encode() + b"\n\n")
                self.wfile.flush()
            else:
                if not prov.available():
                    prov = brain_mod.resolve_provider("mock")
                text = brain_mod.ask_with_deadline(prov, system_prompt, msgs)
                db.add_message(conv_id, "assistant", text)
                self._send(200, _json({
                    "ok": True, "agent_id": member_id, "conversation_id": conv_id, "text": text,
                }).encode(), "application/json")
        except Exception as e:
            self._send(500, _json({"ok": False, "error": str(e)}).encode(), "application/json")

    # ============================================================
    # Webhooks: HTTP-triggered agent wake
    # ============================================================

    def _webhook_dispatch(self, token: str) -> None:
        """POST /api/webhook/<token> — external systems wake an agent via HTTP.

        The token uniquely identifies a webhook-kind trigger. Any POST body is
        appended to the agent's prompt so external systems can pass context.
        """
        if self.command != "POST":
            self._send(405, error_body("POST only"), "application/json"); return
        trigger = db.get_trigger_by_token(token)
        if not trigger:
            self._send(404, error_body("unknown or disabled webhook"), "application/json"); return
        # Read body (may be empty)
        length = body_length(self.headers)
        raw = self.rfile.read(length).decode("utf-8", errors="ignore") if length else ""
        # Append body to prompt if present
        base_prompt = trigger.get("prompt") or ""
        if raw:
            try: data = json.loads(raw)
            except Exception: data = None
            if isinstance(data, dict):
                # Use the 'message' or 'text' field if present
                ctx = data.get("message") or data.get("text") or json.dumps(data)
            else:
                ctx = raw[:2000]
            full_prompt = f"{base_prompt}\n\n[webhook payload]\n{ctx}".strip()
        else:
            full_prompt = base_prompt or "(webhook fired)"
        # Wake agent
        from . import scheduler as sched_mod
        r = sched_mod._wake_agent(trigger["agent_id"], full_prompt, trigger_id=trigger["id"])
        if r["ok"]:
            db.record_trigger_fire(trigger["id"], status="ok")
        else:
            db.record_trigger_fire(trigger["id"], status="error", error=r.get("error"))
        self._send(200, json_bytes({"ok": r["ok"], "log_id": r.get("log_id"),
                                    "response": r.get("response", "")[:500]}),
                   "application/json")

    # ============================================================
    # Approval queue: agents propose writes, the user approves
    # ============================================================

    def _approvals(self) -> None:
        """GET /api/approvals — list pending approval items."""
        if self.command != "GET":
            self._send(405, error_body("method not allowed"), "application/json"); return
        rows = db.list_pending_approvals()
        self._send(200, json_bytes({"rows": rows}), "application/json")

    def _now(self) -> None:
        """GET /api/now — what is waiting for the user, in one answer.

        Reads only: it never calls the model and never writes, so the app can
        open on it without a side effect or a wait.
        """
        if self.command != "GET":
            self._send(405, error_body("method not allowed"), "application/json"); return
        from . import now as now_mod
        self._send(200, json.dumps(now_mod.build(), default=str).encode(), "application/json")

    def _approval_action(self, approval_id: int) -> None:
        """POST /api/approvals/<id>/approve|reject — the user decides."""
        action = "approve" if self.path.endswith("/approve") else "reject"
        ok = db.resolve_approval(approval_id, action=action)
        if not ok:
            self._send(404, error_body("not found"), "application/json"); return
        self._send(200, json_bytes({"ok": True, "action": action}), "application/json")

    # ============================================================
    # SSE streaming logs (live activity feed)
    # ============================================================

    def _unified_stream(self) -> None:
        """GET /api/stream — unified SSE that pushes URL health + revenue summary
        + anomalies. Sends initial snapshots then diffs every 10s.
        Event types: snapshot (initial), urls (URL changes), revenue (summary
        snapshot), anomalies (latest detection)."""
        if self.command != "GET":
            self._send(405, error_body("method not allowed"), "application/json"); return
        from .indexers import anomalies as anomalies_mod
        from .indexers import live_urls
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self._send_security_headers()
        self.end_headers()
        import time as _t
        try:
            # Initial snapshots
            urls_snap = live_urls.latest()
            self.wfile.write(b"event: urls\ndata: " + json.dumps(urls_snap).encode() + b"\n\n")
            self.wfile.flush()
            rev_snap = db.revenue_summary()
            self.wfile.write(b"event: revenue\ndata: " + json.dumps(rev_snap).encode() + b"\n\n")
            self.wfile.flush()
            an_snap = anomalies_mod.detect_recent_anomalies()
            self.wfile.write(b"event: anomalies\ndata: " + json.dumps(an_snap, default=str).encode() + b"\n\n")
            self.wfile.flush()
            # Track url checked_at for diffs
            seen_urls = {r["id"]: r.get("checked_at") for r in urls_snap}
            last_rev_count = rev_snap.get("count", 0)
            last_an_count = an_snap.get("count", 0)
            for _ in range(360):  # max 1 hour (10s × 360)
                _t.sleep(10.0)
                # URL diff
                rows = live_urls.latest()
                updates = [r for r in rows if seen_urls.get(r["id"]) != r.get("checked_at")]
                if updates:
                    self.wfile.write(b"event: urls\ndata: " + json.dumps(updates).encode() + b"\n\n")
                    self.wfile.flush()
                    for r in updates:
                        seen_urls[r["id"]] = r.get("checked_at")
                # Revenue diff (count-based: push only when new events)
                rev_now = db.revenue_summary()
                if rev_now.get("count", 0) != last_rev_count:
                    self.wfile.write(b"event: revenue\ndata: " + json.dumps(rev_now).encode() + b"\n\n")
                    self.wfile.flush()
                    last_rev_count = rev_now["count"]
                # Anomalies diff (count-based)
                an_now = anomalies_mod.detect_recent_anomalies()
                if an_now.get("count", 0) != last_an_count:
                    self.wfile.write(b"event: anomalies\ndata: " + json.dumps(an_now, default=str).encode() + b"\n\n")
                    self.wfile.flush()
                    last_an_count = an_now["count"]
                self.wfile.write(b": heartbeat\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception:
            return

    # The analytics of the app (the revenue, the GA4 properties, the Search
    # Console properties and the daily digest) answer on the route registry:
    # they live in routes_analytics.py now (task #44).

    # The connections hub (Cloudflare / GitHub / Notion / etc. / MCP) answers
    # on the route registry: it lives in routes_settings.py now (task #43).

    def _sentry_projects(self) -> None:
        """GET/POST /api/sentry/projects — list or add a Sentry project."""
        if self.command == "GET":
            qs = query_of(self.path)
            rows = db.list_sentry_projects(
                project_key=query_value(qs, "project"),
                enabled_only=query_bool(qs, "enabled_only"),
            )
            # Don't leak auth_token in list
            for r in rows:
                r.pop("auth_token", None)
            self._send(200, json.dumps({"rows": rows}, default=str).encode(), "application/json")
        elif self.command == "POST":
            try: data = self._read_json()
            except Exception: data = {}
            name = (data.get("name") or "").strip()
            project_key = (data.get("project_key") or "").strip()
            if not name or not project_key:
                self._send(400, error_body("name, project_key required"), "application/json"); return
            try:
                sid = db.add_sentry_project(
                    name=name, source_type=data.get("source_type", "sentry"),
                    project_key=project_key,
                    sentry_project=data.get("sentry_project"),
                    org_slug=data.get("org_slug"),
                    auth_token=data.get("auth_token"),
                    enabled=bool(data.get("enabled", True)),
                )
            except Exception as e:
                self._send(400, error_body(str(e)), "application/json"); return
            self._send(200, json_bytes({"ok": True, "id": sid}), "application/json")
        else:
            self._send(405, error_body("method not allowed"), "application/json")

    def _sentry_project_action(self, sid: int) -> None:
        """GET/PUT/DELETE /api/sentry/projects/<id>"""
        if self.command == "GET":
            row = db.get_sentry_project(sid)
            if not row: self._send(404, error_body("not found"), "application/json"); return
            self._send(200, json.dumps(row, default=str).encode(), "application/json")
        elif self.command == "PUT":
            try: data = self._read_json()
            except Exception: data = {}
            ok = db.update_sentry_project(sid, **data)
            if not ok: self._send(400, error_body("bad update"), "application/json"); return
            self._send(200, b'{"ok":true}', "application/json")
        elif self.command == "DELETE":
            ok = db.delete_sentry_project(sid)
            if not ok: self._send(404, error_body("not found"), "application/json"); return
            self._send(200, b'{"ok":true}', "application/json")
        else:
            self._send(405, error_body("method not allowed"), "application/json")

    def _sentry_project_test(self, sid: int) -> None:
        """POST /api/sentry/projects/<id>/test — test connection."""
        if self.command != "POST":
            self._send(405, error_body("method not allowed"), "application/json"); return
        from .indexers import sentry as sentry_idx
        ok, message = sentry_idx.test_project(sid)
        self._send(200, json_bytes({"ok": ok, "message": message}), "application/json")

    def _sentry_project_poll(self, sid: int) -> None:
        """POST /api/sentry/projects/<id>/poll — fetch issues."""
        if self.command != "POST":
            self._send(405, error_body("method not allowed"), "application/json"); return
        qs = query_of(self.path)
        try: days = query_int(qs, "days", 7)
        except Exception: days = 7
        from .indexers import sentry as sentry_idx
        result = sentry_idx.run(project_id=sid, days=days)
        self._send(200, json.dumps(result, default=str).encode(), "application/json")

    def _sentry_issues(self) -> None:
        """GET /api/sentry/issues — list with filters."""
        if self.command != "GET":
            self._send(405, error_body("method not allowed"), "application/json"); return
        qs = query_of(self.path)
        try: limit = query_int(qs, "limit", 200)
        except Exception: limit = 200
        try: since = query_int(qs, "since", 0) if qs.get("since") else None
        except Exception: since = None
        rows = db.list_sentry_issues(
            project_key=query_value(qs, "project"),
            level=query_value(qs, "level"),
            status=query_value(qs, "status"),
            since=since, limit=limit,
        )
        self._send(200, json.dumps({"rows": rows}, default=str).encode(), "application/json")

    def _sentry_summary(self) -> None:
        """GET /api/sentry/summary — totals + breakdowns."""
        if self.command != "GET":
            self._send(405, error_body("method not allowed"), "application/json"); return
        qs = query_of(self.path)
        try: since = query_int(qs, "since", 0) if qs.get("since") else None
        except Exception: since = None
        result = db.sentry_summary(since=since)
        self._send(200, json.dumps(result, default=str).encode(), "application/json")

    def _sentry_seed_mock(self) -> None:
        """POST /api/sentry/seed-mock — create one mock source per known project + poll."""
        if self.command != "POST":
            self._send(405, error_body("method not allowed"), "application/json"); return
        from . import projects as proj_mod
        created = []
        for p in proj_mod.PROJECTS:
            name = f"sentry-mock-{p.key}"
            if not db.get_sentry_project_by_name(name):
                sid = db.add_sentry_project(name=name, source_type="mock", project_key=p.key)
                created.append({"name": name, "id": sid})
        from .indexers import sentry as sentry_idx
        poll_result = sentry_idx.run(days=7)
        self._send(200, json.dumps({"created": created, "poll": poll_result}, default=str).encode(), "application/json")

    def _changelog_page(self) -> None:
        """GET /changelog — rendered changelog page."""
        data = _changelog_data()
        parts = ['<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8">',
                '<title>Changelog — ConductLoop</title>',
                '<meta name="viewport" content="width=device-width, initial-scale=1.0">',
                '<meta name="theme-color" content="#0f172a">',
                '<style>body{margin:0;font-family:-apple-system,sans-serif;background:#0f172a;color:#f1f5f9;line-height:1.6}',
                '.container{max-width:780px;margin:0 auto;padding:48px 24px 80px}',
                'h1{font-size:32px;margin:0 0 8px 0;font-weight:800}',
                '.tagline{color:#94a3b8;margin:0 0 32px 0}',
                '.release{background:#0b1220;border:1px solid #334155;border-radius:12px;padding:24px;margin-bottom:16px}',
                '.release.current{border-color:#fbbf24}',
                '.version{font-size:12px;color:#94a3b8;text-transform:uppercase;letter-spacing:1px;margin-bottom:4px}',
                '.current-tag{background:#fbbf24;color:#0f172a;padding:2px 8px;border-radius:4px;margin-left:6px;font-size:10px;font-weight:700}',
                '.release h2{margin:0 0 8px 0;font-size:20px}',
                '.release .date{color:#94a3b8;font-size:13px;margin-bottom:12px}',
                '.release ul{margin:8px 0;padding-left:20px}',
                '.release li{padding:3px 0;color:#cbd5e1}',
                'a{color:#3b82f6;text-decoration:none} a:hover{text-decoration:underline}',
                '.nav{display:flex;gap:14px;margin-bottom:24px;font-size:13px}',
                '</style></head><body><div class="container">',
                '<h1>📜 Changelog</h1>',
                '<p class="tagline">Every release of ConductLoop, with what changed and why.</p>',
                '<div class="nav"><a href="/">← Dashboard</a><a href="/tour">Quick tour</a></div>']
        for i, r in enumerate(data):
            cls = "release current" if i == 0 else "release"
            cur = '<span class="current-tag">CURRENT</span>' if i == 0 else ""
            parts.append('<div class="' + cls + '">')
            parts.append('<div class="version">v' + r["version"] + cur + '</div>')
            parts.append('<h2>' + r["title"] + '</h2>')
            parts.append('<div class="date">' + r["date"] + '</div>')
            parts.append('<ul>')
            for h in r["highlights"]:
                parts.append('<li>' + h + '</li>')
            parts.append('</ul></div>')
        parts.append('</div></body></html>')
        self._send(200, ''.join(parts).encode(), "text/html; charset=utf-8")

    def _i18n_serve(self, api_path: str) -> None:
        """GET /api/i18n/<locale>.json — serve a translation JSON file.

        The browser's i18n.js loader fetches /api/i18n/en.json or es.json.
        We serve the same files from web/i18n/<locale>.json.
        """
        # api_path looks like '/api/i18n/en.json' -> strip '/api' to get '/i18n/en.json'
        rel = api_path[len("/api"):]
        # The path may only read inside the static folder: one that climbs out
        # of it ("../") is refused like a locale that does not exist.
        full = static_file_for(rel)
        if full is None:
            self._send(404, error_body("locale not found"), "application/json"); return
        try:
            body = full.read_bytes()
        except Exception as e:
            self._send(500, error_body(str(e)), "application/json"); return
        self._send(200, body, "application/json; charset=utf-8",
                   headers={"Cache-Control": "public, max-age=300", "Access-Control-Allow-Origin": "*"})

    def _cost_seed_mock(self) -> None:
        """POST /api/cost/seed-mock — create realistic monthly costs per project
        for the current and previous 2 months. Idempotent (skips existing periods)."""
        if self.command != "POST":
            self._send(405, error_body("method not allowed"), "application/json"); return
        try: data = self._read_json()
        except Exception: data = {}
        months = int(data.get("months") or 3)
        # Realistic cost templates per project (monthly, in cents)
        from datetime import datetime, timedelta
        # Fictional projects for demo/testing — no personal data.
        cost_templates = {
            "mosaic":   [("stripe", "fees", 22000, "Stripe fees ~2.9%"),
                         ("vercel", "infra", 2000, "Vercel Pro"),
                         ("cloudflare", "infra", 500, "Workers + Pages"),
                         ("apple", "infra", 800, "Apple Developer"),
                         ("resend", "api", 100, "Resend email"),
                         ("github", "tools", 400, "GitHub Pro")],
            "verdant":  [("cloudflare", "infra", 500, "Workers + Pages"),
                         ("google", "infra", 3000, "Cloud Run"),
                         ("github", "tools", 0, "GitHub free")],
        }
        # Use project_key -> name mapping for any project in cost_templates
        now = datetime.now()
        created = []
        for project_key, items in cost_templates.items():
            for m_offset in range(months):
                d = (now - timedelta(days=30 * m_offset))
                period = d.strftime("%Y-%m")
                billed_at = int(d.timestamp())
                # Skip if a cost for this (project, period, provider) already exists
                existing = db.list_costs(period=period, project_key=project_key, limit=10)
                for provider, category, amount_cents, desc in items:
                    if any(c["provider"] == provider and c["period"] == period for c in existing):
                        continue
                    cid = db.add_cost(
                        provider=provider, amount_cents=amount_cents,
                        period=period, project_key=project_key,
                        category=category, description=desc,
                        billed_at=billed_at,
                    )
                    created.append({"id": cid, "project": project_key, "provider": provider, "period": period, "eur": amount_cents/100})
        self._send(200, json.dumps({"created": len(created), "items": created[:20]}, default=str).encode(), "application/json")

    def _add_report(self, path: str) -> None:
        """Add a new sub-agent reporting to an existing member (POST /api/members/<id>/reports)."""
        m = re.match(r"^/api/members/(\d+)/reports$", path)
        if not m:
            self._send(404, b"not found"); return
        manager_id = int(m.group(1))
        with db.db() as conn:
            parent = conn.execute("SELECT * FROM team_members WHERE id = ?", (manager_id,)).fetchone()
        if not parent:
            self._send(404, error_body("manager not found"), "application/json"); return
        data = self._read_json()
        name = (data.get("name") or "").strip()
        if not name:
            self._send(400, error_body("name is required"), "application/json"); return
        # Inherit team_id, type, capabilities from parent
        role  = (data.get("role")  or "agent").strip()
        level = (data.get("level") or "agent").strip()
        if level not in db.LEVEL_ORDER:
            level = "agent"
        type_ = (data.get("type") or parent["type"]).strip()
        model = (data.get("model") or "").strip() or None
        parent_caps = parent["capabilities"] if parent["capabilities"] else ""
        own_caps    = (data.get("capabilities") or "").strip()
        if own_caps and parent_caps:
            caps = f"{parent_caps}\n\nSub-agent specialization:\n{own_caps}"
        elif own_caps:
            caps = own_caps
        else:
            caps = parent_caps or None
        status = (data.get("status") or "active").strip()
        try:
            with db.db() as conn:
                cur = conn.execute(
                    "INSERT INTO team_members (team_id, name, type, role, status, model, capabilities, level, manager_id, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (parent["team_id"], name, type_, role, status, model, caps, level, manager_id,
                     int(__import__('time').time()), int(__import__('time').time())),
                )
                new_id = int(cur.lastrowid or 0)
        except Exception as e:
            self._send(500, _json({"ok": False, "error": str(e)}).encode(), "application/json"); return
        # The new agent's role playbook (L7): a CFO added from this page
        # arrives already knowing the finance procedures. The row has to be
        # committed first — the binding checks the agent on its own connection.
        try:
            with db.db() as conn:
                conn.commit()
        except Exception:
            pass
        try:
            from .skills import packs
            packs.install_pack_for_role(role or "", agent_id=new_id)
        except Exception:
            pass
        # Get the full row
        with db.db() as conn:
            row = conn.execute("SELECT * FROM team_members WHERE id = ?", (new_id,)).fetchone()
        # Convert sqlite3.Row to dict via the get() workaround
        member_dict = {k: row[k] for k in row.keys()} if row else {}
        self._send(200, _json({"ok": True, "id": new_id, "member": member_dict}).encode(), "application/json")

    def _add_entry(self, project_key: str, kind: str, content: str, done: bool) -> None:
        """Append an entry to the playbook .md file under the right section,
        then trigger a re-index."""
        from .indexers import playbook as playbook_indexer
        pb_path = playbook_indexer.PLAYBOOK_DIR / f"{project_key}.md"
        if not pb_path.exists():
            pb_path.parent.mkdir(parents=True, exist_ok=True)
            pb_path.write_text(f"# {project_key}\n\n**Phase:** Co-Pilots\n\n", encoding="utf-8")
        text = pb_path.read_text(encoding="utf-8")
        # Map kind to section heading
        kind_to_section = {
            "agent_in_use":    "AI agents in use",
            "proposed_agent":  "Proposed agents (next 90 days)",
            "risk":            "Risk & compliance",
            "blocker":         "Open blockers",
            "win":             "Wins to date",
            "note":            "Cross-references",
            "cross_ref":       "Cross-references",
        }
        section = kind_to_section.get(kind, "Cross-references")
        # If section doesn't exist, append it.
        section_header = f"## {section}"
        if section_header not in text:
            text = text.rstrip() + f"\n\n{section_header}\n\n"
        # Insert under section
        idx = text.index(section_header) + len(section_header)
        # find end of section (next '## ' or EOF)
        rest = text[idx:]
        end = len(text)
        for marker in ("\n## ", "\n# "):
            pos = rest.find(marker)
            if pos != -1 and idx + pos < end:
                end = idx + pos
        # Build new line
        checkbox = "x" if done else " "
        new_line = f"- [{checkbox}] {content}\n"
        new_text = text[:end] + new_line + text[end:]
        pb_path.write_text(new_text, encoding="utf-8")
        # Reindex
        playbook_indexer.run()

    def _update_entry(self, project_key: str, entry_id: int, data: dict) -> None:
        from .indexers import playbook as playbook_indexer
        with db.db() as conn:
            row = conn.execute(
                "SELECT entry_kind, content, done, order_idx FROM playbook_entries WHERE id = ? AND project_key = ?",
                (entry_id, project_key),
            ).fetchone()
            if not row:
                raise ValueError(f"entry {entry_id} not found in {project_key}")
        pb_path = playbook_indexer.PLAYBOOK_DIR / f"{project_key}.md"
        if not pb_path.exists():
            return
        text = pb_path.read_text(encoding="utf-8")
        # The DB row has the up-to-date done/content (from a prior index run).
        # We always read the .md, toggle exactly that line, and reindex.
        # Use the DB row to find the line text to replace.
        cur_done = row["done"]
        cur_content = row["content"]
        if "done" in data:
            target_done = 1 if data["done"] else 0
        else:
            target_done = cur_done
        target_content = data.get("content", cur_content)
        if cur_done == target_done and cur_content == target_content:
            return  # no-op
        # Find the line in the .md matching `- [x] <content>` or `- [ ] <content>`
        import re
        pattern = re.compile(
            r"^- \[[ xX]\] " + re.escape(cur_content) + r"\s*$",
            re.MULTILINE,
        )
        new_line = f"- [{'x' if target_done else ' '}] {target_content}"
        new_text, n = pattern.subn(new_line, text, count=1)
        if n:
            pb_path.write_text(new_text, encoding="utf-8")
        playbook_indexer.run()


# ============================================================
# Changelog data + page
# ============================================================

def _changelog_data():
    return [
        {
            "version": "0.5.0",
            "date": "2026-06-22",
            "title": "AI-native second brain — multi-language + lifetime billing",
            "highlights": [
                "Multi-language i18n (EN + ES) with locale picker",
                "Auth (bcrypt + cookie sessions) + lifetime $299 / Pro $12 / Team $49 plans",
                "AI inline en notas: summarize, translate, action_items (in web editor)",
                "Backlinks detection (wiki, markdown, mentions) — 1,131 vault links indexed",
                "Daily AI exec summary by Ollama/Anthropic/OpenAI",
                "Revenue + GA4 + Sentry + URL health + alerts banner + brain context",
                "Mobile-responsive UI + public status page Worker + SSE stream",
                "4 LaunchAgents auto-polling (URLs 5min, revenue 1h, GA 1d, digest 8am)",
                "audit-before-ship skill gates every commit",
            ],
        },
        {
            "version": "0.4.0",
            "date": "2026-06-15",
            "title": "Revenue dashboard + Stripe + Apple + Google Play",
            "highlights": [
                "3 source indexers with mock + real (Stripe REST API, App Store Connect JWT, Google Play service account)",
                "Encrypted connections at rest (Fernet)",
                "Anomaly detection (z-score vs 7d baseline)",
                "Margin by project (revenue − costs)",
                "Linear regression forecasts (revenue + GA users)",
                "Customer cohort retention table",
            ],
        },
        {
            "version": "0.3.0",
            "date": "2026-06-01",
            "title": "Brain + agents + tools",
            "highlights": [
                "Brain with Anthropic / OpenAI / Ollama / MiniMax providers",
                "Persistent memory (preferences, brain_memory)",
                "Activity feed with kinds: task_started, agent_artifact, task_done, todo_added",
                "Agent hierarchy (CEO/VP/Director/Manager/Agent)",
                "Playbook phases + entries",
                "Voice transcription via faster-whisper",
            ],
        },
        {
            "version": "0.2.0",
            "date": "2026-05-15",
            "title": "Multi-source indexer",
            "highlights": [
                "Obsidian vault, git repos, memory files, live URLs",
                "FTS5 + semantic search (sentence-transformers)",
                "Live URL health checks with anomaly tracking",
            ],
        },
        {
            "version": "0.1.0",
            "date": "2026-05-01",
            "title": "First release",
            "highlights": [
                "Single binary local-first dashboard",
                "Org chart of projects",
                "Basic search across vault",
            ],
        },
    ]


# The rules of the startup (the address to bind, the socket, the refusal of a
# port that is taken) live in ``ops_dashboard/server_boot.py`` now. The names
# the server, the desktop entry point and the tests know stay here: they are
# the same objects, not copies.
_LocalHTTPServer = LocalHTTPServer
_exclusive_bind = exclusive_bind
_resolve_bind = resolve_bind


def _bind_server(host: str, port: int) -> ThreadingHTTPServer:
    """Bind the server on the handler of this module.

    The rule (and the refusal when the port is taken) lives in
    ``ops_dashboard/server_boot.py`` now; the name stays here because the
    desktop entry point and the tests know it. The handler is given here so
    the module of the boot does not have to import the server (a cycle).
    """
    return bind_server(host, port, DashboardHandler)


@app.callback(invoke_without_command=True)
def _default(
    ctx: typer.Context,
    host: str = host_option(),
    port: int = port_option(),
) -> None:
    """Run the local web dashboard (default if no subcommand given)."""
    if ctx.invoked_subcommand is not None:
        return
    host = _resolve_bind(host, port)
    db.init_db()
    live_urls.ensure_schema()
    # Move connector credentials out of the connections table and into the
    # keychain. A credential that lasts for years must not live in a
    # database column. Best-effort: without a keychain nothing moves and
    # the connectors keep working as they did.
    try:
        from .connectors_token import base as _token_base
        _token_base.migrate_plaintext_credentials()
    except Exception:
        pass
    # ── Demo mode: load fixture data when CONDUCTLOOP_DEMO=1 ────────────
    if os.environ.get("CONDUCTLOOP_DEMO") == "1":
        from .indexers import demo as _demo_mod
        _demo_db = os.environ.get("CONDUCTLOOP_DB_PATH")
        if _demo_db:
            from pathlib import Path as _Path

            from . import db as _db_mod
            _db_mod.DB_PATH = _Path(_demo_db)  # type: ignore[attr-defined]
            db.init_db()
        result = _demo_mod.run()
        console.print(f"[bold magenta]▸ DEMO MODE[/bold magenta] — fixture data loaded: {result}")
    server = _bind_server(host, port)
    if os.environ.get("CONDUCTLOOP_DEMO") == "1":
        console.print(f"[bold green]✓[/bold green] ops-dashboard (DEMO) serving on [cyan]http://{host}:{port}/[/cyan]")
    else:
        console.print(f"[bold green]✓[/bold green] ops-dashboard serving on [cyan]http://{host}:{port}/[/cyan]")
    console.print("  Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        console.print("\n[yellow]shutting down[/yellow]")
    finally:
        server.shutdown()


@app.command("serve")
def serve_cmd(
    host: str = host_option(),
    port: int = port_option(),
    with_scheduler: bool = scheduler_option(),
    scheduler_interval: float = scheduler_interval_option(),
) -> None:
    """Alias for the default action."""
    host = _resolve_bind(host, port)
    db.init_db()
    live_urls.ensure_schema()
    # ── Demo mode: load fixture data and skip the real scheduler ────────
    if os.environ.get("CONDUCTLOOP_DEMO") == "1":
        from .indexers import demo as _demo_mod
        # Override DB path so demo never touches your real ops.db
        _demo_db = os.environ.get("CONDUCTLOOP_DB_PATH")
        if _demo_db:
            from pathlib import Path as _Path

            from . import db as _db_mod
            _db_mod.DB_PATH = _Path(_demo_db)  # type: ignore[attr-defined]
            db.init_db()
        result = _demo_mod.run()
        console.print(f"[bold magenta]\u25b8 DEMO MODE[/bold magenta] \u2014 fixture data loaded: {result}")
    scheduler = None
    if with_scheduler and os.environ.get("CONDUCTLOOP_DEMO") != "1":
        from . import scheduler as sched_mod
        scheduler = sched_mod.Scheduler(interval=scheduler_interval)
        scheduler.start()
        console.print(f"[green]\u2713[/green] agent scheduler running (every {scheduler_interval:.0f}s)")
    server = _bind_server(host, port)
    if os.environ.get("CONDUCTLOOP_DEMO") == "1":
        console.print(f"[bold green]\u2713[/bold green] ops-dashboard (DEMO) serving on [cyan]http://{host}:{port}/[/cyan]")
    else:
        console.print(f"[bold green]\u2713[/bold green] ops-dashboard serving on [cyan]http://{host}:{port}/[/cyan]")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        console.print("\n[yellow]shutting down[/yellow]")
    finally:
        server.shutdown()
        if scheduler:
            scheduler.stop()


if __name__ == "__main__":
    app()
