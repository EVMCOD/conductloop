"""The history of the evals of the product (task #310).

The evals are the number the product keeps about itself: the offline suite is
deterministic, needs no keys and no network, and the CI fails when a
required case fails or when a suite drops more than five points against the
baseline. But **every run overwrote the same report**, so the product knew
its score of today and nothing about yesterday.

What is checked here:

* every run leaves a small digest in the data directory of the machine (the
  date, the suite, the score, how many cases passed and what failed) and the
  history reads them back, newest first;
* the digest carries numbers and codes, not the cases with their prompts;
* the trend buckets the runs by week and says the score of each week;
* the history is pruned (it does not fill the disk) and the person can
  forget it;
* keeping a digest never raises: a history that cannot be written is not a
  reason for a run of the evals to fail.
"""
from __future__ import annotations

import json
import time

import pytest

from ops_dashboard.learning import evals_history


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path / "data"))
    yield {"dir": tmp_path / "data" / evals_history.DIR_NAME}


def _report(passed=60, total=60, score=100.0, failed=()):
    return {"overall": {"passed": passed, "total": total, "score": score},
            "cases": [{"case_id": name, "passed": False} for name in failed]}


# ── the digest ─────────────────────────────────────────────────────────────

def test_a_run_leaves_a_digest_in_the_data_directory(env):
    path = evals_history.keep(_report(), suite="all", ok=True)

    assert path, "the digest was not kept"
    record = json.loads(open(path, encoding="utf-8").read())
    assert record["score"] == 100.0
    assert record["passed"] == 60 and record["total"] == 60
    assert record["ok"] is True


def test_the_digest_carries_the_numbers_and_not_the_cases(env):
    path = evals_history.keep(_report(failed=("case-a", "case-b")), suite="all", ok=False)

    record = json.loads(open(path, encoding="utf-8").read())
    assert record["failed"] == ["case-a", "case-b"]
    assert record["ok"] is False
    # The cases themselves (with their prompt) do not cross the history.
    assert "cases" not in record


def test_the_history_is_read_newest_first(env):
    evals_history.keep(_report(score=90.0), suite="all", moment=time.time() - 3600)
    evals_history.keep(_report(score=100.0), suite="all", moment=time.time())

    runs = evals_history.history()

    assert len(runs) == 2
    assert runs[0]["score"] == 100.0
    assert runs[1]["score"] == 90.0


def test_the_history_is_pruned(env):
    for index in range(evals_history.MAX_RUNS + 5):
        evals_history.keep(_report(), suite="all", moment=time.time() + index)

    files = list(env["dir"].glob("*.json"))

    assert len(files) == evals_history.MAX_RUNS


def test_the_person_can_forget_the_history(env):
    evals_history.keep(_report(), suite="all")

    removed = evals_history.clear()

    assert removed == 1
    assert evals_history.history() == []


# ── the trend ──────────────────────────────────────────────────────────────

def test_the_trend_buckets_the_runs_by_week(env):
    now = time.time()
    evals_history.keep(_report(score=100.0), suite="all", moment=now)
    evals_history.keep(_report(score=90.0), suite="all", moment=now - 7 * 86400)

    trend = evals_history.trend()

    assert trend["runs"] == 2
    assert len(trend["buckets"]) == 2
    # The buckets are in chronological order: the older week first.
    assert trend["buckets"][0]["score"] == 90.0
    assert trend["buckets"][-1]["score"] == 100.0
    assert trend["buckets"][-1]["runs"] == 1


def test_a_week_without_a_run_is_not_in_the_trend(env):
    evals_history.keep(_report(), suite="all", moment=time.time())

    trend = evals_history.trend()

    assert len(trend["buckets"]) == 1


def test_keeping_a_digest_never_raises(env, tmp_path, monkeypatch):
    # A folder inside a file cannot be made on any system (a path under
    # /proc could be made on Windows, where the test wrote its digest).
    blocker = tmp_path / "a-file"
    blocker.write_text("not a folder", encoding="utf-8")
    monkeypatch.setenv("OPS_DATA_DIR", str(blocker / "data"))

    assert evals_history.keep(_report(), suite="all") is None
