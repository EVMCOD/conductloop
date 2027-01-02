"""A new install can add a business, and a CEO is made for a business by name.

A walk through a clean install found that the portfolio was a dead end: it
said "No projects discovered." and offered nothing, and the only way in was
the "New CEO" form, which asked for a "project slug" in kebab-case. A CEO made
there for a new slug did not even show in the portfolio, which only read the
registry and the teams.

Now a business is added by its name (and its site, if it has one); its key is
made from the name; and the CEOs' businesses show in the portfolio.

    pytest tests/test_add_a_business.py -v
"""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from ops_dashboard import boardroom, db
from ops_dashboard import projects as projects_mod


@pytest.fixture()
def registry(tmp_path, monkeypatch):
    """An empty registry in a file of its own."""
    path = tmp_path / "projects.local.json"
    monkeypatch.setenv("OPS_PROJECTS_FILE", str(path))
    monkeypatch.delenv("CONDUCTLOOP_DEMO", raising=False)
    monkeypatch.setattr(projects_mod, "PROJECTS", [])
    return path


@pytest.fixture()
def server_url(registry, tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "ops.db")
    db.init_db()
    db.create_team("holding", "Holding")
    from ops_dashboard.server import DashboardHandler

    class _Quiet(DashboardHandler):
        def log_message(self, *_a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Quiet)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}"
    finally:
        srv.shutdown()
        srv.server_close()


def _post(url: str, body: dict) -> tuple[int, dict]:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Origin", url.split("/api/")[0])
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def _get(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=10) as resp:
        return json.loads(resp.read())


# ── the key of a business ─────────────────────────────────────────────────────


@pytest.mark.parametrize("name, key", [
    ("Acme Store", "acme-store"),
    ("  Northwind   Books ", "northwind-books"),
    ("Café Ñandú", "cafe-nandu"),
    ("Acme & Co. (EU)", "acme-co-eu"),
    ("acme-store", "acme-store"),
    ("!!!", ""),
])
def test_the_key_is_made_from_the_name(name, key):
    assert projects_mod.key_for(name) == key


def test_a_business_is_written_to_the_registry(registry):
    first = projects_mod.add_business("Acme Store")
    again = projects_mod.add_business("Acme  Store")
    assert (first.key, first.name) == ("acme-store", "Acme Store")
    assert again.key == "acme-store-2"
    saved = json.loads(registry.read_text(encoding="utf-8"))
    assert [b["key"] for b in saved] == ["acme-store", "acme-store-2"]
    assert [p.key for p in projects_mod.PROJECTS] == ["acme-store", "acme-store-2"]
    # The registry read at start-up sees the same businesses.
    assert [p.key for p in projects_mod._load_projects()] == ["acme-store", "acme-store-2"]


def test_a_business_keeps_the_ones_already_there(registry):
    registry.write_text(json.dumps([{"key": "northwind", "name": "Northwind"}]), encoding="utf-8")
    projects_mod.PROJECTS[:] = projects_mod._load_projects()
    projects_mod.add_business("Acme")
    saved = json.loads(registry.read_text(encoding="utf-8"))
    assert [b["key"] for b in saved] == ["northwind", "acme"]


@pytest.mark.parametrize("name", ["", "   ", "x" * 81])
def test_a_business_needs_a_short_name(registry, name):
    with pytest.raises(ValueError):
        projects_mod.add_business(name)
    assert not registry.exists()


def test_the_sample_data_is_never_changed(registry, monkeypatch):
    monkeypatch.setenv("CONDUCTLOOP_DEMO", "1")
    with pytest.raises(ValueError):
        projects_mod.add_business("Acme")
    assert not registry.exists()


# ── the API and the portfolio ─────────────────────────────────────────────────


def test_a_business_added_shows_in_the_portfolio_with_its_site(server_url):
    status, body = _post(server_url + "/api/boardroom/businesses", {"name": "Acme Store", "site": "acme.test"})
    assert status == 200, body
    assert body["business"] == {"key": "acme-store", "name": "Acme Store", "site": "https://acme.test"}
    rows = {p["key"]: p for p in _get(server_url + "/api/boardroom/portfolio")["projects"]}
    assert rows["acme-store"]["name"] == "Acme Store"
    assert rows["acme-store"]["site"] == "acme.test"


@pytest.mark.parametrize("body", [
    {"name": ""},
    {"name": "Acme", "site": "not a site"},
    {"name": "Acme", "site": "ftp://acme.test"},
    {"name": "Acme", "site": "https://" + "a" * 300 + ".test"},
])
def test_a_bad_business_is_refused_and_nothing_is_written(server_url, registry, body):
    status, answer = _post(server_url + "/api/boardroom/businesses", body)
    assert status == 400, answer
    assert answer.get("error")
    assert not registry.exists()


def test_a_ceo_made_for_a_new_business_shows_in_the_portfolio(server_url):
    """Before, a CEO made for a key in neither the registry nor the teams
    vanished from the portfolio."""
    boardroom.create_ceo(name="Northwind CEO", project_slug="northwind", persona_summary="runs it")
    rows = {p["key"]: p for p in _get(server_url + "/api/boardroom/portfolio")["projects"]}
    assert "northwind" in rows
    assert rows["northwind"]["ceo"]["name"] == "Northwind CEO"
