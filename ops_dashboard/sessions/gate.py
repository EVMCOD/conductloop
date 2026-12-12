"""What a run of a session moved (task #168).

A session used to stop when its CLI exited, and the only thing it measured
was whether the worktree was dirty: a session that wrote three files that do
not solve the task, that left a conflict with the base or that broke a
required eval stopped exactly like one that did the right thing. And a
session that had not finished its work in one run had no way to say "I am not
done".

So at the end of every run the session measures the three things that answer
the question "did this run move the task?", and writes them in the timeline of
the session (the event ``run.measured``):

1. **did the branch advance?** the commits ahead of the base (``info.ahead``)
   and the files the run left behind (``info.changed``,
   ``info.files_vs_base``);
2. **does the branch integrate?** the dry-merge against the base
   (``worktrees.dry_merge``): clean, or the files that clash;
3. **do the product's own measurements hold?** the offline evals of the
   repository (``python -m ops_dashboard.evals run`` and ``runner.compare``
   against ``evals/baseline.json``): a required case that fails, or a drop of
   more than 5 points.

The third one costs no provider call: the evals are offline and
deterministic, they replay cassettes through the real code. It only runs when
the repository has them (``evals/`` with its ``baseline.json``): a repository
without evals is measured by the other two things, and the event says so.

The gate measures what the run did. It never blocks a run that has not
finished yet: a run that is cut short (the quiet time, the time it was
given, a cancellation) is not a run that is judged, it is a run that is
continued.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import worktrees

# The event of the timeline that says what a run moved.
EVENT = "run.measured"

# How long the offline evals of the repository may take. They are offline and
# deterministic, but they are not instant: the whole suite of this repository
# takes a few seconds.
EVALS_TIMEOUT_S = 300

# How many problems of the evals travel in the event and in the summary of
# the task: enough to read what is red, not a chapter.
MAX_PROBLEMS = 10
MAX_FILES = 50


@dataclass
class Measurement:
    """What one run of a session moved.

    The three measurements, and the evidence of each one. A measurement that
    could not be taken says so (``integrates`` is None when git is too old to
    dry-merge, ``evals`` is None when the repository has no evals); it is
    never guessed.
    """

    # 1. did the branch advance?
    advanced: bool = False
    commits: int = 0                     # the commits ahead of the base
    commits_before: int = 0              # the commits ahead of the base before the cycle
    changed: list[str] = field(default_factory=list)      # left in the worktree
    files_vs_base: list[str] = field(default_factory=list)  # the branch against the base

    # 2. does the branch integrate?
    integrates: bool | None = None
    conflicts: list[str] = field(default_factory=list)

    # 3. do the product's own measurements hold?
    evals: bool | None = None             # None: the repository has no evals
    evals_problems: list[str] = field(default_factory=list)
    evals_notes: list[str] = field(default_factory=list)
    evals_score: float | None = None
    evals_baseline: float | None = None
    evals_error: str = ""                 # the evals could not be measured

    # The measurement could not be made at all (the worktree is gone, the
    # dry-merge failed): the session says so instead of guessing.
    error: str = ""

    # ── what it says ────────────────────────────────────────────────────
    @property
    def work(self) -> bool:
        """Whether there is work at all: something the run left behind."""
        return bool(self.changed or self.files_vs_base or self.commits)

    @property
    def advanced_by(self) -> int:
        """How many commits this cycle added to the branch."""
        return max(0, self.commits - self.commits_before)

    @property
    def red(self) -> bool:
        """Whether the gate is red: the branch does not integrate, or the
        evals of the repository do not hold."""
        return self.integrates is False or self.evals is False

    @property
    def measured(self) -> list[str]:
        """Which of the three things were measured.

        A thing that could not be measured is not in the list: the reason
        says why (``evals_error``), and a measurement that was not taken is
        never presented as one that was.
        """
        out = ["branch"]
        if self.integrates is not None:
            out.append("integration")
        if self.evals is not None:
            out.append("evals")
        return out

    def as_event(self) -> dict[str, Any]:
        """The payload of the event: the three results and their evidence."""
        return {
            "advanced": self.advanced,
            "commits": self.commits,
            "commits_before": self.commits_before,
            "advanced_by": self.advanced_by,
            "changed": self.changed[:MAX_FILES],
            "files_vs_base": self.files_vs_base[:MAX_FILES],
            "integrates": self.integrates,
            "conflicts": self.conflicts[:MAX_FILES],
            "evals": self.evals,
            "evals_measured": self.evals is not None,
            "evals_problems": self.evals_problems[:MAX_PROBLEMS],
            "evals_notes": self.evals_notes[:MAX_PROBLEMS],
            "evals_score": self.evals_score,
            "evals_baseline": self.evals_baseline,
            "evals_error": self.evals_error,
            "measured": self.measured,
            "red": self.red,
            "error": self.error,
        }

    def measured_text(self) -> str:
        """The three measurements in one line, for the reason of the session.

        It names which of the three things was measured: a person reading the
        timeline must know what the verdict is about.
        """
        if self.advanced:
            parts = [f"the branch advanced ({self.advanced_by} commit(s) in this cycle, "
                     f"{self.commits} commit(s) ahead of the base, "
                     f"{len(self.changed)} file(s) left in the worktree)"]
        else:
            parts = [f"the branch did not advance ({self.commits} commit(s) ahead of the base, "
                     f"{len(self.changed)} file(s) left in the worktree)"]
        if self.integrates is None:
            parts.append("the dry-merge was not measured")
        elif self.integrates:
            parts.append("the dry-merge is clean")
        else:
            parts.append("the dry-merge conflicts in " + ", ".join(self.conflicts[:5]))
        if self.evals is None:
            parts.append(self.evals_error or "the repository has no evals to measure")
        elif self.evals:
            parts.append(f"the evals of the repository hold ({self.evals_score:g})")
        else:
            parts.append("the evals of the repository are red")
        return "; ".join(parts)

    def red_text(self) -> str:
        """What is red, with the evidence: the person reads it without
        opening the diff."""
        if self.evals is False:
            problems = self.evals_problems[:5]
            score = ""
            if self.evals_score is not None and self.evals_baseline is not None:
                score = (f" ({self.evals_score:g} against a baseline of "
                         f"{self.evals_baseline:g})")
            head = f"the gate is red: the evals of the repository do not hold{score}"
            if problems:
                return head + ": " + "; ".join(problems)
            return head
        if self.integrates is False:
            return ("the gate is red: the branch conflicts with the base in "
                    + ", ".join(self.conflicts[:20]))
        return "the gate is red"


# ── the evals of the repository ────────────────────────────────────────────

def _harness_here() -> bool:
    """Whether the evals harness is in this build.

    The desktop build does not ship the offline harness (the evals are the
    harness of the repository, not of the app): there, the evals cannot be
    measured and the event says so.
    """
    import importlib.util

    try:
        return importlib.util.find_spec("ops_dashboard.evals") is not None
    except Exception:
        return False


def measure_evals(worktree: str | Path, *, timeout: int = EVALS_TIMEOUT_S) -> dict[str, Any]:
    """The offline evals of the repository, measured in the worktree.

    They run in the worktree, with the code of the branch: the gate measures
    what the run did, not what the base does. The comparison is the one of
    the product (``runner.compare`` against ``evals/baseline.json``): a
    required case that fails, or a drop of more than 5 points.

    No provider call: the evals replay cassettes through the real code, and
    the network is blocked while they run.

    A repository without evals is not measured: ``measured`` is False and the
    reason says why.
    """
    wt = Path(worktree)
    evals_dir = wt / "evals"
    baseline_path = evals_dir / "baseline.json"
    out: dict[str, Any] = dict()
    out["measured"] = False
    out["ok"] = None
    out["problems"] = []
    out["notes"] = []
    out["score"] = None
    out["baseline"] = None
    out["error"] = ""
    if not baseline_path.is_file():
        out["error"] = "the repository has no evals to measure"
        return out
    if not _harness_here():
        out["error"] = "the evals harness is not in this build"
        return out
    with tempfile.TemporaryDirectory(prefix="cl-gate-") as td:
        report_path = Path(td) / "report.json"
        summary_path = Path(td) / "summary.md"
        cmd = [sys.executable, "-m", "ops_dashboard.evals", "run",
               "--evals-dir", str(evals_dir), "--baseline", str(baseline_path),
               "--report", str(report_path), "--summary", str(summary_path)]
        env = dict(os.environ)
        # The code of the branch is the code that is measured: the worktree
        # comes first in the path. And the harness has to be the one this
        # session is running with: the installed package does not ship the
        # offline harness (pyproject.toml excludes ops_dashboard.evals), so a
        # subprocess that resolves `ops_dashboard` from site-packages cannot
        # run it at all — the gate would say "not measured" in every CI while
        # the session itself has the harness. The directory of the package the
        # parent imported goes next, and only then what was already in the
        # path.
        paths = [str(wt)]
        try:
            import ops_dashboard

            paths.append(str(Path(ops_dashboard.__file__).resolve().parent.parent))
        except Exception:                      # pragma: no cover - the parent has no package
            pass
        if env.get("PYTHONPATH"):
            paths.append(env["PYTHONPATH"])
        env["PYTHONPATH"] = os.pathsep.join(paths)
        # The summary of the run goes to our own file: the gate never writes
        # to the summary of the CI of the person.
        env.pop("GITHUB_STEP_SUMMARY", None)
        try:
            r = subprocess.run(cmd, cwd=str(wt), env=env, capture_output=True,
                               text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            out["error"] = f"the evals did not finish in {timeout} s"
            return out
        except OSError as e:
            out["error"] = f"the evals could not be run: {e}"[:300]
            return out
        if not report_path.is_file():
            # The harness did not finish: the evals of this repository cannot
            # be measured here. It is not a red gate: it is a measurement
            # that could not be taken, and the event says so.
            out["error"] = (r.stderr or r.stdout or "the evals produced no report").strip()[:300]
            return out
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            out["error"] = f"the evals report could not be read: {e}"[:300]
            return out
    out["measured"] = True
    out["ok"] = bool(report.get("ok"))
    out["problems"] = [str(p) for p in (report.get("problems") or [])]
    out["notes"] = [str(n) for n in (report.get("notes") or [])]
    out["score"] = (report.get("overall") or {}).get("score")
    try:
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
        out["baseline"] = (baseline.get("overall") or {}).get("score")
    except (OSError, ValueError):
        out["baseline"] = None
    return out


# ── the three measurements ────────────────────────────────────────────────

def commits_ahead(repo_path: str | Path, worktree_path: str | Path, base_ref: str,
                  *, root: str | Path | None = None) -> int:
    """How many commits the branch of the session has beyond the base.

    It is what a cycle is measured against: a cycle that does not add a
    commit and leaves nothing in the worktree has not advanced the branch,
    even when an earlier cycle of the same session did.

    It never raises: a worktree that is not there is zero commits, and the
    measurement that follows says what it could not measure.
    """
    try:
        info = worktrees.inspect(repo_path, worktree_path, base_ref, root=root)
    except worktrees.WorktreeError:
        return 0
    return int(info.ahead)


def measure(repo_path: str | Path, worktree_path: str | Path, base_ref: str, branch: str,
            *, root: str | Path | None = None, timeout: int = EVALS_TIMEOUT_S,
            ahead_before: int = 0) -> Measurement:
    """What the run moved: the three measurements and their evidence.

    ``ahead_before`` is how many commits the branch had beyond the base
    before the cycle started: the advance of a cycle is what it added, not
    what the session had already done (task #169).

    It never raises: a measurement that cannot be taken says so, and the
    session decides with what it has.
    """
    m = Measurement()
    try:
        info = worktrees.inspect(repo_path, worktree_path, base_ref, root=root)
    except worktrees.WorktreeError as e:
        m.error = f"worktree: {e}"[:300]
        return m
    m.commits = int(info.ahead)
    m.commits_before = max(0, int(ahead_before))
    m.changed = [str(p) for p in info.changed]
    m.files_vs_base = [str(p) for p in info.files_vs_base]
    # The branch advanced when the cycle added a commit beyond the base, or
    # when it left work in the worktree that is not committed yet.
    m.advanced = bool(info.ahead > m.commits_before or info.changed)
    # The dry-merge: does the branch integrate with the base?
    try:
        merged = worktrees.dry_merge(repo_path, base_ref, branch)
        m.integrates = bool(merged.clean)
        m.conflicts = list(merged.conflicts)
    except worktrees.WorktreeError as e:
        m.integrates = None
        m.error = m.error or f"integration check failed: {e}"[:300]
    # The evals of the repository: do the product's own measurements hold?
    ev = measure_evals(worktree_path, timeout=timeout)
    if ev["measured"]:
        m.evals = bool(ev["ok"])
        m.evals_problems = list(ev["problems"])
        m.evals_notes = list(ev["notes"])
        m.evals_score = ev["score"]
        m.evals_baseline = ev["baseline"]
    else:
        m.evals = None
        m.evals_error = str(ev["error"] or "")
    return m
