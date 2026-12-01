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
"""
from __future__ import annotations

import json

from .routing import router


def _alerts() -> dict:
    """The alerts of the app, as the detector sees them."""
    from .indexers import anomalies
    return anomalies.detect_recent_anomalies()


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
