"""The Business Workflows catalog (/workflows): the page and its API.

* ``GET /workflows`` — the page: the catalog of the ready-made agents;
* ``GET /api/workflows`` — the catalog, with an optional ``?category=`` and
  ``?q=``, and the counts of every family;
* ``POST /api/workflows/<id>/render`` — the prompt of a workflow with its
  fields filled in.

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

from . import workflows_catalog
from .i18n import current_locale
from .routes_learning import PAGE_CSP, _body, _err, _qs, _send_json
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


def _qs_value(qs: dict, name: str) -> str:
    """One value of the query string, or an empty string."""
    values = qs.get(name) or [""]
    return str(values[0] or "")


def _values(data: dict) -> dict:
    """The fields of the form, wherever the caller put them.

    The fields can come as ``{"values": {...}}`` or straight in the body;
    both are read the same way, so a caller does not have to know the shape
    the page uses.
    """
    raw = data.get("values")
    if not isinstance(raw, dict):
        raw = data
    out: dict[str, str] = {}
    for key, value in raw.items():
        if key in ("values", "workflow_id", "id"):
            continue
        out[str(key)] = _text(value)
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


@router.post("/api/workflows/<workflow_id>/render")
@_local_only
def workflows_render(handler, workflow_id: str) -> None:
    """POST /api/workflows/<id>/render — the prompt of a workflow.

    The fields that are required have to be there: without them the prompt
    would be about nothing, so the answer is a 400 that names them. A
    workflow that does not exist is a 404.
    """
    data = _body(handler)
    if data is None:
        return
    try:
        prompt = workflows_catalog.render_workflow_prompt(workflow_id, _values(data))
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
