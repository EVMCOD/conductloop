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
* ``GET /api/leads/<id>`` — one lead (404 when there is none);
* ``POST /api/leads`` — capture a lead (the name is required);
* ``PATCH /api/leads/<id>`` — change a lead: the draft (its subject and its
  body) or its place in the workflow;
* ``DELETE /api/leads/<id>`` — remove it.

The ``?status=`` of the list is a state of the workflow, and one question
about it: ``needs_followup`` asks for the leads that were sent and have
waited more than three days for an answer. The page asks the same question
of the rows it has already loaded, so the file and the screen agree.

The page (``/leads``) ships no inline code: the script is ``leads.js`` and
the styles are ``leads.css``, so it is served with the strict policy of the
other pages that do the same (script-src 'self', style-src 'self').
"""
from __future__ import annotations

import functools
import os
from collections.abc import Callable

from . import csv_export, db_leads
from .db_leads import STATUSES as LEAD_STATUSES
from .routes_learning import PAGE_CSP, _body, _err, _qs, _send_json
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
    """
    try:
        return int(raw)
    except (TypeError, ValueError):
        _err(handler, 400, "bad_id", "id must be an integer")
        return None


def _text(value: object) -> str:
    """A field of a lead as text: never None, never a dict."""
    if value is None:
        return ""
    if isinstance(value, (str, int, float)):
        return str(value)
    return ""


def _lead_rows(handler, qs) -> list[dict] | None:
    """The rows of the list the page asks for.

    ``?status=`` narrows the list to one state of the workflow and ``?q=``
    searches the name, the company, the email, the site, the fit and the
    notes. The quick filter of the page asks a question instead of a state
    (``?status=needs_followup``): the leads that were sent and have waited
    more than three days for an answer.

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
    _send_json(handler, 200, {"ok": True, "leads": rows,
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
    workflow (400 with a state that is not).
    """
    data = _body(handler)
    if data is None:
        return
    name = _text(data.get("name")).strip()
    if not name:
        _err(handler, 400, "name_required", "name is required")
        return
    status = _text(data.get("status")).strip() or "new"
    if status not in LEAD_STATUSES:
        _err(handler, 400, "bad_status", f"status must be one of {', '.join(LEAD_STATUSES)}")
        return
    try:
        lead_id = db_leads.create_lead(
            name,
            company=_text(data.get("company")),
            email=_text(data.get("email")),
            website=_text(data.get("website")),
            icp_fit=_text(data.get("icp_fit")),
            notes=_text(data.get("notes")),
            draft_subject=_text(data.get("draft_subject")),
            draft_body=_text(data.get("draft_body")),
            status=status,
            source=_text(data.get("source")).strip() or "manual",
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
    """
    lid = _lead_id(handler, lead_id)
    if lid is None:
        return
    if not db_leads.get_lead(lid):
        _err(handler, 404, "not_found", "no such lead")
        return
    data = _body(handler)
    if data is None:
        return
    fields = {key: value for key, value in data.items() if key in db_leads.FIELDS}
    if "status" in fields:
        status = _text(fields["status"]).strip()
        if status not in LEAD_STATUSES:
            _err(handler, 400, "bad_status", f"status must be one of {', '.join(LEAD_STATUSES)}")
            return
        fields["status"] = status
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
