"""The preview of a task: what it would touch, what it would cost (task #307).

It is the "behavior preview" the field points at as P2 and that only Dust
answers: the action is shown before it is allowed to happen. The preview is
real, not a simulation — the files are the files of the repository, the
claims are the claims in flight, the policy is the policy that will be
applied and the cap is the cap of the day.

What is checked here:

* the files a task names are looked for in the repository, and the lines
  that mention the task come first (the line that names the most words of
  the task is the one that matters);
* a path that another session holds is a conflict, and the protected paths
  of the policy are forbidden;
* the cost says the cap of the day and what is left of it;
* the preview never raises: a repository that cannot be read is a note.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from test_sessions_api import api  # noqa: F401  (the fixture of the real HTTP server)

from ops_dashboard.sessions import SessionStore, limits, preview


@pytest.fixture()
def env(tmp_path, monkeypatch):
    dbp = tmp_path / "s.db"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(dbp))
    from ops_dashboard import db

    monkeypatch.setattr(db, "DB_PATH", dbp)
    db.init_db()
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("VALUE = 1\n\n# the reconciliation of the queue\n",
                                 encoding="utf-8")
    (repo / "other.py").write_text("OTHER = 2\n", encoding="utf-8")
    store = SessionStore()
    store.mark_repo(str(repo))
    sid = store.create_session(name="s", role="s", provider="openai", model="m",
                               repo_path=str(repo), base_ref="main", budget_cost_cents=500,
                               max_iterations=limits.DEFAULT_MAX_ITERATIONS)
    yield {"store": store, "repo": repo, "session": sid}


def _preview(env, **kwargs):
    store = env["store"]
    session = store.get_session(env["session"])
    return preview.preview(store, repo_path=str(env["repo"]), session=session, **kwargs)


# ── the files ──────────────────────────────────────────────────────────────

def test_the_preview_finds_the_files_the_task_names(env):
    answer = _preview(env, title="Fix the reconciliation", path_list=["app.py", "missing.py"])

    paths = {p["path"]: p for p in answer["paths"]}
    assert paths["app.py"]["exists"] is True
    assert paths["app.py"]["size"] > 0
    assert paths["missing.py"]["exists"] is False


def test_the_lines_that_mention_the_task_come_first(env):
    answer = _preview(env, title="the reconciliation of the queue", path_list=["app.py"])

    matches = answer["paths"][0]["matches"]
    assert matches, answer["paths"]
    assert matches[0]["hits"] >= matches[-1]["hits"]
    assert any("reconciliation" in m["text"] for m in matches)


def test_a_task_without_a_path_says_nothing_about_the_files(env):
    answer = _preview(env, title="a task without paths")

    assert answer["paths"] == []
    assert answer["notes"], answer


def test_the_preview_never_reads_outside_the_repository(env, tmp_path):
    outside = tmp_path / "secret.md"
    outside.write_text("nothing of yours\n", encoding="utf-8")

    answer = _preview(env, title="a task", path_list=["../secret.md"])

    assert answer["paths"][0]["exists"] is False


# ── the claims and the policy ──────────────────────────────────────────────

def test_a_path_that_another_session_holds_is_a_conflict(env):
    store = env["store"]
    other = store.create_session(name="other", role="other", provider="openai", model="m",
                                 repo_path=str(env["repo"]), base_ref="main",
                                 budget_cost_cents=100, max_iterations=limits.DEFAULT_MAX_ITERATIONS)
    store.claim_paths(other, ["app.py"])

    answer = _preview(env, title="a task", path_list=["app.py"])

    item = answer["paths"][0]
    assert item["conflict"] is True
    assert item["claimed_by"] == other
    assert "another session holds it" in item["why"]


def test_a_path_the_policy_protects_is_forbidden(env, monkeypatch):
    from ops_dashboard import safety_policy

    monkeypatch.setattr(safety_policy, "get_block_rules",
                        lambda: {"protected_paths": ["*.env"], "blocked_commands": [],
                                 "updated_at": 0})

    answer = _preview(env, title="a task", path_list=["secrets.env"])

    item = answer["paths"][0]
    assert item["blocked"] is True
    assert "protects" in item["why"]


# ── the cost and the gates ─────────────────────────────────────────────────

def test_the_cost_says_the_cap_of_the_day_and_what_is_left(env):
    answer = _preview(env, title="a task")

    assert "cap_cents" in answer["cost"]
    assert answer["cost"]["currency"] == limits.BUDGET_CURRENCY
    assert answer["cost"]["session_cents"] == 500


def test_the_gates_are_named(env):
    answer = _preview(env, title="a task")

    assert answer["gates"], answer
    assert any("dry-merge" in g for g in answer["gates"])


def test_the_preview_never_raises(env):
    class Broken:
        def active_claims(self, *a, **k):
            raise RuntimeError("the disk is gone")

    answer = preview.preview(Broken(), title="a task", path_list=["app.py"],
                             repo_path=str(env["repo"]))

    assert answer["paths"], answer
    assert answer["paths"][0]["exists"] is True


def test_a_repository_that_is_not_there_is_a_note(env):
    answer = preview.preview(env["store"], title="a task", path_list=["app.py"],
                             repo_path=str(Path(env["repo"]).parent / "gone"))

    assert answer["paths"][0]["exists"] is False
    assert any("not there any more" in n for n in answer["notes"]), answer["notes"]


# ── the route ───────────────────────────────────────────────────────────────

def test_the_route_answers_with_the_preview(api):  # noqa: F811
    call = api["call"]

    st, r = call("POST", "/api/sessions/preview",
                 {"title": "a task", "prompt": "do it", "paths": ["app.py"]})

    assert st == 200, r
    assert r["ok"] is True
    assert "preview" in r
    assert "paths" in r["preview"]
    assert "cost" in r["preview"]


def test_the_route_refuses_a_body_that_is_not_a_list_of_paths(api):  # noqa: F811
    call = api["call"]

    st, r = call("POST", "/api/sessions/preview", {"paths": "app.py"})

    assert st == 400, r
    assert r["error"] == "validation_error", r
