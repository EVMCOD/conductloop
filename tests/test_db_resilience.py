"""The resilience of the local database: a fresh install, an upgrade that runs
twice, and eight threads writing at the same time.

The database of ConductLoop is one file on the machine of the owner, and the
app is not the only one that opens it: the desktop app and a server can run
at the same time, the scheduler writes while a page is read, and a backup
takes the file apart underneath. This file is the safety net of that life:

* a fresh install — ``db.init_db()`` creates the tables the app needs
  (``leads``, ``agent_sessions``, ``schema_migrations`` and the rest);
* an upgrade that runs twice — the same database initialized again is the
  same database: no error, the same ``PRAGMA user_version``, the same
  schema, the same rows;
* the pragmas of every connection — WAL (readers and writers at the same
  time), a busy timeout (a writer waits instead of failing) and the foreign
  keys (a row that points at nothing is refused);
* the pressure — eight threads write and read the same database at the same
  time (leads, sessions, lessons) and not one of them is answered with
  "database is locked";
* a database held by another program — the connection is still handed out:
  the app may not die of a lock it did not take.

Nothing here talks to the network and nothing leaves the machine.

    pytest tests/test_db_resilience.py -v
"""
from __future__ import annotations

import os
import sqlite3
import threading
import time
from pathlib import Path

import pytest

from ops_dashboard import briefing, db, db_leads, migrations
from ops_dashboard.sessions.store import SessionStore

# The tables every install needs. The ones the app asks for by name are the
# point: a table that is missing is a 500 of the server.
CORE_TABLES = (
    "documents", "tasks", "runs", "team_members", "lessons",
    "leads", "agent_sessions", "schema_migrations",
)

# The prospect of the tests: nobody real, nothing that leaves the machine.
LEAD_NAME = "Alex Marlow"
LEAD_COMPANY = "Northwind"

# The repository of the tests: a path that exists in no machine.
REPO_PATH = "/tmp/northwind"

# The pressure: eight threads, ten rounds each.
THREADS = 8
ROUNDS = 10


# ── the database of the tests ──────────────────────────────────────────────

@pytest.fixture()
def database(tmp_path, monkeypatch):
    """A database of its own, in a data directory of its own.

    The path of the database is a constant read when the module is imported,
    so it is set here: this file always writes to a throwaway database,
    whatever ran before it in the session.
    """
    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "resilience.db")
    return db.DB_PATH


@pytest.fixture()
def fresh(database):
    """A database that has just been installed."""
    db.init_db()
    return database


def _schema() -> list[tuple]:
    """The shape of the database: every object and the SQL that made it."""
    with db.get_connection() as conn:
        return conn.execute(
            "SELECT type, name, COALESCE(sql, '') FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name").fetchall()


def _user_version() -> int:
    with db.get_connection() as conn:
        return int(conn.execute("PRAGMA user_version").fetchone()[0])


def _audit_rows() -> list[tuple]:
    with db.get_connection() as conn:
        return conn.execute(
            "SELECT version, description FROM schema_migrations ORDER BY version").fetchall()


# ── a fresh install ─────────────────────────────────────────────────────────

def test_a_fresh_database_has_the_tables_the_app_needs(fresh):
    """The tables of the app are the ones of the schema, not of a hope."""
    with db.get_connection() as conn:
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
    missing = [t for t in CORE_TABLES if t not in tables]
    assert not missing, f"the install did not create: {missing}"


def test_a_fresh_database_is_at_the_newest_version(fresh):
    """The version of the database is the version of the migrations."""
    newest = max(v for v, _, _ in migrations.MIGRATIONS)
    assert _user_version() == newest


def test_a_fresh_database_is_empty(fresh):
    """A new install has no rows: nothing is invented out of nowhere."""
    with db.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM agent_sessions").fetchone()[0] == 0


# ── the same database, initialized again ────────────────────────────────────

def test_the_database_can_be_initialized_twice(fresh):
    """The app initializes the database at every start: twice is not a
    problem, and the version does not move."""
    version = _user_version()
    db.init_db()
    assert _user_version() == version


def test_the_second_initialization_changes_nothing(fresh):
    """Not one table, index or trigger is created a second time."""
    before = _schema()
    db.init_db()
    assert _schema() == before


def test_the_second_initialization_does_not_duplicate_the_history(fresh):
    """The audit table of the migrations has one row per migration."""
    before = _audit_rows()
    db.init_db()
    assert _audit_rows() == before


def test_the_database_survives_its_own_history_being_lost(fresh):
    """The audit table is the memory of the migrations.

    When it is empty (a database restored from an old backup, a table emptied
    by hand) the migrations run again — they have to, and they have to run
    without an error: every one of them is written to be repeatable.
    """
    with db.get_connection() as conn:
        conn.execute("DELETE FROM schema_migrations")
        conn.commit()
    version = _user_version()
    db.init_db()
    assert _user_version() == version
    with db.get_connection() as conn:
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "leads" in tables and "agent_sessions" in tables


# ── an old database, upgraded ──────────────────────────────────────────────

# The shape of the tables of an install that is a few versions old: the
# columns that came later are not there yet.
OLD_TABLES = (
    """CREATE TABLE documents (
        id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL, path TEXT NOT NULL,
        title TEXT, content TEXT NOT NULL, metadata TEXT, mtime INTEGER, size INTEGER,
        indexed_at INTEGER NOT NULL, UNIQUE(source, path))""",
    """CREATE TABLE session_repos (
        repo_path TEXT PRIMARY KEY, project_key TEXT, enabled INTEGER NOT NULL DEFAULT 1,
        created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL)""",
    """CREATE TABLE agent_sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL CHECK (length(trim(name)) > 0),
        role TEXT NOT NULL CHECK (length(trim(role)) > 0),
        scope_globs TEXT NOT NULL DEFAULT '[]',
        provider TEXT NOT NULL CHECK (length(provider) > 0),
        model TEXT NOT NULL CHECK (length(model) > 0),
        key_ref TEXT, project_key TEXT,
        repo_path TEXT NOT NULL REFERENCES session_repos(repo_path),
        base_ref TEXT NOT NULL CHECK (length(base_ref) > 0),
        worktree_path TEXT, branch TEXT,
        status TEXT NOT NULL DEFAULT 'created',
        budget_currency TEXT NOT NULL DEFAULT 'EUR',
        budget_cost_cents INTEGER NOT NULL CHECK (budget_cost_cents > 0),
        budget_tokens INTEGER, max_iterations INTEGER NOT NULL DEFAULT 60,
        iterations INTEGER NOT NULL DEFAULT 0, tokens_in INTEGER NOT NULL DEFAULT 0,
        tokens_out INTEGER NOT NULL DEFAULT 0, cost_cents_est REAL NOT NULL DEFAULT 0,
        agent_member_id INTEGER, heartbeat_at INTEGER, last_error TEXT,
        created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, closed_at INTEGER)""",
    """CREATE TABLE feedback (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        target_kind TEXT NOT NULL CHECK (target_kind IN ('brain_message')),
        target_id INTEGER NOT NULL, rating INTEGER NOT NULL CHECK (rating IN (-1, 1)),
        reason_code TEXT, comment TEXT, provider TEXT, model TEXT,
        created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
        UNIQUE (target_kind, target_id))""",
    """CREATE TABLE runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER, status TEXT NOT NULL,
        started_at INTEGER, finished_at INTEGER, output_summary TEXT, output_text TEXT,
        error TEXT)""",
    """CREATE TABLE chat_threads (
        id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, created_at INTEGER NOT NULL)""",
    """CREATE TABLE schema_migrations (
        version INTEGER PRIMARY KEY, description TEXT NOT NULL, applied_at INTEGER NOT NULL)""",
)


def _write_an_old_database(path: Path) -> None:
    """A database of an install that is a few versions old, with rows in it."""
    conn = sqlite3.connect(path)
    try:
        for stmt in OLD_TABLES:
            conn.execute(stmt)
        conn.execute(
            "INSERT INTO session_repos (repo_path, enabled, created_at, updated_at) "
            "VALUES (?, 1, 1, 1)", (REPO_PATH,))
        conn.execute(
            "INSERT INTO agent_sessions (name, role, provider, model, repo_path, base_ref, "
            "budget_cost_cents, created_at, updated_at) VALUES "
            "('developer', 'developer', 'mock', 'mock', ?, 'main', 100, 1, 1)", (REPO_PATH,))
        conn.execute(
            "INSERT INTO feedback (target_kind, target_id, rating, created_at, updated_at) "
            "VALUES ('brain_message', 1, 1, 1, 1)")
        conn.execute("INSERT INTO runs (task_id, status, started_at) VALUES (1, 'running', 1)")
        for version in range(2, 16):
            conn.execute(
                "INSERT INTO schema_migrations (version, description, applied_at) "
                "VALUES (?, 'an old version', 1)", (version,))
        conn.execute("PRAGMA user_version = 15")
        conn.commit()
    finally:
        conn.close()


def test_an_old_database_is_upgraded_without_losing_a_row(database):
    """The upgrade of an old install: the rows stay, the new columns come."""
    _write_an_old_database(database)
    db.init_db()
    with db.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM agent_sessions").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM feedback").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 1
        columns = {r[1] for r in conn.execute("PRAGMA table_info(agent_sessions)")}
        assert "browser_mode" in columns
        sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE name = 'agent_sessions'").fetchone()[0]
    # the budget of a session may be zero (a token plan)
    assert "budget_cost_cents >= 0" in sql


def test_the_upgrade_of_an_old_database_can_be_run_again(database):
    """Upgraded once, upgraded again: the second time changes nothing."""
    _write_an_old_database(database)
    db.init_db()
    before = _schema()
    version = _user_version()
    db.init_db()
    assert _user_version() == version
    assert _schema() == before


# ── the pragmas of every connection ─────────────────────────────────────────

def test_every_connection_is_in_the_wal_mode(fresh):
    """WAL: the readers and the writers of the app run at the same time."""
    with db.get_connection() as conn:
        mode = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
    assert mode == "wal"


def test_every_connection_waits_for_a_competing_writer(fresh):
    """A writer waits for the one in front of it instead of failing."""
    with db.get_connection() as conn:
        assert int(conn.execute("PRAGMA busy_timeout").fetchone()[0]) >= 5000


def test_every_connection_enforces_the_foreign_keys(fresh):
    """The keys of the schema are the ones of the connection.

    SQLite forgets them on every new connection unless they are asked for
    again: the rows then point at nothing, and nobody notices.
    """
    with db.get_connection() as conn:
        assert int(conn.execute("PRAGMA foreign_keys").fetchone()[0]) == 1
    now = int(time.time())
    with pytest.raises(sqlite3.IntegrityError):
        with db.db() as conn:
            conn.execute(
                "INSERT INTO agent_sessions (name, role, provider, model, repo_path, "
                "base_ref, budget_cost_cents, created_at, updated_at) "
                "VALUES ('developer', 'developer', 'mock', 'mock', ?, 'main', 0, ?, ?)",
                (REPO_PATH, now, now))


# ── the pressure ────────────────────────────────────────────────────────────

def _run_in_threads(worker, count: int = THREADS) -> list[str]:
    """Run ``worker(index)`` in ``count`` threads; return what went wrong."""
    failures: list[str] = []
    lock = threading.Lock()

    def guarded(index: int) -> None:
        try:
            worker(index)
        except Exception as exc:  # noqa: BLE001 — the failure is the finding
            with lock:
                failures.append(f"thread {index}: {type(exc).__name__}: {exc}")

    threads = [threading.Thread(target=guarded, args=(i,)) for i in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
    return failures


def test_eight_threads_write_and_read_the_same_database(fresh):
    """The server answers requests at the same time.

    Eight threads capture leads, read them, count them and ask for the
    briefing of the day, over and over: not one of them may be answered with
    "database is locked".
    """
    def worker(index: int) -> None:
        for round_no in range(ROUNDS):
            lead_id = db_leads.create_lead(
                f"{LEAD_NAME} {index}-{round_no}",
                company=LEAD_COMPANY,
                email=f"lead{index}-{round_no}@northwind.example",
            )
            db_leads.list_leads(limit=50)
            db_leads.list_leads(status="new", q=LEAD_COMPANY)
            db_leads.lead_counts()
            briefing.build_daily_briefing()
            db_leads.update_lead(lead_id, status="draft_ready")

    failures = _run_in_threads(worker)
    assert not failures, "\n".join(failures)
    assert db_leads.lead_counts()["total"] == THREADS * ROUNDS


def test_the_briefing_of_a_database_written_by_many_threads_tells_the_truth(fresh):
    """The briefing never fails: it answers zeros.

    That is the right answer for a database that cannot be read, and the
    wrong one for a database that can — so the numbers are checked, not only
    the absence of an error.
    """
    def worker(index: int) -> None:
        for round_no in range(ROUNDS):
            db_leads.create_lead(
                f"{LEAD_NAME} {index}-{round_no}", company=LEAD_COMPANY)

    failures = _run_in_threads(worker)
    assert not failures, "\n".join(failures)
    data = briefing.build_daily_briefing()
    assert data["leads"]["total"] == THREADS * ROUNDS


def test_the_sessions_and_the_lessons_survive_the_same_pressure(fresh):
    """The sessions and the learning write in the same database as the
    leads, and they take a lock of their own (a session that starts is one
    transaction that must not be taken twice)."""
    store = SessionStore()
    store.mark_repo(REPO_PATH)
    now = int(time.time())

    def worker(index: int) -> None:
        for round_no in range(ROUNDS):
            session_id = store.create_session(
                name=f"developer-{index}-{round_no}", role="developer",
                provider="mock", model="mock", repo_path=REPO_PATH, base_ref="main",
                budget_cost_cents=0, max_active=THREADS)
            store.heartbeat(session_id)
            store.set_session_status(session_id, "closed")
            store.list_sessions()
            with db.db() as conn:
                conn.execute(
                    "INSERT INTO lessons (text, scope, status, source_kind, created_at, "
                    "updated_at) VALUES (?, 'global', 'proposed', 'manual', ?, ?)",
                    (f"a lesson of thread {index}", now, now))
            with db.db() as conn:
                conn.execute(
                    "INSERT INTO learning_observations (kind, signature, repo_hash, "
                    "occurrences, first_seen, last_seen, created_at) "
                    "VALUES ('failed', ?, '', 1, ?, ?, ?)",
                    (f"signature-{index}-{round_no}", now, now, now))

    failures = _run_in_threads(worker)
    assert not failures, "\n".join(failures)
    with db.get_connection() as conn:
        sessions = conn.execute("SELECT COUNT(*) FROM agent_sessions").fetchone()[0]
        lessons = conn.execute("SELECT COUNT(*) FROM lessons").fetchone()[0]
        seen = conn.execute("SELECT COUNT(*) FROM learning_observations").fetchone()[0]
    assert sessions == THREADS * ROUNDS
    assert lessons == THREADS * ROUNDS
    assert seen == THREADS * ROUNDS


def test_the_database_is_free_after_the_pressure(fresh):
    """The threads leave the database free: no connection of theirs is still
    holding a lock of it."""
    def worker(index: int) -> None:
        for round_no in range(ROUNDS):
            db_leads.create_lead(
                f"{LEAD_NAME} {index}-{round_no}", company=LEAD_COMPANY)

    failures = _run_in_threads(worker)
    assert not failures, "\n".join(failures)
    started = time.time()
    with db.db() as conn:
        conn.execute("INSERT INTO leads (name, status, created_at, updated_at) "
                     "VALUES ('a lead after the pressure', 'new', 1, 1)")
    # a database that is still locked would make this write wait the whole
    # busy timeout (five seconds) before it answers
    assert time.time() - started < 3.0, "the database was still locked"


@pytest.mark.skipif(not Path("/dev/fd").is_dir(),
                    reason="no /dev/fd to count the files the app has open")
def test_the_pressure_does_not_leak_open_files(fresh):
    """Every connection of the app is closed when it is done with it.

    The packaged app has a limit of 256 open files, and a connection that
    is never closed is a server that says "too many open files" after a
    while — under the pressure of the requests, the leak adds up.
    """
    def open_files() -> int:
        return len(os.listdir("/dev/fd"))

    before = open_files()
    for _ in range(50):
        with db.get_connection() as conn:
            conn.execute("SELECT 1").fetchone()
    assert open_files() <= before + 5, "the connections of the app are not closed"


# ── a database held by another program ─────────────────────────────────────

def test_a_database_held_by_another_program_does_not_kill_the_connection(
        tmp_path, monkeypatch):
    """Another instance of the app holds the database.

    The switch to WAL and the change of the sync level ask for the lock of
    the database, and they were answered with "database is locked" — the
    connection was never handed out, and the app died of a lock it did not
    take. The database is perfectly usable in the mode it is in: the refusal
    is a warning, and the connection goes on.
    """
    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "held.db")
    holder = sqlite3.connect(db.DB_PATH, timeout=30)
    try:
        holder.execute("CREATE TABLE t (x INTEGER)")
        holder.commit()
        holder.execute("BEGIN EXCLUSIVE")
        holder.execute("INSERT INTO t VALUES (1)")
        conn = db.get_connection()          # must not raise
        try:
            assert int(conn.execute("PRAGMA busy_timeout").fetchone()[0]) >= 5000
            assert int(conn.execute("PRAGMA foreign_keys").fetchone()[0]) == 1
        finally:
            conn.close()
    finally:
        holder.execute("ROLLBACK")
        holder.close()


def test_the_app_still_starts_while_another_program_writes(
        tmp_path, monkeypatch):
    """The start of the app must not die of the lock of another program.

    Another instance of the app holds the database for a moment (it is
    writing its own rows): the upgrade waits for the lock like any other
    writer does, and it goes on.
    """
    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "held.db")
    conn = sqlite3.connect(db.DB_PATH, timeout=30)
    conn.execute("CREATE TABLE t (x INTEGER)")
    conn.commit()
    conn.close()

    def hold_the_database() -> None:
        """The lock of the other program, for a moment."""
        other = sqlite3.connect(db.DB_PATH, timeout=30)
        try:
            other.execute("BEGIN EXCLUSIVE")
            other.execute("INSERT INTO t VALUES (1)")
            time.sleep(0.3)
            other.execute("ROLLBACK")
        finally:
            other.close()

    thread = threading.Thread(target=hold_the_database)
    thread.start()
    try:
        db.init_db(backup_before_upgrade=False)
    finally:
        thread.join(timeout=30)
    with db.get_connection() as conn:
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "leads" in tables and "schema_migrations" in tables
