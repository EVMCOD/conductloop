"""The report of the night reaches the person (task #177).

The report itself — what the loop did while nobody watched, and the four
cases it has to tell apart (a night with work, an empty night, a night with
a failure and a task that had to be rescued by a hand) — is in
``tests/test_night_report.py``.

This file is the way out of the report: **there is one report of the night**,
and it reaches the person in three ways, and this file asks all three:

* the page ``/night`` (the page he opens in the morning) and its stylesheet;
* the API ``/api/night-report`` (the phone reads the same answer);
* the digest of the morning (the report is its first section: the digest is
  how the report reaches him when no webhook is configured).

And the promises around them: the report says which night it is about, it
never reuses the numbers of another night, and a report that cannot be
written says so without losing the night.

The engine of these tests stays on this machine: no provider, no key, no
network and no credit are ever spent here. The people in the fixtures are
fictional on purpose.

    pytest tests/test_night_report_surfaces.py -v
"""
from __future__ import annotations

import datetime as dt
import json
import socket
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "ops_dashboard" / "web"

NIGHT = dt.date(2026, 12, 12)      # the night the report is about
OTHER = dt.date(2026, 12, 11)      # the night before it


def _at(day: dt.date, hour: int = 3, minute: int = 0) -> int:
    """The stamp of an hour of a day, in the clock of this machine."""
    return int(dt.datetime.combine(day, dt.time(hour, minute)).timestamp())


class _Clock:
    """A clock the test moves by hand: a night is a window, not a moment."""

    def __init__(self, stamp: int):
        self.stamp = float(stamp)

    def __call__(self) -> float:
        return self.stamp

    def move(self, stamp: int) -> None:
        self.stamp = float(stamp)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    """The report reads a database of its own: the real one is never touched."""
    from ops_dashboard import db

    monkeypatch.setattr(db, "DB_PATH", tmp_path / "night.db")
    db.init_db()
    return db


class _Loop:
    """The loop of one night, written by hand.

    It leaves the same marks the product leaves when the loop works while
    nobody watches: the events of the sessions, the status of the tasks, the
    runs of the jobs and the retirement of a rule.
    """

    def __init__(self, store, clock, repo):
        self.store = store
        self.clock = clock
        self.repo = repo

    def move(self, stamp: int) -> None:
        self.clock.move(stamp)

    def session(self, name: str = "worker", *, at: int) -> int:
        self.clock.move(at)
        return self.store.create_session(
            name=name, role="engineer", provider="openai", model="gpt-5",
            repo_path=self.repo, base_ref="main", budget_cost_cents=1000)

    def event(self, session_id: int, kind: str = "llm.turn", payload=None, *,
              at: int, task_id: int | None = None,
              tokens_in: int = 0, tokens_out: int = 0) -> int:
        self.clock.move(at)
        out = self.store.record_event(session_id, kind, payload, task_id=task_id,
                                      tokens_in=tokens_in, tokens_out=tokens_out)
        return int(out["id"])

    def task(self, title: str, *, at: int, session_id: int | None = None) -> int:
        self.clock.move(at)
        return self.store.enqueue_task(title=title, prompt="do the work",
                                       assigned_session_id=session_id)

    def claim(self, session_id: int, task_id: int) -> None:
        claimed = self.store.claim_task(session_id, task_id)
        assert claimed is not None, "the task was not given to the session"

    def system_job(self, job: str = "digest", status: str = "ok", *,
                   at: int, error: str | None = None) -> None:
        from ops_dashboard import db

        with db.db() as conn:
            conn.execute(
                "INSERT INTO system_job_runs (job, status, error, duration_ms, ran_at, "
                "summary, kind) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (job, status, error, None, at, None, "scheduled"))

    def agent_job(self, name: str = "the job of the agent", status: str = "ok", *,
                  at: int, error: str | None = None, cost: float = 0.0) -> None:
        from ops_dashboard import agent_jobs, db

        job = agent_jobs.save_job(name=name, cron="0 4 * * *", task_kind="named",
                                  task_title="the work of the night")
        with db.db() as conn:
            conn.execute(
                "INSERT INTO agent_job_runs (job_id, job_name, status, error, kind, "
                "session_id, task_id, metric, summary, cost_cents, duration_ms, started, "
                "ran_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (int(job["id"]), name, status, error, "scheduled", 0, 0, None, None,
                 cost, None, 0, at))

    def retired_rule(self, text: str = "a rule that never helped", *, at: int) -> None:
        """A rule the product retired during the night, with its verdict."""
        from ops_dashboard import db

        with db.db() as conn:
            conn.execute(
                "INSERT INTO lessons (text, scope, status, source_kind, created_at, "
                "updated_at) VALUES (?, 'global', 'archived', 'manual', ?, ?)",
                (text, at, at))
            lid = int(conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"])
            conn.execute(
                "INSERT INTO learning_rule_events (kind, ref_id, event, detail, created_at) "
                "VALUES ('lesson', ?, 'retired', ?, ?)", (lid, "the rate said no", at))
            conn.execute(
                "INSERT INTO learning_outcomes (kind, ref_id, outcome, rescued, session_id, "
                "task_id, created_at) VALUES ('lesson', ?, 'neutral', 0, 0, 0, ?)", (lid, at))


@pytest.fixture()
def loop(env, tmp_path):
    """The loop of a night, with a clock the test moves by hand."""
    from ops_dashboard.sessions.store import SessionStore

    clock = _Clock(_at(NIGHT, 1))
    store = SessionStore(clock=clock)
    repo = store.mark_repo(str(tmp_path / "repo"), project_key="demo")
    store.set_model_price("openai", "gpt-5", in_cents_per_mtok=1000.0,
                          out_cents_per_mtok=2000.0)
    return _Loop(store, clock, repo)


def _accepted_by_hand(loop: _Loop, task_id: int, session_id: int, *, at: int) -> None:
    """The marks the review of the owner leaves on a task it carried by hand.

    The store writes the mark on the summary of the task and the route
    writes the event of the review: the report reads both, exactly as the
    learning reads them.
    """
    from ops_dashboard import db

    with db.db() as conn:
        conn.execute(
            "UPDATE session_tasks SET status = 'done', result_summary = ?, updated_at = ? "
            "WHERE id = ?",
            ("the work of the owner\n\n[accepted by user: done by hand]", at, task_id))
    loop.event(session_id, "task.reviewed", {"decision": "accept"}, at=at, task_id=task_id)


# ── the four cases ──────────────────────────────────────────────────────────

def test_a_night_with_work_is_told(env, loop):
    """A night where the loop worked: the report says what it did."""
    from ops_dashboard import night

    sid = loop.session("the worker", at=_at(NIGHT, 2))
    loop.event(sid, "llm.turn", {"ok": True}, at=_at(NIGHT, 2, 5),
               tokens_in=1000, tokens_out=500)
    tid = loop.task("the task of the night", at=_at(NIGHT, 2, 10), session_id=sid)
    loop.claim(sid, tid)
    loop.move(_at(NIGHT, 2, 20))
    loop.store.set_task_status(tid, sid, "done", result_summary="the work is done")
    loop.event(sid, "session.closed", {"task_status": "done"}, at=_at(NIGHT, 3), task_id=tid)
    loop.move(_at(NIGHT, 3))
    loop.store.set_session_status(sid, "closed")
    loop.system_job("digest", "ok", at=_at(NIGHT, 7))
    loop.agent_job("the nightly job", "ok", at=_at(NIGHT, 4), cost=12.5)

    report = night.build_report(NIGHT, store=loop.store)

    assert report["empty"] is False
    assert report["ok"] is True
    assert report["sessions"]["ran"] == 1
    assert report["sessions"]["closed"] == 1
    assert report["tasks"]["closed"] == 1
    assert report["tasks"]["rescued"] == 0
    assert report["jobs"]["ran"] == 2
    assert report["jobs"]["failed"] == 0
    assert report["failures"] == []
    assert report["cost_cents"] > 0

    md = night.render_markdown(report)
    assert "The night of 2026-12-12" in md
    assert "1 session(s) ran" in md
    assert "1 task(s) closed" in md


def test_an_empty_night_is_an_empty_report(env, loop):
    """A night with nothing is a night with nothing: the report says so."""
    from ops_dashboard import night

    report = night.build_report(NIGHT, store=loop.store)

    assert report["empty"] is True
    assert report["sessions"]["ran"] == 0
    assert report["tasks"]["closed"] == 0
    assert report["tasks"]["rescued"] == 0
    assert report["jobs"]["ran"] == 0
    assert report["rules"]["retired"] == 0
    assert report["failures"] == []

    md = night.render_markdown(report)
    assert "Nothing happened" in md
    assert "The night of 2026-12-12" in md


def test_a_failure_of_the_night_is_a_failure(env, loop):
    """A failure of the night is a failure, and it is named."""
    from ops_dashboard import night

    sid = loop.session("the worker", at=_at(NIGHT, 2))
    loop.event(sid, "llm.turn", {"ok": False}, at=_at(NIGHT, 2, 5))
    tid = loop.task("the task that did not come through", at=_at(NIGHT, 2, 10),
                    session_id=sid)
    loop.claim(sid, tid)
    loop.move(_at(NIGHT, 2, 20))
    loop.store.set_task_status(tid, sid, "failed", result_summary="the model gave up")
    loop.event(sid, "session.failed", {"task_status": "failed"},
               at=_at(NIGHT, 2, 30), task_id=tid)
    loop.move(_at(NIGHT, 2, 30))
    loop.store.set_session_status(sid, "failed", last_error="the model gave up")
    loop.system_job("digest", "error", at=_at(NIGHT, 7), error="the webhook refused it")

    report = night.build_report(NIGHT, store=loop.store)

    assert report["empty"] is False
    assert report["sessions"]["failed"] == 1
    assert report["tasks"]["failed"] == 1
    assert report["jobs"]["failed"] == 1
    kinds = {f["kind"] for f in report["failures"]}
    assert kinds == {"session", "task", "job"}

    md = night.render_markdown(report)
    assert "What failed" in md
    assert "the webhook refused it" in md
    assert "the model gave up" in md


def test_a_task_rescued_by_hand_is_not_a_success_of_the_loop(env, loop):
    """A task a hand carried is closed, and it is not a success of the loop."""
    from ops_dashboard import night

    # a task the loop carried on its own
    sid1 = loop.session("the worker", at=_at(NIGHT, 1))
    tid1 = loop.task("the task the loop carried", at=_at(NIGHT, 1, 5), session_id=sid1)
    loop.claim(sid1, tid1)
    loop.move(_at(NIGHT, 1, 20))
    loop.store.set_task_status(tid1, sid1, "done", result_summary="the loop did it")
    loop.event(sid1, "session.closed", {"task_status": "done"},
               at=_at(NIGHT, 1, 30), task_id=tid1)
    loop.move(_at(NIGHT, 1, 30))
    loop.store.set_session_status(sid1, "closed")

    # a task the session could not finish and a hand carried
    sid2 = loop.session("the other worker", at=_at(NIGHT, 2))
    tid2 = loop.task("the task a hand carried", at=_at(NIGHT, 2, 5), session_id=sid2)
    loop.claim(sid2, tid2)
    loop.move(_at(NIGHT, 2, 20))
    loop.store.set_task_status(tid2, sid2, "failed", result_summary="the model gave up")
    loop.event(sid2, "session.failed", {"task_status": "failed"},
               at=_at(NIGHT, 2, 30), task_id=tid2)
    _accepted_by_hand(loop, tid2, sid2, at=_at(NIGHT, 4))

    report = night.build_report(NIGHT, store=loop.store)

    assert report["tasks"]["closed"] == 2
    assert report["tasks"]["rescued"] == 1
    rescued = [t["id"] for t in report["tasks"]["items"] if t["rescued"]]
    assert rescued == [tid2]

    md = night.render_markdown(report)
    assert "carried by hand" in md


def test_the_rescue_the_learning_knows_is_the_rescue_of_the_report(env, loop):
    """The learning owns the fact that a hand carried a task: the report of
    the night reads the same fact, so the two pages never disagree."""
    from ops_dashboard import db, night

    sid = loop.session("the worker", at=_at(NIGHT, 2))
    tid = loop.task("the task a hand carried", at=_at(NIGHT, 2, 5), session_id=sid)
    loop.claim(sid, tid)
    loop.move(_at(NIGHT, 2, 20))
    loop.store.set_task_status(tid, sid, "done", result_summary="the work of the owner")
    with db.db() as conn:
        conn.execute(
            "INSERT INTO learning_outcomes (kind, ref_id, outcome, rescued, session_id, "
            "task_id, created_at) VALUES ('lesson', 1, 'neutral', 1, ?, ?, ?)",
            (sid, tid, _at(NIGHT, 3)))

    report = night.build_report(NIGHT, store=loop.store)

    assert report["tasks"]["closed"] == 1
    assert report["tasks"]["rescued"] == 1


# ── the promises around the report ──────────────────────────────────────────

def test_the_report_says_which_night_it_is_about(env, loop):
    """The report of the night of the 12th is about the 12th, and never about
    the numbers of another night."""
    from ops_dashboard import night

    sid = loop.session("the worker", at=_at(OTHER, 2))
    loop.event(sid, "llm.turn", {"ok": True}, at=_at(OTHER, 2, 5), tokens_in=1000)
    loop.move(_at(OTHER, 2, 30))
    loop.store.set_session_status(sid, "closed")

    other = night.build_report(OTHER, store=loop.store)
    assert other["date"] == "2026-12-11"
    assert other["sessions"]["ran"] == 1
    assert other["empty"] is False

    tonight = night.build_report(NIGHT, store=loop.store)
    assert tonight["date"] == "2026-12-12"
    assert tonight["sessions"]["ran"] == 0
    assert tonight["empty"] is True

    md = night.render_markdown(tonight)
    assert "The night of 2026-12-12" in md


def test_the_window_of_a_night_is_the_day_itself(env, loop):
    """The night of a day is that day, from its first minute to its last."""
    from ops_dashboard import night

    start, end = night.window_of(NIGHT)
    assert start == _at(NIGHT, 0)
    assert end == start + 86400
    assert night.last_night(dt.date(2026, 12, 13)) == NIGHT


def test_a_report_that_cannot_be_written_says_so(env, loop, monkeypatch):
    """A part that cannot be read is said in the report, and the rest of the
    night still counts."""
    from ops_dashboard import night
    from ops_dashboard.learning import impact

    sid = loop.session("the worker", at=_at(NIGHT, 2))
    loop.event(sid, "llm.turn", {"ok": True}, at=_at(NIGHT, 2, 5), tokens_in=1000)

    def broken(*args, **kwargs):
        raise RuntimeError("the database did not answer")

    monkeypatch.setattr(impact, "report", broken)

    report = night.build_report(NIGHT, store=loop.store)

    assert report["ok"] is False
    assert report["errors"]
    assert report["sessions"]["ran"] == 1     # the rest of the night still counts
    md = night.render_markdown(report)
    assert "could not be written" in md


# ── the report reaches the person ───────────────────────────────────────────

def test_the_digest_of_the_morning_carries_the_report(env, loop):
    """The digest is how the report of the night reaches the person: it is
    the first thing of it, and it carries the same numbers."""
    from ops_dashboard.indexers import digest

    sid = loop.session("the worker", at=_at(NIGHT, 2))
    loop.event(sid, "llm.turn", {"ok": True}, at=_at(NIGHT, 2, 5),
               tokens_in=1000, tokens_out=500)
    tid = loop.task("the task of the night", at=_at(NIGHT, 2, 10), session_id=sid)
    loop.claim(sid, tid)
    loop.move(_at(NIGHT, 2, 20))
    loop.store.set_task_status(tid, sid, "done", result_summary="the work is done")
    loop.event(sid, "session.closed", {"task_status": "done"}, at=_at(NIGHT, 3), task_id=tid)
    loop.move(_at(NIGHT, 3))
    loop.store.set_session_status(sid, "closed")

    md = digest.build_markdown(NIGHT)

    assert "The night of 2026-12-12" in md
    assert "1 session(s) ran" in md
    assert "1 task(s) closed" in md
    # The report is the first thing of the digest: it is what the person
    # did not see.
    assert md.index("The night of") < md.index("Revenue")


def test_the_digest_survives_a_report_that_cannot_be_written(env, loop, monkeypatch):
    """The report does not become a new chore that fails: the digest says it
    could not be written, and the rest of the morning stands."""
    from ops_dashboard import night
    from ops_dashboard.indexers import digest

    def broken(*args, **kwargs):
        raise RuntimeError("the database did not answer")

    monkeypatch.setattr(night, "build_report", broken)

    md = digest.build_markdown(NIGHT)

    assert "could not be written" in md
    assert "Revenue" in md


# ── the door of the report: the API and the page ────────────────────────────

def _req(base: str, path: str, method: str = "GET"):
    """(status, the body, the content type, the headers) of a request."""
    req = urllib.request.Request(f"{base}{path}", method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read(), r.headers.get("Content-Type"), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type"), e.headers


@pytest.fixture()
def server(tmp_path, monkeypatch):
    """The real handler on an ephemeral port, on a throwaway machine."""
    from ops_dashboard import db as _db
    from ops_dashboard.server import DashboardHandler

    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "night.db")
    _db.init_db()
    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OPS_SECRETS_DIR", str(tmp_path / "secrets"))
    monkeypatch.setenv("OPS_DISABLE_KEYCHAIN", "1")

    servers: list[ThreadingHTTPServer] = []

    def start() -> str:
        class Handler(DashboardHandler):
            def log_message(self, *args):
                pass

        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        httpd.daemon_threads = True
        servers.append(httpd)
        threading.Thread(target=httpd.serve_forever, kwargs=dict(poll_interval=0.02),
                         daemon=True).start()
        return "http://127.0.0.1:" + str(port)

    yield start
    for httpd in servers:
        httpd.shutdown()


def test_the_api_serves_the_report_of_the_night(server):
    """The phone reads the same answer as the page."""
    st, body, ctype, _ = _req(server(), "/api/night-report?date=2026-12-12")

    assert st == 200
    assert "application/json" in ctype
    data = json.loads(body)
    assert data["ok"] is True
    assert data["date"] == "2026-12-12"
    assert data["report"]["date"] == "2026-12-12"
    assert "The night of 2026-12-12" in data["markdown"]


def test_the_api_of_the_report_never_shows_a_traceback(server):
    """The page asks this answer on every visit: a broken answer is a broken
    page, never a 500 with the traceback of the server."""
    st, body, _, _ = _req(server(), "/api/night-report?date=northwind")

    assert st == 400
    assert json.loads(body)["error"] == "bad_date"
    assert b"Traceback" not in body


def test_the_page_of_the_night_is_a_page(server):
    """The page the person opens in the morning."""
    st, body, ctype, headers = _req(server(), "/night")

    assert st == 200
    assert "text/html" in ctype
    assert b"/night.js" in body
    assert b"/night.css" in body
    assert "Content-Security-Policy" in headers
    # the page asks the API of the report for the night it is about
    assert "/api/night-report" in (WEB / "night.js").read_text(encoding="utf-8")


def test_the_styles_of_the_page_are_served(server):
    """A page whose CSS the server does not know opens without a style."""
    st, body, ctype, _ = _req(server(), "/night.css")

    assert st == 200
    assert "text/css" in ctype
    assert body


# ── the surface of the report ───────────────────────────────────────────────

def test_the_report_is_in_the_navigation_of_the_app():
    """The page is one of the doors of the app."""
    nav = (WEB / "app-nav.js").read_text(encoding="utf-8")
    assert "'/night'" in nav
    assert "nav.night" in nav


def test_the_page_speaks_the_two_languages():
    """A word in one language and not in the other is English in the panel."""
    en = json.loads((WEB / "i18n" / "night.en.json").read_text(encoding="utf-8"))["night"]
    es = json.loads((WEB / "i18n" / "night.es.json").read_text(encoding="utf-8"))["night"]
    assert set(en) == set(es)
    assert len(en) > 20
