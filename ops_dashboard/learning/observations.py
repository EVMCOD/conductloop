"""What the code sessions learn from their own failures (task #16).

A session whose task ends ``blocked`` or ``failed`` leaves one observation
here: what kind of failure it was (a short signature), how many times that
same signature has happened and when it was seen for the last time. The same
signature three times in a row is a *pattern* — the thing the owner wants to
see — and not an accident.

Nothing personal is stored: no text of the session, no path and no secret.
The reason is reduced to a signature of a fixed vocabulary plus a short
sanitised detail, and the repository is identified by a hash of its path,
never by the path itself. Everything stays on this machine.
"""
from __future__ import annotations

import hashlib
import logging
import time
from typing import Any

from .. import db, privacy

log = logging.getLogger("conductloop.learning.observations")

# The two ways a task of a session can end badly.
KINDS = ("blocked", "failed")
# How long a pattern is remembered (the failure log keeps 30 days).
RETENTION_DAYS = 90
MAX_DETAIL = 160
RECENT_LIMIT = 5

# The reasons the runner writes, reduced to a code. The order matters: the
# first match wins, so the most specific reason comes first ("dry-merge
# conflict" before "conflict", "token budget exhausted" before "budget
# exhausted"). A reason that is not in this vocabulary is "other": a free
# text that slipped in never becomes a signature.
_SIGNATURES: tuple[tuple[str, str], ...] = (
    ("dry-merge conflict", "dry_merge_conflict"),
    ("integration check failed", "integration_check_failed"),
    ("blocked by dependency", "blocked_by_dependency"),
    ("worktree", "worktree_error"),
    ("iteration limit", "iteration_limit"),
    ("token budget exhausted", "token_budget_exhausted"),
    ("budget exhausted", "budget_exhausted"),
    ("no price configured", "price_missing"),
    ("cooldown", "provider_cooldown"),
    ("provider", "provider_error"),
    ("supervisor", "session_crashed"),
    ("crashed", "session_crashed"),
    ("cancelled", "cancelled"),
    ("rejected", "rejected_by_user"),
    ("conflict", "conflict"),
)


def classify(reason: str | None) -> str:
    """The signature of a reason: a code of the vocabulary above."""
    text = (reason or "").strip().lower()
    if not text:
        return "unknown"
    for needle, signature in _SIGNATURES:
        if needle in text:
            return signature
    return "other"


def _detail(reason: str | None) -> str:
    """The reason, without paths and without credentials, in one line."""
    return privacy.shorten(privacy.scrub(reason), MAX_DETAIL)


def repo_hash(repo_path: str | None) -> str:
    """A stable id for a repository that says nothing about where it is."""
    if not repo_path:
        return ""
    return hashlib.sha256(str(repo_path).encode("utf-8")).hexdigest()[:12]


def record(kind: str, reason: str | None = None, *, session_id: int | None = None,
           task_id: int | None = None, repo_path: str | None = None) -> dict | None:
    """One observation of a session that ended badly. Never raises.

    The same pattern (kind + signature + repository) is counted instead of
    stored again: the row is the number of times it happened.
    """
    try:
        if kind not in KINDS:
            return None
        now = int(time.time())
        signature = classify(reason)
        detail = _detail(reason)
        repo = repo_hash(repo_path)
        with db.db() as conn:
            conn.execute(
                "INSERT INTO learning_observations (kind, signature, detail, repo_hash, occurrences,"
                " session_id, task_id, first_seen, last_seen, created_at)"
                " VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, ?)"
                " ON CONFLICT(kind, signature, repo_hash) DO UPDATE SET"
                "  occurrences = occurrences + 1,"
                "  detail = excluded.detail,"
                "  session_id = excluded.session_id,"
                "  task_id = excluded.task_id,"
                "  last_seen = excluded.last_seen",
                (kind, signature, detail, repo, session_id, task_id, now, now, now))
            conn.execute("DELETE FROM learning_observations WHERE last_seen < ?",
                         (now - RETENTION_DAYS * 86400,))
            row = conn.execute(
                "SELECT * FROM learning_observations"
                " WHERE kind = ? AND signature = ? AND repo_hash = ?",
                (kind, signature, repo)).fetchone()
        return dict(row) if row is not None else None
    except Exception:
        log.debug("could not record the observation", exc_info=True)
        return None


def recent_lessons(*, limit: int = RECENT_LIMIT) -> dict:
    """The compact summary of the last lessons the sessions learned.

    ``items`` are the failure patterns, the most recent first: the one that
    keeps coming back is the one the owner has to look at.
    """
    empty = {"total": 0, "patterns": 0, "recurring": 0, "items": []}
    try:
        with db.db() as conn:
            rows = conn.execute(
                "SELECT kind, signature, detail, repo_hash, occurrences, first_seen, last_seen"
                " FROM learning_observations ORDER BY last_seen DESC, occurrences DESC LIMIT ?",
                (max(1, min(int(limit), 50)),)).fetchall()
            total = int(conn.execute(
                "SELECT COALESCE(SUM(occurrences), 0) FROM learning_observations").fetchone()[0])
            patterns = int(conn.execute(
                "SELECT COUNT(*) FROM learning_observations").fetchone()[0])
            recurring = int(conn.execute(
                "SELECT COUNT(*) FROM learning_observations WHERE occurrences > 1").fetchone()[0])
    except Exception:
        log.debug("could not read the observations", exc_info=True)
        return empty
    items: list[dict[str, Any]] = []
    for r in rows:
        count = int(r["occurrences"])
        items.append({
            "kind": r["kind"],
            "signature": r["signature"],
            "detail": r["detail"] or "",
            "repo": r["repo_hash"] or "",
            "count": count,
            "recurring": count > 1,
            "first_seen": int(r["first_seen"]),
            "last_seen": int(r["last_seen"]),
        })
    return {"total": total, "patterns": patterns, "recurring": recurring, "items": items}


def summary() -> dict:
    """The summary of the observations (the same shape as ``recent_lessons``)."""
    return recent_lessons()


# The name the package exports: ``learning.record_observation(...)``.
record_observation = record
