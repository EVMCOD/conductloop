"""A code session runs its task with Claude Code when the person has it.

On 16-nov-2026 the built-in runner spent 60 turns and changed nothing; the same
model solved the task inside Claude Code. These tests run the session with a
stand-in ``claude`` that speaks the same stream-json: the session's events,
its commit, the resume after a run that only announced its next step, and the
key, which must never travel in the environment.

And the session must not burn its budget waiting for the CLI (task #161): a
CLI that says nothing for longer than the quiet time is stopped, the task stays
in flight and the timeline says why; a CLI that takes its time and answers is
left alone; and a session the person cancelled is not an idle CLI.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest
from test_sessions_api import _task, _until, api, g  # noqa: F401

from ops_dashboard import brain, routes_sessions
from ops_dashboard.sessions import agent_cli, limits
from ops_dashboard.sessions.browser_runner import runner_class_for
from ops_dashboard.sessions.runner import SessionRunner

KEY = "sk-cp-test-" + "k" * 40

FAKE = r'''#!PYTHON
import json, os, sys, time
dump = os.environ.get("FAKE_DUMP") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "dump.json")
args = sys.argv[1:]
settings = json.load(open(args[args.index("--settings") + 1]))
helper = settings.get("apiKeyHelper", "")
key_file = helper.split(" ", 1)[1] if helper.startswith("cat ") else ""
resumed = "--resume" in args
mode = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "mode")).read().strip()
tools = ["Read", "Edit", "MultiEdit", "Write", "Glob", "Grep", "TodoWrite", "Bash"]
if mode == "nowrite":
    # A CLI that does not offer the tool that creates a file (task #166).
    tools = [t for t in tools if t != "Write"]
record = {"env": dict(os.environ), "args": args, "helper": helper, "key_file": key_file,
          "key_via_helper": open(key_file).read() if key_file else None, "cwd": os.getcwd(),
          "resumed": resumed, "tools": tools,
          "prompt": args[args.index("-p") + 1] if "-p" in args else None}
runs = json.load(open(dump)) if os.path.exists(dump) else []
runs.append(record)
json.dump(runs, open(dump, "w"))
if mode == "oldcli" and "--tools" in args:
    # A CLI that does not know the flag that says which tools it offers: it
    # dies at once (task #166).
    sys.exit(1)
def emit(obj):
    print(json.dumps(obj), flush=True)
emit({"type": "system", "subtype": "init", "session_id": "agent-1", "model": "MiniMax-M3",
      "tools": tools})
if mode == "announce" and not resumed:
    emit({"type": "assistant", "message": {"usage": {"input_tokens": 10, "output_tokens": 5},
          "content": [{"type": "text", "text": "Now let me write the test first."}]}})
    emit({"type": "result", "subtype": "success", "result": "Now let me write the test first.",
          "num_turns": 1, "session_id": "agent-1"})
    sys.exit(0)
if mode == "nothing":
    # It changes nothing at all: it does not write a file and it does not
    # say that it wrote one. The verdict of the session can say so (task
    # #164): a verdict that contradicts the timeline of the session is a
    # verdict nobody can trust.
    emit({"type": "result", "subtype": "success", "num_turns": 1, "session_id": "agent-1",
          "result": "Informe: no cambié nada; no hay nada que revisar."})
    sys.exit(0)
if mode == "silent" and not resumed:
    # It says nothing at all: the session has to stop it (task #161).
    time.sleep(600)
    sys.exit(0)
if mode == "noresume":
    # Its transcript is not there: it cannot continue the session it had.
    if resumed:
        sys.exit(1)
    if len(runs) == 1:
        time.sleep(600)
        sys.exit(0)
if mode == "slow":
    # It takes its time and then answers: it is working, not idle.
    time.sleep(3)
name = "notes.txt"
if mode == "cycle":
    # Every run writes a file of its own: every cycle advances the branch
    # (task #169).
    name = "notes-%d.txt" % len(runs)
if mode == "background":
    # It finishes its work and leaves a command of its own running (the test
    # suite in the background): the pipe stays open, but the session must not
    # wait for it, and the report of the agent must not be lost.
    import subprocess
    subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"])
if mode != "saidwrite":
    # The "saidwrite" mode says it wrote a file and the file is not there:
    # the verdict of the session must not contradict the timeline of the
    # session (task #164).
    with open(name, "w") as f:
        f.write("hello from the agent\n")
emit({"type": "assistant", "message": {"usage": {"input_tokens": 100, "output_tokens": 20},
      "content": [{"type": "tool_use", "name": "Read", "input": {"file_path": os.path.join(os.getcwd(), "app.py")}},
                  {"type": "tool_use", "name": "Write", "input": {"file_path": os.path.join(os.getcwd(), name)}}]}})
emit({"type": "assistant", "message": {"usage": {"input_tokens": 120, "output_tokens": 30},
      "content": [{"type": "tool_use", "name": "Bash", "input": {"command": "pytest -q tests"}}]}})
emit({"type": "result", "subtype": "success", "num_turns": 3, "session_id": "agent-1",
      "result": "Informe: añadí notes.txt; los tests pasan."})
'''


@pytest.fixture()
def claude(tmp_path, monkeypatch):
    """A stand-in ``claude`` and the chat set up with MiniMax's Coding Plan."""
    bindir = tmp_path / "fakebin"
    bindir.mkdir()
    exe = bindir / "claude"
    exe.write_text(FAKE.replace("#!PYTHON", "#!" + sys.executable))
    exe.chmod(0o755)
    (bindir / "mode").write_text("work")
    monkeypatch.setenv("CONDUCTLOOP_CLAUDE_BIN", str(exe))
    monkeypatch.setenv("MINIMAX_API_KEY", KEY)          # must not reach the agent
    cfg = {"default_provider": "minimax", "minimax_base_url": brain.MINIMAX_CODING_PLAN_URL}
    monkeypatch.setattr(brain, "_load_config", lambda: dict(cfg))
    return SimpleNamespace(dir=bindir, cfg=cfg, dump=bindir / "dump.json",
                           mode=lambda m: (bindir / "mode").write_text(m),
                           runs=lambda: (json.loads((bindir / "dump.json").read_text())
                                         if (bindir / "dump.json").exists() else []))


def _session(api):  # noqa: F811
    call = api["call"]
    call("POST", "/api/sessions/repos", {"path": str(api["repo"])})
    api["default"]["p"] = SimpleNamespace(api_key=KEY, model="MiniMax-M3", name="minimax")
    st, r = call("POST", "/api/sessions", {"repo_path": str(api["repo"]), "base_ref": "main"})
    assert st == 201, r
    sid = r["session"]["id"]
    tid = call("POST", "/api/sessions/tasks", {"session_id": sid, "title": "notes",
                                               "prompt": "add notes.txt"})[1]["task"]["id"]
    return sid, tid


def _events(api, sid):  # noqa: F811
    return api["call"]("GET", f"/api/sessions/{sid}/events?limit=500")[1]["items"]


def _kinds(api, sid):  # noqa: F811
    return [e["kind"] for e in _events(api, sid)]


def _event(api, sid, kind):  # noqa: F811
    return next((e for e in _events(api, sid) if e["kind"] == kind), None)


def _idle(api, sid):  # noqa: F811
    """The session is not working any more: its thread is gone.

    A session that is finishing its run is still working (it runs the CLI or
    it measures its gate), and it is not given a second runner on the same
    worktree (task #170). The tests that resume a session wait for this.
    """
    from ops_dashboard import routes_sessions

    return not routes_sessions.supervisor().running()


def test_a_code_session_runs_its_task_with_claude_code(api, claude):  # noqa: F811
    call = api["call"]
    sid, tid = _session(api)
    assert runner_class_for(routes_sessions._store(), sid) is agent_cli.AgentCliRunner
    call("POST", f"/api/sessions/{sid}/start")
    _until(lambda: _task(api, tid)["status"] == "needs_review")
    task = _task(api, tid)
    # The summary of the task is the report of the agent, and it says what the
    # task cost (task #170): the report is still there, the cost is a line
    # under it.
    summary = task["result_summary"]
    assert summary.startswith("Informe: añadí notes.txt; los tests pasan.")
    assert "EUR" in summary and "cycle" in summary
    kinds = [e["kind"] for e in _events(api, sid)]
    assert "tool.write" in kinds and "tool.read" in kinds and "tool.run" in kinds
    assert "integration.dry_merge" in kinds and kinds.count("llm.turn") == 2
    write = next(e for e in _events(api, sid) if e["kind"] == "tool.write")
    payload = write["payload"] if isinstance(write["payload"], dict) else json.loads(write["payload"])
    assert payload["path"] == "notes.txt"                     # relative to the worktree
    s = call("GET", f"/api/sessions/{sid}")[1]["session"]
    log = subprocess.run(["git", "-C", s["worktree_path"], "log", "-1", "--name-only", "--format=%s"],
                         capture_output=True, text=True).stdout
    assert "notes.txt" in log and f"task #{tid}" in log


def test_the_key_never_travels_in_the_environment(api, claude):  # noqa: F811
    sid, tid = _session(api)
    api["call"]("POST", f"/api/sessions/{sid}/start")
    _until(lambda: _task(api, tid)["status"] == "needs_review")
    run = claude.runs()[0]
    assert KEY not in json.dumps(run["env"]) and KEY not in json.dumps(run["args"])
    assert run["key_via_helper"] == KEY                       # Claude Code gets it through the helper
    assert run["env"]["ANTHROPIC_BASE_URL"] == brain.MINIMAX_CODING_PLAN_URL
    # Claude Code runs with the model of the session, whatever the default of
    # the app is today: the name is not written twice (it broke twice when
    # the default model changed).
    session = api["call"]("GET", f"/api/sessions/{sid}")[1]["session"]
    assert run["env"]["ANTHROPIC_MODEL"] == session["model"]
    assert run["env"]["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] == agent_cli.MAX_OUTPUT_TOKENS
    assert "MINIMAX_API_KEY" not in run["env"] and "ANTHROPIC_API_KEY" not in run["env"]
    assert "--bare" in run["args"] and "acceptEdits" in run["args"]
    assert not any(a.startswith("Bash(git push") or a.startswith("Bash(git commit") for a in run["args"])
    assert not os.path.exists(run["key_file"])                # the private folder is gone


def test_the_cli_is_launched_with_the_tools_the_agent_needs_to_write(api, claude):  # noqa: F811
    """The set of tools the CLI offers and the permissions of the session are
    two different flags, and the session needs both (task #166).

    With only ``--allowedTools`` the CLI decided the set of tools itself, and
    in its minimal mode it left the Write tool out: the agent heard "No such
    tool available: Write" and could not create a file with the tool it was
    offered.
    """
    sid, tid = _session(api)
    api["call"]("POST", f"/api/sessions/{sid}/start")
    _until(lambda: _task(api, tid)["status"] == "needs_review")
    run = claude.runs()[0]
    args = run["args"]
    tools = args[args.index("--tools") + 1].split(",")
    assert "Write" in tools and "Edit" in tools and "Read" in tools
    assert "Bash" in tools
    # The permissions do not widen: the same list of commands as before, and
    # the tools of the files only inside the worktree (a bare "Edit" let the
    # agent write outside it, 1 Jan 2027).
    allowed = args[args.index("--allowedTools") + 1:args.index("-p")]
    assert allowed[0] == "Read(./**)" and "Write(./**)" in allowed
    assert not {"Read", "Edit", "MultiEdit", "Write"} & set(allowed)
    assert "Bash(pytest:*)" in allowed and "Bash(git log:*)" in allowed
    assert not any(a.startswith("--dangerously") for a in args)
    session = api["call"]("GET", f"/api/sessions/{sid}")[1]["session"]
    assert run["cwd"] == session["worktree_path"]      # it writes only in its worktree


def test_the_preface_tells_the_agent_what_it_can_use(api, claude):  # noqa: F811
    """The first prompt of the session says which tools the agent has, so it
    does not spend a turn on a tool that is not there (task #166)."""
    sid, tid = _session(api)
    api["call"]("POST", f"/api/sessions/{sid}/start")
    _until(lambda: _task(api, tid)["status"] == "needs_review")
    prompt = claude.runs()[0]["prompt"]
    assert "create a new file with Write" in prompt
    assert "change the files with Edit" in prompt
    assert "read the files with Read" in prompt
    assert "cat >" in prompt            # what to do when a tool is missing


def test_a_cli_that_does_not_offer_write_says_it_to_the_agent(api, claude):  # noqa: F811
    """The CLI may leave the Write tool out whatever the product asks for.

    The session must not let the agent spend a turn on it: it stops the CLI
    before the first turn and starts the task again with a first prompt that
    says what the agent really has and how to create a file without the tool
    (task #166).
    """
    claude.mode("nowrite")
    sid, tid = _session(api)
    api["call"]("POST", f"/api/sessions/{sid}/start")
    _until(lambda: _task(api, tid)["status"] == "needs_review")
    runs = claude.runs()
    assert len(runs) == 2
    assert "Write" not in runs[0]["tools"]              # what the CLI offered
    assert runs[1]["resumed"] is False                 # the task starts again
    prompt = runs[1]["prompt"]
    assert agent_cli.NO_WRITE_NOTICE in prompt
    # The preface of that run does not offer a tool the CLI does not have.
    head = prompt.split(agent_cli.NO_WRITE_NOTICE)[0]
    assert "create a new file" not in head
    assert "change the files with Edit" in head
    # The timeline says which tools the agent really had.
    assert _event(api, sid, "agent.tools") is not None
    # The agent did not spend a turn on the tool that was not there: the first
    # run was stopped before its first turn.
    writes = [e for e in _events(api, sid) if e["kind"] == "tool.write"]
    assert len(writes) == 1


def test_a_cli_that_does_not_know_the_tools_flag_goes_on_without_it(api, claude):  # noqa: F811
    """A CLI that does not know the flag that says which tools it offers dies
    at once. The session goes on with the tools the CLI offers by itself,
    instead of leaving the task without an agent (task #166)."""
    claude.mode("oldcli")
    sid, tid = _session(api)
    api["call"]("POST", f"/api/sessions/{sid}/start")
    _until(lambda: _task(api, tid)["status"] == "needs_review")
    runs = claude.runs()
    assert len(runs) == 2
    assert "--tools" in runs[0]["args"]
    assert "--tools" not in runs[1]["args"]


def test_a_run_that_only_announces_is_resumed(api, claude):  # noqa: F811
    claude.mode("announce")
    sid, tid = _session(api)
    api["call"]("POST", f"/api/sessions/{sid}/start")
    _until(lambda: _task(api, tid)["status"] == "needs_review")
    runs = claude.runs()
    assert [r["resumed"] for r in runs] == [False, True]
    assert runs[1]["args"][runs[1]["args"].index("--resume") + 1] == "agent-1"
    assert "agent.resumed" in [e["kind"] for e in _events(api, sid)]


def test_a_run_that_changes_nothing_is_blocked(api, claude):  # noqa: F811
    """The verdict "the agent changed nothing" is said when the session wrote
    nothing at all: no file changed in the worktree AND no write in the
    timeline of the session (task #164).

    The CLI of this run exits without writing anything, and it does not even
    say that it wrote something: the timeline of the session and the verdict
    of the session say the same thing.
    """
    claude.mode("nothing")
    sid, tid = _session(api)
    api["call"]("POST", f"/api/sessions/{sid}/start")
    _until(lambda: _task(api, tid)["status"] == "blocked")
    assert "Informe" in _task(api, tid)["result_summary"]
    assert "tool.write" not in _kinds(api, sid)
    session = api["call"]("GET", f"/api/sessions/{sid}")[1]["session"]
    assert "the agent changed nothing" in (session["last_error"] or "")


def test_the_run_that_changes_nothing_says_what_it_measured(api, claude):  # noqa: F811
    """The verdict of a run that changed nothing says what was measured (task
    #168): the three measurements travel in the timeline of the session, and
    the reason of the session names them."""
    claude.mode("nothing")
    sid, tid = _session(api)
    api["call"]("POST", f"/api/sessions/{sid}/start")
    _until(lambda: _task(api, tid)["status"] == "blocked")
    payload = _event(api, sid, "run.measured")["payload"]
    m = payload if isinstance(payload, dict) else json.loads(payload)
    assert m["advanced"] is False
    assert m["commits"] == 0 and m["changed"] == []
    assert m["integrates"] is True
    assert m["evals"] is None                    # this repository has no evals
    session = api["call"]("GET", f"/api/sessions/{sid}")[1]["session"]
    assert "the run did not advance the branch" in (session["last_error"] or "")
    assert "the dry-merge is clean" in (session["last_error"] or "")


def test_without_claude_or_with_another_provider_the_built_in_runner_works(claude, monkeypatch, tmp_path):
    s = {"provider": "minimax", "worktree_path": str(tmp_path), "browser_mode": "off"}
    assert agent_cli.should_use(s)
    assert not agent_cli.should_use({**s, "provider": "openai"})
    assert not agent_cli.should_use({**s, "browser_mode": "read"})
    claude.cfg["minimax_base_url"] = "https://api.minimaxi.chat/v1"     # pay-as-you-go, not Anthropic's API
    assert not agent_cli.should_use(s)
    claude.cfg["minimax_base_url"] = brain.MINIMAX_CODING_PLAN_URL
    claude.cfg["code_agent"] = "builtin"
    assert not agent_cli.should_use(s)
    del claude.cfg["code_agent"]
    monkeypatch.setenv("CONDUCTLOOP_CLAUDE_BIN", str(tmp_path / "nope"))
    assert not agent_cli.should_use(s)
    assert agent_cli.should_use({**s, "provider": "anthropic"}) is False      # no binary either way


def test_the_announcement_pattern():
    for text in ("Now let me write the test first.", "I'll write the P1 guardian test now",
                 "Let me check the file", "Ahora voy a escribir el test", "Voy a revisar"):
        assert agent_cli._ANNOUNCES.match(text), text
    for text in ("Informe: añadí notes.txt", "Done. P1 and P2 are fixed.", "## P1 · README"):
        assert not agent_cli._ANNOUNCES.match(text), text


def test_the_built_in_runner_is_still_the_default_without_claude(api, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setenv("CONDUCTLOOP_CLAUDE_BIN", str(tmp_path / "nope"))
    cfg = {"default_provider": "minimax", "minimax_base_url": brain.MINIMAX_CODING_PLAN_URL}
    monkeypatch.setattr(brain, "_load_config", lambda: dict(cfg))
    call = api["call"]
    call("POST", "/api/sessions/repos", {"path": str(api["repo"])})
    sid = call("POST", "/api/sessions", {"repo_path": str(api["repo"]), "base_ref": "main"})[1]["session"]["id"]
    assert runner_class_for(routes_sessions._store(), sid) is SessionRunner


# ── the session must not burn its budget waiting for the CLI (task #161) ──

def test_a_cli_that_says_nothing_is_stopped_and_the_task_stays_in_flight(api, claude, monkeypatch):  # noqa: F811
    """The CLI of Claude Code is a subprocess whose output the runner reads.

    When it has produced nothing for a while and the session has nothing else
    to do, the session is idle, not working: the runner stops the CLI and
    leaves the task in flight (it is not blocked and it is not failed).
    """
    claude.mode("silent")
    monkeypatch.setattr(agent_cli.AgentCliRunner, "_quiet_seconds", lambda self: 1)
    sid, tid = _session(api)
    api["call"]("POST", f"/api/sessions/{sid}/start")
    _until(lambda: _event(api, sid, "agent.idle"))
    # The event is written just before the runner stops the session: wait
    # for the stop too, or the check races the runner (it did in the CI).
    _until(lambda: api["call"]("GET", f"/api/sessions/{sid}")[1]["session"]["status"] == "waiting_human")
    task = _task(api, tid)
    assert task["status"] == "running"                  # in flight: not blocked, not failed
    session = api["call"]("GET", f"/api/sessions/{sid}")[1]["session"]
    assert session["status"] == "waiting_human"
    # The timeline says why it stopped, with the quiet time it measured.
    idle = _event(api, sid, "agent.idle")
    assert idle["payload"]["quiet_s"] >= 1
    assert idle["payload"]["limit_s"] == 1
    assert "said nothing" in (session["last_error"] or "")
    assert "kept" in (session["last_error"] or "")       # the work was kept, not lost
    # The work of the task is never lost: the worktree is still there.
    assert os.path.isdir(session["worktree_path"])


def test_the_task_left_in_flight_is_resumed_with_the_context_it_had(api, claude, monkeypatch):  # noqa: F811
    """The task that was left in flight continues with the CLI session it had.

    The runner resumes a Claude Code session with ``--resume``: the next run
    of the task does not start from zero.
    """
    claude.mode("silent")
    monkeypatch.setattr(agent_cli.AgentCliRunner, "_quiet_seconds", lambda self: 1)
    sid, tid = _session(api)
    api["call"]("POST", f"/api/sessions/{sid}/start")
    _until(lambda: _event(api, sid, "agent.idle"))
    assert _task(api, tid)["status"] == "running"
    # The run that left the task in flight has to finish before the session
    # is resumed: while it is working, it is not given a second runner.
    _until(lambda: _idle(api, sid))
    st, r = api["call"]("POST", f"/api/sessions/{sid}/resume", {})
    assert st == 200, r
    _until(lambda: _task(api, tid)["status"] == "needs_review")
    runs = claude.runs()
    assert len(runs) == 2
    assert runs[1]["resumed"] is True
    assert runs[1]["args"][runs[1]["args"].index("--resume") + 1] == "agent-1"
    assert "agent.resumed" in _kinds(api, sid)


def test_a_cli_that_cannot_be_resumed_starts_the_task_again_with_its_prompt(api, claude, monkeypatch):  # noqa: F811
    """The transcript of the CLI may be gone (the folder was cleaned, the CLI
    was replaced). The task is not lost: it starts again with its prompt, and
    what the agent wrote is still in the worktree."""
    claude.mode("noresume")
    monkeypatch.setattr(agent_cli.AgentCliRunner, "_quiet_seconds", lambda self: 1)
    sid, tid = _session(api)
    api["call"]("POST", f"/api/sessions/{sid}/start")
    _until(lambda: _event(api, sid, "agent.idle"))
    # The same: the run has to finish before the session is resumed.
    _until(lambda: _idle(api, sid))
    st, r = api["call"]("POST", f"/api/sessions/{sid}/resume", {})
    assert st == 200, r
    _until(lambda: _task(api, tid)["status"] == "needs_review")
    runs = claude.runs()
    assert len(runs) == 3
    assert runs[1]["resumed"] is True        # it tried to continue the session it had
    assert runs[2]["resumed"] is False       # and it started again with the prompt


def test_a_cli_that_takes_its_time_and_answers_is_not_stopped(api, claude):  # noqa: F811
    """A CLI that is quiet because it is working is not idle: it is left alone."""
    claude.mode("slow")
    sid, tid = _session(api)
    api["call"]("POST", f"/api/sessions/{sid}/start")
    _until(lambda: _task(api, tid)["status"] == "needs_review")
    assert "agent.idle" not in _kinds(api, sid)
    assert _task(api, tid)["result_summary"].startswith("Informe")


def test_a_cli_that_leaves_a_command_running_is_not_waited_for(api, claude):  # noqa: F811
    """The CLI finished its work and left a command of its own running (the
    test suite in the background): the pipe stays open, but the session must
    not wait for it, and the report of the agent must not be lost."""
    claude.mode("background")
    sid, tid = _session(api)
    api["call"]("POST", f"/api/sessions/{sid}/start")
    _until(lambda: _task(api, tid)["status"] == "needs_review")
    assert _task(api, tid)["result_summary"].startswith("Informe")
    assert "agent.idle" not in _kinds(api, sid)


def test_a_session_cancelled_by_the_person_is_not_an_idle_cli(api, claude, monkeypatch):  # noqa: F811
    """A session cancelled by the person is not the same thing, and the two
    answers must not be confused: the task goes back to the queue."""
    claude.mode("silent")
    monkeypatch.setattr(agent_cli.AgentCliRunner, "_quiet_seconds", lambda self: 600)
    sid, tid = _session(api)
    api["call"]("POST", f"/api/sessions/{sid}/start")
    _until(lambda: claude.runs())
    st, r = api["call"]("POST", f"/api/sessions/{sid}/stop")
    assert st == 200, r
    _until(lambda: _task(api, tid)["status"] == "queued")
    assert "agent.idle" not in _kinds(api, sid)
    session = api["call"]("GET", f"/api/sessions/{sid}")[1]["session"]
    assert session["status"] == "idle"


def test_the_transcripts_of_the_cli_go_with_the_closed_session(api, claude):  # noqa: F811
    """The folder of Claude Code is the same for every run of the session (the
    transcript of the CLI lives there), so it goes with the closed session."""
    sid, tid = _session(api)
    api["call"]("POST", f"/api/sessions/{sid}/start")
    _until(lambda: _task(api, tid)["status"] == "needs_review")
    home = agent_cli.claude_home_path(sid)
    assert home.is_dir()
    st, r = api["call"]("POST", f"/api/sessions/{sid}/close")
    assert st == 200, r
    assert not home.is_dir()


def test_the_quiet_time_is_a_setting_with_a_sane_default_and_a_minimum(claude, monkeypatch):
    from ops_dashboard.sessions import limits

    assert limits.DEFAULT_QUIET_S == 20 * 60
    assert limits.MIN_QUIET_S >= 15 * 60            # a full test run needs it
    assert limits.resolve_quiet_s(None) == limits.DEFAULT_QUIET_S
    assert limits.resolve_quiet_s(60) == limits.MIN_QUIET_S       # never shorter
    assert limits.resolve_quiet_s(99 * 3600) == limits.HARD_MAX_QUIET_S
    assert limits.resolve_quiet_s("1200") == 1200
    # The setting of the app wins over the default; the environment wins over it.
    claude.cfg["code_agent_quiet_s"] = 1800
    assert agent_cli._quiet_s() == 1800
    claude.cfg["code_agent_quiet_s"] = 60
    assert agent_cli._quiet_s() == limits.MIN_QUIET_S
    monkeypatch.setenv(limits.QUIET_ENV, "2400")
    assert agent_cli._quiet_s() == 2400


# ── a session never closes while its CLI is alive (task #164) ─────────────

def test_a_cli_that_is_alive_is_not_stalled_and_gets_no_second_cli(api, claude, monkeypatch):  # noqa: F811
    """A session whose CLI is alive is working, whatever the heartbeat says.

    On 12 Dec 2026 (session 164) the watchdog of the supervisor marked the
    session ``stalled`` while its CLI was inside a long turn — the heartbeat
    only beats between the iterations of the runner — and the resume started a
    SECOND CLI of the same session on the same worktree. The second CLI
    exited first, judged the work (clean, the first CLI had not written yet)
    and closed the session with the verdict "the agent changed nothing",
    while the first CLI kept writing the fix into a closed session.
    """
    claude.mode("silent")                     # it is alive and quiet
    sid, tid = _session(api)
    api["call"]("POST", f"/api/sessions/{sid}/start")
    _until(lambda: claude.runs())             # the CLI of the session is running
    sup = routes_sessions.supervisor()
    assert sup.cli_alive(sid) is True         # the runner knows it is alive
    # The heartbeat of the session is stale (the clock of the supervisor runs
    # an hour ahead): the session is working all the same.
    monkeypatch.setattr(sup, "_clock", lambda: time.time() + 3600)
    assert sup.check_heartbeats() == []
    session = api["call"]("GET", f"/api/sessions/{sid}")[1]["session"]
    assert session["status"] == "running" and not session["last_error"]
    # The watchdog of the incident marked the session stalled without knowing
    # that its CLI was alive: the resume must not start a second CLI on the
    # same worktree.
    routes_sessions._store().set_session_status(sid, "stalled")
    st, r = api["call"]("POST", f"/api/sessions/{sid}/resume", {"confirm_stalled": True})
    assert st == 409 and r["error"] == "cli_alive", r
    assert len(claude.runs()) == 1             # no second CLI on the same worktree
    # And the session is not closed under it either.
    st, r = api["call"]("POST", f"/api/sessions/{sid}/close")
    assert st == 409 and r["error"] == "cli_alive", r
    assert len(claude.runs()) == 1


def test_the_verdict_never_contradicts_the_timeline_of_the_session(api, claude):  # noqa: F811
    """The timeline of the session says the agent wrote a file.

    The verdict "the agent changed nothing" must never be said then: it
    contradicts the timeline of the session, and the person reads the two
    together (task #164).
    """
    claude.mode("saidwrite")                  # it says it wrote, and it did not
    sid, tid = _session(api)
    api["call"]("POST", f"/api/sessions/{sid}/start")
    _until(lambda: _task(api, tid)["status"] in ("needs_review", "blocked"))
    task = _task(api, tid)
    assert "tool.write" in _kinds(api, sid)   # the timeline says it wrote
    assert task["status"] == "needs_review"   # the work is there to be reviewed
    session = api["call"]("GET", f"/api/sessions/{sid}")[1]["session"]
    assert "the agent changed nothing" not in (session["last_error"] or "")


# ── the cycles of a session (task #169) ────────────────────────────────────

def _evals_that_do_not_hold(repo):
    """A repository with evals: a required case that cannot pass."""
    evals = repo / "evals"
    (evals / "mini").mkdir(parents=True)
    suite = dict(
        conductloop=dict(suite="mini", target="db.search"),
        evals=[dict(id=1, prompt="a note that is not there",
                    expected_output="nothing is found",
                    files=[], assertions=[],
                    conductloop=dict(key="mini-never", required=True,
                                     checks=[dict(type="results_count", min=1)]))],
    )
    (evals / "mini" / "evals.json").write_text(json.dumps(suite, indent=2), encoding="utf-8")
    cases = dict()
    cases["mini/mini-never"] = True
    baseline = dict(
        version=1,
        policy="fail if any required case fails or any score drops > 5 points",
        overall=dict(passed=1, total=1, score=100.0),
        suites=dict(mini=dict(passed=1, total=1, score=100.0)),
        cases=cases,
    )
    (evals / "baseline.json").write_text(json.dumps(baseline, indent=2), encoding="utf-8")
    g(repo, "add", ".")
    g(repo, "commit", "-q", "-m", "the evals of the repository")


def test_a_red_gate_resumes_the_cli_with_the_evidence_in_the_first_prompt(api, claude, monkeypatch):  # noqa: F811
    """The gate is red: the session goes on, the CLI is resumed with its
    transcript and the first prompt of that cycle carries what the gate said
    (task #169)."""
    monkeypatch.setenv(limits.MAX_CYCLES_ENV, "3")
    _evals_that_do_not_hold(api["repo"])
    claude.mode("cycle")                      # every run writes a file of its own
    sid, tid = _session(api)
    api["call"]("POST", f"/api/sessions/{sid}/start")
    _until(lambda: _task(api, tid)["status"] == "needs_review")
    runs = claude.runs()
    assert len(runs) == 2
    assert runs[1]["resumed"] is True        # the CLI continues with its transcript
    prompt = runs[1]["prompt"]
    assert "The gate of the previous cycle is RED" in prompt
    assert "the evals of the repository do not hold" in prompt
    assert "mini/mini-never" in prompt
    assert "Before doing anything else" in prompt
    kinds = _kinds(api, sid)
    assert kinds.count("run.cycle_started") == 2
    assert kinds.count("run.cycle") == 2
    # The work of the task is kept: the task waits for the person.
    assert _task(api, tid)["status"] == "needs_review"


def test_the_resumes_are_the_resumes_of_one_cycle(api, claude, monkeypatch):  # noqa: F811
    """The resumes of a session are the resumes of ONE cycle (task #169):
    the second cycle starts its own budget of resumes."""
    monkeypatch.setenv(limits.MAX_CYCLES_ENV, "3")
    _evals_that_do_not_hold(api["repo"])
    claude.mode("announce")                   # a run that only announces is resumed
    sid, tid = _session(api)
    api["call"]("POST", f"/api/sessions/{sid}/start")
    _until(lambda: _task(api, tid)["status"] in ("needs_review", "blocked"))
    runs = claude.runs()
    assert len(runs) == 3
    assert [r["resumed"] for r in runs] == [False, True, True]
    # The first prompt of the second cycle carries what the gate said.
    assert "The gate of the previous cycle is RED" in runs[2]["prompt"]
    # The resume budget of the second cycle starts again at zero.
    attempts = [e["payload"]["attempt"] if isinstance(e["payload"], dict)
                else json.loads(e["payload"])["attempt"]
                for e in _events(api, sid) if e["kind"] == "agent.resumed"]
    assert attempts == [1, 0], attempts


def test_the_time_of_a_run_is_the_time_of_one_cycle(api, claude, monkeypatch):  # noqa: F811
    """Every cycle has its own time (task #169): the deadline of the second
    cycle is not the deadline of the first one."""
    monkeypatch.setenv(limits.MAX_CYCLES_ENV, "3")
    _evals_that_do_not_hold(api["repo"])
    claude.mode("cycle")
    deadlines = []
    real_run = agent_cli.AgentCliRunner._run

    def spy(self, cmd, cwd, env, task, *, kill_without_write=True, deadline=None):
        deadlines.append(deadline)
        return real_run(self, cmd, cwd, env, task,
                        kill_without_write=kill_without_write, deadline=deadline)

    monkeypatch.setattr(agent_cli.AgentCliRunner, "_run", spy)
    sid, tid = _session(api)
    api["call"]("POST", f"/api/sessions/{sid}/start")
    _until(lambda: _task(api, tid)["status"] == "needs_review")
    assert len(deadlines) == 2
    assert deadlines[0] is not None and deadlines[1] is not None
    assert deadlines[1] > deadlines[0]        # the second cycle has its own time


def test_a_steering_note_of_the_owner_goes_into_the_first_prompt(api, claude):  # noqa: F811
    """The CLI takes no message in the middle of a run, so the correction of
    the owner lands in the first prompt of the next run (task #269)."""
    call = api["call"]
    sid, tid = _session(api)
    st, r = call("POST", f"/api/sessions/{sid}/steer",
                 {"message": "focus on the API, not the UI"})
    assert st == 200, r
    call("POST", f"/api/sessions/{sid}/start")
    _until(lambda: _task(api, tid)["status"] == "needs_review")
    prompt = claude.runs()[0]["prompt"]
    assert "COURSE CORRECTION FROM THE OWNER" in prompt
    assert "focus on the API, not the UI" in prompt
