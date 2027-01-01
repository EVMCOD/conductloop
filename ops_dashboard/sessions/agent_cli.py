"""Run a code session's task with a coding agent the person already has.

The built-in session runner (``runner.SessionRunner``) drives the model one
tool call per turn, through a small whitelist, resending the whole
conversation every time. On 16-nov-2026 it spent its 60 turns reading and
searching and changed nothing; the same model, MiniMax-M3, solved the same task
in 15 minutes inside Claude Code. Writing a harness as good as the ones that
exist is not the work of this app; running them is.

So when the person has the Claude Code CLI (``claude``) and the session's
provider speaks Anthropic's API (Anthropic itself, or MiniMax through its
Coding Plan endpoint), a code session runs its task with it:

- in the session's own worktree, on its ``cl/…`` branch, as before;
- headless (``claude --bare -p``: no hooks, no CLAUDE.md, no memory of the
  person's own Claude Code), streaming JSON that becomes the session's events,
  so the chat card follows it as it follows the built-in runner;
- with the session's model and key. The key goes through ``apiKeyHelper``
  (a 0600 file in a private temporary folder, removed when the run ends),
  never through the environment: the commands the agent runs inherit the
  environment, and on 16-nov two tests failed because they saw the key;
- with an environment built from an allow-list, and Claude Code's own
  permissions: edits accepted inside the worktree, a short list of commands
  (tests, lint, read-only git); no commit and no push. The runner commits the
  changed files itself, like the built-in one, and the person pushes them.

The tools the agent has and the permissions it has are two different flags:
``--tools`` is the set of tools the CLI offers, ``--allowedTools`` is what it
may do with them. The product passes both (task #166): with only the second
one the CLI decided the set itself, and in its minimal mode (``--bare``) the
Write tool was not among the tools it offered, so the agent of every session
heard "No such tool available: Write" and had to create its files with a
shell redirect instead of the tool it was offered. The CLI says which tools
it really has when it starts (the event ``agent.tools``), so a session that
finds the Write tool missing says so to the agent in its first prompt instead
of letting it spend a turn on a tool that is not there.

What it does not have is the built-in runner's OS sandbox: the agent needs the
network to reach the model. Its limits are Claude Code's permissions above.

A run that ends announcing its next step ("Now let me write…") instead of
taking it is resumed with a plain "continue", twice at most: some models end
their turn there. Without ``claude``, or with another provider, or with
``code_agent: builtin`` in the configuration, sessions use the built-in runner.

The environment is checked before the run starts (task #157): the quota of
the provider ("do not start now") and the in-app browser this build may not
have. A task that cannot run waits for a human with the reason in the
timeline; it is not blocked and no budget is spent.

A run that reaches the 45 minutes it was given is not a dead task either: it
has work already done. That work stays in the worktree, the task stays in
flight, and the next run of the session picks it up from there.

And a run that waits for a CLI that says nothing is not a run either (task
#161). On 11 Dec 2026 three of the five coding tasks of the batch ended the
same way: the agent finished its work, ran the suite of the repository in the
background and polled it, and the session reached its 45 minutes with the work
done. The CLI of Claude Code is a subprocess whose output the runner reads:
when it has produced nothing for a while and the session has nothing else to
do, the session is idle, not working.

So the runner watches how long the CLI has been quiet. When it passes the
quiet time (a setting, 20 minutes by default, never shorter than the time a
full test run needs), the runner stops the CLI, leaves the task in flight and
says why in the timeline, with the quiet time it measured (the event
``agent.idle``). The work the agent wrote stays in the worktree, and the next
run of the task continues with the context it had: the CLI is resumed with
``--resume`` and the transcript of the session is kept for it (the event
``agent.cli_session`` says which session).

A session cancelled by the person is a different thing: it is not confused
with an idle CLI, and the task goes back to the queue.

And a session never closes while its CLI is alive (task #164). On 12 Dec 2026
a session was marked ``stalled`` while its CLI was inside a long turn — the
heartbeat only beats between the iterations of the runner, so a CLI that is
thinking looks like a session that is dead — and it was resumed: the resume
started a SECOND CLI of the same session on the same worktree, two agents
writing the same files. The second CLI exited first, the runner judged the
work with a snapshot of the worktree at that instant (clean, the first CLI
had not written yet) and closed the session with the verdict "the agent
changed nothing". The first CLI kept working for minutes and wrote the fix
into a session that was already closed.

So the runner knows whether its CLI is alive (it holds the process and reads
its output in a thread), and that is the truth about the session:

- the verdict "the agent changed nothing" is said only when the session wrote
  nothing at all: no file changed in the worktree AND no write in the
  timeline of the session (the runner records a ``tool.write`` and a
  ``tool.edit`` for every file the agent changes);
- a session whose CLI is alive is not marked ``stalled``, it is not resumed
  with a second CLI, and it is not closed under it.

And what the run moved is measured before the run ends (task #168): the
branch, the integration with the base and the evals of the repository travel
in the timeline (the event ``run.measured``), and the verdict of the session
is built on them. A run that did not advance the branch ends the task — the
session never starts another run of it — and a run that advanced it and left
the gate red ends saying what is red, with the evidence.
"""
from __future__ import annotations

import json
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from . import cycles, gate, handover, limits, plans, preflight, providers, worktrees
from .runner import STEER_PROMPT, RunOutcome, SessionRunner
from .store import SessionStore

# How long one task may run, and how often a resumed run may be asked to go on.
RUN_TIMEOUT_S = 45 * 60
MAX_RESUMES = 2
# How often the watchdog looks at the clock (and at the cancel flag).
WATCHDOG_S = 5
# How long the runner waits for the last words of a CLI that has already
# exited: a CLI that leaves a command of its own running (the test suite in
# the background) keeps the pipe open, and the session must not wait for it.
EXIT_GRACE_S = 2.0
# How long the CLI may say nothing before the session calls it idle (task
# #161). The setting (``code_agent_quiet_s``) wins; it is never shorter than
# the time a full test run needs (``limits.MIN_QUIET_S``), because a CLI that
# is quiet because it is running the tests is working, not idle.
QUIET_S = limits.DEFAULT_QUIET_S
# The events of the timeline that say why a session stopped and which Claude
# Code session a task can be resumed with.
IDLE_EVENT = "agent.idle"
CLI_SESSION_EVENT = "agent.cli_session"
# The tools the CLI really offered the agent (task #166).
TOOLS_EVENT = "agent.tools"

# Claude Code does not know MiniMax-M3 and gives it a small output budget: the
# model wrote "Now let me write the test" and ended its turn, twice, until the
# budget was raised. Reasoning counts against it, so it is bounded too.
MAX_OUTPUT_TOKENS = "32000"
MAX_THINKING_TOKENS = "4000"

# The permissions of the session: the commands the agent may run without
# asking, and the tools it may use. A permission is not a tool: the CLI
# decides the set of tools it offers with ``--tools`` (TOOLS below).
#
# The tools of the files carry a path: ``./**`` is the current directory of
# the CLI, the worktree. A bare "Edit" let the agent write anywhere the
# person can: on 1 Jan 2027 the agent of a session wrote a file into the
# repository its worktree was copied from, with ``../../…``; and a bare
# "Read" let it read any file and send it to the model. With the path, a
# read or a write outside the worktree asks for a permission nobody can give
# in a run without a person, so it is refused. The commands of the tests
# (python, npm…) still run as the person: on macOS the OS sandbox of the CLI
# (``_jailed``) is what keeps them inside.
ALLOWED_TOOLS = (
    "Read(./**)", "Edit(./**)", "MultiEdit(./**)", "Write(./**)", "Glob", "Grep", "TodoWrite",
    "Bash(pytest:*)", "Bash(python:*)", "Bash(python3:*)", "Bash(ruff:*)", "Bash(mypy:*)",
    "Bash(npm test:*)", "Bash(npm run:*)",
    "Bash(git status:*)", "Bash(git diff:*)", "Bash(git log:*)", "Bash(ls:*)",
)

# The tools the CLI offers the agent of a coding session. ``--tools`` is the
# flag that decides the set of tools the CLI has; ``--allowedTools`` decides
# the permissions. The product passes both: with only the second one the CLI
# decided the set itself, and in its minimal mode (``--bare``) the Write tool
# was not among the tools it offered. The agent of every session then heard
# "No such tool available: Write" and had to create its files with a shell
# redirect instead of the tool it was offered (task #166).
#
# The list is the tools of ALLOWED_TOOLS without the patterns of the
# commands: the permissions of the commands stay in ALLOWED_TOOLS, and the
# set of tools does not widen (the agent may not run anything else). A tool
# that is not in this list is not offered to the model either, so it never
# spends a turn on a tool that is not there (MultiEdit is left out: Edit
# does that work).
TOOLS = ("Read", "Edit", "Write", "Glob", "Grep", "TodoWrite", "Bash")

PREFACE = (
    "You work in a copy of the repository (the current directory), on your own branch. "
    "Read, search, edit, and run the tests and the linter. Do not commit and do not push: "
    "when you finish, your changes are committed for you and a person reviews them. "
    "Finish with a short report, in the language the task is written in: what you changed, "
    "which tests you ran, and anything you could not do.\n\n"
)

# What each tool is for, said in the first prompt of the session.
_TOOL_PURPOSE = {
    "Read": "read the files",
    "Edit": "change the files",
    "MultiEdit": "change the files",
    "Write": "create a new file",
    "Glob": "find the files by name",
    "Grep": "search in the files",
    "TodoWrite": "keep the plan of the task",
    "Bash": "run the tests and the linter",
}

# What the agent is told when the CLI does not offer the Write tool, whatever
# the product asks for: it creates the files with the shell instead, and says
# so in its report. The CLI says which tools it has when it starts (the event
# ``agent.tools``), so the session knows it before the agent spends a turn on
# a tool that is not there (task #166).
NO_WRITE_NOTICE = (
    "The Write tool is not available in this session: to create a new file, write it with "
    "the shell (cat > path << 'EOF' ... EOF) instead, and say so in your report."
)

CONTINUE = ("Continue the task until it is finished: make the changes, run the tests and the "
            "linter, and end with the report. Do not stop to announce what you are going to do; "
            "do it.")

# A run that ends on an announcement instead of a report.
_ANNOUNCES = re.compile(
    r"^\s*(?:ok[,.]?\s*|now[,]?\s*|next[,]?\s*|ahora[,]?\s*)?"
    r"(?:let me|let's|i'?ll|i will|i'm going to|i am going to|voy a|vamos a|primero voy)\b",
    re.I)

_ENV_KEEP = ("HOME", "USER", "LOGNAME", "LANG", "TMPDIR", "SHELL", "TERM", "TZ")
_BIN_DIRS = ("~/.local/bin", "/opt/homebrew/bin", "/usr/local/bin", "~/.claude/local")


def _config() -> dict:
    from .. import brain

    try:
        return brain._load_config() or {}
    except Exception:
        return {}


def find_claude() -> str | None:
    """The ``claude`` binary: ``CONDUCTLOOP_CLAUDE_BIN``, the ``claude_bin``
    setting, or the usual places (the app does not inherit a shell's PATH)."""
    explicit = os.environ.get("CONDUCTLOOP_CLAUDE_BIN") or _config().get("claude_bin")
    if explicit:
        return explicit if os.access(explicit, os.X_OK) else None
    path = os.pathsep.join([os.environ.get("PATH", "")] + [os.path.expanduser(d) for d in _BIN_DIRS])
    return shutil.which("claude", path=path)


def _base_url(provider: str) -> str | None | bool:
    """The Anthropic-compatible base URL of ``provider``: None for Anthropic
    itself, a URL for MiniMax's Coding Plan, False when it does not speak
    Anthropic's API."""
    if provider == "anthropic":
        return None
    if provider == "minimax":
        cfg = _config()
        base = (os.environ.get("MINIMAX_BASE_URL") or cfg.get("minimax_base_url") or "").rstrip("/")
        return base if base.endswith("/anthropic") else False
    return False


def should_use(session: dict) -> bool:
    """Whether this code session runs its tasks with Claude Code."""
    if str(session.get("browser_mode") or "off") != "off" or not session.get("worktree_path"):
        return False
    if str(_config().get("code_agent") or "auto").lower() == "builtin":
        return False
    if _base_url(str(session.get("provider") or "").lower()) is False:
        return False
    return find_claude() is not None


def _env(base_url: str | None, model: str, repo_path: str, config_dir: str) -> dict:
    env = {k: os.environ[k] for k in _ENV_KEEP if k in os.environ}
    env.update({k: v for k, v in os.environ.items() if k.startswith("LC_")})
    dirs = [str(Path(repo_path) / ".venv" / "bin"), str(Path(repo_path) / "node_modules" / ".bin")]
    dirs += [os.path.expanduser(d) for d in _BIN_DIRS] + ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    env["PATH"] = os.pathsep.join(d for d in dirs if os.path.isdir(d))
    env.update({
        "ANTHROPIC_MODEL": model,
        "ANTHROPIC_SMALL_FAST_MODEL": model,
        "CLAUDE_CODE_MAX_OUTPUT_TOKENS": MAX_OUTPUT_TOKENS,
        "MAX_THINKING_TOKENS": MAX_THINKING_TOKENS,
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_AUTOUPDATER": "1",
        "API_TIMEOUT_MS": "600000",
        "CLAUDE_CONFIG_DIR": config_dir,
    })
    if base_url:
        env["ANTHROPIC_BASE_URL"] = base_url
    return env


def _jailed(cmd: list[str], *, cwd: str, env: dict) -> list[str]:
    """The command of the CLI inside the OS sandbox of macOS, when there is one.

    The CLI of a coding session runs as the person. Without a sandbox its agent
    could change any file of the person: on 1 Jan 2027 it wrote one into the
    repository its worktree was copied from (the one the jobs of the app run
    from), and a command like ``python -c`` goes around the path rules of the
    tools. Inside ``sandbox-exec`` it writes only in its worktree, the folders
    of the CLI and the temp dir, and it cannot read the credential dirs of the
    person nor the data of the app. The network stays: the CLI needs it to
    reach the model. Without a working sandbox (Linux, or ``CONDUCTLOOP_SANDBOX
    =none``) the command is unchanged and the path rules are the only limit.
    """
    from . import sandbox

    if sandbox.detect_backend() != "sandbox-exec":
        return cmd
    writable = [Path(tempfile.gettempdir()).resolve()]
    if env.get("CLAUDE_CONFIG_DIR"):
        writable.append(Path(env["CLAUDE_CONFIG_DIR"]).resolve())
    if env.get("TMPDIR"):
        writable.append(Path(env["TMPDIR"]).resolve())
    if "--settings" in cmd:
        writable.append(Path(cmd[cmd.index("--settings") + 1]).resolve().parent)
    writable.append(Path("/private/tmp"))
    profile = sandbox.cli_seatbelt_profile(worktree=Path(cwd).resolve(), writable=writable)
    return ["/usr/bin/sandbox-exec", "-p", profile, *cmd]


def _rel(path: str, root: str) -> str:
    try:
        return os.path.relpath(path, root) if os.path.isabs(path) else path
    except ValueError:
        return path


def _span(seconds: int) -> str:
    """How long, in words: ``42 s`` or ``20 min``."""
    if seconds < 60:
        return f"{int(seconds)} s"
    return f"{int(seconds) // 60} min"


def _turns(out: dict) -> int:
    """How many turns of the model the run took.

    The CLI says how many turns it took when it ends with a report; when it
    was cut off (it said nothing for too long) the turns it announced are
    the ones that happened.
    """
    return int(out.get("turns") or out.get("assistant_turns") or 0)


def _has_write(names: list[str]) -> bool:
    """Whether the tools the CLI offers include the one that creates a file.

    The CLI names its tools when it starts (the event ``agent.tools``): the
    session compares them with what it asked for, because a tool the agent
    is offered and the CLI does not have is a turn lost (task #166).
    """
    return any(str(n).strip().lower() in ("write", "writefile") for n in names)


def _tools_line(tools: list[str] | tuple[str, ...]) -> str:
    """What the agent of the session can use, said in its first prompt.

    The agent must not spend a turn on a tool that is not there: the preface
    says what it has, and how to do the work when something is missing
    (task #166).
    """
    seen: set[str] = set()
    parts: list[str] = []
    for name in tools:
        purpose = _TOOL_PURPOSE.get(name, f"use {name}")
        if purpose in seen:
            continue
        seen.add(purpose)
        parts.append(f"{purpose} with {name}")
    if not parts:
        return ("You have no tools of your own in this session: do the work with the shell "
                "(a new file with cat > path << 'EOF' ... EOF) and say so in your report.")
    return ("You can " + ", ".join(parts) + ". If a tool is missing, do that work with Bash "
            "(a new file with cat > path << 'EOF' ... EOF) and say so in your report.")


def _quiet_s() -> int:
    """How long this session waits for a CLI that says nothing, in seconds.

    The setting is ``code_agent_quiet_s`` in the config of the app (or the
    environment variable ``CONDUCTLOOP_SESSIONS_QUIET_S``); without it the
    default is 20 minutes. It is never shorter than the minimum: a CLI that
    is running the test suite is working, not idle.
    """
    raw = os.environ.get(limits.QUIET_ENV) or _config().get(limits.QUIET_CONFIG_KEY)
    if raw is None or raw == "":
        return QUIET_S
    try:
        return limits.resolve_quiet_s(raw)
    except Exception:
        return QUIET_S


def claude_home_path(session_id: int) -> Path:
    """Where the private folder of Claude Code of this session is.

    It is not created: the caller may only want to know where it is (to
    remove it when the session is closed).
    """
    from .. import db

    return Path(db.DB_PATH).parent / "claude" / f"session-{int(session_id)}"


def _claude_home(session_id: int) -> Path:
    """The private folder of Claude Code for this session.

    It is the same folder for every run of the session: the transcript of the
    CLI lives there, and a task that is resumed continues with it (the CLI is
    resumed with ``--resume``). The key of the provider never stays there: it
    is written for the run and removed when the run ends.
    """
    home = claude_home_path(session_id)
    try:
        home.mkdir(parents=True, exist_ok=True)
        os.chmod(home, 0o700)
    except OSError:
        pass
    return home


class AgentCliRunner(SessionRunner):
    """A ``SessionRunner`` whose turns are taken by Claude Code."""

    def __init__(self, store: SessionStore, session_id: int, *,
                 provider_factory: providers.ProviderFactory = providers.resolve_for_session,
                 cancel: threading.Event | None = None,
                 tools_kwargs: dict[str, Any] | None = None):
        super().__init__(store, session_id, provider_factory=provider_factory, cancel=cancel,
                         tools_kwargs=tools_kwargs)
        # The CLI of this session: the runner holds the process and reads its
        # output in a thread. While that process is alive the session is
        # working, whatever its heartbeat says (task #164).
        self._proc: subprocess.Popen | None = None

    # ── is the CLI of this session alive? ───────────────────────────────
    def cli_alive(self) -> bool:
        """Whether the CLI of this session is still running.

        The runner holds the process and reads its output in a thread, so it
        knows the truth about the session: a CLI that is alive is a session
        that is working, not a session that is dead (task #164).
        """
        proc = self._proc
        if proc is None:
            return False
        try:
            return proc.poll() is None
        except Exception:      # pragma: no cover - the process is the truth
            return False

    def run_task(self, task: dict) -> RunOutcome:
        tid = task["id"]
        self.store.set_task_status(tid, self.session_id, "running")
        self.store.set_session_status(self.session_id, "running")
        self._event("task.started", {"title": task["title"], "agent": "claude-code"}, task_id=tid)
        s = self._session()
        if not self._price_ok(s, task):
            return self._stop(task, session_status="waiting_human", reason="no price for this model",
                              task_status=None, iterations=0)
        # The environment first (task #157): a task that cannot run in this
        # build waits for a human instead of burning the budget on a task
        # that cannot finish.
        reason, kind = self._environment(task)
        if reason:
            # The quota is spent: it is a wait and not a failure (task
            # #180). The task goes back to the queue and the session waits
            # for the quota to come back.
            return self._stop(task, session_status="waiting_human", reason=reason,
                              task_status="queued" if kind == "quota" else None,
                              iterations=0)
        binary = find_claude()
        base = _base_url(str(s["provider"]).lower())
        if binary is None or base is False:
            return self._stop(task, session_status="waiting_human", task_status="blocked",
                              reason="Claude Code is not available for this session", iterations=0)
        try:
            provider = self.provider_factory(s)
        except Exception as e:
            return self._stop(task, session_status="waiting_human", task_status=None,
                              reason=f"provider: {e}"[:300], iterations=0)
        key = getattr(provider, "api_key", None)
        if not key:
            return self._stop(task, session_status="waiting_human", task_status=None,
                              reason="no key for this provider", iterations=0)
        model = s["model"] or getattr(provider, "model", "") or ""
        hints = json.loads(task.get("paths_hint") or "[]")
        # A task that is resumed (it ran out of time, or it waited for the
        # quota) keeps its work in the worktree: the agent starts with it.
        resumed = task["status"] == "running"
        task_text = (f"Task #{tid}: {task['title']}\n\n{task['prompt']}"
                     + (f"\n\nExpected paths: {', '.join(hints)}" if hints else "")
                     + ("\n\n(Resumed: an earlier run of this task stopped. What it did is "
                        "already in the worktree; start with git diff.)" if resumed else ""))
        # The context of the run that failed (task #180): a task that is
        # started again is not started from zero. It carries what the run
        # before it did.
        context = self._task_context(task)
        if context:
            task_text += "\n\n" + context
        # What the previous sessions learned (task #18): the same block the
        # built-in runner puts in its first prompt, so both runners start
        # knowing what the last ones learned.
        lessons = self._lessons_block(task, task_text)
        # The text of the first prompt of the cycle, without the preface: the
        # restart of a CLI that does not offer the Write tool rebuilds the
        # prompt with it (task #166).
        cycle_base = task_text + (f"\n\n{lessons}" if lessons else "")
        # A steering note of the owner (task #269): the CLI of the session
        # takes no message in the middle of a run, so the correction goes
        # into the first prompt of the cycle and lands when the cycle
        # starts.
        steer = [m for m in self.store.list_messages(self.session_id, unread_only=True)
                 if m.get("kind") == "steer"]
        if steer:
            self.store.mark_read(m["id"] for m in steer)
            cycle_base = (STEER_PROMPT + "\n"
                          + "\n".join(f"- {m['body'][:2000]}" for m in steer)
                          + "\n\n" + cycle_base)
        prompt = PREFACE + _tools_line(TOOLS) + "\n\n" + cycle_base

        private = tempfile.mkdtemp(prefix="cl-agent-")
        os.chmod(private, 0o700)
        try:
            key_file = Path(private) / "key"
            fd = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(key)
            settings = Path(private) / "settings.json"
            settings.write_text(json.dumps({"apiKeyHelper": f"cat {key_file}"}))
            # The folder of Claude Code is the same for every run of the
            # session: the transcript of the CLI lives there, and a task that
            # is resumed continues with the context it had (--resume).
            env = _env(base or None, model, s["repo_path"], str(_claude_home(self.session_id)))
            os.makedirs(env["CLAUDE_CONFIG_DIR"], mode=0o700, exist_ok=True)
            flags = [binary, "--bare", "--model", model, "--output-format", "stream-json",
                     "--verbose", "--permission-mode", "acceptEdits", "--settings", str(settings)]
            # The tools the CLI offers the agent, and the permissions it has
            # with them (task #166).
            base_cmd = flags + ["--tools", ",".join(TOOLS), "--allowedTools", *ALLOWED_TOOLS]
            # A CLI that does not know the flag that says which tools it
            # offers (an old one) dies at once: the session goes on with the
            # tools the CLI offers by itself.
            plain_cmd = flags + ["--allowedTools", *ALLOWED_TOOLS]
            # The Claude Code session of a task that was left in flight: the
            # next run of the task continues with it, with the context it
            # had (task #161).
            agent_session = self._cli_session(tid) if resumed else None
            # Whether the agent has already been told that the CLI does not
            # offer the Write tool (task #166).
            told_no_write = False
            asks_tools = True
            # The cycles of this session (task #169): a cycle is one run of
            # the CLI plus the gate at its end. The default is one cycle,
            # which is the behaviour of today.
            max_cycles = cycles.max_cycles()
            cycle = 0
            red_cycles = 0
            # The prompt of the first cycle carries the task; the prompt of
            # the next ones carries what the gate said.
            resume_prompt = CONTINUE
            while True:
                cycle += 1
                # The session enters the cycle: from now on it is working,
                # and the card of the session says which cycle it is in
                # (task #170).
                self._cycle_begin(cycle, phase="cli")
                self._event(cycles.STARTED_EVENT, {"cycle": cycle, "max_cycles": max_cycles,
                                                    "started_at": int(time.time())},
                            task_id=tid)
                # The time of one cycle (task #169): the time of a run is the
                # time of ONE cycle, and every run of the CLI inside it
                # shares it.
                deadline = time.monotonic() + RUN_TIMEOUT_S
                # How far the branch was before this cycle: a cycle that does
                # not add a commit and leaves nothing behind has not advanced
                # it.
                ahead_before = gate.commits_ahead(s["repo_path"], s["worktree_path"],
                                                  s["base_ref"], root=self._worktrees_root())
                out = self._cycle_cli(task, s, env, base_cmd, plain_cmd, prompt=prompt,
                                      cycle_base=cycle_base, resume_prompt=resume_prompt,
                                      agent_session=agent_session, deadline=deadline,
                                      told_no_write=told_no_write, asks_tools=asks_tools)
                if out.get("stopped"):
                    self._cycle_end()
                    return out["stopped"]
                told_no_write = bool(out.get("told_no_write", told_no_write))
                asks_tools = bool(out.get("asks_tools", asks_tools))
                agent_session = out.get("session_id") or agent_session
                report = out.get("report") or ""
                turns = int(out.get("turns") or 0)

                # The provider answered "do not start now": its quota is
                # spent. The next sessions wait instead of starting tasks
                # that will fail the same way (task #157).
                if providers.is_quota_answer(report):
                    secs = providers.mark_quota_exhausted(s)
                    self._event(preflight.QUOTA_EVENT,
                                {"provider": s["provider"], "retry_after": secs}, task_id=tid)
                    self._cycle_end()
                    # The quota is spent: it is a wait and not a failure (task
                    # #180). The task goes back to the queue with the reason
                    # in the timeline, and the work the agent did is kept on
                    # the branch.
                    self._written = set(self._changed_files(s["worktree_path"]))
                    return self._leave_work(
                        task, reason=preflight.quota_reason(s, secs),
                        left=(f"the task is not finished: the quota of {s['provider']} is "
                              f"spent; the task waits in the queue and the work is on the "
                              f"branch"),
                        root=Path(s["worktree_path"]), iterations=turns, report=report,
                        task_status="queued")

                try:
                    info = worktrees.inspect(s["repo_path"], s["worktree_path"], s["base_ref"],
                                             root=self._worktrees_root())
                except worktrees.WorktreeError as e:
                    self._cycle_end()
                    return self._stop(task, session_status="waiting_human", task_status="blocked",
                                      reason=f"worktree: {e}"[:300], iterations=turns)
                self._written = set(info.changed)
                if self.cli_alive():
                    # The CLI of this session is alive: it is working on the
                    # task and it may write any moment. The task is not
                    # blocked (it is in flight) and the work it leaves behind
                    # stays in the worktree (task #164).
                    self._cycle_end()
                    return self._stop(task, session_status="waiting_human", task_status=None,
                                      reason=("the CLI of this session is still working; the work is "
                                              "kept and the task can be resumed"),
                                      iterations=turns)
                # What the cycle moved is measured at the end of the cycle
                # (task #168), and the gate says whether the session goes on
                # (task #169).
                try:
                    sha = self._commit(task, Path(s["worktree_path"]))
                except worktrees.WorktreeError as e:
                    self._cycle_end()
                    return self._stop(task, session_status="waiting_human",
                                      reason=f"integration check failed: {e}"[:300],
                                      task_status="blocked", iterations=turns)
                m = self._measure(task, s, Path(s["worktree_path"]), cycle=cycle,
                                  ahead_before=ahead_before)
                self._event("integration.dry_merge", {"clean": m.integrates,
                                                      "conflicts": m.conflicts,
                                                      "commit": sha, "cycle": cycle}, task_id=tid)
                if m.error:
                    # The measurement could not be made: the session says so
                    # instead of guessing what the cycle moved.
                    self._cycle_end()
                    return self._stop(task, session_status="waiting_human", reason=m.error[:300],
                                      task_status="blocked", iterations=turns, commit=sha)
                verdict = self._verdict(task, m, report, sha, red_before=red_cycles)
                # The session goes on while the gate is red and it has cycles
                # left: two cycles in a row with the gate red end it.
                more = (verdict.kind == "red"
                        and red_cycles + 1 < cycles.MAX_RED_CYCLES
                        and cycle < max_cycles)
                # What the cycle cost and what the session has spent in
                # total (task #170): a session of hours says it in its
                # timeline. The cost of the cycle travels in the payload and
                # not in the columns of the event: the columns add up to the
                # total of the session, and the turns are already counted.
                cost = self._cycle_cost(s)
                self._event(cycles.EVENT,
                            cycles.cycle_event(cycle, m, verdict.kind, more=more, cost=cost,
                                               duration_s=int(time.time()) - self._cycle_started_at),
                            task_id=tid)
                self._cycle_end()
                if not more:
                    return self._apply(task, verdict, turns)
                red_cycles += 1
                # The session goes on: the next cycle resumes the CLI with
                # its transcript and with what the gate said.
                cycle_base = cycles.gate_prompt(m)
                resume_prompt = cycle_base + "\n\n" + CONTINUE
                prompt = PREFACE + _tools_line(TOOLS) + "\n\n" + cycle_base
                self._written = set()
        finally:
            shutil.rmtree(private, ignore_errors=True)

    # ── one cycle of the CLI ─────────────────────────────────────────────
    def _cycle_cli(self, task: dict, s: dict, env: dict, base_cmd: list[str], plain_cmd: list[str],
                   *, prompt: str, cycle_base: str, resume_prompt: str, agent_session: str | None,
                   deadline: float, told_no_write: bool, asks_tools: bool) -> dict:
        """One cycle of the CLI of this session.

        A cycle is the run of the CLI (with the resumes it takes) plus the
        gate at its end. The resumes of a cycle are the resumes of ONE cycle
        (task #169), and the time of the cycle is the time of one run
        (``RUN_TIMEOUT_S``): every run of the CLI inside the cycle shares the
        deadline of the cycle.

        It returns what the cycle did: the report of the agent, the turns it
        took, the id of the Claude Code session (the next cycle continues with
        it) and the state of the tools of the CLI.
        """
        tid = task["id"]
        report, turns = "", 0
        retried_fresh = False
        transient_delays = (15, 45, 90)
        transient_retries = 0
        attempt = 0
        # The first resume of the cycle carries what the gate said (a cycle
        # that follows a red one); the ones after it are a plain "continue".
        resume_text = resume_prompt
        while attempt <= MAX_RESUMES:
            if self.cli_alive():
                # The CLI of this session is still alive: it is working on
                # the task. A second CLI on the same worktree would be two
                # agents writing the same files (task #164).
                self._event("agent.cli_alive", {"attempt": attempt}, task_id=tid)
                break
            cmd = list(base_cmd if asks_tools else plain_cmd)
            if agent_session:
                cont = resume_text + (("\n\n" + NO_WRITE_NOTICE) if told_no_write else "")
                cmd += ["--resume", agent_session, "-p", cont]
                self._event("agent.resumed", {"attempt": attempt, "session_id": agent_session},
                            task_id=tid)
                resume_text = CONTINUE
            else:
                cmd += ["-p", prompt]
            result = self._run(cmd, s["worktree_path"], env, task,
                               kill_without_write=not told_no_write, deadline=deadline)
            if result.get("stopped"):
                return {"stopped": result["stopped"], "report": report, "turns": turns,
                        "session_id": agent_session, "told_no_write": told_no_write,
                        "asks_tools": asks_tools, "prompt": prompt}
            if result.get("no_write") and not told_no_write:
                # The CLI does not offer the Write tool, whatever the
                # product asks for: the agent must not spend a turn on it.
                # The cycle starts again with a first prompt that says what
                # it really has and how to create a file without it (task
                # #166).
                told_no_write = True
                agent_session = None
                # The tools the agent really has: the ones the CLI offers
                # and the session allows.
                real = [t for t in (result.get("tools") or []) if t in TOOLS]
                prompt = (PREFACE + _tools_line(real) + "\n\n" + cycle_base
                          + "\n\n" + NO_WRITE_NOTICE)
                attempt += 1
                continue
            last_report = result.get("report") or ""
            report = last_report or report
            turns += int(result.get("turns") or 0)
            if result.get("failed"):
                if asks_tools and not result.get("session_id"):
                    # The CLI died before it said anything: it does not
                    # know the flag that says which tools it offers. The
                    # session goes on with the tools the CLI offers by
                    # itself, and the agent is told what it has (task
                    # #166).
                    asks_tools = False
                    agent_session = None
                    continue
                if agent_session and not retried_fresh:
                    # The CLI could not continue the session it had (the
                    # transcript was not there): the task is started again,
                    # and it carries the context of the run that failed (task
                    # #180). What the agent wrote is still in the worktree,
                    # and the new run is told what it is.
                    retried_fresh = True
                    agent_session = None
                    self._event("agent.resume_failed",
                                {"reason": "the transcript of the CLI is not there"}, task_id=tid)
                    prompt = self._restart_prompt(task, s, cycle_base, report,
                                                  told_no_write=told_no_write)
                    continue
                return {"stopped": self._stop(task, session_status="waiting_human",
                                              task_status="blocked",
                                              reason=f"Claude Code exited with {result.get('returncode')}",
                                              iterations=turns),
                        "report": report, "turns": turns, "session_id": agent_session,
                        "told_no_write": told_no_write, "asks_tools": asks_tools,
                        "prompt": prompt}
            agent_session = result.get("session_id") or agent_session
            lower_rep = last_report.lower()
            is_transient = (
                "empty or malformed response" in lower_rep
                or "overloaded" in lower_rep
                or "bad gateway" in lower_rep
                or "service unavailable" in lower_rep
            )
            if is_transient and transient_retries < len(transient_delays):
                delay = transient_delays[transient_retries]
                transient_retries += 1
                self._event("agent.retry_backoff", {
                    "retry": transient_retries,
                    "delay_s": delay,
                    "reason": last_report[:200],
                }, task_id=tid)
                if self.cancel.wait(delay):
                    return {"stopped": self._stop(task, session_status="paused",
                                                  reason="cancelled during retry backoff",
                                                  task_status=None, iterations=turns),
                            "report": report, "turns": turns, "session_id": agent_session,
                            "told_no_write": told_no_write, "asks_tools": asks_tools,
                            "prompt": prompt}
                continue
            if not (agent_session and _ANNOUNCES.match(report or "")):
                break
            attempt += 1
        return {"report": report, "turns": turns, "session_id": agent_session,
                "told_no_write": told_no_write, "asks_tools": asks_tools, "prompt": prompt}

    # ── one run of the CLI ───────────────────────────────────────────────
    def _work_left(self, m: Any, summary: str, task_id: int) -> bool:
        """Whether this run of the CLI left work behind.

        In the Claude Code path the deliverable is the code: a report of a
        run that wrote nothing is not work. The timeline of the session
        counts too (task #164): a verdict that contradicts the timeline is a
        verdict nobody can trust.
        """
        if m.changed or m.files_vs_base or m.commits or self._written:
            return True
        return self._wrote_in_timeline(task_id)

    def _changed_files(self, cwd: str) -> list[str]:
        """What the agent changed in the worktree (for the timeline).

        It never raises: the worktree may be gone, and the timeline must
        show the timeout even then."""
        try:
            s = self._session()
            info = worktrees.inspect(s["repo_path"], cwd, s["base_ref"])
            return sorted(str(p) for p in info.changed)[:50]
        except Exception:
            return []

    def _quiet_seconds(self) -> int:
        """How long this session waits for a CLI that says nothing.

        The setting wins (``code_agent_quiet_s`` in the config of the app, or
        ``CONDUCTLOOP_SESSIONS_QUIET_S``); it is never shorter than the time a
        full run of the tests needs, because a CLI that is quiet because it is
        running them is working, not idle.
        """
        return _quiet_s()

    def _restart_prompt(self, task: dict, s: dict, cycle_base: str, report: str, *,
                        told_no_write: bool = False) -> str:
        """The prompt of a task that is started again after a run that failed.

        The CLI could not be resumed (its transcript is gone), so the task
        starts again — but not from zero: the first prompt carries the
        context of the run that failed (the files it wrote, the report it
        gave and the commits it left). A task that starts again from zero
        loses the work of the run before it (task #180).
        """
        changed = self._changed_files(s["worktree_path"])
        try:
            hand = self.store.task_handover(task["id"])
        except Exception:
            hand = {"commits": [], "summary": ""}
        block = handover.context_block(
            reason="the CLI could not be resumed (its transcript is gone)",
            changed=changed, report=report, commits=hand.get("commits") or [],
            summary=hand.get("summary") or "")
        prompt = PREFACE + _tools_line(TOOLS) + "\n\n" + cycle_base + "\n\n" + block
        if told_no_write:
            prompt += "\n\n" + NO_WRITE_NOTICE
        return prompt

    def _cli_session(self, task_id: int) -> str | None:
        """The Claude Code session a task was left with.

        The runner writes it in the timeline when the CLI announces it, so a
        task that was left in flight continues with the context it had: the
        next run of the task calls the CLI with ``--resume`` and that id.
        """
        try:
            ev = self.store.last_event(self.session_id, CLI_SESSION_EVENT, task_id=task_id)
        except Exception:
            return None
        if not ev:
            return None
        payload = ev.get("payload")
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except ValueError:
                return None
        if not isinstance(payload, dict):
            return None
        sid = str(payload.get("session_id") or "").strip()
        return sid or None

    def _run(self, cmd: list[str], cwd: str, env: dict, task: dict,
             *, kill_without_write: bool = True, deadline: float | None = None) -> dict:
        """One run of the CLI.

        It reads what the CLI says and stops it when the session has to stop:
        the person cancelled, the run reached the time it was given, the CLI
        has said nothing for longer than the quiet time (task #161), or the
        CLI does not offer the tool that creates a file and the agent has not
        been told yet (task #166).

        The deadline is the one of the cycle (task #169): the time of a run
        is the time of ONE cycle, and every run of the CLI inside the cycle
        shares it.
        """
        tid = task["id"]
        cmd = _jailed(cmd, cwd=cwd, env=env)
        try:
            proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    text=True, bufsize=1, start_new_session=True)
        except OSError as e:
            return {"stopped": self._stop(task, session_status="waiting_human", task_status="blocked",
                                          reason=f"could not start Claude Code: {e}"[:300],
                                          iterations=0)}
        # The runner holds the process of the CLI: while it is alive the
        # session is working, whatever its heartbeat says (task #164).
        self._proc = proc
        if deadline is None:
            deadline = time.monotonic() + RUN_TIMEOUT_S
        quiet_limit = self._quiet_seconds()
        out: dict[str, Any] = {}
        stop = threading.Event()
        # When the CLI said something for the last time. A CLI that is quiet
        # because it is running the test suite is working, not idle: the
        # quiet time is never shorter than the time a full run of the tests
        # needs (limits.MIN_QUIET_S).
        state: dict[str, Any] = {"last": time.monotonic(), "idle": False, "quiet_s": 0.0}
        beat = time.monotonic()
        lines: queue.Queue[Any] = queue.Queue()
        end = object()

        def reader() -> None:
            # The output of the CLI is read in a thread of its own: a CLI
            # that leaves a command of its own running (the test suite in the
            # background) keeps the pipe open, and the session must not wait
            # for it forever.
            try:
                for line in proc.stdout:  # type: ignore[union-attr]
                    state["last"] = time.monotonic()
                    lines.put(line)
            except Exception:
                pass
            finally:
                lines.put(end)

        def watchdog() -> None:
            nonlocal beat
            wait = min(WATCHDOG_S, max(0.2, quiet_limit / 4.0))
            while not stop.wait(wait):
                now = time.monotonic()
                if now - beat >= WATCHDOG_S:
                    beat = now
                    try:
                        self.store.heartbeat(self.session_id)
                    except Exception:
                        # The heartbeat is a sign of life, not a reason to
                        # die: a database that is busy for a moment must not
                        # stop the watchdog (and with it the beat of the
                        # session, which is what made a working session look
                        # like a dead one — task #164).
                        pass
                if self.cancel.is_set() or now > deadline:
                    _kill(proc)
                    return
                quiet = now - state["last"]
                if quiet >= quiet_limit:
                    # The CLI has said nothing for longer than the quiet
                    # time: the session is waiting for a CLI that is not
                    # working, and it has nothing else to do (task #161).
                    state["idle"] = True
                    state["quiet_s"] = quiet
                    _kill(proc)
                    return

        threading.Thread(target=reader, daemon=True, name=f"cl-agent-out-{self.session_id}").start()
        threading.Thread(target=watchdog, daemon=True, name=f"cl-agent-{self.session_id}").start()
        grace = 0.0
        try:
            while True:
                try:
                    line = lines.get(timeout=0.5)
                except queue.Empty:
                    if proc.poll() is not None:
                        # The CLI has exited. What it left open (the test
                        # suite it ran in the background) holds the pipe, but
                        # the session does not wait for it: the work of the
                        # agent is done and its report must not be lost.
                        grace += 0.5
                        if grace >= EXIT_GRACE_S:
                            break
                        continue
                    if state["idle"] or self.cancel.is_set() or time.monotonic() > deadline:
                        _kill(proc)     # the watchdog stops it too
                        break
                    continue
                grace = 0.0
                if line is end:
                    break
                self._consume(line, cwd, tid, out)
                if out.get("no_write") and kill_without_write:
                    # The CLI does not offer the tool that creates a file: the
                    # session stops it before the agent spends a turn on it,
                    # and starts the task again with a prompt that says how to
                    # create a file without it (task #166).
                    _kill(proc)
                    break
        finally:
            stop.set()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                _kill(proc, hard=True)
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
            if proc.poll() is not None:
                # The CLI is gone: the session is not waiting for it any more.
                self._proc = None
        if self.cancel.is_set():
            # The person cancelled the session: the task goes back to the
            # queue. It is not the same thing as an idle CLI, and the two
            # are never confused.
            out["stopped"] = self._stop(task, session_status="idle", reason="cancelled",
                                        task_status="queued", iterations=_turns(out))
        elif state["idle"] and not out.get("report"):
            # The CLI said nothing for longer than the quiet time: it is not
            # working and the session has nothing else to do. The task is not
            # dead: what the agent wrote stays in the worktree, the task
            # stays in flight, and the next run continues with the context it
            # had (the CLI is resumed with --resume).
            quiet = int(state["quiet_s"])
            self._event(IDLE_EVENT,
                        {"quiet_s": quiet, "limit_s": quiet_limit,
                         "changed": self._changed_files(cwd)},
                        task_id=tid)
            out["stopped"] = self._stop(task, session_status="waiting_human", task_status=None,
                                        reason=(f"Claude Code said nothing for {_span(quiet)} "
                                                f"(quiet time {_span(quiet_limit)}); the work is "
                                                f"kept and the task can be resumed"),
                                        iterations=_turns(out))
        elif time.monotonic() > deadline:
            # A task that runs out of the time it was given is not a dead
            # task: it has work already done. It stays in flight, with that
            # work in the worktree, so the next run picks it up (the session
            # runner knows how to resume) instead of losing it (task #157).
            self._event(preflight.TIMEOUT_EVENT,
                        {"limit_s": RUN_TIMEOUT_S, "turns": _turns(out),
                         "changed": self._changed_files(cwd)},
                        task_id=tid)
            out["stopped"] = self._stop(task, session_status="waiting_human", task_status=None,
                                        reason=(f"Claude Code ran for more than "
                                                f"{RUN_TIMEOUT_S // 60} min; the work is kept "
                                                f"and the task can be resumed"),
                                        iterations=_turns(out))
        elif proc.returncode not in (0, None) and not out.get("report") and not out.get("no_write"):
            out["failed"] = True
            out["returncode"] = proc.returncode
        return out

    def _consume(self, line: str, root: str, tid: int, out: dict) -> None:
        try:
            ev = json.loads(line)
        except ValueError:
            return
        kind = ev.get("type")
        if kind == "system" and ev.get("subtype") == "init":
            out["session_id"] = ev.get("session_id")
            sid = str(ev.get("session_id") or "").strip()
            if sid:
                # The id of the Claude Code session: the task that is left in
                # flight is continued with it (--resume), with the context it
                # had (task #161).
                self._event(CLI_SESSION_EVENT, {"session_id": sid}, task_id=tid)
            # The tools the CLI really offers the agent. The product asks for
            # them with ``--tools``, but the CLI decides what it has: the
            # session says so in the timeline, and tells the agent when the
            # tool that creates a file is not there (task #166).
            tools = ev.get("tools")
            if isinstance(tools, list) and tools:
                names = [str(t) for t in tools]
                out["tools"] = names
                self._event(TOOLS_EVENT, {"tools": names}, task_id=tid)
                if not _has_write(names):
                    out["no_write"] = True
        elif kind == "assistant":
            msg = ev.get("message") or {}
            usage = msg.get("usage") or {}
            # The turns the CLI took while it was talking: a run that ends
            # without a result (the CLI was cut off) still took some.
            out["assistant_turns"] = int(out.get("assistant_turns") or 0) + 1
            s = self._session()
            tin = int(usage.get("input_tokens") or 0)
            tout = int(usage.get("output_tokens") or 0)
            # The tokens of this turn belong to the cycle that is running
            # (task #170): the timeline says what every cycle cost.
            self._cycle_tokens(tin, tout)
            self.store.record_event(
                self.session_id, "llm.turn", {"agent": "claude-code"}, task_id=tid,
                tokens_in=tin,
                tokens_out=tout,
                iteration=int(s["iterations"]) < int(s["max_iterations"]))
            for c in msg.get("content") or []:
                if c.get("type") == "tool_use":
                    self._tool_event(c.get("name") or "", c.get("input") or {}, root, tid)
        elif kind == "result":
            out["report"] = str(ev.get("result") or "").strip()
            out["turns"] = ev.get("num_turns") or 0
            out["session_id"] = ev.get("session_id") or out.get("session_id")

    def _tool_event(self, name: str, args: dict, root: str, tid: int) -> None:
        path = args.get("file_path") or args.get("path") or args.get("notebook_path")
        if name in ("Edit", "MultiEdit", "NotebookEdit"):
            self._event("tool.edit", {"ok": True, "path": _rel(str(path or ""), root)}, task_id=tid)
        elif name == "Write":
            self._event("tool.write", {"ok": True, "path": _rel(str(path or ""), root)}, task_id=tid)
        elif name == "Read":
            self._event("tool.read", {"ok": True, "path": _rel(str(path or ""), root)}, task_id=tid)
        elif name in ("Grep", "Glob"):
            self._event("tool.search", {"ok": True}, task_id=tid)
        elif name == "Bash":
            self._event("tool.run", {"ok": True, "argv": [str(args.get("command") or "")[:80]]},
                        task_id=tid)
        elif name == "TodoWrite":
            # The todo list of Claude Code IS the plan of the task: the steps it
            # is working on and the ones it finished. It is kept as an event
            # so the card in the chat can paint the checklist while it moves.
            steps = plans.normalize_todos(args.get("todos"))
            if steps:
                self._event("task.plan", {"steps": steps, "source": "todowrite"}, task_id=tid)
        elif name == "Task":
            # A subagent: another agent working inside this one.
            label = str(args.get("description") or args.get("subagent_type") or "").strip()
            self._event("agent.subtask", {"name": label[:120]}, task_id=tid)


def _kill(proc: subprocess.Popen, *, hard: bool = False) -> None:
    """Stop the CLI and everything it started (the test suite in the
    background, the shell it left open).

    ``os.killpg`` is POSIX: Windows has no group of processes to signal, so
    there the process itself is killed. A session that cannot stop its own
    CLI cannot stop anything at all (task #160).
    """
    killpg = getattr(os, "killpg", None)
    if killpg is not None:
        try:
            killpg(proc.pid, 9 if hard else 15)
            return
        except (OSError, ProcessLookupError):
            pass
    try:
        proc.kill()
    except (OSError, ProcessLookupError):
        pass
