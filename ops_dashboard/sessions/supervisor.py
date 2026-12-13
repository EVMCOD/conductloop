"""Supervisor: starts/stops session runners in threads (multi-agent PR 6,
D4/D8).

* ``start(session_id)`` — at most ``max_running`` sessions run at once
  (3 by default, configurable up to the hard maximum of 8, D4). Each session
  thread claims ONLY tasks the user assigned to it (D8; ``claim_task``
  enforces ``assigned_session_id``), runs them one at a time and heartbeats.
* ``stop(session_id)`` — clean cancellation: the runner stops between steps,
  gives the in-flight task back (``queued``, reservations released) and the
  session goes ``idle``. Worktree contents are never deleted.
* ``recover()`` — call once at process start. Sessions that were
  ``provisioning``/``running``/``closing`` when the previous process died have
  no live thread: they become ``stalled`` with an event and keep their task
  and reservations, so a human decides. They are NEVER relaunched
  automatically.
* ``check_heartbeats()`` — a running session whose heartbeat is older than
  ``stale_after_s`` is marked ``stalled`` (and asked to cancel). A session
  whose CLI is alive is not stalled: the heartbeat only beats between the
  iterations of the runner, and a CLI that is thinking looks like a session
  that is dead (task #164). A session that is in a cycle is not stalled
  either: it runs the CLI or it measures its gate, and the gate takes
  minutes (task #170).

No API/UI here; the process that hosts the dashboard owns one Supervisor.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .. import platform_caps
from . import limits, providers
from .runner import RunOutcome
from .store import SessionStore

log = logging.getLogger("conductloop.sessions.supervisor")

STARTABLE_STATUSES = ("created", "idle")
RESUMABLE_STATUSES = ("paused", "waiting_human", "stalled")
LIVE_STATUSES = ("provisioning", "running", "closing")

# The event the owner of a session writes when its thread takes it: the pid
# of the process that owns it. A pid that is still alive is a process that
# is still working on the session (task #173).
OWNER_EVENT = "session.owner"


def _process_alive(pid: int) -> bool:
    """Whether a process with that pid is still running.

    ``os.kill(pid, 0)`` asks the kernel without sending anything: a process
    that is not there answers with ``ProcessLookupError``, and a process of
    another user answers with ``PermissionError`` — which means it is
    there.
    """
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except Exception:
        return False
    return True


@dataclass
class _Handle:
    thread: threading.Thread
    cancel: threading.Event
    outcomes: list[RunOutcome] = field(default_factory=list)


class SupervisorError(RuntimeError):
    pass


class ResumeBlocked(SupervisorError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class Supervisor:
    def __init__(self, store: SessionStore, *,
                 provider_factory: providers.ProviderFactory = providers.resolve_for_session,
                 max_running: int | None = None, poll_s: float = 1.0,
                 stale_after_s: int = 900, tools_kwargs: dict[str, Any] | None = None,
                 clock: Callable[[], float] = time.time):
        self.store = store
        self.provider_factory = provider_factory
        self.max_running = limits.resolve_max_active(max_running)
        self.poll_s, self.stale_after_s = poll_s, stale_after_s
        self.tools_kwargs = dict(tools_kwargs or {})
        self.tools_kwargs.pop("allow_unsandboxed", None)  # D2: never
        self._clock = clock
        # When this process began (the supervisor is created once, and the
        # recovery runs once with it): a session created after this moment
        # belongs to a process that started later.
        self._born_at = int(self._clock())
        self._lock = threading.Lock()
        self._handles: dict[int, _Handle] = {}
        # The runners of every session that has one, by session: the runner
        # holds the process of the CLI of its session and it is the one that
        # knows whether that CLI is alive (task #164). A runner whose thread
        # died with its CLI still alive stays here: that CLI is still writing
        # in the worktree of the session.
        self._runners: dict[int, list[tuple[threading.Thread, Any]]] = {}

    # ── lifecycle ───────────────────────────────────────────────────────
    def running(self) -> list[int]:
        with self._lock:
            return [sid for sid, h in self._handles.items() if h.thread.is_alive()]

    def cli_alive(self, session_id: int) -> bool:
        """Whether the CLI of this session is still running.

        The runner of the session holds the process of its CLI and reads its
        output in a thread: it is the truth about the session. A session whose
        CLI is alive is a session that is working, whatever its heartbeat says
        (task #164).

        Every runner of the session is asked, not only the last one: a session
        that was resumed while its previous CLI was still running has two, and
        the one that is alive is the one that matters.

        It never raises: a session must not die because the runner did not
        answer.
        """
        with self._lock:
            entries = list(self._runners.get(int(session_id)) or [])
        alive = False
        for thread, runner in entries:
            try:
                running = bool(runner.cli_alive())
            except Exception:
                log.debug("could not ask the runner of session %s whether its CLI is alive",
                          session_id, exc_info=True)
                running = False
            if running:
                alive = True
            elif not thread.is_alive():
                # The thread is gone and its CLI with it: the runner is
                # forgotten. A runner whose thread died with its CLI still
                # alive stays: the CLI is still writing in the worktree.
                with self._lock:
                    kept = self._runners.get(int(session_id)) or []
                    if (thread, runner) in kept:
                        kept.remove((thread, runner))
        return alive

    def in_cycle(self, session_id: int) -> bool:
        """Whether the session is in a cycle right now.

        A cycle is one run of the CLI plus the gate at its end (task
        #169). A session that is in a cycle is **working**: it runs the CLI
        or it measures its gate, and the gate runs the offline evals of the
        repository — minutes of work with no beat of the heartbeat in
        between.

        The runner of the session knows it (it is the one that is in the
        cycle), and every runner of the session is asked: a session that
        was resumed while its previous runner was still in a cycle has
        two, and the one that is in a cycle is the one that matters.

        It never raises: a session must not die because the runner did not
        answer.
        """
        with self._lock:
            entries = list(self._runners.get(int(session_id)) or [])
        for thread, runner in entries:
            if not thread.is_alive():
                # The thread of this runner is gone: the cycle ended with it,
                # even if the runner never said so (a runner that died with
                # its CLI keeps its flag, and a session that cannot be
                # resumed for ever is a session that is lost).
                continue
            try:
                if bool(runner.in_cycle()):
                    return True
            except Exception:
                log.debug("could not ask the runner of session %s whether it is in a cycle",
                          session_id, exc_info=True)
        return False

    def working(self, session_id: int) -> bool:
        """Whether the session is working right now.

        It is working when its CLI is alive (task #164) or when it is in a
        cycle (task #170): a session that is working is never a dead
        session, and it never gets a second CLI on the same worktree.
        """
        return self.cli_alive(session_id) or self.in_cycle(session_id)

    def cycle_info(self, session_id: int) -> dict[str, Any]:
        """Which cycle the session is in, and how long it has been working.

        The truth of the runner of the session (task #170): the card of the
        session says it, and it says it even when the timeline of the
        session is one event behind.
        """
        with self._lock:
            entries = list(self._runners.get(int(session_id)) or [])
        for _thread, runner in entries:
            try:
                info = runner.cycle_info()
            except Exception:
                log.debug("could not ask the runner of session %s for its cycle",
                          session_id, exc_info=True)
                continue
            if info.get("phase"):
                return dict(info)
        return {"cycle": 0, "phase": "", "started_at": 0, "working_s": 0}

    def start(self, session_id: int, *, stop_when_idle: bool = False) -> None:
        s = self.store.get_session(session_id)
        if s is None:
            raise SupervisorError("no such session")
        if s["status"] not in STARTABLE_STATUSES:
            raise SupervisorError(f"session is {s['status']}; only {STARTABLE_STATUSES} can start")
        if not s["worktree_path"] and str(s.get("browser_mode") or "off") == "off":
            raise SupervisorError("session has no worktree")  # browser sessions (PR 8) have none
        if s["worktree_path"]:
            platform_caps.require_code_sessions()  # Windows: no sandbox, no code sessions
        if self.cli_alive(session_id):
            # The CLI of this session is still running: a second one on the
            # same worktree would be two agents writing the same files
            # (task #164).
            raise SupervisorError("the CLI of this session is still running")
        if self.in_cycle(session_id):
            # The session is in a cycle (it runs the CLI or it measures its
            # gate): it is working, and a second runner on the same
            # worktree would be two agents writing the same files
            # (task #170).
            raise SupervisorError("this session is in a cycle; it is working")
        with self._lock:
            alive = [sid for sid, h in self._handles.items() if h.thread.is_alive()]
            if session_id in alive:
                raise SupervisorError("session already running")
            if len(alive) >= self.max_running:
                raise limits.SessionLimitError(
                    f"{len(alive)} sessions running; limit is {self.max_running}")
            cancel = threading.Event()
            h = _Handle(threading.Thread(target=self._loop, args=(session_id, cancel, stop_when_idle),
                                         name=f"cl-session-{session_id}", daemon=True), cancel)
            self._handles[session_id] = h
        self.store.set_session_status(session_id, "idle")
        self.store.record_event(session_id, "session.started", {"max_running": self.max_running})
        h.thread.start()

    def resume(self, session_id: int, *, confirm_stalled: bool = False) -> None:
        """Explicit user action: continue a ``paused`` / ``waiting_human`` session
        (after raising the budget or setting a price) — or a ``stalled`` one only
        with ``confirm_stalled``. Refuses while the cause is still there."""
        s = self.store.get_session(session_id)
        if s is None:
            raise SupervisorError("no such session")
        if s["status"] not in RESUMABLE_STATUSES:
            raise SupervisorError(f"session is {s['status']}; only {RESUMABLE_STATUSES} resume")
        if s["status"] == "stalled" and not confirm_stalled:
            raise ResumeBlocked("confirm_required",
                                "stalled sessions only resume with an explicit confirmation")
        if self.cli_alive(session_id):
            # The CLI of this session is alive: it is working on its task, and
            # a second CLI on the same worktree would be two agents writing
            # the same files (task #164). The session waits for the one it
            # has.
            raise ResumeBlocked("cli_alive",
                                "the CLI of this session is still running; wait for it to finish")
        if self.in_cycle(session_id):
            # The session is in a cycle — it measures its gate, and the gate
            # takes minutes: it is working, and it must not get a second
            # runner on the same worktree (task #170).
            raise ResumeBlocked("in_cycle",
                                "this session is in a cycle; it is working; wait for it to finish")
        if not providers.flat_rate(s["provider"]) \
                and self.store.model_price(s["provider"], s["model"]) is None:
            raise ResumeBlocked("price_missing", "set a price for this model first")
        if s["budget_cost_cents"] > 0 and s["cost_cents_est"] >= s["budget_cost_cents"]:
            raise ResumeBlocked("budget_exhausted", "raise the budget first")
        if s["iterations"] >= s["max_iterations"]:
            raise ResumeBlocked("iteration_limit", "raise max_iterations first")
        with self._lock:
            h = self._handles.get(session_id)
            if h is not None and h.thread.is_alive():
                raise SupervisorError("session thread still running")
        self.store.set_session_status(session_id, "idle")
        self.store.record_event(session_id, "session.resumed", {"from": s["status"]})
        self.start(session_id)

    def stop(self, session_id: int, *, timeout: float = 30.0) -> bool:
        """Cancel and wait. Returns True if the thread ended within ``timeout``."""
        with self._lock:
            h = self._handles.get(session_id)
        if h is None:
            return True
        h.cancel.set()
        h.thread.join(timeout)
        done = not h.thread.is_alive()
        if done:
            self.store.record_event(session_id, "session.stopped", {"by": "user"})
        return done

    def shutdown(self, timeout: float = 30.0) -> None:
        for sid in list(self._handles):
            self.stop(sid, timeout=timeout)

    def wait(self, session_id: int, timeout: float | None = None) -> list[RunOutcome]:
        with self._lock:
            h = self._handles.get(session_id)
        if h is None:
            return []
        h.thread.join(timeout)
        return list(h.outcomes)

    # ── the session thread ──────────────────────────────────────────────
    def _loop(self, session_id: int, cancel: threading.Event, stop_when_idle: bool) -> None:
        from .browser_runner import runner_class_for  # browser sessions: PR 8
        runner = runner_class_for(self.store, session_id)(
            self.store, session_id, provider_factory=self.provider_factory,
            cancel=cancel, tools_kwargs=self.tools_kwargs)
        h = self._handles[session_id]
        # The supervisor asks the runner whether its CLI is alive: the runner
        # holds the process (task #164). The runner stays registered while
        # its thread lives, and it is forgotten when it does not.
        with self._lock:
            self._runners.setdefault(session_id, []).append((threading.current_thread(), runner))
        # This process owns the session from now on: it writes its pid, so
        # another process that recovers the sessions knows that this one is
        # alive and does not steal the work (task #173).
        try:
            self.store.record_event(session_id, OWNER_EVENT,
                                    {"pid": os.getpid(), "born_at": self._born_at})
        except Exception:
            log.debug("the owner of the session %s could not be written", session_id,
                      exc_info=True)
        try:
            while not cancel.is_set():
                self.store.heartbeat(session_id)
                s = self.store.get_session(session_id)
                if s is None or s["status"] not in ("idle", "created"):
                    return  # paused / waiting_human / stalled / closed: a human acts
                # A task left in flight by a pause/stall the user resolved
                # (resume) continues first; otherwise claim the next assigned one.
                task = self.store.in_flight_task(session_id)
                if task is not None and task["status"] == "needs_review":
                    task = None
                if task is None:
                    task = self.store.claim_task(session_id)
                if task is None:
                    if stop_when_idle:
                        return
                    cancel.wait(self.poll_s)
                    continue
                outcome = runner.run_task(task)
                h.outcomes.append(outcome)
                if outcome.session_status != "idle":
                    return
        except Exception as e:  # never leave a session silently "running"
            log.exception("session %s crashed", session_id)
            self.store.set_session_status(session_id, "failed", last_error=f"supervisor: {e!s}"[:300])
            self.store.record_event(session_id, "session.crashed", {"error": type(e).__name__})
        finally:
            # A session that a job of the agent opened says what it moved
            # and what it cost when it ends (task #171). The job of the
            # scheduler that started it writes it down in its own run and in
            # the timeline of the session.
            try:
                from .. import agent_jobs

                agent_jobs.session_finished(session_id)
            except Exception:
                log.debug("the end of the session %s could not be reported", session_id,
                          exc_info=True)
            # The runner is forgotten when its CLI is gone. A runner whose
            # thread ended with its CLI still alive stays registered: that
            # CLI is still writing in the worktree of the session, and a
            # second CLI on the same worktree would be two agents writing
            # the same files (task #164).
            try:
                still_alive = bool(runner.cli_alive())
            except Exception:
                still_alive = False
            if not still_alive:
                with self._lock:
                    runners = self._runners.get(session_id) or []
                    entry = (threading.current_thread(), runner)
                    if entry in runners:
                        runners.remove(entry)

    # ── recovery / health ───────────────────────────────────────────────
    def recover(self) -> list[int]:
        """Mark sessions left live by a previous process as ``stalled``.

        A session that **another live process** is working on is not left by
        a previous process, and marking it stalled kills the work of a
        session that is running: the agent of the director, while the app
        starts, for instance.

        The truth about a session of another process is in the database —
        the runner of that session is not in this one — and it is the
        **process that owns it** (the owner writes its pid when it takes
        the session, and a pid that is still alive is a process that is
        still working), the **cycle** that has not ended (the session runs
        the CLI or measures its gate, and that takes minutes) and the
        **order** (a session created after this process began belongs to a
        process that started later).

        The heartbeat is not one of them: it beats between the iterations
        of the runner, so a session that just started beats too, and a
        session left by a dead process looks alive for a few seconds.
        """
        mine = set(self.running())
        now = int(self._clock())
        out = []
        for s in self.store.list_sessions(active_only=True):
            if s["status"] in LIVE_STATUSES and s["id"] not in mine:
                if self._alive_elsewhere(s, now):
                    continue
                self.store.set_session_status(s["id"], "stalled",
                                              last_error="process restarted while running; "
                                                         "not relaunched automatically")
                self.store.record_event(s["id"], "session.stalled", {"reason": "restart"})
                out.append(s["id"])
        return out

    def _alive_elsewhere(self, session: dict, now: int) -> bool:
        """Whether a session that this process does not own is alive anyway.

        Three facts, because the runner of another process is not in this
        one:

        * the **process that owns it**: the owner writes its pid when it
          takes the session, and a pid that is still alive is a process
          that is still working on it;
        * the **cycle** that has not ended: the session is running the CLI
          or measuring its gate, and that takes minutes with no beat of the
          heartbeat in between (task #170);
        * the **order**: a session created after this process began belongs
          to a process that started later.
        """
        sid = int(session.get("id") or 0)
        try:
            created = int(session.get("created_at") or 0)
            if created and created > self._born_at:
                return True   # a process that started after this one
        except (TypeError, ValueError):
            pass
        try:
            if self.store.cycle_progress(sid, now=now).get("in_cycle"):
                return True
        except Exception:
            log.debug("the cycle of the session %s could not be read", sid, exc_info=True)
        pid = self._owner_pid(sid)
        if pid and _process_alive(pid):
            return True
        return False

    def _owner_pid(self, session_id: int) -> int:
        """The pid of the process that took the session (0 when there is none).

        The owner writes it when its thread takes the session. It is the
        truth about a session of another process: a pid that is still alive
        is a process that is still working on it.
        """
        try:
            rows = self.store.list_events(int(session_id), limit=50)
        except Exception:
            return 0
        for ev in rows:
            if ev.get("kind") != OWNER_EVENT:
                continue
            payload = ev.get("payload")
            if isinstance(payload, str):
                try:
                    payload = json.loads(payload)
                except (TypeError, ValueError):
                    payload = {}
            if isinstance(payload, dict):
                try:
                    return int(payload.get("pid") or 0)
                except (TypeError, ValueError):
                    return 0
        return 0

    def check_heartbeats(self) -> list[int]:
        now = int(self._clock())
        out = []
        for s in self.store.list_sessions(active_only=True):
            hb = s["heartbeat_at"] or s["updated_at"]
            if s["status"] in LIVE_STATUSES and now - int(hb or 0) > self.stale_after_s:
                if self.working(s["id"]):
                    # The session is working: its CLI is alive (task #164) or
                    # it is in a cycle — it runs the CLI or it measures its
                    # gate, and the gate takes minutes (task #170). The
                    # heartbeat only beats between the iterations of the
                    # runner, so a session that is working looks like a
                    # session that is dead.
                    continue
                with self._lock:
                    h = self._handles.get(s["id"])
                if h is not None:
                    h.cancel.set()
                self.store.set_session_status(s["id"], "stalled",
                                              last_error=f"no heartbeat for {now - int(hb or 0)}s")
                self.store.record_event(s["id"], "session.stalled", {"reason": "heartbeat"})
                out.append(s["id"])
        return out
