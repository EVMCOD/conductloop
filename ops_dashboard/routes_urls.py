"""The health of the URLs the app watches, out of server.py (task #20).

One group and one question: *how are the URLs doing?* The live snapshot, the
change of every URL since its previous check, the changes of the last days and
the stream that pushes them while they happen.

The group moved here with the same answers, the same status codes and the
same security: these are GETs, so they go through the same gate as before
(the machine itself needs nothing; anywhere else needs a session). Nothing
here writes: the watch cron fills the tables and this only reads them.
"""
from __future__ import annotations

import json
import time
from urllib.parse import parse_qs, urlparse

from .routing import router


def _json(obj) -> str:
    # The same serialization server.py used for these answers (indent 2,
    # ensure_ascii=False): the dashboard reads them exactly as before.
    return json.dumps(obj, ensure_ascii=False, default=str, indent=2)


def _qs(handler) -> dict:
    return parse_qs(urlparse(handler.path).query)


def _int_arg(qs: dict, name: str, default: int) -> int:
    """A number from the query string, or the default when it is not one."""
    try:
        return int((qs.get(name) or [str(default)])[0])
    except Exception:
        return default


@router.get("/api/urls")
def urls_snapshot(handler) -> None:
    """The last check of every URL the app watches."""
    from .indexers import live_urls
    handler._send(200, _json(live_urls.latest()).encode(), "application/json")


@router.get("/api/urls/changes")
def urls_status_changes(handler) -> None:
    """How every URL changed since its previous check."""
    from .indexers import live_urls
    handler._send(200, _json(live_urls.status_changes()).encode(), "application/json")


@router.get("/api/url_changes")
def url_changes_list(handler) -> None:
    """The changes of the last hours (the digest reads the same rows)."""
    from . import db
    qs = _qs(handler)
    hours = _int_arg(qs, "hours", 168)
    limit = _int_arg(qs, "limit", 50)
    rows = db.recent_url_changes(hours=hours, limit=limit)
    handler._send(200, _json({"rows": rows}).encode(), "application/json")


@router.get("/api/urls/stream")
def urls_stream(handler) -> None:
    """SSE: the URL health changes as the checks happen.

    It pushes an initial snapshot and then, every five seconds, the URLs
    whose last check changed. The client falls back to polling when no event
    arrives.
    """
    if getattr(handler, "command", "GET") != "GET":
        handler._send(405, b'{"error":"method not allowed"}', "application/json")
        return
    from .indexers import live_urls
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.send_header("Cache-Control", "no-cache")
    handler.send_header("X-Accel-Buffering", "no")
    handler.end_headers()
    try:
        # Send initial snapshot
        current = live_urls.latest()
        handler.wfile.write(b"event: snapshot\ndata: " + json.dumps(current).encode() + b"\n\n")
        handler.wfile.flush()
        seen = {r["id"]: r.get("checked_at") for r in current}
        for _ in range(3600):  # max 1 hour
            time.sleep(5.0)
            rows = live_urls.latest()
            # Find rows whose checked_at changed
            updates = [r for r in rows if seen.get(r["id"]) != r.get("checked_at")]
            if updates:
                handler.wfile.write(b"event: update\ndata: " + json.dumps(updates).encode() + b"\n\n")
                handler.wfile.flush()
                for r in updates:
                    seen[r["id"]] = r.get("checked_at")
            handler.wfile.write(b": heartbeat\n\n")
            handler.wfile.flush()
    except (BrokenPipeError, ConnectionResetError):
        return
    except Exception:
        return
