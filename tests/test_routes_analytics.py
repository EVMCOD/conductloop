"""The analytics of the app, out of the monolith (task #44).

One group lives in ``ops_dashboard/routes_analytics.py``, on the shared route
registry: the revenue (the sources, the events, the totals, the margin, the
forecast, the cohorts), the GA4 properties and their metrics, the Search
Console properties and the daily digest.

This file pins what the extraction must not change:

* the same routes, with the same methods;
* the same answers: the same status codes and the same bodies;
* the same rules: a source needs a name, a type and a project, a name is
  taken only once, a property needs an id, a name and a project, an id that
  is not a number is refused, an unknown subpath is refused, the check and
  the poll of a source (or of a property) are POSTs, and the two mock
  seeders are POSTs;
* the same secrets: the credential of a GA4 property never comes back;
* the same security: the group is not public — it keeps the gate of the
  server (a session from outside the machine, the origin guard for
  everybody).

The people in the fixtures are fictional on purpose (``alex``, ``northwind``):
no name of the team is used here.
"""
from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

# The routes of the module, as they are registered on the shared registry.
ANALYTICS_ROUTES = (
    # the revenue: the sources
    ("GET", "/api/revenue/sources"),
    ("POST", "/api/revenue/sources"),
    ("GET", "/api/revenue/sources/<rest...>"),
    ("POST", "/api/revenue/sources/<rest...>"),
    ("DELETE", "/api/revenue/sources/<rest...>"),
    # the revenue: the events, the totals, the margin
    ("GET", "/api/revenue/events"),
    ("GET", "/api/revenue/summary"),
    ("GET", "/api/revenue/daily"),
    ("GET", "/api/revenue/margin"),
    ("POST", "/api/revenue/margin"),
    ("GET", "/api/revenue/forecast"),
    ("GET", "/api/revenue/cohorts"),
    ("GET", "/api/revenue/seed-mock"),
    ("POST", "/api/revenue/seed-mock"),
    # the GA4 properties
    ("GET", "/api/ga/sites"),
    ("POST", "/api/ga/sites"),
    ("GET", "/api/ga/sites/<rest...>"),
    ("POST", "/api/ga/sites/<rest...>"),
    ("DELETE", "/api/ga/sites/<rest...>"),
    # the GA4 metrics
    ("GET", "/api/ga/metrics"),
    ("GET", "/api/ga/summary"),
    ("GET", "/api/ga/daily"),
    ("GET", "/api/ga/forecast"),
    ("GET", "/api/ga/seed-mock"),
    ("POST", "/api/ga/seed-mock"),
    # the Search Console properties
    ("GET", "/api/gsc/sites"),
    ("GET", "/api/gsc/summary"),
    ("GET", "/api/gsc/daily"),
    # the daily digest
    ("GET", "/api/digest"),
    ("POST", "/api/digest"),
    ("GET", "/api/digest/ai-summary"),
)

NOT_FOUND = {"error": "not found"}
UNKNOWN_SUBPATH = {"error": "unknown subpath"}
METHOD_NOT_ALLOWED = {"error": "method not allowed"}


class FakeHandler:
    """The part of ``DashboardHandler`` that the analytics routes use.

    The routes are called through the shared registry, so the paths and their
    patterns are tested too; this object only stands in for the request.
    """

    def __init__(self, method: str = "GET", path: str = "/api/revenue/sources", *,
                 body: bytes = b"", headers: dict | None = None, local: bool = True):
        self.command = method
        self.path = path
        self.headers = {"Host": "127.0.0.1:7777", "Content-Type": "application/json"}
        self.headers.update(headers or {})
        if body:
            self.headers["Content-Length"] = str(len(body))
        self.rfile = io.BytesIO(body)
        self._local = local
        self.sent: tuple | None = None

    def _is_local(self) -> bool:
        return self._local

    def _send(self, status: int, body: bytes, content_type: str = "text/html",
              headers: dict | None = None) -> None:
        self.sent = (status, body, content_type, headers)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            return json.loads(raw or b"{}")
        except Exception:
            return {}


def _call(method: str, path: str, *, body: bytes = b"", headers: dict | None = None,
          local: bool = True) -> tuple:
    """Send a request to the registry and return what was answered."""
    from ops_dashboard.routing import router

    handler = FakeHandler(method, path, body=body, headers=headers, local=local)
    # The server dispatches on the path without the query; the route reads the
    # query out of ``handler.path``.
    assert router.dispatch(handler, method, path.split("?", 1)[0]), (method, path)
    assert handler.sent is not None, (method, path)
    return handler.sent


def _get(path: str, **kw) -> tuple:
    return _call("GET", path, **kw)


def _post(path: str, body: dict | None = None, **kw) -> tuple:
    raw = b"" if body is None else json.dumps(body).encode()
    return _call("POST", path, body=raw, **kw)


def _delete(path: str, **kw) -> tuple:
    return _call("DELETE", path, **kw)


def _json(sent: tuple) -> dict:
    return json.loads(sent[1] or b"{}")


@pytest.fixture()
def db(tmp_path, monkeypatch):
    """A throwaway database with the tables of the analytics."""
    from ops_dashboard import db as _db

    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "analytics.db")
    _db.init_db()
    return _db


@pytest.fixture()
def source(db):
    """A source of revenue: the Stripe account of the northwind project."""
    return db.add_revenue_source(name="northwind-stripe", source_type="stripe",
                                 project_key="alex", currency="EUR")


@pytest.fixture()
def site(db):
    """A GA4 property: the one of the northwind project."""
    return db.add_ga_site(property_id="properties/42", display_name="northwind",
                          project_key="alex", url="https://northwind.example.com")


@pytest.fixture()
def digests(tmp_path, monkeypatch):
    """The digest is written in a folder of the test, not in the data folder
    of the machine that runs it."""
    from ops_dashboard.indexers import digest as digest_mod

    folder = tmp_path / "digests"
    folder.mkdir()
    monkeypatch.setattr(digest_mod, "DIGEST_DIR", folder)
    return folder


# ── the group is registered, not in the if/elif anymore ───────────────────

def test_the_analytics_routes_are_registered():
    """The group left the if/elif chain: it is on the shared registry now."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router

    registered = set(router.registered())
    for method, path in ANALYTICS_ROUTES:
        assert (method, path) in registered, (method, path)


def test_the_monolith_does_not_grow_the_analytics_group_back():
    """The point of the move: server.py does not answer the group any more."""
    src = (Path(__file__).resolve().parent.parent / "ops_dashboard" / "server.py").read_text(
        encoding="utf-8")
    for gone in ('path == "/api/revenue/sources"',
                 'path == "/api/revenue/events"',
                 'path == "/api/revenue/summary"',
                 'path == "/api/revenue/daily"',
                 'path == "/api/revenue/margin"',
                 'path == "/api/revenue/forecast"',
                 'path == "/api/revenue/cohorts"',
                 'path == "/api/revenue/seed-mock"',
                 'path == "/api/ga/sites"',
                 'path == "/api/ga/metrics"',
                 'path == "/api/ga/summary"',
                 'path == "/api/ga/daily"',
                 'path == "/api/ga/forecast"',
                 'path == "/api/ga/seed-mock"',
                 'path == "/api/gsc/sites"',
                 'path == "/api/gsc/summary"',
                 'path == "/api/gsc/daily"',
                 'path == "/api/digest"',
                 'path == "/api/digest/ai-summary"',
                 'path.startswith("/api/revenue/sources/")',
                 'path.startswith("/api/ga/sites/")',
                 "def _revenue_sources(",
                 "def _revenue_source_action(",
                 "def _revenue_source_test(",
                 "def _revenue_source_poll(",
                 "def _revenue_events(",
                 "def _revenue_summary(",
                 "def _revenue_daily(",
                 "def _revenue_margin(",
                 "def _revenue_forecast_api(",
                 "def _revenue_seed_mock(",
                 "def _ga_sites(",
                 "def _ga_site_action(",
                 "def _ga_site_test(",
                 "def _ga_site_poll(",
                 "def _ga_metrics(",
                 "def _ga_summary(",
                 "def _ga_daily(",
                 "def _ga_forecast_api(",
                 "def _ga_seed_mock(",
                 "def _gsc_sites(",
                 "def _gsc_summary(",
                 "def _gsc_daily(",
                 "def _digest_api(",
                 "def _digest_ai_summary_api(",
                 "def _cohorts_api("):
        assert gone not in src, gone


def test_the_group_is_not_public():
    """The group is not in the public paths: it keeps the gate of the server.

    The whole group left server.py, so it cannot be in the list of the paths
    anybody may read without a session.
    """
    from ops_dashboard.server import DashboardHandler

    for path in ("/api/revenue/sources", "/api/revenue/summary", "/api/ga/sites",
                 "/api/ga/summary", "/api/gsc/sites", "/api/gsc/summary", "/api/digest"):
        assert path not in DashboardHandler._PUBLIC_GET_PATHS, path


def test_the_group_keeps_the_gate_of_the_server():
    """The group is not local-only and not public: the gate of the server (the
    session, the CSRF, the origin guard) is still the one that answers.

    The set of the public POSTs lives inside ``do_POST`` (it is a local, not an
    attribute of the class), so it is read from the source of the method.
    """
    import inspect

    from ops_dashboard.server import DashboardHandler

    src = inspect.getsource(DashboardHandler.do_POST)
    public = src.split("_PUBLIC_POSTS = ", 1)[1].split(")", 1)[0]
    for path in ("/api/revenue/sources", "/api/ga/sites", "/api/gsc/sites", "/api/digest"):
        assert path not in public, path


def test_the_group_is_not_local_only(db, source):
    """The group answers to whoever has a session: it does not ask for the
    machine itself, the way the pages that write to the machine do."""
    sent = _get("/api/revenue/sources", local=False)
    assert sent[0] == 200
    assert len(_json(sent)["rows"]) == 1


def test_a_cross_site_write_to_the_group_is_refused(db, source):
    """The origin guard of the server covers the group: a write from another
    origin is refused before the route even runs."""
    from ops_dashboard import origin_guard

    handler = FakeHandler("POST", "/api/revenue/sources",
                          headers={"Origin": "https://evil.example"})
    assert origin_guard.guard(handler, "POST", "/api/revenue/sources") is False
    assert handler.sent[0] == 403
    assert _json(handler.sent)["error"] == "forbidden_origin"


# ── the revenue: the sources ─────────────────────────────────────────────

def test_the_list_of_sources_is_empty_when_there_is_nothing(db):
    assert _json(_get("/api/revenue/sources")) == {"rows": []}


def test_a_source_is_added(db):
    sent = _post("/api/revenue/sources", {"name": "northwind-stripe", "source_type": "stripe",
                                           "project_key": "alex", "currency": "eur"})
    assert sent[0] == 200
    body = _json(sent)
    assert body["ok"] is True
    row = db.get_revenue_source(body["id"])
    assert row["name"] == "northwind-stripe"
    assert row["source_type"] == "stripe"
    assert row["project_key"] == "alex"
    assert row["currency"] == "EUR"


def test_a_source_without_a_name_a_type_or_a_project_is_refused(db):
    sent = _post("/api/revenue/sources", {"name": "northwind-stripe"})
    assert sent[0] == 400
    assert _json(sent) == {"error": "name, source_type, project_key required"}


def test_a_name_is_taken_only_once(db, source):
    sent = _post("/api/revenue/sources", {"name": "northwind-stripe", "source_type": "stripe",
                                           "project_key": "alex"})
    assert sent[0] == 409
    body = _json(sent)
    assert body["error"] == "name already exists"
    assert body["id"] == source


def test_the_list_of_sources_can_be_filtered(db, source):
    db.add_revenue_source(name="northwind-adyen", source_type="adyen", project_key="alex")
    db.add_revenue_source(name="alex-stripe", source_type="stripe", project_key="alex")
    rows = _json(_get("/api/revenue/sources?project=alex"))["rows"]
    assert len(rows) == 3
    # The list is sorted by project and name, like the list of the database.
    rows = _json(_get("/api/revenue/sources?type=stripe"))["rows"]
    assert [r["name"] for r in rows] == ["alex-stripe", "northwind-stripe"]


def test_one_source_is_answered(db, source):
    sent = _get(f"/api/revenue/sources/{source}")
    assert sent[0] == 200
    body = _json(sent)
    assert body["name"] == "northwind-stripe"
    assert body["project_key"] == "alex"


def test_a_source_that_does_not_exist_is_not_found(db):
    sent = _get("/api/revenue/sources/4242")
    assert sent[0] == 404
    assert _json(sent) == NOT_FOUND


def test_an_id_that_is_not_a_number_is_refused(db):
    sent = _get("/api/revenue/sources/northwind")
    assert sent[0] == 400
    assert _json(sent) == {"error": "bad id"}


def test_a_source_is_taken_out(db, source):
    sent = _delete(f"/api/revenue/sources/{source}")
    assert sent[0] == 200
    assert _json(sent) == {"ok": True}
    assert db.get_revenue_source(source) is None


def test_taking_out_a_source_that_is_not_there_is_not_found(db):
    sent = _delete("/api/revenue/sources/4242")
    assert sent[0] == 404
    assert _json(sent) == NOT_FOUND


def test_a_delete_takes_the_first_segment_of_the_tail(db, source):
    """The old chain ignored the rest of the tail: ".../5/anything" still took
    the source 5 out."""
    sent = _delete(f"/api/revenue/sources/{source}/northwind")
    assert sent[0] == 200
    assert db.get_revenue_source(source) is None


# ── the revenue: the check and the poll of a source ──────────────────────

def test_the_check_of_a_source_is_not_a_get(db, source):
    """The check is a POST: a GET is refused, as it always was."""
    sent = _get(f"/api/revenue/sources/{source}/test")
    assert sent[0] == 405
    assert _json(sent) == METHOD_NOT_ALLOWED


def test_the_poll_of_a_source_is_not_a_get(db, source):
    sent = _get(f"/api/revenue/sources/{source}/poll")
    assert sent[0] == 405
    assert _json(sent) == METHOD_NOT_ALLOWED


def test_the_check_of_a_source_answers(db, source, monkeypatch):
    from ops_dashboard.indexers import revenue

    monkeypatch.setattr(revenue, "test_source", lambda sid: (True, "northwind is fine"))
    sent = _post(f"/api/revenue/sources/{source}/test")
    assert sent[0] == 200
    assert _json(sent) == {"ok": True, "message": "northwind is fine"}


def test_the_poll_of_a_source_that_is_not_there_is_not_found(db):
    sent = _post("/api/revenue/sources/4242/poll")
    assert sent[0] == 404
    assert _json(sent) == NOT_FOUND


def test_the_poll_of_a_source_answers(db, source, monkeypatch):
    from ops_dashboard.indexers import revenue

    monkeypatch.setattr(revenue, "run", lambda source_name=None: {"ok": True, "source": source_name})
    sent = _post(f"/api/revenue/sources/{source}/poll")
    assert sent[0] == 200
    assert _json(sent) == {"ok": True, "source": "northwind-stripe"}


def test_an_unknown_subpath_of_a_source_is_refused(db, source):
    sent = _get(f"/api/revenue/sources/{source}/northwind")
    assert sent[0] == 404
    assert _json(sent) == UNKNOWN_SUBPATH


def test_a_post_on_a_source_itself_is_refused(db, source):
    """Only a POST on the collection adds a source."""
    sent = _post(f"/api/revenue/sources/{source}")
    assert sent[0] == 404
    assert _json(sent) == UNKNOWN_SUBPATH


# ── the revenue: the events, the totals, the margin ───────────────────────

def test_the_events_are_listed(db, source):
    db.insert_revenue_event(source_id=source, source_type="stripe", project_key="alex",
                            external_id="evt-1", event_type="payment", amount_cents=1200,
                            currency="EUR", occurred_at=1700000000)
    body = _json(_get("/api/revenue/events"))
    assert len(body["rows"]) == 1
    assert body["rows"][0]["external_id"] == "evt-1"


def test_the_events_can_be_filtered(db, source):
    db.insert_revenue_event(source_id=source, source_type="stripe", project_key="alex",
                            external_id="evt-1", event_type="payment", amount_cents=1200,
                            currency="EUR", occurred_at=1700000000)
    body = _json(_get("/api/revenue/events?project=alex"))
    assert len(body["rows"]) == 1
    body = _json(_get("/api/revenue/events?project=northwind"))
    assert body["rows"] == []


def test_the_summary_is_answered(db, source):
    db.insert_revenue_event(source_id=source, source_type="stripe", project_key="alex",
                            external_id="evt-1", event_type="payment", amount_cents=1200,
                            currency="EUR", occurred_at=1700000000)
    sent = _get("/api/revenue/summary")
    assert sent[0] == 200
    body = _json(sent)
    assert body["count"] == 1
    assert body["total_cents"] == 1200


def test_the_daily_buckets_are_answered(db, source):
    sent = _get("/api/revenue/daily")
    assert sent[0] == 200
    assert isinstance(_json(sent)["rows"], list)


def test_the_margin_ends_with_the_total(db, source):
    db.insert_revenue_event(source_id=source, source_type="stripe", project_key="alex",
                            external_id="evt-1", event_type="payment", amount_cents=1200,
                            currency="EUR", occurred_at=1700000000)
    sent = _get("/api/revenue/margin")
    assert sent[0] == 200
    rows = _json(sent)["rows"]
    assert rows[-1]["project_key"] == "TOTAL"
    assert rows[-1]["revenue_cents"] == 1200
    assert rows[-1]["margin_cents"] == 1200
    assert rows[-1]["margin_pct"] == 100.0


def test_the_margin_is_not_a_post(db):
    sent = _post("/api/revenue/margin")
    assert sent[0] == 405
    assert _json(sent) == METHOD_NOT_ALLOWED


def test_the_forecast_is_answered(db, source):
    sent = _get("/api/revenue/forecast?days=30&project=alex")
    assert sent[0] == 200
    assert "predicted_next" in _json(sent)


def test_the_cohorts_are_answered(db, source):
    sent = _get("/api/revenue/cohorts?project=alex&months=6")
    assert sent[0] == 200
    assert isinstance(_json(sent), dict)


def test_the_mock_sources_are_seeded_with_a_post(db, monkeypatch):
    from ops_dashboard.indexers import revenue as rev_idx

    monkeypatch.setattr(rev_idx, "run", lambda: {"ok": True})
    sent = _post("/api/revenue/seed-mock", {"projects": ["alex", "northwind"]})
    assert sent[0] == 200
    body = _json(sent)
    assert [c["name"] for c in body["created"]] == ["mock-alex", "mock-northwind"]
    assert body["poll"] == {"ok": True}


def test_the_mock_sources_are_not_a_get(db):
    sent = _get("/api/revenue/seed-mock")
    assert sent[0] == 405
    assert _json(sent) == METHOD_NOT_ALLOWED


# ── the GA4 properties ───────────────────────────────────────────────────

def test_the_list_of_properties_is_empty_when_there_is_nothing(db):
    assert _json(_get("/api/ga/sites")) == {"rows": []}


def test_a_property_is_added(db):
    sent = _post("/api/ga/sites", {"property_id": "properties/42", "display_name": "northwind",
                                   "project_key": "alex", "url": "https://northwind.example.com"})
    assert sent[0] == 200
    body = _json(sent)
    assert body["ok"] is True
    row = db.get_ga_site(body["id"])
    assert row["property_id"] == "properties/42"
    assert row["project_key"] == "alex"


def test_a_property_without_an_id_a_name_or_a_project_is_refused(db):
    sent = _post("/api/ga/sites", {"property_id": "properties/42"})
    assert sent[0] == 400
    assert _json(sent) == {"error": "property_id, display_name, project_key required"}


def test_the_list_of_properties_never_shows_the_credential(db, site):
    db.update_ga_site(site, service_account_json='{"type": "service_account"}')
    body = _json(_get("/api/ga/sites"))
    assert len(body["rows"]) == 1
    assert "service_account_json" not in body["rows"][0]


def test_one_property_never_shows_the_credential(db, site):
    db.update_ga_site(site, service_account_json='{"type": "service_account"}')
    sent = _get(f"/api/ga/sites/{site}")
    assert sent[0] == 200
    body = _json(sent)
    assert body["property_id"] == "properties/42"
    assert "service_account_json" not in body


def test_a_property_that_does_not_exist_is_not_found(db):
    sent = _get("/api/ga/sites/4242")
    assert sent[0] == 404
    assert _json(sent) == NOT_FOUND


def test_an_id_that_is_not_a_number_is_refused_for_a_property(db):
    sent = _get("/api/ga/sites/northwind")
    assert sent[0] == 400
    assert _json(sent) == {"error": "bad id"}


def test_a_property_is_taken_out(db, site):
    sent = _delete(f"/api/ga/sites/{site}")
    assert sent[0] == 200
    assert _json(sent) == {"ok": True}
    assert db.get_ga_site(site) is None


def test_taking_out_a_property_that_is_not_there_is_not_found(db):
    sent = _delete("/api/ga/sites/4242")
    assert sent[0] == 404
    assert _json(sent) == NOT_FOUND


def test_the_check_of_a_property_is_not_a_get(db, site):
    sent = _get(f"/api/ga/sites/{site}/test")
    assert sent[0] == 405
    assert _json(sent) == METHOD_NOT_ALLOWED


def test_the_check_of_a_property_answers(db, site, monkeypatch):
    from ops_dashboard.indexers import ga as ga_idx

    monkeypatch.setattr(ga_idx, "test_site", lambda sid: (True, "northwind is fine"))
    sent = _post(f"/api/ga/sites/{site}/test")
    assert sent[0] == 200
    assert _json(sent) == {"ok": True, "message": "northwind is fine"}


def test_the_poll_of_a_property_answers(db, site, monkeypatch):
    from ops_dashboard.indexers import ga as ga_idx

    monkeypatch.setattr(ga_idx, "run", lambda site_id=None, days=7: {"ok": True, "days": days})
    sent = _post(f"/api/ga/sites/{site}/poll?days=30")
    assert sent[0] == 200
    assert _json(sent) == {"ok": True, "days": 30}


def test_an_unknown_subpath_of_a_property_is_refused(db, site):
    sent = _get(f"/api/ga/sites/{site}/northwind")
    assert sent[0] == 404
    assert _json(sent) == UNKNOWN_SUBPATH


def test_a_post_on_a_property_itself_is_refused(db, site):
    sent = _post(f"/api/ga/sites/{site}")
    assert sent[0] == 404
    assert _json(sent) == UNKNOWN_SUBPATH


# ── the GA4 metrics ──────────────────────────────────────────────────────

def test_the_metrics_are_answered(db, site):
    db.upsert_ga_metrics_daily(site_id=site, property_id="properties/42", project_key="alex",
                                date="2026-11-01", users=10, sessions=12, page_views=30)
    sent = _get("/api/ga/metrics?project=alex")
    assert sent[0] == 200
    rows = _json(sent)["rows"]
    assert len(rows) == 1
    assert rows[0]["users"] == 10


def test_the_summary_of_the_metrics_is_answered(db, site):
    db.upsert_ga_metrics_daily(site_id=site, property_id="properties/42", project_key="alex",
                                date="2026-11-01", users=10, sessions=12, page_views=30)
    sent = _get("/api/ga/summary")
    assert sent[0] == 200
    body = _json(sent)
    assert body["totals"]["users"] == 10
    assert body["totals"]["sessions"] == 12
    assert [s["display_name"] for s in body["by_site"]] == ["northwind"]


def test_the_summary_filtered_by_a_project_fails_the_way_it_failed_before(db, site):
    """The summary filtered by a project has always been a server error.

    The query of ``db.ga_summary`` joins the metrics and the properties, and
    both have a ``project_key``: the filter is ambiguous and the database
    refuses it. The monolith raised the same error (the server answered a
    500); the move does not change that, and the bug is not fixed here.
    """
    import sqlite3

    db.upsert_ga_metrics_daily(site_id=site, property_id="properties/42", project_key="alex",
                                date="2026-11-01", users=10, sessions=12, page_views=30)
    with pytest.raises(sqlite3.OperationalError):
        _get("/api/ga/summary?project=alex")


def test_the_daily_totals_are_answered(db, site):
    db.upsert_ga_metrics_daily(site_id=site, property_id="properties/42", project_key="alex",
                                date="2026-11-01", users=10, sessions=12, page_views=30)
    sent = _get("/api/ga/daily?project=alex")
    assert sent[0] == 200
    assert isinstance(_json(sent)["rows"], list)


def test_the_forecast_of_the_metrics_is_answered(db, site):
    sent = _get("/api/ga/forecast?metric=users&days=30")
    assert sent[0] == 200
    assert isinstance(_json(sent), dict)


def test_the_forecast_of_an_unknown_metric_is_refused(db):
    """The metric is a column name: an unknown one is a client error."""
    sent = _get("/api/ga/forecast?metric=northwind")
    assert sent[0] == 400
    assert "error" in _json(sent)


def test_the_mock_properties_are_seeded_with_a_post(db, monkeypatch):
    from ops_dashboard.indexers import ga as ga_idx

    monkeypatch.setattr(ga_idx, "run", lambda days=7: {"ok": True, "days": days})
    sent = _post("/api/ga/seed-mock", {"projects": [{"key": "alex", "name": "alex",
                                                     "url": "https://alex.example.com"}]})
    assert sent[0] == 200
    body = _json(sent)
    assert body["created"][0]["property_id"] == "mock-alex"
    assert body["poll"] == {"ok": True, "days": 30}


def test_the_mock_properties_are_not_a_get(db):
    sent = _get("/api/ga/seed-mock")
    assert sent[0] == 405
    assert _json(sent) == METHOD_NOT_ALLOWED


# ── the Search Console properties ─────────────────────────────────────────

def test_the_search_console_properties_are_answered(db):
    sent = _get("/api/gsc/sites?project=alex")
    assert sent[0] == 200
    assert isinstance(_json(sent)["rows"], list)


def test_the_search_console_properties_never_show_the_credential(db):
    db.add_gsc_site("https://northwind.example.com", "northwind", "alex")
    body = _json(_get("/api/gsc/sites"))
    for row in body["rows"]:
        assert "credentials_json" not in row


def test_the_search_console_summary_is_answered(db):
    sent = _get("/api/gsc/summary?project=alex")
    assert sent[0] == 200
    assert isinstance(_json(sent), dict)


def test_the_search_console_daily_is_answered(db):
    sent = _get("/api/gsc/daily?project=alex")
    assert sent[0] == 200
    assert isinstance(_json(sent)["rows"], list)


# ── the daily digest ─────────────────────────────────────────────────────

def test_the_digest_is_built_and_answered(db, digests):
    sent = _get("/api/digest?date=2026-11-01")
    assert sent[0] == 200
    body = _json(sent)
    assert body["date"] == "2026-11-01"
    assert body["markdown"]
    assert body["path"].endswith("2026-11-01.md")


def test_a_day_that_is_not_a_day_is_refused(db, digests):
    sent = _get("/api/digest?date=northwind")
    assert sent[0] == 400
    assert _json(sent) == {"error": "bad date format (YYYY-MM-DD)"}


def test_the_digest_is_built_and_sent_with_a_post(db, digests, monkeypatch):
    from ops_dashboard.indexers import digest as digest_mod

    sent_digests = []

    def fake_send(markdown, *, target_date=None):
        sent_digests.append(target_date)
        return {"slack": {"ok": True, "configured": True}}

    monkeypatch.setattr(digest_mod, "send_digest", fake_send)
    sent = _post("/api/digest", {"date": "2026-11-01", "send": True})
    assert sent[0] == 200
    body = _json(sent)
    assert body["path"].endswith("2026-11-01.md")
    assert body["send"] == {"slack": {"ok": True, "configured": True}}
    assert len(sent_digests) == 1


def test_the_digest_is_built_but_not_sent_with_a_post(db, digests, monkeypatch):
    from ops_dashboard.indexers import digest as digest_mod

    def fake_send(markdown, *, target_date=None):
        raise AssertionError("the digest must not be sent")

    monkeypatch.setattr(digest_mod, "send_digest", fake_send)
    sent = _post("/api/digest", {"date": "2026-11-01", "send": False})
    assert sent[0] == 200
    assert _json(sent)["send"] is None


def test_the_ai_summary_of_a_day_that_is_not_a_day_is_refused(db):
    sent = _get("/api/digest/ai-summary?date=northwind")
    assert sent[0] == 400
    assert _json(sent) == {"error": "bad date format (YYYY-MM-DD)"}


def test_the_ai_summary_is_answered(db, monkeypatch):
    from ops_dashboard.indexers import ai_summary as ai_mod

    monkeypatch.setattr(ai_mod, "generate_ai_summary",
                        lambda target, provider_name=None: {"ok": True, "summary": "northwind"})
    sent = _get("/api/digest/ai-summary?date=2026-11-01")
    assert sent[0] == 200
    assert _json(sent) == {"ok": True, "summary": "northwind"}


def test_the_ai_summary_of_a_provider_that_is_not_there_is_a_503(db, monkeypatch):
    """The same answer as before: a provider that is cooling down is a 503."""
    from ops_dashboard.brain import ProviderUnavailableError
    from ops_dashboard.indexers import ai_summary as ai_mod

    def boom(target, provider_name=None):
        raise ProviderUnavailableError("northwind", "cooldown", "cooling down")

    monkeypatch.setattr(ai_mod, "generate_ai_summary", boom)
    sent = _get("/api/digest/ai-summary?date=2026-11-01")
    assert sent[0] == 503
    assert _json(sent)["error"] == "provider_unavailable"


# ── the group answers on the real server, not only on the registry ────────

@pytest.fixture()
def live_server():
    """The real dashboard, on a port of its own.

    The database is the one of the ``db`` fixture (the server reads the path
    of the database on every request), so the rows of the test are the rows
    the server sees.
    """
    import threading
    from http.server import ThreadingHTTPServer

    import ops_dashboard.server as server_mod

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server_mod.DashboardHandler)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    yield port
    httpd.shutdown()
    httpd.server_close()


def _live_get(port: int, path: str) -> tuple:
    import urllib.error
    import urllib.request

    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_the_group_answers_on_the_real_server(live_server, db, source):
    """The move is not only on the registry: the server itself answers the
    group, with the same bodies it answered before the move."""
    status, body = _live_get(live_server, "/api/revenue/sources")
    assert status == 200
    assert json.loads(body)["rows"][0]["name"] == "northwind-stripe"


def test_a_write_of_the_group_is_refused_without_a_session_on_the_real_server(live_server, db):
    """The gate of the server still answers before the group: a write from
    another machine, without a session, is refused."""
    import urllib.error
    import urllib.request

    req = urllib.request.Request(
        f"http://127.0.0.1:{live_server}/api/revenue/sources",
        data=json.dumps({"name": "northwind-stripe", "source_type": "stripe",
                         "project_key": "alex"}).encode(),
        headers={"Content-Type": "application/json",
                 "X-Forwarded-For": "203.0.113.7"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            status, body = r.status, r.read()
    except urllib.error.HTTPError as e:
        status, body = e.code, e.read()
    assert status == 401
    assert json.loads(body) == {"error": "authentication required"}


def test_an_unknown_path_of_the_group_is_a_404_on_the_real_server(live_server, db):
    """The plain 404 of the server, for a path the group does not know."""
    status, _body = _live_get(live_server, "/api/revenue/northwind")
    assert status == 404
