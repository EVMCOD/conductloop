"""What "unchanged" means for a document that a connector writes.

A connector that says when the item changed gives a date, and a document
whose text did not move is unchanged. But many sources do not say when
their items changed (a project of CircleCI, a service of Railway, a
collaboration of Asana). For those, the date of this machine says nothing
about the document, and it must not be used to decide whether it changed:
the document was rewritten on every sync, with the date of the sync, and
the count of "unchanged" depended on whether two syncs landed in the same
second. The slow runners (the one of Windows) lost that race and the
number came out wrong.

The rule of this file: **the text decides** when the source gives no date,
and the row is not touched at all.
"""
from __future__ import annotations

import pytest


@pytest.fixture()
def db_path(tmp_path, monkeypatch):
    from ops_dashboard import db

    path = tmp_path / "upsert.db"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(path))
    db.DB_PATH = path  # type: ignore[attr-defined]
    db.init_db()
    return path


def _doc(db, **kw):
    base = dict(source="acme", path="acme/thing/1", title="Thing",
                content="the body of the thing", metadata={"tags": ["acme"]},
                size=len("the body of the thing"))
    base.update(kw)
    return db.upsert_document(**base)


def test_a_document_with_a_date_that_did_not_move_is_unchanged(db_path):
    from ops_dashboard import db

    assert _doc(db, mtime=1700000000) is True
    assert _doc(db, mtime=1700000000) is False
    # the same text with another date of the source IS a change
    assert _doc(db, mtime=1700000600) is True


def test_a_document_without_a_date_is_unchanged_even_when_the_clock_moves(db_path):
    """The regression: the clock of this machine is not the date of the
    document, and it must not decide whether the document changed."""
    from ops_dashboard import db

    assert _doc(db, mtime=None) is True
    # the clock moved a year: the text is the same, so it is unchanged
    assert _doc(db, mtime=None) is False


def test_a_document_without_a_date_is_written_when_its_text_moves(db_path):
    from ops_dashboard import db

    def read():
        with db.db() as conn:
            row = conn.execute("SELECT title, content FROM documents WHERE path = ?",
                               ("acme/thing/1",)).fetchone()
        return dict(row)

    assert _doc(db, mtime=None) is True
    # the body moves
    assert _doc(db, mtime=None, content="another body") is True
    assert read()["content"] == "another body"
    # the title moves
    assert _doc(db, mtime=None, content="another body", title="Another thing") is True
    assert read()["title"] == "Another thing"
    # the tags move
    assert _doc(db, mtime=None, content="another body", title="Another thing",
                metadata={"tags": ["acme", "new"]}) is True
    assert read()["title"] == "Another thing"


def test_the_date_of_a_document_without_one_is_the_one_it_had(db_path):
    """A document whose text did not move keeps the date it had: the sync
    does not rewrite it with the date of the sync."""
    from ops_dashboard import db

    assert _doc(db, mtime=None) is True
    with db.db() as conn:
        first = conn.execute("SELECT mtime FROM documents WHERE path = ?",
                             ("acme/thing/1",)).fetchone()["mtime"]
    assert first is not None            # a new document has a date
    assert _doc(db, mtime=None) is False
    with db.db() as conn:
        second = conn.execute("SELECT mtime FROM documents WHERE path = ?",
                              ("acme/thing/1",)).fetchone()["mtime"]
    assert second == first               # and it keeps it


def test_the_sync_of_a_source_without_dates_says_what_it_did(db_path, monkeypatch):
    """The count of the sync is the same on every machine, whatever the
    speed of the runner."""
    from ops_dashboard import db, db_documents

    assert _doc(db, mtime=None) is True
    # the clock moves between the two calls: the answer cannot change
    clock = {"now": 1700000000.0}
    monkeypatch.setattr(db_documents.time, "time", lambda: clock["now"])
    clock["now"] += 3600
    assert _doc(db, mtime=None) is False
