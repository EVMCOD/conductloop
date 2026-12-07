"""The alerts group, out of the monolith (task #28).

One question: *what is wrong right now?* The alerts are what the detector
found: a spike or a drop in the revenue, in the visits, a URL that stopped
answering. This is what the banner at the top of the dashboard shows, and
this is what the digest of the morning reads.

The group moved here with the same answers, the same status codes and the
same security: these are GETs, so they go through the same gate as before
(the machine itself needs nothing; anywhere else needs a session, and a page
from another origin may not read them either). Nothing here writes: the
detector reads the tables the indexers fill (and logs what it finds in the
activity feed, as it always did).

Two names for the same thing, both here now:

* ``/api/anomalies`` — the path the dashboard has always used, unchanged;
* ``/api/alerts`` — the same answer under the name the product gives these
  things (the sidebar says "Alerts"), so the group has the name it has in
  the interface.

Two rules the group keeps on top of that, whatever the request carries:

* no answer of the group carries the traceback of the server. The detector
  reports the failure of each of its sources as an alert of its own (a
  revenue that cannot be read is an "info" alert, not a crash), and a
  failure of the detector itself is the empty list of alerts and a line in
  the log — never a 500 that takes the banner of the dashboard down;
* every answer of the group is JSON, the errors and the unknown paths
  included: the caller of an API deserves JSON on every path, and the plain
  text of the generic 404 of the server is not an answer an API can read.
  Nothing in the group writes, so a write on its paths (a POST on an
  alert, a DELETE on one) is a clean 404, and a path of the group that is
  not a route of it (an alert that does not exist) is the same 404.
"""
from __future__ import annotations

import json
import logging
import time

from .routing import router

log = logging.getLogger(__name__)

# The answer of a path that is not a route of the group: the same JSON the
# server answers on a path it does not know, so a client of the API reads it
# like any other answer.
_NOT_FOUND = b'{"error":"not found"}'


def _err(handler, status: int, body: bytes) -> None:
    """Every answer of the group is JSON, the errors included."""
    handler._send(status, body, "application/json")


def _alerts() -> dict:
    """The alerts of the app, as the detector sees them.

    The detector already reports the failure of each of its sources as an
    alert of its own; a failure of the detector itself must not take the
    banner of the dashboard down with the traceback of the server, so it is
    the empty list of alerts (and a line in the log) instead.
    """
    from .indexers import anomalies
    try:
        return anomalies.detect_recent_anomalies()
    except Exception as e:
        log.warning("the detector of the alerts failed: %s", e)
        return {
            "checked_at": int(time.time()),
            "anomalies": [],
            "count": 0,
            "by_severity": {"high": 0, "medium": 0, "info": 0},
        }


def _send_alerts(handler) -> None:
    """The answer of before the move, byte for byte: the compact JSON (not
    the indented one of the other groups) the dashboard reads."""
    handler._send(200, json.dumps(_alerts(), default=str).encode(), "application/json")


@router.get("/api/alerts")
def alerts(handler) -> None:
    """The alerts of the app: every anomaly the detector found, the serious
    ones first."""
    _send_alerts(handler)


@router.get("/api/anomalies")
def anomalies_api(handler) -> None:
    """The same alerts under the path the dashboard has always used."""
    _send_alerts(handler)


# ── the group does not write ──────────────────────────────────────────────
# The alerts are what the detector found: they are read here, never written.

@router.post("/api/alerts")
@router.put("/api/alerts")
@router.patch("/api/alerts")
@router.delete("/api/alerts")
def alerts_no_write(handler) -> None:
    """The alerts are read-only: a write on them is a clean 404."""
    _err(handler, 404, _NOT_FOUND)


@router.post("/api/anomalies")
@router.put("/api/anomalies")
@router.patch("/api/anomalies")
@router.delete("/api/anomalies")
def anomalies_no_write(handler) -> None:
    """The same alerts under the old name: read-only as well."""
    _err(handler, 404, _NOT_FOUND)


# ── the paths of the group that are not a route of it ─────────────────────
# The catch-all comes last on purpose: every route of the group above is
# registered before it, so it only answers what none of them answered.

@router.get("/api/alerts/<rest...>")
@router.post("/api/alerts/<rest...>")
@router.put("/api/alerts/<rest...>")
@router.patch("/api/alerts/<rest...>")
@router.delete("/api/alerts/<rest...>")
def alerts_unknown(handler, rest) -> None:
    """A path under /api/alerts/ that is not a route of the group.

    An alert of its own does not exist (the alerts are not rows a client
    can ask for one by one), so the answer is the 404 of the group, in
    JSON like every other answer of it.
    """
    _err(handler, 404, _NOT_FOUND)


@router.get("/api/anomalies/<rest...>")
@router.post("/api/anomalies/<rest...>")
@router.put("/api/anomalies/<rest...>")
@router.patch("/api/anomalies/<rest...>")
@router.delete("/api/anomalies/<rest...>")
def anomalies_unknown(handler, rest) -> None:
    """A path under /api/anomalies/ that is not a route of the group."""
    _err(handler, 404, _NOT_FOUND)
