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
"""
from __future__ import annotations

import datetime as _dt
import json
from typing import Any
from urllib.parse import parse_qs, urlparse

from . import db
from . import provider_errors as _pe
from .routing import router

# ── the small helpers of the group ───────────────────────────────────────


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
        return int(raw)
    except (ValueError, IndexError):
        return None


def _enabled_only(qs: dict) -> bool:
    """The "only the enabled ones" filter of the old chain."""
    return (qs.get("enabled_only") or ["0"])[0] in ("1", "true", "yes")


# ── the revenue: the sources ─────────────────────────────────────────────


@router.get("/api/revenue/sources")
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
def revenue_sources_create(handler: Any) -> None:
    """POST /api/revenue/sources — add a source of revenue."""
    try:
        data = handler._read_json()
    except Exception:
        data = {}
    name = (data.get("name") or "").strip()
    source_type = (data.get("source_type") or "").strip()
    project_key = (data.get("project_key") or "").strip()
    connection_id = data.get("connection_id")
    currency = (data.get("currency") or "USD").upper()
    if not name or not source_type or not project_key:
        handler._send(400, b'{"error":"name, source_type, project_key required"}', "application/json")
        return
    existing = db.get_revenue_source_by_name(name)
    if existing:
        handler._send(409, json.dumps({"error": "name already exists", "id": existing["id"]}).encode(),
                      "application/json")
        return
    sid = db.add_revenue_source(
        name=name, source_type=source_type, project_key=project_key,
        connection_id=int(connection_id) if connection_id else None,
        currency=currency,
    )
    handler._send(200, json.dumps({"ok": True, "id": sid}).encode(), "application/json")


@router.get("/api/revenue/sources/<rest...>")
def revenue_source_get(handler: Any, rest: str) -> None:
    """GET /api/revenue/sources/<id> — one source (and its two POST-only tails)."""
    parts = rest.split("/")
    sid = _id_of(parts[0])
    if sid is None:
        handler._send(400, b'{"error":"bad id"}', "application/json")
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
def revenue_source_post(handler: Any, rest: str) -> None:
    """POST /api/revenue/sources/<id>/test|poll — check a source, or fetch its events."""
    parts = rest.split("/")
    sid = _id_of(parts[0])
    if sid is None:
        handler._send(400, b'{"error":"bad id"}', "application/json")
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
def revenue_source_delete(handler: Any, rest: str) -> None:
    """DELETE /api/revenue/sources/<id> — take a source (and its events) out."""
    parts = rest.split("/")
    sid = _id_of(parts[0])
    if sid is None:
        handler._send(400, b'{"error":"bad id"}', "application/json")
        return
    ok = db.delete_revenue_source(sid)
    if not ok:
        handler._send(404, b'{"error":"not found"}', "application/json")
        return
    handler._send(200, b'{"ok":true}', "application/json")


# ── the revenue: the events, the totals, the margin ──────────────────────


@router.get("/api/revenue/events")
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
def revenue_margin_refuses_a_post(handler: Any) -> None:
    """The margin is a GET: a POST is refused, as it always was."""
    handler._send(405, b'{"error":"method not allowed"}', "application/json")


@router.get("/api/revenue/forecast")
def revenue_forecast(handler: Any) -> None:
    """GET /api/revenue/forecast?days=30&project=X — the linear projection."""
    qs = _qs(handler)
    result = db.revenue_forecast(
        days=_int_or(qs, "days", 30),
        project_key=(qs.get("project") or [None])[0],
    )
    handler._send(200, json.dumps(result, default=str).encode(), "application/json")


@router.get("/api/revenue/cohorts")
def revenue_cohorts(handler: Any) -> None:
    """GET /api/revenue/cohorts?project=X&months=6 — the retention of the customers."""
    qs = _qs(handler)
    result = db.customer_cohorts(
        project_key=(qs.get("project") or [None])[0],
        months=_int_or(qs, "months", 6),
    )
    handler._send(200, json.dumps(result, default=str).encode(), "application/json")


@router.get("/api/revenue/seed-mock")
def revenue_seed_mock_refuses_a_get(handler: Any) -> None:
    """The mock sources are seeded with a POST: a GET is refused."""
    handler._send(405, b'{"error":"method not allowed"}', "application/json")


@router.post("/api/revenue/seed-mock")
def revenue_seed_mock(handler: Any) -> None:
    """POST /api/revenue/seed-mock — one mock source per project, then a poll."""
    try:
        data = handler._read_json()
    except Exception:
        data = {}
    projects = data.get("projects") or ["mosaic", "verdant"]
    currency = (data.get("currency") or "USD").upper()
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
def ga_sites_create(handler: Any) -> None:
    """POST /api/ga/sites — add a GA4 property."""
    try:
        data = handler._read_json()
    except Exception:
        data = {}
    property_id = (data.get("property_id") or "").strip()
    display_name = (data.get("display_name") or "").strip()
    project_key = (data.get("project_key") or "").strip()
    if not property_id or not display_name or not project_key:
        handler._send(400, b'{"error":"property_id, display_name, project_key required"}', "application/json")
        return
    # The credential goes into the secrets store, not into the row: a refresh
    # token in clear text in the database is what this replaces.
    blob = (data.get("service_account_json") or "").strip()
    try:
        sid = db.add_ga_site(
            property_id=property_id, display_name=display_name, project_key=project_key,
            url=data.get("url"),
            source_type="ga4" if blob else None,
            enabled=bool(data.get("enabled", True)),
        )
    except Exception as e:
        handler._send(400, json.dumps({"error": str(e)}).encode(), "application/json")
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
def ga_site_get(handler: Any, rest: str) -> None:
    """GET /api/ga/sites/<id> — one property (and its two POST-only tails)."""
    parts = rest.split("/")
    sid = _id_of(parts[0])
    if sid is None:
        handler._send(400, b'{"error":"bad id"}', "application/json")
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
def ga_site_post(handler: Any, rest: str) -> None:
    """POST /api/ga/sites/<id>/test|poll — check a property, or fetch its metrics."""
    parts = rest.split("/")
    sid = _id_of(parts[0])
    if sid is None:
        handler._send(400, b'{"error":"bad id"}', "application/json")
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
def ga_site_delete(handler: Any, rest: str) -> None:
    """DELETE /api/ga/sites/<id> — take a property (and its credential) out."""
    parts = rest.split("/")
    sid = _id_of(parts[0])
    if sid is None:
        handler._send(400, b'{"error":"bad id"}', "application/json")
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
        handler._send(400, json.dumps({"error": str(e)}).encode(), "application/json")
        return
    handler._send(200, json.dumps(result, default=str).encode(), "application/json")


@router.get("/api/ga/seed-mock")
def ga_seed_mock_refuses_a_get(handler: Any) -> None:
    """The mock properties are seeded with a POST: a GET is refused."""
    handler._send(405, b'{"error":"method not allowed"}', "application/json")


@router.post("/api/ga/seed-mock")
def ga_seed_mock(handler: Any) -> None:
    """POST /api/ga/seed-mock — one mock property per project, then a poll."""
    try:
        data = handler._read_json()
    except Exception:
        data = {}
    days = int(data.get("days") or 30)
    # Default: every known project gets a mock GA site.
    from . import projects as proj_mod
    sites = data.get("projects") or [
        {"key": p.key, "name": p.name, "url": f"https://{p.key}.example.com"}
        for p in proj_mod.PROJECTS
    ]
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
def gsc_daily(handler: Any) -> None:
    """GET /api/gsc/daily — the rows of each day (per site or per project)."""
    qs = _qs(handler)
    sid = (qs.get("site") or [None])[0]
    rows = db.gsc_daily(
        site_id=int(sid) if sid else None,
        project_key=(qs.get("project") or [None])[0],
        since=(qs.get("since") or [None])[0],
        until=(qs.get("until") or [None])[0],
    )
    handler._send(200, json.dumps({"rows": rows}, default=str).encode(), "application/json")


# ── the daily digest ─────────────────────────────────────────────────────


@router.get("/api/digest")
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
            handler._send(400, b'{"error":"bad date format (YYYY-MM-DD)"}', "application/json")
            return
    path = digest_mod.save_digest(target)
    md = path.read_text(encoding="utf-8")
    handler._send(200, json.dumps({
        "date": (target or digest_mod.dt.date.today() - digest_mod.dt.timedelta(days=1)).isoformat(),
        "path": str(path),
        "markdown": md,
    }, default=str).encode(), "application/json")


@router.post("/api/digest")
def digest_send(handler: Any) -> None:
    """POST /api/digest — build the daily digest and send it.

    The body says the day (``date``) and whether it is sent (``send``).
    """
    from .indexers import digest as digest_mod
    try:
        data = handler._read_json()
    except Exception:
        data = {}
    target_str = data.get("date")
    target = None
    if target_str:
        target = _dt.date.fromisoformat(target_str)
    send = bool(data.get("send", True))
    path = digest_mod.save_digest(target)
    md = path.read_text(encoding="utf-8")
    send_result = None
    if send:
        send_result = digest_mod.send_digest(md, target_date=target)
    handler._send(200, json.dumps({"path": str(path), "send": send_result}, default=str).encode(),
                  "application/json")


@router.get("/api/digest/ai-summary")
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
            handler._send(400, b'{"error":"bad date format (YYYY-MM-DD)"}', "application/json")
            return
    try:
        result = ai_mod.generate_ai_summary(target, provider_name=(qs.get("provider") or [None])[0])
        handler._send(200, json.dumps(result, default=str).encode(), "application/json")
    except _pe.ProviderUnavailableError as e:
        _pe.send(handler, e)
    except Exception as e:
        handler._send(500, json.dumps({"error": str(e)}).encode(), "application/json")
