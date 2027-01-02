"""The Business Workflows catalog (/workflows): the page and its API.

* ``GET /workflows`` — the page: the catalog of the ready-made agents;
* ``GET /api/workflows`` — the catalog, with an optional ``?category=`` and
  ``?q=``, and the counts of every family;
* ``POST /api/workflows/<id>/render`` — the prompt of a workflow with its
  fields filled in;
* ``POST /api/workflows/check-url`` — the health and the QA of a public
  URL, for the two workflows that talk about a website;
* ``POST /api/workflows/invoices-csv`` — the rows of the invoices as a
  file for the spreadsheet, for the workflow of accounting;
* ``GET /api/briefing/daily`` — the numbers of the day (the sessions, the
  leads and the lessons), for the strip the page shows at the top.

The API is local only, like the rest of the app: a prompt carries the words
of the person who wrote it, and those do not have to be reachable from
another machine. A remote request gets 403 ``{"ok": false, "error":
"local_only"}``.

The page ships no inline code: the script is ``workflows.js`` and the
styles are ``workflows.css``, so it is served with the strict policy of the
other pages that do the same (script-src 'self', style-src 'self').
"""
from __future__ import annotations

import functools
import os
from collections.abc import Callable

from . import briefing, csv_export, url_qa, workflows_catalog
from .i18n import current_locale
from .routes_learning import PAGE_CSP, _answer_every_method, _body, _err, _qs, _send_json
from .routing import router
from .workflows_catalog import MissingInputs, UnknownWorkflow

_WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")


def _local_only(fn: Callable) -> Callable:
    """The gate of the local pages: only this machine writes the prompts."""

    @functools.wraps(fn)
    def wrapper(handler, **kwargs) -> None:
        if not handler._is_local():
            _err(handler, 403, "local_only", "the workflows are only available on this Mac")
            return
        fn(handler, **kwargs)

    return wrapper


def _text(value: object) -> str:
    """A field of the form as text: never None, never a dict."""
    if value is None:
        return ""
    if isinstance(value, (str, int, float)):
        return str(value)
    return ""


def _field(name: str, value: object) -> str:
    """The value of a field of the form, as the text that goes in the prompt.

    A number is written as its text. A value that is not a scalar (an
    object, a list) is refused with a ``ValueError``: a field of a form is
    text, and a value that is quietly dropped is a value the person never
    wrote — the prompt would say "(not specified)" about a field that was
    filled in. The route answers that with a 400 of its own, never with a
    500 of the server.

    A boolean is not text either: ``true`` is not an ideal customer
    profile. It is refused the same way.
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        raise ValueError(f"{name} must be text")
    if isinstance(value, (str, int, float)):
        return str(value)
    raise ValueError(f"{name} must be text")


def _qs_value(qs: dict, name: str) -> str:
    """One value of the query string, or an empty string."""
    values = qs.get(name) or [""]
    return str(values[0] or "")


def _values(data: dict) -> dict:
    """The fields of the form, wherever the caller put them.

    The fields can come as ``{"values": {...}}`` or straight in the body;
    both are read the same way, so a caller does not have to know the shape
    the page uses.

    A field whose value is not text is refused (see :func:`_field`): the
    refusal is a 400 of the route, never a value that is dropped without
    saying anything.
    """
    raw = data.get("values")
    if not isinstance(raw, dict):
        raw = data
    out: dict[str, str] = {}
    for key, value in raw.items():
        if key in ("values", "workflow_id", "id"):
            continue
        out[str(key)] = _field(str(key), value)
    return out


# ── the API ────────────────────────────────────────────────────────────────

@router.get("/api/workflows")
@_local_only
def workflows_list(handler) -> None:
    """GET /api/workflows — the catalog, and the counts of every family.

    ``?category=`` narrows the list to one family and ``?q=`` searches the
    name, the description and the id of the workflows. The counts are of
    every workflow there is: they are the summary of the page, the list
    below is what was asked for.
    """
    qs = _qs(handler)
    category = (_qs_value(qs, "category") or "").strip().lower()
    q = (_qs_value(qs, "q") or "").strip()
    if category and category not in workflows_catalog.CATEGORIES:
        _err(handler, 400, "bad_category",
             "category must be one of " + ", ".join(workflows_catalog.CATEGORIES))
        return
    locale = current_locale()
    rows = workflows_catalog.list_workflows(category=category or None, q=q or None)
    _send_json(handler, 200, {
        "ok": True,
        "workflows": [w.to_dict(locale) for w in rows],
        "counts": workflows_catalog.workflow_counts(),
    })


@router.get("/api/briefing/daily")
@_local_only
def workflows_daily_briefing(handler) -> None:
    """GET /api/briefing/daily — the numbers of the day, at once.

    The morning brief of the business (the workflow ``morning_briefing``
    of the catalog), without a model: the counts of the sessions, of the
    pipeline of the leads and of the lessons, read from the local
    database. It is instant and it costs nothing, so the page can ask for
    it every time it is opened.

    The answer is always the same shape, even with an empty database: the
    numbers are zeros and ``generated_at`` says when they were read. A
    table that is missing is a zero, never a 500.
    """
    _send_json(handler, 200, {"ok": True, **briefing.build_daily_briefing()})


@router.get("/api/nudges")
@_local_only
def nudges_recent(handler) -> None:
    """GET /api/nudges — what the assistant told the owner on its own.

    The last things the heartbeat found worth telling (plan step 7, 12.1),
    newest first: an anomaly of a business, a goal behind that nobody works
    on, a write waiting for the owner, a CEO gone quiet, an event about to
    start. Each one was told once.
    """
    from . import nudges
    _send_json(handler, 200, {"ok": True, "items": nudges.recent()})


@router.post("/api/workflows/<workflow_id>/render")
@_local_only
def workflows_render(handler, workflow_id: str) -> None:
    """POST /api/workflows/<id>/render — the prompt of a workflow.

    The fields that are required have to be there: without them the prompt
    would be about nothing, so the answer is a 400 that names them. A
    workflow that does not exist is a 404.

    The body is read before the workflow is looked for: a body nobody
    could send is a 400 of the route, whatever the workflow is. A field
    whose value is not text is a 400 as well (``bad_field``): the prompt
    is never written about a value that was quietly dropped.
    """
    data = _body(handler)
    if data is None:
        return
    try:
        values = _values(data)
    except ValueError as exc:
        _err(handler, 400, "bad_field", str(exc))
        return
    try:
        prompt = workflows_catalog.render_workflow_prompt(workflow_id, values)
    except MissingInputs as exc:
        _send_json(handler, 400, {
            "ok": False,
            "error": exc.code,
            "message": exc.message,
            "fields": exc.fields,
        })
        return
    except UnknownWorkflow as exc:
        _err(handler, 404, exc.code, exc.message)
        return
    workflow = workflows_catalog.get_workflow(workflow_id)
    _send_json(handler, 200, {
        "ok": True,
        "workflow_id": workflow.id if workflow else workflow_id,
        "prompt": prompt,
        "title": workflow.title(current_locale()) if workflow else workflow_id,
    })


@router.post("/api/workflows/check-url")
@_local_only
def workflows_check_url(handler) -> None:
    """POST /api/workflows/check-url — the health and the QA of a public URL.

    The body is ``{"url": "https://..."}``. The answer is the report of the
    check: the status, the latency, the title, the description, the numbers
    of the page and the warnings. It is what the two workflows that talk
    about a website need, so the prompt is written about a real page.

    * 400 when the URL is missing, malformed, points inside (the loopback,
      a private range, the metadata of the clouds) or names a host that
      does not exist — the check is never started;
    * 200 with the report when the page answered, even with an error: a
      404 is a page too, and the report says so;
    * 200 with ``ok: false`` and the reason when the site did not answer
      at all: a site that is down is an answer, not a broken endpoint.
    """
    data = _body(handler)
    if data is None:
        return
    url = data.get("url")
    if not isinstance(url, str) or not url.strip():
        _err(handler, 400, "missing_url", "url is required")
        return
    report = url_qa.analyze(url)
    error = str(report.get("error") or "")
    if not report.get("ok") and error in url_qa.REFUSAL_CODES:
        _err(handler, 400, error, str(report.get("message") or "the url cannot be checked"))
        return
    _send_json(handler, 200, report)


@router.post("/api/workflows/invoices-csv")
@_local_only
def workflows_invoices_csv(handler) -> None:
    """POST /api/workflows/invoices-csv — the invoices as a CSV file.

    The body is ``{"invoices": [{"date": ..., "vendor": ..., ...}, ...]}``:
    the rows the workflow of the invoices produced, ready for the
    spreadsheet of the accountant. The answer is a CSV (UTF-8 with a BOM) that
    the browser downloads as ``invoices.csv``.

    * 400 when the list is missing or is not a list, and when a row of it is
      not an object: the file has to have one line per invoice, and a row
      that is not an object cannot be one;
    * 200 with the file otherwise — an invoice with a field that is missing
      is an empty cell, never an error.

    Every cell goes through ``csv_export.sanitize_csv_cell``: a vendor whose
    name is a formula is written as the text it is, so opening the file
    cannot run anything.
    """
    data = _body(handler)
    if data is None:
        return
    invoices = data.get("invoices")
    if not isinstance(invoices, list):
        _err(handler, 400, "bad_invoices", "invoices must be a list")
        return
    for invoice in invoices:
        if not isinstance(invoice, dict):
            _err(handler, 400, "bad_invoices", "every invoice must be an object")
            return
    handler._send(200, csv_export.invoices_to_csv(invoices), "text/csv; charset=utf-8",
                  {"Content-Disposition": 'attachment; filename="invoices.csv"'})


# ── the page (/workflows) ──────────────────────────────────────────────────
# The page ships no inline code: the script is workflows.js and the styles
# are workflows.css. So it is served with the strict policy of the other
# pages that do the same (script-src 'self', style-src 'self'): no inline
# script, no inline style, no event handler. The data comes from the API
# above.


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


router.add("GET", "/workflows", _serve_web("workflows.html", "text/html; charset=utf-8",
                                          {"Content-Security-Policy": PAGE_CSP}))
router.add("GET", "/workflows.css", _serve_web("workflows.css", "text/css; charset=utf-8"))
router.add("GET", "/workflows.js", _serve_web("workflows.js", "text/javascript; charset=utf-8"))


# The paths of the group answer JSON on every method (see
# ``_answer_every_method``): the method a path does not have is a 404 of
# the route, not the plain text of the legacy chain.
for _path in (
    "/api/workflows",
    "/api/workflows/check-url",
    "/api/workflows/invoices-csv",
    "/api/workflows/<workflow_id>/render",
    "/api/briefing/daily",
    "/api/nudges",
):
    _answer_every_method(_path, _local_only)
