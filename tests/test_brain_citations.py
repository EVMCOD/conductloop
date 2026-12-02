"""The retrieval and the citations, in their own module.

The brain's RAG used to live inside brain.py, next to the provider
plumbing. It is now ops_dashboard/brain_citations.py, and brain.py
re-exports the names it had — this file pins both halves of that move:

* the behaviour (the keyword fallback, the project isolation, the
  citations, the redaction), and
* the compatibility of the re-exports, so no caller has to change.

Everything in here is generic on purpose: two imaginary projects (alex and
northwind), paths that exist nowhere, and no person.
"""
from __future__ import annotations

import pytest

from ops_dashboard import brain, brain_citations, embeddings

# ── the move itself ───────────────────────────────────────────────────────

def test_the_retrieval_lives_in_its_own_module():
    assert brain._retrieve is brain_citations._retrieve
    assert brain._format_context is brain_citations._format_context
    assert brain._detect_project is brain_citations._detect_project
    assert brain._filter_by_project is brain_citations._filter_by_project
    assert brain._keyword_terms is brain_citations._keyword_terms


def test_brain_still_answers_to_the_names_it_always_had():
    # The routes and the team chat reach for brain._retrieve and
    # brain._format_context: those names are part of the app's surface.
    for name in ("_retrieve", "_format_context", "_detect_project",
                 "_filter_by_project", "_keyword_terms", "_keyword_retrieve",
                 "PROJECT_KEYWORDS"):
        assert hasattr(brain, name), name


def test_the_brain_asks_with_the_retrieval_of_the_module():
    # brain.ask() goes through the re-exported name on purpose: a caller that
    # swaps brain._retrieve (the routes do, to answer without a vault) has to
    # be heard. If ask() called the module directly, it would not be.
    assert brain.ask.__globals__["_retrieve"] is brain_citations._retrieve


# ── the vault the tests read ──────────────────────────────────────────────

@pytest.fixture()
def vault(tmp_path, monkeypatch):
    """Two imaginary projects, and a vault that holds a note of each."""
    from ops_dashboard import db, projects

    monkeypatch.setattr(db, "DB_PATH", tmp_path / "citations.db")
    monkeypatch.setattr(projects, "PROJECTS", [
        projects.Project(key="alex", name="Alex", aliases=["alex"],
                         repo_paths=["vault/alex"]),
        projects.Project(key="northwind", name="Northwind", aliases=["northwind"],
                         repo_paths=["vault/northwind"]),
    ])
    db.init_db()
    return db


def _note(db, path, title, content):
    db.upsert_document(source="obsidian", path=path, title=title, content=content,
                       metadata={}, mtime=1, size=len(content))
    return path


def _no_embeddings(monkeypatch):
    """A build without the embedding model: the keyword path has to carry it."""
    def boom(*a, **k):
        raise embeddings.EmbeddingsUnavailable("lean build")
    monkeypatch.setattr(embeddings, "embed", boom)


# ── the keyword fallback ──────────────────────────────────────────────────

def test_the_terms_are_the_content_words_of_the_question():
    # The longest words first: they are the most specific ones.
    assert brain_citations._keyword_terms("what did alex decide about northwind?") == [
        "northwind", "decide", "alex"]
    assert brain_citations._keyword_terms("what is it?") == []


def test_without_an_embedding_engine_the_notes_are_still_found(vault, monkeypatch):
    _no_embeddings(monkeypatch)
    _note(vault, "vault/alex/roadmap.md", "Alex roadmap", "alex owns the roadmap")
    docs = brain_citations._retrieve("what did alex decide?")
    assert [d["path"] for d in docs] == ["vault/alex/roadmap.md"]
    assert docs[0]["content"] == "alex owns the roadmap"
    assert docs[0]["title"] == "Alex roadmap"


def test_the_score_is_the_fraction_of_the_question_the_note_has(vault, monkeypatch):
    _no_embeddings(monkeypatch)
    _note(vault, "vault/alex/roadmap.md", "Alex roadmap", "alex owns the roadmap")
    # One of the two content words of the question ("decide") is not in the
    # note: the score says so, and stays on the 0..1 scale the guard reads.
    docs = brain_citations._retrieve("what did alex decide?")
    assert docs[0]["score"] == 0.5


def test_a_question_about_nothing_returns_nothing(vault, monkeypatch):
    _no_embeddings(monkeypatch)
    _note(vault, "vault/alex/roadmap.md", "Alex roadmap", "alex owns the roadmap")
    assert brain_citations._retrieve("what about the weather in Galicia?") == []


def test_the_semantic_search_wins_when_it_has_something(vault, monkeypatch):
    from ops_dashboard import db

    monkeypatch.setattr(embeddings, "search", lambda q, limit=15: [
        {
            "doc_id": 3,
            "source": "obsidian",
            "path": "vault/northwind/plan.md",
            "title": "Northwind plan",
            "score": 0.9,
            "excerpt": "",
        },
    ])
    called = []
    monkeypatch.setattr(db, "search", lambda *a, **k: called.append(a) or [])
    docs = brain_citations._retrieve("what did alex decide?")
    assert [d["path"] for d in docs] == ["vault/northwind/plan.md"]
    assert called == [], "the keyword fallback must not run when the semantic search answered"


# ── whose documents those are ─────────────────────────────────────────────

def test_a_question_about_alex_never_answers_with_northwind(vault, monkeypatch):
    _no_embeddings(monkeypatch)
    _note(vault, "vault/alex/roadmap.md", "Alex roadmap", "alex owns the roadmap")
    # This note says the same words, so the keyword search finds it too: it
    # is the isolation that has to keep it out of the answer.
    _note(vault, "vault/northwind/plan.md", "Northwind plan",
          "northwind waits until alex decides")
    docs = brain_citations._retrieve("what did alex decide?", project_key="alex")
    assert [d["path"] for d in docs] == ["vault/alex/roadmap.md"]


def test_the_filter_keeps_the_shared_notes_and_drops_the_others(vault):
    from ops_dashboard import db

    _note(vault, "vault/alex/roadmap.md", "Alex roadmap", "alex owns the roadmap")
    _note(vault, "vault/northwind/plan.md", "Northwind plan", "northwind owns the plan")
    _note(vault, "notes/anybody.md", "A note of nobody's", "an idea is welcome everywhere")
    with db.db() as conn:
        rows = conn.execute(
            "SELECT id AS doc_id, path, project_key FROM documents ORDER BY id").fetchall()
    kept = brain_citations._filter_by_project(
        [dict(r) for r in rows], "alex")
    # The note of alex, and the note that belongs to nobody: the note of
    # northwind stays out.
    assert [r["path"] for r in kept] == ["vault/alex/roadmap.md", "notes/anybody.md"]


def test_the_project_of_the_question_is_detected(vault, monkeypatch):
    # The keywords are built from the registry, so they are rebuilt with it.
    monkeypatch.setattr(brain_citations, "PROJECT_KEYWORDS",
                        brain_citations._build_project_keywords())
    assert brain_citations._detect_project("what did alex decide?") == "alex"
    assert brain_citations._detect_project("what did northwind decide?") == "northwind"
    assert brain_citations._detect_project("what did nobody decide?") is None


# ── the citations ─────────────────────────────────────────────────────────

def test_the_citations_are_numbered_and_carry_the_document():
    context, citations = brain_citations._format_context([
        {
            "source": "obsidian",
            "path": "vault/alex/roadmap.md",
            "title": "Alex roadmap",
            "content": "alex owns the roadmap",
            "score": 0.8,
            "doc_id": 7,
        },
        {
            "source": "obsidian",
            "path": "vault/northwind/plan.md",
            "title": "Northwind plan",
            "content": "northwind owns the plan",
            "score": 0.7,
            "doc_id": 8,
        },
    ])
    assert [c["n"] for c in citations] == [1, 2]
    assert citations[0]["path"] == "vault/alex/roadmap.md"
    assert citations[0]["doc_id"] == 7
    assert citations[1]["title"] == "Northwind plan"
    assert "[1] (obsidian)" in context
    assert "path: vault/alex/roadmap.md" in context


def test_a_credential_in_the_note_never_reaches_the_prompt():
    # The prompt leaves the machine: a key pasted in a note must not travel
    # with it. The key is built here, not written out, so the secret scan
    # does not read it as a credential.
    key = "sk-ant-" + "api03-" + "x" * 30
    context, _ = brain_citations._format_context([
        {
            "source": "obsidian",
            "path": "vault/alex/keys.md",
            "title": "Alex keys",
            "content": "the key of alex is " + key,
            "score": 0.8,
            "doc_id": 9,
        },
    ])
    assert "[REDACTED" in context
    assert "sk-ant-" not in context


def test_the_title_and_the_path_of_a_web_clip_never_reach_the_prompt():
    # A web clip is third-party text: its title and its path are written by
    # the page, so they travel inside the content, never before it.
    context, citations = brain_citations._format_context([
        {
            "source": "web",
            "path": "clips/a-title-the-page-wrote.html",
            "title": "A title the page wrote",
            "content": "the body of the clip",
            "score": 0.5,
            "doc_id": 10,
            "untrusted": True,
        },
    ])
    assert "content:" in context
    assert "path:" not in context
    assert "A title the page wrote" not in context
    assert citations[0]["n"] == 1
