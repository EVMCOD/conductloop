"""How the app finds what it has indexed.

``ops_dashboard/db_search.py`` was split out of ``db.py``. These tests pin
what the move must not change:

* ``db.py`` still re-exports the names, so every ``db.<name>`` caller keeps
  working — and the implementation really lives in the new module now;
* the search still finds a note by its words, by the word form the full-text
  index stems, and by the substring the index does not cover;
* a query that is not valid FTS5 never takes the endpoint down;
* the date range and the project prefix of a query are parsed the same way;
* an indexing run is still opened and closed the same way.

The people in the fixtures are fictional on purpose (``alex``, ``northwind``):
no name of the team is used here.
"""
from __future__ import annotations

import datetime as _dt
import subprocess
import sys
from pathlib import Path

import pytest

HELPERS = (
    "documents_by_path",
    "end_run",
    "parse_date_range",
    "parse_project_prefix",
    "recent",
    "recent_documents",
    "search",
    "start_index_run",
    "stats",
)

CONSTANTS = ("MONTH_NAMES", "PROJECT_PREFIX_RE", "WEEKDAY_NAMES")


@pytest.fixture()
def db(tmp_path, monkeypatch):
    from ops_dashboard import db as _db

    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "search.db")
    _db.init_db()
    return _db


def _paths(rows) -> list[str]:
    return [r["path"] for r in rows]


# --------------------------------------------------------------- the move ---

def test_db_reexports_the_search_helpers():
    """``db.<name>`` must keep working: the names are re-exported, and the
    implementation is the one of the new module (not a stale copy)."""
    import ops_dashboard.db as db
    import ops_dashboard.db_search as ds

    for name in HELPERS:
        assert getattr(db, name) is getattr(ds, name), f"db.{name} is not the db_search one"
        assert getattr(ds, name).__module__ == "ops_dashboard.db_search"


def test_db_reexports_the_search_constants():
    import ops_dashboard.db as db
    import ops_dashboard.db_search as ds

    for name in CONSTANTS:
        assert getattr(db, name) is getattr(ds, name), f"db.{name} is not the db_search one"


def test_the_new_module_is_imported_on_its_own():
    """``import ops_dashboard.db_search`` must not blow up.

    The module reaches for ``db.py`` lazily, so there is no circular import:
    importing it first would leave ``db.py`` importing names that do not exist
    yet.
    """
    repo = Path(__file__).resolve().parents[1]
    proc = subprocess.run(
        [sys.executable, "-c", "import ops_dashboard.db_search as ds; print(ds.search.__module__)"],
        cwd=repo, capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "ops_dashboard.db_search"


# --------------------------------------------------------- the date range ---

def test_parse_date_range_of_today(db):
    since, until = db.parse_date_range("hoy")
    today = _dt.datetime.now().date()
    assert _dt.datetime.fromtimestamp(since).date() == today
    assert _dt.datetime.fromtimestamp(until).date() == today
    assert until - since == 86399


def test_parse_date_range_of_yesterday(db):
    since, until = db.parse_date_range("ayer")
    yesterday = _dt.datetime.now().date() - _dt.timedelta(days=1)
    assert _dt.datetime.fromtimestamp(since).date() == yesterday
    assert until - since == 86399


def test_parse_date_range_of_a_day_named_in_the_query(db):
    since, until = db.parse_date_range("el 5 de marzo")
    day = _dt.datetime.fromtimestamp(since)
    assert (day.year, day.month, day.day) == (_dt.datetime.now().year, 3, 5)
    assert until - since == 86399


def test_parse_date_range_of_a_query_without_a_date_is_none(db):
    assert db.parse_date_range("el presupuesto de alex") is None


def test_parse_date_range_of_an_impossible_day_is_none(db):
    """A day that does not exist (the 31st of February) is not a range."""
    assert db.parse_date_range("el 31 de febrero") is None


# ------------------------------------------------------ the project prefix ---

def test_parse_project_prefix_reads_the_project_and_the_rest(db):
    assert db.parse_project_prefix(":northwind hola") == ("northwind", "hola")
    assert db.parse_project_prefix(":northwind") == ("northwind", "")
    assert db.parse_project_prefix(":NORTHWIND hola") == ("northwind", "hola")


def test_parse_project_prefix_of_a_query_without_one(db):
    assert db.parse_project_prefix("hola") == (None, "hola")


# ------------------------------------------------------------------ search ---

def test_search_finds_a_document_by_its_words(db):
    db.create_document(source="note", path="alex/plan.md", title="Plan de alex",
                       content="el plan del trimestre")
    db.create_document(source="note", path="northwind/plan.md", title="Plan de northwind",
                       content="otra cosa entera")

    assert _paths(db.search("trimestre")) == ["alex/plan.md"]


def test_search_finds_a_document_by_its_title(db):
    db.create_document(source="note", path="northwind/plan.md", title="El presupuesto")

    assert _paths(db.search("presupuesto")) == ["northwind/plan.md"]


def test_search_finds_the_word_form_the_full_text_index_stems(db):
    """The index uses the porter stemmer, so a note that says "organization"
    is found by "organize" — a word the substring search cannot see."""
    db.create_document(source="note", path="alex/org.md", title="Organization",
                       content="the organization of the market")

    assert _paths(db.search("organize")) == ["alex/org.md"]


def test_search_finds_the_substring_the_index_does_not_cover(db):
    """The middle of a word is not in the full-text index, but the search
    still finds it."""
    db.create_document(source="note", path="alex/ind.md", title="Indicators",
                       content="los indicadores de la semana")

    assert _paths(db.search("indic")) == ["alex/ind.md"]


def test_search_folds_the_case_of_a_non_ascii_query(db):
    """SQLite's lower() only folds ASCII: "DECISIÓN" must still find
    "decisión"."""
    db.create_document(source="note", path="alex/dec.md", title="Decision",
                       content="la decisión del comité")

    assert _paths(db.search("DECISIÓN")) == ["alex/dec.md"]


def test_search_of_an_empty_query_finds_nothing(db):
    db.create_document(source="note", path="alex/plan.md", title="Plan", content="el plan")

    assert db.search("   ") == []
    assert db.search("") == []


def test_search_survives_a_query_that_is_not_valid_fts5(db):
    """Anything the user types can be a syntax error for FTS5 ("NOT", an
    unbalanced quote, NEAR(...)). The search must not raise."""
    db.create_document(source="note", path="alex/plan.md", title="Plan", content="el plan")

    for query in ('"', "NOT", "NEAR(a b)", "a AND", "*", "()"):
        assert db.search(query) == [], query


def test_search_honours_the_source_filter(db):
    db.create_document(source="note", path="alex/plan.md", title="Plan", content="el tracker")
    db.create_document(source="github", path="northwind/issue", title="Issue", content="the tracker")

    assert _paths(db.search("tracker", source="github")) == ["northwind/issue"]
    assert _paths(db.search("tracker", source="note")) == ["alex/plan.md"]


def test_search_honours_the_project_filter(db, monkeypatch):
    from ops_dashboard import projects

    monkeypatch.setattr(projects, "PROJECTS", [
        projects.Project(key="alpha", name="Alpha", aliases=["alpha"], repo_paths=["/tmp/alpha"]),
    ])
    db.create_document(source="repo", path="/tmp/alpha/notes.md", title="Notes of alpha",
                       content="the tracker of the week")
    db.create_document(source="repo", path="/tmp/other/notes.md", title="Notes of another",
                       content="the tracker of the week")

    assert _paths(db.search("tracker", project_key="alpha")) == ["/tmp/alpha/notes.md"]


def test_search_finds_a_title_with_a_typo_when_asked_for_it(db):
    db.create_document(source="note", path="alex/org.md", title="Organization", content="the market")

    assert db.search("organizatoin") == []
    assert _paths(db.search("organizatoin", fuzzy=True)) == ["alex/org.md"]


def test_search_does_not_list_the_same_document_twice(db):
    """Every layer only adds what the previous one missed."""
    db.create_document(source="note", path="alex/plan.md", title="Plan", content="the plan")

    assert _paths(db.search("plan")) == ["alex/plan.md"]


# -------------------------------------------------------------- the reads ---

def test_documents_by_path_finds_the_notes_of_that_path(db):
    db.create_document(source="note", path="alex/plan.md", title="Plan", content="el plan")
    db.create_document(source="repo", path="alex/plan.md", title="Plan", content="el plan")

    rows = db.documents_by_path("alex/plan.md")
    assert len(rows) == 2
    assert {r["source"] for r in rows} == {"note", "repo"}
    assert db.documents_by_path("nothing/here.md") == []


def test_stats_counts_the_documents_per_source(db):
    db.create_document(source="note", path="alex/plan.md", title="Plan", content="el plan")
    db.create_document(source="note", path="northwind/plan.md", title="Plan", content="el plan")
    db.create_document(source="github", path="northwind/issue", title="Issue", content="the issue")

    stats = db.stats()
    assert stats["total"] == 3
    assert stats["per_source"] == [{"source": "note", "c": 2}, {"source": "github", "c": 1}]
    assert stats["last_runs"] == []


def test_recent_lists_the_newest_documents_first(db):
    db.upsert_document(source="note", path="alex/old.md", title="Old", content="old",
                       metadata={}, mtime=100, size=3)
    db.upsert_document(source="note", path="alex/new.md", title="New", content="new",
                       metadata={}, mtime=200, size=3)

    assert [r["path"] for r in db.recent()] == ["alex/new.md", "alex/old.md"]
    assert [r["path"] for r in db.recent(limit=1)] == ["alex/new.md"]


def test_recent_honours_the_source_filter(db):
    db.upsert_document(source="note", path="alex/plan.md", title="Plan", content="plan",
                       metadata={}, mtime=100, size=4)
    db.upsert_document(source="github", path="northwind/issue", title="Issue", content="issue",
                       metadata={}, mtime=200, size=5)

    assert [r["path"] for r in db.recent(source="github")] == ["northwind/issue"]


def test_recent_documents_returns_the_rows_as_dicts(db):
    db.upsert_document(source="note", path="alex/plan.md", title="Plan", content="plan",
                       metadata={}, mtime=100, size=4)

    rows = db.recent_documents()
    assert rows[0]["path"] == "alex/plan.md"
    assert rows[0]["id"] > 0
    assert isinstance(rows[0], dict)


# ------------------------------------------------------------ the run book ---

def test_an_indexing_run_is_opened_and_closed(db):
    run_id = db.start_index_run("note")
    assert run_id > 0

    db.end_run(run_id, indexed=3, skipped=1, errors=0, notes="the week of alex")

    runs = db.stats()["last_runs"]
    assert runs[0]["source"] == "note"
    assert runs[0]["indexed"] == 3
    assert runs[0]["skipped"] == 1
    assert runs[0]["errors"] == 0
    assert runs[0]["ended_at"] is not None
    # The notes of the run are not part of the summary: read them from the row.
    with db.db() as conn:
        row = conn.execute("SELECT notes FROM index_runs WHERE id = ?", (run_id,)).fetchone()
    assert row["notes"] == "the week of alex"
