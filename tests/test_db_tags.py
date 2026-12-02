"""The topics a note can be filed under.

``ops_dashboard/db_tags.py`` was split out of ``db.py``. These tests pin
what the move must not change:

* ``db.py`` still re-exports the names, so every ``db.<name>`` caller keeps
  working -- and the implementation really lives in the new module now;
* the new module can be imported on its own (no circular import);
* a tag is stored trimmed and lowercased, so the topic a note is filed under
  does not depend on how it was typed;
* the same tag twice on the same note does not pile up copies of it;
* the tags of a note come back in alphabetical order;
* the tags of the whole index are counted, the most used one first;
* the notes of a topic come back, the most recently changed first;
* a tag can be taken off a note, and the tags of a deleted note go with it.

The people in the fixtures are fictional on purpose (``alex``, ``northwind``):
no name of the team is used here.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

HELPERS = (
    "add_tag",
    "all_tags",
    "docs_by_tag",
    "remove_tag",
    "tags_for_doc",
)


@pytest.fixture()
def db(tmp_path, monkeypatch):
    from ops_dashboard import db as _db

    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "tags.db")
    _db.init_db()
    return _db


def _doc(db, path: str, *, title: str | None = None, source: str = "obsidian",
         content: str = "", mtime: int | None = None) -> int:
    """Put a note in the index and return its id.

    ``create_document`` stamps the current second, so two notes filed in the
    same second cannot be told apart by the order of the list. The notes that
    test the order are given their own ``mtime`` by hand.
    """
    doc_id = db.create_document(source=source, path=path, title=title or path, content=content)
    if mtime is not None:
        with db.db() as conn:
            conn.execute("UPDATE documents SET mtime = ? WHERE id = ?", (mtime, doc_id))
    return doc_id


def _rows(db, sql: str, params: tuple = ()) -> list[dict]:
    with db.db() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


# --------------------------------------------------------------- the move ---

def test_db_reexports_the_tag_helpers():
    """``db.<name>`` must keep working: the names are re-exported, and the
    implementation is the one of the new module (not a stale copy)."""
    import ops_dashboard.db as db
    import ops_dashboard.db_tags as dt

    for name in HELPERS:
        assert getattr(db, name) is getattr(dt, name), f"db.{name} is not the db_tags one"
        assert getattr(dt, name).__module__ == "ops_dashboard.db_tags"


def test_the_new_module_is_imported_on_its_own():
    """``import ops_dashboard.db_tags`` must not blow up.

    The module reaches for ``db.py`` lazily, so there is no circular import:
    importing it first would leave ``db.py`` importing names that do not exist
    yet.
    """
    repo = Path(__file__).resolve().parents[1]
    proc = subprocess.run(
        [sys.executable, "-c", "import ops_dashboard.db_tags as dt; print(dt.add_tag.__module__)"],
        cwd=repo, capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "ops_dashboard.db_tags"


# --------------------------------------------------------------- tagging ---

def test_add_tag_files_a_note_under_a_topic(db):
    doc_id = _doc(db, "notes/alex/release.md")

    db.add_tag(doc_id, "release")

    assert db.tags_for_doc(doc_id) == ["release"]


def test_a_tag_is_stored_trimmed_and_lowercased(db):
    """The topic a note is filed under does not depend on how it was typed."""
    doc_id = _doc(db, "notes/alex/release.md")

    db.add_tag(doc_id, "  Release  ")

    assert _rows(db, "SELECT tag FROM doc_tags")[0]["tag"] == "release"


def test_the_same_tag_twice_does_not_pile_up_copies(db):
    doc_id = _doc(db, "notes/alex/release.md")

    db.add_tag(doc_id, "release")
    db.add_tag(doc_id, "release")

    assert len(_rows(db, "SELECT * FROM doc_tags")) == 1


def test_a_tag_of_another_note_is_left_alone(db):
    alex = _doc(db, "notes/alex/release.md")
    northwind = _doc(db, "notes/northwind/launch.md")

    db.add_tag(alex, "release")

    assert db.tags_for_doc(northwind) == []


# ---------------------------------------------------------- the tags of one ---

def test_the_tags_of_a_note_come_back_in_alphabetical_order(db):
    doc_id = _doc(db, "notes/alex/release.md")

    db.add_tag(doc_id, "release")
    db.add_tag(doc_id, "infra")
    db.add_tag(doc_id, "notes")

    assert db.tags_for_doc(doc_id) == ["infra", "notes", "release"]


def test_a_note_without_tags_has_no_tags(db):
    doc_id = _doc(db, "notes/alex/release.md")

    assert db.tags_for_doc(doc_id) == []


def test_the_tags_of_one_note_do_not_leak_into_another(db):
    alex = _doc(db, "notes/alex/release.md")
    northwind = _doc(db, "notes/northwind/launch.md")

    db.add_tag(alex, "release")

    assert db.tags_for_doc(northwind) == []


# -------------------------------------------------------------- every tag ---

def test_the_list_of_tags_is_empty_when_nothing_is_tagged(db):
    _doc(db, "notes/alex/release.md")

    assert db.all_tags() == []


def test_the_tags_are_counted_by_how_many_notes_carry_them(db):
    alex = _doc(db, "notes/alex/release.md")
    another = _doc(db, "notes/alex/launch.md")
    northwind = _doc(db, "notes/northwind/plan.md")

    db.add_tag(alex, "release")
    db.add_tag(another, "release")
    db.add_tag(northwind, "infra")

    counted = dict()
    for row in db.all_tags():
        counted[row["tag"]] = row["c"]
    assert counted["release"] == 2
    assert counted["infra"] == 1
    assert len(counted) == 2


def test_the_most_used_tag_comes_first(db):
    alex = _doc(db, "notes/alex/release.md")
    another = _doc(db, "notes/alex/launch.md")
    northwind = _doc(db, "notes/northwind/plan.md")

    db.add_tag(alex, "release")
    db.add_tag(another, "release")
    db.add_tag(northwind, "infra")

    assert [row["tag"] for row in db.all_tags()] == ["release", "infra"]


# ---------------------------------------------------------- the notes of a tag ---

def test_the_notes_of_a_topic_are_listed(db):
    doc_id = _doc(db, "notes/alex/release.md", title="the release notes of alex")

    db.add_tag(doc_id, "release")

    rows = db.docs_by_tag("release")
    assert len(rows) == 1
    assert rows[0]["id"] == doc_id
    assert rows[0]["path"] == "notes/alex/release.md"
    assert rows[0]["title"] == "the release notes of alex"


def test_the_notes_of_a_topic_are_the_most_recently_changed_first(db):
    oldest = _doc(db, "notes/alex/old.md", mtime=1000)
    newest = _doc(db, "notes/alex/new.md", mtime=3000)
    middle = _doc(db, "notes/alex/middle.md", mtime=2000)

    for doc_id in (oldest, newest, middle):
        db.add_tag(doc_id, "release")

    assert [r["id"] for r in db.docs_by_tag("release")] == [newest, middle, oldest]


def test_the_notes_of_a_topic_honour_the_limit(db):
    for path in ("notes/alex/a.md", "notes/alex/b.md", "notes/alex/c.md"):
        db.add_tag(_doc(db, path, mtime=1000), "release")

    assert len(db.docs_by_tag("release", limit=2)) == 2


def test_a_topic_is_found_whatever_the_case_it_was_typed_in(db):
    doc_id = _doc(db, "notes/alex/release.md")

    db.add_tag(doc_id, "release")

    assert [r["id"] for r in db.docs_by_tag("Release")] == [doc_id]


def test_a_topic_nobody_carries_has_no_notes(db):
    _doc(db, "notes/alex/release.md")

    assert db.docs_by_tag("nothing-here") == []


def test_the_notes_without_the_topic_are_not_listed(db):
    tagged = _doc(db, "notes/alex/release.md")
    untagged = _doc(db, "notes/alex/launch.md")

    db.add_tag(tagged, "release")

    assert [r["id"] for r in db.docs_by_tag("release")] == [tagged]
    assert untagged not in [r["id"] for r in db.docs_by_tag("release")]


# ------------------------------------------------------------ taking it off ---

def test_remove_tag_takes_a_note_out_of_a_topic(db):
    doc_id = _doc(db, "notes/alex/release.md")
    db.add_tag(doc_id, "release")

    db.remove_tag(doc_id, "release")

    assert db.tags_for_doc(doc_id) == []


def test_remove_tag_leaves_the_other_tags_alone(db):
    doc_id = _doc(db, "notes/alex/release.md")
    db.add_tag(doc_id, "release")
    db.add_tag(doc_id, "infra")

    db.remove_tag(doc_id, "release")

    assert db.tags_for_doc(doc_id) == ["infra"]


def test_remove_tag_leaves_the_other_notes_alone(db):
    alex = _doc(db, "notes/alex/release.md")
    northwind = _doc(db, "notes/northwind/launch.md")
    db.add_tag(alex, "release")
    db.add_tag(northwind, "release")

    db.remove_tag(alex, "release")

    assert db.tags_for_doc(northwind) == ["release"]


def test_remove_tag_of_a_topic_the_note_is_not_in_does_nothing(db):
    doc_id = _doc(db, "notes/alex/release.md")
    db.add_tag(doc_id, "release")

    db.remove_tag(doc_id, "infra")

    assert db.tags_for_doc(doc_id) == ["release"]


# ------------------------------------------------------------ the note goes ---

def test_the_tags_of_a_deleted_note_go_with_it(db):
    """A note that is gone takes its topics with it, so the count of a topic
    never counts a note that is not there any more."""
    doc_id = _doc(db, "notes/alex/release.md")
    db.add_tag(doc_id, "release")

    db.delete_document(doc_id)

    assert db.all_tags() == []
    assert db.docs_by_tag("release") == []
