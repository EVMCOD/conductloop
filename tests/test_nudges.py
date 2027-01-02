"""The assistant speaks first (plan step 7, 12.1): the heartbeat.

Between one morning briefing and the next nothing looked at the businesses.
The heartbeat (a system job, every 15 minutes) finds what is worth telling
the owner, keeps each thing by a stable key and tells it once. At night only
what is urgent is told; the rest waits for the morning. It decides and keeps;
sending it to a channel is a later step.

The sources are stubbed where a test is about the rules of the heartbeat, and
real where a test is about a source (the writes, the calendar).
"""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
import threading
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from ops_dashboard import db as dbmod
from ops_dashboard import migrations, nudges


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(dbmod, "DB_PATH", tmp_path / "nudges.db")
    dbmod.init_db()
    monkeypatch.setattr(nudges, "_words", lambda: nudges._WORDS["en"])
    yield


def _at(hour: int, minute: int = 0, day: int = 2) -> int:
    return int(dt.datetime(2027, 1, day, hour, minute).timestamp())


def _only(monkeypatch, items: list[dict]) -> None:
    """The heartbeat sees exactly these things, and nothing of the database."""
    monkeypatch.setattr(nudges, "_anomalies", lambda ts: [i for i in items if i["kind"] == "anomaly"])
    monkeypatch.setattr(nudges, "_portfolio", lambda ts: [i for i in items if i["kind"] in ("goal", "dormant")])
    monkeypatch.setattr(nudges, "_writes", lambda ts: [i for i in items if i["kind"] == "write"])
    monkeypatch.setattr(nudges, "_events", lambda ts: [i for i in items if i["kind"] == "event"])
    monkeypatch.setattr(nudges, "_goal_work", lambda ts: [i for i in items if i["kind"] == "goal_work"])


DROP = {"key": "anomaly:acme:ga_users:2027-01-01", "kind": "anomaly", "project_key": "acme",
        "text": "Acme Shop GA users ↓ -60%"}
WRITE = {"key": "write:1", "kind": "write", "project_key": None, "text": "A write waits"}


def test_the_table_of_the_nudges_is_created():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    nudges_mig = dict((n, fn) for n, _d, fn in migrations.MIGRATIONS)[79]
    nudges_mig(conn)
    nudges_mig(conn)  # idempotent
    cols = {r[1] for r in conn.execute("PRAGMA table_info(nudges)")}
    assert {"key", "kind", "project_key", "text", "urgent", "created_at", "told_at"} <= cols


def test_a_new_thing_is_told_once(env, monkeypatch):
    _only(monkeypatch, [DROP])
    first = nudges.beat(_at(10))
    assert [n["text"] for n in first] == ["Acme Shop GA users ↓ -60%"]
    assert first[0]["told_at"] == _at(10)
    assert nudges.beat(_at(10, 15)) == []


def test_a_day_without_news_is_silence(env, monkeypatch):
    _only(monkeypatch, [])
    assert nudges.beat(_at(10)) == []
    assert nudges.recent() == []


def test_the_night_keeps_what_is_not_urgent_for_the_morning(env, monkeypatch):
    _only(monkeypatch, [DROP, WRITE])
    night = nudges.beat(_at(23))
    assert [n["kind"] for n in night] == ["write"]          # urgent: told at once
    assert nudges.beat(_at(3, day=3)) == []                  # still night
    morning = nudges.beat(_at(8, day=3))
    assert [n["kind"] for n in morning] == ["anomaly"]       # the first beat of the morning
    assert nudges.quiet(_at(22)) and nudges.quiet(_at(7, 59)) and not nudges.quiet(_at(8))


def test_a_source_that_breaks_does_not_silence_the_others(env, monkeypatch):
    _only(monkeypatch, [DROP])

    def broken(ts):
        raise RuntimeError("the calendar is gone")

    monkeypatch.setattr(nudges, "_events", broken)
    assert [n["kind"] for n in nudges.beat(_at(10))] == ["anomaly"]


def test_a_write_that_waits_is_told_with_who_asked(env, monkeypatch):
    from ops_dashboard import connector_actions

    monkeypatch.setattr(nudges, "_anomalies", lambda ts: [])
    monkeypatch.setattr(nudges, "_portfolio", lambda ts: [])
    now = _at(10)
    rows = [{"id": 7, "created_at": now - 15 * 60, "summary": "Send the offer to lead@example.com",
             "seat_name": "Ana", "seat_role": "writer"},
            {"id": 8, "created_at": now - 2 * 60, "summary": "Too young to be told",
             "seat_name": None, "seat_role": None}]
    monkeypatch.setattr(connector_actions, "list_actions", lambda status="pending", now=None: rows)
    told = nudges.beat(now)
    assert [n["key"] for n in told] == ["write:7"]
    assert "Ana (writer)" in told[0]["text"] and "09:45" in told[0]["text"]
    assert told[0]["urgent"] is True


def test_an_event_about_to_start_is_told(env, monkeypatch):
    monkeypatch.setattr(nudges, "_anomalies", lambda ts: [])
    monkeypatch.setattr(nudges, "_portfolio", lambda ts: [])
    monkeypatch.setattr(nudges, "_writes", lambda ts: [])
    now = _at(10)
    with dbmod.get_connection() as conn:
        for uid, title, starts, all_day in (("e1", "Call with the supplier", now + 20 * 60, 0),
                                            ("e2", "Later today", now + 3 * 3600, 0),
                                            ("e3", "Holiday", now + 10 * 60, 1),
                                            ("e4", "Already started", now - 60, 0)):
            conn.execute("INSERT INTO calendar_events (uid, title, starts_at, all_day, source, created_at)"
                         " VALUES (?, ?, ?, ?, 'test', 0)", (uid, title, starts, all_day))
        conn.commit()
    told = nudges.beat(now)
    assert [n["text"] for n in told] == ["In 20 min: Call with the supplier"]


def test_a_goal_behind_that_nobody_works_on_and_a_sleeping_ceo_are_told(env, monkeypatch):
    from ops_dashboard import boardroom

    monkeypatch.setattr(nudges, "_anomalies", lambda ts: [])
    monkeypatch.setattr(nudges, "_writes", lambda ts: [])
    monkeypatch.setattr(nudges, "_events", lambda ts: [])
    now = _at(10)
    goal = {"metric": "revenue_7d", "label": "Revenue, last 7 days", "target": 50000, "current": 32000,
            "status": "behind", "tasks": []}
    worked = dict(goal, metric="sessions_7d", label="Sessions", tasks=[{"task_id": 1}])
    monkeypatch.setattr(boardroom, "portfolio", lambda: {"projects": [{
        "key": "acme", "name": "Acme Shop", "goals": [goal, worked],
        "ceo": {"id": 3, "name": "Atlas", "status": "dormant", "last_active_at": now - 8 * 86400,
                "last_msg_at": None}}]})
    texts = [n["text"] for n in nudges.beat(now)]
    assert texts == ["Acme Shop: Revenue, last 7 days is at 320 of 500, behind, and nobody is working on it.",
                     "Acme Shop: its CEO, Atlas, has done nothing for 8 days."]


def test_a_ceo_named_after_its_business_is_not_read_twice(env, monkeypatch):
    from ops_dashboard import boardroom

    monkeypatch.setattr(nudges, "_anomalies", lambda ts: [])
    monkeypatch.setattr(nudges, "_writes", lambda ts: [])
    monkeypatch.setattr(nudges, "_events", lambda ts: [])
    now = _at(10)
    monkeypatch.setattr(boardroom, "portfolio", lambda: {"projects": [
        {"key": "acme", "name": "Acme Shop", "goals": [],
         "ceo": {"id": 3, "name": "Acme Shop CEO", "status": "dormant", "last_active_at": now - 183 * 86400}},
        {"key": "tide", "name": "Tide", "goals": [],
         "ceo": {"id": 4, "name": "", "status": "dormant", "last_active_at": now - 9 * 86400}},
    ]})
    texts = [n["text"] for n in nudges.beat(now)]
    assert texts == ["Acme Shop: its CEO has done nothing for 183 days.",
                     "Tide: its CEO has done nothing for 9 days."]
    # Told once: the same quiet spell is not told again the next morning.
    assert nudges.beat(now + 86400) == []


def test_goal_work_that_waits_for_the_owner_or_failed_is_told_once(env, monkeypatch):
    import time

    from ops_dashboard import business_goals, db_revenue
    from ops_dashboard import projects as projects_mod
    from ops_dashboard.projects import Project

    monkeypatch.setattr(projects_mod, "PROJECTS", [Project(key="acme", name="Acme Shop", aliases=[])])
    for source in ("_anomalies", "_portfolio", "_writes", "_events"):
        monkeypatch.setattr(nudges, source, lambda ts: [])
    monkeypatch.setattr(nudges, "quiet", lambda ts: False)
    business_goals.set_goal("acme", "revenue_7d", 50000)
    source_id = db_revenue.add_revenue_source("acme stripe", "stripe", "acme")
    db_revenue.insert_revenue_event(
        source_id=source_id, source_type="stripe", project_key="acme", external_id="acme-1",
        event_type="payment_succeeded", amount_cents=32000, currency="eur", status="succeeded",
        occurred_at=int(time.time()) - 86400)
    research, offer = business_goals.plan_work("acme")
    dbmod.update_task(offer["task_id"], status="needs_approval")
    dbmod.update_task(research["task_id"], status="done")       # done work is the briefing's
    now = int(time.time())
    assert [n["text"] for n in nudges.beat(now)] == [
        "Acme Shop: the work of a goal waits for your approval: " + offer["title"]]
    assert nudges.beat(now + 60) == []                           # told once
    dbmod.update_task(research["task_id"], status="error")      # a run of it failed later
    assert [n["text"] for n in nudges.beat(now + 120)] == [
        "Acme Shop: a task of a goal failed: " + research["title"]]


def test_the_words_follow_the_language(env, monkeypatch):
    monkeypatch.setattr(nudges, "_words", lambda: nudges._WORDS["es"])
    monkeypatch.setattr(nudges, "_anomalies", lambda ts: [])
    monkeypatch.setattr(nudges, "_portfolio", lambda ts: [])
    monkeypatch.setattr(nudges, "_writes", lambda ts: [])
    now = _at(10)
    with dbmod.get_connection() as conn:
        conn.execute("INSERT INTO calendar_events (uid, title, starts_at, all_day, source, created_at)"
                     " VALUES ('e1', 'Cita', ?, 0, 'test', 0)", (now + 5 * 60,))
        conn.commit()
    assert nudges.beat(now)[0]["text"] == "En 5 min: Cita"
    assert set(nudges._WORDS["es"]) == set(nudges._WORDS["en"])


def test_the_heartbeat_runs_every_fifteen_minutes():
    from ops_dashboard import scheduler

    jobs = {name: spec for name, spec, _fn in scheduler._system_jobs()}
    assert jobs["heartbeat"] == "*/15 * * * *"


def test_the_recent_nudges_are_served(env, monkeypatch):
    from ops_dashboard.server import DashboardHandler

    _only(monkeypatch, [DROP])
    nudges.beat(_at(10))

    class _Quiet(DashboardHandler):
        def log_message(self, *_a):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Quiet)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{httpd.server_port}/api/nudges", timeout=10) as r:
            body = json.loads(r.read().decode("utf-8"))
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert body["ok"] is True
    assert [n["key"] for n in body["items"]] == [DROP["key"]]
