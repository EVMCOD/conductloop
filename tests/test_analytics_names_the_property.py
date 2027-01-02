"""A failed property must be named in the panel of the jobs (task #174).

The daily poll of the traffic reads several properties of Search Console and
several of GA4. One of them that the credentials cannot read (a property
that was never shared with the service account of the poll) used to make
the whole job fail with the raw answer of the API — the whole URL of the
call, with the answer inside it — and the panel said nothing about which
property was missing.

The other properties were polled and their numbers were written: the job
failed for one of seven, and it said so for all seven.

The reason of a failed property now names the property and says what a
person can do about it.

    pytest tests/test_analytics_names_the_property.py -v
"""
from __future__ import annotations

import httpx


class _Boom(Exception):
    """An error that carries the answer of the API, like httpx does."""

    def __init__(self, status: int, url: str = ""):
        super().__init__(f"Client error '{status} Forbidden' for url '{url}'")
        self.response = httpx.Response(status, request=httpx.Request("GET", url or "https://x"))


def test_the_search_console_failure_names_the_property():
    """The property, and what a person can do about it."""
    from ops_dashboard.indexers import gsc

    src = gsc.GSCSource({"site_url": "sc-domain:northwind.test",
                         "display_name": "northwind",
                         "credentials_json": "{}"})
    reason = src._failure(_Boom(403, "https://searchconsole.googleapis.com/webmasters/v3/"
                                     "sites/sc-domain%3Anorthwind.test/searchAnalytics/query"))
    assert reason.startswith("northwind:")
    assert "403" in reason
    # The address of the endpoint is not what the panel needs.
    assert "searchconsole.googleapis.com" not in reason
    # And it says what can be done about it.
    assert "cannot read" in reason


def test_the_search_console_failure_of_another_kind_names_the_property():
    """A 404 is not a permissions problem: the reason says what it is."""
    from ops_dashboard.indexers import gsc

    src = gsc.GSCSource({"site_url": "sc-domain:acme.example",
                         "display_name": "ACME",
                         "credentials_json": "{}"})
    reason = src._failure(_Boom(404))
    assert reason.startswith("ACME:")
    assert "404" in reason
    assert "cannot read" not in reason


def test_the_ga_failure_names_the_property():
    """The same for GA4."""
    from ops_dashboard.indexers import ga

    src = ga.GA4Source({"id": 1, "property_id": "123", "display_name": "northwind",
                        "service_account_json": "{}"}, {})
    reason = src._failure(RuntimeError(
        "HTTP 403: PERMISSION_DENIED User does not have sufficient permissions"))
    assert reason.startswith("northwind:")
    assert "cannot read" in reason


def test_the_job_of_the_app_names_the_property_that_failed(monkeypatch):
    """The job of the scheduler says which property is missing, and the
    numbers of the others were written."""
    from ops_dashboard import scheduler
    from ops_dashboard.indexers import ga as ga_idx
    from ops_dashboard.indexers import gsc as gsc_idx

    monkeypatch.setattr(ga_idx, "run", lambda days=3: {
        "sites": 2, "fetched": 4, "upserted": 4,
        "results": [{"site": "ACME", "ok": True},
                    {"site": "northwind", "ok": False,
                     "error": "northwind: the credentials cannot read this property"}]})
    monkeypatch.setattr(gsc_idx, "poll_all", lambda days=7: [
        {"site": "ACME", "ok": True, "fetched": 3, "upserted": 3},
        {"site": "northwind", "ok": False, "fetched": 0, "upserted": 0,
         "error": "northwind: HTTP 403 — these credentials cannot read this property"}])

    fn = next(fn for _name, _cron, fn in scheduler._system_jobs()
              if _name == "analytics_poll")
    result = fn()
    # The failed property is named, and so is the reason.
    assert any("northwind" in e for e in result["ga"]["errors"])
    assert any("northwind" in e for e in result["gsc"]["errors"])
    # The other properties were polled.
    assert result["gsc"]["sites"] == 2
    assert result["gsc"]["fetched"] == 3
