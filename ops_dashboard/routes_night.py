"""The report of the night: the API and the page (task #177).

The loop works while the person sleeps, and nothing said so. This group is
the door of the report:

* ``GET /api/night-report?date=YYYY-MM-DD`` — the report of the night, as
  the numbers of the loop and as the document the person reads. The phone
  reads the same answer (the phone is a paired device of the person, and
  this is the same gate every other read of the app has);
* ``GET /night`` — the page he opens in the morning;
* ``GET /night.css`` — the styles of that page.

**The report is of the loop, not of the product.** It says what the loop did
while the person was asleep: the sessions that ran, the tasks that closed
(and the ones a hand had to carry), the rules that were retired, the jobs
that ran and what the night cost. It never shows the numbers of another
night, and it says which night it is about.

**A report that cannot be written says so.** The report is built out of
what the loop already wrote down; when a part of it cannot be read, the
answer says so (``ok: false`` with the reason) and the rest of the night
still counts. It is never a 500 of the server: the page asks this answer on
every visit, and a traceback in it is a broken page.

The gate of the group is the gate of every read of the app: from this
machine everything is allowed, from anywhere else a paired device (or a
session of the person) is needed, and a request from another site is
refused.
"""
from __future__ import annotations

import datetime as dt
import functools
import json
import logging
import os
from collections.abc import Callable
from typing import Any

from . import night
from .routing import router

log = logging.getLogger(__name__)

_WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")

# The page of the report is a document of the app: it asks for nothing but
# its own files, and it does not inline anything.
PAGE_CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; "
            "frame-ancestors 'none'")


def _guarded(fn: Callable) -> Callable:
    """A failure nobody expected is not a 500 of the server.

    The reason stays in the log of the server (with its traceback) and the
    client gets a clean answer.
    """
    @functools.wraps(fn)
    def wrapper(handler: Any, *args: Any, **kwargs: Any) -> Any:
        try:
            return fn(handler, *args, **kwargs)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            raise              # the client went away: there is nobody to answer
        except Exception as e:
            log.warning("the route of the night %s failed: %s: %s",
                        getattr(handler, "path", "?"), type(e).__name__, e, exc_info=True)
            handler._send(503, json.dumps({"ok": False, "error": "unavailable"}).encode(),
                          "application/json")
    return wrapper


def _qs(handler) -> dict:
    from urllib.parse import parse_qs, urlparse

    return parse_qs(urlparse(handler.path).query)


def _send_json(handler, status: int, obj: dict) -> None:
    handler._send(status, json.dumps(obj, ensure_ascii=False, default=str).encode(),
                  "application/json; charset=utf-8")


def _serve_web(name: str, ctype: str, headers: dict | None = None) -> Callable:
    """A file of the web folder, served by a route of the group.

    The file is read on every request (the page is small) and a file that
    is not there is a clean 404 instead of a broken answer.
    """
    def serve(handler) -> None:
        path = os.path.join(_WEB_DIR, name)
        if not os.path.exists(path):
            handler._send(404, b"not found", "text/plain")
            return
        try:
            with open(path, "rb") as fh:
                body = fh.read()
        except OSError:
            log.warning("the file %s of the night page could not be read", name,
                        exc_info=True)
            handler._send(404, b"not found", "text/plain")
            return
        handler._send(200, body, ctype, headers or None)
    serve.__name__ = f"serve_{name.replace('.', '_').replace('-', '_')}"
    return serve


router.add("GET", "/night", _serve_web("night.html", "text/html; charset=utf-8",
                                        {"Content-Security-Policy": PAGE_CSP}))
router.add("GET", "/night.css", _serve_web("night.css", "text/css; charset=utf-8"))


@router.get("/api/night-report")
@_guarded
def night_report(handler) -> None:
    """GET /api/night-report?date=YYYY-MM-DD — the report of the night.

    Without a date it is the report of the last night that is over (the day
    before the day of the person). The answer carries the numbers of the
    loop and the document that says them, so the page and the phone show
    the same thing.
    """
    raw = (_qs(handler).get("date") or [None])[0]
    target: dt.date | None = None
    if raw:
        try:
            target = dt.date.fromisoformat(str(raw))
        except ValueError:
            _send_json(handler, 400, {"ok": False, "error": "bad_date",
                                       "message": "date must be YYYY-MM-DD"})
            return
    report = night.build_report(target)
    markdown = night.render_markdown(report)
    _send_json(handler, 200, {"ok": bool(report.get("ok")), "report": report,
                              "markdown": markdown,
                              "date": report.get("date")})
