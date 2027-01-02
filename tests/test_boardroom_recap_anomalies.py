"""The daily recap of the Boardroom carries the anomalies of the detector.

Before this step the recap answered with an empty list of anomalies, so a
drop of traffic never reached the Boardroom: the detector found it and the
daily brief threw it away. The recap now carries the anomalies of severity
high and medium, and its static synthesis names them.

The business in the fixtures is fictional (acme): no real business is
written here.
"""
from __future__ import annotations

import pytest

from ops_dashboard import boardroom
from ops_dashboard import db as dbmod


@pytest.fixture()
def recap_db(tmp_path, monkeypatch):
    """An isolated database for the recap: it never touches the real one."""
    monkeypatch.setattr(dbmod, "DB_PATH", tmp_path / "recap.db")
    dbmod.init_db()
    return None


def test_the_recap_carries_high_and_medium_anomalies(recap_db, monkeypatch):
    """The drop of the traffic (high) and the warning (medium) reach the
    recap; the mere information (info) does not."""
    from ops_dashboard.indexers import anomalies

    found = [
        dict(kind="k1", severity="high", project="acme",
             message="Acme Shop GA users ↓ -60%"),
        dict(kind="k2", severity="medium", project="acme", message="m2"),
        dict(kind="k3", severity="info", project="all", message="m3"),
    ]
    monkeypatch.setattr(anomalies, "detect_recent_anomalies",
                        lambda: dict(anomalies=found))
    payload = boardroom._recap_payload()
    assert [a["kind"] for a in payload["anomalies"]] == ["k1", "k2"]
    assert payload["anomalies"][0]["message"] == "Acme Shop GA users ↓ -60%"
    assert payload["anomalies"][0]["severity"] == "high"


def test_the_recap_loads_when_the_detector_fails(recap_db, monkeypatch):
    """A broken detector must not break the recap: it loads without anomalies."""
    from ops_dashboard.indexers import anomalies

    def _boom():
        raise RuntimeError("boom")

    monkeypatch.setattr(anomalies, "detect_recent_anomalies", _boom)
    assert boardroom._recap_payload()["anomalies"] == []


def test_the_static_synthesis_names_the_anomalies():
    """The synthesis of the recap names the anomalies it carries."""
    one = dict(kind="k1", severity="high", message="Acme Shop GA users ↓ -60%")
    payload = dict(ceos=[], recent_messages=[], projects=[], anomalies=[one])
    text = boardroom._static_synthesis(payload)
    assert "Acme Shop GA users ↓ -60%" in text
    assert "1 anomaly" in text

    quiet = dict(ceos=[], recent_messages=[], projects=[], anomalies=[])
    assert "anomal" not in boardroom._static_synthesis(quiet)
