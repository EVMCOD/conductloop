"""How the app finds what it has indexed.

The index holds one row per document — a note of the vault, a page of a
connector, a live URL. This module is the way into those rows: the search
that ranks them, the listings the dashboard shows, and the two functions
that open and close an indexing run.

The search has three layers, and every layer only adds the rows the previous
one missed, so a document is never listed twice:

* FTS5 first, in relevance order — it matches word forms (singular/plural,
  another spacing) that a literal substring search cannot see;
* LIKE second, for the exact substrings the full-text index does not cover;
* a fuzzy pass over the titles, last, so a typo still finds the note.

A query can also carry a date range ("last week") or a project prefix
(":project text"): both are parsed here, next to the search that uses them.

Split out of ``db.py``. ``db.py`` re-exports the names, so every caller that
reached for ``db.search`` (or for the other helpers) keeps working.
"""
from __future__ import annotations

import datetime as _dt
import logging
import re
import sqlite3
import time
from contextlib import AbstractContextManager

log = logging.getLogger("conductloop.db")


def _conn() -> AbstractContextManager[sqlite3.Connection]:
    """The connection context manager of ``db.py``.

    Imported lazily, on purpose: ``db.py`` re-exports the helpers of this
    module, so a module-level import here would be circular — importing this
    module first would leave ``db.py`` importing names that do not exist yet.
    """
    from ops_dashboard import db as _dbmod

    return _dbmod.db()


# ---- Date range parser ----

WEEKDAY_NAMES = {
    "lunes": 0, "martes": 1, "mi\u00e9rcoles": 2, "miercoles": 2, "jueves": 3,
    "viernes": 4, "s\u00e1bado": 5, "sabado": 5, "domingo": 6,
}
MONTH_NAMES = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6,
    "julio": 7, "agosto": 8, "septiembre": 9, "setiembre": 9, "octubre": 10,
    "noviembre": 11, "diciembre": 12,
}


def parse_date_range(query: str) -> tuple | None:
    """Try to extract a date range from a free-text query. Returns (since_ts, until_ts) or None."""
    q = query.lower()
    now = _dt.datetime.now()
    today = _dt.datetime(now.year, now.month, now.day)
    end_of_today = int(today.timestamp()) + 86399
    start_of_today = int(today.timestamp())
    if "hoy" in q:
        return (start_of_today, end_of_today)
    if "anteayer" in q or "antier" in q:
        y = today - _dt.timedelta(days=2)
        return (int(y.timestamp()), int(y.timestamp()) + 86399)
    if "ayer" in q:
        y = today - _dt.timedelta(days=1)
        return (int(y.timestamp()), int(y.timestamp()) + 86399)
    if "esta semana" in q:
        ws = today - _dt.timedelta(days=today.weekday())
        return (int(ws.timestamp()), end_of_today)
    if "este mes" in q:
        start = _dt.datetime(today.year, today.month, 1)
        return (int(start.timestamp()), end_of_today)
    if "este a\u00f1o" in q or "este ano" in q:
        start = _dt.datetime(today.year, 1, 1)
        return (int(start.timestamp()), end_of_today)
    if "semana pasada" in q:
        this_mon = today - _dt.timedelta(days=today.weekday())
        last_mon = this_mon - _dt.timedelta(days=7)
        last_sun = this_mon - _dt.timedelta(days=1)
        return (int(last_mon.timestamp()), int(last_sun.timestamp()) + 86399)
    if "mes pasado" in q:
        first_this = _dt.datetime(today.year, today.month, 1)
        last_month_end = first_this - _dt.timedelta(days=1)
        last_month_start = _dt.datetime(last_month_end.year, last_month_end.month, 1)
        return (int(last_month_start.timestamp()), int(last_month_end.timestamp()) + 86399)
    if "\u00faltimos 7 d\u00edas" in q or "ultimos 7 dias" in q or "\u00faltima semana" in q:
        return (int((today - _dt.timedelta(days=7)).timestamp()), end_of_today)
    if "\u00faltimos 30 d\u00edas" in q or "ultimos 30 dias" in q or "\u00faltimo mes" in q:
        return (int((today - _dt.timedelta(days=30)).timestamp()), end_of_today)
    if "\u00faltimos 90 d\u00edas" in q or "ultimos 90 dias" in q:
        return (int((today - _dt.timedelta(days=90)).timestamp()), end_of_today)
    m = re.search(r"el\s+(\d{1,2})\s+de\s+([a-z\u00e1\u00e9\u00ed\u00f3\u00fa\u00f1]+)(?:\s+de\s+(\d{4}))?", q)
    if m:
        day = int(m.group(1))
        month = MONTH_NAMES.get(m.group(2))
        year = int(m.group(3)) if m.group(3) else today.year
        if month:
            try:
                d = _dt.datetime(year, month, day)
                return (int(d.timestamp()), int(d.timestamp()) + 86399)
            except ValueError:
                pass
    return None


# ---- Project prefix parser ----

PROJECT_PREFIX_RE = re.compile(r"^:([a-z0-9_\-]+)(?:\s+(.*))?$", re.IGNORECASE)


def parse_project_prefix(query: str) -> tuple[str | None, str]:
    """Parse ':project query' or ':project' alone. Returns (project_key, remaining_query)."""
    m = PROJECT_PREFIX_RE.match(query.strip())
    if m:
        return m.group(1).lower(), (m.group(2) or "").strip()
    return None, query


def _casefold(value: object) -> str | None:
    """SQL function for Unicode-aware case-insensitive matching in search()."""
    return None if value is None else str(value).casefold()


def _folded_excerpt(content: str, query: str, width: int = 220,
                    require: bool = False) -> str:
    """Excerpt around the case-folded match, at the offset in the ORIGINAL text
    (folding can change length: "ß" → "ss").

    With require=True an absent match yields an empty string instead of the
    head of the text, so a caller can tell "found here" from "fell back".
    """
    q = query.casefold()
    folded: list[str] = []
    origin: list[int] = []
    for i, ch in enumerate(content):
        f = ch.casefold()
        folded.append(f)
        origin.extend([i] * len(f))
    pos = "".join(folded).find(q)
    if pos < 0:
        return "" if require else content[:width]
    start = origin[pos] if pos >= 0 else 0
    return content[start:start + width]


def _like_search(query: str, fold: str, source: str | None, limit: int) -> list:
    with _conn() as conn:
        if fold == "cl_casefold":
            conn.create_function("cl_casefold", 1, _casefold, deterministic=True)
            # content is cut in Python here, see _folded_excerpt
            excerpt = "d.content AS excerpt"
            matches = ("({fold}(d.content) LIKE '%' || {fold}(?) || '%')"
                       " OR ({fold}(d.title) LIKE '%' || {fold}(?) || '%')"
                       " OR ({fold}(d.path)  LIKE '%' || {fold}(?) || '%')")
        else:
            excerpt = f"substr(d.content, MAX(1, instr({fold}(d.content), {fold}(?))), 220) AS excerpt"
            # The path is matched too: searching for a project or a repo name
            # must find its documents even when neither the title nor the body
            # mentions it (2026-10-23).
            matches = ("({fold}(d.content) LIKE '%' || {fold}(?) || '%')"
                       " OR ({fold}(d.title) LIKE '%' || {fold}(?) || '%')"
                       " OR ({fold}(d.path)  LIKE '%' || {fold}(?) || '%')")
        sql = f"""
            SELECT
                d.id, d.source, d.path, d.title,
                {excerpt},
                d.metadata
            FROM documents d
            WHERE ({matches.format(fold=fold)})
        """
        # Bindings follow the order they appear in the statement: the excerpt
        # comes first (it is in the SELECT), then the three match terms, then
        # the optional source and the limit.
        params: list = [query] * (3 if fold == "cl_casefold" else 4)
        if source:
            sql += " AND d.source = ?"
            params.append(source)
        sql += " ORDER BY length(d.content) LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
    if fold != "cl_casefold":
        return list(rows)
    return [{**dict(r), "excerpt": _folded_excerpt(r["excerpt"] or "", query)} for r in rows]


# Stopwords in both languages the product is used in: dropping "de" / "the"
# keeps a two-word query from matching every document that happens to contain
# a common word.
_FTS_STOPWORDS = {
    "and", "or", "not", "a", "an", "the", "of", "to", "in", "on", "for",
    "de", "la", "el", "los", "las", "un", "una", "y", "o", "en", "con", "por",
    "para", "del", "al", "que", "es", "son", "with", "from", "at", "by",
}


def _fts_query(query: str) -> str:
    """Turn a human query into a safe FTS5 MATCH expression.

    FTS5 has its own query language, so anything the user types can be a
    syntax error ("NOT", an unbalanced quote, "NEAR(...)"). Every term is
    emitted as an explicit quoted string instead: quoted input is taken
    literally, and ``*`` after it makes it a prefix match so "indicador"
    still finds "indicadores". 2026-10-23.
    """
    terms: list[str] = []
    for raw in (query or "").split():
        term = raw.strip().strip('"').strip("'").strip()
        if not term:
            continue
        if term.lower() in _FTS_STOPWORDS:
            continue
        # Skip pure operators and anything with FTS5 syntax characters.
        if not any(ch.isalnum() for ch in term):
            continue
        terms.append('"' + term.replace('"', "") + '"*')
    return " OR ".join(terms)


def _row_project(doc_id: int) -> str | None:
    """The project a document belongs to, for the LIKE-layer filter."""
    with _conn() as conn:
        row = conn.execute("SELECT project_key FROM documents WHERE id = ?",
                           (int(doc_id),)).fetchone()
    return row["project_key"] if row else None


def _fts_search(query: str, limit: int, source: str | None,
                project_key: str | None = None) -> list:
    """Ranked full-text search over the FTS5 index of ``documents``.

    LIKE only matches a literal substring, so it misses a query word written
    in the singular, with different spacing, or as one of several words. FTS5
    answers all of those and returns them in relevance order. 2026-10-23.
    """
    match = _fts_query(query)
    if not match:
        return []
    # documents_fts columns are (title, content, tags): content is index 1.
    # Reading index 2 silently returned the tags column, which is why a body
    # hit produced an empty excerpt.
    sql = """
        SELECT d.id, d.source, d.path, d.title,
               snippet(documents_fts, 0, '', '', '…', 12) AS title_snip,
               snippet(documents_fts, 1, '', '', '…', 14) AS content_snip,
               substr(IFNULL(d.content, ''), 1, 220) AS head,
               d.metadata,
               bm25(documents_fts, 0.0, 4.0, 1.0) AS score
        FROM documents_fts JOIN documents d ON d.id = documents_fts.rowid
        WHERE documents_fts MATCH ?
    """
    params: list = [match]
    if source:
        sql += " AND d.source = ?"
        params.append(source)
    if project_key:
        sql += " AND d.project_key = ?"
        params.append(project_key)
    # bm25() is negative-better; the weights favour a title hit over a body one.
    sql += " ORDER BY score LIMIT ?"
    params.append(limit)
    try:
        with _conn() as conn:
            rows = conn.execute(sql, params).fetchall()
    except Exception as e:
        # A malformed MATCH must never take the endpoint down.
        log.debug("fts search failed for %r: %s", query, e)
        return []
    return [{**dict(r), "excerpt": _best_excerpt(r, query)} for r in rows]


def _best_excerpt(row, query: str) -> str:
    """Text around the match, the way the product has always shown it.

    FTS5's own snippet() returns a window of tokens, which on a short
    document is the whole thing — so a hit in the middle of the text showed
    no context at all. The case-folded offset is therefore the primary
    excerpt, because it is centred on the match; the FTS snippet and then the
    head of the document serve the cases where the words differ in form
    (stemmed, inflected) and no literal offset exists. 2026-10-23.
    """
    keys = row.keys()
    head = (row["head"] if "head" in keys else "") or ""
    if query and query.strip():
        folded = _folded_excerpt(head, query, width=220, require=True)
        if folded:
            return folded[:400]
    for key in ("content_snip", "title_snip"):
        value = ((row[key] if key in keys else "") or "").strip()
        if value:
            return value[:400]
    return head[:220]


def search(query: str, *, limit: int = 20, source: str | None = None,
           fuzzy: bool = False, project_key: str | None = None) -> list[sqlite3.Row]:
    """Search title + content, ranked.

    FTS5 first (relevance-ordered, catches word forms LIKE misses), then LIKE
    for the exact-substring cases the index does not cover, then fuzzy on
    titles for typos. Each layer only contributes rows the previous one
    missed. 2026-10-23.
    """
    if not query.strip():
        return []
    # SQLite's lower() only folds ASCII, so "DECISIÓN" never matched "decisión".
    # Non-ASCII queries fold with Python's str.casefold() (registered per
    # connection). ASCII queries try the faster built-in lower() first and fall
    # back to casefold when it finds nothing ("STRASSE" vs "Straße").
    rows: list = []
    seen_ids: set = set()
    if project_key is None:
        for row in _fts_search(query, limit, source):
            seen_ids.add(row["id"])
            rows.append(row)
    if len(rows) < limit:
        if query.isascii():
            extra = _like_search(query, "lower", source, limit)
        else:
            extra = []
        if not extra and len(rows) < limit:
            extra = _like_search(query, "cl_casefold", source, limit)
        if project_key:
            with _conn() as conn:
                extra = [r for r in extra if _row_project(r["id"]) == project_key]
        for r in extra:
            rid = r["id"]
            if rid in seen_ids:
                continue
            seen_ids.add(rid)
            rows.append(dict(r))
    if fuzzy and query:
        # Augment with fuzzy matches on title that neither FTS nor LIKE caught
        seen_ids = {r["id"] for r in rows}
        try:
            from rapidfuzz import fuzz, process
            with _conn() as conn:
                # Cap the fuzzy scan at 5000 titles to avoid loading the whole vault.
                fsql = ("SELECT id, source, path, title, content, metadata FROM documents "
                        "WHERE title IS NOT NULL AND title != ''")
                fparams: list = []
                if source:  # fuzzy matches honour the source filter too
                    fsql += " AND source = ?"
                    fparams.append(source)
                if project_key:
                    fsql += " AND project_key = ?"
                    fparams.append(project_key)
                titles = conn.execute(fsql + " ORDER BY mtime DESC LIMIT 5000", fparams).fetchall()
            scored = process.extract(query, [t["title"] for t in titles],
                                    scorer=fuzz.WRatio, limit=limit, score_cutoff=55)
            for _match_str, score, idx in scored:
                if score < 55: continue
                t = titles[idx]
                if t["id"] in seen_ids: continue
                excerpt = (t["content"] or "")[:220]
                rows.append({"id": t["id"], "source": t["source"], "path": t["path"],
                             "title": t["title"], "excerpt": excerpt, "metadata": t["metadata"]})
        except Exception as e:
            log.debug("fuzzy search failed: %s", e)
    return rows


def documents_by_path(path: str, *, limit: int = 5) -> list[dict]:
    """Documents stored under exactly ``path`` (any source), search-row shaped."""
    with _conn() as conn:
        rows = conn.execute("SELECT id, source, path, title, substr(content, 1, 220) AS excerpt, metadata "
                            "FROM documents WHERE path = ? ORDER BY id LIMIT ?", (path, limit)).fetchall()
    return [dict(r) for r in rows]


def stats() -> dict:
    with _conn() as conn:
        total = conn.execute("SELECT COUNT(*) AS c FROM documents").fetchone()["c"]
        per_source = conn.execute(
            "SELECT source, COUNT(*) AS c FROM documents GROUP BY source ORDER BY c DESC"
        ).fetchall()
        last_runs = conn.execute(
            "SELECT source, started_at, ended_at, indexed, skipped, errors "
            "FROM index_runs ORDER BY id DESC LIMIT 10"
        ).fetchall()
        return {
            "total": total,
            "per_source": [dict(r) for r in per_source],
            "last_runs": [dict(r) for r in last_runs],
        }


def recent(*, source: str | None = None, limit: int = 20) -> list[sqlite3.Row]:
    with _conn() as conn:
        sql = "SELECT source, path, title, mtime, size FROM documents"
        params: list = []
        if source:
            sql += " WHERE source = ?"
            params.append(source)
        sql += " ORDER BY mtime DESC LIMIT ?"
        params.append(limit)
        return conn.execute(sql, params).fetchall()


def recent_documents(*, limit: int = 100, source: str | None = None) -> list[dict]:
    """Like recent() but returns full rows (with id, content, etc) as dicts."""
    with _conn() as conn:
        sql = "SELECT id, source, path, title, mtime, size FROM documents"
        params: list = []
        if source:
            sql += " WHERE source = ?"
            params.append(source)
        sql += " ORDER BY mtime DESC LIMIT ?"
        params.append(limit)
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def start_index_run(source: str) -> int:
    """Start an indexing run. Returns the index_runs.id."""
    with _conn() as conn:
        cur = conn.execute(
            "INSERT INTO index_runs (source, started_at) VALUES (?, ?)",
            (source, int(time.time())),
        )
        # An INSERT always leaves a rowid behind; the "or 0" is the same
        # guard db_documents.py uses (the type of a rowid is nullable).
        return cur.lastrowid or 0


def end_run(run_id: int, *, indexed: int, skipped: int, errors: int, notes: str | None = None) -> None:
    with _conn() as conn:
        conn.execute(
            "UPDATE index_runs SET ended_at = ?, indexed = ?, skipped = ?, errors = ?, notes = ? "
            "WHERE id = ?",
            (int(time.time()), indexed, skipped, errors, notes, run_id),
        )
