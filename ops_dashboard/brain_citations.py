"""Retrieval and citations: the documents the brain answers with.

The brain answers from the indexed knowledge base. This module is the piece
that finds those documents — semantic search first, keyword search when the
semantic engine has nothing (a lean desktop build without the embedding
model, or a vault that was never indexed) — and turns them into the numbered
context block the prompt carries, with the citations the answer points at.

It also decides *whose* documents those are: a question about one business
never gets answered with another business's files (2026-10-23).

It was part of ``brain.py``. It lives here because it is a piece with its own
rules — what belongs to which project, how a document is scored, what a
citation says — and none of the provider plumbing. ``brain.py`` re-exports the
names, so every caller that reached for ``brain._retrieve`` or
``brain._format_context`` keeps working.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path

from . import db, embeddings, projects

log = logging.getLogger(__name__)


# ---------- which project the question is about ----------

def _build_project_keywords() -> re.Pattern:
    """Intent regex derived from the project registry (identity-neutral).

    Empty registry → a pattern that never matches, so project detection is
    simply off until the user defines their own projects.
    """
    try:
        from . import projects as _proj
        terms: set[str] = set()
        for p in _proj.PROJECTS:
            terms.add(re.escape(p.key))
            for a in p.aliases:
                if a.strip():
                    terms.add(re.escape(a.strip()))
        if terms:
            return re.compile(r"\b(" + "|".join(sorted(terms)) + r")\b", re.IGNORECASE)
    except Exception:
        pass
    return re.compile(r"(?!x)x")  # matches nothing


PROJECT_KEYWORDS = _build_project_keywords()


def _detect_project(question: str) -> str | None:
    m = PROJECT_KEYWORDS.search(question)
    if not m:
        return None
    proj = projects.find_project(m.group(1))
    return proj.key if proj else None


# ---------- the keyword fallback ----------

# Words that carry no retrieval signal in the (mostly ES/EN) questions users ask.
_KEYWORD_STOPWORDS = frozenset("""
a al algo algún alguna como con cual cuál cuando cuándo de del desde donde dónde el ella ellos en entre
era es esa ese eso esta este esto estos fue han hay la las le les lo los me mi mis muy más nos o para
pero por porque que qué quien quién se sea ser si sin sobre son su sus también te tengo tiene tu tus
un una uno unos usa y ya yo decidimos escribí hicimos dime cuenta explica resume
about after all also and any are can did does for from had has have how into its just more not now
our out than that the their them then there these they this was were what when where which who why
will with would you your tell show give
""".split())


def _keyword_terms(question: str, max_terms: int = 6) -> list[str]:
    """Distinct content words of the question, longest first (most specific)."""
    seen: list[str] = []
    for tok in re.findall(r"\w+", question.casefold()):
        if len(tok) < 3 or tok.isdigit() or tok in _KEYWORD_STOPWORDS or tok in seen:
            continue
        seen.append(tok)
    return sorted(seen, key=len, reverse=True)[:max_terms]


def _keyword_retrieve(question: str, *, limit: int = 16) -> list[dict]:
    """Keyword fallback for _retrieve when semantic search returns nothing.

    Runs db.search per content word and ranks documents by the fraction of
    the question's words they contain, so the score is comparable to the
    0..1 cosine scale (and the low-context guard still fires on weak hits).
    """
    terms = _keyword_terms(question)
    if not terms:
        return []
    hits: dict[int, dict] = {}
    for term in terms:
        try:
            found = db.search(term, limit=limit * 2)
        except Exception:
            log.debug("keyword fallback search failed for %r", term, exc_info=True)
            continue
        for r in found:
            h = hits.setdefault(r["id"], {"doc_id": r["id"], "source": r["source"], "path": r["path"],
                                          "title": r["title"], "matched": 0, "in_title": 0, "excerpt": ""})
            h["matched"] += 1
            if term in (r["title"] or "").casefold():
                h["in_title"] += 1
    # More distinct words first; ties go to docs whose title holds the words.
    ranked = sorted(hits.values(), key=lambda h: (-h["matched"], -h["in_title"], h["path"]))
    out = []
    for h in ranked[:limit]:
        h.pop("in_title")
        h["score"] = round(h.pop("matched") / len(terms), 3)
        out.append(h)
    return out


# ---------- whose documents those are ----------

def _filter_by_project(rows: list[dict], project_key: str | None) -> list[dict]:
    """Keep only the documents that belong to this project (plus shared ones).

    The RAG used to search every document of every project, so a question
    about one business answered with another business's files — and cited
    them. Now a question about a project only sees that project (and the
    documents no project owns). 2026-10-23.
    """
    if not project_key or not rows:
        return rows
    ids = [r["doc_id"] for r in rows if r.get("doc_id") is not None]
    if not ids:
        return rows
    owner: dict[int, str | None] = {}
    try:
        with db.db() as conn:
            marks = ",".join("?" * len(ids))
            for r in conn.execute(
                f"SELECT id, project_key FROM documents WHERE id IN ({marks})", ids  # noqa: S608 - fixed placeholders
            ):
                owner[r["id"]] = r["project_key"]
    except Exception:
        # No project_key column yet (older DB): keep the old behaviour.
        return rows
    if not owner:
        return rows
    keep: set[int] = set()
    for r in rows:
        doc_id = r.get("doc_id")
        if doc_id not in owner:
            continue  # unknown document: leave it out, it is not ours
        pkey = owner[doc_id]
        # A note that belongs to nobody is an idea, and an idea is welcome
        # everywhere. A note that belongs to another project stays out:
        # the notes that talk about this project are attributed to it by
        # notes_structure, so nothing is lost by keeping the line here.
        if pkey == project_key or pkey is None:
            keep.add(doc_id)
    if not keep:
        # Nothing of this project (and nothing shared): an honest empty
        # answer beats another business's files.
        return []
    return [r for r in rows if r.get("doc_id") in keep]


# ---------- the retrieval ----------

def _retrieve(question: str, *, k: int = 8, project_key: str | None = None) -> list[dict]:
    """Retrieve top-K most relevant documents.

    Strategy:
      1. Semantic search via embeddings (cosine).
      1b. If that yields nothing (lean desktop build without the embedding
          model, or nothing embedded yet), fall back to keyword search.
      2. If a project_key is detected/forced, keep only that project's
         documents (and the shared ones), then boost the ones that mention
         the project.
      3. Return top-K with metadata for citations.
    """
    # Try semantic
    try:
        rows = embeddings.search(question, limit=k * 2)
    except Exception:
        rows = []
    if not rows:
        rows = _keyword_retrieve(question, limit=k * 2)
    # The learned re-ranker gets a say before the project rules: it can promote
    # a document the similarity score put outside the top K. Without a trained
    # model, or with too little data to trust it, this returns the rows
    # unchanged — the retrieval order stays the default.
    try:
        from .learning import ranker as _ranker
        rows = _ranker.rerank(question, rows, project_key=project_key)
    except Exception:
        log.debug("citation re-ranker failed, keeping the retrieval order", exc_info=True)
    # Isolate by project: never answer about business A with business B's
    # files (2026-10-23). And the detected project's own documents go first:
    # appended after the similarity hits they never made the top K, and
    # similarity alone ranks look-alike words above them ("ConductLoop" →
    # "Code of Conduct").
    rows = _filter_by_project(rows, project_key)
    if project_key:
        needle = f"%{project_key.lower()}%"
        with db.db() as conn:
            proj_docs = conn.execute(
                # The column that says who owns a document is what decides.
                # The path and title are a second way in, but only for a
                # document that no project owns yet: matching the path of
                # another project's file would put it back in the answer.
                "SELECT id, source, path, title, mtime FROM documents "
                "WHERE project_key = ? OR (project_key IS NULL AND "
                "(lower(path) LIKE ? OR lower(coalesce(title, '')) LIKE ?)) "
                "ORDER BY mtime DESC LIMIT 200",
                (project_key, needle, needle),
            ).fetchall()
        ids = {d["id"] for d in proj_docs}
        rows = [{"doc_id": d["id"], "source": d["source"], "path": d["path"], "title": d["title"],
                 "score": 1.0, "excerpt": ""} for d in proj_docs] + [r for r in rows if r.get("doc_id") not in ids]
    # Fetch full content for the top K
    out: list[dict] = []
    for r in rows[:k]:
        doc_id = r.get("doc_id")
        if doc_id is None:
            continue
        with db.db() as conn:
            drow = conn.execute("SELECT content FROM documents WHERE id = ?", (doc_id,)).fetchone()
        text = (drow["content"] if drow else "")[:2000]
        out.append({
            "doc_id": r["doc_id"],
            "source": r["source"],
            "path": r["path"],
            "title": r["title"] or Path(r["path"]).name,
            "score": r.get("score", 0.0),
            "excerpt": text[:400],
            "content": text,
        })
    return out


# ---------- the citations ----------

def _format_context(docs: list[dict]) -> tuple[str, list[dict]]:
    """Build a context block + a list of citations.

    Vault content is redacted (API keys, tokens, private keys…) before it goes
    into the prompt: the prompt leaves the Mac, the credential must not."""
    from .redact import redact_secrets
    parts = []
    citations: list[dict] = []
    for i, d in enumerate(docs, 1):
        cite = {
            "n": i,
            "source": d["source"],
            "path": d["path"],
            "title": d["title"],
            "score": d.get("score", 0.0),
            # The id lets the UI open the document straight from the citation
            # and report which one was opened (the re-ranker's only signal).
            "doc_id": d.get("doc_id"),
        }
        citations.append(cite)
        if d.get("untrusted"):
            # Third-party text (web clips): title and path are page-controlled,
            # so they travel inside the already-wrapped content, never before it.
            parts.append(f"[{i}] ({d['source']})\ncontent:\n{redact_secrets(d['content'])}\n")
            continue
        # Titles and paths come from filenames and H1s, which can hold a
        # credential just like the body.
        parts.append(
            f"[{i}] ({d['source']}) {redact_secrets(str(d['title']))}\n"
            f"path: {redact_secrets(str(d['path']))}\n"
            f"content:\n{redact_secrets(d['content'])}\n"
        )
    return "\n".join(parts), citations
