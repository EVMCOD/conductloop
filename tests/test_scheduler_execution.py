"""The execution of a built-in job, on its own.

``ops_dashboard/scheduler_execution.py`` holds what happens around a run
of the app's own jobs: reading what the job said (did it fail without
raising?), keeping a short summary of it, writing the run down, and the
run itself.

They are here, away from the scheduler, because they can be read and
tested without a database, without a provider and without a scheduler
tick. These tests cover the normal cases and the edges: a job that fails
without raising, a job that reports nothing at all, a result nested too
deep to be read, a run that cannot be written down.

    pytest tests/test_scheduler_execution.py -v
"""
from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

from ops_dashboard import scheduler, scheduler_execution

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def recorded(monkeypatch):
    """The runs that were written down, instead of the ones in the database."""
    from ops_dashboard import db_jobs

    runs: list[dict] = []

    def fake(job, status, *, error=None, duration_ms=None, summary=None,
             kind="scheduled"):
        runs.append({"job": job, "status": status, "error": error,
                     "duration_ms": duration_ms, "summary": summary, "kind": kind})
        return len(runs)

    monkeypatch.setattr(db_jobs, "record_system_job_run", fake)
    return runs


# ── did the job work? ─────────────────────────────────────────────────────
#
# Not every job raises when it fails: several of them report the failure
# in their result and carry on. Reading only the exception would say
# those jobs worked.


def test_a_result_that_says_nothing_wrong_has_no_problem():
    assert scheduler_execution.problem_in({"ok": True, "rows": 3}) is None


def test_a_job_that_reports_a_failure_without_naming_it_is_a_failure():
    assert scheduler_execution.problem_in({"ok": False}) == "the job reported a failure"


def test_a_job_that_reports_a_failure_names_it():
    result = {"ok": False, "error": "the source refused the request"}
    assert scheduler_execution.problem_in(result) == "the source refused the request"


def test_a_list_of_errors_names_them_all():
    result = {"errors": ["acme.example", "shop.example"]}
    assert scheduler_execution.problem_in(result) == "acme.example, shop.example"


def test_an_empty_list_of_errors_is_not_a_problem():
    # A counter is not a report: the index of the vault counts the files
    # it could not parse and still did its work.
    assert scheduler_execution.problem_in({"errors": []}) is None


def test_a_text_of_errors_is_the_problem():
    result = {"errors": "the vault stopped answering"}
    assert scheduler_execution.problem_in(result) == "the vault stopped answering"


def test_an_error_text_is_the_problem():
    result = {"error": "the vault stopped answering"}
    assert scheduler_execution.problem_in(result) == "the vault stopped answering"


def test_a_job_that_says_it_was_skipped_names_the_reason():
    result = {"skipped": "the vault stopped answering"}
    assert scheduler_execution.problem_in(result) == "the vault stopped answering"


def test_a_job_with_nothing_to_do_is_not_a_problem():
    assert scheduler_execution.problem_in({"skipped": True}) is None


def test_a_problem_nested_in_the_result_is_found():
    result = {"ga": {"ok": False, "error": "the source refused the request"}}
    assert scheduler_execution.problem_in(result) == "the source refused the request"


def test_a_problem_in_a_list_of_results_is_found():
    result = [{"ok": True}, {"ok": False, "error": "the source refused"}]
    assert scheduler_execution.problem_in(result) == "the source refused"


def test_a_text_that_starts_with_failed_is_a_problem():
    assert scheduler_execution.problem_in("failed: the vault is locked") == (
        "failed: the vault is locked")


def test_a_text_that_does_not_start_with_failed_is_not_a_problem():
    assert scheduler_execution.problem_in("everything is fine") is None


def test_a_number_is_not_a_problem():
    assert scheduler_execution.problem_in(42) is None


def test_a_result_nested_too_deeply_is_not_read():
    # The walk has a depth: a result that nests forever must not stop the
    # scheduler.
    deep: dict = {"ok": True}
    for _ in range(10):
        deep = {"child": deep}
    assert scheduler_execution.problem_in(deep) is None


# ── what the job says it did ──────────────────────────────────────────────


def test_the_summary_of_a_result_is_its_text():
    assert scheduler_execution.summary_of({"rows": 3}) == '{"rows": 3}'


def test_a_job_that_did_nothing_has_no_summary():
    assert scheduler_execution.summary_of(None) is None
    assert scheduler_execution.summary_of({}) is None
    assert scheduler_execution.summary_of([]) is None


def test_a_summary_that_is_too_long_is_cut():
    summary = scheduler_execution.summary_of({"text": "x" * 5000})
    assert summary is not None and len(summary) == 2000


def test_a_result_that_cannot_be_written_as_text_has_no_summary():
    # A result that points at itself: there is no text of it.
    loop: list = []
    loop.append(loop)
    assert scheduler_execution.summary_of(loop) is None


# ── writing the run down ──────────────────────────────────────────────────


def test_the_run_is_written_down(recorded):
    scheduler_execution.record_run("backup", "ok", duration_ms=12, kind="manual")
    assert recorded == [{"job": "backup", "status": "ok", "error": None,
                         "duration_ms": 12, "summary": None, "kind": "manual"}]


def test_a_run_that_cannot_be_written_does_not_break_the_job(monkeypatch):
    from ops_dashboard import db_jobs

    def broken(*_args, **_kwargs):
        raise RuntimeError("the disk is full")

    monkeypatch.setattr(db_jobs, "record_system_job_run", broken)
    # A job that worked must not be lost because the record of it failed.
    scheduler_execution.record_run("backup", "ok")


# ── running one job ───────────────────────────────────────────────────────


def test_a_job_that_works_is_recorded_as_ok(recorded):
    out = scheduler_execution.run_and_record("backup", lambda: {"files": 2})
    assert out["system_job"] == "backup"
    assert out["ok"] is True
    assert out["duration_ms"] >= 0
    assert recorded[0]["status"] == "ok"
    assert recorded[0]["summary"] == '{"files": 2}'


def test_a_job_that_returns_nothing_is_a_success(recorded):
    out = scheduler_execution.run_and_record("backup", lambda: None)
    assert out["ok"] is True
    assert recorded[0]["status"] == "ok"


def test_a_job_that_raises_is_recorded_as_an_error(recorded):
    def broken():
        raise RuntimeError("the vault is locked")

    out = scheduler_execution.run_and_record("briefing", broken)
    assert out["ok"] is False
    assert out["error"] == "the vault is locked"
    assert recorded[0]["status"] == "error"
    assert recorded[0]["error"] == "the vault is locked"


def test_a_job_that_raises_without_a_message_is_named_by_its_class(recorded):
    def broken():
        raise RuntimeError()

    out = scheduler_execution.run_and_record("briefing", broken)
    assert out["error"] == "RuntimeError"
    assert recorded[0]["error"] == "RuntimeError"


def test_a_job_that_reports_a_failure_in_its_result_is_a_failure(recorded):
    # The job did not raise: it caught the error of every source and
    # carried on. It did not work.
    def poll():
        return {"ok": False, "error": "the source refused the request"}

    out = scheduler_execution.run_and_record("analytics_poll", poll)
    assert out["ok"] is False
    assert out["error"] == "the source refused the request"
    assert recorded[0]["status"] == "error"
    assert recorded[0]["error"] == "the source refused the request"


def test_the_reason_of_the_run_is_written_down(recorded):
    scheduler_execution.run_and_record("backup", lambda: None, kind="catchup")
    assert recorded[0]["kind"] == "catchup"


def test_a_run_of_a_job_that_works_says_how_long_it_took(recorded):
    out = scheduler_execution.run_and_record("backup", lambda: None)
    assert isinstance(out["duration_ms"], int)
    assert recorded[0]["duration_ms"] == out["duration_ms"]


# ── the module of the scheduler re-exports the names ───────────────────────
#
# The execution of a job moved to its own module. Every caller that
# reached for a name of the scheduler has to keep finding it there,
# unchanged: external_jobs.py reads the result of a scheduled script with
# scheduler._problem_in.


@pytest.mark.parametrize("name", [
    "_problem_in",
    "_summary_of",
    "_record_run",
    "_run_and_record",
])
def test_the_scheduler_still_exposes_the_name(name: str):
    assert hasattr(scheduler, name), f"scheduler.{name} does not exist any more"


@pytest.mark.parametrize("name", [
    "_problem_in",
    "_summary_of",
    "_record_run",
    "_run_and_record",
])
def test_the_name_of_the_scheduler_is_the_name_of_the_module(name: str):
    """The same object, not a copy that could drift apart."""
    assert getattr(scheduler, name) is getattr(scheduler_execution, name.lstrip("_"))


def test_the_module_of_the_execution_imports_nothing_of_the_app():
    """A helper module that imports the app can import the app back."""
    source = (ROOT / "ops_dashboard" / "scheduler_execution.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported = set()
    for node in tree.body:  # the module level only: the lazy ones are inside
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
    assert not any(name.startswith(".") or name.startswith("ops_dashboard")
                   for name in imported), (
        f"the module of the execution imports the app: {sorted(imported)}")


def test_the_module_of_the_execution_can_be_imported_without_the_database():
    """The reading of a result needs nothing of the app to be tested."""
    code = (
        "import sys\n"
        "import ops_dashboard.scheduler_execution\n"
        "print('ops_dashboard.db' in sys.modules, "
        "'ops_dashboard.db_jobs' in sys.modules)\n"
    )
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT,
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "False False", (
        "the module of the execution pulls the database in: "
        f"{done.stdout.strip()}")
