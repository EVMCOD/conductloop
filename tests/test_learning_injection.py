"""What the sessions learn, and what they do with it (task #19).

The loop of the learning system has two ends, and this file pins both.

* The **injection**: the rules the owner approved go into the *first* prompt
  of a task — at most five of them, in a compact block — and the event
  ``learning.lessons_injected`` says what went in.
* The **measurement**: when a task that had rules injected ends, the result
  is written down (``helpful`` when it came through, ``neutral`` when it
  failed), so the app can tell which rules really make the sessions succeed
  and which ones are only noise.

The people in the fixtures are fictional on purpose (``alex``, ``northwind``):
no name of the team is used here.
"""
from __future__ import annotations

import json
import os
import socket
import sqlite3
import subprocess
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from ops_dashboard.sessions import SessionStore, limits
from ops_dashboard.sessions import worktrees as W
from ops_dashboard.sessions.runner import SessionRunner

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_NOSYSTEM": "1"}

# The block the runner puts in the first prompt of a task.
BLOCK = "Lessons from previous sessions"


def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True, env={**os.environ, **GIT_ENV, "HOME": str(cwd)}).stdout


@pytest.fixture()
def tmpdb(tmp_path, monkeypatch):
    from ops_dashboard import db
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "learn.db")
    db.init_db()
    return db


# ── migration 47 ───────────────────────────────────────────────────────────

def test_migration_47_creates_the_outcomes_table():
    from ops_dashboard import migrations
    conn = sqlite3.connect(":memory:")
    applied = migrations.run_migrations(conn)
    assert 47 in [v for v, _ in applied]
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "learning_outcomes" in tables
    assert migrations.run_migrations(conn) == []  # idempotent


def test_the_outcomes_table_only_accepts_a_known_verdict():
    from ops_dashboard import migrations
    conn = sqlite3.connect(":memory:")
    migrations.run_migrations(conn)
    ins = ("INSERT INTO learning_outcomes (kind, ref_id, outcome, session_id, task_id,"
           " created_at) VALUES (?, 1, ?, 1, 1, 0)")
    conn.execute(ins, ("lesson", "helpful"))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(ins, ("lesson", "maybe"))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(ins, ("rule", "helpful"))
    # The same rule in the same task has one verdict: the upsert replaces it.
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(ins, ("lesson", "neutral"))
    conn.execute("INSERT INTO learning_outcomes (kind, ref_id, outcome, session_id, task_id,"
                 " created_at) VALUES ('lesson', 1, 'neutral', 1, 1, 0)"
                 " ON CONFLICT(kind, ref_id, session_id, task_id) DO UPDATE SET outcome = 'neutral'")
    rows = conn.execute("SELECT outcome FROM learning_outcomes").fetchall()
    assert [r[0] for r in rows] == ["neutral"]


# ── the selection: what goes into the prompt ──────────────────────────────

def _manual_lesson(text: str, scope: str = "global") -> dict:
    """An active lesson (the owner's own click is the approval)."""
    from ops_dashboard.learning import lessons
    return lessons.create_manual(text, scope=scope)


def _approved_observation(repo_path: str, reason: str) -> dict:
    """One observation of this repository that the owner turned into a lesson."""
    from ops_dashboard.learning import observations
    obs = observations.record("blocked", reason, repo_path=repo_path)
    assert obs is not None
    lesson = observations.approve_as_lesson(int(obs["id"]))
    return {"observation": obs, "lesson": lesson}


def test_only_the_rules_the_owner_approved_are_selected(tmpdb):
    """A rule nobody approved is not a rule yet: it waits for a click."""
    from ops_dashboard.learning import lessons, observations
    _manual_lesson("Always run the tests before you finish.")
    proposed = lessons.propose("Never touch the migrations by hand.",
                               scope="global", source_kind="manual")
    assert proposed["status"] == "proposed"
    items = observations.select_for_session("do the thing", "/Users/alex/repo")
    texts = [i["text"] for i in items]
    assert texts == ["Always run the tests before you finish."]
    assert all(i["kind"] == "lesson" for i in items)


def test_the_block_holds_at_most_five_rules(tmpdb):
    """The block goes into the first prompt of a task: it has to stay small.

    Five, not three: the rules this repository learned on its own and the
    standing rules of whoever directs the loop have to fit in the same block,
    and with three slots one of the two was left out on most tasks.
    """
    from ops_dashboard.learning import observations
    for n in range(7):
        _manual_lesson(f"Rule number {n} of the repository.")
    items = observations.select_for_session("do the thing", "/Users/alex/repo")
    assert len(items) == 5
    assert observations.MAX_INJECT == 5
    # A caller may ask for more, but never for an unbounded block.
    assert len(observations.select_for_session("do the thing", "/Users/alex/repo", limit=10)) == 7


def test_the_observations_of_the_repository_come_first(tmpdb):
    """The pattern of *this* repository is more specific than a global rule."""
    from ops_dashboard.learning import observations
    _approved_observation("/Users/alex/repo", "dry-merge conflict with base")
    _approved_observation("/Users/alex/repo", "worktree: could not be used")
    _manual_lesson("A global rule.")
    items = observations.select_for_session("do the thing", "/Users/alex/repo")
    assert len(items) == 3
    assert [i["kind"] for i in items] == ["observation", "observation", "lesson"]
    assert items[0]["id"] != items[1]["id"]


def test_the_failures_of_this_repository_have_a_signature_each(tmpdb):
    """The four ways these sessions really failed are four different rules.

    Before task #155 every one of them was the same signature ("other") and
    every one of them became the same useless sentence: "this repository
    failed the same way N times". A rule has to say what to do differently.
    """
    from ops_dashboard.learning import observations
    cases = {
        "Claude Code ran for more than 45 min": "timeout",
        "API Error: Request rejected (429) · Token Plan usage limit reached": "token_limit",
        "API Error: API returned an empty or malformed response": "malformed_response",
        "the in-app browser is not available (desktop app, macOS 14+)": "browser_unavailable",
        "the agent changed nothing": "empty_diff",
    }
    for reason, signature in cases.items():
        assert observations.classify(reason) == signature, reason
        # Every signature has an advice: the rule says what to do next time.
        assert observations.advice(signature), signature
    # The signatures that were already there keep their meaning.
    assert observations.classify("dry-merge conflict with base") == "dry_merge_conflict"
    assert observations.classify("iteration limit (60) reached") == "iteration_limit"


def test_a_rule_that_is_too_long_is_cut_at_a_word(tmpdb):
    """A rule cut in the middle of a word is a rule that may not be followed."""
    from ops_dashboard.learning import observations
    long_text = ("One task, one objective, one number: say which number of the product the task moves "
                 "(an eval score, the share of routes that answer 500, or a time). If the task names "
                 "no number at all, do not start the work: ask for the number first, and write it "
                 "down in the task title so the next session sees it too.")
    line = observations._compact(long_text)
    assert len(line) <= observations.MAX_LINE
    assert line.endswith("…")
    # The cut is at a word: what came before the mark is the start of the
    # text, and the character right after it is a space.
    assert long_text.startswith(line[:-1])
    assert long_text[len(line[:-1])] == " "
    # A rule that fits is not touched.
    assert observations._compact("Short rule.") == "Short rule."


def test_the_block_says_lessons_from_previous_sessions(tmpdb):
    """The block is a rule, not a paragraph: a heading and one line per rule."""
    from ops_dashboard.learning import observations
    _manual_lesson("Rebase before writing.")
    items = observations.select_for_session("do the thing", "/Users/alex/repo")
    block = observations.prompt_block(items)
    assert block.startswith(BLOCK)
    assert "- Rebase before writing." in block
    assert len(block.splitlines()) == 2
    # No rules, no block.
    assert observations.prompt_block([]) == ""


# ── the injection in the runner ────────────────────────────────────────────

class Scripted:
    """Replies from a list; records what it was sent."""

    name = "openai"
    model = "m"
    last_usage = None

    def __init__(self, replies):
        self.replies, self.calls = list(replies), []

    def ask(self, system, messages, **kw):
        self.calls.append([dict(m) for m in messages])
        return self.replies.pop(0) if self.replies else json.dumps({"final": "done"})


@pytest.fixture()
def env(tmp_path, monkeypatch):
    dbp = tmp_path / "s.db"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(dbp))
    from ops_dashboard import db

    monkeypatch.setattr(db, "DB_PATH", dbp)
    db.init_db()
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("x = 1\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "init")
    monkeypatch.setenv(W.WORKTREES_ENV, str(tmp_path / "wt-root"))
    store = SessionStore()
    store.mark_repo(str(repo))
    store.set_model_price("openai", "m", in_cents_per_mtok=0, out_cents_per_mtok=10_000)
    store.set_model_price("anthropic", "m", in_cents_per_mtok=0, out_cents_per_mtok=10_000)

    def session(name="s", provider="openai"):
        sid = store.create_session(name=name, role=name, provider=provider, model="m",
                                   repo_path=str(repo), base_ref="main", budget_cost_cents=10_000,
                                   max_iterations=limits.DEFAULT_MAX_ITERATIONS)
        info = W.create(repo, "main", session_id=sid, role=name)
        store.set_session_worktree(sid, info.path, info.branch)
        return sid

    return {"store": store, "repo": repo, "session": session}


def _writes_and_finishes(path="src/app.py", content="x = 2\n"):
    return [
        json.dumps({"tool": "claim", "args": {"patterns": [path]}}),
        json.dumps({"tool": "write_file", "args": {"path": path, "content": content}}),
        json.dumps({"final": "done"}),
    ]


def _run_task(env, sid, prov):
    store = env["store"]
    runner = SessionRunner(store, sid, provider_factory=lambda s: prov)
    return runner.run_task(store.claim_task(sid))


def _session_with_task(env, title="do it"):
    store = env["store"]
    sid = env["session"]()
    store.enqueue_task(title=title, prompt="do it", assigned_session_id=sid)
    return sid


def test_the_first_prompt_of_a_task_carries_the_lessons(env):
    """The rules go into the FIRST prompt of the task: they are about this
    task, not about the tools."""
    _manual_lesson("Rebase before writing.")
    sid = _session_with_task(env)
    prov = Scripted(_writes_and_finishes())
    _run_task(env, sid, prov)
    first_prompt = prov.calls[0][0]["content"]
    assert BLOCK in first_prompt
    assert "- Rebase before writing." in first_prompt
    # The task itself is still there, before the block.
    assert first_prompt.index("do it") < first_prompt.index(BLOCK)


def test_a_task_without_rules_has_no_block(env):
    """Nothing approved, nothing in the prompt."""
    sid = _session_with_task(env)
    prov = Scripted(_writes_and_finishes())
    _run_task(env, sid, prov)
    assert BLOCK not in prov.calls[0][0]["content"]


def test_the_event_says_what_went_in(env):
    """The timeline of the session shows the injection, so nobody has to
    guess why the agent knew something."""
    _manual_lesson("Rebase before writing.")
    _approved_observation(str(env["repo"]), "dry-merge conflict with base")
    sid = _session_with_task(env)
    _run_task(env, sid, Scripted(_writes_and_finishes()))
    events = [e for e in env["store"].list_events(sid) if e["kind"] == "learning.lessons_injected"]
    assert len(events) == 1
    payload = json.loads(events[0]["payload"])
    assert payload["count"] == len(payload["lessons"]) + len(payload["observations"])
    assert payload["count"] >= 1
    assert payload["lessons"] or payload["observations"]
    # The event belongs to the task that was injected into.
    assert events[0]["task_id"] is not None


def test_the_agent_cli_carries_the_same_block(env, monkeypatch):
    """Both runners start knowing what the last ones learned."""
    from ops_dashboard.sessions import agent_cli

    _manual_lesson("Rebase before writing.")
    sid = env["session"](provider="anthropic")
    env["store"].enqueue_task(title="do it", prompt="do it", assigned_session_id=sid)
    seen: dict = {}

    class Fake:
        name = "anthropic"
        model = "m"
        api_key = "sk-test"

        def ask(self, *_a, **_k):  # pragma: no cover - never called
            return "{}"

    def fake_run(self, cmd, cwd, env, task, *, kill_without_write=True, deadline=None):
        seen["cmd"] = list(cmd)
        Path(cwd, "src", "app.py").write_text("x = 2\n")
        return {"report": "done", "turns": 1}

    monkeypatch.setattr(agent_cli, "find_claude", lambda: "/usr/bin/true")
    monkeypatch.setattr(agent_cli.AgentCliRunner, "_run", fake_run)
    runner = agent_cli.AgentCliRunner(env["store"], sid, provider_factory=lambda s: Fake())
    runner.run_task(env["store"].claim_task(sid))
    prompt = seen["cmd"][-1]
    assert BLOCK in prompt
    assert "- Rebase before writing." in prompt
    # The same event as the built-in runner writes.
    events = [e for e in env["store"].list_events(sid) if e["kind"] == "learning.lessons_injected"]
    assert len(events) == 1


# ── the endpoints: approve and discard ────────────────────────────────────

def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture
def server(tmpdb):
    from ops_dashboard.server import DashboardHandler

    class _Quiet(DashboardHandler):
        def log_message(self, *_a):
            pass

    port = _free_port()
    srv = ThreadingHTTPServer(("127.0.0.1", port), _Quiet)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        srv.shutdown()
        srv.server_close()


def _req(url, method="GET", body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    head = {"Content-Type": "application/json"} if data else {}
    head.update(headers or {})
    req = urllib.request.Request(url, data=data, method=method, headers=head)
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_approving_an_observation_makes_an_active_lesson(server, tmpdb):
    """The click IS the approval: the lesson is created active."""
    from ops_dashboard.learning import lessons, observations
    obs = observations.record("blocked", "dry-merge conflict with base",
                              repo_path="/Users/alex/repo")
    st, body = _req(server + "/api/learning/observations/approve", "POST", {"id": obs["id"]})
    assert st == 200
    data = json.loads(body)
    assert data["ok"] is True
    lesson = data["lesson"]
    assert lesson["status"] == "active"
    assert lessons.get(int(lesson["id"]))["text"] == observations.lesson_text(obs)
    # The observation is not offered again: it became a lesson.
    assert observations.recent_lessons()["items"] == []
    # Approving it twice does not make a second lesson.
    st, body = _req(server + "/api/learning/observations/approve", "POST", {"id": obs["id"]})
    assert st == 200
    assert json.loads(body)["lesson"]["id"] == lesson["id"]


def test_dismissing_an_observation_throws_it_away(server, tmpdb):
    """The other end of the click: it was never a lesson."""
    from ops_dashboard.learning import lessons, observations
    obs = observations.record("blocked", "worktree: could not be used",
                              repo_path="/Users/alex/repo")
    st, body = _req(server + "/api/learning/observations/dismiss", "POST", {"id": obs["id"]})
    assert st == 200
    assert json.loads(body) == {"ok": True, "dismissed": True}
    assert observations.recent_lessons()["items"] == []
    assert lessons.list_lessons() == []
    # It stays dismissed.
    st, _ = _req(server + "/api/learning/observations/dismiss", "POST", {"id": obs["id"]})
    assert st == 200


def test_the_observation_endpoints_refuse_a_bad_id(server, tmpdb):
    st, body = _req(server + "/api/learning/observations/approve", "POST", {"id": "one"})
    assert st == 400 and json.loads(body)["error"] == "bad_id"
    st, body = _req(server + "/api/learning/observations/dismiss", "POST", {"id": 9999})
    assert st == 404 and json.loads(body)["error"] == "not_found"
    # A body that is not an object is refused too.
    st, _ = _req(server + "/api/learning/observations/approve", "POST", "nope")
    assert st in (400, 413, 404)


def test_the_observation_endpoints_are_local_only(server, tmpdb):
    """They say how the owner works: a relayed request gets nothing."""
    obs_id = 1
    for path in ("/api/learning/observations/approve", "/api/learning/observations/dismiss"):
        st, _ = _req(server + path, "POST", {"id": obs_id},
                     headers={"X-Forwarded-For": "203.0.113.9"})
        assert st in (401, 403), path


# ── the measurement: did the rules help? ──────────────────────────────────

def test_a_task_that_came_through_is_counted_as_helpful(env):
    """The task ended in ``needs_review``: the work came through."""
    from ops_dashboard.learning import impact
    _manual_lesson("Rebase before writing.")
    sid = _session_with_task(env)
    _run_task(env, sid, Scripted(_writes_and_finishes()))
    report = impact.report()
    assert report["total"] == 1
    assert report["helpful"] == 1
    assert report["neutral"] == 0
    item = report["items"][0]
    assert item["kind"] == "lesson"
    assert item["helpful"] == 1
    assert item["rate"] == 100.0
    # One task is a coincidence, not a signal.
    assert report["enough"] is False


def test_a_task_that_failed_is_counted_as_neutral(env):
    """The task was blocked by a conflict with the base: the rules did not
    save it (and they were not the reason either)."""
    from ops_dashboard.learning import impact
    _manual_lesson("Rebase before writing.")
    sid = _session_with_task(env)
    repo = env["repo"]
    # The base branch moves on the same file: the merge conflicts.
    (repo / "src" / "app.py").write_text("x = 3\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "other change")
    out = _run_task(env, sid, Scripted(_writes_and_finishes()))
    assert out.task_status == "blocked"
    report = impact.report()
    assert report["total"] == 1
    assert report["neutral"] == 1
    assert report["helpful"] == 0
    assert report["items"][0]["rate"] == 0.0


def test_the_report_says_which_rules_helped(tmpdb):
    """Two rules, two verdicts: the report puts the useful one first."""
    from ops_dashboard.learning import impact
    good = _manual_lesson("The rule that helps.")
    bad = _manual_lesson("The rule that does not.")
    impact.record("helpful", lesson_ids=[good["id"]], session_id=1, task_id=1)
    impact.record("neutral", lesson_ids=[bad["id"]], session_id=1, task_id=2)
    report = impact.report()
    assert report["total"] == 2
    assert report["helpful"] == 1 and report["neutral"] == 1
    assert report["rate"] == 50.0
    assert [i["id"] for i in report["items"]] == [good["id"], bad["id"]]
    assert report["items"][0]["rate"] == 100.0
    assert report["items"][1]["rate"] == 0.0


def test_a_blocked_task_leaves_an_observation(env):
    """The task failed: the repository learns from it.

    This is the guarantee the loop did not have for two months: 25 tasks
    ended ``blocked`` and not one of them left a trace (task #155).
    """
    from ops_dashboard.learning import observations
    sid = _session_with_task(env)
    repo = env["repo"]
    # The base branch moves on the same file: the merge conflicts.
    (repo / "src" / "app.py").write_text("x = 3\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "other change")
    out = _run_task(env, sid, Scripted(_writes_and_finishes()))
    assert out.task_status == "blocked"
    items = observations.recent_lessons()["items"]
    assert items, "a blocked task left no observation"
    assert items[0]["signature"] == "dry_merge_conflict"
    # And the rule that comes out of it says what to do next time.
    assert observations.advice(items[0]["signature"])


def test_the_verdict_of_the_owner_is_written_down_even_if_the_session_did_not_report(env):
    """The owner kept the work: that verdict measures the rules too.

    The session that ran the task may never have said how it ended (it
    crashed, it was resumed by another process, its branch was merged by
    hand). The verdict of the owner is the authoritative one, so it is
    written even when nothing else was (task #155).
    """
    from ops_dashboard import db
    from ops_dashboard.learning import impact
    _manual_lesson("Rebase before writing.")
    sid = _session_with_task(env)
    _run_task(env, sid, Scripted(_writes_and_finishes()))
    task = env["store"].list_tasks(session_id=sid)[0]
    assert task["status"] == "needs_review"
    # The session never reported the end of the task: no verdict is written.
    with db.db() as conn:
        conn.execute("DELETE FROM learning_outcomes")
    assert impact.report()["total"] == 0
    # The owner keeps the work: the verdict is written now.
    assert env["store"].review_task(task["id"], accept=True, note="good")
    report = impact.report()
    assert report["total"] == 1
    assert report["helpful"] == 1
    assert report["neutral"] == 0


def test_the_verdict_of_a_task_replaces_the_one_it_had(env):
    """A task that reached ``needs_review`` and was then rejected by the
    owner was not helpful after all."""
    from ops_dashboard.learning import impact
    _manual_lesson("Rebase before writing.")
    sid = _session_with_task(env)
    _run_task(env, sid, Scripted(_writes_and_finishes()))
    assert impact.report()["helpful"] == 1
    task = env["store"].list_tasks(session_id=sid)[0]
    assert task["status"] == "needs_review"
    assert env["store"].review_task(task["id"], accept=False, note="not what I asked for")
    report = impact.report()
    assert report["total"] == 1
    assert report["helpful"] == 0
    assert report["neutral"] == 1


def test_the_impact_endpoint_is_local_only_and_says_the_numbers(server, tmpdb):
    from ops_dashboard.learning import impact
    lesson = _manual_lesson("The rule that helps.")
    impact.record("helpful", lesson_ids=[lesson["id"]], session_id=1, task_id=1)
    st, body = _req(server + "/api/learning/impact")
    assert st == 200
    data = json.loads(body)
    assert data["ok"] is True
    assert data["total"] == 1 and data["helpful"] == 1
    assert data["items"][0]["id"] == lesson["id"]
    st, _ = _req(server + "/api/learning/impact", headers={"X-Forwarded-For": "203.0.113.9"})
    assert st in (401, 403)


# ── the measurement: a task that had to be rescued (task #167) ────────────

def test_a_task_that_came_through_and_was_never_rescued_is_still_helpful(env):
    """The session brought the task and nobody had to carry it by hand."""
    from ops_dashboard.learning import impact
    _manual_lesson("Rebase before writing.")
    sid = _session_with_task(env)
    _run_task(env, sid, Scripted(_writes_and_finishes()))
    task = env["store"].list_tasks(session_id=sid)[0]
    assert task["status"] == "needs_review"
    # The owner keeps the work: nothing was rescued, the rules carried it.
    assert env["store"].review_task(task["id"], accept=True, note="good")
    report = impact.report()
    assert report["total"] == 1
    assert report["helpful"] == 1
    assert report["neutral"] == 0
    assert report["rescued"] == 0
    assert report["rate"] == 100.0


def test_a_task_that_failed_and_was_rescued_is_not_a_success_of_the_rules(env):
    """The session failed and a hand carried the task: the rules did not.

    This is what the batch of 12 Dec 2026 did three times: the session
    closed itself with a false verdict, the director took the work out of
    the worktree and committed it by hand, and the owner accepted the
    review. The rules that were in the task did not carry it, so the
    verdict of the session stands and the rescue is a fact of its own.
    """
    from ops_dashboard.learning import impact
    _manual_lesson("Rebase before writing.")
    sid = _session_with_task(env)
    repo = env["repo"]
    # The base branch moves on the same file: the merge conflicts.
    (repo / "src" / "app.py").write_text("x = 3\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "other change")
    out = _run_task(env, sid, Scripted(_writes_and_finishes()))
    assert out.task_status == "blocked"
    # The rules did not carry the task.
    assert impact.report()["neutral"] == 1
    # Somebody finished it by hand: the task is offered for review and the
    # owner accepts it.
    task = env["store"].list_tasks(session_id=sid)[0]
    assert env["store"].set_task_status(task["id"], sid, "needs_review")
    assert env["store"].review_task(task["id"], accept=True, note="the work is there")
    report = impact.report()
    # The verdict of the owner does not turn the failure into a success of
    # the rules: the rescue is written down as its own fact.
    assert report["total"] == 1
    assert report["helpful"] == 0
    assert report["neutral"] == 0
    assert report["rescued"] == 1
    assert report["rate"] == 0.0


def test_a_task_that_failed_and_was_not_rescued_is_neutral(env):
    """Nobody carried it: the failure is the failure."""
    from ops_dashboard.learning import impact
    _manual_lesson("Rebase before writing.")
    sid = _session_with_task(env)
    repo = env["repo"]
    (repo / "src" / "app.py").write_text("x = 3\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "other change")
    out = _run_task(env, sid, Scripted(_writes_and_finishes()))
    assert out.task_status == "blocked"
    report = impact.report()
    assert report["total"] == 1
    assert report["helpful"] == 0
    assert report["neutral"] == 1
    assert report["rescued"] == 0
    assert report["rate"] == 0.0


def test_the_report_shows_both_numbers_and_says_the_sample_is_small(tmpdb):
    """The three cases in one report: what came through, what failed and
    what had to be rescued — and the sample size next to the rate."""
    from ops_dashboard.learning import impact
    lesson = _manual_lesson("The rule.")
    # A task that came through, a task that failed, and a task that failed
    # and that somebody finished by hand.
    impact.record("helpful", lesson_ids=[lesson["id"]], session_id=1, task_id=1)
    impact.record("neutral", lesson_ids=[lesson["id"]], session_id=1, task_id=2)
    impact.record("neutral", lesson_ids=[lesson["id"]], session_id=1, task_id=3)
    impact.record("helpful", lesson_ids=[lesson["id"]], session_id=1, task_id=3, by_hand=True)
    report = impact.report()
    assert report["total"] == 3
    assert report["helpful"] == 1
    assert report["neutral"] == 1
    assert report["rescued"] == 1
    # The rate counts only the tasks that came through without a rescue: the
    # task that a hand carried is in the sample and is not a success.
    assert report["rate"] == round(100.0 / 3, 1)
    item = report["items"][0]
    assert item["helpful"] == 1 and item["neutral"] == 1 and item["rescued"] == 1
    assert item["total"] == 3
    assert item["rate"] == round(100.0 / 3, 1)
    # Three tasks is a trend, not a rule: the report says so.
    assert report["enough"] is False
    assert item["enough"] is False


def test_the_report_reads_nothing_into_a_small_sample(tmpdb):
    """Below the sample size the rate is a coincidence: the report says it."""
    from ops_dashboard.learning import impact
    lesson = _manual_lesson("The rule.")
    for i in range(impact.MIN_SAMPLE - 1):
        impact.record("helpful", lesson_ids=[lesson["id"]], session_id=1, task_id=i + 1)
    report = impact.report()
    assert report["total"] == impact.MIN_SAMPLE - 1
    assert report["enough"] is False
    impact.record("helpful", lesson_ids=[lesson["id"]], session_id=1, task_id=100)
    report = impact.report()
    assert report["total"] == impact.MIN_SAMPLE
    assert report["enough"] is True


def test_the_verdict_of_a_session_that_was_resumed_replaces_its_own(tmpdb):
    """A session that was resumed and did the work itself is not a rescue.

    The rules carried the task the second time: the verdict of the session
    replaces the failure it had before, and nothing is counted as rescued.
    """
    from ops_dashboard.learning import impact
    lesson = _manual_lesson("The rule.")
    impact.record("neutral", lesson_ids=[lesson["id"]], session_id=1, task_id=7)
    impact.record("helpful", lesson_ids=[lesson["id"]], session_id=1, task_id=7)
    report = impact.report()
    assert report["total"] == 1
    assert report["helpful"] == 1
    assert report["rescued"] == 0


def test_migration_52_marks_the_tasks_that_a_hand_carried():
    """The rows the loop measured wrong are repaired.

    A task whose session failed and that the owner accepted afterwards was
    counted as a success of the rules. It is now what it was: a failure
    that a hand carried.
    """
    from ops_dashboard import migrations
    conn = sqlite3.connect(":memory:")
    migrations.run_migrations(conn)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(learning_outcomes)")]
    assert "rescued" in cols
    # A task whose session said "blocked" and that the owner accepted.
    conn.execute("INSERT INTO session_events (session_id, task_id, kind, payload, created_at)"
                 " VALUES (1, 5, 'session.waiting_human', ?, 1)",
                 (json.dumps({"reason": "the agent changed nothing", "task_status": "blocked"}),))
    conn.execute("INSERT INTO session_events (session_id, task_id, kind, payload, created_at)"
                 " VALUES (1, 5, 'task.reviewed', ?, 2)", (json.dumps({"decision": "accept"}),))
    conn.execute("INSERT INTO learning_outcomes (kind, ref_id, outcome, session_id, task_id,"
                 " created_at) VALUES ('lesson', 1, 'helpful', 1, 5, 1)")
    migrations._mig_52_learning_outcomes_rescued(conn)
    rows = conn.execute("SELECT outcome, rescued FROM learning_outcomes").fetchall()
    assert [(r[0], r[1]) for r in rows] == [("neutral", 1)]
    # A task that came through on its own is left alone.
    conn.execute("INSERT INTO learning_outcomes (kind, ref_id, outcome, session_id, task_id,"
                 " created_at) VALUES ('lesson', 2, 'helpful', 1, 6, 1)")
    migrations._mig_52_learning_outcomes_rescued(conn)
    rows = conn.execute("SELECT outcome, rescued FROM learning_outcomes WHERE ref_id = 2").fetchall()
    assert [(r[0], r[1]) for r in rows] == [("helpful", 0)]
