"""The analytics routes over the wire (task #134).

One group lives in ``ops_dashboard/routes_analytics.py``, on the shared route
registry: ``/api/revenue/*`` (the sources, the events, the totals, the
margin, the forecast, the cohorts), ``/api/ga/*`` (the GA4 properties and
their metrics), ``/api/gsc/*`` (the Search Console properties) and
``/api/digest*`` (the daily digest and its AI summary).

Every route of the group is asked here over HTTP — the real handler on an
ephemeral port — with the bodies a request can carry: the good ones, the
empty ones, the broken ones (a body that is not JSON, a body that is not an
object, a number where a number does not belong) and the ids that are not
there. Every answer must be a status of its own (200, 400, 404), never a
500 with the traceback of the server: the analytics page asks these answers
on every visit.

The engine of these tests stays on this machine: no provider, no key, no
network and no credit are ever spent here. The people in the fixtures are
fictional on purpose (``alex``, ``northwind``): no name of the team is used
here.
"""
from __future__ import annotations

import json
import socket
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest
from fake_home import fake_home

# The routes of the module, as they are registered on the shared registry.
ANALYTICS_ROUTES = (
    # the revenue: the sources, the events, the totals, the margin
    ("GET", "/api/revenue/sources"), ("POST", "/api/revenue/sources"),
    ("GET", "/api/revenue/sources/<rest...>"), ("POST", "/api/revenue/sources/<rest...>"),
    ("DELETE", "/api/revenue/sources/<rest...>"),
    ("GET", "/api/revenue/events"), ("GET", "/api/revenue/summary"), ("GET", "/api/revenue/daily"),
    ("GET", "/api/revenue/margin"), ("POST", "/api/revenue/margin"),
    ("GET", "/api/revenue/forecast"), ("GET", "/api/revenue/cohorts"),
    ("GET", "/api/revenue/seed-mock"), ("POST", "/api/revenue/seed-mock"),
    # the GA4 properties and their metrics
    ("GET", "/api/ga/sites"), ("POST", "/api/ga/sites"),
    ("GET", "/api/ga/sites/<rest...>"), ("POST", "/api/ga/sites/<rest...>"),
    ("DELETE", "/api/ga/sites/<rest...>"),
    ("GET", "/api/ga/metrics"), ("GET", "/api/ga/summary"), ("GET", "/api/ga/daily"),
    ("GET", "/api/ga/forecast"), ("GET", "/api/ga/seed-mock"), ("POST", "/api/ga/seed-mock"),
    # the Search Console properties
    ("GET", "/api/gsc/sites"), ("GET", "/api/gsc/summary"), ("GET", "/api/gsc/daily"),
    # the daily digest
    ("GET", "/api/digest"), ("POST", "/api/digest"), ("GET", "/api/digest/ai-summary"),
)

# What a broken answer looks like in the body of the server.
_ERROR_MARKERS = ("Traceback (most recent call last)", "internal server error")

ALEX = "alex"
NORTHWIND = "northwind"          # the names that are not there
MISSING = 4242                    # the id that is not there
HUGE = "99999999999999999999"     # the id no row can ever have


def _b(**fields) -> bytes:
    """The body of a request, as it goes on the wire."""
    return json.dumps(fields).encode()


def _req(base: str, path: str, method: str = "GET", *, raw: bytes | None = None,
         headers: dict | None = None):
    """(status, the body, the content type) of a request.

    A 400, a 404 or a 500 is a status and not an exception: the tests are
    about them. ``raw`` is the body of the request as it goes on the wire.
    """
    req = urllib.request.Request(f"{base}{path}", data=raw, method=method)
    if raw is not None:
        req.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read(), r.headers.get("Content-Type")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type")


@pytest.fixture()
def server(tmp_path, monkeypatch):
    """The real handler on an ephemeral port, on a throwaway machine: its own
    database, its own secrets and its own digests. The keychain of the
    machine that runs the test is never touched."""
    from ops_dashboard import db as _db
    from ops_dashboard.indexers import ai_summary as ai_mod
    from ops_dashboard.indexers import digest as digest_mod
    from ops_dashboard.server import DashboardHandler

    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "analytics.db")
    _db.init_db()
    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OPS_SECRETS_DIR", str(tmp_path / "secrets"))
    monkeypatch.setenv("OPS_DISABLE_KEYCHAIN", "1")
    fake_home(monkeypatch, tmp_path / "home")
    (tmp_path / "home").mkdir()
    # The digest of the test is written in the folder of the test, and it is
    # never sent to a channel: the webhook of the machine is not ours.
    digests = tmp_path / "digests"
    digests.mkdir()
    monkeypatch.setattr(digest_mod, "DIGEST_DIR", digests)
    monkeypatch.setattr(digest_mod, "send_digest",
                        lambda markdown, *, target_date=None: {"slack": {"ok": True}})
    # The AI summary of the test is written by the test: no provider, no key.
    monkeypatch.setattr(ai_mod, "generate_ai_summary",
                        lambda target=None, provider_name=None: {"ok": True, "summary": NORTHWIND})
    # One source of revenue and one GA4 property: their ids are the 1 of the
    # tests (the database of the test is empty before them).
    _db.add_revenue_source(name="northwind-mock", source_type="mock",
                            project_key=ALEX, currency="EUR")
    _db.add_ga_site(property_id="properties/42", display_name=NORTHWIND,
                    project_key=ALEX, url="https://northwind.example.com")
    servers: list[ThreadingHTTPServer] = []

    def start() -> str:
        class Handler(DashboardHandler):
            def log_message(self, *args):
                pass

        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        httpd.daemon_threads = True
        servers.append(httpd)
        threading.Thread(target=httpd.serve_forever, kwargs=dict(poll_interval=0.02),
                         daemon=True).start()
        return "http://127.0.0.1:" + str(port)

    yield start
    for httpd in servers:
        httpd.shutdown()


# ── the group is registered, and it keeps the gate of the server ─────────

def test_the_analytics_routes_are_registered():
    """The group lives on the shared registry."""
    from ops_dashboard import routes_meta  # noqa: F401  (registers the routes)
    from ops_dashboard.routing import router

    registered = set(router.registered())
    for method, path in ANALYTICS_ROUTES:
        assert (method, path) in registered, (method, path)


def test_a_write_from_another_machine_is_refused(server):
    """The gate of the server answers before the group: a write from another
    machine, without a session, is refused."""
    st, body, _ = _req(server(), "/api/revenue/sources", "POST",
                        raw=_b(name="northwind-adyen", source_type="mock", project_key=ALEX),
                        headers={"X-Forwarded-For": "203.0.113.7"})
    assert st == 401
    assert json.loads(body)["error"] == "authentication required"


# ── the sweep: every route of the group, with every body ──────────────────

# Every route of the group with the bodies a request can carry: the good ones,
# the empty ones, the broken ones and the ids that are not there. The answer
# of each of them is a status of its own, never the traceback of the server.
SWEEP = (
    ("the sources", "GET", "/api/revenue/sources", None, 200, None),
    ("the sources with their filters", "GET", "/api/revenue/sources?project=alex&type=mock&enabled_only=1", None, 200, None),
    ("one source", "GET", "/api/revenue/sources/1", None, 200, None),
    ("a source whose id is not a number", "GET", "/api/revenue/sources/northwind", None, 400, "bad id"),
    ("a source whose id is too big", "GET", f"/api/revenue/sources/{HUGE}", None, 400, "bad id"),
    ("a source that is not there", "GET", f"/api/revenue/sources/{MISSING}", None, 404, "not found"),
    ("the check of a source is not a get", "GET", "/api/revenue/sources/1/test", None, 405, "method not allowed"),
    ("the poll of a source is not a get", "GET", "/api/revenue/sources/1/poll", None, 405, "method not allowed"),
    ("an unknown tail of a source", "GET", "/api/revenue/sources/1/northwind", None, 404, "unknown subpath"),
    ("a source without a name a type or a project", "POST", "/api/revenue/sources", _b(), 400, "name, source_type, project_key required"),
    ("a source with a body that is not JSON", "POST", "/api/revenue/sources", b"{not json", 400, "body must be a valid JSON object"),
    ("a source with a body that is not an object", "POST", "/api/revenue/sources", b"[1, 2]", 400, "body must be a JSON object"),
    ("a source whose name is not a name", "POST", "/api/revenue/sources", _b(name=[1], source_type="mock", project_key="alex"), 400, "name, source_type, project_key required"),
    ("a source with a connection that is not a number", "POST", "/api/revenue/sources", _b(name="northwind-adyen", source_type="mock", project_key="alex", connection_id="abc"), 400, "connection_id must be a number"),
    ("a source with a connection that is not there", "POST", "/api/revenue/sources", _b(name="northwind-adyen", source_type="mock", project_key="alex", connection_id=MISSING), 400, "the source could not be added"),
    ("the check of a source", "POST", "/api/revenue/sources/1/test", None, 200, None),
    ("the check of a source that is not there", "POST", f"/api/revenue/sources/{MISSING}/test", None, 200, None),
    ("the poll of a source that is not there", "POST", f"/api/revenue/sources/{MISSING}/poll", None, 404, "not found"),
    ("the poll of a source", "POST", "/api/revenue/sources/1/poll", None, 200, None),
    ("an unknown tail of a source, on a post", "POST", "/api/revenue/sources/1/northwind", None, 404, "unknown subpath"),
    ("a post on a source itself", "POST", "/api/revenue/sources/1", None, 404, "unknown subpath"),
    ("a source is taken out", "DELETE", "/api/revenue/sources/1", None, 200, None),
    ("a source that is not there is not taken out", "DELETE", f"/api/revenue/sources/{MISSING}", None, 404, "not found"),
    ("a source whose id is not a number is not taken out", "DELETE", "/api/revenue/sources/northwind", None, 400, "bad id"),
    ("the events", "GET", "/api/revenue/events?project=alex&limit=10", None, 200, None),
    ("the events with filters that are not numbers", "GET", "/api/revenue/events?limit=northwind&since=northwind", None, 200, None),
    ("the summary", "GET", "/api/revenue/summary", None, 200, None),
    ("the daily buckets", "GET", "/api/revenue/daily", None, 200, None),
    ("the margin", "GET", "/api/revenue/margin", None, 200, None),
    ("the margin is not a post", "POST", "/api/revenue/margin", _b(), 405, "method not allowed"),
    ("the forecast", "GET", "/api/revenue/forecast?days=30&project=alex", None, 200, None),
    ("the forecast with days that are not a number", "GET", "/api/revenue/forecast?days=northwind", None, 200, None),
    ("the cohorts", "GET", "/api/revenue/cohorts?project=alex&months=6", None, 200, None),
    ("the mock sources are not a get", "GET", "/api/revenue/seed-mock", None, 405, "method not allowed"),
    ("the mock sources are seeded", "POST", "/api/revenue/seed-mock", _b(projects=["alex"]), 200, None),
    ("the mock sources with projects that are not a list", "POST", "/api/revenue/seed-mock", _b(projects="alex"), 400, "projects must be a list of names"),
    ("the properties", "GET", "/api/ga/sites", None, 200, None),
    ("the properties with their filters", "GET", "/api/ga/sites?project=alex&enabled_only=1", None, 200, None),
    ("one property", "GET", "/api/ga/sites/1", None, 200, None),
    ("a property whose id is not a number", "GET", "/api/ga/sites/northwind", None, 400, "bad id"),
    ("a property that is not there", "GET", f"/api/ga/sites/{MISSING}", None, 404, "not found"),
    ("the check of a property is not a get", "GET", "/api/ga/sites/1/test", None, 405, "method not allowed"),
    ("the poll of a property is not a get", "GET", "/api/ga/sites/1/poll", None, 405, "method not allowed"),
    ("an unknown tail of a property", "GET", "/api/ga/sites/1/northwind", None, 404, "unknown subpath"),
    ("a property without an id a name or a project", "POST", "/api/ga/sites", _b(), 400, "property_id, display_name, project_key required"),
    ("a property with a body that is not an object", "POST", "/api/ga/sites", b"[1, 2]", 400, "body must be a JSON object"),
    ("a property with a body that is not JSON", "POST", "/api/ga/sites", b"{not json", 400, "body must be a valid JSON object"),
    ("the check of a property", "POST", "/api/ga/sites/1/test", None, 200, None),
    ("the check of a property that is not there", "POST", f"/api/ga/sites/{MISSING}/test", None, 200, None),
    ("the poll of a property that is not there", "POST", f"/api/ga/sites/{MISSING}/poll", None, 404, "not found"),
    ("the poll of a property", "POST", "/api/ga/sites/1/poll", None, 200, None),
    ("an unknown tail of a property, on a post", "POST", "/api/ga/sites/1/northwind", None, 404, "unknown subpath"),
    ("a property is taken out", "DELETE", "/api/ga/sites/1", None, 200, None),
    ("a property that is not there is not taken out", "DELETE", f"/api/ga/sites/{MISSING}", None, 404, "not found"),
    ("the metrics", "GET", "/api/ga/metrics?project=alex&limit=10", None, 200, None),
    ("the metrics with filters that are not numbers", "GET", "/api/ga/metrics?site=northwind&limit=northwind", None, 200, None),
    ("the summary of the metrics", "GET", "/api/ga/summary", None, 200, None),
    ("the summary of the metrics of a project", "GET", "/api/ga/summary?project=alex", None, 200, None),
    ("the daily totals", "GET", "/api/ga/daily?project=alex", None, 200, None),
    ("the forecast of a metric", "GET", "/api/ga/forecast?metric=users&days=30", None, 200, None),
    ("the forecast of a metric that is not one", "GET", "/api/ga/forecast?metric=northwind", None, 400, "metric must be one of: users, new_users, sessions, page_views, events"),
    ("the mock properties are not a get", "GET", "/api/ga/seed-mock", None, 405, "method not allowed"),
    ("the mock properties are seeded", "POST", "/api/ga/seed-mock", _b(projects=["alex"]), 200, None),
    ("the mock properties with days that are not a number", "POST", "/api/ga/seed-mock", _b(days="northwind"), 400, "days must be a number"),
    ("the mock properties with projects that are not a list", "POST", "/api/ga/seed-mock", _b(projects="alex"), 400, "projects must be a list"),
    ("the search console properties", "GET", "/api/gsc/sites", None, 200, None),
    ("the summary of the search console", "GET", "/api/gsc/summary?project=alex", None, 200, None),
    ("the daily rows of the search console", "GET", "/api/gsc/daily?project=alex", None, 200, None),
    ("the daily rows of a site that is not a number", "GET", "/api/gsc/daily?site=northwind", None, 200, None),
    ("the digest of a day", "GET", "/api/digest?date=2026-11-01", None, 200, None),
    ("a day that is not a day", "GET", "/api/digest?date=northwind", None, 400, "bad date format (YYYY-MM-DD)"),
    ("the digest is built and sent", "POST", "/api/digest", _b(date="2026-11-01", send=True), 200, None),
    ("a day that is not a day, on a post", "POST", "/api/digest", _b(date="northwind"), 400, "bad date format (YYYY-MM-DD)"),
    ("the digest with a body that is not an object", "POST", "/api/digest", b"[1, 2]", 400, "body must be a JSON object"),
    ("the ai summary of a day", "GET", "/api/digest/ai-summary?date=2026-11-01", None, 200, None),
    ("the ai summary of a day that is not a day", "GET", "/api/digest/ai-summary?date=northwind", None, 400, "bad date format (YYYY-MM-DD)"),
)


@pytest.mark.parametrize("label,method,path,raw,status,error", SWEEP,
                         ids=[s[0] for s in SWEEP])
def test_no_route_of_the_group_answers_with_a_server_error(server, label, method, path,
                                                            raw, status, error):
    """Every route of the group answers with a status and never with the
    traceback of the server: a 500 in the group is a broken page of the
    analytics, and the analytics page asks for these answers on every visit."""
    st, body, ctype = _req(server(), path, method=method, raw=raw)
    text = body.decode("utf-8", "replace")
    assert st == status, f"{method} {path} ({label}) answered {st}: {text[:300]}"
    assert not any(m in text for m in _ERROR_MARKERS), f"{method} {path} ({label}) leaked a traceback"
    assert ctype is not None, f"{method} {path} ({label}) answered without a content type"
    assert "json" in ctype, f"{method} {path} ({label}) answered {ctype}"
    data = json.loads(text)
    assert data is not None, f"{method} {path} ({label}) answered {text[:300]}"
    if error is not None:
        assert data.get("error") == error, f"{method} {path} ({label}) answered {text[:300]}"


# ── the answers the group gives, on the good bodies ──────────────────────

def test_a_source_is_added_and_listed(server):
    """A source of revenue is added, and the list shows it."""
    st, body, _ = _req(server(), "/api/revenue/sources", "POST",
                        raw=_b(name="northwind-adyen", source_type="mock",
                               project_key=ALEX, currency="eur"))
    assert st == 200, body
    assert json.loads(body)["ok"] is True
    st, body, _ = _req(server(), "/api/revenue/sources")
    rows = json.loads(body)["rows"]
    assert [r["name"] for r in rows] == ["northwind-adyen", "northwind-mock"]
    assert rows[0]["currency"] == "EUR"


def test_the_credential_of_a_property_never_comes_back(server):
    """The credential of a GA4 property lives in the secrets store, not in
    the answer of the API."""
    st, body, _ = _req(server(), "/api/ga/sites", "POST",
                        raw=_b(property_id="properties/99", display_name=NORTHWIND,
                               project_key=ALEX,
                               service_account_json='{"type": "service_account"}'))
    assert st == 200, body
    st, body, _ = _req(server(), "/api/ga/sites")
    rows = json.loads(body)["rows"]
    assert len(rows) == 2
    for row in rows:
        assert "service_account_json" not in row


def test_the_margin_ends_with_the_total(server):
    """The margin of the projects ends with the grand total."""
    from ops_dashboard import db as _db

    _db.insert_revenue_event(source_id=1, source_type="mock", project_key=ALEX,
                              external_id="evt-1", event_type="payment", amount_cents=1200,
                              currency="EUR", occurred_at=1700000000)
    st, body, _ = _req(server(), "/api/revenue/margin")
    assert st == 200
    rows = json.loads(body)["rows"]
    assert rows[-1]["project_key"] == "TOTAL"
    assert rows[-1]["revenue_cents"] == 1200
    assert rows[-1]["margin_cents"] == 1200
    assert rows[-1]["margin_pct"] == 100.0


def test_the_digest_is_built_in_the_folder_of_the_test(server):
    """The digest of the test is written in the folder of the test, never in
    the data folder of the machine that runs it."""
    st, body, _ = _req(server(), "/api/digest?date=2026-11-01")
    assert st == 200, body
    payload = json.loads(body)
    assert payload["date"] == "2026-11-01"
    assert payload["markdown"]
    assert payload["path"].endswith("2026-11-01.md")


def test_a_provider_that_is_cooling_down_is_a_503(server, monkeypatch):
    """A provider that is cooling down is a 503 with the shape the UI knows."""
    from ops_dashboard.brain import ProviderUnavailableError
    from ops_dashboard.indexers import ai_summary as ai_mod

    def boom(target=None, provider_name=None):
        raise ProviderUnavailableError(NORTHWIND, "cooldown", "cooling down")

    monkeypatch.setattr(ai_mod, "generate_ai_summary", boom)
    st, body, _ = _req(server(), "/api/digest/ai-summary?date=2026-11-01")
    assert st == 503
    assert json.loads(body)["error"] == "provider_unavailable"


def test_a_failure_nobody_expected_is_not_a_500(server, monkeypatch):
    """A database that cannot be read stays in the log of the server: the
    client gets a clean answer, never the traceback."""
    from ops_dashboard import db as _db

    def boom(*args, **kwargs):
        raise RuntimeError("the database is not there")

    monkeypatch.setattr(_db, "list_revenue_sources", boom)
    st, body, ctype = _req(server(), "/api/revenue/sources")
    assert st == 503, body
    assert "json" in ctype
    assert json.loads(body)["error"] == "unavailable"
    assert "Traceback" not in body.decode("utf-8", "replace")
