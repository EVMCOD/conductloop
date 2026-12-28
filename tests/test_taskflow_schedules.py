"""Tests for Scheduled / Recurring TaskFlows (task #285)."""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from ops_dashboard import db, migrations, taskflows
from ops_dashboard.server import DashboardHandler

WEB = Path(__file__).resolve().parents[1] / "ops_dashboard" / "web"


@pytest.fixture()
def isolated_db(tmp_path, monkeypatch):
    db_path = tmp_path / "ops.db"
    monkeypatch.setattr(db, "DB_PATH", db_path)
    db.init_db()
    return db_path


@pytest.fixture()
def server_url(isolated_db):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), DashboardHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        srv.shutdown()
        srv.server_close()


def _req(url: str, method: str = "GET", body: bytes | None = None):
    req = urllib.request.Request(url, data=body, method=method)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8", errors="replace")
        try:
            return err.code, json.loads(raw)
        except Exception:
            return err.code, {"raw": raw}


def test_migration_68_creates_taskflow_schedules(isolated_db):
    versions = [m[0] for m in migrations.MIGRATIONS]
    assert 68 in versions
    with db.db() as conn:
        row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='taskflow_schedules'"
        ).fetchone()
        assert row is not None


def test_schedule_crud_helpers(isolated_db):
    tpl = taskflows.list_taskflows()[0]
    assert taskflows.list_schedules() == []
    created = taskflows.create_schedule(tpl.id, "daily", hour_utc=9, custom_note="Morning check")
    assert created["template_id"] == tpl.id
    assert created["cadence"] == "daily"
    assert created["hour_utc"] == 9
    assert created["enabled"] is True

    items = taskflows.list_schedules()
    assert len(items) == 1

    updated = taskflows.update_schedule(created["id"], enabled=False, cadence="weekly", hour_utc=14)
    assert updated is not None
    assert updated["enabled"] is False
    assert updated["cadence"] == "weekly"
    assert updated["hour_utc"] == 14

    assert taskflows.delete_schedule(created["id"]) is True
    assert taskflows.delete_schedule(created["id"]) is False
    assert taskflows.list_schedules() == []


def test_http_crud_and_zero500(server_url):
    tpl_id = taskflows.list_taskflows()[0].id
    st, data = _req(server_url + "/api/taskflows/schedules")
    assert st == 200
    assert data["ok"] is True
    assert data["schedules"] == []
    assert "daily" in data["cadences"]

    st, created = _req(
        server_url + "/api/taskflows/schedules",
        method="POST",
        body=json.dumps({"template_id": tpl_id, "cadence": "weekdays", "hour_utc": 7}).encode(),
    )
    assert st == 201
    sid = created["schedule"]["id"]

    st, patched = _req(
        f"{server_url}/api/taskflows/schedules/{sid}",
        method="PATCH",
        body=json.dumps({"enabled": False}).encode(),
    )
    assert st == 200
    assert patched["schedule"]["enabled"] is False

    # Zero-500 hostile inputs
    for raw in [b"{bad json", b"[]", b"null", b'{"template_id": "unknown-xyz", "cadence": "daily"}',
                json.dumps({"template_id": tpl_id, "cadence": "monthly"}).encode(),
                json.dumps({"template_id": tpl_id, "cadence": "daily", "hour_utc": 99}).encode(),
                json.dumps({"template_id": tpl_id, "cadence": "daily", "hour_utc": True}).encode()]:
        code, body = _req(server_url + "/api/taskflows/schedules", method="POST", body=raw)
        assert code in (400, 404)
        assert body.get("ok") is False

    for bad_id in ("abc", "999999", "-1"):
        code, body = _req(f"{server_url}/api/taskflows/schedules/{bad_id}", method="PATCH",
                          body=b'{"enabled": true}')
        assert code == 404
        assert body.get("ok") is False
        code, body = _req(f"{server_url}/api/taskflows/schedules/{bad_id}", method="DELETE")
        assert code == 404
        assert body.get("ok") is False

    st, deleted = _req(f"{server_url}/api/taskflows/schedules/{sid}", method="DELETE")
    assert st == 200
    assert deleted["deleted"] is True


def test_ui_and_i18n_parity():
    html = (WEB / "workflows.html").read_text(encoding="utf-8")
    js = (WEB / "workflows.js").read_text(encoding="utf-8")
    assert 'id="tf-sched-form"' in html
    assert 'id="tf-sched-list"' in html
    assert "/api/taskflows/schedules" in js
    en = json.loads((WEB / "i18n" / "workflows.en.json").read_text(encoding="utf-8"))["workflows"]
    es = json.loads((WEB / "i18n" / "workflows.es.json").read_text(encoding="utf-8"))["workflows"]
    assert set(en.keys()) == set(es.keys())
    assert "tf_sched_title" in en
