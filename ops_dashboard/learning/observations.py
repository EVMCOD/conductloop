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

Task #17 adds the two ends of the loop:

* the owner turns a useful observation into a **lesson** with one click
  (``approve_as_lesson``), and throws the rest away (``dismiss``);
* the next session starts knowing what the last ones learned
  (``learning.injection``): the lessons the owner approved and the patterns
  of this repository that keep coming back.

Task #18 closes it: the session runner asks this module for the top
lessons of the repository (``select_for_session``) and puts them in the
first prompt of the task (``prompt_block``), and the event
``learning.lessons_injected`` says what went in.
"""
from __future__ import annotations

import hashlib
import logging
import time
from pathlib import Path
from typing import Any

from .. import db, privacy

log = logging.getLogger("conductloop.learning.observations")

# The two ways a task of a session can end badly.
KINDS = ("blocked", "failed")
# How long a pattern is remembered (the failure log keeps 30 days).
RETENTION_DAYS = 90
MAX_DETAIL = 160
RECENT_LIMIT = 5
# A failure that happened once is an accident; the same one twice is a
# pattern, and a pattern is worth telling the next session about.
MIN_PATTERN_OCCURRENCES = 2
# How many lessons go into the first prompt of a task (task #18). The block
# has to stay small, but it has to carry two things at once: the rules this
# repository learned on its own and the standing rules of whoever directs
# the loop. With three slots one of the two was left out on most tasks.
MAX_INJECT = 5
# How long one injected line may be: the block is a rule, not a paragraph.
MAX_LINE = 240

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
    # The four ways the sessions really failed in this repository (task #155):
    # the run out of time, the provider out of quota, the provider out of
    # words, and the browser that is not there. Before these, all of them
    # were the same signature ("other") and all of them became the same
    # useless rule.
    ("usage limit reached", "token_limit"),
    ("ran for more than", "timeout"),
    ("empty or malformed", "malformed_response"),
    ("browser is not available", "browser_unavailable"),
    ("changed nothing", "empty_diff"),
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

# What to do next time, per signature. This is the rule an observation
# becomes when the owner approves it with one click: the observation says
# what went wrong, the advice says what to do about it. The wording is
# deliberately about the *next* run — a lesson is a rule, not a story.
_ADVICE: dict[str, str] = {
    "dry_merge_conflict": "The base branch moved and the merge conflicted: rebase before writing.",
    "conflict": "There was a conflict with the base branch: rebase before writing.",
    "integration_check_failed": "The integration check failed after the changes: run it before finishing.",
    "blocked_by_dependency": "The task was blocked by a dependency: check it before starting.",
    "worktree_error": "The worktree could not be used: check it before writing.",
    "iteration_limit": "The task ran out of iterations: split it into smaller steps.",
    "token_budget_exhausted": "The task ran out of tokens: work in smaller steps.",
    "token_limit": "The provider's usage limit was reached: split the work into smaller turns and finish what fits.",
    "timeout": "The task did not finish in the time it was given: split it into smaller steps that each finish on their own.",
    "malformed_response": "The provider answered with an empty or malformed body: repeat the step and keep the change small.",
    "browser_unavailable": "The in-app browser is not available in this build: do not plan browser work, ask instead.",
    "empty_diff": "The task ended without a change: make the task smaller and more concrete before running it.",
    "budget_exhausted": "The task ran out of budget: keep the change small.",
    "price_missing": "The model has no price configured: set it before running a session.",
    "provider_cooldown": "The provider was in cooldown: wait before running the task.",
    "provider_error": "The provider failed: retry with a smaller step.",
    "session_crashed": "The session crashed: run the task again in smaller steps.",
    "cancelled": "The task was cancelled before it finished.",
    "rejected_by_user": "The owner rejected the result: check the task before running it again.",
}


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
    keeps coming back is the one the owner has to look at. The ones the owner
    already dealt with (turned into a lesson or thrown away) are not offered
    again.
    """
    empty = {"total": 0, "patterns": 0, "recurring": 0, "items": []}
    try:
        with db.db() as conn:
            rows = conn.execute(
                "SELECT id, kind, signature, detail, repo_hash, occurrences, first_seen, last_seen"
                " FROM learning_observations"
                " WHERE dismissed_at IS NULL AND lesson_id IS NULL"
                " ORDER BY last_seen DESC, occurrences DESC LIMIT ?",
                (max(1, min(int(limit), 50)),)).fetchall()
            total = int(conn.execute(
                "SELECT COALESCE(SUM(occurrences), 0) FROM learning_observations"
                " WHERE dismissed_at IS NULL AND lesson_id IS NULL").fetchone()[0])
            patterns = int(conn.execute(
                "SELECT COUNT(*) FROM learning_observations"
                " WHERE dismissed_at IS NULL AND lesson_id IS NULL").fetchone()[0])
            recurring = int(conn.execute(
                "SELECT COUNT(*) FROM learning_observations"
                " WHERE occurrences > 1 AND dismissed_at IS NULL AND lesson_id IS NULL").fetchone()[0])
    except Exception:
        log.debug("could not read the observations", exc_info=True)
        return empty
    items: list[dict[str, Any]] = []
    for r in rows:
        count = int(r["occurrences"])
        items.append({
            "id": int(r["id"]),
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


def relevant(repo_path: str | None = None, *, limit: int = 10,
             min_occurrences: int = MIN_PATTERN_OCCURRENCES) -> list[dict]:
    """The failure patterns of this repository that keep coming back.

    A pattern is a failure that happened more than once: an accident is not a
    rule, and a rule nobody approved is not injected in a session. The
    observations the owner already dealt with are left out.
    """
    try:
        with db.db() as conn:
            rows = conn.execute(
                "SELECT id, kind, signature, detail, repo_hash, occurrences, first_seen, last_seen"
                " FROM learning_observations"
                " WHERE repo_hash = ? AND occurrences >= ?"
                "   AND dismissed_at IS NULL AND lesson_id IS NULL"
                " ORDER BY occurrences DESC, last_seen DESC LIMIT ?",
                (repo_hash(repo_path), max(1, int(min_occurrences)),
                 max(1, min(int(limit), 50)))).fetchall()
    except Exception:
        log.debug("could not read the observations", exc_info=True)
        return []
    out: list[dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        item["advice"] = advice(r["signature"])
        item["text"] = item["advice"] or (r["detail"] or "")
        out.append(item)
    return out


def advice(signature: str | None) -> str:
    """The rule behind a signature: what to do next time.

    Empty for a signature the vocabulary does not know: the detail of the
    observation is then the only thing that can be said about it.
    """
    return _ADVICE.get(str(signature or ""), "")


def _row(observation_id: Any) -> dict:
    """The observation, or a LearningError when it is not there."""
    from .store import LearningError
    try:
        oid = int(observation_id)
    except (TypeError, ValueError) as e:
        raise LearningError("bad_id", "id must be an integer") from e
    with db.db() as conn:
        row = conn.execute("SELECT * FROM learning_observations WHERE id = ?", (oid,)).fetchone()
    if not row:
        raise LearningError("not_found", "observation not found", 404)
    return dict(row)


def lesson_text(row: dict) -> str:
    """The rule an observation becomes when the owner approves it.

    The advice of the signature when there is one; otherwise a generic rule
    that says how many times the same thing happened. Never a path, never a
    secret: the detail goes through the same scrub as the rest.
    """
    hint = advice(row.get("signature"))
    if hint:
        return hint
    count = int(row.get("occurrences") or 1)
    detail = privacy.shorten(privacy.scrub(row.get("detail") or ""), 120)
    text = (f"This repository failed the same way {count} times: check it before you start.")
    return f"{text} ({detail})" if detail else text


def approve_as_lesson(observation_id: Any, *, scope: str = "global") -> dict:
    """Turn one observation into an **active** lesson (one click).

    The owner is the one who approves it: the click is the approval, so the
    lesson is created active and not proposed. The observation keeps the
    link to the lesson (``lesson_id``) and stops being offered.
    """
    from . import lessons as L
    row = _row(observation_id)
    if row.get("lesson_id"):
        # Already a lesson: do not create a second one.
        return L.get(int(row["lesson_id"]))
    text = lesson_text(row)
    lesson = L.propose(text, scope=scope, source_kind="session_review",
                       source_ref=f"observation:{int(row['id'])}")
    if lesson.get("status") != "active":
        lesson = L.approve(int(lesson["id"]))
    _mark(int(row["id"]), lesson_id=int(lesson["id"]))
    return lesson


def dismiss(observation_id: Any) -> bool:
    """Throw an observation away: it is not a lesson and never was."""
    row = _row(observation_id)
    _mark(int(row["id"]), dismissed=True)
    return True


def _mark(observation_id: int, *, dismissed: bool = False, lesson_id: int | None = None) -> None:
    """Remember that the owner dealt with an observation."""
    now = int(time.time())
    with db.db() as conn:
        if lesson_id is not None:
            conn.execute("UPDATE learning_observations SET lesson_id = ? WHERE id = ?",
                         (int(lesson_id), observation_id))
        if dismissed:
            conn.execute("UPDATE learning_observations SET dismissed_at = ? WHERE id = ?",
                         (now, observation_id))


# ── the injection (task #18) ───────────────────────────────────────────────

def _compact(text: Any, limit: int = MAX_LINE) -> str:
    """One short line: the text goes into the prompt of a task.

    A rule that is too long is cut at a word, never in the middle of one: a
    rule the agent reads as "...ask for the number inst" is a rule it may not
    follow (task #155).
    """
    line = " ".join(str(text or "").split())
    if len(line) <= limit:
        return line
    cut = line[:limit].rsplit(" ", 1)[0].rstrip(" ,;:.-")
    return (cut + "…") if cut else line[:limit]


def _repo_scope(repo_path: str | None) -> str:
    """The scope of the lessons of this repository (``repo:<path>``)."""
    if not repo_path:
        return ""
    try:
        return "repo:" + str(Path(repo_path).expanduser().resolve())
    except OSError:
        return ""


def approved(repo_path: str | None = None, *, limit: int = 10) -> list[dict]:
    """The observations of this repository the owner turned into a lesson.

    Only the ones whose lesson is still active: an archived lesson is not a
    rule any more, so it does not go into the next prompt.
    """
    try:
        with db.db() as conn:
            rows = conn.execute(
                "SELECT o.id, o.kind, o.signature, o.detail, o.lesson_id, o.occurrences, o.last_seen"
                " FROM learning_observations o JOIN lessons l ON l.id = o.lesson_id"
                " WHERE o.repo_hash = ? AND o.dismissed_at IS NULL AND l.status = 'active'"
                " ORDER BY o.occurrences DESC, o.last_seen DESC LIMIT ?",
                (repo_hash(repo_path), max(1, min(int(limit), 50)))).fetchall()
    except Exception:
        log.debug("could not read the approved observations", exc_info=True)
        return []
    out: list[dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        item["text"] = advice(r["signature"]) or (r["detail"] or "")
        out.append(item)
    return out


def _active_lessons(repo_path: str | None, question: str) -> list[dict]:
    """The active lessons that apply to this repository, the best first.

    The lessons of the repository come before the global ones (they are more
    specific), then the ones that talk about the task, then the most
    recently approved.
    """
    from . import lessons as L
    try:
        rows = L.list_lessons(status="active", limit=200)
    except Exception:
        log.debug("could not read the lessons", exc_info=True)
        return []
    scope = _repo_scope(repo_path)
    keep = [r for r in rows
            if str(r.get("scope") or "global") == "global" or str(r.get("scope") or "") == scope]
    q = L._terms(question or "")
    keep.sort(key=lambda r: (str(r.get("scope") or "global") == "global",
                             -len(q & L._terms(str(r.get("text") or ""))),
                             -(int(r.get("reviewed_at") or 0)), -int(r.get("id") or 0)))
    return keep


def _retire_the_rules_that_did_not_help() -> list:
    """Retire the rules the measurement judged as useless (task #174).

    It never raises: a session must not die because the learning log did
    not answer.
    """
    try:
        from . import impact
        return impact.retire_unhelpful()
    except Exception:
        log.debug("could not retire the rules that did not help", exc_info=True)
        return []


def select_for_session(question: str = "", repo_path: str | None = None, *,
                       limit: int = MAX_INJECT) -> list[dict]:
    """The top rules the next session of this repository starts with.

    Only what the owner approved goes in:

    * the observations they turned into a lesson (the pattern of *this*
      repository, with the rule that came out of it);
    * the active lessons that apply here (global, or of this repository).

    A failure nobody approved is not a rule yet: it waits in the list of
    recent observations for a click. At most ``limit`` items (three by
    default): the block goes into the first prompt of the task, so it has
    to stay small.

    A rule that was measured and did not help is not in the block: the
    sweep of the measurement runs first (task #174), so the prompt of this
    task does not carry a rule that the product already retired.
    """
    _retire_the_rules_that_did_not_help()
    top = max(1, min(int(limit), 10))
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    used: set[int] = set()
    for row in approved(repo_path, limit=top):
        text = _compact(row.get("text"))
        if not text or text in seen:
            continue
        items.append({"kind": "observation", "id": int(row["id"]),
                      "lesson_id": int(row["lesson_id"] or 0), "text": text,
                      "signature": str(row.get("signature") or "")})
        seen.add(text)
        used.add(int(row["lesson_id"] or 0))
        if len(items) >= top:
            return items
    for row in _active_lessons(repo_path, question):
        lesson_id = int(row.get("id") or 0)
        if lesson_id in used:
            continue  # the lesson of an observation already injected
        text = _compact(row.get("text"))
        if not text or text in seen:
            continue
        items.append({"kind": "lesson", "id": lesson_id, "text": text,
                      "scope": str(row.get("scope") or "global")})
        seen.add(text)
        if len(items) >= top:
            break
    return items


def prompt_block(items: list[dict]) -> str:
    """The compact block the first prompt of a task carries.

    ``Lessons from previous sessions``: the rules the owner approved and the
    patterns of this repository that became rules. A few lines, never a
    paragraph: the prompt belongs to the task.
    """
    if not items:
        return ""
    lines = ["Lessons from previous sessions (apply them when they fit the task):"]
    for it in items:
        text = _compact(it.get("text"))
        if text:
            lines.append("- " + text)
    return "\n".join(lines) if len(lines) > 1 else ""


def summary() -> dict:
    """The summary of the observations (the same shape as ``recent_lessons``)."""
    return recent_lessons()


# The name the package exports: ``learning.record_observation(...)``.
record_observation = record
