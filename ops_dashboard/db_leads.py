"""The leads of the local Mini-CRM (task #76).

A lead is a prospect: who it is, where to find it, how well it fits the ICP
and where it is in the outreach workflow. The rows live in this machine and
nowhere else — nothing is sent to anybody until the owner approves it.

The workflow of a lead, from the moment it is captured to the moment it is
written off::

    new -> draft_ready -> approved -> sent -> replied
                                  \\-> dismissed

Every statement here is parameterized: the values travel as ``?`` parameters
and never as text inside the SQL, so nothing a person types can become part
of a query.

The helpers are the whole life cycle of a row: ``create_lead`` captures it,
``create_leads`` captures a whole list at once (the import of a CSV),
``list_leads`` shows it (filtered by state, searched by text and narrowed to
the ones that need a follow-up), ``get_lead`` reads one, ``update_lead`` moves
it along the workflow, ``delete_lead`` removes it, ``lead_counts`` gives the
numbers the page shows and ``existing_emails`` says which prospects are
already in the pipeline.

Two of them answer a question about the workflow instead of touching a row:
``next_status`` says the step that follows a state (the button of the next
stage of the card) and ``needs_followup`` says whether a lead waits for an
answer (the badge of the card and the chip of the summary).

Split out of ``db.py``. ``db.py`` re-exports the names, so a caller that
reaches for ``db.list_leads`` keeps working.
"""
from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterable, Mapping
from contextlib import AbstractContextManager

# The states a lead walks through: the five of the workflow and the way out.
STATUSES: tuple[str, ...] = ("new", "draft_ready", "approved", "sent", "replied", "dismissed")

# The question the quick filter of the page asks: the leads that were sent
# and have waited for an answer. It is not a state of the workflow — it is
# a filter over the state "sent", and the page asks the same question of
# the rows it has already loaded.
FOLLOWUP_FILTER = "needs_followup"

# How many days a sent lead waits before it needs a follow-up.
FOLLOWUP_DAYS = 3

# The step that follows a state of the workflow: the one a lead takes with a
# single click. "replied" and "dismissed" are the end of the road — the
# owner decided, and there is no step after them.
NEXT_STATUS: dict[str, str] = {
    "new": "draft_ready",
    "draft_ready": "approved",
    "approved": "sent",
    "sent": "replied",
}

# The columns a caller may write. Anything else is ignored, so a key that is
# not a column of the table never reaches the SQL.
FIELDS: tuple[str, ...] = (
    "name", "company", "email", "website", "icp_fit", "notes",
    "draft_subject", "draft_body", "status", "source",
)

# The columns the search looks at: the things that tell one prospect from
# another.
_SEARCH_COLUMNS = ("name", "company", "email", "website", "icp_fit", "notes")


def _conn() -> AbstractContextManager[sqlite3.Connection]:
    """The connection context manager of ``db.py``.

    Imported lazily, on purpose: ``db.py`` re-exports the helpers of this
    module, so a module-level import here would be circular — importing this
    module first would leave ``db.py`` importing names that do not exist yet.
    """
    from ops_dashboard import db as _dbmod

    return _dbmod.db()


def _now() -> int:
    return int(time.time())


def _like(term: str) -> str:
    """The pattern of a search: the term between two wildcards.

    The wildcards of the term itself are escaped, so a search for "50%"
    looks for a percent sign and not for everything.
    """
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _check_status(status: str) -> str:
    """The state of the workflow, or the error that says it is not one."""
    if status not in STATUSES:
        raise ValueError(f"status must be one of {', '.join(STATUSES)}")
    return status


def next_status(status: str) -> str | None:
    """The step that follows a state of the workflow, or None.

    It is the step the page offers with one click ("Approve draft", "Mark
    sent", "Mark replied"). A lead that was answered or written off has
    no step after it: None, so the page shows no button of the next
    stage.
    """
    return NEXT_STATUS.get(str(status or ""))


def needs_followup(lead: Mapping[str, object], days: int | None = None) -> bool:
    """Does this lead wait for an answer?

    A lead that was sent and has not been touched for ``days`` days
    (three by default) needs a follow-up. The line is the same one the
    quick filter of the page draws, so the badge of a card and the pill
    of the filter always agree.
    """
    if str(lead.get("status") or "") != "sent":
        return False
    wait = int(days if days is not None else FOLLOWUP_DAYS)
    raw_updated = lead.get("updated_at")
    updated = int(raw_updated) if isinstance(raw_updated, (int, float, str)) else 0
    if updated <= 0:
        return False
    return updated <= _now() - wait * 86400


def _text_value(value: object) -> str:
    """A field of a lead, as the text that goes in the column.

    A number is written as its text. A value that is not a scalar (an
    object, a list) is refused with a ValueError: SQLite cannot bind it,
    and a binding that fails is a crash of the server, not an answer.
    """
    if value is None:
        return ""
    if isinstance(value, (str, int, float)):
        return str(value)
    raise ValueError("a field of a lead must be text")


def list_leads(*, status: str | None = None, q: str | None = None, limit: int = 200,
               followup_days: int | None = None) -> list[dict]:
    """The leads of the CRM, newest first.

    ``status`` narrows the list to one state of the workflow; ``q`` searches
    the name, the company, the email, the site, the fit and the notes.
    ``followup_days`` asks the question of the quick filter: the leads that
    have not been touched for that many days (with ``status="sent"``, the
    ones that were sent and got no answer).
    """
    sql = "SELECT * FROM leads"
    clauses: list[str] = []
    params: list = []
    if status:
        clauses.append("status = ?")
        params.append(status)
    if followup_days is not None:
        clauses.append("updated_at <= ?")
        params.append(_now() - int(followup_days) * 86400)
    if q:
        pattern = _like(q.strip())
        clauses.append(
            "(" + " OR ".join(f"{col} LIKE ? ESCAPE '\\'" for col in _SEARCH_COLUMNS) + ")"
        )
        params.extend([pattern] * len(_SEARCH_COLUMNS))
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
    params.append(int(limit))
    with _conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def get_lead(lead_id: int) -> dict | None:
    """One lead, or None when there is no row with that id."""
    with _conn() as conn:
        row = conn.execute("SELECT * FROM leads WHERE id = ?", (int(lead_id),)).fetchone()
    return dict(row) if row else None


def create_lead(
    name: str,
    *,
    company: str = "",
    email: str = "",
    website: str = "",
    icp_fit: str = "",
    notes: str = "",
    draft_subject: str = "",
    draft_body: str = "",
    status: str = "new",
    source: str = "manual",
) -> int:
    """Capture a lead. Returns its new id.

    The name is the one thing a lead cannot do without, and the state has to
    be one of the workflow: both are refused with a ValueError, so the caller
    answers 400 instead of writing a row nobody can read. Every other field is
    text: a value that is not (a number is written as its text) is refused the
    same way, because SQLite cannot bind it.
    """
    name = _text_value(name).strip()
    if not name:
        raise ValueError("name is required")
    status = _check_status(_text_value(status))
    now = _now()
    with _conn() as conn:
        cur = conn.execute(
            "INSERT INTO leads (name, company, email, website, icp_fit, notes, draft_subject, "
            "draft_body, status, source, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (name, _text_value(company), _text_value(email), _text_value(website),
             _text_value(icp_fit), _text_value(notes), _text_value(draft_subject),
             _text_value(draft_body), status, _text_value(source), now, now),
        )
        return int(cur.lastrowid or 0)


def create_leads(rows: Iterable[Mapping[str, object]]) -> int:
    """Capture several leads at once, in one transaction.

    The same rules as ``create_lead`` (the name is required, the state has
    to be one of the workflow), but written in one go: a list of five
    hundred prospects does not open five hundred connections, and a row
    that cannot be written leaves the others unwritten too.

    Returns how many rows were written.
    """
    now = _now()
    prepared: list[tuple] = []
    for row in rows:
        name = _text_value(row.get("name")).strip()
        if not name:
            raise ValueError("name is required")
        status = _check_status(_text_value(row.get("status", "new")))
        prepared.append((
            name,
            _text_value(row.get("company")),
            _text_value(row.get("email")),
            _text_value(row.get("website")),
            _text_value(row.get("icp_fit")),
            _text_value(row.get("notes")),
            _text_value(row.get("draft_subject")),
            _text_value(row.get("draft_body")),
            status,
            _text_value(row.get("source", "manual")),
            now,
            now,
        ))
    if not prepared:
        return 0
    with _conn() as conn:
        conn.executemany(
            "INSERT INTO leads (name, company, email, website, icp_fit, notes, draft_subject, "
            "draft_body, status, source, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            prepared,
        )
    return len(prepared)


def existing_emails() -> set[str]:
    """The addresses of every lead there is, in lower case.

    The import of a list of prospects compares the rows of the file with
    this set: a prospect whose address is already in the pipeline is not
    written twice. The comparison is in lower case, so
    "Alex@Example.com" and "alex@example.com" are the same prospect.
    """
    with _conn() as conn:
        rows = conn.execute("SELECT email FROM leads").fetchall()
    out: set[str] = set()
    for row in rows:
        address = str(row["email"] or "").strip().lower()
        if address:
            out.add(address)
    return out


def update_lead(lead_id: int, **fields) -> bool:
    """Change a lead. Returns True if a row was updated.

    Only the known columns are written: an unknown key is ignored, so a
    caller cannot push a column that does not exist into the query. The state
    is checked before it is written — a state that is not part of the
    workflow is refused (ValueError) and the row is left as it was. Every
    value is text: a value that is not (a number is written as its text) is
    refused the same way, because SQLite cannot bind it.
    """
    if not fields:
        return False
    sets: list[str] = []
    params: list = []
    for key, value in fields.items():
        if key not in FIELDS:
            continue
        value = _text_value(value)
        if key == "status":
            value = _check_status(value)
        sets.append(f"{key} = ?")
        params.append(value)
    if not sets:
        return False
    sets.append("updated_at = ?")
    params.append(_now())
    params.append(int(lead_id))
    with _conn() as conn:
        cur = conn.execute(f"UPDATE leads SET {', '.join(sets)} WHERE id = ?", params)
        return cur.rowcount > 0


def delete_lead(lead_id: int) -> bool:
    """Remove a lead. Returns True if a row was removed."""
    with _conn() as conn:
        cur = conn.execute("DELETE FROM leads WHERE id = ?", (int(lead_id),))
        return cur.rowcount > 0


def lead_counts() -> dict:
    """How many leads there are, by state of the workflow, and in total."""
    counts: dict[str, int] = {status: 0 for status in STATUSES}
    with _conn() as conn:
        rows = conn.execute("SELECT status, COUNT(*) AS c FROM leads GROUP BY status").fetchall()
        total = int(conn.execute("SELECT COUNT(*) AS c FROM leads").fetchone()["c"])
    for row in rows:
        counts[str(row["status"])] = int(row["c"])
    counts["total"] = total
    return counts
