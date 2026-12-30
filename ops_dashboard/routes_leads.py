"""The local Mini-CRM (/leads): the prospects and their outreach.

Local only, like the rest of the local data: the list of the prospects is
the owner's own pipeline, it never has to be reachable from another machine,
and it says who the owner is looking for. A remote request gets 403
``{"ok": false, "error": "local_only"}``.

The API:

* ``GET /api/leads`` — the leads, with an optional ``?status=`` and ``?q=``,
  and the counts the page shows;
* ``GET /api/leads/export.csv`` — the same list as a file for the
  spreadsheet (with the same ``?status=`` and ``?q=``);
* ``POST /api/leads/import`` — import a list of prospects from a CSV (the
  text of the file in ``{"csv": "..."}``): the rows whose address is
  already in the pipeline are skipped;
* ``GET /api/leads/<id>`` — one lead (404 when there is none);
* ``POST /api/leads`` — capture a lead (the name is required);
* ``PATCH /api/leads/<id>`` — change a lead: the draft (its subject and its
  body) or its place in the workflow;
* ``POST /api/leads/<id>/status`` — move a lead to the next stage of the
  workflow (the button of the card): the state to go to in
  ``{"status": "approved"}``;
* ``POST /api/leads/<id>/draft-outreach`` — the draft of one message for
  that lead: the subject and the body, in the tone and the language of
  the body of the request (``{"tone": "concise", "language": "en"}``);
* ``GET /api/leads/outreach-queue`` — the queue of the outreach (the
  items that wait for their turn) and the numbers of the day;
* ``POST /api/leads/outreach-queue`` — put one lead in the queue
  (``{"lead_id": 1, "step": 1, "scheduled_at": 1730000000}``);
* ``POST /api/leads/outreach-queue/enqueue-approved`` — put every
  approved lead in the queue (``{"include_followups": false}``);
* ``POST /api/leads/outreach-queue/process`` — send what is due, within
  the daily cap and the safety policy (``{"max_items": 10}``);
* ``DELETE /api/leads/outreach-queue/<id>`` — take an item out;
* ``DELETE /api/leads/<id>`` — remove it.

The ``?status=`` of the list is a state of the workflow, and one question
about it: ``needs_followup`` asks for the leads that were sent and have
waited three days or more for an answer. The page asks the same question
of the rows it has already loaded, so the file and the screen agree.

The page (``/leads``) ships no inline code: the script is ``leads.js`` and
the styles are ``leads.css``, so it is served with the strict policy of the
other pages that do the same (script-src 'self', style-src 'self').
"""
from __future__ import annotations

import functools
import math
import os
from collections.abc import Callable

from . import csv_export, db_leads, leads_outreach, outreach_queue
from .db_leads import STATUSES as LEAD_STATUSES
from .outreach_queue import OutreachQueueError
from .routes_learning import (
    _MAX_ID,
    PAGE_CSP,
    _answer_every_method,
    _body,
    _err,
    _int_arg,
    _qs,
    _send_json,
)
from .routing import router

_WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")


def _local_only(fn: Callable) -> Callable:
    """The gate of the local pages: only this machine reads the pipeline."""

    @functools.wraps(fn)
    def wrapper(handler, **kwargs) -> None:
        if not handler._is_local():
            _err(handler, 403, "local_only", "the leads are only available on this Mac")
            return
        fn(handler, **kwargs)

    return wrapper


def _lead_id(handler, raw: str) -> int | None:
    """The id of a lead, or the answer that says it is not one.

    Returns None when the id is not a number: the answer has already been
    sent, so the caller only has to stop.

    A number is a number: only the digits (a negative id, an id with a
    sign, an id with a decimal point and an id in another script are not
    ids) — everything else is a 400 of the route.

    A number the database cannot hold is not a row that is missing: it is
    a number SQLite cannot even be asked about (the query of it
    overflows, and the answer was a 500 of the server). It is a 404 of
    the route: no lead has that id.
    """
    text = str(raw).strip()
    if not (text.isascii() and text.isdigit()):
        _err(handler, 400, "bad_id", "id must be an integer")
        return None
    lead_id = int(text)
    if lead_id > _MAX_ID:
        _err(handler, 404, "not_found", "no such lead")
        return None
    return lead_id


def _draft_lead_id(handler, raw: str) -> int | None:
    """The id of the lead of a draft, or the answer that says there is none.

    The draft of the outreach belongs to a lead that is there: an id that
    is not a number is not the id of a lead, and no lead has it, so the
    answer is a 404 — the same answer as the lead that is not in the
    pipeline. Nothing here is a 500 of the server.
    """
    text = str(raw).strip()
    if not (text.isascii() and text.isdigit()):
        _err(handler, 404, "not_found", "no such lead")
        return None
    lead_id = int(text)
    if lead_id > _MAX_ID:
        _err(handler, 404, "not_found", "no such lead")
        return None
    return lead_id


def _default_language() -> str:
    """The language of the app: the language of a draft that does not say
    which one it wants."""
    from . import i18n

    try:
        locale = i18n.current_locale()
    except Exception:
        locale = ""
    if locale in leads_outreach.LANGUAGES:
        return locale
    return leads_outreach.DEFAULT_LANGUAGE


def _field(key: str, value: object) -> str:
    """The value of a field of a lead, as the text that is written.

    A number is written as its text. A value that is not a scalar (an
    object, a list) is refused with a ValueError: a column of TEXT
    cannot hold it, and the refusal is a 400 of the API — never a 500 of
    the server, and never a value that is quietly dropped.

    A boolean is not text either: ``true`` is not a name, and it is not
    a company. It is refused the same way.
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        raise ValueError(f"{key} must be text")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"{key} must be a finite number")
    if isinstance(value, (str, int, float)):
        return str(value)
    raise ValueError(f"{key} must be text")


def _status(value: object, *, default: str | None = None) -> str | None:
    """The state of the workflow of a lead, or None when it is not one.

    ``default`` is the state of a lead that says nothing ("new" for a
    lead that is captured). A state that is not one of the steps is
    refused, whatever it is: a word that is not a step, a number, an
    object.
    """
    if value is None:
        return default
    if not isinstance(value, str):
        return None
    state = value.strip()
    if not state:
        return default
    return state if state in LEAD_STATUSES else None


def _lead_rows(handler, qs) -> list[dict] | None:
    """The rows of the list the page asks for.

    ``?status=`` narrows the list to one state of the workflow and ``?q=``
    searches the name, the company, the email, the site, the fit and the
    notes. The quick filter of the page asks a question instead of a state
    (``?status=needs_followup``): the leads that were sent and have waited
    three days or more for an answer.

    Returns None when the answer has already been sent (a filter that is
    not one of them): the caller only has to stop.
    """
    status = (qs.get("status") or [None])[0]
    q = (qs.get("q") or [None])[0]
    if status and status not in LEAD_STATUSES and status != db_leads.FOLLOWUP_FILTER:
        _err(handler, 400, "bad_status",
             f"status must be one of {', '.join(LEAD_STATUSES)} or {db_leads.FOLLOWUP_FILTER}")
        return None
    if status == db_leads.FOLLOWUP_FILTER:
        # The question of the quick filter: the sent ones nobody answered.
        return db_leads.list_leads(status="sent", q=(q or "").strip() or None,
                                   followup_days=db_leads.FOLLOWUP_DAYS)
    return db_leads.list_leads(status=status or None, q=(q or "").strip() or None)


def _with_stages(rows: list[dict]) -> list[dict]:
    """The rows of the list with the two things the table does not have.

    ``next_status`` is the step that follows the state of the lead: the
    button of the next stage of the card, and the page does not have to
    know the steps of the workflow by heart. ``needs_followup`` says
    whether the lead waits for an answer: the badge of the card.

    Both are computed here and not in the query, so the row of the
    database stays what it is.
    """
    for row in rows:
        status = row.get("status")
        row["next_status"] = db_leads.next_status(status if isinstance(status, str) else "")
        row["needs_followup"] = db_leads.needs_followup(row)
    return rows


# ── the API ────────────────────────────────────────────────────────────────

@router.get("/api/leads")
@_local_only
def leads_list(handler) -> None:
    """GET /api/leads — the leads of the pipeline, newest first.

    ``?status=`` narrows the list to one state of the workflow and ``?q=``
    searches the name, the company, the email, the site, the fit and the
    notes. The counts are of every lead there is: they are the summary of
    the page, the list below is what was asked for.
    """
    rows = _lead_rows(handler, _qs(handler))
    if rows is None:
        return
    _send_json(handler, 200, {"ok": True, "leads": _with_stages(rows),
                               "counts": db_leads.lead_counts(),
                               "followup_days": db_leads.FOLLOWUP_DAYS})


@router.get("/api/leads/export.csv")
@_local_only
def leads_export_csv(handler) -> None:
    """GET /api/leads/export.csv — the leads as a file for the spreadsheet.

    The same list the page shows, with the same ``?status=`` and ``?q=``:
    the file and the screen always agree. The answer is a CSV (UTF-8 with a
    BOM, so Excel reads the accents) that the browser downloads as
    ``leads.csv``.

    Every cell goes through ``csv_export.sanitize_csv_cell``: a lead whose
    name is a formula is written as the text it is, so opening the file
    cannot run anything.

    This route is declared *before* ``/api/leads/<lead_id>`` on purpose: the
    registry answers with the first route that matches, and ``export.csv``
    would fit the pattern of an id.
    """
    rows = _lead_rows(handler, _qs(handler))
    if rows is None:
        return
    handler._send(200, csv_export.leads_to_csv(rows), "text/csv; charset=utf-8",
                  {"Content-Disposition": 'attachment; filename="leads.csv"'})


@router.post("/api/leads/import")
@_local_only
def leads_import(handler) -> None:
    """POST /api/leads/import — import a list of prospects from a CSV.

    The body is ``{"csv": "name,company,email,...\\n..."}``: the text of
    the file, not the file itself. The header of the file is not the
    header of this app (it says whatever the tool that wrote it wanted to
    say), so ``csv_export.parse_leads_csv`` reads it: "Full Name",
    "Organization" and "URL" are understood, whatever their case.

    A row becomes a lead when it has a name. The rows whose address is
    already in the pipeline are skipped — a prospect is not written twice
    — and so are the rows without a name. The answer says how many leads
    were written and how many rows were skipped::

        {"ok": true, "imported": 12, "skipped": 3, "total": 15}

    The list is read up to 500 rows: a file that is not a list of
    prospects is not a reason to write a thousand leads.
    """
    data = _body(handler)
    if data is None:
        return
    text = data.get("csv")
    if not isinstance(text, str):
        _err(handler, 400, "bad_request", "csv must be the text of a csv file")
        return
    if not text.strip():
        _err(handler, 400, "bad_request", "csv is empty")
        return
    rows = csv_export.parse_leads_csv(text)
    if not rows:
        _err(handler, 400, "bad_request",
             "the csv has no leads in it: it needs a header with a column of names")
        return
    # The addresses that are already in the pipeline: a prospect is not
    # written twice. The set grows with every row that is written, so a
    # file that repeats an address writes it once.
    known = db_leads.existing_emails()
    fresh: list[dict] = []
    skipped = 0
    for row in rows:
        name = str(row.get("name") or "").strip()
        email = str(row.get("email") or "").strip()
        address = email.lower()
        if not name or (address and address in known):
            skipped += 1
            continue
        if address:
            known.add(address)
        fresh.append({
            "name": name,
            "company": str(row.get("company") or ""),
            "email": email,
            "website": str(row.get("website") or ""),
            "icp_fit": str(row.get("icp_fit") or ""),
            "notes": str(row.get("notes") or ""),
            "status": "new",
            "source": "csv_import",
        })
    try:
        imported = db_leads.create_leads(fresh)
    except ValueError as exc:
        # A row that cannot become a lead: a 400 that says why, never a
        # 500 of the server.
        _err(handler, 400, "bad_request", str(exc))
        return
    _send_json(handler, 200, {"ok": True, "imported": imported,
                               "skipped": skipped, "total": imported + skipped})


# ── the queue of the outreach (task #294) ───────────────────────────────────
#
# These routes are declared *before* ``/api/leads/<lead_id>`` on purpose:
# the registry answers with the first route that matches, and the path
# ``outreach-queue`` would fit the pattern of an id.


def _queue_id(handler, raw: str) -> int | None:
    """The id of an item of the queue, or the answer that says it is not one.

    A number is a number: only the digits (a negative id, an id with a
    sign and an id with a decimal point are not ids). An id the database
    cannot hold is a 404: no item has that id.
    """
    text = str(raw).strip()
    if not (text.isascii() and text.isdigit()):
        _err(handler, 400, "bad_id", "id must be an integer")
        return None
    qid = int(text)
    if qid > _MAX_ID:
        _err(handler, 404, "not_found", "no such item in the queue")
        return None
    return qid


def _int_field(data: dict, name: str) -> int | None:
    """A number of a body, or None when the body does not carry one.

    A boolean is not a number here (``true`` is not the id of a lead), and
    a text that is not a number is not one either.
    """
    value = data.get(name)
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


@router.get("/api/leads/outreach-queue")
@_local_only
def leads_outreach_queue(handler) -> None:
    """GET /api/leads/outreach-queue — the queue of the outreach.

    ``?status=`` narrows the list to one state of the queue (``queued``,
    ``sent``, ``failed``, ``cancelled``) and ``?limit=`` says how many
    items come back (50 by default).

    The answer carries the items (with the lead they belong to: the name,
    the company, the address and the subject of the draft) and the
    numbers of the day: what waits, what went out, how many messages
    went out today and how many the day still has room for.
    """
    qs = _qs(handler)
    status = (qs.get("status") or [None])[0]
    limit = _int_arg(qs, "limit", outreach_queue.DEFAULT_LIMIT)
    try:
        result = outreach_queue.list_queue(status=status, limit=limit)
    except OutreachQueueError as e:
        _err(handler, e.status, e.code, e.message)
        return
    _send_json(handler, 200, {"ok": True, **result})


@router.post("/api/leads/outreach-queue")
@_local_only
def leads_outreach_queue_add(handler) -> None:
    """POST /api/leads/outreach-queue — put one lead in the queue.

    The body is ``{"lead_id": 1, "step": 1, "scheduled_at": 1730000000}``:
    the lead, the step (1 = the first contact, 2 = the follow-up) and the
    moment the message is due (without it, it is due now).

    * 400 when the body does not carry a number where a number belongs;
    * 404 when there is no such lead;
    * 409 when the lead is already waiting in the queue for that step.

    Never a 500 of the server.
    """
    data = _body(handler)
    if data is None:
        return
    if "lead_id" not in data:
        _err(handler, 400, "lead_id_required", "lead_id is required")
        return
    lead_id = _int_field(data, "lead_id")
    if lead_id is None:
        _err(handler, 400, "bad_lead_id", "lead_id must be a number")
        return
    if abs(lead_id) > _MAX_ID:
        _err(handler, 404, "not_found", "no such lead")
        return
    step = outreach_queue.STEP_OUTREACH
    if "step" in data:
        wanted_step = _int_field(data, "step")
        if wanted_step is None:
            _err(handler, 400, "bad_step", "step must be 1 or 2")
            return
        step = wanted_step
    scheduled_at = None
    if "scheduled_at" in data:
        scheduled_at = _int_field(data, "scheduled_at")
        if scheduled_at is None:
            _err(handler, 400, "bad_scheduled_at", "scheduled_at must be a number")
            return
    try:
        item = outreach_queue.enqueue_lead(lead_id, step=step, scheduled_at=scheduled_at)
    except OutreachQueueError as e:
        _err(handler, e.status, e.code, e.message)
        return
    _send_json(handler, 201, {"ok": True, "item": item})


@router.post("/api/leads/outreach-queue/enqueue-approved")
@_local_only
def leads_outreach_queue_approved(handler) -> None:
    """POST /api/leads/outreach-queue/enqueue-approved — queue the approved leads.

    The body is optional and says whether the follow-ups come too:
    ``{"include_followups": true}``. Every lead that is approved, that
    has an address, a subject and a body, and that is not waiting in the
    queue already goes in. The leads that were sent and have waited three
    days or more get a new draft and wait as the second step.

    The answer says how many went in and how many did not.
    """
    data = _body(handler)
    if data is None:
        return
    include = False
    if "include_followups" in data:
        value = data.get("include_followups")
        if not isinstance(value, bool):
            _err(handler, 400, "bad_include_followups",
                 "include_followups must be true or false")
            return
        include = value
    try:
        result = outreach_queue.enqueue_approved(include_followups=include)
    except OutreachQueueError as e:
        _err(handler, e.status, e.code, e.message)
        return
    _send_json(handler, 200, {"ok": True, **result})


@router.post("/api/leads/outreach-queue/process")
@_local_only
def leads_outreach_queue_process(handler) -> None:
    """POST /api/leads/outreach-queue/process — send what is due.

    The body is optional and says how many messages at most:
    ``{"max_items": 10}``.

    The answer says what happened: how many went out, how many failed
    and why, whether the safety policy of the machine closed the door
    (``blocked_by_policy``) and whether the day had no room left
    (``cap_reached``). Nothing here is ever a 500 of the server.
    """
    data = _body(handler)
    if data is None:
        return
    max_items = outreach_queue.DEFAULT_MAX_ITEMS
    if "max_items" in data:
        wanted_items = _int_field(data, "max_items")
        if wanted_items is None:
            _err(handler, 400, "bad_max_items", "max_items must be a number")
            return
        max_items = wanted_items
    try:
        result = outreach_queue.process_due(max_items=max_items)
    except Exception:
        # The queue never raises, but a route never answers a 500 of the
        # server either: the person is told that nothing went out.
        _send_json(handler, 200, {
            "ok": False,
            "error": "could_not_process",
            "message": "the queue could not be worked on",
            "processed": 0,
            "sent": 0,
            "failed": 0,
            "blocked_by_policy": False,
            "cap_reached": False,
            "items": [],
        })
        return
    _send_json(handler, 200, {"ok": True, **result})


@router.delete("/api/leads/outreach-queue/<queue_id>")
@_local_only
def leads_outreach_queue_cancel(handler, queue_id: str) -> None:
    """DELETE /api/leads/outreach-queue/<id> — take an item out of the queue.

    * 400 when the id is not a number;
    * 404 when there is no such item;
    * 409 when the message was already sent: it cannot be un-sent.

    The item that is cancelled stays in the queue as ``cancelled``: the
    owner can see what happened to it.
    """
    qid = _queue_id(handler, queue_id)
    if qid is None:
        return
    try:
        item = outreach_queue.cancel_item(qid)
    except OutreachQueueError as e:
        _err(handler, e.status, e.code, e.message)
        return
    _send_json(handler, 200, {"ok": True, "item": item})


@router.get("/api/leads/<lead_id>")
@_local_only
def leads_get(handler, lead_id: str) -> None:
    """GET /api/leads/<id> — one lead, or a 404 that says there is none.

    The route is declared on purpose: without it the request falls through
    to the legacy chain of the server, which answers "not found" as plain
    text — the right status, but not the JSON every other answer of this
    API speaks.
    """
    lid = _lead_id(handler, lead_id)
    if lid is None:
        return
    lead = db_leads.get_lead(lid)
    if not lead:
        _err(handler, 404, "not_found", "no such lead")
        return
    _send_json(handler, 200, {"ok": True, "lead": lead})


@router.post("/api/leads")
@_local_only
def leads_create(handler) -> None:
    """POST /api/leads — capture a lead. Answers 201 with the new row.

    The name is required (400 without it) and the state has to be one of the
    workflow (400 with a state that is not). Every other field is text: a
    value that is not (a number is written as its text) is refused with the
    same 400, because a column of TEXT cannot hold an object.
    """
    data = _body(handler)
    if data is None:
        return
    try:
        name = _field("name", data.get("name")).strip()
        if not name:
            _err(handler, 400, "name_required", "name is required")
            return
        status = _status(data.get("status"), default="new")
        if status is None:
            _err(handler, 400, "bad_status", f"status must be one of {', '.join(LEAD_STATUSES)}")
            return
        lead_id = db_leads.create_lead(
            name,
            company=_field("company", data.get("company")),
            email=_field("email", data.get("email")),
            website=_field("website", data.get("website")),
            icp_fit=_field("icp_fit", data.get("icp_fit")),
            notes=_field("notes", data.get("notes")),
            draft_subject=_field("draft_subject", data.get("draft_subject")),
            draft_body=_field("draft_body", data.get("draft_body")),
            status=status,
            source=_field("source", data.get("source")).strip() or "manual",
        )
    except ValueError as exc:
        _err(handler, 400, "bad_request", str(exc))
        return
    _send_json(handler, 201, {"ok": True, "lead": db_leads.get_lead(lead_id)})


@router.patch("/api/leads/<lead_id>")
@_local_only
def leads_update(handler, lead_id: str) -> None:
    """PATCH /api/leads/<id> — change a lead, or move it along the workflow.

    Only the known fields are written; a state that is not part of the
    workflow is refused with a 400, and a lead that does not exist is a 404.
    Every value is text: a value that is not (a number is written as its
    text) is refused with the same 400, because a column of TEXT cannot
    hold an object.
    """
    lid = _lead_id(handler, lead_id)
    if lid is None:
        return
    # The body is read before the row is looked for: a body nobody could
    # send is a 400 of the route, whatever the row is.
    data = _body(handler)
    if data is None:
        return
    if not db_leads.get_lead(lid):
        _err(handler, 404, "not_found", "no such lead")
        return
    fields: dict[str, str] = {}
    for key, value in data.items():
        if key not in db_leads.FIELDS:
            continue
        if key == "status":
            state = _status(value)
            if state is None:
                _err(handler, 400, "bad_status",
                     f"status must be one of {', '.join(LEAD_STATUSES)}")
                return
            fields["status"] = state
            continue
        try:
            text = _field(key, value)
        except ValueError as exc:
            _err(handler, 400, "bad_request", str(exc))
            return
        if key == "name":
            # A lead always has a name: it is the one thing it cannot do
            # without, and the capture refuses it too.
            text = text.strip()
            if not text:
                _err(handler, 400, "name_required", "name is required")
                return
        fields[key] = text
    if not fields:
        _err(handler, 400, "bad_request", "nothing to update")
        return
    try:
        ok = db_leads.update_lead(lid, **fields)
    except ValueError as exc:
        _err(handler, 400, "bad_request", str(exc))
        return
    if not ok:
        _err(handler, 404, "not_found", "no such lead")
        return
    _send_json(handler, 200, {"ok": True, "lead": db_leads.get_lead(lid)})


@router.post("/api/leads/<lead_id>/status")
@_local_only
def leads_status(handler, lead_id: str) -> None:
    """POST /api/leads/<id>/status — move a lead along the workflow.

    The body is ``{"status": "approved"}``: the state the lead goes to.
    It is what the button of the card does — "Approve draft", "Mark
    sent", "Mark replied" — so the answer of a refusal has to say what
    was wrong: a state that is not part of the workflow is a 400, and a
    lead that is not there is a 404. Never a 500 of the server.

    The row is written by the same helper the PATCH uses, and the value
    travels as a parameter of the query: nothing a person types becomes
    part of the SQL.

    The answer is the lead as it is now, with the step that follows it:
    the page paints the card again with the button of the next stage.
    """
    lid = _lead_id(handler, lead_id)
    if lid is None:
        return
    # The body is read before the row is looked for: a body nobody could
    # send is a 400 of the route, whatever the row is.
    data = _body(handler)
    if data is None:
        return
    if not db_leads.get_lead(lid):
        _err(handler, 404, "not_found", "no such lead")
        return
    state = _status(data.get("status"))
    if state is None:
        _err(handler, 400, "bad_status",
             f"status must be one of {', '.join(LEAD_STATUSES)}")
        return
    try:
        ok = db_leads.update_lead(lid, status=state)
    except ValueError as exc:
        _err(handler, 400, "bad_status", str(exc))
        return
    if not ok:
        _err(handler, 404, "not_found", "no such lead")
        return
    lead = db_leads.get_lead(lid)
    if not lead:
        _err(handler, 404, "not_found", "no such lead")
        return
    _send_json(handler, 200, {"ok": True, "lead": _with_stages([lead])[0]})


@router.post("/api/leads/<lead_id>/draft-outreach")
@_local_only
def leads_draft_outreach(handler, lead_id: str) -> None:
    """POST /api/leads/<id>/draft-outreach — the draft of one message.

    The body is optional and says how the draft has to sound:
    ``{"tone": "concise", "language": "en"}``. The tone is one of the
    three voices of the app and the language one of the two it speaks:
    a value that is not one of them is a 400 of the route, and the body
    that is not a JSON object is a 400 as well.

    A lead that is not there is a 404, and so is an id that is not a
    number: no lead has that id.

    The answer is the subject and the body of the draft, the tone and
    the language it was written in, and where it comes from: the brain
    when a key is configured, the templates of the app when there is
    none. Nothing here is a 500 of the server.
    """
    lid = _draft_lead_id(handler, lead_id)
    if lid is None:
        return
    data = _body(handler)
    if data is None:
        return
    lead = db_leads.get_lead(lid)
    if not lead:
        _err(handler, 404, "not_found", "no such lead")
        return
    tone = leads_outreach.DEFAULT_TONE
    if "tone" in data:
        chosen = leads_outreach.normalize_tone(data.get("tone"))
        if chosen is None:
            _err(handler, 400, "bad_tone",
                 "tone must be one of " + ", ".join(leads_outreach.TONES))
            return
        tone = chosen
    language = _default_language()
    if "language" in data:
        chosen = leads_outreach.normalize_language(data.get("language"))
        if chosen is None:
            _err(handler, 400, "bad_language",
                 "language must be one of " + ", ".join(leads_outreach.LANGUAGES))
            return
        language = chosen
    draft = leads_outreach.build_draft(lead, tone=tone, language=language)
    _send_json(handler, 200, {
        "ok": True,
        "lead_id": lid,
        "subject": draft["subject"],
        "body": draft["body"],
        "tone": tone,
        "language": language,
        "source": draft["source"],
    })


@router.delete("/api/leads/<lead_id>")
@_local_only
def leads_delete(handler, lead_id: str) -> None:
    """DELETE /api/leads/<id> — remove a lead. 404 when there is none."""
    lid = _lead_id(handler, lead_id)
    if lid is None:
        return
    if not db_leads.delete_lead(lid):
        _err(handler, 404, "not_found", "no such lead")
        return
    _send_json(handler, 200, {"ok": True})


# ── the page (/leads) ──────────────────────────────────────────────────────
# The page ships no inline code: the script is leads.js and the styles are
# leads.css. So it is served with the strict policy of the other pages that
# do the same (script-src 'self', style-src 'self'): no inline script, no
# inline style, no event handler. The data comes from the API above.


def _serve_web(name: str, ctype: str, headers: dict | None = None) -> Callable:
    def serve(handler) -> None:
        try:
            with open(os.path.join(_WEB_DIR, name), "rb") as fh:
                body = fh.read()
        except OSError:
            handler._send(404, b"not found", "text/plain")
            return
        handler._send(200, body, ctype, headers or None)

    serve.__name__ = "serve_" + name.replace(".", "_").replace("-", "_")
    return serve


router.add("GET", "/leads", _serve_web("leads.html", "text/html; charset=utf-8",
                                       {"Content-Security-Policy": PAGE_CSP}))
router.add("GET", "/leads.css", _serve_web("leads.css", "text/css; charset=utf-8"))
router.add("GET", "/leads.js", _serve_web("leads.js", "text/javascript; charset=utf-8"))


# The paths of the API answer JSON on every method (see
# ``_answer_every_method``): the method a path does not have is a 404 of
# the route, not the plain text of the legacy chain.
for _path in (
    "/api/leads",
    "/api/leads/export.csv",
    "/api/leads/import",
    "/api/leads/outreach-queue",
    "/api/leads/outreach-queue/enqueue-approved",
    "/api/leads/outreach-queue/process",
    "/api/leads/outreach-queue/<queue_id>",
    "/api/leads/<lead_id>",
    "/api/leads/<lead_id>/status",
    "/api/leads/<lead_id>/draft-outreach",
):
    _answer_every_method(_path)
