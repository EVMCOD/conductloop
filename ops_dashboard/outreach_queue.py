"""The daily-capped outreach queue of the local Mini-CRM (task #294).

A draft that the owner approved is a message that wants to go out — but
not all at once, and not without the fences the owner put around the
machine. This module is the queue between the two: the approved drafts
wait in it, the tick of the app works on it, and the day has a limit.

The rules of the game, all of them about not sending too much:

* **the daily cap is the law.** What went out today is counted by the
  email connector, and the queue sends at most what is left of the day
  (``remaining_today = max(0, daily_limit - sent_today)``). When the day
  is over, the items stay in the queue: they are not lost, they wait;
* **the safety policy is the law too.** The flag ``send_email`` of the
  policy of the machine decides whether anything goes out at all. When it
  is closed, the queue says so (``blocked_by_policy``) and sends
  nothing — it is not an error;
* **a message that fails does not take the others down.** Every item is
  sent inside its own ``try``: a mail server that refuses leaves the
  rest of the work done, and the item is marked ``failed`` with the
  reason, cleaned of anything that looks like a secret;
* **a prospect is never written twice.** A lead that is already waiting
  in the queue for the same step is not queued again: the answer says
  so (a 409 of the route), and the batch skips it.

The queue lives in the table ``outreach_queue`` (migration 71): the lead,
the step (1 = the first contact, 2 = the follow-up), the state
(``queued``, ``sent``, ``failed``, ``cancelled``), when it is due, when
it went out and why it did not (if it did not).

Nothing here is a secret and nothing here leaves the machine: the rows
are the owner's own pipeline, and the only thing that goes out is the
message the owner approved.
"""
from __future__ import annotations

import logging
import re
import sqlite3
import time
from typing import Any

log = logging.getLogger("conductloop.outreach")

# The name of the table of the queue.
TABLE = "outreach_queue"

# The states of an item of the queue.
STATUS_QUEUED = "queued"
STATUS_SENT = "sent"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"
STATUSES: tuple[str, ...] = (STATUS_QUEUED, STATUS_SENT, STATUS_FAILED, STATUS_CANCELLED)

# The steps of the outreach: the first contact and the follow-up. A lead
# can wait for one of each, but never for two of the same.
STEP_OUTREACH = 1
STEP_FOLLOWUP = 2
STEPS: tuple[int, ...] = (STEP_OUTREACH, STEP_FOLLOWUP)

# How many items a list carries by default, and how many at most.
DEFAULT_LIMIT = 50
MAX_LIMIT = 200

# How many messages one pass of the queue sends by default, and how many
# at most. Ten is a small batch: the cap of the day is the real limit.
DEFAULT_MAX_ITEMS = 10
MAX_MAX_ITEMS = 50

# How many leads a batch reads. The list of the pipeline is not a
# spreadsheet: a queue of a thousand prospects is not a queue.
BATCH_LIMIT = 500

# The longest error that is written down. An error is a sentence for the
# owner, not a log.
MAX_ERROR = 300

# The patterns of a secret in a message of a server. Whatever the reason
# of the failure is, the password of the account never goes into the
# queue.
_SECRET_RE = re.compile(
    r"(?i)\b(pass(?:word|wd)?|secret|token|api[_-]?key|authorization|bearer|credential)s?"
    r"\b\s*[:=]?\s*[^\s,;]+"
)


class OutreachQueueError(RuntimeError):
    """A problem with the queue: what went wrong and what the API answers.

    ``code`` is what the API answers (``not_found``, ``missing_email``,
    ``already_queued``…), ``message`` is what the person reads and
    ``status`` is the HTTP status of the answer (400 for what the owner
    must fix, 404 for a lead that is not there, 409 for a conflict).
    """

    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _conn():
    """The connection context manager of ``db.py``.

    Imported lazily, on purpose: ``db.py`` re-exports the helpers of the
    other db modules, so a module-level import here would be circular.
    """
    from ops_dashboard import db as _dbmod

    return _dbmod.db()


def _now() -> int:
    """The moment, in unix seconds."""
    return int(time.time())


def ensure_schema(conn: sqlite3.Connection) -> None:
    """The table of the queue, if it is not there yet.

    The migration creates it; this is the belt to its braces, for a
    database that was made before the migration existed. Idempotent.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS outreach_queue ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  lead_id INTEGER NOT NULL,"
        "  step INTEGER NOT NULL DEFAULT 1,"
        "  status TEXT NOT NULL DEFAULT 'queued',"
        "  scheduled_at INTEGER NOT NULL DEFAULT 0,"
        "  sent_at INTEGER,"
        "  last_error TEXT,"
        "  created_at INTEGER NOT NULL DEFAULT 0,"
        "  updated_at INTEGER NOT NULL DEFAULT 0)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_outreach_queue_status "
        "ON outreach_queue (status, scheduled_at)")


def _clean(value: Any) -> str:
    """A field of a lead as the text that is read."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return ""
    if isinstance(value, (str, int, float)):
        return str(value).strip()
    return ""


def _mask(match: re.Match) -> str:
    """The name of the secret, without its value."""
    name = match.group(0).split(":")[0].split("=")[0].strip()
    return name + ": ***"


def _redact(text: Any) -> str:
    """The reason of a failure, without anything that looks like a secret.

    The message of a mail server may carry the user name, the host and —
    if the server is not careful — the password. The queue keeps a
    sentence, not a credential: whatever looks like a secret is replaced
    by stars, and the text that is left is short.
    """
    message = " ".join(str(text or "").split())
    if not message:
        return ""
    try:
        from . import email_connector

        secret = email_connector.get_password()
    except Exception:
        secret = None
    if secret:
        message = message.replace(str(secret), "***")
    message = _SECRET_RE.sub(_mask, message)
    if len(message) > MAX_ERROR:
        message = message[: MAX_ERROR - 1] + "…"
    return message


def _row_to_item(row: Any) -> dict:
    """A row of the queue, as the answer of the API writes it."""
    keys = row.keys()
    item = {
        "id": int(row["id"]),
        "lead_id": int(row["lead_id"]),
        "step": int(row["step"]),
        "status": str(row["status"]),
        "scheduled_at": int(row["scheduled_at"] or 0),
        "sent_at": int(row["sent_at"]) if row["sent_at"] is not None else None,
        "last_error": str(row["last_error"] or ""),
        "created_at": int(row["created_at"] or 0),
        "updated_at": int(row["updated_at"] or 0),
    }
    for column in ("name", "company", "email", "draft_subject"):
        item[column] = str(row[column] or "") if column in keys else ""
    return item


def _active_item(lead_id: int, step: int) -> dict | None:
    """The item that waits for that lead at that step, or None.

    "Active" means ``queued``: an item that was sent, that failed or that
    was cancelled does not keep the prospect from being queued again.
    """
    with _conn() as conn:
        ensure_schema(conn)
        row = conn.execute(
            "SELECT * FROM outreach_queue WHERE lead_id = ? AND step = ? AND status = ? "
            "ORDER BY id DESC LIMIT 1",
            (int(lead_id), int(step), STATUS_QUEUED),
        ).fetchone()
    return _row_to_item(row) if row else None


def _insert(lead_id: int, step: int, scheduled_at: int) -> dict:
    """Write the item in the queue and answer it."""
    now = _now()
    with _conn() as conn:
        ensure_schema(conn)
        cur = conn.execute(
            "INSERT INTO outreach_queue (lead_id, step, status, scheduled_at, sent_at, "
            "last_error, created_at, updated_at) VALUES (?, ?, ?, ?, NULL, NULL, ?, ?)",
            (int(lead_id), int(step), STATUS_QUEUED, int(scheduled_at), now, now),
        )
        row = conn.execute(
            "SELECT * FROM outreach_queue WHERE id = ?", (int(cur.lastrowid or 0),)
        ).fetchone()
    return _row_to_item(row)


def _draft_ready(lead: dict) -> bool:
    """Has this lead everything a message needs?"""
    return bool(_clean(lead.get("email"))
                and _clean(lead.get("draft_subject"))
                and _clean(lead.get("draft_body")))


def enqueue_lead(lead_id: int, *, step: int = STEP_OUTREACH,
                 scheduled_at: int | None = None) -> dict:
    """Put one lead in the queue. Answers the item that was written.

    The lead has to be there (404), to have an address, a subject and a
    body (400 for the one that is missing) and to have no item waiting
    for the same step (409): a prospect is never queued twice.

    ``scheduled_at`` is the moment the item is due (the seconds of the
    clock); without it the item is due now.
    """
    from . import db_leads

    try:
        lid = int(lead_id)
    except (TypeError, ValueError):
        raise OutreachQueueError("bad_lead_id", "lead_id must be a number", 400) from None
    try:
        wanted_step = int(step)
    except (TypeError, ValueError):
        raise OutreachQueueError("bad_step", "step must be a number", 400) from None
    if wanted_step not in STEPS:
        raise OutreachQueueError("bad_step", "step must be 1 or 2", 400)

    lead = db_leads.get_lead(lid)
    if not lead:
        raise OutreachQueueError("not_found", "no such lead", 404)
    if not _clean(lead.get("email")):
        raise OutreachQueueError("missing_email", "the lead has no email address", 400)
    if not _clean(lead.get("draft_subject")):
        raise OutreachQueueError("missing_subject", "the lead has no draft subject", 400)
    if not _clean(lead.get("draft_body")):
        raise OutreachQueueError("missing_body", "the lead has no draft body", 400)

    existing = _active_item(lid, wanted_step)
    if existing is not None:
        raise OutreachQueueError(
            "already_queued",
            "this lead is already in the queue for that step", 409)

    when = _now() if scheduled_at is None else int(scheduled_at)
    return _insert(lid, wanted_step, when)


def _queue_language() -> str:
    """The language of the person: the follow-up is written in it."""
    from . import i18n, leads_outreach

    try:
        locale = i18n.current_locale()
    except Exception:
        locale = ""
    if locale in leads_outreach.LANGUAGES:
        return locale
    return leads_outreach.DEFAULT_LANGUAGE


def enqueue_approved(*, include_followups: bool = False) -> dict:
    """Put every approved lead of the pipeline in the queue.

    A lead is queued when it is approved, when it has an address, a
    subject and a body, and when it is not already waiting in the queue.
    The ones that are not are counted as skipped: the answer says how
    many went in and how many did not.

    With ``include_followups`` the follow-ups come too: the leads that
    were sent and have waited three days or more get a new draft (written
    by ``leads_outreach``) and wait in the queue as the second step.
    """
    from . import db_leads, leads_outreach

    queued: list[dict] = []
    skipped = 0

    for lead in db_leads.list_leads(status="approved", limit=BATCH_LIMIT):
        lid = int(lead["id"])
        if not _draft_ready(lead):
            skipped += 1
            continue
        if _active_item(lid, STEP_OUTREACH) is not None:
            skipped += 1
            continue
        queued.append(_insert(lid, STEP_OUTREACH, _now()))

    if include_followups:
        language = _queue_language()
        for lead in db_leads.list_leads(status="sent", followup_days=db_leads.FOLLOWUP_DAYS,
                                       limit=BATCH_LIMIT):
            lid = int(lead["id"])
            if not _clean(lead.get("email")):
                skipped += 1
                continue
            if _active_item(lid, STEP_FOLLOWUP) is not None:
                skipped += 1
                continue
            try:
                draft = leads_outreach.build_draft(lead, language=language)
            except Exception:
                log.warning("the follow-up of the lead %s could not be written", lid,
                            exc_info=True)
                skipped += 1
                continue
            subject = _clean(draft.get("subject"))
            body = _clean(draft.get("body"))
            if not subject or not body:
                skipped += 1
                continue
            db_leads.update_lead(lid, draft_subject=subject, draft_body=body)
            queued.append(_insert(lid, STEP_FOLLOWUP, _now()))

    return {"queued_count": len(queued), "skipped_count": skipped, "items": queued}


def _summary() -> dict:
    """The numbers of the queue: what waits, what went out, what is left.

    The count of the day comes from the email connector: it is the count
    of every message that went out today (the manual ones included), and
    the cap is the one of the owner.
    """
    from . import email_connector

    with _conn() as conn:
        ensure_schema(conn)
        rows = conn.execute("SELECT status, COUNT(*) AS c FROM outreach_queue "
                             "GROUP BY status").fetchall()
    counts = {status: 0 for status in STATUSES}
    for row in rows:
        counts[str(row["status"])] = int(row["c"])
    try:
        config = email_connector.get_config()
        daily_limit = int(config.get("daily_limit") or email_connector.DEFAULT_DAILY_LIMIT)
        sent_today = int(email_connector.sent_today())
    except Exception:
        daily_limit = email_connector.DEFAULT_DAILY_LIMIT
        sent_today = 0
    return {
        "queued": counts.get(STATUS_QUEUED, 0),
        "sent": counts.get(STATUS_SENT, 0),
        "failed": counts.get(STATUS_FAILED, 0),
        "cancelled": counts.get(STATUS_CANCELLED, 0),
        "sent_today": sent_today,
        "daily_limit": daily_limit,
        "remaining_today": max(0, daily_limit - sent_today),
    }


def list_queue(*, status: str | None = None, limit: int = DEFAULT_LIMIT) -> dict:
    """The queue of the outreach, and the numbers of the day.

    Every row carries the lead it belongs to (the name, the company, the
    address and the subject of the draft), so the page does not have to
    ask for the leads one by one.
    """
    if status is not None and status not in STATUSES:
        raise OutreachQueueError(
            "bad_status", "status must be one of " + ", ".join(STATUSES), 400)
    try:
        count = int(limit)
    except (TypeError, ValueError):
        count = DEFAULT_LIMIT
    count = max(1, min(count, MAX_LIMIT))

    sql = (
        "SELECT q.*, l.name AS name, l.company AS company, l.email AS email, "
        "l.draft_subject AS draft_subject FROM outreach_queue q "
        "LEFT JOIN leads l ON l.id = q.lead_id"
    )
    params: list[Any] = []
    if status:
        sql += " WHERE q.status = ?"
        params.append(status)
    sql += " ORDER BY q.scheduled_at ASC, q.id ASC LIMIT ?"
    params.append(count)
    with _conn() as conn:
        ensure_schema(conn)
        rows = conn.execute(sql, params).fetchall()
    return {"items": [_row_to_item(row) for row in rows], "summary": _summary()}


def cancel_item(queue_id: int) -> dict:
    """Take an item of the queue out. Answers the item as it is now.

    An item that is not there is a 404, and an item that already went
    out is a 409: a message that left the machine cannot be un-sent.
    """
    try:
        qid = int(queue_id)
    except (TypeError, ValueError):
        raise OutreachQueueError("bad_id", "id must be an integer", 400) from None
    with _conn() as conn:
        ensure_schema(conn)
        row = conn.execute("SELECT * FROM outreach_queue WHERE id = ?", (qid,)).fetchone()
        if row is None:
            raise OutreachQueueError("not_found", "no such item in the queue", 404)
        state = str(row["status"])
        if state == STATUS_SENT:
            raise OutreachQueueError(
                "already_sent", "this message was already sent", 409)
        if state != STATUS_CANCELLED:
            conn.execute(
                "UPDATE outreach_queue SET status = ?, last_error = NULL, updated_at = ? "
                "WHERE id = ?",
                (STATUS_CANCELLED, _now(), qid),
            )
        row = conn.execute("SELECT * FROM outreach_queue WHERE id = ?", (qid,)).fetchone()
    return _row_to_item(row)


def _due_items(moment: int, budget: int) -> list[dict]:
    """The items that are due, in the order they have to go out."""
    with _conn() as conn:
        ensure_schema(conn)
        rows = conn.execute(
            "SELECT * FROM outreach_queue WHERE status = ? AND scheduled_at <= ? "
            "ORDER BY scheduled_at ASC, id ASC LIMIT ?",
            (STATUS_QUEUED, int(moment), int(budget)),
        ).fetchall()
    return [_row_to_item(row) for row in rows]


def _mark_sent(queue_id: int, moment: int) -> None:
    """The message went out: the item says so."""
    with _conn() as conn:
        conn.execute(
            "UPDATE outreach_queue SET status = ?, sent_at = ?, last_error = NULL, "
            "updated_at = ? WHERE id = ?",
            (STATUS_SENT, int(moment), _now(), int(queue_id)),
        )


def _mark_failed(queue_id: int, reason: str) -> None:
    """The message did not go out: the item says why, without a secret."""
    with _conn() as conn:
        conn.execute(
            "UPDATE outreach_queue SET status = ?, last_error = ?, updated_at = ? "
            "WHERE id = ?",
            (STATUS_FAILED, _redact(reason), _now(), int(queue_id)),
        )


def process_due(*, now: int | None = None, max_items: int = DEFAULT_MAX_ITEMS) -> dict:
    """Send what is due, within the cap of the day and the policy.

    Three answers, all of them normal:

    * ``{"processed": 0, "blocked_by_policy": True}`` — the policy of the
      machine does not allow sending emails, so nothing goes out;
    * ``{"processed": 0, "cap_reached": True}`` — the day has no room
      left, so the items wait;
    * ``{"processed": n, ...}`` — n items were sent (or failed, one by
      one: a mail server that refuses does not stop the others).

    Nothing here raises: a failure of the queue is a failed item, not a
    crash of the server.
    """
    from . import email_connector, safety_policy

    moment = _now() if now is None else int(now)
    try:
        budget = int(max_items)
    except (TypeError, ValueError):
        budget = DEFAULT_MAX_ITEMS
    budget = max(0, min(budget, MAX_MAX_ITEMS))

    result: dict[str, Any] = {
        "processed": 0,
        "sent": 0,
        "failed": 0,
        "blocked_by_policy": False,
        "cap_reached": False,
        "items": [],
    }

    try:
        allowed = bool(safety_policy.allows("send_email"))
    except Exception:
        allowed = False
    if not allowed:
        result["blocked_by_policy"] = True
        return result

    try:
        remaining = int(email_connector.remaining_today())
    except Exception:
        remaining = 0
    if remaining <= 0:
        result["cap_reached"] = True
        return result

    try:
        due = _due_items(moment, min(budget, remaining))
    except Exception:
        log.exception("the queue of the outreach could not be read")
        return result

    for item in due:
        outcome = {"id": item["id"], "lead_id": item["lead_id"], "step": item["step"]}
        try:
            email_connector.send_lead(item["lead_id"])
        except Exception as exc:
            reason = getattr(exc, "message", None) or str(exc)
            try:
                _mark_failed(item["id"], reason)
            except Exception:
                log.exception("the failed item %s could not be written", item["id"])
            outcome["status"] = STATUS_FAILED
            outcome["error"] = _redact(reason)
            result["failed"] += 1
        else:
            try:
                _mark_sent(item["id"], moment)
            except Exception:
                log.exception("the sent item %s could not be written", item["id"])
            outcome["status"] = STATUS_SENT
            result["sent"] += 1
        result["items"].append(outcome)

    result["processed"] = result["sent"] + result["failed"]
    return result
