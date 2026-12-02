"""The backlog of ideas the team captured on the fly.

``ops_dashboard/db_ideas.py`` was split out of ``db.py``. These tests pin
what the move must not change:

* ``db.py`` still re-exports the names, so every ``db.<name>`` caller keeps
  working -- and the implementation really lives in the new module now;
* the new module can be imported on its own (no circular import);
* a captured idea keeps its content, its business and its tags, and starts
  in the state ``new``;
* a captured idea is logged in the activity feed;
* the list is newest first, and it can be narrowed by state and by business;
* a change only writes the four known fields, and a removal reports whether
  a row was really there;
* the summary counts the ideas by state.

The people in the fixtures are fictional on purpose (``alex``, ``northwind``):
no name of the team is used here.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

HELPERS = (
    "add_idea",
    "delete_idea",
    "idea_summary",
    "list_ideas",
    "update_idea",
)


@pytest.fixture()
def db(tmp_path, monkeypatch):
    from ops_dashboard import db as _db

    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "ideas.db")
    _db.init_db()
    return _db


def _rows(db, sql: str, params: tuple = ()) -> list[dict]:
    with db.db() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def _insert(db, content: str, *, created_at: int, project_key: str | None = None,
            status: str = "new", tags: list[str] | None = None) -> int:
    """Put an idea in the table with a known creation time.

    ``add_idea`` stamps ``created_at`` with the current second, so two ideas
    captured in the same second cannot be told apart by the order of the
    list. The rows that test the order are inserted by hand instead.
    """
    with db.db() as conn:
        cur = conn.execute(
            "INSERT INTO ideas (content, project_key, tags, status, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (content, project_key, json.dumps(tags or []), status, created_at, created_at),
        )
        return int(cur.lastrowid or 0)


# --------------------------------------------------------------- the move ---

def test_db_reexports_the_idea_helpers():
    """``db.<name>`` must keep working: the names are re-exported, and the
    implementation is the one of the new module (not a stale copy)."""
    import ops_dashboard.db as db
    import ops_dashboard.db_ideas as di

    for name in HELPERS:
        assert getattr(db, name) is getattr(di, name), f"db.{name} is not the db_ideas one"
        assert getattr(di, name).__module__ == "ops_dashboard.db_ideas"


def test_the_new_module_is_imported_on_its_own():
    """``import ops_dashboard.db_ideas`` must not blow up.

    The module reaches for ``db.py`` lazily, so there is no circular import:
    importing it first would leave ``db.py`` importing names that do not exist
    yet.
    """
    repo = Path(__file__).resolve().parents[1]
    proc = subprocess.run(
        [sys.executable, "-c", "import ops_dashboard.db_ideas as di; print(di.add_idea.__module__)"],
        cwd=repo, capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "ops_dashboard.db_ideas"


# ---------------------------------------------------------------- capture ---

def test_add_idea_returns_a_new_id(db):
    idea_id = db.add_idea("ship the release notes of alex")
    assert idea_id > 0


def test_a_captured_idea_keeps_its_content_and_its_business(db):
    db.add_idea("ship the release notes of alex", project_key="alex")

    rows = _rows(db, "SELECT * FROM ideas")
    assert len(rows) == 1
    assert rows[0]["content"] == "ship the release notes of alex"
    assert rows[0]["project_key"] == "alex"


def test_a_captured_idea_starts_in_the_state_new(db):
    db.add_idea("ship the release notes of alex")

    rows = _rows(db, "SELECT status FROM ideas")
    assert rows[0]["status"] == "new"


def test_the_tags_of_a_captured_idea_are_kept(db):
    db.add_idea("ship the release notes of alex", tags=["release", "notes"])

    rows = _rows(db, "SELECT tags FROM ideas")
    assert json.loads(rows[0]["tags"]) == ["release", "notes"]


def test_a_captured_idea_has_no_tags_when_none_are_given(db):
    db.add_idea("ship the release notes of alex")

    rows = _rows(db, "SELECT tags FROM ideas")
    assert json.loads(rows[0]["tags"]) == []


def test_a_captured_idea_is_logged_in_the_activity_feed(db):
    db.add_idea("ship the release notes of alex", project_key="alex")

    rows = _rows(db, "SELECT kind, summary, project_key FROM activity_feed")
    assert len(rows) == 1
    assert rows[0]["kind"] == "idea_added"
    assert rows[0]["summary"] == "ship the release notes of alex"
    assert rows[0]["project_key"] == "alex"


def test_the_log_of_a_captured_idea_is_cut_to_a_hundred_characters(db):
    db.add_idea("x" * 250)

    rows = _rows(db, "SELECT summary FROM activity_feed")
    assert len(rows[0]["summary"]) == 100


# ------------------------------------------------------------------- list ---

def test_the_list_is_newest_first(db):
    _insert(db, "the oldest idea of alex", created_at=1000)
    _insert(db, "the newest idea of alex", created_at=3000)
    _insert(db, "the middle idea of alex", created_at=2000)

    contents = [r["content"] for r in db.list_ideas()]
    assert contents == [
        "the newest idea of alex",
        "the middle idea of alex",
        "the oldest idea of alex",
    ]


def test_the_list_can_be_narrowed_by_state(db):
    _insert(db, "an idea of alex in progress", created_at=2000, status="in_progress")
    _insert(db, "an idea of alex done", created_at=1000, status="done")

    rows = db.list_ideas(status="in_progress")
    assert [r["content"] for r in rows] == ["an idea of alex in progress"]


def test_the_list_can_be_narrowed_by_business(db):
    _insert(db, "an idea of alex", created_at=2000, project_key="alex")
    _insert(db, "an idea of northwind", created_at=1000, project_key="northwind")

    rows = db.list_ideas(project_key="northwind")
    assert [r["content"] for r in rows] == ["an idea of northwind"]


def test_the_list_of_an_empty_table_is_empty(db):
    assert db.list_ideas() == []


def test_the_list_honours_the_limit(db):
    _insert(db, "an idea of alex", created_at=3000)
    _insert(db, "another idea of alex", created_at=2000)
    _insert(db, "a third idea of alex", created_at=1000)

    assert len(db.list_ideas(limit=2)) == 2


def test_the_tags_of_a_listed_idea_come_back_as_a_list(db):
    _insert(db, "an idea of alex", created_at=1000, tags=["release", "notes"])

    row = db.list_ideas()[0]
    assert row["tags"] == ["release", "notes"]


def test_a_row_with_broken_tags_does_not_break_the_list(db):
    """A row written by an older version (or by hand) must not take the
    whole list down: the tags fall back to an empty list."""
    _insert(db, "an idea of alex", created_at=1000)
    with db.db() as conn:
        conn.execute("UPDATE ideas SET tags = ?", ("{not json",))

    assert db.list_ideas()[0]["tags"] == []


# ----------------------------------------------------------------- change ---

def test_update_idea_changes_the_content(db):
    idea_id = db.add_idea("the old text of the idea of alex")

    assert db.update_idea(idea_id, content="the new text of the idea of alex") is True
    assert db.list_ideas()[0]["content"] == "the new text of the idea of alex"


def test_update_idea_changes_the_state(db):
    idea_id = db.add_idea("an idea of alex")

    assert db.update_idea(idea_id, status="in_progress") is True
    assert db.list_ideas()[0]["status"] == "in_progress"


def test_update_idea_changes_the_business(db):
    idea_id = db.add_idea("an idea of alex", project_key="alex")

    assert db.update_idea(idea_id, project_key="northwind") is True
    assert db.list_ideas()[0]["project_key"] == "northwind"


def test_update_idea_writes_the_tags_as_a_json_array(db):
    idea_id = db.add_idea("an idea of alex")

    assert db.update_idea(idea_id, tags=["release"]) is True
    assert db.list_ideas()[0]["tags"] == ["release"]


def test_update_idea_ignores_a_field_it_does_not_know(db):
    """An unknown field is dropped, not written: the query only carries the
    columns of the table."""
    idea_id = db.add_idea("an idea of alex")

    assert db.update_idea(idea_id, content="the new text", nope="ignored") is True
    assert db.list_ideas()[0]["content"] == "the new text"
    assert "nope" not in _rows(db, "SELECT * FROM ideas")[0]


def test_update_idea_without_a_field_changes_nothing(db):
    idea_id = db.add_idea("an idea of alex")

    assert db.update_idea(idea_id) is False
    assert db.list_ideas()[0]["content"] == "an idea of alex"


def test_update_idea_of_an_unknown_id_reports_nothing_changed(db):
    assert db.update_idea(4242, content="an idea of alex") is False


# ---------------------------------------------------------------- removal ---

def test_delete_idea_removes_the_row(db):
    idea_id = db.add_idea("an idea of alex")

    assert db.delete_idea(idea_id) is True
    assert db.list_ideas() == []


def test_delete_idea_of_an_unknown_id_reports_nothing_removed(db):
    assert db.delete_idea(4242) is False


def test_delete_idea_leaves_the_other_ideas_alone(db):
    kept = db.add_idea("an idea of alex")
    removed = db.add_idea("another idea of alex")

    assert db.delete_idea(removed) is True
    assert [r["id"] for r in db.list_ideas()] == [kept]


# --------------------------------------------------------------- summary ---

def test_the_summary_of_an_empty_table_is_all_zeroes(db):
    assert db.idea_summary() == {"total": 0, "new": 0, "in_progress": 0, "done": 0}


def test_the_summary_counts_the_ideas_by_state(db):
    _insert(db, "an idea of alex", created_at=3000, status="new")
    _insert(db, "another idea of alex", created_at=2000, status="new")
    _insert(db, "a third idea of alex", created_at=1000, status="in_progress")
    _insert(db, "a fourth idea of alex", created_at=500, status="done")

    assert db.idea_summary() == {"total": 4, "new": 2, "in_progress": 1, "done": 1}


def test_the_summary_ignores_the_states_it_does_not_count(db):
    """An archived idea is in the table, but it is not one of the four
    states the dashboard counts."""
    _insert(db, "an archived idea of alex", created_at=1000, status="archived")

    summary = db.idea_summary()
    assert summary["total"] == 1
    assert summary["new"] == 0
