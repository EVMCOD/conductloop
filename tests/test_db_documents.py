"""The life cycle of one indexed document.

``ops_dashboard/db_documents.py`` was split out of ``db.py``. These tests pin
what the move must not change:

* ``db.py`` still re-exports the names, so every ``db.<name>`` caller keeps
  working — and the implementation really lives in the new module now;
* the pair (source, path) identifies a document: re-indexing the same file
  updates its row instead of piling up copies of it;
* a document that is not seen again is pruned, so the search never cites a
  note that no longer exists;
* the owner of a document is the project its path belongs to.

The people in the fixtures are fictional on purpose (``alex``, ``northwind``):
no name of the team is used here.
"""
from __future__ import annotations

import json
import sqlite3

import pytest

HELPERS = (
    "create_document",
    "delete_document",
    "get_document",
    "prune_documents",
    "rename_document",
    "update_document_content",
    "upsert_document",
)


@pytest.fixture()
def db(tmp_path, monkeypatch):
    from ops_dashboard import db as _db

    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "documents.db")
    _db.init_db()
    return _db


def _rows(db, sql: str, params: tuple = ()) -> list[dict]:
    with db.db() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


# --------------------------------------------------------------- the move ---

def test_db_reexports_the_document_helpers():
    """``db.<name>`` must keep working: the names are re-exported, and the
    implementation is the one of the new module (not a stale copy)."""
    import ops_dashboard.db as db
    import ops_dashboard.db_documents as dd

    for name in HELPERS:
        assert getattr(db, name) is getattr(dd, name), f"db.{name} is not the db_documents one"
        assert getattr(dd, name).__module__ == "ops_dashboard.db_documents"


# ----------------------------------------------------------------- create ---

def test_create_document_then_read_it_back(db):
    doc_id = db.create_document(source="note", path="alex/plan.md",
                                title="The plan of alex", content="the plan")
    assert doc_id > 0

    row = db.get_document(doc_id)
    assert row is not None
    assert row["source"] == "note"
    assert row["path"] == "alex/plan.md"
    assert row["title"] == "The plan of alex"
    assert row["content"] == "the plan"


def test_get_document_of_an_unknown_id_is_none(db):
    assert db.get_document(4242) is None


def test_create_document_refuses_a_second_row_for_the_same_path(db):
    """``create_document`` is not an upsert: the same (source, path) twice is
    an error, not a silent update."""
    db.create_document(source="note", path="northwind/note.md", title="Northwind note")
    with pytest.raises(sqlite3.IntegrityError):
        db.create_document(source="note", path="northwind/note.md", title="Northwind again")

    rows = _rows(db, "SELECT id FROM documents WHERE path = ?", ("northwind/note.md",))
    assert len(rows) == 1


# ----------------------------------------------------------------- upsert ---

def test_upsert_inserts_then_skips_an_unchanged_document(db):
    assert db.upsert_document(source="obsidian", path="alex/plan.md", title="Plan",
                               content="body", metadata={}, mtime=10, size=4) is True
    # Same (source, path, mtime, size): nothing changed, so nothing is written.
    assert db.upsert_document(source="obsidian", path="alex/plan.md", title="Plan",
                               content="body", metadata={}, mtime=10, size=4) is False

    rows = _rows(db, "SELECT id FROM documents")
    assert len(rows) == 1


def test_upsert_updates_the_same_row_instead_of_adding_one(db):
    db.upsert_document(source="obsidian", path="alex/plan.md", title="Plan",
                       content="body", metadata={}, mtime=10, size=4)
    assert db.upsert_document(source="obsidian", path="alex/plan.md", title="Plan v2",
                               content="body v2", metadata={}, mtime=20, size=6) is True

    rows = _rows(db, "SELECT id, title, content, mtime FROM documents")
    assert len(rows) == 1, "the same path must not become a second row"
    assert rows[0]["title"] == "Plan v2"
    assert rows[0]["content"] == "body v2"
    assert rows[0]["mtime"] == 20


def test_compare_content_sees_an_edit_of_the_same_size(db):
    """A connector can change a note without changing its size or its
    timestamp: only ``compare_content`` sees that."""
    db.upsert_document(source="obsidian", path="northwind/note.md", title="Note",
                       content="aaaa", metadata={}, mtime=10, size=4)

    # Same mtime and size: the edit is invisible without compare_content.
    assert db.upsert_document(source="obsidian", path="northwind/note.md", title="Note",
                               content="bbbb", metadata={}, mtime=10, size=4) is False
    # With it, the content is compared and the change is written.
    assert db.upsert_document(source="obsidian", path="northwind/note.md", title="Note",
                               content="bbbb", metadata={}, mtime=10, size=4,
                               compare_content=True) is True

    rows = _rows(db, "SELECT content FROM documents")
    assert rows[0]["content"] == "bbbb"

    # Identical in every way: skipped, even with compare_content.
    assert db.upsert_document(source="obsidian", path="northwind/note.md", title="Note",
                               content="bbbb", metadata={}, mtime=10, size=4,
                               compare_content=True) is False


def test_upsert_keeps_the_tags_of_the_metadata_in_the_index(db):
    """The full-text index reads the tags from the metadata, so the tags are
    flattened into ``tags_text`` when the row is written."""
    db.upsert_document(source="obsidian", path="alex/plan.md", title="Plan",
                       content="body", metadata=dict(tags=["alpha", "northwind"]),
                       mtime=10, size=4)

    rows = _rows(db, "SELECT metadata FROM documents")
    assert json.loads(rows[0]["metadata"])["tags_text"] == "alpha northwind"


# ----------------------------------------------------------------- rename ---

def test_rename_document_changes_the_title_and_the_path(db):
    doc_id = db.create_document(source="note", path="alex/plan.md", title="The plan")

    assert db.rename_document(doc_id, title="The new plan") is True
    row = db.get_document(doc_id)
    assert row["title"] == "The new plan"
    assert row["path"] == "alex/plan.md"

    assert db.rename_document(doc_id, path="alex/plan-v2.md") is True
    assert db.get_document(doc_id)["path"] == "alex/plan-v2.md"


def test_rename_document_without_a_field_changes_nothing(db):
    doc_id = db.create_document(source="note", path="alex/plan.md", title="The plan")

    assert db.rename_document(doc_id) is False
    assert db.rename_document(4242, title="Nothing") is False
    assert db.get_document(doc_id)["title"] == "The plan"


# ------------------------------------------------------------- edit/delete ---

def test_update_document_content(db):
    doc_id = db.create_document(source="note", path="northwind/note.md",
                                title="Note", content="the old text")

    assert db.update_document_content(doc_id, "the new text") is True
    assert db.get_document(doc_id)["content"] == "the new text"
    assert db.update_document_content(4242, "the new text") is False


def test_delete_document_removes_the_row(db):
    doc_id = db.create_document(source="note", path="northwind/note.md", title="Note")

    assert db.delete_document(doc_id) is True
    assert db.get_document(doc_id) is None
    assert db.delete_document(doc_id) is False


def test_deleting_a_document_takes_its_full_text_entry_with_it(db):
    if not _rows(db, "SELECT name FROM sqlite_master WHERE name = 'documents_fts'"):
        pytest.skip("this SQLite has no FTS5, so there is no index to keep in sync")
    doc_id = db.create_document(source="note", path="northwind/note.md",
                                title="Note", content="the note")
    assert _rows(db, "SELECT rowid FROM documents_fts WHERE rowid = ?", (doc_id,))

    db.delete_document(doc_id)
    assert not _rows(db, "SELECT rowid FROM documents_fts WHERE rowid = ?", (doc_id,))


# ------------------------------------------------------------------ prune ---

def test_prune_documents_removes_the_notes_that_are_gone(db):
    kept = db.create_document(source="obsidian", path="/vault/alex/kept.md", title="Kept")
    gone = db.create_document(source="obsidian", path="/vault/alex/gone.md", title="Gone")
    other_source = db.create_document(source="repo", path="/vault/alex/gone.md", title="Other source")
    elsewhere = db.create_document(source="obsidian", path="/vault/northwind/elsewhere.md", title="Elsewhere")

    keep = set(("/vault/alex/kept.md",))
    removed = db.prune_documents("/vault/alex", keep, source="obsidian")

    assert removed == 1
    assert db.get_document(kept) is not None
    assert db.get_document(gone) is None
    # Another source is a different row: it is not touched.
    assert db.get_document(other_source) is not None
    # Another folder is not touched either.
    assert db.get_document(elsewhere) is not None


def test_prune_documents_without_a_root_removes_nothing(db):
    doc_id = db.create_document(source="obsidian", path="/vault/alex/plan.md", title="Plan")

    assert db.prune_documents("", set(), source="obsidian") == 0
    assert db.prune_documents("/", set(), source="obsidian") == 0
    assert db.get_document(doc_id) is not None


# ---------------------------------------------------------------- project ---

def test_a_document_is_attributed_to_the_project_of_its_path(db, monkeypatch):
    from ops_dashboard import projects

    monkeypatch.setattr(projects, "PROJECTS", [
        projects.Project(key="alpha", name="Alpha", aliases=["alpha"], repo_paths=["/tmp/alpha"]),
    ])

    doc_id = db.create_document(source="repo", path="/tmp/alpha/notes.md", title="Notes of alpha")
    rows = _rows(db, "SELECT project_key FROM documents WHERE id = ?", (doc_id,))
    assert rows[0]["project_key"] == "alpha"


def test_a_document_of_an_unknown_folder_has_no_project(db):
    doc_id = db.create_document(source="repo", path="/tmp/nowhere/notes.md", title="Notes")
    rows = _rows(db, "SELECT project_key FROM documents WHERE id = ?", (doc_id,))
    assert rows[0]["project_key"] is None
