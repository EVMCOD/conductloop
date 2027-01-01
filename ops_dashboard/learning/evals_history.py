"""The history of the evals of the product (task #310).

The evals are the number the product keeps about itself: the offline suite
is deterministic, it needs no keys and no network, and the CI fails if a
required case fails or if a suite drops more than five points against the
baseline. **But every run overwrote the same report**, so the product knew
its score of today and nothing about yesterday.

This module is the history: every run leaves a small digest (the date, the
suite, the score, how many cases passed and what failed) in the data
directory of the machine, and this module reads them back as a series — run
by run, and week by week.

The digest is small on purpose: the report of a run carries every case
(with its prompt and its answer) and that belongs to the run, not to the
history. The history carries numbers and codes.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import time
from pathlib import Path
from typing import Any

log = logging.getLogger("conductloop.learning.evals_history")

# Where the digests live, inside the data directory of the machine.
DIR_NAME = "evals-history"

# How many digests the history reads at a time.
MAX_RUNS = 200

# How many weeks the trend carries.
MAX_WEEKS = 12

# The name of the file of a digest.
SUFFIX = ".json"


def history_dir() -> Path:
    """Where the digests of the runs live."""
    from .. import app_paths
    return app_paths.path(DIR_NAME, DIR_NAME)


def _stamp(moment: int | None = None) -> str:
    return dt.datetime.fromtimestamp(int(moment if moment is not None else time.time())
                                     ).strftime("%Y%m%d-%H%M%S")


def digest_of(report: dict[str, Any], *, suite: str = "", ok: bool = True,
              problems: Any = None, moment: int | None = None) -> dict[str, Any]:
    """The small digest of a run: what the history needs and nothing else."""
    overall = report.get("overall") if isinstance(report, dict) else None
    overall = overall if isinstance(overall, dict) else {}
    cases = report.get("cases") if isinstance(report, dict) else None
    cases = cases if isinstance(cases, list) else []
    failed = [str(c.get("case_id") or c.get("id") or "?")
              for c in cases if isinstance(c, dict) and not c.get("passed", True)]
    return {
        "at": int(moment if moment is not None else time.time()),
        "suite": str(suite or "all"),
        "score": float(overall.get("score") or 0.0),
        "passed": int(overall.get("passed") or 0),
        "total": int(overall.get("total") or 0),
        "ok": bool(ok),
        "failed": failed[:20],
        "problems": [str(p)[:200] for p in (problems or [])][:10],
    }


def keep(report: dict[str, Any], *, suite: str = "", ok: bool = True,
         problems: Any = None, moment: int | None = None) -> str | None:
    """Keep the digest of a run in the history. Returns the path (None if it
    could not be written).

    It never raises: a history that cannot be written is not a reason for a
    run of the evals to fail.
    """
    try:
        record = digest_of(report, suite=suite, ok=ok, problems=problems, moment=moment)
        folder = history_dir()
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{_stamp(record['at'])}-{_safe(suite or 'all')}{SUFFIX}"
        path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
        _prune(folder)
        return str(path)
    except Exception:
        log.debug("the digest of the run could not be kept", exc_info=True)
        return None


def _safe(name: str) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "-" for c in str(name))[:40] or "all"


def _prune(folder: Path) -> None:
    """The history keeps the last runs; it does not fill the disk."""
    try:
        files = sorted(folder.glob("*" + SUFFIX), key=lambda p: p.name)
        # The history keeps the last runs: the older ones go.
        for path in files[:-MAX_RUNS]:
            try:
                path.unlink()
            except OSError:
                pass
    except Exception:
        log.debug("the history could not be pruned", exc_info=True)


def history(limit: int = MAX_RUNS) -> list[dict[str, Any]]:
    """The digests of the runs, the newest first."""
    out: list[dict[str, Any]] = []
    folder = history_dir()
    if not folder.is_dir():
        return out
    try:
        files = sorted(folder.glob("*" + SUFFIX), key=lambda p: p.name, reverse=True)
    except OSError:
        return out
    for path in files[:max(1, min(int(limit), MAX_RUNS))]:
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(record, dict) and "at" in record:
            out.append(record)
    return out


def trend(*, weeks: int = MAX_WEEKS) -> dict[str, Any]:
    """The score of the product, week by week.

    A week with no run is a week with nothing (and it is named, not left
    out); a week whose score fell is a week that says so.
    """
    runs = history()
    buckets: dict[str, dict[str, Any]] = {}
    for run in runs:
        day = dt.datetime.fromtimestamp(int(run.get("at") or 0)).date()
        iso = day.isocalendar()
        label = f"{iso[0]}-W{iso[1]:02d}"
        bucket = buckets.setdefault(label, {"week": label, "runs": 0, "scores": [],
                                           "passed": 0, "total": 0, "failed_cases": 0})
        bucket["runs"] += 1
        bucket["scores"].append(float(run.get("score") or 0.0))
        bucket["passed"] += int(run.get("passed") or 0)
        bucket["total"] += int(run.get("total") or 0)
        bucket["failed_cases"] += len(run.get("failed") or [])
    out: list[dict[str, Any]] = []
    for label in sorted(buckets):
        bucket = buckets[label]
        scores = bucket.pop("scores")
        bucket["score"] = round(sum(scores) / len(scores), 2) if scores else None
        bucket["best"] = round(max(scores), 2) if scores else None
        bucket["worst"] = round(min(scores), 2) if scores else None
        out.append(bucket)
    return {"weeks": max(1, min(int(weeks), MAX_WEEKS)), "buckets": out[-max(1, min(int(weeks), MAX_WEEKS)):],
            "runs": len(runs)}


def clear() -> int:
    """Forget the history (the person asks for it; nothing else does)."""
    removed = 0
    folder = history_dir()
    if not folder.is_dir():
        return 0
    try:
        for path in folder.glob("*" + SUFFIX):
            try:
                path.unlink()
                removed += 1
            except OSError:
                pass
    except Exception:
        log.debug("the history could not be cleared", exc_info=True)
    return removed
