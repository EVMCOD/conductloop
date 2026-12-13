"""Repository over the multi-agent session tables (migration 8).

Every write that must be race-free runs in one ``BEGIN IMMEDIATE`` transaction
on its own connection, so concurrent sessions (threads or processes) serialise
on SQLite's write lock:

* task claim — a single ``UPDATE … WHERE status='queued' … RETURNING``;
* path claims — conflict check + insert of all patterns, all-or-nothing;
* session creation — active-slot count + insert.

Secrets: sessions keep ``key_ref`` (a keychain item name) only; free text going
into events/messages is scrubbed of key-shaped strings before it is stored.
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from typing import Any

from . import handover, limits, paths
from .limits import SessionLimitError, SessionValidationError
from .paths import PathConflictError

log = logging.getLogger("conductloop.sessions")

_RETURNING = sqlite3.sqlite_version_info >= (3, 35, 0)


def _ph(values: Iterable[str]) -> str:
    return ",".join("'" + v + "'" for v in values)  # constants from limits only


_ACTIVE_SQL = _ph(limits.ACTIVE_SESSION_STATUSES)
_CLAIMING_SQL = _ph(limits.CLAIMING_SESSION_STATUSES)
_IN_FLIGHT_SQL = _ph(limits.IN_FLIGHT_TASK_STATUSES)
_SLOT_HOLDING_SQL = _ph(limits.SLOT_HOLDING_SESSION_STATUSES)
_WORKING_SQL = _ph(limits.WORKING_TASK_STATUSES)

# The sessions that hold a concurrency slot: the ones that are working, and
# the idle ones that still have a task in flight. An idle session with
# nothing in flight is waiting for a human, not working: it does not hold a
# slot, so it does not stop another session from starting. Only the statuses
# and the task states of ``limits`` go into this string; the values are
# always parameters.
_SLOT_CONDITION = (
    f"(s.status IN ({_SLOT_HOLDING_SQL}) OR (s.status = 'idle' AND EXISTS ("
    f"SELECT 1 FROM session_tasks t WHERE t.owner_session_id = s.id "
    f"AND t.status IN ({_WORKING_SQL}))))")


def normalize_repo_path(repo_path: str) -> str:
    if not isinstance(repo_path, str) or not repo_path.strip():
        raise SessionValidationError("repo_path", "required")
    return os.path.normpath(os.path.abspath(os.path.expanduser(repo_path.strip())))


def _json_list(value: Iterable[Any] | None, field: str) -> str:
    items = list(value or [])
    if not all(isinstance(x, (str, int)) and not isinstance(x, bool) for x in items):
        raise SessionValidationError(field, "must be a list of strings/ints")
    return json.dumps(items)


def _scrub(value: Any) -> Any:
    if isinstance(value, str):
        return limits.redact(value)
    if isinstance(value, dict):
        return {k: _scrub(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub(v) for v in value]
    return value


def _metric_text(value: Any) -> str | None:
    """The number a task moves, as it is stored: one line, not a paragraph."""
    from . import objective

    text = " ".join(str(value or "").split())
    if not text:
        return None
    return text[:objective.MAX_METRIC_CHARS]


def empty_handover() -> dict:
    """The handover of a session that left nothing: the same shape, empty."""
    return {"session_id": 0, "task_id": None, "task_title": "", "task_status": "",
            "reason": "", "kind": handover.KIND_NONE, "summary": "", "files": [],
            "commits": [], "branch": ""}


def _json_commits(value: Any) -> list[dict]:
    """The commits of a task, as a list of dicts.

    A column that is empty, that is not JSON or that holds something else is
    not a reason for the server to fail: it is a task that committed
    nothing.
    """
    if isinstance(value, (list, tuple)):
        raw = list(value)
    else:
        try:
            raw = json.loads(value or "[]")
        except (TypeError, ValueError):
            return []
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    for item in raw:
        if isinstance(item, dict):
            sha = str(item.get("sha") or "")
            if not sha:
                continue
            out.append({"sha": sha, "branch": str(item.get("branch") or ""),
                        "session_id": item.get("session_id")})
        else:
            sha = str(item or "")
            if sha:
                out.append({"sha": sha, "branch": "", "session_id": None})
    return out


def _event_payload(event: dict) -> dict:
    """The payload of an event, as a dict: never raises, never a 500."""
    payload = (event or {}).get("payload")
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except (TypeError, ValueError):
            return {}
    return payload if isinstance(payload, dict) else {}


class SessionStore:
    def __init__(self, connect: Callable[[], sqlite3.Connection] | None = None,
                 clock: Callable[[], float] = time.time,
                 max_iterations_limit: int | None = None):
        if connect is None:
            from .. import db as _db

            connect = _db.get_connection
        self._connect = connect
        self._clock = clock
        # None → resolved per call (env var or the default of 60).
        self._max_iterations_limit = max_iterations_limit

    # ── plumbing ──────────────────────────────────────────────────────────
    def _now(self) -> int:
        return int(self._clock())

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        conn.isolation_level = None  # explicit transaction control
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
        finally:
            conn.close()

    @contextmanager
    def _read(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            yield conn
        finally:
            conn.close()

    @staticmethod
    def _row(row: sqlite3.Row | None) -> dict | None:
        return dict(row) if row is not None else None

    # A task cannot start until every dependency is ``done``. One that is
    # failed, cancelled, blocked or gone will not get there on its own, so the
    # task behind it is ``blocked`` with this reason instead of looking ready
    # in the queue. The prefix is how a dependency block is told apart from
    # the other reasons a task is blocked (a conflict, a worktree error).
    DEPENDENCY_BLOCK_PREFIX = "blocked by dependency: "
    _BAD_DEPENDENCY = ("failed", "cancelled", "blocked")

    def _reconcile_dependencies(self, c: sqlite3.Connection, now: int) -> None:
        """Block queued tasks behind a dependency that cannot finish, and give
        back to the queue the ones whose dependencies recovered. Repeats until
        nothing changes, so a whole chain follows. Runs inside the caller's
        write transaction."""
        bad = ",".join(f"'{s}'" for s in self._BAD_DEPENDENCY)
        prefix = self.DEPENDENCY_BLOCK_PREFIX
        for _ in range(1000):  # a chain longer than this is not realistic
            rows = c.execute(
                "SELECT t.id AS id, d.value AS dep, x.status AS dep_status "
                "FROM session_tasks t, json_each(t.depends_on) d "
                "LEFT JOIN session_tasks x ON x.id = d.value "
                "WHERE t.owner_session_id IS NULL AND (t.status = 'queued' "
                "  OR (t.status = 'blocked' AND substr(t.result_summary, 1, ?) = ?)) "
                f"AND (x.id IS NULL OR x.status IN ({bad})) "
                "ORDER BY t.id, d.key", (len(prefix), prefix)).fetchall()
            reasons: dict[int, list[str]] = {}
            for r in rows:
                reasons.setdefault(int(r["id"]), []).append(
                    f"#{r['dep']} is {r['dep_status'] or 'missing'}")
            changed = 0
            for tid, why in reasons.items():
                # Also refreshes the reason of a task already blocked by a
                # dependency when another one goes bad; unchanged rows are
                # not counted, so the loop ends.
                reason = prefix + ", ".join(why)
                changed += c.execute(
                    "UPDATE session_tasks SET status = 'blocked', result_summary = ?, "
                    "updated_at = ? WHERE id = ? AND owner_session_id IS NULL "
                    "AND (status = 'queued' OR (status = 'blocked' "
                    "  AND substr(result_summary, 1, ?) = ? AND result_summary <> ?))",
                    (reason, now, tid, len(prefix), prefix, reason)).rowcount
            changed += c.execute(
                "UPDATE session_tasks SET status = 'queued', result_summary = NULL, "
                "updated_at = ? WHERE status = 'blocked' AND owner_session_id IS NULL "
                "AND substr(result_summary, 1, ?) = ? "
                "AND NOT EXISTS (SELECT 1 FROM json_each(session_tasks.depends_on) d "
                "  LEFT JOIN session_tasks x ON x.id = d.value "
                f"  WHERE x.id IS NULL OR x.status IN ({bad}))",
                (now, len(prefix), prefix)).rowcount
            if not changed:
                return

    # ── repos (D7) ────────────────────────────────────────────────────────
    def mark_repo(self, repo_path: str, *, project_key: str | None = None,
                  enabled: bool = True) -> str:
        """The user marks (or unmarks) a repo as usable by sessions."""
        rp, now = normalize_repo_path(repo_path), self._now()
        with self._tx() as c:
            c.execute(
                "INSERT INTO session_repos (repo_path, project_key, enabled, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT(repo_path) DO UPDATE SET "
                "project_key = COALESCE(excluded.project_key, project_key), "
                "enabled = excluded.enabled, updated_at = excluded.updated_at",
                (rp, project_key, 1 if enabled else 0, now, now))
            if not enabled:  # revoking a repo also revokes every write reservation on it
                c.execute("UPDATE path_claims SET released_at = ? "
                          "WHERE repo_path = ? AND released_at IS NULL", (now, rp))
        return rp

    def is_repo_marked(self, repo_path: str) -> bool:
        with self._read() as c:
            r = c.execute("SELECT enabled FROM session_repos WHERE repo_path = ?",
                          (normalize_repo_path(repo_path),)).fetchone()
        return bool(r and r[0])

    def list_repos(self) -> list[dict]:
        with self._read() as c:
            return [dict(r) for r in c.execute("SELECT * FROM session_repos ORDER BY repo_path")]

    def active_sessions_on_repo(self, repo_path: str) -> int:
        with self._read() as c:
            return c.execute(f"SELECT COUNT(*) FROM agent_sessions WHERE repo_path = ? "
                             f"AND status IN ({_ACTIVE_SQL})",
                             (normalize_repo_path(repo_path),)).fetchone()[0]

    # ── sessions ──────────────────────────────────────────────────────────
    def create_session(self, *, name: str, role: str, provider: str, model: str,
                       repo_path: str, base_ref: str, budget_cost_cents: int,
                       budget_currency: str = limits.BUDGET_CURRENCY,
                       budget_tokens: int | None = None,
                       max_iterations: int = limits.DEFAULT_MAX_ITERATIONS,
                       key_ref: str | None = None, scope_globs: Iterable[str] = (),
                       project_key: str | None = None, agent_member_id: int | None = None,
                       max_active: int | None = None) -> int:
        for field, val in (("name", name), ("role", role), ("provider", provider),
                           ("model", model), ("base_ref", base_ref)):
            if not isinstance(val, str) or not val.strip():
                raise SessionValidationError(field, "required")
        limits.validate_budget(budget_cost_cents, budget_currency, budget_tokens)
        limits.validate_iterations(max_iterations, self._max_iterations_limit)
        key_ref = limits.validate_key_ref(key_ref, provider)
        cap = limits.resolve_max_active(max_active)
        scope = json.dumps([paths.normalize(g) for g in scope_globs])
        rp, now = normalize_repo_path(repo_path), self._now()
        with self._tx() as c:
            r = c.execute("SELECT enabled FROM session_repos WHERE repo_path = ?", (rp,)).fetchone()
            if not (r and r[0]):
                raise SessionValidationError("repo_path", "repo is not marked for multi-agent sessions")
            active = c.execute(
                f"SELECT COUNT(*) FROM agent_sessions s WHERE {_SLOT_CONDITION}").fetchone()[0]
            if active >= cap:
                raise SessionLimitError(f"{active} active sessions; limit is {cap}")
            cur = c.execute(
                "INSERT INTO agent_sessions (name, role, scope_globs, provider, model, key_ref, "
                "project_key, repo_path, base_ref, budget_currency, budget_cost_cents, "
                "budget_tokens, max_iterations, agent_member_id, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (name.strip(), role.strip(), scope, provider.strip(), model.strip(), key_ref,
                 project_key, rp, base_ref.strip(), budget_currency, budget_cost_cents,
                 budget_tokens, max_iterations, agent_member_id, now, now))
            return int(cur.lastrowid or 0)

    def set_session_worktree(self, session_id: int, worktree_path: str, branch: str) -> bool:
        """Record the session's worktree (created by ``worktrees.create``)."""
        if not worktree_path or not branch:
            raise SessionValidationError("worktree_path", "path and branch are required")
        with self._tx() as c:
            return c.execute(
                "UPDATE agent_sessions SET worktree_path = ?, branch = ?, updated_at = ? "
                "WHERE id = ?", (str(worktree_path), branch, self._now(), session_id)).rowcount == 1

    def update_session_limits(self, session_id: int, *, budget_cost_cents: int | None = None,
                              max_iterations: int | None = None) -> dict:
        """User raises (or sets) the budget / iteration cap, e.g. before resuming.
        The budget must stay above what was already spent."""
        s = self.get_session(session_id)
        if s is None:
            raise SessionValidationError("session_id", "no such session")
        sets, args = [], []
        if budget_cost_cents is not None:
            limits.validate_budget(budget_cost_cents, s["budget_currency"], s["budget_tokens"])
            if budget_cost_cents > 0 and budget_cost_cents <= s["cost_cents_est"]:
                raise SessionValidationError("budget_cost_cents",
                                             "must be above what the session already spent (or 0 for unlimited)")
            sets.append("budget_cost_cents = ?")
            args.append(budget_cost_cents)
        if max_iterations is not None:
            limits.validate_iterations(max_iterations, self._max_iterations_limit)
            sets.append("max_iterations = ?")
            args.append(max_iterations)
        if sets:
            with self._tx() as c:
                c.execute(f"UPDATE agent_sessions SET {', '.join(sets)}, updated_at = ? WHERE id = ?",
                          [*args, self._now(), session_id])
        return self.get_session(session_id) or {}

    def in_flight_task(self, session_id: int) -> dict | None:
        with self._read() as c:
            return self._row(c.execute(
                f"SELECT * FROM session_tasks WHERE owner_session_id = ? AND status IN "
                f"({_IN_FLIGHT_SQL}) ORDER BY id LIMIT 1", (session_id,)).fetchone())

    # ── the concurrency slots ─────────────────────────────────────────────
    def slot_holders(self) -> list[dict]:
        """The sessions that hold a concurrency slot, oldest first.

        An idle session with nothing in flight is not one of them: it waits
        for a human, it does not work, and it must not stop another session
        from starting.
        """
        with self._read() as c:
            rows = c.execute(
                f"SELECT s.* FROM agent_sessions s WHERE {_SLOT_CONDITION} ORDER BY s.id").fetchall()
        return [dict(r) for r in rows]

    def idle_sessions_with_work(self) -> list[dict]:
        """The idle sessions that still have a task in flight (stuck work)."""
        with self._read() as c:
            rows = c.execute(
                "SELECT s.* FROM agent_sessions s WHERE s.status = 'idle' AND EXISTS ("
                f"SELECT 1 FROM session_tasks t WHERE t.owner_session_id = s.id "
                f"AND t.status IN ({_WORKING_SQL})) ORDER BY s.updated_at, s.id").fetchall()
        return [dict(r) for r in rows]

    def idle_sessions_without_work(self) -> list[dict]:
        """The idle sessions with nothing in flight: finished, waiting for review."""
        with self._read() as c:
            rows = c.execute(
                "SELECT s.* FROM agent_sessions s WHERE s.status = 'idle' AND NOT EXISTS ("
                f"SELECT 1 FROM session_tasks t WHERE t.owner_session_id = s.id "
                f"AND t.status IN ({_WORKING_SQL})) ORDER BY s.updated_at, s.id").fetchall()
        return [dict(r) for r in rows]

    def sessions_with_working_tasks(self) -> set[int]:
        """The sessions that have a task in flight (claimed or running).

        A session with work in flight is working, whatever its own status
        says, so it must not be closed behind the task's back: the task goes
        back to the queue and the work is lost. A task counts for the session
        that owns it and for the session it was assigned to.
        """
        with self._read() as c:
            rows = c.execute(
                "SELECT DISTINCT owner_session_id AS sid FROM session_tasks "
                f"WHERE status IN ({_WORKING_SQL}) AND owner_session_id IS NOT NULL "
                "UNION "
                "SELECT DISTINCT assigned_session_id AS sid FROM session_tasks "
                f"WHERE status IN ({_WORKING_SQL}) AND assigned_session_id IS NOT NULL"
            ).fetchall()
        return {int(r[0]) for r in rows}

    def make_room(self, *, limit: int = 1) -> list[int]:
        """Close the oldest idle sessions to make room for a new one.

        The ones with work in flight come first: closing them frees the slot
        and their task goes back to the queue, where another session can take
        it. Then the ones with nothing in flight: they are finished, and their
        worktree is freed. Returns the ids closed.
        """
        candidates = self.idle_sessions_with_work() + self.idle_sessions_without_work()
        closed: list[int] = []
        for session in candidates[:max(1, int(limit))]:
            sid = int(session["id"])
            if not self.set_session_status(sid, "closed",
                                           last_error="closed to make room for a new session"):
                continue
            self.record_event(sid, "session.auto_closed",
                              dict(reason="idle session closed to make room for a new one"))
            closed.append(sid)
        return closed

    def heartbeat(self, session_id: int) -> None:
        now = self._now()
        with self._tx() as c:
            c.execute("UPDATE agent_sessions SET heartbeat_at = ? WHERE id = ?", (now, session_id))

    # ── the cycles of a session (task #170) ──────────────────────────────
    def cycle_progress(self, session_id: int, *, now: int | None = None) -> dict:
        """The cycles of the session: which one it is in, how many it has
        done and how long it has been working.

        A cycle starts with the event ``run.cycle_started`` and ends with
        the event ``run.cycle``: the timeline of the session is the truth
        about them. The time of a cycle that has not ended is measured to
        the last heartbeat of the session: a session whose process died
        does not work for ever.

        ``{"cycle", "cycles_done", "working_s", "in_cycle"}`` — the cycle
        is the last one the session began (the one it is in while it
        works), ``cycles_done`` how many it finished and ``working_s`` the
        seconds it has been working, in total.
        """
        from . import cycles

        now = now or self._now()
        with self._read() as c:
            rows = c.execute(
                "SELECT kind, created_at FROM session_events WHERE session_id = ? "
                "AND kind IN (?, ?) ORDER BY id",
                (int(session_id), cycles.STARTED_EVENT, cycles.EVENT)).fetchall()
            hb = c.execute("SELECT heartbeat_at FROM agent_sessions WHERE id = ?",
                           (int(session_id),)).fetchone()
            st = c.execute("SELECT status FROM agent_sessions WHERE id = ?",
                           (int(session_id),)).fetchone()
        last_beat = int(hb["heartbeat_at"]) if hb and hb["heartbeat_at"] else 0
        cycle = 0
        done = 0
        working = 0
        opened: int | None = None
        for row in rows:
            if row["kind"] == cycles.STARTED_EVENT:
                cycle += 1
                opened = int(row["created_at"])
            else:
                done += 1
                if opened is not None:
                    working += max(0, int(row["created_at"]) - opened)
                    opened = None
        if opened is not None:
            # A cycle that has not ended in the events, of a session that is
            # not running any more, is a cycle that ended without saying so:
            # the session is waiting for a person, or it is closed. The
            # events are the truth, but a session that is not running cannot
            # be in a cycle.
            status = str(st["status"]) if st else ""
            if status and status not in ("running", "provisioning", "closing"):
                opened = None
        if opened is not None:
            # The cycle that has not ended: it is measured to the last beat
            # of the session, never to a clock that runs for ever.
            working += max(0, min(now, last_beat or now) - opened)
        return {"cycle": cycle, "cycles_done": done, "working_s": working,
                "in_cycle": opened is not None}

    def task_cost(self, task_id: int) -> dict:
        """What a task cost: its tokens, its EUR and its cycles.

        Every event of the task carries the tokens of its turn and the cost
        the store computed with the price of the model: the sum of them is
        what the task cost (task #170).

        ``{"tokens_in", "tokens_out", "tokens", "cents", "eur", "cycles"}``.
        """
        from . import cycles

        with self._read() as c:
            row = c.execute(
                "SELECT COALESCE(SUM(tokens_in), 0) AS tin, COALESCE(SUM(tokens_out), 0) AS tout, "
                "COALESCE(SUM(cost_cents_est), 0) AS cents, "
                "COALESCE(SUM(CASE WHEN kind = ? THEN 1 ELSE 0 END), 0) AS cycles "
                "FROM session_events WHERE task_id = ?",
                (cycles.EVENT, int(task_id))).fetchone()
        tin = int(row["tin"] or 0)
        tout = int(row["tout"] or 0)
        cents = float(row["cents"] or 0.0)
        return {"tokens_in": tin, "tokens_out": tout, "tokens": tin + tout,
                "cents": cents, "eur": round(cents / 100.0, 4),
                "cycles": int(row["cycles"] or 0)}

    def spent_since(self, since: int) -> float:
        """What the sessions have spent since a moment, in cents.

        Every event of a session carries the cost of its turn: the sum of the
        events of the day is what the day cost. It is the money of the loop
        (task #179) — the cap of the app is measured with it.

        The total of a session is not used here: a session that crosses
        midnight would carry yesterday's money into today.
        """
        with self._read() as c:
            row = c.execute(
                "SELECT COALESCE(SUM(cost_cents_est), 0) AS cents FROM session_events "
                "WHERE created_at >= ?", (int(since),)).fetchone()
        return float(row["cents"] if row else 0.0)

    def has_event(self, session_id: int, kind: str, *, task_id: int | None = None) -> bool:
        sql = "SELECT 1 FROM session_events WHERE session_id = ? AND kind = ?"
        args: list[Any] = [session_id, kind]
        if task_id is not None:
            sql += " AND task_id = ?"
            args.append(task_id)
        with self._read() as c:
            return c.execute(sql + " LIMIT 1", args).fetchone() is not None

    def last_event(self, session_id: int, kind: str, *,
                   task_id: int | None = None) -> dict | None:
        """The newest event of a kind in the timeline of a session (its payload
        still as text: the caller decodes it).

        It is what a run reads to continue what the previous run of the same
        task left (the id of the Claude Code session, task #161).
        """
        sql = "SELECT * FROM session_events WHERE session_id = ? AND kind = ?"
        args: list[Any] = [session_id, kind]
        if task_id is not None:
            sql += " AND task_id = ?"
            args.append(task_id)
        sql += " ORDER BY id DESC LIMIT 1"
        with self._read() as c:
            return self._row(c.execute(sql, args).fetchone())

    def injected_lessons(self, session_id: int, task_id: int) -> dict:
        """The rules that went into the first prompt of this task.

        The event ``learning.lessons_injected`` is the record of it: it says
        which lessons and which observations the task started with. Reading
        it back (and not the runner's memory) means the outcome of the task
        can be measured even when the task was resumed by another process.

        ``{"lessons": [...], "observations": [...]}`` — empty when the task
        started without any rule.
        """
        empty: dict[str, list[int]] = {"lessons": [], "observations": []}
        try:
            with self._read() as c:
                row = c.execute(
                    "SELECT payload FROM session_events WHERE session_id = ? AND task_id = ? "
                    "AND kind = 'learning.lessons_injected' ORDER BY id DESC LIMIT 1",
                    (session_id, task_id)).fetchone()
        except Exception:
            return empty
        if row is None or not row["payload"]:
            return empty
        try:
            payload = json.loads(row["payload"])
        except (TypeError, ValueError):
            return empty
        if not isinstance(payload, dict):
            return empty
        out = dict(empty)
        for key in ("lessons", "observations"):
            values = payload.get(key)
            if isinstance(values, list):
                out[key] = [int(v) for v in values if isinstance(v, int) and not isinstance(v, bool)]
        return out

    def model_price(self, provider: str, model: str) -> dict | None:
        with self._read() as c:
            return self._row(c.execute("SELECT * FROM model_prices WHERE provider = ? AND model = ?",
                                       (provider, model)).fetchone())

    def get_session(self, session_id: int) -> dict | None:
        """The session row plus ``usage_includes_estimates``: True when any
        model turn's tokens were estimated instead of reported by the provider."""
        with self._read() as c:
            row = self._row(c.execute("SELECT * FROM agent_sessions WHERE id = ?",
                                      (session_id,)).fetchone())
            if row is not None:
                row["usage_includes_estimates"] = c.execute(
                    "SELECT 1 FROM session_events WHERE session_id = ? AND kind = 'llm.turn' "
                    "AND json_extract(payload, '$.estimated') = 1 LIMIT 1",
                    (session_id,)).fetchone() is not None
            return row

    def list_sessions(self, *, active_only: bool = False) -> list[dict]:
        """Session rows, each with ``usage_includes_estimates`` like get_session."""
        sql = ("SELECT s.*, EXISTS (SELECT 1 FROM session_events e WHERE e.session_id = s.id "
               "AND e.kind = 'llm.turn' AND json_extract(e.payload, '$.estimated') = 1) "
               "AS usage_includes_estimates FROM agent_sessions s")
        if active_only:
            sql += f" WHERE s.status IN ({_ACTIVE_SQL})"
        with self._read() as c:
            rows = [dict(r) for r in c.execute(sql + " ORDER BY s.id")]
        for r in rows:
            r["usage_includes_estimates"] = bool(r["usage_includes_estimates"])
        return rows

    def set_session_status(self, session_id: int, status: str, *,
                           last_error: str | None = None) -> bool:
        if status not in limits.SESSION_STATUSES:
            raise SessionValidationError("status", f"unknown session status {status!r}")
        now = self._now()
        terminal = status in ("closed", "failed")
        with self._tx() as c:
            cur_row = c.execute("SELECT status FROM agent_sessions WHERE id = ?",
                                (session_id,)).fetchone()
            if cur_row is not None and cur_row[0] in ("closed", "failed") and not terminal:
                # A finished session never comes back: reactivating it would
                # also skip the concurrency-slot check done at creation.
                raise SessionValidationError("status", f"session is {cur_row[0]}; create a new one")
            cur = c.execute(
                "UPDATE agent_sessions SET status = ?, updated_at = ?, "
                "last_error = COALESCE(?, last_error), "
                "closed_at = CASE WHEN ? THEN ? ELSE closed_at END WHERE id = ?",
                (status, now, limits.redact(last_error) if last_error else None,
                 1 if terminal else 0, now, session_id))
            if terminal:  # a finished session never keeps reservations…
                c.execute("UPDATE path_claims SET released_at = ? "
                          "WHERE session_id = ? AND released_at IS NULL", (now, session_id))
                # …nor work it can no longer do: claimed/running/blocked tasks go
                # back to the queue (needs_review stays: its result is on the
                # session's branch and the user can still review it). They are
                # unassigned too: only the assigned session may claim a task,
                # and this one never will again, so leaving its id there kept
                # the task "queued" for ever. Same for assigned work it had not
                # started yet. The user assigns them to another session.
                note = f"[returned to the queue: session #{session_id} {status}]"
                c.execute("UPDATE session_tasks SET status = 'queued', owner_session_id = NULL, "
                          "assigned_session_id = NULL, "
                          "result_summary = CASE WHEN result_summary IS NULL OR result_summary = '' "
                          "THEN ? ELSE result_summary || char(10) || char(10) || ? END, "
                          "updated_at = ? WHERE owner_session_id = ? "
                          "AND status IN ('claimed', 'running', 'blocked')",
                          (note, note, now, session_id))
                c.execute("UPDATE session_tasks SET assigned_session_id = NULL, updated_at = ? "
                          "WHERE assigned_session_id = ? AND owner_session_id IS NULL "
                          "AND status IN ('queued', 'blocked')", (now, session_id))
                self._reconcile_dependencies(c, now)
            changed = cur.rowcount == 1
        if changed and status == "failed":
            # A session that could not finish is a lesson too (task #16).
            self.observe_failure("failed", last_error or "the session failed",
                                 session_id=session_id)
        return changed

    # ── tasks (D8: user assigns in v1) ────────────────────────────────────
    def enqueue_task(self, *, title: str, prompt: str, assigned_session_id: int | None = None,
                     paths_hint: Iterable[str] = (), role_hint: str | None = None,
                     priority: int = 0, depends_on: Iterable[int] = (),
                     created_by: str = "user", legacy_task_id: int | None = None,
                     metric: str | None = None) -> int:
        if not isinstance(title, str) or not title.strip():
            raise SessionValidationError("title", "required")
        hints = json.dumps([paths.normalize(p) for p in paths_hint])
        deps = _json_list(depends_on, "depends_on")
        now = self._now()
        with self._tx() as c:
            for dep in json.loads(deps):
                if c.execute("SELECT 1 FROM session_tasks WHERE id = ?", (dep,)).fetchone() is None:
                    raise SessionValidationError("depends_on", f"unknown task {dep!r}")
            # A database that has not reached migration 51 yet (an old copy of
            # the app) has no ``metric`` column: the task is queued without
            # it, and the number is written when the migration runs.
            cols = [r[1] for r in c.execute("PRAGMA table_info(session_tasks)")]
            names = ["title", "prompt", "role_hint", "paths_hint", "assigned_session_id",
                     "priority", "depends_on", "legacy_task_id", "created_by"]
            values: list[Any] = [title.strip(), prompt or "", role_hint, hints,
                                  assigned_session_id, int(priority), deps, legacy_task_id,
                                  created_by]
            if "metric" in cols:
                names.append("metric")
                values.append(_metric_text(metric))
            names += ["created_at", "updated_at"]
            values += [now, now]
            cur = c.execute(
                "INSERT INTO session_tasks (" + ", ".join(names) + ") VALUES ("
                + ", ".join("?" * len(names)) + ")", values)
            self._reconcile_dependencies(c, now)
            return int(cur.lastrowid or 0)

    def set_task_metric(self, task_id: int, metric: str) -> bool:
        """The number of the product the task moves (task #158).

        What the person answered when the session asked for it. Only a task
        that is not finished takes it: a task that is done moved its number
        already. A task that was waiting for the number stops waiting: the
        reason it carried is the marker the chat finds it by.
        """
        from . import objective

        text = _metric_text(metric)
        if not text:
            raise SessionValidationError("metric", "required")
        now = self._now()
        with self._tx() as c:
            cols = [r[1] for r in c.execute("PRAGMA table_info(session_tasks)")]
            if "metric" not in cols:
                # An old copy of the app: the column comes with migration 51.
                return False
            row = c.execute("SELECT result_summary FROM session_tasks WHERE id = ?",
                            (task_id,)).fetchone()
            if row is None:
                return False
            summary = str(row[0] or "")
            waiting = objective.MISSING_REASON in summary
            cur = c.execute(
                "UPDATE session_tasks SET metric = ?, result_summary = ?, updated_at = ? "
                "WHERE id = ? AND status NOT IN ('done', 'cancelled')",
                (text, None if waiting else summary, now, task_id))
            return cur.rowcount == 1

    def assign_task(self, task_id: int, session_id: int | None) -> bool:
        """User (re)assigns a not-yet-claimed task."""
        with self._tx() as c:
            cur = c.execute(
                "UPDATE session_tasks SET assigned_session_id = ?, updated_at = ? "
                "WHERE id = ? AND owner_session_id IS NULL AND status IN ('queued', 'blocked')",
                (session_id, self._now(), task_id))
            return cur.rowcount == 1

    def list_tasks(self, *, session_id: int | None = None, status: str | None = None,
                   after_id: int = 0, limit: int = 100) -> list[dict]:
        sql = "SELECT * FROM session_tasks WHERE id > ?"
        args: list[Any] = [int(after_id)]
        if session_id is not None:
            sql += " AND (assigned_session_id = ? OR owner_session_id = ?)"
            args += [session_id, session_id]
        if status is not None:
            sql += " AND status = ?"
            args.append(status)
        with self._read() as c:
            return [dict(r) for r in c.execute(sql + " ORDER BY id LIMIT ?",
                                               [*args, max(1, min(int(limit), 500))])]

    def cancel_task(self, task_id: int, *, reason: str = "cancelled by user") -> bool:
        """User cancels a task that isn't finished; its reservations are released.
        Callers stop a session running it first."""
        now = self._now()
        with self._tx() as c:
            cur = c.execute(
                "UPDATE session_tasks SET status = 'cancelled', result_summary = ?, updated_at = ? "
                "WHERE id = ? AND status NOT IN ('done', 'cancelled')", (reason, now, task_id))
            if cur.rowcount != 1:
                return False
            c.execute("UPDATE path_claims SET released_at = ? WHERE task_id = ? "
                      "AND released_at IS NULL", (now, task_id))
            self._reconcile_dependencies(c, now)
            return True

    def review_task(self, task_id: int, *, accept: bool, note: str | None = None) -> bool:
        """User review of a ``needs_review`` task. Accept → ``done``; reject →
        ``failed`` (owner cleared). Both release reservations and free the
        session. Never merges anything."""
        now = self._now()
        status = "done" if accept else "failed"
        summary = ("accepted" if accept else "rejected") + (f" by user: {note}" if note else " by user")
        owner: int | None = None
        with self._tx() as c:
            row = c.execute("SELECT owner_session_id FROM session_tasks WHERE id = ?",
                            (task_id,)).fetchone()
            owner = int(row["owner_session_id"]) if row and row["owner_session_id"] else None
            cur = c.execute(
                f"UPDATE session_tasks SET status = ?, "
                f"owner_session_id = {'owner_session_id' if accept else 'NULL'}, "
                "result_summary = COALESCE(result_summary, '') || ? , updated_at = ? "
                "WHERE id = ? AND status = 'needs_review'",
                (status, f"\n\n[{limits.redact(summary)}]", now, task_id))
            if cur.rowcount != 1:
                return False
            c.execute("UPDATE path_claims SET released_at = ? WHERE task_id = ? "
                      "AND released_at IS NULL", (now, task_id))
            self._reconcile_dependencies(c, now)
        if accept:
            # The owner kept the work: the rules that went into it helped
            # (task #155). The verdict of the owner is written down even when
            # the session that ran the task never got to say how it ended,
            # so the loop is measured from the verdicts and not only from the
            # sessions that happened to report.
            #
            # But a hand is a hand (task #167): when the session of the task
            # had failed and the owner carried it to the end, the rules did
            # not carry it. The failure of the session stands and the rescue
            # is written down as its own fact.
            self.observe_lesson_outcome(task_id, status="done", session_id=owner, by_hand=True)
        else:
            # The owner cleared the task: it is a lesson too (task #16).
            self.observe_failure("failed", f"rejected by the owner: {note}" if note
                                 else "rejected by the owner",
                                 session_id=owner, task_id=task_id)
            # The task reached "needs_review" and was counted as helpful;
            # the owner rejected it, so it was not: the measurement follows
            # the task (task #19).
            self.observe_lesson_outcome(task_id, status="failed", session_id=owner, by_hand=True)
        return True

    # ── learning (task #16) ───────────────────────────────────────────────
    def observe_failure(self, kind: str, reason: str | None, *, session_id: int | None = None,
                        task_id: int | None = None) -> None:
        """Leave one observation in the learning system.

        A task that ends ``blocked`` or ``failed`` is a lesson: the same
        blockage three times in a row is a pattern the owner has to see. The
        observation carries no path, no secret and no text of the session —
        only what kind of failure it was.

        It never raises: a session must not die because the learning log did
        not answer.
        """
        try:
            from ..learning import observations
            sid = int(session_id) if session_id else None
            repo_path = None
            if sid:
                s = self.get_session(sid)
                repo_path = (s or {}).get("repo_path")
            observations.record(kind, reason, session_id=sid, task_id=task_id,
                                repo_path=repo_path)
        except Exception:
            log.debug("could not record the observation", exc_info=True)

    def observe_lesson_outcome(self, task_id: int, *, status: str,
                                session_id: int | None = None,
                                by_hand: bool = False) -> int:
        """Did the rules that went into the prompt of this task help? (task #19)

        The rules are read back from the event ``learning.lessons_injected``,
        so the measurement survives a task that was resumed by another
        process. The verdict of the task replaces the one it had before: a
        task that reached ``needs_review`` and was then rejected by the
        owner ends up counted as ``neutral``.

        ``by_hand`` says that the verdict comes from a person and not from
        the session (the owner accepted the work, the owner integrated the
        branch). A task that came through after its session failed came
        through by hand: the rules did not carry it, so the failure of the
        session stands and the rescue is written down as its own fact
        (task #167).

        It never raises: a session must not die because the learning log did
        not answer.
        """
        try:
            from ..learning import impact
            outcome = impact.outcome_for(status)
            if outcome is None:
                return 0
            sid = int(session_id) if session_id else None
            if not sid:
                return 0
            injected = self.injected_lessons(sid, int(task_id))
            if not injected.get("lessons") and not injected.get("observations"):
                return 0
            rows = impact.record(outcome, lesson_ids=injected.get("lessons"),
                                 observation_ids=injected.get("observations"),
                                 session_id=sid, task_id=int(task_id), by_hand=by_hand)
            # The measurement has a consequence (task #174): a rule that was
            # measured and did not help is retired now, so the first prompt
            # of the next task does not carry it any more.
            impact.retire_unhelpful()
            return rows
        except Exception:
            log.debug("could not record the outcome of the injected rules", exc_info=True)
            return 0

    def get_task(self, task_id: int) -> dict | None:
        with self._read() as c:
            return self._row(c.execute("SELECT * FROM session_tasks WHERE id = ?",
                                       (task_id,)).fetchone())

    _CLAIM_WHERE = (
        "status = 'queued' AND owner_session_id IS NULL AND assigned_session_id = :sid "
        f"AND EXISTS (SELECT 1 FROM agent_sessions s WHERE s.id = :sid AND s.status IN ({_CLAIMING_SQL})) "
        "AND NOT EXISTS (SELECT 1 FROM session_tasks o WHERE o.owner_session_id = :sid "
        f"  AND o.status IN ({_IN_FLIGHT_SQL})) "
        # A dependency that does not exist (any more) blocks too.
        "AND NOT EXISTS (SELECT 1 FROM json_each(session_tasks.depends_on) d "
        "  LEFT JOIN session_tasks x ON x.id = d.value WHERE x.id IS NULL OR x.status <> 'done')"
    )

    def claim_task(self, session_id: int, task_id: int | None = None) -> dict | None:
        """Atomically give one queued task to ``session_id``: the given task, or
        its highest-priority assigned one. Returns the task or None. A session
        holds at most one in-flight task; dependencies must be done."""
        params: dict[str, Any] = {"sid": session_id, "now": self._now(), "tid": task_id}
        pick = "id = :tid" if task_id is not None else (
            "id = (SELECT id FROM session_tasks WHERE " + self._CLAIM_WHERE +
            " ORDER BY priority DESC, id LIMIT 1)")
        sql = ("UPDATE session_tasks SET owner_session_id = :sid, status = 'claimed', "
               "attempts = attempts + 1, claimed_at = :now, updated_at = :now "
               f"WHERE {pick} AND {self._CLAIM_WHERE}")
        with self._tx() as c:
            # Tasks left queued behind a dead dependency (databases from
            # before this was tracked) get their reason before the pick.
            self._reconcile_dependencies(c, params["now"])
            if _RETURNING:
                row = c.execute(sql + " RETURNING *", params).fetchone()
                return self._row(row)
            cur = c.execute(sql, params)  # pragma: no cover - SQLite < 3.35
            if cur.rowcount != 1:
                return None
            return self._row(c.execute(
                "SELECT * FROM session_tasks WHERE owner_session_id = :sid AND claimed_at = :now "
                "ORDER BY updated_at DESC, id DESC LIMIT 1", params).fetchone())

    def set_task_status(self, task_id: int, session_id: int, status: str, *,
                        result_summary: str | None = None) -> bool:
        """Owner-only transition. ``queued``/``failed`` give the task back (no
        owner); ``done``/``cancelled``/``queued``/``failed`` release its claims."""
        if status not in limits.TASK_STATUSES or status == "claimed":
            raise SessionValidationError("status", f"invalid task status {status!r}")
        now = self._now()
        release = status in ("done", "cancelled", "queued", "failed")
        owner_expr = "NULL" if status in ("queued", "failed") else "owner_session_id"
        with self._tx() as c:
            cur = c.execute(
                f"UPDATE session_tasks SET status = ?, owner_session_id = {owner_expr}, "
                "result_summary = COALESCE(?, result_summary), updated_at = ? "
                # A user cancel (or accept) is final: a runner that was still
                # finishing a provider call must not overwrite it.
                "WHERE id = ? AND owner_session_id = ? AND status NOT IN ('cancelled', 'done')",
                (status, limits.redact(result_summary) if result_summary else None,
                 now, task_id, session_id))
            if cur.rowcount != 1:
                return False
            if release:
                c.execute("UPDATE path_claims SET released_at = ? "
                          "WHERE task_id = ? AND released_at IS NULL", (now, task_id))
            self._reconcile_dependencies(c, now)
            return True

    # ── the work a task carries (task #180) ──────────────────────────────
    def set_task_commits(self, task_id: int, commits: Iterable[Any]) -> bool:
        """The commits of the branch of a task (the ``commits`` column).

        They are the durable trace of the work of a session: a task that is
        started again carries them, even when another session takes it
        (task #180). The column is a JSON list and every entry is a dict
        ``{"sha", "branch", "session_id"}``; a commit that is already there
        is not written twice.
        """
        now = self._now()
        items = [c for c in commits if c]
        with self._tx() as c:
            row = c.execute("SELECT commits FROM session_tasks WHERE id = ?",
                            (int(task_id),)).fetchone()
            if row is None:
                return False
            try:
                old = json.loads(row[0] or "[]")
            except (TypeError, ValueError):
                old = []
            if not isinstance(old, list):
                old = []
            seen = {str(x.get("sha")) for x in old if isinstance(x, dict)}
            for item in items:
                sha = str(item.get("sha") or "") if isinstance(item, dict) else str(item)
                if not sha or sha in seen:
                    continue
                seen.add(sha)
                old.append(item)
            cur = c.execute("UPDATE session_tasks SET commits = ?, updated_at = ? WHERE id = ?",
                            (json.dumps(old, default=str), now, int(task_id)))
            return cur.rowcount == 1

    def task_handover(self, task_id: int) -> dict:
        """What a previous run of this task left behind.

        The commits of its branch and its summary: the context that travels
        with the task when it is started again (task #180). It is empty when
        the task has never been run.
        """
        row = self.get_task(int(task_id))
        if row is None:
            return {"commits": [], "summary": ""}
        try:
            commits = json.loads(row.get("commits") or "[]")
        except (TypeError, ValueError):
            commits = []
        if not isinstance(commits, list):
            commits = []
        return {"commits": commits, "summary": str(row.get("result_summary") or "")}

    # ── the work a session leaves ready to be taken (task #183) ───────────
    # The events that say a session left its work ready: the first one says
    # why it stopped (the cap of the turns, the quota of the provider), the
    # second one says that the CLI could not continue the session it had.
    HANDOVER_EVENTS = ("work.left_ready", "agent.resume_failed")

    def session_handover(self, session_id: int) -> dict:
        """What this session left ready to be taken (task #183).

        The reason it stopped, the summary of the run, the files it touched
        and the commits it left on its branch: the four things the card of
        the session shows, and the context a task that starts again carries.

        It never raises: a session that left nothing has an empty handover,
        not an error. The person must see the card of a session that has
        work waiting, and never a 500 of the server.
        """
        found = self.handover_map([session_id])
        return found.get(int(session_id)) or empty_handover()

    def handover_map(self, session_ids: Iterable[int] | None = None) -> dict[int, dict]:
        """The handover of every session of the list (task #183).

        One query for the tasks that left something, one for the events that
        say why: the list of the sessions is not asked the database once per
        session. Every value of the query is a parameter: nothing the person
        types reaches the SQL.
        """
        wanted: list[int] | None = None
        if session_ids is not None:
            wanted = []
            for sid in session_ids:
                try:
                    wanted.append(int(sid))
                except (TypeError, ValueError):
                    continue
        tasks = self._handover_tasks(wanted)
        if not tasks:
            return {}
        by_session: dict[int, list[dict]] = {}
        for row in tasks:
            for owner in (row.get("assigned_session_id"), row.get("owner_session_id")):
                if owner is None:
                    continue
                by_session.setdefault(int(owner), []).append(row)
        events = self._handover_events(sorted(by_session))
        out: dict[int, dict] = {}
        for sid, rows in by_session.items():
            rows.sort(key=lambda r: int(r.get("id") or 0))
            hand = self._build_handover(sid, rows, events.get(sid, []))
            if hand["task_id"] or hand["reason"] or hand["summary"] \
                    or hand["files"] or hand["commits"]:
                out[sid] = hand
        return out

    def _handover_tasks(self, session_ids: list[int] | None) -> list[dict]:
        """The tasks that left something ready to be taken.

        A task is one of them when it carries the commits of its branch or
        the summary of a session that stopped: the two things a handover is
        made of. A task that finished well has neither, and it is not a
        handover.
        """
        sql = ("SELECT id, title, status, result_summary, commits, assigned_session_id, "
               "owner_session_id FROM session_tasks WHERE "
               "(COALESCE(commits, '') NOT IN ('', '[]') "
               "OR result_summary LIKE ?)")
        args: list[Any] = [handover.STOPPED_PREFIX + "%"]
        if session_ids is not None:
            if not session_ids:
                return []
            marks = ",".join("?" * len(session_ids))
            sql += (f" AND (assigned_session_id IN ({marks}) "
                    f"OR owner_session_id IN ({marks}))")
            args += list(session_ids) * 2
        try:
            with self._read() as c:
                return [dict(r) for r in c.execute(sql + " ORDER BY id", args)]
        except Exception:
            log.debug("the handover tasks could not be read", exc_info=True)
            return []

    def _handover_events(self, session_ids: list[int]) -> dict[int, list[dict]]:
        """The events that say why a session stopped, newest first."""
        out: dict[int, list[dict]] = {}
        if not session_ids:
            return out
        kinds = ",".join("?" * len(self.HANDOVER_EVENTS))
        # SQLite has a limit of parameters per statement: the ids go in
        # batches, so the query never asks for more than the database gives.
        for start in range(0, len(session_ids), 200):
            chunk = session_ids[start:start + 200]
            marks = ",".join("?" * len(chunk))
            sql = (f"SELECT session_id, kind, task_id, payload FROM session_events "
                   f"WHERE session_id IN ({marks}) AND kind IN ({kinds}) ORDER BY id DESC")
            try:
                with self._read() as c:
                    rows = [dict(r) for r in c.execute(sql, [*chunk, *self.HANDOVER_EVENTS])]
            except Exception:
                log.debug("the handover events could not be read", exc_info=True)
                return out
            for row in rows:
                out.setdefault(int(row["session_id"]), []).append(row)
        return out

    def _build_handover(self, session_id: int, tasks: list[dict],
                        events: list[dict]) -> dict:
        """The handover of one session, out of its tasks and its events."""
        left = None            # the event that says the work is ready
        cli = None             # the event that says the CLI could not go on
        for ev in events:
            kind = str(ev.get("kind") or "")
            if kind == "work.left_ready" and left is None:
                left = ev
            elif kind == "agent.resume_failed" and cli is None:
                cli = ev
        # The newest of the two is the one that says why the session is
        # where it is now.
        primary = left
        if cli is not None and (primary is None
                                or int(cli.get("id") or 0) > int(primary.get("id") or 0)):
            primary = cli
        task = None
        if primary is not None and primary.get("task_id"):
            tid = int(primary["task_id"])
            for row in tasks:
                if int(row.get("id") or 0) == tid:
                    task = row
                    break
            if task is None:
                task = self.get_task(tid)
        if task is None and tasks:
            task = tasks[-1]
        commits = _json_commits(task.get("commits") if task else None)
        summary = str((task or {}).get("result_summary") or "")
        reason = ""
        if primary is not None:
            reason = str(_event_payload(primary).get("reason") or "")
        if not reason:
            reason = handover.summary_reason(summary)
        files: list[str] = []
        if left is not None:
            for path in _event_payload(left).get("files") or ():
                text = str(path or "")
                if text and text not in files:
                    files.append(text)
        task_id = int((task or {}).get("id") or 0) or None
        if task_id:
            for path in self.task_writes(session_id, task_id):
                if path not in files:
                    files.append(path)
        branch = handover.branch_of(commits)
        if not branch and left is not None:
            branch = str(_event_payload(left).get("branch") or "")
        return {
            "session_id": int(session_id),
            "task_id": task_id,
            "task_title": str((task or {}).get("title") or ""),
            "task_status": str((task or {}).get("status") or ""),
            "reason": reason,
            "kind": handover.reason_kind(reason),
            "summary": summary,
            "files": files[:handover.MAX_FILES],
            "commits": commits,
            "branch": branch,
        }

    def requeue_task(self, task_id: int) -> bool:
        """Give a task back to the queue so a session can pick it up again.

        The work of the task is not lost: the task keeps its commits and its
        summary, and the runner reads them as the context of the new run
        (task #180). A task that is already in the queue is left there: the
        quota of the provider leaves it waiting, and the 1-click of the card
        only has to start the session again.

        Only a task that is not finished can go back to the queue: a task
        that is done, cancelled or failed stays as it is.
        """
        now = self._now()
        with self._tx() as c:
            cur = c.execute(
                "UPDATE session_tasks SET status = 'queued', owner_session_id = NULL, "
                "updated_at = ? WHERE id = ? AND status IN ('needs_review', 'blocked', 'queued')",
                (now, int(task_id)))
            if cur.rowcount != 1:
                return False
            c.execute("UPDATE path_claims SET released_at = ? "
                      "WHERE task_id = ? AND released_at IS NULL", (now, int(task_id)))
            self._reconcile_dependencies(c, now)
            return True

    def task_writes(self, session_id: int, task_id: int) -> list[str]:
        """The files a session wrote in a task (the timeline is the truth).

        It is part of the context a task that is started again carries: what
        the run that failed had already written (task #180).
        """
        out: list[str] = []
        try:
            with self._read() as c:
                rows = c.execute(
                    "SELECT payload FROM session_events WHERE session_id = ? AND task_id = ? "
                    "AND kind IN ('tool.write', 'tool.edit') ORDER BY id",
                    (int(session_id), int(task_id))).fetchall()
        except Exception:
            return out
        for row in rows:
            payload = row["payload"]
            if isinstance(payload, str):
                try:
                    payload = json.loads(payload)
                except (TypeError, ValueError):
                    continue
            if not isinstance(payload, dict):
                continue
            path = str(payload.get("path") or "")
            if path and path not in out:
                out.append(path)
        return out

    # ── path claims (D3) ──────────────────────────────────────────────────
    @staticmethod
    def _active_claims_sql() -> str:
        return ("SELECT * FROM path_claims WHERE repo_path = ? AND released_at IS NULL "
                "AND (expires_at IS NULL OR expires_at > ?)")

    def claim_paths(self, session_id: int, patterns: Iterable[str], *,
                    task_id: int | None = None, ttl_seconds: int | None = None,
                    overlap: Callable[[str, str], bool] | None = None) -> list[dict]:
        """Reserve ``patterns`` for writing, all-or-nothing. ``overlap`` replaces
        the conservative pattern-only check (e.g. ``paths.precise_overlap`` bound
        to the worktree's file list). Hot files and
        lockfiles are always ``exclusive`` (one task at a time, even within a
        session); other claims are ``write`` (shareable only by the same
        session). Raises PathConflictError and grants nothing on any clash."""
        wanted = list(dict.fromkeys(paths.normalize(p) for p in patterns))
        if not wanted:
            raise SessionValidationError("patterns", "at least one path is required")
        now = self._now()
        expires = now + int(ttl_seconds) if ttl_seconds else None
        with self._tx() as c:
            s = c.execute("SELECT repo_path, status FROM agent_sessions WHERE id = ?",
                          (session_id,)).fetchone()
            if s is None or s["status"] not in limits.ACTIVE_SESSION_STATUSES:
                raise SessionValidationError("session_id", "no such active session")
            repo = s["repo_path"]
            enabled = c.execute("SELECT enabled FROM session_repos WHERE repo_path = ?",
                                (repo,)).fetchone()
            if not (enabled and enabled[0]):
                raise SessionValidationError("repo_path", "this repo is no longer enabled for sessions")
            if task_id is not None and c.execute(
                    "SELECT 1 FROM session_tasks WHERE id = ? AND (owner_session_id = ? OR "
                    "(owner_session_id IS NULL AND assigned_session_id = ?))",
                    (task_id, session_id, session_id)).fetchone() is None:
                # Otherwise a session could tag a claim with another session's
                # task, and that task finishing would release it.
                raise SessionValidationError("task_id", "the task does not belong to this session")
            held = [dict(r) for r in c.execute(self._active_claims_sql(), (repo, now))]
            conflicts, granted_existing, to_insert = [], [], []
            for p in wanted:
                mode = "exclusive" if paths.is_exclusive(p) else "write"
                same = next((h for h in held if h["session_id"] == session_id
                             and h["task_id"] == task_id and h["pattern"] == p), None)
                if same is not None:
                    granted_existing.append(same)
                    continue
                for h in held:
                    if not (overlap or paths.overlaps)(p, h["pattern"]):
                        continue
                    other_session = h["session_id"] != session_id
                    exclusive_clash = ("exclusive" in (mode, h["mode"])) and h["task_id"] != task_id
                    if other_session or exclusive_clash:
                        conflicts.append({"pattern": p, "mode": mode,
                                          "held_pattern": h["pattern"], "held_mode": h["mode"],
                                          "held_session_id": h["session_id"],
                                          "held_task_id": h["task_id"], "held_claim_id": h["id"]})
                to_insert.append((p, mode))
            if conflicts:
                raise PathConflictError(conflicts)
            out = list(granted_existing)
            for p, mode in to_insert:
                cur = c.execute(
                    "INSERT INTO path_claims (session_id, task_id, repo_path, pattern, mode, "
                    "created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (session_id, task_id, repo, p, mode, now, expires))
                out.append(dict(c.execute("SELECT * FROM path_claims WHERE id = ?",
                                          (cur.lastrowid,)).fetchone()))
            return out

    def release_paths(self, session_id: int, *, task_id: int | None = None,
                      claim_ids: Iterable[int] | None = None) -> int:
        sql, args = ("UPDATE path_claims SET released_at = ? WHERE session_id = ? "
                     "AND released_at IS NULL"), [self._now(), session_id]
        if task_id is not None:
            sql += " AND task_id = ?"
            args.append(task_id)
        ids = [int(i) for i in claim_ids] if claim_ids is not None else None
        if ids is not None:
            if not ids:
                return 0
            sql += f" AND id IN ({','.join('?' * len(ids))})"
            args.extend(ids)
        with self._tx() as c:
            return c.execute(sql, args).rowcount

    def active_claims(self, session_id: int | None = None,
                      repo_path: str | None = None) -> list[dict]:
        sql = ("SELECT * FROM path_claims WHERE released_at IS NULL "
               "AND (expires_at IS NULL OR expires_at > ?)")
        args: list[Any] = [self._now()]
        if session_id is not None:
            sql += " AND session_id = ?"
            args.append(session_id)
        if repo_path is not None:
            sql += " AND repo_path = ?"
            args.append(normalize_repo_path(repo_path))
        with self._read() as c:
            return [dict(r) for r in c.execute(sql + " ORDER BY id", args)]

    def can_write(self, session_id: int, path: str, *, task_id: int | None = None) -> bool:
        """Enforcement primitive for fs_write/apply_patch (D3): writing needs an
        active claim of this session covering ``path``, on a repo that is still
        enabled. A hot file / lockfile needs an exclusive claim of its own: a
        broad directory claim is ``write`` mode, which two tasks may both hold."""
        hot = paths.is_exclusive(path)
        enabled: dict[str, bool] = {}
        for cl in self.active_claims(session_id=session_id):
            if task_id is not None and cl["task_id"] not in (None, task_id):
                continue
            if hot and cl["mode"] != "exclusive":
                continue
            if not paths.covers(cl["pattern"], path):
                continue
            rp = cl["repo_path"]
            if rp not in enabled:
                enabled[rp] = self.is_repo_marked(rp)
            if enabled[rp]:
                return True
        return False

    # ── messages & events ─────────────────────────────────────────────────
    def post_message(self, *, kind: str, body: str, from_session: int | None = None,
                     to_session: int | None = None, task_id: int | None = None) -> int:
        if kind not in limits.MESSAGE_KINDS:
            raise SessionValidationError("kind", f"unknown message kind {kind!r}")
        if not isinstance(body, str) or not body.strip():
            raise SessionValidationError("body", "required")
        with self._tx() as c:
            cur = c.execute(
                "INSERT INTO session_messages (from_session, to_session, task_id, kind, body, "
                "created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (from_session, to_session, task_id, kind, limits.redact(body), self._now()))
            return int(cur.lastrowid or 0)

    def list_messages(self, to_session: int | None, *, unread_only: bool = False) -> list[dict]:
        sql = "SELECT * FROM session_messages WHERE to_session IS ?"
        if unread_only:
            sql += " AND read_at IS NULL"
        with self._read() as c:
            return [dict(r) for r in c.execute(sql + " ORDER BY id", (to_session,))]

    def list_session_messages(self, session_id: int | None, *, after_id: int = 0,
                              limit: int = 100) -> list[dict]:
        """Messages to/from a session (``None`` → the user's inbox: to nobody)."""
        if session_id is None:
            sql = "SELECT * FROM session_messages WHERE to_session IS NULL AND id > ?"
            args: list[Any] = [after_id]
        else:
            sql = ("SELECT * FROM session_messages WHERE (to_session = ? OR from_session = ?) "
                   "AND id > ?")
            args = [session_id, session_id, after_id]
        with self._read() as c:
            return [dict(r) for r in c.execute(sql + " ORDER BY id LIMIT ?",
                                               [*args, max(1, min(int(limit), 500))])]

    def mark_read(self, message_ids: Iterable[int]) -> int:
        ids = [int(i) for i in message_ids]
        if not ids:
            return 0
        with self._tx() as c:
            return c.execute(
                f"UPDATE session_messages SET read_at = ? WHERE read_at IS NULL "
                f"AND id IN ({','.join('?' * len(ids))})", [self._now(), *ids]).rowcount

    def record_event(self, session_id: int, kind: str, payload: Any = None, *,
                     task_id: int | None = None, tokens_in: int = 0, tokens_out: int = 0,
                     iteration: bool = False) -> dict:
        """Append to the timeline and add usage to the session totals in the same
        transaction. Cost uses the user's model_prices; unknown price → 0 and
        ``price_missing``. Returns {id, cost_cents_est, price_missing,
        budget_ratio, iterations_left}."""
        if not isinstance(kind, str) or not kind.strip():
            raise SessionValidationError("kind", "required")
        tin, tout = max(0, int(tokens_in)), max(0, int(tokens_out))
        body = json.dumps(_scrub(payload), default=str) if payload is not None else None
        now = self._now()
        with self._tx() as c:
            s = c.execute("SELECT * FROM agent_sessions WHERE id = ?", (session_id,)).fetchone()
            if s is None:
                raise SessionValidationError("session_id", "no such session")
            price = c.execute("SELECT in_cents_per_mtok, out_cents_per_mtok FROM model_prices "
                              "WHERE provider = ? AND model = ?", (s["provider"], s["model"])).fetchone()
            # A local model or a flat-rate plan has no price per token to miss.
            from .providers import flat_rate
            missing = price is None and (tin or tout) > 0 and not flat_rate(s["provider"])
            cost = 0.0 if price is None else (tin * price[0] + tout * price[1]) / 1_000_000
            cur = c.execute(
                "INSERT INTO session_events (session_id, task_id, kind, payload, tokens_in, "
                "tokens_out, cost_cents_est, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (session_id, task_id, kind.strip(), body, tin, tout, cost, now))
            c.execute("UPDATE agent_sessions SET tokens_in = tokens_in + ?, "
                      "tokens_out = tokens_out + ?, cost_cents_est = cost_cents_est + ?, "
                      "iterations = iterations + ?, heartbeat_at = ?, updated_at = ? WHERE id = ?",
                      (tin, tout, cost, 1 if iteration else 0, now, now, session_id))
            t = c.execute("SELECT cost_cents_est, budget_cost_cents, iterations, max_iterations "
                          "FROM agent_sessions WHERE id = ?", (session_id,)).fetchone()
        return {"id": int(cur.lastrowid or 0), "cost_cents_est": cost, "price_missing": missing,
                "budget_ratio": (t["cost_cents_est"] / t["budget_cost_cents"]) if t["budget_cost_cents"] > 0 else 0.0,
                "iterations_left": t["max_iterations"] - t["iterations"]}

    def list_events(self, session_id: int, *, after_id: int = 0, limit: int = 200) -> list[dict]:
        with self._read() as c:
            return [dict(r) for r in c.execute(
                "SELECT * FROM session_events WHERE session_id = ? AND id > ? ORDER BY id LIMIT ?",
                (session_id, after_id, max(1, min(int(limit), 1000))))]

    # ── prices (user-entered only) ────────────────────────────────────────
    def set_model_price(self, provider: str, model: str, *, in_cents_per_mtok: float,
                        out_cents_per_mtok: float, currency: str = limits.BUDGET_CURRENCY) -> None:
        if currency != limits.BUDGET_CURRENCY:
            raise SessionValidationError("currency", "prices are in EUR")
        for f, v in (("in_cents_per_mtok", in_cents_per_mtok),
                     ("out_cents_per_mtok", out_cents_per_mtok)):
            if not isinstance(v, (int, float)) or isinstance(v, bool) or v < 0:
                raise SessionValidationError(f, "must be a non-negative number")
        with self._tx() as c:
            c.execute(
                "INSERT INTO model_prices (provider, model, currency, in_cents_per_mtok, "
                "out_cents_per_mtok, updated_at) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(provider, model) DO UPDATE SET currency = excluded.currency, "
                "in_cents_per_mtok = excluded.in_cents_per_mtok, "
                "out_cents_per_mtok = excluded.out_cents_per_mtok, updated_at = excluded.updated_at",
                (provider, model, currency, float(in_cents_per_mtok), float(out_cents_per_mtok),
                 self._now()))

    def list_model_prices(self) -> list[dict]:
        with self._read() as c:
            return [dict(r) for r in c.execute("SELECT * FROM model_prices ORDER BY provider, model")]
