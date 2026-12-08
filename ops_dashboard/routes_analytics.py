"""The analytics of the app: the revenue, the GA4 properties, the Search
Console properties and the daily digest.

The group left server.py's if/elif chain in task #44:

* ``GET    /api/revenue/sources``            the sources of revenue
* ``POST   /api/revenue/sources``            add one
* ``GET    /api/revenue/sources/<id>``       one source
* ``DELETE /api/revenue/sources/<id>``       take it out
* ``POST   /api/revenue/sources/<id>/test``  check the connection
* ``POST   /api/revenue/sources/<id>/poll``  fetch its events
* ``GET    /api/revenue/events``             the events, with their filters
* ``GET    /api/revenue/summary``            the totals and the breakdowns
* ``GET    /api/revenue/daily``              one bucket per day
* ``GET    /api/revenue/margin``             revenue, costs and margin per project
* ``GET    /api/revenue/forecast``           the projection of the revenue
* ``GET    /api/revenue/cohorts``            the retention of the customers
* ``POST   /api/revenue/seed-mock``          mock sources, for a demo
* ``GET    /api/ga/sites``                   the GA4 properties
* ``POST   /api/ga/sites``                   add one
* ``GET    /api/ga/sites/<id>``              one property
* ``DELETE /api/ga/sites/<id>``              take it out
* ``POST   /api/ga/sites/<id>/test``         check the connection
* ``POST   /api/ga/sites/<id>/poll``         fetch its metrics
* ``GET    /api/ga/metrics``                 the daily metrics
* ``GET    /api/ga/summary``                 the totals and the per-site breakdown
* ``GET    /api/ga/daily``                   the time series across the sites
* ``GET    /api/ga/forecast``                the projection of a metric
* ``POST   /api/ga/seed-mock``               mock properties, for a demo
* ``GET    /api/gsc/sites``                  the Search Console properties
* ``GET    /api/gsc/summary``                the totals and the per-site breakdown
* ``GET    /api/gsc/daily``                  the rows of each day
* ``GET    /api/digest``                     the daily digest (built and returned)
* ``POST   /api/digest``                     the daily digest (built and sent)
* ``GET    /api/digest/ai-summary``          the AI summary of a day

What the old chain answered, and what this module answers:

* a method the group does not know keeps the 404 of the server (the plain
  ``not found`` of a GET or a POST, the JSON one of a DELETE);
* the two "seed-mock" endpoints and the margin are POSTs or GETs, never the
  other way round: the wrong method is 405 "method not allowed";
* the check and the poll of a source (or of a property) are POSTs: a GET is
  405, and a tail that is not one of the known subpaths is 404
  ``{"error":"unknown subpath"}``;
* a DELETE takes the first segment of the tail, so ".../5/anything" still
  takes the source 5 out;
* a PUT never reached this group: it answered the plain 404 of the server;
* the credential of a GA4 property never comes back: the list and the single
  property drop it, and the secret lives in the secrets store, not in the row.

No answer of the group is a 500 of the server:

* a body that is not a JSON object, a number where a number does not belong
  and an id that is not an id are the 400 and the 404 of their own;
* a failure nobody expected (a database that cannot be read, a provider that
  broke) stays in the log: the client gets a clean answer and the traceback
  of the server never leaves the machine.
"""
from __future__ import annotations

import datetime as _dt
import functools
import json
import logging
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs, urlparse

from . import db
from . import provider_errors as _pe
from .routing import router

log = logging.getLogger(__name__)

# The largest body the group reads: a request that carries more is not a
# request the analytics page sends.
MAX_BODY = 256 * 1024

# SQLite keeps 64-bit integers: an id that does not fit is not a row that is
# missing, it is a number the database cannot even be asked about.
_MAX_ID = 2 ** 63 - 1


# ── the small helpers of the group ───────────────────────────────────────


def _guarded(fn: Callable) -> Callable:
    """A failure nobody expected is not a 500 of the server.

    The reason stays in the log of the server (with its traceback) and the
    client gets a clean answer: the analytics page asks these answers on
    every visit, and a traceback in one of them is a broken page.
    """
    @functools.wraps(fn)
    def wrapper(handler: Any, *args: Any, **kwargs: Any) -> Any:
        try:
            return fn(handler, *args, **kwargs)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            raise              # the client went away: there is nobody to answer
        except Exception as e:
            log.warning("the analytics route %s failed: %s: %s",
                        getattr(handler, "path", "?"), type(e).__name__, e, exc_info=True)
            handler._send(503, json.dumps({"error": "unavailable"}).encode(), "application/json")
    return wrapper


def _bad_request(handler: Any, message: str) -> None:
    """The 400 of the group: the client sent something the route cannot read."""
    handler._send(400, json.dumps({"error": message}).encode(), "application/json")


def _body(handler: Any) -> dict:
    """The body of the request, as an object.

    A body that is not JSON, or that is JSON but not an object (a list, a
    number, a string), is a bad request: the client sent something the
    route cannot read, and that must never be a crash of the server.
    """
    try:
        length = int(handler.headers.get("Content-Length", "0") or 0)
    except (TypeError, ValueError):
        raise ValueError("body must be a valid JSON object") from None
    if length < 0 or length > MAX_BODY:
        raise ValueError("body must be a valid JSON object")
    raw = handler.rfile.read(length) if length else b""
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ValueError("body must be a valid JSON object") from None
    if not isinstance(data, dict):
        raise ValueError("body must be a JSON object")
    return data


def _text(value: Any) -> str:
    """A string the client sent, trimmed (an empty string when it is not one).

    A JSON body can carry a list or a number where a name belongs: that is
    a body the route cannot read, not a crash of the server.
    """
    if isinstance(value, str):
        return value.strip()
    return ""


def _qs(handler: Any) -> dict:
    """The query of the request, as the dict of lists of the old chain."""
    return parse_qs(urlparse(handler.path).query)


def _int_or(qs: dict, key: str, default: int) -> int:
    """A number of the query, or the default when it is not a number."""
    try:
        return int((qs.get(key) or [str(default)])[0])
    except Exception:
        return default


def _int_or_none(qs: dict, key: str) -> int | None:
    """A number of the query, or None when it is not there (or not a number)."""
    raw = (qs.get(key) or [None])[0]
    if raw is None:
        return None
    try:
        return int(raw)
    except Exception:
        return None


def _id_of(raw: str) -> int | None:
    """The id in front of a tail, or None when it is not a number."""
    try:
        value = int(raw)
    except (ValueError, IndexError):
        return None
    if value < 0 or value > _MAX_ID:
        # A number no row can ever have is not a missing row: it is a bad id.
        return None
    return value


def _enabled_only(qs: dict) -> bool:
    """The "only the enabled ones" filter of the old chain."""
    return (qs.get("enabled_only") or ["0"])[0] in ("1", "true", "yes")


# ── the revenue: the sources ─────────────────────────────────────────────


@router.get("/api/revenue/sources")
@_guarded
def revenue_sources_list(handler: Any) -> None:
    """GET /api/revenue/sources — the sources of revenue, with their filters."""
    qs = _qs(handler)
    rows = db.list_revenue_sources(
        project_key=(qs.get("project") or [None])[0],
        source_type=(qs.get("type") or [None])[0],
        enabled_only=_enabled_only(qs),
    )
    handler._send(200, json.dumps({"rows": rows}).encode(), "application/json")


@router.post("/api/revenue/sources")
@_guarded
def revenue_sources_create(handler: Any) -> None:
    """POST /api/revenue/sources — add a source of revenue."""
    try:
        data = _body(handler)
    except ValueError as e:
        _bad_request(handler, str(e))
        return
    name = _text(data.get("name"))
    source_type = _text(data.get("source_type"))
    project_key = _text(data.get("project_key"))
    currency = (_text(data.get("currency")) or "USD").upper()
    if not name or not source_type or not project_key:
        _bad_request(handler, "name, source_type, project_key required")
        return
    connection_id = data.get("connection_id")
    if connection_id in (None, ""):
        connection_id = None
    else:
        try:
            connection_id = int(connection_id)
        except (TypeError, ValueError):
            _bad_request(handler, "connection_id must be a number")
            return
    existing = db.get_revenue_source_by_name(name)
    if existing:
        handler._send(409, json.dumps({"error": "name already exists", "id": existing["id"]}).encode(),
                      "application/json")
        return
    try:
        sid = db.add_revenue_source(
            name=name, source_type=source_type, project_key=project_key,
            connection_id=connection_id,
            currency=currency,
        )
    except Exception:
        # A connection that is not there, a name taken between the check and
        # the insert: a client error, never a failure of the server.
        _bad_request(handler, "the source could not be added")
        return
    handler._send(200, json.dumps({"ok": True, "id": sid}).encode(), "application/json")


@router.get("/api/revenue/sources/<rest...>")
@_guarded
def revenue_source_get(handler: Any, rest: str) -> None:
    """GET /api/revenue/sources/<id> — one source (and its two POST-only tails)."""
    parts = rest.split("/")
    sid = _id_of(parts[0])
    if sid is None:
        _bad_request(handler, "bad id")
        return
    if len(parts) == 1:
        row = db.get_revenue_source(sid)
        if not row:
            handler._send(404, b'{"error":"not found"}', "application/json")
            return
        handler._send(200, json.dumps(row, default=str).encode(), "application/json")
        return
    if len(parts) == 2 and parts[1] in ("test", "poll"):
        # The check and the poll of a source are POSTs: a GET is refused.
        handler._send(405, b'{"error":"method not allowed"}', "application/json")
        return
    handler._send(404, b'{"error":"unknown subpath"}', "application/json")


@router.post("/api/revenue/sources/<rest...>")
@_guarded
def revenue_source_post(handler: Any, rest: str) -> None:
    """POST /api/revenue/sources/<id>/test|poll — check a source, or fetch its events."""
    parts = rest.split("/")
    sid = _id_of(parts[0])
    if sid is None:
        _bad_request(handler, "bad id")
        return
    if len(parts) == 2 and parts[1] == "test":
        from .indexers import revenue
        ok, message = revenue.test_source(sid)
        handler._send(200, json.dumps({"ok": ok, "message": message}).encode(), "application/json")
        return
    if len(parts) == 2 and parts[1] == "poll":
        row = db.get_revenue_source(sid)
        if not row:
            handler._send(404, b'{"error":"not found"}', "application/json")
            return
        from .indexers import revenue
        result = revenue.run(source_name=row["name"])
        handler._send(200, json.dumps(result, default=str).encode(), "application/json")
        return
    handler._send(404, b'{"error":"unknown subpath"}', "application/json")


@router.delete("/api/revenue/sources/<rest...>")
@_guarded
def revenue_source_delete(handler: Any, rest: str) -> None:
    """DELETE /api/revenue/sources/<id> — take a source (and its events) out."""
    parts = rest.split("/")
    sid = _id_of(parts[0])
    if sid is None:
        _bad_request(handler, "bad id")
        return
    ok = db.delete_revenue_source(sid)
    if not ok:
        handler._send(404, b'{"error":"not found"}', "application/json")
        return
    handler._send(200, b'{"ok":true}', "application/json")


# ── the revenue: the events, the totals, the margin ──────────────────────


@router.get("/api/revenue/events")
@_guarded
def revenue_events(handler: Any) -> None:
    """GET /api/revenue/events — the events, with their filters."""
    qs = _qs(handler)
    rows = db.list_revenue_events(
        project_key=(qs.get("project") or [None])[0],
        source_type=(qs.get("type") or [None])[0],
        event_type=(qs.get("event") or [None])[0],
        status=(qs.get("status") or [None])[0],
        since=_int_or_none(qs, "since"),
        until=_int_or_none(qs, "until"),
        limit=_int_or(qs, "limit", 100),
    )
    handler._send(200, json.dumps({"rows": rows}).encode(), "application/json")


@router.get("/api/revenue/summary")
@_guarded
def revenue_summary(handler: Any) -> None:
    """GET /api/revenue/summary — the totals and the breakdowns."""
    qs = _qs(handler)
    result = db.revenue_summary(
        project_key=(qs.get("project") or [None])[0],
        source_type=(qs.get("type") or [None])[0],
        since=_int_or_none(qs, "since"),
        until=_int_or_none(qs, "until"),
    )
    handler._send(200, json.dumps(result, default=str).encode(), "application/json")


@router.get("/api/revenue/daily")
@_guarded
def revenue_daily(handler: Any) -> None:
    """GET /api/revenue/daily — the time series, one bucket per day."""
    qs = _qs(handler)
    rows = db.revenue_daily_buckets(
        project_key=(qs.get("project") or [None])[0],
        source_type=(qs.get("type") or [None])[0],
        since=_int_or_none(qs, "since"),
        until=_int_or_none(qs, "until"),
    )
    handler._send(200, json.dumps({"rows": rows}).encode(), "application/json")


@router.get("/api/revenue/margin")
@_guarded
def revenue_margin(handler: Any) -> None:
    """GET /api/revenue/margin — per project: the revenue, the costs, the margin."""
    qs = _qs(handler)
    rows = db.revenue_margin_by_project(
        since=_int_or_none(qs, "since"),
        until=_int_or_none(qs, "until"),
    )
    # The grand total, appended to the rows.
    total: dict[str, Any] = {
        "project_key": "TOTAL",
        "revenue_cents": sum(r.get("revenue_cents", 0) or 0 for r in rows),
        "revenue_count": sum(r.get("revenue_count", 0) or 0 for r in rows),
        "cost_cents": sum(r.get("cost_cents", 0) or 0 for r in rows),
        "cost_count": sum(r.get("cost_count", 0) or 0 for r in rows),
        "margin_cents": 0,
        "margin_pct": None,
    }
    total["margin_cents"] = total["revenue_cents"] - total["cost_cents"]
    if total["revenue_cents"] > 0:
        total["margin_pct"] = round((total["margin_cents"] / total["revenue_cents"]) * 100, 1)
    rows.append(total)
    handler._send(200, json.dumps({"rows": rows}, default=str).encode(), "application/json")


@router.post("/api/revenue/margin")
@_guarded
def revenue_margin_refuses_a_post(handler: Any) -> None:
    """The margin is a GET: a POST is refused, as it always was."""
    handler._send(405, b'{"error":"method not allowed"}', "application/json")


@router.get("/api/revenue/forecast")
@_guarded
def revenue_forecast(handler: Any) -> None:
    """GET /api/revenue/forecast?days=30&project=X — the linear projection."""
    qs = _qs(handler)
    result = db.revenue_forecast(
        days=_int_or(qs, "days", 30),
        project_key=(qs.get("project") or [None])[0],
    )
    handler._send(200, json.dumps(result, default=str).encode(), "application/json")


@router.get("/api/revenue/cohorts")
@_guarded
def revenue_cohorts(handler: Any) -> None:
    """GET /api/revenue/cohorts?project=X&months=6 — the retention of the customers."""
    qs = _qs(handler)
    result = db.customer_cohorts(
        project_key=(qs.get("project") or [None])[0],
        months=_int_or(qs, "months", 6),
    )
    handler._send(200, json.dumps(result, default=str).encode(), "application/json")


@router.get("/api/revenue/seed-mock")
@_guarded
def revenue_seed_mock_refuses_a_get(handler: Any) -> None:
    """The mock sources are seeded with a POST: a GET is refused."""
    handler._send(405, b'{"error":"method not allowed"}', "application/json")


@router.post("/api/revenue/seed-mock")
@_guarded
def revenue_seed_mock(handler: Any) -> None:
    """POST /api/revenue/seed-mock — one mock source per project, then a poll."""
    try:
        data = _body(handler)
    except ValueError as e:
        _bad_request(handler, str(e))
        return
    projects = data.get("projects")
    if projects is None:
        projects = ["mosaic", "verdant"]
    elif not isinstance(projects, list) or not all(
            isinstance(p, str) and p.strip() for p in projects):
        _bad_request(handler, "projects must be a list of names")
        return
    else:
        projects = [p.strip() for p in projects]
    currency = (_text(data.get("currency")) or "USD").upper()
    created = []
    for project in projects:
        name = f"mock-{project}"
        existing = db.get_revenue_source_by_name(name)
        if existing:
            created.append({"name": name, "id": existing["id"], "existed": True})
            continue
        sid = db.add_revenue_source(name=name, source_type="mock", project_key=project, currency=currency)
        created.append({"name": name, "id": sid, "existed": False})
    # Poll all the mock sources to populate the events.
    from .indexers import revenue as rev_idx
    poll_result = rev_idx.run()
    handler._send(200, json.dumps({"created": created, "poll": poll_result}, default=str).encode(),
                  "application/json")


# ── the GA4 properties ───────────────────────────────────────────────────


@router.get("/api/ga/sites")
@_guarded
def ga_sites_list(handler: Any) -> None:
    """GET /api/ga/sites — the GA4 properties."""
    qs = _qs(handler)
    rows = db.list_ga_sites(
        project_key=(qs.get("project") or [None])[0],
        enabled_only=_enabled_only(qs),
    )
    # Don't leak service_account_json in the list.
    for r in rows:
        r.pop("service_account_json", None)
    handler._send(200, json.dumps({"rows": rows}, default=str).encode(), "application/json")


@router.post("/api/ga/sites")
@_guarded
def ga_sites_create(handler: Any) -> None:
    """POST /api/ga/sites — add a GA4 property."""
    try:
        data = _body(handler)
    except ValueError as e:
        _bad_request(handler, str(e))
        return
    property_id = _text(data.get("property_id"))
    display_name = _text(data.get("display_name"))
    project_key = _text(data.get("project_key"))
    if not property_id or not display_name or not project_key:
        _bad_request(handler, "property_id, display_name, project_key required")
        return
    # The credential goes into the secrets store, not into the row: a refresh
    # token in clear text in the database is what this replaces.
    blob = _text(data.get("service_account_json"))
    try:
        sid = db.add_ga_site(
            property_id=property_id, display_name=display_name, project_key=project_key,
            url=_text(data.get("url")) or None,
            source_type="ga4" if blob else None,
            enabled=bool(data.get("enabled", True)),
        )
    except Exception:
        _bad_request(handler, "the property could not be added")
        return
    if blob:
        from . import site_credentials
        try:
            site_credentials.set_ga_credentials(sid, blob)
        except Exception as e:
            db.delete_ga_site(sid)
            handler._send(400, json.dumps({"error": f"could not store the credentials: {e}"}).encode(),
                          "application/json")
            return
    handler._send(200, json.dumps({"ok": True, "id": sid}).encode(), "application/json")


@router.get("/api/ga/sites/<rest...>")
@_guarded
def ga_site_get(handler: Any, rest: str) -> None:
    """GET /api/ga/sites/<id> — one property (and its two POST-only tails)."""
    parts = rest.split("/")
    sid = _id_of(parts[0])
    if sid is None:
        _bad_request(handler, "bad id")
        return
    if len(parts) == 1:
        row = db.get_ga_site(sid)
        if not row:
            handler._send(404, b'{"error":"not found"}', "application/json")
            return
        # The credential never leaves the machine through the API.
        row.pop("service_account_json", None)
        handler._send(200, json.dumps(row, default=str).encode(), "application/json")
        return
    if len(parts) == 2 and parts[1] in ("test", "poll"):
        # The check and the poll of a property are POSTs: a GET is refused.
        handler._send(405, b'{"error":"method not allowed"}', "application/json")
        return
    handler._send(404, b'{"error":"unknown subpath"}', "application/json")


@router.post("/api/ga/sites/<rest...>")
@_guarded
def ga_site_post(handler: Any, rest: str) -> None:
    """POST /api/ga/sites/<id>/test|poll — check a property, or fetch its metrics."""
    parts = rest.split("/")
    sid = _id_of(parts[0])
    if sid is None:
        _bad_request(handler, "bad id")
        return
    if len(parts) == 2 and parts[1] == "test":
        from .indexers import ga as ga_idx
        ok, message = ga_idx.test_site(sid)
        handler._send(200, json.dumps({"ok": ok, "message": message}).encode(), "application/json")
        return
    if len(parts) == 2 and parts[1] == "poll":
        row = db.get_ga_site(sid)
        if not row:
            handler._send(404, b'{"error":"not found"}', "application/json")
            return
        from .indexers import ga as ga_idx
        result = ga_idx.run(site_id=sid, days=_int_or(_qs(handler), "days", 7))
        handler._send(200, json.dumps(result, default=str).encode(), "application/json")
        return
    handler._send(404, b'{"error":"unknown subpath"}', "application/json")


@router.delete("/api/ga/sites/<rest...>")
@_guarded
def ga_site_delete(handler: Any, rest: str) -> None:
    """DELETE /api/ga/sites/<id> — take a property (and its credential) out."""
    parts = rest.split("/")
    sid = _id_of(parts[0])
    if sid is None:
        _bad_request(handler, "bad id")
        return
    ok = db.delete_ga_site(sid)
    if not ok:
        handler._send(404, b'{"error":"not found"}', "application/json")
        return
    from . import site_credentials
    try:
        site_credentials.delete_ga_credentials(sid)
    except Exception:
        pass
    handler._send(200, b'{"ok":true}', "application/json")


# ── the GA4 metrics ──────────────────────────────────────────────────────


@router.get("/api/ga/metrics")
@_guarded
def ga_metrics(handler: Any) -> None:
    """GET /api/ga/metrics — the daily metrics, with their filters."""
    qs = _qs(handler)
    rows = db.list_ga_metrics_daily(
        project_key=(qs.get("project") or [None])[0],
        site_id=_int_or_none(qs, "site"),
        since=(qs.get("since") or [None])[0],
        until=(qs.get("until") or [None])[0],
        limit=_int_or(qs, "limit", 365),
    )
    handler._send(200, json.dumps({"rows": rows}, default=str).encode(), "application/json")


@router.get("/api/ga/summary")
@_guarded
def ga_summary(handler: Any) -> None:
    """GET /api/ga/summary — the totals and the per-site breakdown."""
    qs = _qs(handler)
    result = db.ga_summary(
        project_key=(qs.get("project") or [None])[0],
        since=(qs.get("since") or [None])[0],
        until=(qs.get("until") or [None])[0],
    )
    handler._send(200, json.dumps(result, default=str).encode(), "application/json")


@router.get("/api/ga/daily")
@_guarded
def ga_daily(handler: Any) -> None:
    """GET /api/ga/daily — the time series of the totals across the sites."""
    qs = _qs(handler)
    rows = db.ga_daily_totals(
        project_key=(qs.get("project") or [None])[0],
        since=(qs.get("since") or [None])[0],
        until=(qs.get("until") or [None])[0],
    )
    handler._send(200, json.dumps({"rows": rows}, default=str).encode(), "application/json")


@router.get("/api/ga/forecast")
@_guarded
def ga_forecast(handler: Any) -> None:
    """GET /api/ga/forecast?metric=users|page_views&days=30 — the projection."""
    qs = _qs(handler)
    try:
        result = db.ga_forecast(
            days=_int_or(qs, "days", 30),
            metric=(qs.get("metric") or ["users"])[0],
            project_key=(qs.get("project") or [None])[0],
        )
    except ValueError as e:
        # Unknown metric — the column name is whitelisted inside
        # db.ga_forecast, so this is a client error, not a server fault.
        _bad_request(handler, str(e))
        return
    handler._send(200, json.dumps(result, default=str).encode(), "application/json")


@router.get("/api/ga/seed-mock")
@_guarded
def ga_seed_mock_refuses_a_get(handler: Any) -> None:
    """The mock properties are seeded with a POST: a GET is refused."""
    handler._send(405, b'{"error":"method not allowed"}', "application/json")


@router.post("/api/ga/seed-mock")
@_guarded
def ga_seed_mock(handler: Any) -> None:
    """POST /api/ga/seed-mock — one mock property per project, then a poll."""
    try:
        data = _body(handler)
    except ValueError as e:
        _bad_request(handler, str(e))
        return
    days = data.get("days")
    try:
        days = int(days) if days not in (None, "") else 30
    except (TypeError, ValueError):
        _bad_request(handler, "days must be a number")
        return
    # Default: every known project gets a mock GA site.
    from . import projects as proj_mod
    sites = data.get("projects")
    if sites is None:
        sites = [
            {"key": p.key, "name": p.name, "url": f"https://{p.key}.example.com"}
            for p in proj_mod.PROJECTS
        ]
    elif not isinstance(sites, list):
        _bad_request(handler, "projects must be a list")
        return
    if not all(isinstance(s, (str, dict)) for s in sites):
        _bad_request(handler, "projects must be a list of names")
        return
    created = []
    for s in sites:
        key: Any = s.get("key") if isinstance(s, dict) else s
        name: Any = (s.get("name") if isinstance(s, dict) else s) or key
        url: Any = s.get("url") if isinstance(s, dict) else f"https://{key}.example.com"
        prop_id = f"mock-{key}"
        # Skip if it exists.
        existing = None
        for r in db.list_ga_sites():
            if r["property_id"] == prop_id:
                existing = r
                break
        if existing:
            created.append({"property_id": prop_id, "id": existing["id"], "existed": True})
            continue
        sid = db.add_ga_site(
            property_id=prop_id, display_name=name, project_key=key, url=url,
        )
        created.append({"property_id": prop_id, "id": sid, "existed": False})
    from .indexers import ga as ga_idx
    poll_result = ga_idx.run(days=days)
    handler._send(200, json.dumps({"created": created, "poll": poll_result}, default=str).encode(),
                  "application/json")


# ── the Search Console properties ─────────────────────────────────────────


@router.get("/api/gsc/sites")
@_guarded
def gsc_sites_list(handler: Any) -> None:
    """GET /api/gsc/sites — the Search Console properties."""
    qs = _qs(handler)
    rows = db.list_gsc_sites(
        project_key=(qs.get("project") or [None])[0],
        enabled_only=_enabled_only(qs),
    )
    # Don't leak credentials_json in the list.
    for r in rows:
        r.pop("credentials_json", None)
    handler._send(200, json.dumps({"rows": rows}, default=str).encode(), "application/json")


@router.get("/api/gsc/summary")
@_guarded
def gsc_summary(handler: Any) -> None:
    """GET /api/gsc/summary — the totals and the per-site breakdown."""
    qs = _qs(handler)
    result = db.gsc_summary(
        project_key=(qs.get("project") or [None])[0],
        since=(qs.get("since") or [None])[0],
        until=(qs.get("until") or [None])[0],
    )
    handler._send(200, json.dumps(result, default=str).encode(), "application/json")


@router.get("/api/gsc/daily")
@_guarded
def gsc_daily(handler: Any) -> None:
    """GET /api/gsc/daily — the rows of each day (per site or per project)."""
    qs = _qs(handler)
    rows = db.gsc_daily(
        site_id=_int_or_none(qs, "site"),
        project_key=(qs.get("project") or [None])[0],
        since=(qs.get("since") or [None])[0],
        until=(qs.get("until") or [None])[0],
    )
    handler._send(200, json.dumps({"rows": rows}, default=str).encode(), "application/json")


# ── the daily digest ─────────────────────────────────────────────────────


@router.get("/api/digest")
@_guarded
def digest_build(handler: Any) -> None:
    """GET /api/digest?date=YYYY-MM-DD — build the daily digest and return it."""
    from .indexers import digest as digest_mod
    qs = _qs(handler)
    target_str = (qs.get("date") or [None])[0]
    target = None
    if target_str:
        try:
            target = _dt.date.fromisoformat(target_str)
        except Exception:
            _bad_request(handler, "bad date format (YYYY-MM-DD)")
            return
    path = digest_mod.save_digest(target)
    md = path.read_text(encoding="utf-8")
    handler._send(200, json.dumps({
        "date": (target or digest_mod.dt.date.today() - digest_mod.dt.timedelta(days=1)).isoformat(),
        "path": str(path),
        "markdown": md,
    }, default=str).encode(), "application/json")


@router.post("/api/digest")
@_guarded
def digest_send(handler: Any) -> None:
    """POST /api/digest — build the daily digest and send it.

    The body says the day (``date``) and whether it is sent (``send``).
    """
    from .indexers import digest as digest_mod
    try:
        data = _body(handler)
    except ValueError as e:
        _bad_request(handler, str(e))
        return
    target_str = _text(data.get("date"))
    target = None
    if target_str:
        try:
            target = _dt.date.fromisoformat(target_str)
        except Exception:
            _bad_request(handler, "bad date format (YYYY-MM-DD)")
            return
    send = bool(data.get("send", True))
    path = digest_mod.save_digest(target)
    md = path.read_text(encoding="utf-8")
    send_result = None
    if send:
        send_result = digest_mod.send_digest(md, target_date=target)
    handler._send(200, json.dumps({"path": str(path), "send": send_result}, default=str).encode(),
                  "application/json")


@router.get("/api/digest/ai-summary")
@_guarded
def digest_ai_summary(handler: Any) -> None:
    """GET /api/digest/ai-summary?date=YYYY-MM-DD — regenerate the AI summary."""
    from .indexers import ai_summary as ai_mod
    qs = _qs(handler)
    target_str = (qs.get("date") or [None])[0]
    target = None
    if target_str:
        try:
            target = _dt.date.fromisoformat(target_str)
        except Exception:
            _bad_request(handler, "bad date format (YYYY-MM-DD)")
            return
    try:
        result = ai_mod.generate_ai_summary(target, provider_name=(qs.get("provider") or [None])[0])
        handler._send(200, json.dumps(result, default=str).encode(), "application/json")
    except _pe.ProviderUnavailableError as e:
        _pe.send(handler, e)
    # Any other failure is not a 500 of the server: the guard of the group
    # keeps it in the log and answers with a clean 503.
