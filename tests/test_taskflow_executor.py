"""The executor of the TaskFlows: the queue, the schedules and the tick.

Task #286 closes the autonomous loop of the playbooks: until now a run
was a record of a click and nothing more. Now the runs are really
executed.

What is checked here:

* **the lifecycle of a run** — a queued run is taken, marked as running,
  executed, and marked as completed (with what it said) or as failed
  (with the reason why not). A run that cannot be executed is never a
  crash of the server, and never a run that says it worked when it did
  not;
* **the cadence of the schedules** — hourly, daily, weekdays and weekly
  fire in their own window, and never twice in it;
* **the tick of the scheduler** — it fires the schedules that are due and
  works on the queue, and a failure in there never stops the tick;
* **the API** — ``POST /api/taskflows/tick`` runs a cycle on demand, and
  it never answers with a 500;
* **the page** — the state of a run, the preview of what it said, and the
  one click that processes the queue, with no inline code at all and the
  same words in the two languages.

    pytest tests/test_taskflow_executor.py -q
"""
from __future__ import annotations

import json
import re
import threading
import urllib.error
import urllib.request
from datetime import UTC, datetime
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from ops_dashboard import db, migrations, taskflows
from ops_dashboard.server import DashboardHandler

WEB = Path(__file__).resolve().parents[1] / "ops_dashboard" / "web"
I18N = WEB / "i18n"

# The days of the cadence: Monday, Friday and Saturday of a known week
# (2026-01-05 is a Monday), and the Monday of the next one.
MONDAY = (2026, 1, 5)
FRIDAY = (2026, 1, 9)
SATURDAY = (2026, 1, 10)
NEXT_MONDAY = (2026, 1, 12)


def ts(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> int:
    """A moment in UTC, in seconds since the epoch."""
    return int(datetime(year, month, day, hour, minute, tzinfo=UTC).timestamp())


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
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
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
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8", errors="replace")
        try:
            return err.code, json.loads(raw)
        except Exception:
            return err.code, {"raw": raw}


def _template():
    return taskflows.list_taskflows()[0]


# ── the migration of the lifecycle ──────────────────────────────────────────

def test_the_migration_of_the_lifecycle_adds_the_columns(isolated_db):
    versions = [m[0] for m in migrations.MIGRATIONS]
    assert 69 in versions
    with db.db() as conn:
        columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(taskflow_runs)")}
    for name in ("output_summary", "error_message", "started_at", "finished_at"):
        assert name in columns


def test_the_migration_of_the_lifecycle_is_idempotent(isolated_db):
    """A migration that runs twice does not fail: the columns are there."""
    with db.db() as conn:
        migrations.run_migrations(conn)
        columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(taskflow_runs)")}
    assert "output_summary" in columns


# ── the lifecycle of a run ──────────────────────────────────────────────────

def test_a_queued_run_is_executed_and_marked_as_completed(isolated_db):
    run = taskflows.create_run(_template())
    out = taskflows.execute_queued_runs(runner_fn=lambda prompt, row: "the diff is green")
    assert len(out) == 1
    assert out[0]["run_id"] == run["run_id"]
    assert out[0]["status"] == taskflows.COMPLETED
    assert out[0]["output_summary"] == "the diff is green"
    assert out[0]["error_message"] == ""

    row = taskflows.list_runs()[0]
    assert row["status"] == "completed"
    assert row["output_summary"] == "the diff is green"
    assert row["started_at"] > 0
    assert row["finished_at"] >= row["started_at"]


def test_a_runner_that_raises_marks_the_run_as_failed(isolated_db):
    def boom(prompt, row):
        raise RuntimeError("the provider exploded")

    taskflows.create_run(_template())
    out = taskflows.execute_queued_runs(runner_fn=boom)
    assert out[0]["status"] == taskflows.FAILED
    assert "the provider exploded" in out[0]["error_message"]
    row = taskflows.list_runs()[0]
    assert row["status"] == "failed"
    assert "the provider exploded" in row["error_message"]
    assert row["finished_at"] > 0


def test_a_runner_that_only_wants_the_prompt_is_called_with_it(isolated_db):
    taskflows.create_run(_template())
    out = taskflows.execute_queued_runs(runner_fn=lambda prompt: prompt[:10])
    assert out[0]["status"] == taskflows.COMPLETED
    assert out[0]["output_summary"]


def test_the_executor_only_takes_the_queued_runs_and_respects_the_limit(isolated_db):
    for _ in range(4):
        taskflows.create_run(_template())
    out = taskflows.execute_queued_runs(limit=2, runner_fn=lambda prompt, row: "ok")
    assert len(out) == 2
    queued = [row for row in taskflows.list_runs(10) if row["status"] == "queued"]
    assert len(queued) == 2


def test_a_run_that_is_not_queued_is_not_taken_again(isolated_db):
    taskflows.create_run(_template())
    assert len(taskflows.execute_queued_runs(runner_fn=lambda p, r: "ok")) == 1
    assert taskflows.execute_queued_runs(runner_fn=lambda p, r: "ok") == []


def test_a_machine_without_a_provider_marks_the_run_and_does_not_crash(isolated_db, monkeypatch):
    """The offline machine: there is no key, so the run says so. It is not a
    500 of the server, and it is not a run that pretends it worked."""
    from ops_dashboard import brain

    class _Mock:
        name = "mock"

    monkeypatch.setattr(brain, "resolve_provider", lambda *a, **k: _Mock())
    taskflows.create_run(_template())
    out = taskflows.execute_queued_runs()
    assert len(out) == 1
    assert out[0]["status"] == taskflows.FAILED
    assert "provider" in out[0]["error_message"].lower()
    assert out[0]["output_summary"], "the dry run says what the playbook was going to do"
    row = taskflows.list_runs()[0]
    assert row["status"] == "failed"
    assert row["error_message"]


def test_the_runs_of_the_api_carry_the_lifecycle(isolated_db):
    taskflows.create_run(_template())
    taskflows.execute_queued_runs(runner_fn=lambda prompt, row: "done")
    row = taskflows.list_runs()[0]
    for field in ("status", "output_summary", "error_message", "started_at", "finished_at"):
        assert field in row


# ── the cadence of the schedules ────────────────────────────────────────────

def test_a_daily_schedule_is_due_at_its_hour_and_not_before(isolated_db):
    taskflows.create_schedule(_template().id, "daily", hour_utc=8)
    assert taskflows.due_schedules(ts(*MONDAY, 7, 59)) == []
    due = taskflows.due_schedules(ts(*MONDAY, 8, 0))
    assert len(due) == 1
    assert due[0]["window_start"] == ts(*MONDAY, 8, 0)
    assert due[0]["window_end"] > due[0]["window_start"]


def test_a_weekday_schedule_does_not_fire_on_the_weekend(isolated_db):
    taskflows.create_schedule(_template().id, "weekdays", hour_utc=9)
    assert taskflows.due_schedules(ts(*SATURDAY, 9, 30)) == []
    assert len(taskflows.due_schedules(ts(*FRIDAY, 9, 30))) == 1


def test_a_weekly_schedule_fires_once_in_its_week(isolated_db):
    taskflows.create_schedule(_template().id, "weekly", hour_utc=8)
    assert len(taskflows.due_schedules(ts(*MONDAY, 8, 30))) == 1
    assert len(taskflows.fire_due_schedules(ts(*MONDAY, 8, 30))) == 1
    # The rest of the same week: nothing.
    assert taskflows.fire_due_schedules(ts(*MONDAY, 9, 0)) == []
    # The next week: it fires again.
    assert len(taskflows.fire_due_schedules(ts(*NEXT_MONDAY, 8, 30))) == 1


def test_an_hourly_schedule_fires_once_in_its_hour(isolated_db):
    taskflows.create_schedule(_template().id, "hourly")
    assert len(taskflows.due_schedules(ts(*MONDAY, 8, 1))) == 1
    taskflows.fire_due_schedules(ts(*MONDAY, 8, 1))
    assert taskflows.due_schedules(ts(*MONDAY, 8, 59)) == []
    assert len(taskflows.due_schedules(ts(*MONDAY, 9, 0))) == 1


def test_a_disabled_schedule_is_not_due(isolated_db):
    schedule = taskflows.create_schedule(_template().id, "daily", hour_utc=8)
    taskflows.update_schedule(schedule["id"], enabled=False)
    assert taskflows.due_schedules(ts(*MONDAY, 8, 30)) == []


def test_firing_a_schedule_writes_a_run_and_moves_its_last_run(isolated_db):
    template = _template()
    taskflows.create_schedule(template.id, "daily", hour_utc=8, custom_note="nightly")
    fired = taskflows.fire_due_schedules(ts(*MONDAY, 8, 30))
    assert len(fired) == 1
    assert fired[0]["template_id"] == template.id
    assert fired[0]["status"] == taskflows.QUEUED
    assert fired[0]["custom_note"] == "nightly"
    runs = taskflows.list_runs()
    assert runs[0]["run_id"] == fired[0]["run_id"]
    schedules = taskflows.list_schedules()
    assert schedules[0]["last_run_at"] == ts(*MONDAY, 8, 30)


def test_firing_a_schedule_twice_starts_one_run_only(isolated_db):
    taskflows.create_schedule(_template().id, "daily", hour_utc=8)
    assert len(taskflows.fire_due_schedules(ts(*MONDAY, 8, 30))) == 1
    assert taskflows.fire_due_schedules(ts(*MONDAY, 8, 31)) == []
    assert len(taskflows.list_runs()) == 1


def test_a_schedule_of_a_playbook_that_is_gone_does_not_crash(isolated_db):
    with db.db() as conn:
        conn.execute(
            "INSERT INTO taskflow_schedules (template_id, cadence, hour_utc, enabled, "
            "created_at) VALUES ('not_a_playbook', 'daily', 8, 1, ?)", (1,))
    assert taskflows.fire_due_schedules(ts(*MONDAY, 8, 30)) == []


# ── the tick of the scheduler ───────────────────────────────────────────────

@pytest.fixture()
def scheduler_env(tmp_path, monkeypatch):
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(tmp_path / "cron.db"))
    monkeypatch.setenv("OPS_VAULT_ROOT", str(tmp_path / "vault"))
    (tmp_path / "vault").mkdir()
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "cron.db")
    db.init_db()
    from ops_dashboard import scheduler
    return db, scheduler


def test_the_tick_fires_the_schedules_and_works_on_the_queue(scheduler_env, monkeypatch):
    _db, scheduler = scheduler_env
    calls: list[str] = []

    monkeypatch.setattr(taskflows, "fire_due_schedules",
                        lambda now_ts=None: calls.append("fire") or [])
    monkeypatch.setattr(taskflows, "execute_queued_runs",
                        lambda limit=3, runner_fn=None: calls.append("execute") or [])
    scheduler.tick(datetime(2026, 1, 5, 8, 30))
    assert "fire" in calls
    assert "execute" in calls


def test_the_tick_works_on_a_queued_run(scheduler_env, monkeypatch):
    _db, scheduler = scheduler_env
    monkeypatch.setattr(taskflows, "_default_runner",
                        lambda prompt, run: {"summary": "the diff is green"})
    taskflows.create_run(_template())
    scheduler.tick(datetime(2026, 1, 5, 8, 30))
    row = taskflows.list_runs()[0]
    assert row["status"] == "completed"
    assert row["output_summary"] == "the diff is green"


def test_a_tick_that_fails_does_not_stop_the_scheduler(scheduler_env, monkeypatch):
    """The executor is a chore of the app: a fault in it is a fault of the
    chore, not of the whole tick."""
    _db, scheduler = scheduler_env

    def boom(now_ts=None):
        raise RuntimeError("the executor is broken")

    monkeypatch.setattr(taskflows, "fire_due_schedules", boom)
    results = scheduler.tick(datetime(2026, 1, 5, 8, 30))
    assert isinstance(results, list)


# ── the API ─────────────────────────────────────────────────────────────────

def test_the_tick_endpoint_runs_a_cycle_on_demand(server_url, monkeypatch):
    monkeypatch.setattr(taskflows, "_default_runner",
                        lambda prompt, run: {"summary": "the diff is green"})
    taskflows.create_run(_template())
    status, data = _req(server_url + "/api/taskflows/tick", method="POST",
                        body=json.dumps({"max_runs": 3}).encode())
    assert status == 200
    assert data["ok"] is True
    assert data["executed"] == 1
    assert data["runs"][0]["status"] == "completed"
    assert data["runs"][0]["output_summary"] == "the diff is green"


def test_the_tick_endpoint_works_without_a_body(server_url):
    status, data = _req(server_url + "/api/taskflows/tick", method="POST")
    assert status == 200
    assert data["ok"] is True
    assert data["executed"] == 0


def test_the_tick_endpoint_never_answers_with_a_500(server_url):
    for raw in (b"{bad json", b"[]", b"null", b"123", b'"text"',
                json.dumps({"max_runs": "abc"}).encode(),
                json.dumps({"max_runs": -5}).encode(),
                json.dumps({"max_runs": 999999}).encode(),
                json.dumps({"max_runs": True}).encode(),
                json.dumps({"max_runs": None}).encode(),
                json.dumps({"unknown": 1}).encode()):
        code, body = _req(server_url + "/api/taskflows/tick", method="POST", body=raw)
        assert code in (200, 400), (raw, code, body)
        assert body.get("ok") is True or body.get("ok") is False


def test_the_tick_endpoint_is_json_on_every_method(server_url):
    status, body = _req(server_url + "/api/taskflows/tick", method="GET")
    assert status == 404
    assert body.get("ok") is False


def test_the_tick_endpoint_says_what_failed_instead_of_crashing(server_url, monkeypatch):
    """A fault of the machine is written down in the answer, not in the
    log of a 500."""
    def boom(limit=3, runner_fn=None):
        raise RuntimeError("the executor is broken")

    monkeypatch.setattr(taskflows, "execute_queued_runs", boom)
    status, data = _req(server_url + "/api/taskflows/tick", method="POST", body=b"{}")
    assert status == 200
    assert data["ok"] is True
    assert data["executed"] == 0
    assert data["errors"]
    assert "broken" in data["errors"][0]


def test_the_runs_endpoint_carries_the_state_and_the_summary(server_url, monkeypatch):
    monkeypatch.setattr(taskflows, "_default_runner",
                        lambda prompt, run: {"summary": "the diff is green"})
    taskflows.create_run(_template())
    _req(server_url + "/api/taskflows/tick", method="POST", body=b"{}")
    status, data = _req(server_url + "/api/taskflows/runs")
    assert status == 200
    assert data["ok"] is True
    run = data["runs"][0]
    assert run["status"] == "completed"
    assert run["output_summary"] == "the diff is green"
    assert run["started_at"] > 0
    assert run["finished_at"] > 0


# ── the page ────────────────────────────────────────────────────────────────

def test_the_page_shows_the_state_of_the_runs_and_the_button_of_the_queue():
    html = (WEB / "workflows.html").read_text(encoding="utf-8")
    script = (WEB / "workflows.js").read_text(encoding="utf-8")
    assert 'id="tf-process-queue"' in html
    assert "workflows.tf_process_queue" in html
    assert "/api/taskflows/tick" in script
    assert "tf_processing" in script
    assert "tf_processed" in script
    assert "tf_process_failed" in script
    for state in ("queued", "running", "completed", "failed"):
        assert "tf_status_" + state in script
    assert "output_summary" in script
    assert "error_message" in script


def test_the_page_carries_no_inline_code():
    """The strict policy of the server allows none: no inline script, no
    inline style, no handler."""
    html = (WEB / "workflows.html").read_text(encoding="utf-8")
    script = (WEB / "workflows.js").read_text(encoding="utf-8")
    assert "<script>" not in html
    assert not re.search(r"\son[a-z]+\s*=\s*[\"']", html, re.IGNORECASE)
    assert not re.search(r"\sstyle\s*=\s*[\"']", html, re.IGNORECASE)
    code = re.sub(r"^[ \t]*//.*$", "", script, flags=re.M)
    assert not re.search(r"\son[a-z]{3,}\s*=\s*[\"']", code, re.IGNORECASE)
    assert not re.search(r"\sstyle\s*=\s*[\"']", code, re.IGNORECASE)
    assert not re.search(r"setAttribute\(\s*[\"'](?:style|on[a-z]+)[\"']", code, re.IGNORECASE)


def test_the_two_languages_say_the_same_about_the_executor():
    en = json.loads((I18N / "workflows.en.json").read_text(encoding="utf-8"))["workflows"]
    es = json.loads((I18N / "workflows.es.json").read_text(encoding="utf-8"))["workflows"]
    assert set(en.keys()) == set(es.keys())
    for key in ("tf_status_queued", "tf_status_running", "tf_status_completed",
                "tf_status_failed", "tf_process_queue", "tf_processing",
                "tf_processed", "tf_process_failed"):
        assert key in en, key
        assert key in es, key
        assert en[key].strip(), key
        assert es[key].strip(), key
    assert set(re.findall(r"\{(\w+)\}", en["tf_processed"])) == \
        set(re.findall(r"\{(\w+)\}", es["tf_processed"]))
    assert set(re.findall(r"\{(\w+)\}", en["tf_process_failed"])) == \
        set(re.findall(r"\{(\w+)\}", es["tf_process_failed"]))
