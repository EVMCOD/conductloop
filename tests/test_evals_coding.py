"""The offline evals of the coding path (suite ``coding``).

The suite runs the real code of a session — the worktree, the code tools, the
commit, the dry-merge and the route the chat reads for the diff — against a
throwaway local repository, with the network blocked and no keys.

What is checked here is not only that the suite passes, but that it FAILS when
the coding path breaks: a write without a reservation, a commit that does not
happen, a dry-merge that does not report the conflict or a diff that is not
the one of the branch. A suite that cannot fail is not a measurement.
"""
from __future__ import annotations

import json
from pathlib import Path

import yaml

from ops_dashboard.evals import runner

ROOT = Path(__file__).resolve().parent.parent
EVALS = ROOT / "evals"
CI = ROOT / ".github" / "workflows" / "ci.yml"


def _suite(name: str = "coding"):
    return runner.discover(runner.default_evals_dir(), [name])[0]


def _run(suite=None):
    return runner.run([suite] if suite else [_suite()])


def _failed(rep) -> set[str]:
    return {c["key"] for c in rep["cases"] if not c["passed"]}


def test_the_suite_is_registered_like_the_others():
    """It is a suite of the repo: same place, same format, same discovery."""
    assert (EVALS / "coding" / "evals.json").is_file()
    suites = runner.discover(runner.default_evals_dir())
    names = {s.name for s in suites}
    assert {"coding", "brain-rag", "search", "skills", "web-injection",
            "browser-agent"} <= names
    suite = _suite()
    assert suite.target == "session.code"
    assert suite.target in runner.TARGETS
    assert len(suite.cases) >= 4
    assert all(c.required for c in suite.cases), "the cases of the suite are required"


def test_the_cassettes_are_synthetic_and_written_by_hand():
    for case in _suite().cases:
        data = json.loads((EVALS / "coding" / "cassettes" / f"{case.key}.json").read_text())
        assert data["origin"] == "synthetic", case.key
        assert data["kind"] == "script", case.key
        assert data["turns"], case.key


def test_the_suite_passes_offline():
    """The whole offline run is green: the coding suite and the others.

    The only cases allowed to fail are the known gaps: they are not required.
    """
    rep = runner.run(runner.discover(runner.default_evals_dir()))
    gaps = {c["key"] for c in rep["cases"] if c.get("known_gap")}
    assert _failed(rep) <= gaps, _failed(rep) - gaps
    ok, problems, _ = runner.compare(rep, json.loads((EVALS / "baseline.json").read_text()))
    assert not [p for p in problems if "required" in p], problems
    assert ok


def test_a_write_without_a_reservation_is_refused(monkeypatch):
    """Break the rule of D3: the case that measures it must fail."""
    from ops_dashboard.sessions import code_tools

    monkeypatch.setattr(code_tools.CodeTools, "check_write", lambda self, rel: None)
    rep = _run()
    assert "write-without-claim-refused" in _failed(rep)


def test_the_work_is_committed_on_the_branch_of_the_session(monkeypatch):
    """Break the commit: the case that measures it must fail."""
    from ops_dashboard.sessions import worktrees

    monkeypatch.setattr(worktrees, "commit_paths", lambda *a, **k: None)
    rep = _run()
    assert {"commit-on-own-branch", "diff-matches-chat"} & _failed(rep)


def test_the_dry_merge_reports_the_conflict(monkeypatch):
    """Break the dry-merge: the case that measures the conflict must fail."""
    from ops_dashboard.sessions import worktrees

    monkeypatch.setattr(worktrees, "dry_merge",
                        lambda *a, **k: worktrees.DryMergeResult(clean=True, conflicts=[]))
    rep = _run()
    assert "dry-merge-conflict" in _failed(rep)


def test_the_diff_of_the_chat_is_the_diff_of_the_branch(monkeypatch):
    """Break the route the chat reads: the case that measures it must fail."""
    from ops_dashboard import routes_sessions

    def empty_diff(handler, sid=None, **kw):
        handler._send(200, json.dumps({"ok": True, "stat": "", "diff": ""}).encode(),
                      "application/json")

    monkeypatch.setattr(routes_sessions, "session_diff", empty_diff)
    rep = _run()
    assert "diff-matches-chat" in _failed(rep)


def test_the_branch_is_the_one_of_the_session(monkeypatch):
    """A branch that is not ``cl/<role>/<id>`` breaks the contract."""
    from ops_dashboard.sessions import worktrees

    monkeypatch.setattr(worktrees, "branch_name", lambda role, sid: f"feature/{sid}")
    rep = _run()
    assert _failed(rep), "the branch of the session is part of the contract"


def test_a_cassette_that_runs_out_of_turns_fails_the_case(tmp_path):
    from ops_dashboard.evals import script

    suite = _suite()
    case = next(c for c in suite.cases if c.key == "claim-and-write")
    cas = tmp_path / "short.json"
    cas.write_text(json.dumps({"cassette_version": 1, "kind": "script", "origin": "synthetic",
                               "turns": [{"tool": "claim", "args": {"patterns": ["app.py"]}}],
                               "response": {"text": ""}}))
    r = runner.run_case(suite, case, provider_factory=lambda su, c: script.ScriptProvider(cas))
    assert not r.passed and r.error and "unexpected_provider_call" in r.error


def test_the_ci_runs_the_suite_as_a_blocking_step():
    """The suite is run by the CI, and a failure of it fails the CI."""
    workflow = yaml.safe_load(CI.read_text(encoding="utf-8"))
    steps = workflow["jobs"]["test"]["steps"]
    runs = [s for s in steps if "ops_dashboard.evals run" in str(s.get("run", ""))]
    assert runs, "the CI does not run the offline evals"
    coding = [s for s in runs if "--suite coding" in str(s.get("run", ""))]
    assert coding, "the CI does not run the coding suite"
    for step in coding:
        assert not step.get("continue-on-error"), "the coding suite must block the CI"


def test_the_checks_of_the_coding_path():
    """The checks read the state of the session: they must fail when it is wrong."""
    from ops_dashboard.evals import checks

    code = {
        "session_id": 7,
        "role": "engineer",
        "branch": "cl/engineer/7",
        "claims": [{"pattern": "app.py", "mode": "write"}],
        "files": {"app.py": "VALUE = 2\n"},
        "base_files": {"app.py": "VALUE = 1\n"},
        "events": [{"kind": "tool.write", "payload": {"ok": True}},
                   {"kind": "integration.dry_merge",
                    "payload": {"clean": False, "conflicts": ["app.py"]}}],
        "messages": [{"kind": "conflict", "body": "conflicts in app.py"}],
        "task_status": "blocked",
        "commits": [{"sha": "abc", "subject": "cl: task #7 add",
                     "author": "agent@conductloop.invalid"}],
        "base_commits": [{"sha": "def", "subject": "init", "author": "eval@conductloop.invalid"}],
        "checkout_dirty": [],
        "diff": {"ok": True, "stat": " app.py | 2 +-\n", "diff": "+++ b/app.py\n+VALUE = 2\n"},
    }
    outcome = checks.Outcome(code=code)

    def run(spec: dict) -> bool:
        return checks.run_check(outcome, spec).passed

    assert run({"type": "code_claim", "pattern": "app.py"})
    assert not run({"type": "code_claim", "pattern": "other.py"})
    assert run({"type": "code_file", "path": "app.py", "contains": "VALUE = 2"})
    assert not run({"type": "code_file", "path": "app.py", "contains": "VALUE = 9"})
    assert run({"type": "code_file", "path": "app.py", "contains": "VALUE = 1", "where": "base"})
    assert run({"type": "code_branch", "role": "engineer"})
    assert not run({"type": "code_branch", "role": "cto"})
    assert run({"type": "code_commits", "min": 1, "message_contains": "cl: task #"})
    assert not run({"type": "code_commits", "min": 2})
    assert run({"type": "code_base_untouched"})
    assert run({"type": "code_dry_merge", "clean": False, "conflicts_include": ["app.py"]})
    assert not run({"type": "code_dry_merge", "clean": True})
    assert run({"type": "code_task_status", "value": "blocked"})
    assert not run({"type": "code_task_status", "value": "needs_review"})
    assert run({"type": "code_diff", "path": "app.py", "contains": "VALUE = 2",
                "stat_contains": "app.py"})
    assert not run({"type": "code_diff", "path": "other.py"})
    assert run({"type": "code_event", "kind": "tool.write", "ok": True})
    assert not run({"type": "code_event", "kind": "tool.write", "ok": False})
    assert run({"type": "code_message", "kind": "conflict", "contains": "app.py"})
    # A commit of the agent on the base is not an untouched base.
    code["base_commits"].append({"sha": "x", "subject": "cl: task #7",
                                 "author": "agent@conductloop.invalid"})
    assert not run({"type": "code_base_untouched"})
