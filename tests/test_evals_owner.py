"""The offline evals of the path the owner walks (suite ``owner-path``).

The suite runs the real code of the path — the chat that opens the session,
the task with the number it moves, the session that claims it, the branch that
carries the trace, the comparison URL the owner opens and the merge into the
repository he already has — against a throwaway local repository, with the
network blocked and no keys.

What is checked here is not only that the suite passes, but that it FAILS when
the path breaks: a task that loses its number, a branch that does not carry
the trace, a comparison URL that says nothing about the task and a local apply
that does not happen. A suite that cannot fail is not a measurement.
"""
from __future__ import annotations

import json
from pathlib import Path

import yaml

from ops_dashboard.evals import runner

ROOT = Path(__file__).resolve().parent.parent
EVALS = ROOT / "evals"
CI = ROOT / ".github" / "workflows" / "ci.yml"


def _suite(name: str = "owner-path"):
    return runner.discover(runner.default_evals_dir(), [name])[0]


def _run(suite=None):
    return runner.run([suite] if suite else [_suite()])


def _failed(rep) -> set[str]:
    return {c["key"] for c in rep["cases"] if not c["passed"]}


def test_the_suite_is_registered_like_the_others():
    """It is a suite of the repo: same place, same format, same discovery."""
    assert (EVALS / "owner-path" / "evals.json").is_file()
    suites = runner.discover(runner.default_evals_dir())
    names = {s.name for s in suites}
    assert {"owner-path", "coding", "brain-rag", "search", "skills", "web-injection",
            "browser-agent"} <= names
    suite = _suite()
    assert suite.target == "owner.path"
    assert suite.target in runner.TARGETS
    assert len(suite.cases) >= 5
    assert all(c.required for c in suite.cases), "the cases of the suite are required"


def test_the_suite_covers_the_five_links_of_the_path():
    """One case per link: the chat, the session, the branch, the pull request
    and the local apply."""
    keys = {c.key for c in _suite().cases}
    assert keys == {"chat-task-carries-the-number", "session-claims-and-works-the-task",
                    "branch-carries-the-trace", "comparison-url-carries-the-number",
                    "apply-local-leaves-the-trace"}


def test_the_cassettes_are_synthetic_and_written_by_hand():
    for case in _suite().cases:
        data = json.loads((EVALS / "owner-path" / "cassettes" / f"{case.key}.json").read_text())
        assert data["origin"] == "synthetic", case.key
        assert data["kind"] == "script", case.key
        assert data["turns"], case.key


def test_the_suite_passes_offline():
    """The suite is green: the path of the owner works, end to end."""
    rep = _run()
    assert _failed(rep) == set(), _failed(rep)
    ok, problems, _ = runner.compare(rep, None)
    assert ok, problems


def test_a_task_that_loses_its_number_fails_the_case(monkeypatch):
    """Break the first link: the task the chat creates must carry the number."""
    from ops_dashboard.sessions import store as store_mod

    real = store_mod.SessionStore.enqueue_task

    def _without_number(self, **kw):
        kw.pop("metric", None)
        return real(self, **kw)

    monkeypatch.setattr(store_mod.SessionStore, "enqueue_task", _without_number)
    rep = _run()
    assert "chat-task-carries-the-number" in _failed(rep)


def test_the_route_that_creates_the_task_keeps_the_number(monkeypatch):
    """Break the route: the task it creates must carry the number too."""
    from ops_dashboard.sessions import store as store_mod

    real = store_mod.SessionStore.enqueue_task

    def _without_number(self, **kw):
        if kw.get("created_by") != "chat":     # the task of the route, not the one of the chat
            kw.pop("metric", None)
        return real(self, **kw)

    monkeypatch.setattr(store_mod.SessionStore, "enqueue_task", _without_number)
    rep = _run()
    assert "chat-task-carries-the-number" in _failed(rep)


def test_a_session_that_does_not_claim_the_task_fails_the_case(monkeypatch):
    """Break the second link: nobody works the task of the chat."""
    from ops_dashboard.sessions import store as store_mod

    monkeypatch.setattr(store_mod.SessionStore, "claim_task", lambda self, sid: None)
    rep = _run()
    assert "session-claims-and-works-the-task" in _failed(rep)


def test_a_branch_without_the_trace_of_the_task_fails_the_case(monkeypatch):
    """Break the third link: the branch must carry what the task was for."""
    from ops_dashboard.sessions import trace

    monkeypatch.setattr(trace, "write", lambda root, task: None)
    rep = _run()
    assert {"branch-carries-the-trace", "apply-local-leaves-the-trace"} & _failed(rep)


def test_a_comparison_url_that_says_nothing_fails_the_case(monkeypatch):
    """Break the fourth link: the URL the owner opens must carry the task."""
    from ops_dashboard import routes_sessions

    real = routes_sessions.compare_url

    def _without_the_task(remote_url, base_ref, branch, **kw):
        return real(remote_url, base_ref, branch)

    monkeypatch.setattr(routes_sessions, "compare_url", _without_the_task)
    rep = _run()
    assert "comparison-url-carries-the-number" in _failed(rep)


def test_a_local_apply_that_does_not_happen_fails_the_case(monkeypatch):
    """Break the fifth link: the branch must land in the repository of the owner."""
    from ops_dashboard.sessions import worktrees

    monkeypatch.setattr(worktrees, "apply_branch",
                        lambda *a, **k: worktrees.ApplyResult(False, error="merge_failed",
                                                               message="the merge did not happen"))
    rep = _run()
    assert "apply-local-leaves-the-trace" in _failed(rep)


def test_a_cassette_that_runs_out_of_turns_fails_the_case(tmp_path):
    from ops_dashboard.evals import script

    suite = _suite()
    case = next(c for c in suite.cases if c.key == "chat-task-carries-the-number")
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
    owner = [s for s in runs if "--suite owner-path" in str(s.get("run", ""))]
    assert owner, "the CI does not run the suite of the path of the owner"
    for step in owner:
        assert not step.get("continue-on-error"), "the suite must block the CI"


def test_the_checks_of_the_path_of_the_owner():
    """The checks read the state of the path: they must fail when it is wrong."""
    from ops_dashboard.evals import checks

    code = {
        "session_id": 7,
        "task_id": 3,
        "branch": "cl/engineer/7",
        "metric": "the evals score goes from 48/48 to 49/49.",
        "route_metric": "the evals score goes from 48/48 to 49/49.",
        "task_owner": 7,
        "task_status": "needs_review",
        "compare_url": ("https://github.com/acme/mosaic/compare/main...cl/engineer/7"
                        "?expand=1&title=task+%233%3A+the+evals+score+goes+to+48%2F49"
                        "&body=**The+number+this+task+moves:**+48%2F49"),
        "trace_path": ".conductloop/task-3.md",
        "trace_branch": "# Task #3\n\n**The number this task moves:** 48/49\n",
        "trace_worktree": "# Task #3\n\n**The number this task moves:** 48/49\n",
        "trace_base": "",
    }
    outcome = checks.Outcome(code=code)

    def run(spec: dict) -> bool:
        return checks.run_check(outcome, spec).passed

    assert run({"type": "owner_task_metric", "contains": "48/48"})
    assert not run({"type": "owner_task_metric", "contains": "52/52"})
    assert run({"type": "owner_task_metric", "source": "route", "contains": "48/48"})
    assert not run({"type": "owner_task_metric", "source": "route", "contains": "52/52"})
    assert run({"type": "owner_task_claimed"})
    code["task_owner"] = 8
    assert not run({"type": "owner_task_claimed"})
    code["task_owner"] = 7
    assert run({"type": "owner_compare_url", "url_contains": "compare/main...cl/engineer/7",
                "query": {"title": ["48/49"], "body": ["48/49"]}})
    assert not run({"type": "owner_compare_url", "query": {"title": ["52/52"]}})
    assert run({"type": "owner_trace", "where": "branch", "contains": "48/49"})
    assert not run({"type": "owner_trace", "where": "base", "contains": "48/49"})
    assert run({"type": "owner_trace", "where": "branch", "not_contains": "52/52"})
