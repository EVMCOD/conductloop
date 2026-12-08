"""Migration 8 (multi-agent sessions) — fresh DB and upgrade of an existing v7
DB built from the demo fixtures (synthetic data only, no real user data)."""
from __future__ import annotations

import sqlite3

import pytest

NEW_TABLES = {"session_repos", "agent_sessions", "session_tasks", "path_claims",
              "session_messages", "session_events", "model_prices"}


def _objects(conn):
    return {(r[0], r[1]): r[2] for r in conn.execute(
        "SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")}


def _counts(conn, tables):
    out = {}
    for t in tables:
        try:
            out[t] = conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
        except sqlite3.OperationalError:
            # A pre-existing FTS table in main's schema can't be scanned
            # (unrelated to this PR); its SQL is still compared byte-for-byte.
            out[t] = None
    return out


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    path = tmp_path / "fresh.db"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(path))
    from ops_dashboard import db
    monkeypatch.setattr(db, "DB_PATH", path)
    db.init_db()
    return path


def test_fresh_db_gets_v8_and_all_tables(fresh_db):
    conn = sqlite3.connect(fresh_db)
    # >= 8: later migrations (e.g. learning = 9, #34) may land in either order.
    assert conn.execute("PRAGMA user_version").fetchone()[0] >= 8
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert NEW_TABLES <= names
    assert conn.execute("SELECT COUNT(*) FROM model_prices").fetchone()[0] == 0  # no seed prices
    assert conn.execute("SELECT description FROM schema_migrations WHERE version = 8").fetchone()


def test_upgrade_existing_v7_db_is_additive(tmp_path, monkeypatch):
    from ops_dashboard import db, migrations
    from ops_dashboard.indexers import demo as demo_mod
    from ops_dashboard.indexers import live_urls

    # 1. Build a v7 DB the way an existing install has it, with demo fixtures.
    v7 = tmp_path / "v7.db"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(v7))
    monkeypatch.setenv("CONDUCTLOOP_DEMO", "1")
    monkeypatch.setattr(db, "DB_PATH", v7)
    full = list(migrations.MIGRATIONS)
    monkeypatch.setattr(migrations, "MIGRATIONS", [m for m in full if m[0] < 8])
    db.init_db()
    live_urls.ensure_schema()
    demo_mod.run()
    copy = tmp_path / "v7-copy.db"
    src, dst = sqlite3.connect(v7), sqlite3.connect(copy)
    src.backup(dst)  # WAL-safe copy (a plain file copy would miss the -wal pages)
    src.close()
    dst.close()

    before = sqlite3.connect(copy)
    assert before.execute("PRAGMA user_version").fetchone()[0] == 7
    objs_before = _objects(before)
    tables = [n for (t, n) in objs_before if t == "table"]
    counts_before = _counts(before, tables)
    assert sum(v or 0 for v in counts_before.values()) > 0  # the fixture really has data
    before.close()

    # 2. Upgrade the copy with the real migration list up to 8. Later
    # migrations (e.g. learning = 9, #34) add their own tables and have their
    # own tests; keeping them out makes the "only these new tables" check exact.
    monkeypatch.setattr(migrations, "MIGRATIONS", [m for m in full if m[0] <= 8])
    conn = sqlite3.connect(copy)
    conn.execute("PRAGMA foreign_keys = ON")
    applied = migrations.run_migrations(conn)
    conn.commit()
    # Robust to merge order with other migrations >= 9 (e.g. learning, #34).
    assert 8 in [v for v, _ in applied]
    assert conn.execute("PRAGMA user_version").fetchone()[0] >= 8

    # 3. Additive only: every pre-existing object is byte-identical, data intact.
    objs_after = _objects(conn)
    for key, sql in objs_before.items():
        assert objs_after.get(key) == sql, key
    new = {n for (t, n) in objs_after if t == "table"} - set(tables)
    assert new == NEW_TABLES
    assert _counts(conn, tables) == {**counts_before, "schema_migrations": counts_before["schema_migrations"] + 1}
    assert all(conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == 0 for t in NEW_TABLES)
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"

    # 4. Idempotent: a second run is a no-op.
    assert migrations.run_migrations(conn) == []


def test_schema_checks_are_a_last_line_of_defence(fresh_db):
    conn = sqlite3.connect(fresh_db)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("INSERT INTO session_repos (repo_path, created_at, updated_at) VALUES ('/r', 0, 0)")
    base = ("INSERT INTO agent_sessions (name, role, provider, model, repo_path, base_ref, "
            "budget_cost_cents, max_iterations, key_ref, budget_currency, created_at, updated_at) "
            "VALUES ('n','r','openai','m','/r','main', ?, ?, ?, ?, 0, 0)")
    conn.execute(base, (100, 60, "byok.openai.default", "EUR"))  # valid
    conn.execute(base, (0, 60, None, "EUR"))  # valid: 0 = unlimited / token plan
    conn.execute(base, (100, 500, None, "EUR"))  # no schema cap: the limit lives in code
    bad = [
        (None, 60, None, "EUR"),                       # budget non-null
        (-1, 60, None, "EUR"),                         # budget >= 0
        (100, 0, None, "EUR"),                         # at least 1 iteration
        (100, 60, None, "USD"),                        # EUR only
        (100, 60, "sk-ant" + "-api03-abcdefghijklmnopqrstuvwxyz", "EUR"),  # a key value
        (100, 60, "byok.openai.default; DROP", "EUR"),
    ]
    for row in bad:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(base, row)
    with pytest.raises(sqlite3.IntegrityError):  # unmarked repo (FK)
        conn.execute(base.replace("'/r'", "'/other'"), (100, 60, None, "EUR"))
    with pytest.raises(sqlite3.IntegrityError):  # in-flight task without owner
        conn.execute("INSERT INTO session_tasks (title, prompt, status, created_at, updated_at) "
                     "VALUES ('t', 'p', 'claimed', 0, 0)")
    with pytest.raises(sqlite3.IntegrityError):  # unknown claim mode
        conn.execute("INSERT INTO path_claims (session_id, repo_path, pattern, mode, created_at) "
                     "VALUES (1, '/r', 'a', 'shared', 0)")
    with pytest.raises(sqlite3.IntegrityError):  # negative / non-EUR price
        conn.execute("INSERT INTO model_prices (provider, model, in_cents_per_mtok, "
                     "out_cents_per_mtok, updated_at) VALUES ('p', 'm', -1, 0, 0)")


# ── migration 44: the token plan (a session with no budget at all) ────────────
_INSERT_SESSION = (
    "INSERT INTO agent_sessions (name, role, provider, model, repo_path, base_ref, "
    "budget_cost_cents, max_iterations, key_ref, budget_currency, created_at, updated_at) "
    "VALUES (?, 'r', 'openai', 'm', '/r', 'main', ?, 60, NULL, 'EUR', 0, 0)")


def test_migration_44_relaxes_the_budget_check_and_keeps_the_rows(tmp_path, monkeypatch):
    """An install from before the token plan: ``agent_sessions`` carried
    ``CHECK (budget_cost_cents > 0)`` and a session had to have a budget.

    Migration 44 rebuilds the table so a session can have no budget at all
    (0 = token plan). The rows of the old install survive the rebuild and 0
    is accepted from then on.
    """
    from ops_dashboard import db, migrations

    path = tmp_path / "v43.db"
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(path))
    monkeypatch.setattr(db, "DB_PATH", path)
    db.init_db()                      # the whole schema, as an install has it

    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    # Put agent_sessions back the way it was before the token plan.
    sql = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' "
                       "AND name = 'agent_sessions'").fetchone()[0]
    old_sql = sql.replace("budget_cost_cents >= 0", "budget_cost_cents > 0")
    assert old_sql != sql, "agent_sessions no longer carries the budget check"
    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("DROP TABLE agent_sessions")
    conn.execute(old_sql)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_asessions_status ON agent_sessions(status)")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.commit()

    # A session of the old install: it had a budget.
    conn.execute("INSERT INTO session_repos (repo_path, created_at, updated_at) VALUES ('/r', 0, 0)")
    conn.execute(_INSERT_SESSION, ("old", 100))
    conn.commit()
    with pytest.raises(sqlite3.IntegrityError):   # the old table: a budget is mandatory
        conn.execute(_INSERT_SESSION, ("no-budget", 0))
    conn.rollback()

    # The upgrade: the runner applies migration 44 to a DB that is at version 43.
    conn.execute("PRAGMA user_version = 43")
    applied = migrations.run_migrations(conn)
    conn.commit()
    assert 44 in [v for v, _ in applied]

    # The rows of the old install are still there...
    rows = [tuple(r) for r in conn.execute(
        "SELECT name, budget_cost_cents FROM agent_sessions ORDER BY id")]
    assert rows == [("old", 100)]
    # ...and a session with no budget at all is accepted now.
    conn.execute(_INSERT_SESSION, ("token-plan", 0))
    conn.commit()
    assert conn.execute("SELECT budget_cost_cents FROM agent_sessions "
                         "WHERE name = 'token-plan'").fetchone()[0] == 0
    with pytest.raises(sqlite3.IntegrityError):   # a negative budget is still refused
        conn.execute(_INSERT_SESSION, ("negative", -1))
    conn.rollback()

    # The table is the same one, with its index and its references.
    assert conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'idx_asessions_status'").fetchone()
    assert not conn.execute("SELECT 1 FROM sqlite_master "
                            "WHERE name = 'agent_sessions__v44'").fetchone()
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"

    # Running it again changes nothing (idempotent, gap-fill safe).
    migrations._mig_44_session_budget_zero(conn)
    conn.commit()
    assert [tuple(r) for r in conn.execute(
        "SELECT name, budget_cost_cents FROM agent_sessions ORDER BY id")] == \
        [("old", 100), ("token-plan", 0)]
    conn.close()
