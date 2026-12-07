"""The daily briefing of the business (task #84).

The morning brief of the business without a model: the numbers of the day,
read from the local database. It is what the workflow ``morning_briefing``
of the catalog needs, and it is what the strip at the top of ``/workflows``
shows.

What is checked here:

* the numbers — the sessions by state, the leads by state of the workflow,
  the lessons that wait for a review, and the lead that was written to
  three days ago and got no answer (the one to follow up);
* the empty database — the answer is a briefing of zeros, never a 500: the
  strip is the first thing the page shows, and a page that answers with an
  error is a page nobody can use;
* the endpoint — ``GET /api/briefing/daily`` answers 200 and JSON, with the
  numbers of the database and a timestamp;
* the page — it ships no inline code (the strict policy of the server: no
  inline script, no inline style, no event handler) and its words are
  written in both languages.

No network, no provider, no keys: the server only reads the throwaway
database of the fixture.

    pytest tests/test_daily_briefing.py -v
"""
from __future__ import annotations

import json
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from html.parser import HTMLParser
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from ops_dashboard import briefing

WEB = Path(__file__).resolve().parent.parent / "ops_dashboard" / "web"
WORKFLOWS_HTML = (WEB / "workflows.html").read_text(encoding="utf-8")
WORKFLOWS_JS = (WEB / "workflows.js").read_text(encoding="utf-8")

# The examples of the house: a prospect of Northwind, not a person.
REPO_PATH = "/tmp/northwind"

# The words of the strip, in both languages.
BRIEFING_WORDS = (
    "briefing_title",
    "briefing_refresh",
    "briefing_followup",
    "briefing_approvals",
    "briefing_sessions",
    "briefing_error",
)


# ── the database of the tests ─────────────────────────────────────────────

def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _write_leads(db, now: int) -> None:
    """Six leads, one per state of the workflow of the CRM.

    One of the two leads that were written to is old: it was written to
    four days ago and nobody answered, so it is the lead to follow up.
    """
    from ops_dashboard import db_leads

    db_leads.create_lead("Alex Marlow", company="Northwind", email="alex@northwind.example",
                         status="new", source="manual")
    db_leads.create_lead("Robin Marsh", company="Acme", email="robin@acme.example",
                         status="draft_ready", source="import")
    db_leads.create_lead("Sam Vale", company="Northwind", email="sam@northwind.example",
                         status="approved", source="manual")
    old = db_leads.create_lead("Kim Otieno", company="Northwind", email="kim@northwind.example",
                               status="sent", source="manual")
    db_leads.create_lead("Lee Novak", company="Northwind", email="lee@northwind.example",
                         status="sent", source="manual")
    db_leads.create_lead("Ann Reyes", company="Acme", email="ann@acme.example",
                         status="replied", source="manual")
    with db.db() as conn:
        conn.execute("UPDATE leads SET updated_at = ? WHERE id = ?", (now - 4 * 86400, old))


def _write_sessions(db, now: int) -> None:
    """Three sessions that are alive and one that was opened days ago."""
    with db.db() as conn:
        conn.execute("INSERT INTO session_repos (repo_path, enabled, created_at, updated_at) "
                     "VALUES (?, 1, ?, ?)", (REPO_PATH, now, now))
        rows = (
            ("session-running", "running", now),
            ("session-idle", "idle", now),
            ("session-waiting", "waiting_human", now),
            ("session-old", "closed", now - 3 * 86400),
        )
        for name, status, created in rows:
            conn.execute(
                "INSERT INTO agent_sessions (name, role, provider, model, repo_path, base_ref, "
                "budget_cost_cents, status, created_at, updated_at) "
                "VALUES (?, 'developer', 'mock', 'mock', ?, 'main', 0, ?, ?, ?)",
                (name, REPO_PATH, status, created, created))


def _write_lessons(db, now: int) -> None:
    """Two lessons: one that waits for a review and one that is approved."""
    with db.db() as conn:
        for text in ("a rule that waits for a review", "a rule that is approved"):
            conn.execute(
                "INSERT INTO lessons (text, scope, status, source_kind, created_at, updated_at) "
                "VALUES (?, 'global', ?, 'manual', ?, ?)",
                (text, "proposed" if "waits" in text else "active", now, now))


@pytest.fixture()
def empty_db(tmp_path, monkeypatch):
    """A database with the schema and nothing in it."""
    from ops_dashboard import db

    db_path = tmp_path / "empty.db"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(db_path))
    monkeypatch.setattr(db, "DB_PATH", db_path)
    db.init_db()
    return db


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    """The real handler on a real port, with a throwaway database.

    The database is filled with the numbers of the morning: six leads, four
    sessions and two lessons.
    """
    data_dir = tmp_path_factory.mktemp("daily-briefing")
    db_path = data_dir / "daily-briefing.db"

    patch = pytest.MonkeyPatch()
    patch.setenv("CONDUCTLOOP_DB_PATH", str(db_path))
    patch.setenv("OPS_DATA_DIR", str(data_dir))

    from ops_dashboard import db
    from ops_dashboard.server import DashboardHandler

    patch.setattr(db, "DB_PATH", db_path)
    db.init_db()

    now = int(time.time())
    _write_leads(db, now)
    _write_sessions(db, now)
    _write_lessons(db, now)

    class _Quiet(DashboardHandler):
        def log_message(self, *_a):  # silence per-request stderr noise
            pass

    port = _free_port()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), _Quiet)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
        patch.undo()


def _get(base: str, path: str) -> tuple[int, dict, bytes]:
    """(status, headers, body) of a GET. A 4xx is a status, not an exception."""
    request = urllib.request.Request(base + path)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


# ── the numbers ───────────────────────────────────────────────────────────

def test_an_empty_database_is_a_briefing_of_zeros(empty_db):
    """Nothing to say is not an error: the strip shows zeros."""
    data = briefing.build_daily_briefing()
    assert data["sessions"] == {"running": 0, "idle": 0, "waiting_human": 0, "total_today": 0}
    assert data["leads"] == {"total": 0, "new": 0, "draft_ready": 0, "approved": 0,
                             "sent": 0, "replied": 0, "needs_followup_3d": 0}
    assert data["learning"] == {"pending_review": 0, "approved_total": 0}


def test_the_answer_always_has_the_same_shape(empty_db):
    """The page reads three parts and a timestamp: they are always there."""
    data = briefing.build_daily_briefing()
    assert set(data) == {"sessions", "leads", "learning", "generated_at"}
    assert set(data["sessions"]) == {"running", "idle", "waiting_human", "total_today"}
    assert set(data["leads"]) == {"total", "new", "draft_ready", "approved", "sent",
                                  "replied", "needs_followup_3d"}
    assert set(data["learning"]) == {"pending_review", "approved_total"}
    assert isinstance(data["generated_at"], int)
    assert data["generated_at"] > 0


def test_a_table_that_is_not_there_is_a_zero_and_not_an_error(empty_db):
    """A database from before the CRM has no table of leads: the briefing
    still answers, with the numbers it can read."""
    with empty_db.db() as conn:
        conn.execute("DROP TABLE leads")
    data = briefing.build_daily_briefing()
    assert data["leads"]["total"] == 0
    assert data["leads"]["needs_followup_3d"] == 0
    assert data["sessions"]["running"] == 0
    assert data["learning"]["approved_total"] == 0


def test_the_leads_are_counted_by_the_state_of_the_workflow(server):
    """One lead per state of the workflow of the CRM."""
    status, _headers, body = _get(server, "/api/briefing/daily")
    assert status == 200
    leads = json.loads(body.decode("utf-8"))["leads"]
    assert leads["total"] == 6
    assert leads["new"] == 1
    assert leads["draft_ready"] == 1
    assert leads["approved"] == 1
    assert leads["sent"] == 2
    assert leads["replied"] == 1


def test_a_lead_that_waited_three_days_is_a_lead_to_follow_up(server):
    """The lead that was written to four days ago and got no answer is the
    one to follow up; the one of yesterday is not."""
    _status, _headers, body = _get(server, "/api/briefing/daily")
    leads = json.loads(body.decode("utf-8"))["leads"]
    assert leads["needs_followup_3d"] == 1


def test_a_lead_that_is_followed_up_is_not_a_lead_to_follow_up(server):
    """When the lead moves, it stops being a follow-up."""
    from ops_dashboard import db

    with db.db() as conn:
        conn.execute("UPDATE leads SET updated_at = ? WHERE status = ?",
                     (int(time.time()), "sent"))
    try:
        _status, _headers, body = _get(server, "/api/briefing/daily")
        leads = json.loads(body.decode("utf-8"))["leads"]
        assert leads["needs_followup_3d"] == 0
    finally:
        with db.db() as conn:
            conn.execute("UPDATE leads SET updated_at = ? WHERE status = ?",
                         (int(time.time()) - 4 * 86400, "sent"))


def test_the_sessions_are_counted_by_their_state(server):
    """The sessions that work, the ones that are free and the ones that wait
    for a person."""
    _status, _headers, body = _get(server, "/api/briefing/daily")
    sessions = json.loads(body.decode("utf-8"))["sessions"]
    assert sessions["running"] == 1
    assert sessions["idle"] == 1
    assert sessions["waiting_human"] == 1


def test_only_the_sessions_of_today_count_as_today(server):
    """A session of days ago is not one of today."""
    _status, _headers, body = _get(server, "/api/briefing/daily")
    sessions = json.loads(body.decode("utf-8"))["sessions"]
    assert sessions["total_today"] == 3


def test_the_lessons_are_counted_by_their_state(server):
    """The lessons that wait for a review, and the ones that are approved."""
    _status, _headers, body = _get(server, "/api/briefing/daily")
    learning = json.loads(body.decode("utf-8"))["learning"]
    assert learning["pending_review"] == 1
    assert learning["approved_total"] == 1


# ── the endpoint ──────────────────────────────────────────────────────────

def test_the_endpoint_answers_200_with_json(server):
    """The answer the strip of the page reads."""
    status, headers, body = _get(server, "/api/briefing/daily")
    assert status == 200
    assert "json" in headers.get("Content-Type", "").lower()
    payload = json.loads(body.decode("utf-8"))
    assert payload["ok"] is True
    assert payload["generated_at"] > 0


def test_the_endpoint_never_answers_an_error(server):
    """No 500, and no traceback of the server in the body."""
    status, _headers, body = _get(server, "/api/briefing/daily")
    assert status < 500
    text = body.decode("utf-8", "replace")
    assert "Traceback (most recent call last)" not in text
    assert "internal server error" not in text.lower()


def test_the_endpoint_of_an_empty_database_answers_200(empty_db):
    """The strip is the first thing the page shows: with nothing in the
    database it still answers, with zeros."""
    from ops_dashboard.server import DashboardHandler

    class _Quiet(DashboardHandler):
        def log_message(self, *_a):
            pass

    port = _free_port()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), _Quiet)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        status, headers, body = _get(f"http://127.0.0.1:{port}", "/api/briefing/daily")
        assert status == 200
        assert "json" in headers.get("Content-Type", "").lower()
        payload = json.loads(body.decode("utf-8"))
        assert payload["ok"] is True
        assert payload["leads"]["total"] == 0
        assert payload["sessions"]["running"] == 0
        assert payload["learning"]["pending_review"] == 0
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


# ── the page of the workflows ─────────────────────────────────────────────

class _Scan(HTMLParser):
    """What a policy of the server would have to allow in one page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.inline_scripts = 0
        self.style_attrs = 0
        self.handlers: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "script" and "src" not in a:
            self.inline_scripts += 1
        for k in a:
            if k.startswith("on"):
                self.handlers.append(k)
            elif k == "style":
                self.style_attrs += 1


def test_the_page_of_the_workflows_has_no_inline_code():
    """The strict policy of the server: no inline script, no inline style,
    no event handler."""
    scan = _Scan()
    scan.feed(WORKFLOWS_HTML)
    assert scan.inline_scripts == 0
    assert scan.style_attrs == 0
    assert not scan.handlers


def test_the_script_of_the_workflows_has_no_inline_code():
    """The script of the page follows the same rule."""
    code = re.sub(r"^[ \t]*//.*$", "", WORKFLOWS_JS, flags=re.M)  # a word in a comment is not code
    assert not re.search(r"\son[a-z]{3,}\s*=", code)
    assert not re.search(r"""\sstyle\s*=\s*["']""", code)
    assert not re.search(r"""setAttribute\(\s*["'](?:style|on[a-z]+)["']""", code)


def test_the_page_has_the_strip_of_the_briefing():
    """A real card, with the button and the counters the script writes."""
    assert 'id="wf-briefing"' in WORKFLOWS_HTML
    assert 'id="wf-briefing-refresh"' in WORKFLOWS_HTML
    for element_id in ("briefing-followup", "briefing-approvals", "briefing-sessions"):
        assert element_id in WORKFLOWS_HTML
    assert "onclick" not in WORKFLOWS_HTML


def test_the_script_asks_the_local_server_for_the_numbers():
    """One request to the local API, and the numbers of the answer."""
    assert "/api/briefing/daily" in WORKFLOWS_JS
    assert "needs_followup_3d" in WORKFLOWS_JS
    assert "pending_review" in WORKFLOWS_JS
    # The error of the request is caught: the page says it and keeps the
    # numbers it had.
    assert "catch" in WORKFLOWS_JS
    assert "wf-briefing-note" in WORKFLOWS_JS


def test_the_words_of_the_briefing_are_in_both_languages():
    """Every word of the strip is in the two dictionaries."""
    for lang in ("en", "es"):
        words = json.loads((WEB / "i18n" / f"workflows.{lang}.json").read_text(encoding="utf-8"))
        words = words["workflows"]
        for key in BRIEFING_WORDS:
            assert words.get(key), f"workflows.{lang}.json has no {key}"
