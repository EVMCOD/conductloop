"""The tool of the agents writes a todo with the day it is due.

"Remind me on Friday to call Ana" is a todo of the person with a day: the
morning briefing of that day lists it among the tasks due today.
"""
from __future__ import annotations

import os
import time
from datetime import date, datetime
from datetime import time as dtime

import pytest

from ops_dashboard import briefing, tools


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setenv("OPS_VAULT_ROOT", str(tmp_path / "vault"))
    (tmp_path / "vault").mkdir()
    import ops_dashboard.db as _db
    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "t.db")
    _db.init_db()
    monkeypatch.setattr("ops_dashboard.i18n.current_locale", lambda: "en")
    old = os.environ.get("TZ")
    os.environ["TZ"] = "Europe/Madrid"
    time.tzset()
    yield _db
    if old is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = old
    time.tzset()


def _due_of(db, tid: int):
    with db.get_connection() as conn:
        return conn.execute("SELECT due_date FROM user_todos WHERE id = ?", (tid,)).fetchone()[0]


def test_the_day_is_the_start_of_the_local_day(env):
    out = tools.call("create_todo", {"text": "Call Ana", "due": "2027-01-08", "confirm": True})
    assert out["ok"] is True, out
    assert out["result"]["due"] == "2027-01-08"
    want = int(datetime.combine(date(2027, 1, 8), dtime.min).astimezone().timestamp())
    assert _due_of(env, out["result"]["id"]) == want


def test_a_todo_without_a_day_has_none(env):
    out = tools.call("create_todo", {"text": "Call Ana", "confirm": True})
    assert out["ok"] is True, out
    assert out["result"]["due"] is None
    assert _due_of(env, out["result"]["id"]) is None


def test_a_day_that_is_not_a_date_is_refused_and_nothing_is_written(env):
    out = tools.call("create_todo", {"text": "Call Ana", "due": "next friday", "confirm": True})
    assert out["ok"] is False
    assert "YYYY-MM-DD" in out["error"]
    with env.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM user_todos").fetchone()[0] == 0


def test_the_reminder_is_in_the_briefing_of_its_day_and_not_before(env):
    tools.call("create_todo", {"text": "Call Ana", "due": "2027-01-08", "confirm": True})
    assert "Call Ana" in briefing.compose(date(2027, 1, 8))
    assert "Due today" not in briefing.compose(date(2027, 1, 7))


def test_the_schema_tells_the_model_about_the_day():
    spec = next(t for t in tools.TOOLS if t["name"] == "create_todo")
    assert "due" in spec["input_schema"]["properties"]
    assert "YYYY-MM-DD" in spec["input_schema"]["properties"]["due"]["description"]
