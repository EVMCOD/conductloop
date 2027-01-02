"""Versioned DB migrations.

Uses SQLite's built-in ``PRAGMA user_version`` as the fast applied-version gate,
plus a ``schema_migrations`` audit table for a human-readable history. Each
migration is ``(version, description, fn(conn))`` and runs exactly once, in
order, when the DB's user_version is below it.

New schema changes go HERE — not as `try: ALTER TABLE ... except: pass` blocks
in init_db (those swallow real errors and re-run every startup). Add a function,
append it to MIGRATIONS with the next integer version, done.

    def _mig_3_add_widget(conn):
        conn.execute("ALTER TABLE things ADD COLUMN widget TEXT")
    MIGRATIONS.append((3, "add things.widget", _mig_3_add_widget))
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import time
from collections.abc import Callable
from typing import Any

log = logging.getLogger("conductloop.migrations")

# Everything created by SCHEMA + the legacy ALTER block in init_db() is treated
# as baseline. Real migrations start at version 2.
BASELINE = 1


def _mig_2_schema_migrations_audit(conn: sqlite3.Connection) -> None:
    """Create the audit table that records every applied migration."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "  version INTEGER PRIMARY KEY,"
        "  description TEXT NOT NULL,"
        "  applied_at INTEGER NOT NULL)"
    )


def _mig_3_captures(conn: sqlite3.Connection) -> None:
    """Quick-capture inbox: anything dumped in from anywhere, processed later."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS captures ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  content TEXT NOT NULL,"
        "  kind TEXT NOT NULL DEFAULT 'note',"      # note | url | idea | task
        "  source TEXT,"
        "  url TEXT,"
        "  processed INTEGER NOT NULL DEFAULT 0,"
        "  created_at INTEGER NOT NULL,"
        "  processed_at INTEGER)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_captures_open ON captures(processed, created_at)")


def _mig_4_calendar(conn: sqlite3.Connection) -> None:
    """Calendar events imported from ICS feeds, for the briefing's agenda."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS calendar_events ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  uid TEXT UNIQUE,"
        "  title TEXT NOT NULL,"
        "  starts_at INTEGER NOT NULL,"
        "  all_day INTEGER NOT NULL DEFAULT 0,"
        "  source TEXT,"
        "  created_at INTEGER NOT NULL)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_calendar_starts ON calendar_events(starts_at)")


def _mig_5_memory_embeddings(conn: sqlite3.Connection) -> None:
    """Cached embeddings for brain_memory keys, so semantic recall embeds only
    the query at read time instead of re-embedding every memory each call."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS memory_embeddings ("
        "  key TEXT PRIMARY KEY,"
        "  vector TEXT NOT NULL,"
        "  model TEXT NOT NULL,"
        "  indexed_at INTEGER NOT NULL)"
    )


# (version:int, description:str, fn(conn)) — keep sorted, versions contiguous.
def _mig_6_ga_sites_source_type(conn: sqlite3.Connection) -> None:
    """ga_sites.source_type: the GA indexer selects its source class from this
    column, but the schema never had it — every site silently polled as mock.
    Backfill: rows carrying a service account JSON are real GA4 properties.

    Skips cleanly when the table doesn't exist yet (fresh DB: the baseline
    SCHEMA now creates the column) or when the column is already present."""
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ga_sites'"
    ).fetchone()
    if not row:
        return
    cols = [r[1] for r in conn.execute("PRAGMA table_info(ga_sites)")]
    if "source_type" in cols:
        return
    conn.execute("ALTER TABLE ga_sites ADD COLUMN source_type TEXT")
    conn.execute(
        "UPDATE ga_sites SET source_type = CASE "
        "WHEN service_account_json IS NOT NULL AND service_account_json != '' "
        "THEN 'ga4' ELSE 'mock' END"
    )


def _mig_7_gsc_tables(conn: sqlite3.Connection) -> None:
    """Google Search Console: site registry + daily search metrics.
    Mirrors the ga_sites / ga_metrics_daily pattern."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS gsc_sites ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  site_url TEXT UNIQUE NOT NULL,"            # 'sc-domain:example.com' | 'https://example.com/'
        "  display_name TEXT NOT NULL,"
        "  project_key TEXT NOT NULL,"
        "  credentials_json TEXT,"                    # OAuth authorized_user blob (or SA key)
        "  enabled INTEGER NOT NULL DEFAULT 1,"
        "  last_poll_at INTEGER,"
        "  last_poll_status TEXT,"
        "  last_poll_error TEXT,"
        "  created_at INTEGER NOT NULL,"
        "  updated_at INTEGER NOT NULL)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_gsc_sites_project ON gsc_sites(project_key)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS gsc_metrics_daily ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  site_id INTEGER NOT NULL,"
        "  site_url TEXT NOT NULL,"
        "  project_key TEXT NOT NULL,"
        "  date TEXT NOT NULL,"                       # YYYY-MM-DD
        "  clicks INTEGER NOT NULL DEFAULT 0,"
        "  impressions INTEGER NOT NULL DEFAULT 0,"
        "  ctr REAL,"                                 # 0..1
        "  position REAL,"                            # average position
        "  raw_payload TEXT,"
        "  created_at INTEGER NOT NULL,"
        "  updated_at INTEGER NOT NULL,"
        "  UNIQUE(site_id, date))"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_gsc_daily_site ON gsc_metrics_daily(site_id, date)")


# Multi-agent sessions (design doc §4, decisions D3/D4/D5/D7/D8). Additive only:
# seven new tables, no change to any existing table. Values are enforced twice —
# here with CHECKs (last line of defence) and in ops_dashboard/sessions/.
_SESSION_STATUSES = ("'created','provisioning','idle','running','waiting_human',"
                     "'paused','stalled','closing','closed','failed'")
_TASK_STATUSES = ("'queued','claimed','running','needs_review','done','blocked',"
                  "'failed','cancelled'")


def _mig_8_agent_sessions(conn: sqlite3.Connection) -> None:
    # D7: sessions may only run on repos the user explicitly marked.
    conn.execute(
        "CREATE TABLE IF NOT EXISTS session_repos ("
        "  repo_path TEXT PRIMARY KEY,"
        "  project_key TEXT,"
        "  enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),"
        "  created_at INTEGER NOT NULL,"
        "  updated_at INTEGER NOT NULL)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS agent_sessions ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  name TEXT NOT NULL CHECK (length(trim(name)) > 0),"
        "  role TEXT NOT NULL CHECK (length(trim(role)) > 0),"
        "  scope_globs TEXT NOT NULL DEFAULT '[]',"         # JSON list of globs
        "  provider TEXT NOT NULL CHECK (length(provider) > 0),"
        "  model TEXT NOT NULL CHECK (length(model) > 0),"
        # D5: a secrets_store item NAME (e.g. 'byok.anthropic.default'), never a key value.
        "  key_ref TEXT CHECK (key_ref IS NULL OR (length(key_ref) BETWEEN 6 AND 96"
        "    AND key_ref GLOB 'byok.*' AND key_ref NOT GLOB '*[^A-Za-z0-9._-]*')),"
        "  project_key TEXT,"
        "  repo_path TEXT NOT NULL REFERENCES session_repos(repo_path),"
        "  base_ref TEXT NOT NULL CHECK (length(base_ref) > 0),"
        "  worktree_path TEXT,"
        "  branch TEXT,"
        f"  status TEXT NOT NULL DEFAULT 'created' CHECK (status IN ({_SESSION_STATUSES})),"
        # D4: mandatory budget in EUR. Iterations default to 60; the upper limit is
        # enforced in code (sessions.limits) so raising it needs no migration.
        "  budget_currency TEXT NOT NULL DEFAULT 'EUR' CHECK (budget_currency = 'EUR'),"
        "  budget_cost_cents INTEGER NOT NULL CHECK (budget_cost_cents >= 0),"
        "  budget_tokens INTEGER CHECK (budget_tokens IS NULL OR budget_tokens > 0),"
        "  max_iterations INTEGER NOT NULL DEFAULT 60 CHECK (max_iterations >= 1),"
        "  iterations INTEGER NOT NULL DEFAULT 0,"
        "  tokens_in INTEGER NOT NULL DEFAULT 0,"
        "  tokens_out INTEGER NOT NULL DEFAULT 0,"
        "  cost_cents_est REAL NOT NULL DEFAULT 0,"
        "  agent_member_id INTEGER,"                         # weak ref to team_members
        "  heartbeat_at INTEGER,"
        "  last_error TEXT,"
        "  created_at INTEGER NOT NULL,"
        "  updated_at INTEGER NOT NULL,"
        "  closed_at INTEGER)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_asessions_status ON agent_sessions(status)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS session_tasks ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  title TEXT NOT NULL CHECK (length(trim(title)) > 0),"
        "  prompt TEXT NOT NULL,"
        "  role_hint TEXT,"
        "  paths_hint TEXT NOT NULL DEFAULT '[]',"          # JSON globs the task expects to touch
        # D8 (v1): the USER assigns a task to a session; only that session may claim it.
        "  assigned_session_id INTEGER REFERENCES agent_sessions(id),"
        "  owner_session_id INTEGER REFERENCES agent_sessions(id),"
        f"  status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ({_TASK_STATUSES})),"
        "  priority INTEGER NOT NULL DEFAULT 0,"
        "  depends_on TEXT NOT NULL DEFAULT '[]',"           # JSON list of session_tasks ids
        "  legacy_task_id INTEGER,"                          # weak refs to tasks / runs
        "  run_id INTEGER,"
        "  result_summary TEXT,"
        "  commits TEXT NOT NULL DEFAULT '[]',"
        "  attempts INTEGER NOT NULL DEFAULT 0,"
        "  created_by TEXT,"
        "  claimed_at INTEGER,"
        "  created_at INTEGER NOT NULL,"
        "  updated_at INTEGER NOT NULL,"
        # One owner per task: in-flight states need an owner, a queued task has none.
        "  CHECK (status NOT IN ('claimed','running','needs_review') OR owner_session_id IS NOT NULL),"
        "  CHECK (status <> 'queued' OR owner_session_id IS NULL))"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_stasks_queue "
                 "ON session_tasks(status, assigned_session_id, priority DESC, id)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS path_claims ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  session_id INTEGER NOT NULL REFERENCES agent_sessions(id),"
        "  task_id INTEGER REFERENCES session_tasks(id),"
        "  repo_path TEXT NOT NULL,"
        "  pattern TEXT NOT NULL CHECK (length(pattern) > 0),"   # glob relative to the repo
        # D3: claims are required to write; hot files (server.py, index.html,
        # db.py, lockfiles) are always 'exclusive'.
        "  mode TEXT NOT NULL DEFAULT 'write' CHECK (mode IN ('write', 'exclusive')),"
        "  created_at INTEGER NOT NULL,"
        "  expires_at INTEGER,"
        "  released_at INTEGER)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_claims_active ON path_claims(repo_path, released_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_claims_session ON path_claims(session_id, released_at)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS session_messages ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  from_session INTEGER REFERENCES agent_sessions(id),"   # NULL = human / system
        "  to_session INTEGER REFERENCES agent_sessions(id),"     # NULL = human / broadcast
        "  task_id INTEGER REFERENCES session_tasks(id),"
        "  kind TEXT NOT NULL CHECK (kind IN ('info','request','handoff','conflict','system','steer')),"
        "  body TEXT NOT NULL,"
        "  created_at INTEGER NOT NULL,"
        "  read_at INTEGER)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_smessages_to ON session_messages(to_session, read_at, id)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS session_events ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  session_id INTEGER NOT NULL REFERENCES agent_sessions(id),"
        "  task_id INTEGER REFERENCES session_tasks(id),"
        "  kind TEXT NOT NULL CHECK (length(kind) > 0),"
        "  payload TEXT,"                                    # JSON
        "  tokens_in INTEGER NOT NULL DEFAULT 0,"
        "  tokens_out INTEGER NOT NULL DEFAULT 0,"
        "  cost_cents_est REAL NOT NULL DEFAULT 0,"
        "  created_at INTEGER NOT NULL)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sevents_session ON session_events(session_id, id)")
    # User-entered prices only (EUR cents per million tokens). No seed rows.
    conn.execute(
        "CREATE TABLE IF NOT EXISTS model_prices ("
        "  provider TEXT NOT NULL,"
        "  model TEXT NOT NULL,"
        "  currency TEXT NOT NULL DEFAULT 'EUR' CHECK (currency = 'EUR'),"
        "  in_cents_per_mtok REAL NOT NULL CHECK (in_cents_per_mtok >= 0),"
        "  out_cents_per_mtok REAL NOT NULL CHECK (out_cents_per_mtok >= 0),"
        "  updated_at INTEGER NOT NULL,"
        "  PRIMARY KEY (provider, model))"
    )


MIGRATIONS: list[tuple[int, str, Callable]] = [
    (2, "schema_migrations audit table", _mig_2_schema_migrations_audit),
    (3, "quick-capture inbox table", _mig_3_captures),
    (4, "calendar_events table", _mig_4_calendar),
    (5, "memory_embeddings cache", _mig_5_memory_embeddings),
    (6, "ga_sites.source_type column", _mig_6_ga_sites_source_type),
    (7, "gsc_sites + gsc_metrics_daily tables", _mig_7_gsc_tables),
    (8, "multi-agent sessions: repos, sessions, tasks, path claims, messages, events, prices",
     _mig_8_agent_sessions),
]

# ── Connectors framework (research 2026-10-21-conductloop-connectors.md).
# Placed here (not at EOF) so it neither touches the sessions (8) list hunk nor
# the learning (9+) EOF appends. Additive and idempotent (GAP_FILL_FROM): state
# only; OAuth tokens never land in SQLite (OS keychain via secrets_store).
def _mig_14_connectors(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS connector_accounts ("
        "  connector_id TEXT PRIMARY KEY,"
        "  status TEXT NOT NULL DEFAULT 'disconnected'"
        "    CHECK (status IN ('connected','disconnected','error')),"
        "  permission TEXT NOT NULL DEFAULT 'read' CHECK (permission IN ('read','write')),"
        "  granted_scopes TEXT NOT NULL DEFAULT '[]',"
        "  account_label TEXT,"
        "  client_id TEXT,"
        "  last_error TEXT,"
        "  connected_at INTEGER,"
        "  updated_at INTEGER NOT NULL)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS connector_actions ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  connector_id TEXT NOT NULL,"
        "  action TEXT NOT NULL,"
        "  payload TEXT NOT NULL,"
        "  payload_hash TEXT NOT NULL,"
        "  summary TEXT NOT NULL,"
        "  status TEXT NOT NULL DEFAULT 'pending'"
        "    CHECK (status IN ('pending','rejected','expired','done','failed')),"
        "  result TEXT,"
        "  created_at INTEGER NOT NULL,"
        "  expires_at INTEGER NOT NULL,"
        "  decided_at INTEGER)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_connector_actions_status "
                 "ON connector_actions(status, created_at)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS connector_audit ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  ts INTEGER NOT NULL,"
        "  connector_id TEXT NOT NULL,"
        "  event TEXT NOT NULL,"
        "  detail TEXT NOT NULL DEFAULT '{}')"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_connector_audit_ts ON connector_audit(ts)")


MIGRATIONS.append((14, "connectors framework: accounts state, pending writes, audit",
                   _mig_14_connectors))


# MCP client (stacked on the connectors framework): per-tool policy. Tool
# descriptions come from the server and are untrusted; ``desc_hash`` lets the
# hub notice when a server changes a tool after the user reviewed it.
def _mig_15_mcp_tool_policies(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS mcp_tool_policies ("
        "  server TEXT NOT NULL,"
        "  tool TEXT NOT NULL,"
        "  mode TEXT NOT NULL DEFAULT 'auto' CHECK (mode IN ('auto','read','write','disabled')),"
        "  desc_hash TEXT NOT NULL DEFAULT '',"
        "  changed INTEGER NOT NULL DEFAULT 0,"
        "  updated_at INTEGER NOT NULL,"
        "  PRIMARY KEY (server, tool))"
    )


MIGRATIONS.append((15, "mcp tool policies (read-only by default, rug-pull detection)", _mig_15_mcp_tool_policies))


def current_version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


# Migrations from this version on are developed on parallel branches (e.g.
# sessions = 8, learning = 9) and may land in any order. A DB already at 9
# would otherwise skip 8 forever, so versions >= GAP_FILL_FROM that are below
# user_version but missing from the schema_migrations audit table are applied
# late. Every migration >= GAP_FILL_FROM MUST be idempotent (CREATE ... IF NOT
# EXISTS, no bare ALTER/INSERT). Older migrations are never re-run.
GAP_FILL_FROM = 8


def _audited_versions(conn: sqlite3.Connection) -> set[int] | None:
    """Versions recorded in schema_migrations, or None if the table is absent."""
    try:
        return {int(r[0]) for r in conn.execute("SELECT version FROM schema_migrations")}
    except sqlite3.Error:
        return None


def _needs_gap_fill(version: int, audited: set[int] | None) -> bool:
    return audited is not None and version >= GAP_FILL_FROM and version not in audited


def run_migrations(conn: sqlite3.Connection) -> list[tuple[int, str]]:
    """Apply every migration newer than the DB's user_version, in order.
    Returns the list of (version, description) applied this run."""
    cur = current_version(conn)
    if cur < BASELINE:
        conn.execute(f"PRAGMA user_version = {BASELINE}")
        cur = BASELINE

    audited = _audited_versions(conn)
    applied: list[tuple[int, str]] = []
    for version, description, fn in sorted(MIGRATIONS, key=lambda m: m[0]):
        if version <= cur and not _needs_gap_fill(version, audited):
            continue
        try:
            fn(conn)
            # Never lower user_version when filling a gap (see GAP_FILL_FROM).
            conn.execute(f"PRAGMA user_version = {max(version, current_version(conn))}")
            # Best-effort audit row (table exists from migration 2 onward).
            try:
                conn.execute(
                    "INSERT OR IGNORE INTO schema_migrations (version, description, applied_at) "
                    "VALUES (?, ?, ?)",
                    (version, description, int(time.time())),
                )
            except sqlite3.Error:
                pass
            applied.append((version, description))
            log.info("applied migration %d: %s", version, description)
        except Exception:
            log.exception("migration %d (%s) failed", version, description)
            raise
    return applied


# ── Learning (design doc 2026-10-21-conductloop-learning-design.md §3.3/§4,
# PR L3; decisions D6/D7/D15). Additive and idempotent (GAP_FILL_FROM): three
# new tables, no change to any existing table. Appended at the end of the file
# so it does not touch the sessions migration (8) hunk.
_FEEDBACK_TARGETS = "'brain_message','team_message','boardroom_message','agent_run','session_task'"
_FEEDBACK_REASONS = "'wrong','missing_citation','bad_citation','outdated','style','unsafe','other'"
_FAILURE_KINDS = "'provider_error','timeout','broken_citation','tool_error','budget','eval_regression'"


def _mig_9_learning_feedback(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS learning_settings ("
        "  key TEXT PRIMARY KEY,"
        "  value TEXT NOT NULL,"
        "  updated_at INTEGER NOT NULL)"
    )
    # D7: thumbs are always stored locally (explicit user action); one vote per target.
    conn.execute(
        "CREATE TABLE IF NOT EXISTS feedback ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        f"  target_kind TEXT NOT NULL CHECK (target_kind IN ({_FEEDBACK_TARGETS})),"
        "  target_id INTEGER NOT NULL,"
        "  rating INTEGER NOT NULL CHECK (rating IN (-1, 1)),"
        f"  reason_code TEXT CHECK (reason_code IS NULL OR reason_code IN ({_FEEDBACK_REASONS})),"
        "  comment TEXT CHECK (comment IS NULL OR length(comment) <= 2000),"
        "  provider TEXT,"
        "  model TEXT,"
        "  created_at INTEGER NOT NULL,"
        "  updated_at INTEGER NOT NULL,"
        "  UNIQUE (target_kind, target_id))"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_feedback_created ON feedback(created_at)")
    # D6: opt-in failure log, error CODES only (no prompts, answers or context),
    # 30-day retention enforced in ops_dashboard.learning.
    conn.execute(
        "CREATE TABLE IF NOT EXISTS failure_log ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        f"  kind TEXT NOT NULL CHECK (kind IN ({_FAILURE_KINDS})),"
        "  code TEXT NOT NULL CHECK (length(code) BETWEEN 1 AND 64),"
        "  provider TEXT CHECK (provider IS NULL OR length(provider) <= 64),"
        "  model TEXT CHECK (model IS NULL OR length(model) <= 128),"
        "  route TEXT CHECK (route IS NULL OR length(route) <= 128),"
        "  created_at INTEGER NOT NULL)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_failure_log_created ON failure_log(created_at)")


MIGRATIONS.append((9, "learning: settings, feedback (thumbs), opt-in failure log", _mig_9_learning_feedback))


# ── Skills (design doc §3.6/§4, PR L5; D2/D13/D15). Idempotent (GAP_FILL_FROM):
# ADD COLUMN only if missing, CREATE ... IF NOT EXISTS. ``skills`` is rebuilt
# by the indexer on every run, so per-skill user state (enabled, activation
# counters) lives in its own table instead of extra ``skills`` columns.
_SKILLS_BASE = (
    "CREATE TABLE IF NOT EXISTS skills ("
    "  key TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL, category TEXT NOT NULL,"
    "  subcategory TEXT, origin TEXT, path TEXT NOT NULL, mtime INTEGER, content_len INTEGER DEFAULT 0,"
    "  indexed_at INTEGER NOT NULL)"
)
_SKILLS_NEW_COLUMNS = (
    ("source_kind", "TEXT NOT NULL DEFAULT 'vault'"),   # vault | agents_dir | claude_dir (| project)
    ("diagnostics", "TEXT NOT NULL DEFAULT '[]'"),      # tolerant-validation warnings/errors (JSON)
    ("loadable", "INTEGER NOT NULL DEFAULT 1"),         # 0 = has errors, never in the catalog
)


def _mig_10_skills_read(conn: sqlite3.Connection) -> None:
    conn.execute(_SKILLS_BASE)
    have = {r[1] for r in conn.execute("PRAGMA table_info(skills)")}
    for col, decl in _SKILLS_NEW_COLUMNS:
        if col not in have:
            conn.execute(f"ALTER TABLE skills ADD COLUMN {col} {decl}")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS skill_state ("
        "  key TEXT PRIMARY KEY,"
        "  enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),"
        "  activations INTEGER NOT NULL DEFAULT 0,"
        "  last_activated_at INTEGER,"
        "  updated_at INTEGER NOT NULL)"
    )
    # D13: project skills only for repos the user marked as trusted (off by default).
    conn.execute(
        "CREATE TABLE IF NOT EXISTS skill_repo_trust ("
        "  repo_path TEXT PRIMARY KEY CHECK (length(repo_path) BETWEEN 1 AND 4096),"
        "  trusted INTEGER NOT NULL DEFAULT 0 CHECK (trusted IN (0, 1)),"
        "  updated_at INTEGER NOT NULL)"
    )


MIGRATIONS.append((10, "skills: source/diagnostics columns, skill_state, repo trust", _mig_10_skills_read))


# ── Lessons (design doc §3.4/§4, PR L4; D3/D11/D12/D15). Idempotent
# (GAP_FILL_FROM). Every lesson starts 'proposed'; only the user activates it.
def _mig_11_lessons(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS lessons ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  text TEXT NOT NULL CHECK (length(trim(text)) BETWEEN 1 AND 600),"
        "  scope TEXT NOT NULL DEFAULT 'global' CHECK (scope = 'global' OR scope LIKE 'project:_%' OR scope LIKE 'repo:/%'),"
        "  status TEXT NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed','active','rejected','archived')),"
        "  source_kind TEXT NOT NULL CHECK (source_kind IN ('feedback','session_review','correction','manual')),"
        "  source_ref TEXT,"
        "  supersedes_id INTEGER REFERENCES lessons(id),"
        "  provider TEXT, model TEXT,"
        "  cost_cents_est REAL NOT NULL DEFAULT 0,"
        "  use_count INTEGER NOT NULL DEFAULT 0,"
        "  last_used_at INTEGER,"
        "  created_at INTEGER NOT NULL,"
        "  reviewed_at INTEGER,"
        "  review_note TEXT,"
        "  updated_at INTEGER NOT NULL)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_lessons_active ON lessons(status, scope)")
    # Which lessons were injected into which answer (sha256 of the answer text,
    # never the text): lets a 👎 point back at the lessons it used.
    conn.execute(
        "CREATE TABLE IF NOT EXISTS lesson_uses ("
        "  answer_sha TEXT NOT NULL CHECK (length(answer_sha) = 64),"
        "  lesson_id INTEGER NOT NULL,"
        "  created_at INTEGER NOT NULL)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_lesson_uses_sha ON lesson_uses(answer_sha)")


MIGRATIONS.append((11, "lessons: reviewable lessons + lesson_uses", _mig_11_lessons))


# ── Agent-created skills: approval queue (design doc §3.5/§4, PR L6; D3/D4/D5/
# D14/D15). Idempotent (GAP_FILL_FROM). Proposed content lives here, never on
# disk, until the user approves it.
def _mig_12_skill_proposals(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS skill_proposals ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  action TEXT NOT NULL CHECK (action IN ('create','patch','delete','archive')),"
        "  skill_name TEXT NOT NULL CHECK (length(skill_name) BETWEEN 1 AND 64),"
        "  content TEXT,"
        "  files TEXT NOT NULL DEFAULT '{}',"
        "  base_hash TEXT,"
        "  content_hash TEXT NOT NULL,"
        "  lint TEXT NOT NULL DEFAULT '[]',"
        "  source_kind TEXT NOT NULL CHECK (source_kind IN"
        "    ('conversation','session_task','note','folder','url','feedback','curator','manual')),"
        "  source_ref TEXT,"
        "  provider TEXT, model TEXT,"
        "  cost_cents_est REAL NOT NULL DEFAULT 0,"
        "  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN"
        "    ('pending','approved','rejected','superseded','failed')),"
        "  created_at INTEGER NOT NULL,"
        "  reviewed_at INTEGER,"
        "  review_note TEXT)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_skill_proposals_status ON skill_proposals(status, skill_name)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_skill_proposals_hash ON skill_proposals(content_hash)")


MIGRATIONS.append((12, "skill_proposals: agent-created skills approval queue", _mig_12_skill_proposals))


# ── Learning metrics: optional local A/B of lessons (design doc §7, PR L8).
# Idempotent (GAP_FILL_FROM). Only written when the user turns the A/B on
# (off by default); stores the answer's sha256, never its text.
def _mig_13_learning_ab(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS learning_ab ("
        "  answer_sha TEXT NOT NULL CHECK (length(answer_sha) = 64),"
        "  arm TEXT NOT NULL CHECK (arm IN ('lessons','holdout')),"
        "  created_at INTEGER NOT NULL)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_learning_ab_sha ON learning_ab(answer_sha)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_learning_ab_created ON learning_ab(created_at)")


MIGRATIONS.append((13, "learning_ab: optional local A/B of lessons", _mig_13_learning_ab))
# ── 20: browser sessions (browser design PR 8, decision B11) ─────────────────
# Appended at the end of the module on purpose: 9-13 (learning), 14 (#40),
# 15 (#46) and 16-19 (OAuth) are taken by parallel branches.
#
# agent_sessions gets ``browser_mode`` ('off' | 'read' | 'act') and repo_path /
# base_ref become optional: a browser session has no repo and a code session
# has no browser — never both (least privilege, B11):
#   CHECK ((browser_mode = 'off') = (repo_path IS NOT NULL))
# SQLite cannot relax NOT NULL in place, so the table is rebuilt from its own
# stored SQL (keeps any column other branches add later) with FKs off and a
# foreign_key_check before committing. Idempotent (GAP_FILL_FROM rules of #40): it does
# nothing when browser_mode already exists.

_BROWSER_MODES = ("off", "read", "act")


def _rename_table_in_create(sql: str, old: str, new: str, label: str = "") -> str:
    """The CREATE statement of ``old``, with the table renamed to ``new``.

    The name in the stored SQL is not always written the same way: SQLite
    writes it quoted (``CREATE TABLE "agent_sessions"``) once the table has
    been renamed, and the original statement may carry ``IF NOT EXISTS``.
    """
    pattern = re.compile(
        r"(CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?)"
        r"(?:\"{old}\"|'{old}'|\[{old}\]|{old})(?![\w])".format(old=re.escape(old)),
        re.IGNORECASE)
    out, n = pattern.subn(lambda m: m.group(1) + new, sql, count=1)
    if n != 1:
        raise RuntimeError(f"{label + ': ' if label else ''}could not rename {old}")
    return out


def _mig_20_browser_sessions(conn: sqlite3.Connection) -> None:
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' "
                       "AND name = 'agent_sessions'").fetchone()
    if row is None:
        return  # sessions not installed (migration 8 absent): nothing to do
    cols = [r[1] for r in conn.execute("PRAGMA table_info(agent_sessions)")]
    if "browser_mode" in cols:
        return
    sql = str(row[0])
    swaps = (
        ("repo_path TEXT NOT NULL REFERENCES session_repos(repo_path)",
         "repo_path TEXT REFERENCES session_repos(repo_path)"),
        ("base_ref TEXT NOT NULL CHECK (length(base_ref) > 0)",
         "base_ref TEXT CHECK (base_ref IS NULL OR length(base_ref) > 0)"),
    )
    for old, new in swaps:
        if sql.count(old) != 1:
            raise RuntimeError(f"migration 20: unexpected agent_sessions schema ({old!r})")
        sql = sql.replace(old, new)
    end = sql.rstrip().rfind(")")
    modes = ",".join(f"'{m}'" for m in _BROWSER_MODES)
    sql = (sql[:end].rstrip()
           + f", browser_mode TEXT NOT NULL DEFAULT 'off' CHECK (browser_mode IN ({modes})),"
           " CHECK ((browser_mode = 'off') = (repo_path IS NOT NULL)),"
           " CHECK (repo_path IS NULL OR base_ref IS NOT NULL))")
    sql = _rename_table_in_create(sql, "agent_sessions", "agent_sessions__v20", "migration 20")
    indexes = [r[0] for r in conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'index' AND tbl_name = 'agent_sessions' "
        "AND sql IS NOT NULL")]
    collist = ", ".join(f'"{c}"' for c in cols)
    # SQLite's documented table-rebuild procedure: foreign_keys OFF (only
    # possible outside a transaction, so earlier migrations of this run are
    # committed first), rebuild in one transaction, foreign_key_check, restore.
    fk_was_on = bool(conn.execute("PRAGMA foreign_keys").fetchone()[0])
    if conn.in_transaction:
        conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.execute("SAVEPOINT mig20")
        try:
            conn.execute("DROP TABLE IF EXISTS agent_sessions__v20")
            conn.execute(sql)
            conn.execute(f"INSERT INTO agent_sessions__v20 ({collist}) "
                         f"SELECT {collist} FROM agent_sessions")
            conn.execute("DROP TABLE agent_sessions")
            conn.execute("ALTER TABLE agent_sessions__v20 RENAME TO agent_sessions")
            for idx in indexes:
                conn.execute(idx)
            broken = [r for r in conn.execute("PRAGMA foreign_key_check")
                      if r[2] == "agent_sessions"]
            if broken:
                raise RuntimeError(f"migration 20: {len(broken)} dangling session references")
            conn.execute("RELEASE mig20")
        except Exception:
            conn.execute("ROLLBACK TO mig20")
            conn.execute("RELEASE mig20")
            raise
    finally:
        if fk_was_on:
            conn.execute("PRAGMA foreign_keys = ON")


def _mig_21_documents_project_key(conn: sqlite3.Connection) -> None:
    """documents.project_key — the business a document belongs to.

    Until now the RAG searched every document of every project, so a
    question about one business answered with another business's files (and
    cited them). 2026-10-23.
    """
    row = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                       "AND name = 'documents'").fetchone()
    if row is None:
        return  # no documents table in this DB (partial install): nothing to do
    cols = [r[1] for r in conn.execute("PRAGMA table_info(documents)")]
    if "project_key" not in cols:
        conn.execute("ALTER TABLE documents ADD COLUMN project_key TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_documents_project_key "
                 "ON documents(project_key)")


MIGRATIONS.append((20, "browser sessions: agent_sessions.browser_mode, repo optional (B11)",
                   _mig_20_browser_sessions))
def _mig_22_mcp_server_trust(conn: sqlite3.Connection) -> None:
    """mcp_servers.trust_readonly — whether to believe this server's own
    read-only annotations.

    The product promises that a tool is read-only by default, so a server
    the user chose to run is trusted to label its own tools. What it is not
    trusted to do is change its mind: when a tool's description or
    annotations change, the trust is revoked and the tool goes back through
    the approval gate until the user has looked at it. 2026-10-23.
    """
    cols = [r[1] for r in conn.execute("PRAGMA table_info(mcp_servers)")]
    if "trust_readonly" not in cols:
        row = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                           "AND name = 'mcp_servers'").fetchone()
        if row is None:
            return  # connectors framework not installed in this DB
        conn.execute("ALTER TABLE mcp_servers ADD COLUMN trust_readonly INTEGER NOT NULL DEFAULT 1")
    # The servers that were already installed were trusted under the old
    # behaviour; they stay trusted.
    conn.execute("UPDATE mcp_servers SET trust_readonly=1")


MIGRATIONS.append((21, "documents.project_key: RAG isolated per project (2026-10-23)",
                   _mig_21_documents_project_key))
MIGRATIONS.append((22, "mcp_servers.trust_readonly: MCP write gating (2026-10-23)",
                   _mig_22_mcp_server_trust))


def _mig_23_media_providers(conn: sqlite3.Connection) -> None:
    """media_providers — who does the work, and with what credentials.

    The media engine used to be one vendor. Now a provider declares the
    capabilities it serves and this table holds its configuration, so the
    product can ask for "an image" without knowing whether it comes from a
    cloud API, a local ComfyUI or an OpenAI-compatible server on this Mac.
    2026-10-23.
    """
    conn.execute(
        """CREATE TABLE IF NOT EXISTS media_providers (
               key TEXT PRIMARY KEY,
               enabled INTEGER NOT NULL DEFAULT 0,
               priority INTEGER NOT NULL DEFAULT 100,
               config_json TEXT NOT NULL DEFAULT '{}',
               last_error TEXT,
               checked_at INTEGER,
               updated_at INTEGER NOT NULL
           )""")


MIGRATIONS.append((23, "media_providers: vendor-agnostic media backends (2026-10-23)",
                   _mig_23_media_providers))


def _mig_24_media_provider_usage(conn: sqlite3.Connection) -> None:
    """media_provider_usage — who did the work, how often, and what it cost.

    A provider that silently burns money is worse than one that refuses:
    the cap is the brake, and the counters are how the user sees it coming.
    2026-10-23.
    """
    conn.execute(
        """CREATE TABLE IF NOT EXISTS media_provider_usage (
               provider_key TEXT NOT NULL,
               day TEXT NOT NULL,
               calls INTEGER NOT NULL DEFAULT 0,
               errors INTEGER NOT NULL DEFAULT 0,
               updated_at INTEGER NOT NULL,
               PRIMARY KEY (provider_key, day)
           )""")


MIGRATIONS.append((24, "media_provider_usage: per-provider counters and daily caps (2026-10-23)",
                   _mig_24_media_provider_usage))


# ── 25: local results of live evals (learning design §3.2/§4, PR L2) ────────
# The design numbered these tables "12"; 9-15 and 20 are taken and 16-19 are
# reserved for the OAuth branches, so per D15 they land after the last taken
# number: 25 here (21-24 are used by other migrations). Additive and
# idempotent (GAP_FILL_FROM). Only ``python -m ops_dashboard.evals run --live``
# writes here, on the user's own machine. ``key_ref`` is the keychain item
# NAME (never the key); no prompt or answer text is stored, only check results.
def _mig_25_eval_runs(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS eval_runs ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  mode TEXT NOT NULL CHECK (mode IN ('offline','live')),"
        "  suite TEXT NOT NULL,"
        "  provider TEXT, model TEXT, key_ref TEXT,"
        "  budget_cost_cents REAL,"
        "  cost_cents_est REAL NOT NULL DEFAULT 0,"
        "  max_calls INTEGER, calls INTEGER NOT NULL DEFAULT 0,"
        "  passed INTEGER NOT NULL DEFAULT 0, failed INTEGER NOT NULL DEFAULT 0,"
        "  not_run INTEGER NOT NULL DEFAULT 0,"
        "  status TEXT NOT NULL DEFAULT 'running'"
        "    CHECK (status IN ('running','completed','stopped','failed')),"
        "  stop_reason TEXT,"
        "  started_at INTEGER NOT NULL, finished_at INTEGER, report_path TEXT)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS eval_results ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  run_id INTEGER NOT NULL REFERENCES eval_runs(id) ON DELETE CASCADE,"
        "  case_id TEXT NOT NULL,"
        "  status TEXT NOT NULL DEFAULT 'run' CHECK (status IN ('run','not_run')),"
        "  passed INTEGER NOT NULL,"
        "  checks TEXT NOT NULL DEFAULT '[]',"
        "  tokens_in INTEGER, tokens_out INTEGER,"
        "  usage_estimated INTEGER NOT NULL DEFAULT 0,"
        "  cost_cents_est REAL NOT NULL DEFAULT 0,"
        "  duration_ms INTEGER)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_eval_results_run ON eval_results(run_id)")


MIGRATIONS.append((25, "eval_runs + eval_results: local live-eval results (L2)", _mig_25_eval_runs))


# ── 26: retire the leftover billing tables (the license/billing code left in
# the previous change). ConductLoop is free; nothing reads or writes these three
# tables any more. DESTRUCTIVE for local data: every row in them is deleted.
# Idempotent (DROP TABLE IF EXISTS; GAP_FILL_FROM) and it touches no other table
# (the indexes of the three tables are dropped together with them). The number
# is 26 because 25 is taken by the live-eval tables; the runner applies versions
# that land out of order, so either may ship first.
def _mig_26_drop_billing_tables(conn: sqlite3.Connection) -> None:
    for table in ("entitlements", "founders", "payment_events"):
        conn.execute(f"DROP TABLE IF EXISTS {table}")


MIGRATIONS.append((26, "drop entitlements, founders, payment_events (billing retired; deletes local rows)",
                   _mig_26_drop_billing_tables))


# ── L7: per-agent skill packs (2026-10-31) ───────────────────────────────────
# The Boardroom C-Suite had no skills of its own: the 12 CEOs carried a free-text
# skill list in ``capabilities`` that was only ever pasted into a prompt. This
# table binds a real, indexed skill to one agent, so a skill can be installed
# for the CTO without being installed for the Brain.
#
# ``agent_id`` is a soft reference to ``team_members.id`` (the same convention
# the other agent tables use) because a member row can be deleted while its
# skill bindings are still worth keeping for a re-created agent.
def _mig_27_agent_skills(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS agent_skills ("
        "  agent_id INTEGER NOT NULL,"
        "  skill_key TEXT NOT NULL,"
        "  enabled INTEGER NOT NULL DEFAULT 1,"
        "  created_at INTEGER NOT NULL,"
        "  PRIMARY KEY (agent_id, skill_key))"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_agent_skills_agent ON agent_skills(agent_id)")


MIGRATIONS.append((27, "agent_skills: per-agent skill bindings for the Boardroom C-Suite (L7)",
                   _mig_27_agent_skills))


# ── L7c: bind the role's pack to the agents that already exist (2026-11-01) ──
# The auto-bind on creation only covers agents created from now on. The agents
# already in the database were created before the packs existed, and the seed
# skips them ("already exists by name"), so the feature would ship inert for
# exactly the people who already use the product: fourteen CEOs on disk, zero
# skills between them, and nothing that would ever change that.
#
# A migration is the right place: it runs once, it is idempotent, and it does
# not depend on the user pressing anything. It obeys the same rules as the
# creation path, so the two cannot disagree.
def bind_role_packs_to_existing_agents() -> dict:
    """Bind each existing agent its role's pack.

    Exposed here because this is where a schema-shaped change lives; the
    implementation sits with the packs, next to the rules it obeys.
    """
    from .skills import packs

    return packs.bind_role_packs_to_existing_agents()


def _mig_28_bind_role_packs(conn: sqlite3.Connection) -> None:
    bind_role_packs_to_existing_agents()


MIGRATIONS.append((28, "bind each existing agent its role's skill pack (L7c)",
                   _mig_28_bind_role_packs))


def _mig_29_one_live_run(conn: sqlite3.Connection) -> None:
    """runs.owner_token, and at most one ``running`` row per task.

    Idempotent (GAP_FILL_FROM). Existing databases can already hold two
    ``running`` rows for one task, from a start that did not claim the task.
    Those extras are closed before the unique index is created, or the index
    would fail to build. The newest running row is the one kept. A database
    that has no ``runs`` table yet (the migration runner on an empty
    connection, before SCHEMA) is left alone.
    """
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'runs'"
    ).fetchone()
    if row is None:
        return
    cols = [r[1] for r in conn.execute("PRAGMA table_info(runs)")]
    if "owner_token" not in cols:
        conn.execute("ALTER TABLE runs ADD COLUMN owner_token TEXT")
    rows = conn.execute(
        "SELECT id, task_id FROM runs WHERE status = 'running' ORDER BY task_id, id"
    ).fetchall()
    by_task: dict[int, list[int]] = {}
    for run_id, task_id in rows:
        by_task.setdefault(int(task_id), []).append(int(run_id))
    now = int(time.time())
    note = "interrupted: another run of this task was already running"
    for ids in by_task.values():
        for old in ids[:-1]:
            conn.execute(
                "UPDATE runs SET status = 'error', error = ?, "
                "finished_at = COALESCE(finished_at, ?) "
                "WHERE id = ? AND status = 'running'",
                (note, now, old),
            )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_runs_one_live "
        "ON runs(task_id) WHERE status = 'running'"
    )


MIGRATIONS.append((29, "runs.owner_token and one live run per task",
                   _mig_29_one_live_run))


def _mig_30_channels(conn: sqlite3.Connection) -> None:
    """Chat channels (Telegram first): per-channel settings and paired peers.

    Idempotent (GAP_FILL_FROM). ``channel_settings`` holds no secret: the bot
    token lives in the vault (``channel.<name>.bot_token``). A pairing code
    is stored only as a hash, and only until it is used or expires.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS channel_settings ("
        "  channel TEXT PRIMARY KEY,"
        "  enabled INTEGER NOT NULL DEFAULT 0,"          # off until the user turns it on
        "  default_agent_id INTEGER,"                    # team_members.id talked to by default
        "  update_offset INTEGER NOT NULL DEFAULT 0,"    # next Telegram update_id to fetch
        "  pairing_hash TEXT,"
        "  pairing_expires_at INTEGER,"
        "  pairing_attempts INTEGER NOT NULL DEFAULT 0,"
        "  bot_username TEXT,"
        "  last_error TEXT,"
        "  last_ok_at INTEGER,"
        "  updated_at INTEGER NOT NULL DEFAULT 0)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS channel_peers ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  channel TEXT NOT NULL,"
        "  peer_id TEXT NOT NULL,"                       # Telegram chat id of a private chat
        "  label TEXT,"
        "  agent_id INTEGER,"                            # agent this peer talks to (/use)
        "  paired_at INTEGER NOT NULL,"
        "  last_seen_at INTEGER,"
        "  UNIQUE(channel, peer_id))"
    )


MIGRATIONS.append((30, "chat channels: settings and paired peers (Telegram)",
                   _mig_30_channels))


def _mig_31_channel_groups_and_results(conn: sqlite3.Connection) -> None:
    """Telegram step 2: paired groups, and run results sent once.

    Idempotent (GAP_FILL_FROM): columns are added only when missing.
    ``channel_peers.chat_type`` is 'private', 'group' or 'supergroup'.
    ``channel_settings.results_since``: only runs finished after the channel
    was turned on are sent. ``channel_deliveries`` records each run result
    sent (or skipped) once per channel, so nothing is sent twice.
    """
    def cols(table: str) -> set[str]:
        return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}

    if "chat_type" not in cols("channel_peers"):
        conn.execute("ALTER TABLE channel_peers ADD COLUMN chat_type TEXT NOT NULL DEFAULT 'private'")
    if "results_since" not in cols("channel_settings"):
        conn.execute("ALTER TABLE channel_settings ADD COLUMN results_since INTEGER")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS channel_deliveries ("
        "  channel TEXT NOT NULL,"
        "  run_id INTEGER NOT NULL,"
        "  sent_at INTEGER NOT NULL,"
        "  peers INTEGER NOT NULL DEFAULT 0,"            # chats it was sent to
        "  PRIMARY KEY (channel, run_id))"
    )


MIGRATIONS.append((31, "chat channels: paired groups and run results sent once",
                   _mig_31_channel_groups_and_results))


def _mig_32_drop_telegram_chats(conn: sqlite3.Connection) -> None:
    """Drop ``telegram_chats``, the table of the old Telegram bridge.

    The bridge was removed on 2026-11-06 and nothing reads the table; the
    Telegram channel keeps its paired chats in ``channel_peers``. Idempotent
    (``IF EXISTS``); the schema no longer creates the table, so it does not
    come back.
    """
    conn.execute("DROP INDEX IF EXISTS idx_telegram_chats_user")
    conn.execute("DROP INDEX IF EXISTS idx_telegram_chats_bound")
    conn.execute("DROP TABLE IF EXISTS telegram_chats")


MIGRATIONS.append((32, "drop telegram_chats (old Telegram bridge)", _mig_32_drop_telegram_chats))


def _mig_33_channel_members(conn: sqlite3.Connection) -> None:
    """Who may talk to the agents in a paired group.

    One row per (channel, group, Telegram user). ``allowed`` = 1: on the
    list, set from the Channels page (or the person who paired the group);
    0: someone who addressed the bot in the group but is not on the list,
    kept so the page can offer to add them. Nobody is allowed by default.
    Idempotent (``IF NOT EXISTS``).
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS channel_members ("
        "  channel TEXT NOT NULL,"
        "  peer_id TEXT NOT NULL,"                       # the group's chat id
        "  user_id TEXT NOT NULL,"                       # the member's Telegram user id
        "  username TEXT,"                               # last known @handle (no @)
        "  allowed INTEGER NOT NULL DEFAULT 0,"
        "  added_by TEXT,"                               # 'pairing' | 'app' | NULL (only seen)
        "  added_at INTEGER,"
        "  last_seen_at INTEGER,"
        "  PRIMARY KEY (channel, peer_id, user_id))"
    )



MIGRATIONS.append((33, "chat channels: allowed members of paired groups", _mig_33_channel_members))


def _mig_34_holding_ceo_choice(conn: sqlite3.Connection) -> None:
    """Holding CEO choice without a chairman account.

    Two columns that used to require a user become nullable:

    * ``boardroom_settings.chairman_user_id`` — the singleton row was never
      written when there was no account, so a local install could not store
      the Holding CEO chosen in the Boardroom.
    * ``boardroom_decisions.user_id`` — every Holding CEO change is written
      to the decision log; with no account the row is kept with ``user_id``
      NULL and ``body = 'local'``.

    Rebuilds each table only when its column is still NOT NULL, keeping the
    data. Idempotent (GAP_FILL_FROM). Numbered 34 so it does not collide with
    30-33 on the Telegram branches; whichever lands first, the others are
    gap-filled.
    """
    cols = {r[1]: r for r in conn.execute("PRAGMA table_info(boardroom_settings)")}
    if cols and cols["chairman_user_id"][3]:     # still NOT NULL → rebuild
        conn.execute("DROP TABLE IF EXISTS boardroom_settings_new")
        conn.execute(
            "CREATE TABLE boardroom_settings_new ("
            "  id INTEGER PRIMARY KEY CHECK (id = 1),"
            "  chairman_user_id INTEGER,"
            "  holding_ceo_id INTEGER,"
            "  last_recap_at INTEGER,"
            "  updated_at INTEGER NOT NULL,"
            "  FOREIGN KEY (chairman_user_id) REFERENCES users(id) ON DELETE CASCADE,"
            "  FOREIGN KEY (holding_ceo_id) REFERENCES team_members(id) ON DELETE SET NULL)"
        )
        conn.execute(
            "INSERT INTO boardroom_settings_new (id, chairman_user_id, holding_ceo_id, last_recap_at, "
            "updated_at) SELECT id, chairman_user_id, holding_ceo_id, last_recap_at, updated_at "
            "FROM boardroom_settings"
        )
        conn.execute("DROP TABLE boardroom_settings")
        conn.execute("ALTER TABLE boardroom_settings_new RENAME TO boardroom_settings")

    dcols = {r[1]: r for r in conn.execute("PRAGMA table_info(boardroom_decisions)")}
    if dcols and dcols["user_id"][3]:            # still NOT NULL → rebuild
        conn.execute("DROP TABLE IF EXISTS boardroom_decisions_new")
        conn.execute(
            "CREATE TABLE boardroom_decisions_new ("
            "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "  user_id INTEGER,"
            "  member_id INTEGER,"
            "  kind TEXT NOT NULL,"
            "  title TEXT NOT NULL,"
            "  body TEXT,"
            "  created_at INTEGER NOT NULL,"
            "  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,"
            "  FOREIGN KEY (member_id) REFERENCES team_members(id) ON DELETE SET NULL)"
        )
        conn.execute(
            "INSERT INTO boardroom_decisions_new (id, user_id, member_id, kind, title, body, "
            "created_at) SELECT id, user_id, member_id, kind, title, body, created_at "
            "FROM boardroom_decisions"
        )
        conn.execute("DROP TABLE boardroom_decisions")
        conn.execute("ALTER TABLE boardroom_decisions_new RENAME TO boardroom_decisions")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_boardroom_decisions_user "
                     "ON boardroom_decisions(user_id, created_at DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_boardroom_decisions_member "
                     "ON boardroom_decisions(member_id, created_at DESC)")


MIGRATIONS.append((34, "boardroom: Holding CEO choice without a chairman account",
                   _mig_34_holding_ceo_choice))

def _mig_35_channel_member_reachability(conn: sqlite3.Connection) -> None:
    """Reachability of group members for private run-result DMs, and the
    once-ever marker for the "not on this group's list" notice.

    Telegram bots can only DM a user who has opened a chat with the bot. Run
    results for a paired group go to each allowed member by DM; a 403
    (cannot initiate / blocked / deactivated) is recorded so we stop retrying
    until that person writes to the bot. ``denied_notice_at`` marks that the fixed
    notice was already sent to that person in that group (once ever). Idempotent
    (``PRAGMA table_info`` + ``ADD COLUMN``). Numbered 35: 34 is the Holding
    CEO picker on main (#116); gap-fill runs whichever lands later.
    """
    cols = {r[1] for r in conn.execute("PRAGMA table_info(channel_members)")}
    if not cols:
        return
    if "reachable" not in cols:
        conn.execute("ALTER TABLE channel_members ADD COLUMN reachable INTEGER")
    if "reach_error" not in cols:
        conn.execute("ALTER TABLE channel_members ADD COLUMN reach_error TEXT")
    if "reach_at" not in cols:
        conn.execute("ALTER TABLE channel_members ADD COLUMN reach_at INTEGER")
    if "denied_notice_at" not in cols:
        conn.execute("ALTER TABLE channel_members ADD COLUMN denied_notice_at INTEGER")


MIGRATIONS.append((35, "chat channels: member DM reachability and once-ever denied notice",
                   _mig_35_channel_member_reachability))


def _mig_36_citation_ranker(conn: sqlite3.Connection) -> None:
    """The signal and the model for the citation re-ranker.

    ``citation_events`` is the click signal: one row per citation the user
    actually opened (or copied). It is the only thing that tells us which
    retrieved document was the useful one — until now the citations were dead
    text, so nothing could be learned from them.

    ``ranker_model`` holds the trained re-ranker: a logistic regression over a
    handful of features, stored as JSON so no new dependency ships inside the
    frozen desktop binary. Only one row is active at a time.
    """
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS citation_events (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            message_id      INTEGER,
            conversation_id INTEGER,
            path            TEXT NOT NULL,
            source          TEXT,
            event_kind      TEXT NOT NULL DEFAULT 'open',
            created_at      INTEGER NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_citation_events_path ON citation_events(path)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_citation_events_created ON citation_events(created_at DESC)")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ranker_model (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            model         TEXT NOT NULL DEFAULT 'logistic',
            version       INTEGER NOT NULL,
            feature_names TEXT NOT NULL,
            weights       TEXT NOT NULL,
            bias          REAL NOT NULL DEFAULT 0.0,
            samples       INTEGER NOT NULL DEFAULT 0,
            positives     INTEGER NOT NULL DEFAULT 0,
            auc           REAL,
            trained_at    INTEGER NOT NULL,
            is_active     INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ranker_model_active ON ranker_model(is_active)")


MIGRATIONS.append((36, "citation clicks + logistic re-ranker model", _mig_36_citation_ranker))


def _mig_37_feedback_team_target(conn: sqlite3.Connection) -> None:
    """Allow a vote to point at a team-chat message.

    The ``feedback`` table was created with a CHECK constraint that only
    listed the Brain Hub's 'brain_message'. SQLite cannot alter a CHECK, so
    the table is rebuilt with the same shape plus 'team_message' and the
    existing votes are copied over. Idempotent: if the new value is already
    accepted, nothing is done.
    """
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='feedback'").fetchone()
    if not row or not row[0]:
        return
    if "'team_message'" in row[0]:
        return
    conn.execute("ALTER TABLE feedback RENAME TO feedback_old")
    conn.execute(
        "CREATE TABLE feedback ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        f"  target_kind TEXT NOT NULL CHECK (target_kind IN ({_FEEDBACK_TARGETS})),"
        "  target_id INTEGER NOT NULL,"
        "  rating INTEGER NOT NULL CHECK (rating IN (-1, 1)),"
        f"  reason_code TEXT CHECK (reason_code IS NULL OR reason_code IN ({_FEEDBACK_REASONS})),"
        "  comment TEXT CHECK (comment IS NULL OR length(comment) <= 2000),"
        "  provider TEXT,"
        "  model TEXT,"
        "  created_at INTEGER NOT NULL,"
        "  updated_at INTEGER NOT NULL,"
        "  UNIQUE (target_kind, target_id))"
    )
    conn.execute(
        "INSERT INTO feedback (id, target_kind, target_id, rating, reason_code, comment, "
        "provider, model, created_at, updated_at) "
        "SELECT id, target_kind, target_id, rating, reason_code, comment, provider, model, "
        "created_at, updated_at FROM feedback_old"
    )
    conn.execute("DROP TABLE feedback_old")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_feedback_created ON feedback(created_at)")


MIGRATIONS.append((37, "feedback: accept votes on team-chat messages", _mig_37_feedback_team_target))


def _mig_38_system_job_runs(conn: sqlite3.Connection) -> None:
    """The runs of the app's own jobs.

    The built-in jobs — the backup, the briefing, the daily note, the library
    index — used to leave no trace: a job that failed or stopped running only
    reached the log file, and a monitoring app that cannot see its own
    failures is a monitoring app that fails quietly. One row per run, so the
    panel can say what happened, when, and what the error was.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS system_job_runs ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  job TEXT NOT NULL,"
        "  status TEXT NOT NULL CHECK (status IN ('ok','error')),"
        "  error TEXT,"
        "  duration_ms INTEGER,"
        "  ran_at INTEGER NOT NULL)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_system_job_runs_job "
        "ON system_job_runs(job, ran_at DESC)"
    )


MIGRATIONS.append((38, "system_job_runs: the runs of the app's own jobs", _mig_38_system_job_runs))


def _mig_39_system_job_summary(conn: sqlite3.Connection) -> None:
    """What each run said it did.

    A job that worked says so in its result: the rows it fetched, the files
    it wrote, the sites that failed. Keeping that text is what lets the panel
    say "12 rows saved" instead of "it worked", and what tells a run that
    worked from a run that did nothing.
    """
    columns = {row[1] for row in conn.execute("PRAGMA table_info(system_job_runs)")}
    if not columns:
        return  # no table in this DB (partial install): nothing to do
    if "summary" not in columns:
        conn.execute("ALTER TABLE system_job_runs ADD COLUMN summary TEXT")


MIGRATIONS.append((39, "system_job_runs: what each run did", _mig_39_system_job_summary))


def _mig_40_system_job_kind(conn: sqlite3.Connection) -> None:
    """Why each run happened.

    A backup at 14:00 is a mystery without this: did the schedule say so,
    did the app catch up on a slot it missed while the Mac was asleep, or
    did the person ask for it? Three different things, three different
    words on the panel.
    """
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='system_job_runs'"
    ).fetchone()
    if row is None:
        return  # no table in this DB (partial install): nothing to do
    cols = {r[1] for r in conn.execute("PRAGMA table_info(system_job_runs)")}
    if "kind" not in cols:
        conn.execute("ALTER TABLE system_job_runs ADD COLUMN kind TEXT "
                     "NOT NULL DEFAULT 'scheduled'")


MIGRATIONS.append((40, "system_job_runs: why each run happened", _mig_40_system_job_kind))


def _mig_41_agent_trigger_source(conn: sqlite3.Connection) -> None:
    """Where a trigger came from.

    "The CTO woke up at 09:10" and "someone ran the CTO at 09:10" are
    different things, and the panel has to be able to tell them apart:
    one is the agent's own shift, the other is a person asking.
    """
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_triggers'"
    ).fetchone()
    if row is None:
        return  # no table in this DB (partial install): nothing to do
    cols = {r[1] for r in conn.execute("PRAGMA table_info(agent_triggers)")}
    if "source" not in cols:
        conn.execute("ALTER TABLE agent_triggers ADD COLUMN source TEXT "
                     "NOT NULL DEFAULT 'manual'")


MIGRATIONS.append((41, "agent_triggers: where the trigger came from",
                    _mig_41_agent_trigger_source))


def _mig_42_default_reporting_lines(conn: sqlite3.Connection) -> None:
    """Reporting lines for members that have none (org_defaults).

    The starter C-Suite and the project CEOs were created with manager_id
    NULL, so the agent panel could not draw the organisation as a tree. Only
    missing lines are filled; a line the person drew is never changed.
    """
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='team_members'"
    ).fetchone()
    if row is None:
        return
    cols = {r[1] for r in conn.execute("PRAGMA table_info(team_members)")}
    if not {"manager_id", "level", "role", "team_id", "type"} <= cols:
        return
    from . import org_defaults
    org_defaults.fill_missing_managers(conn)


MIGRATIONS.append((42, "team_members: default reporting lines (C-Suite under the Holding CEO)",
                    _mig_42_default_reporting_lines))


def _mig_43_site_credentials_to_secrets(conn: sqlite3.Connection) -> None:
    """The Google credentials of every site leave the database.

    ``ga_sites.service_account_json`` and ``gsc_sites.credentials_json`` held
    the OAuth blob of the site in clear text: a refresh token, which is enough
    to act as the Google account behind it. They move into the secrets store
    (the keychain, or a 0600 file when ``OPS_DISABLE_KEYCHAIN=1``) and the
    column is emptied — the row keeps only the reference.

    If the secrets store cannot take the value, the column is left as it was:
    losing a credential is worse than keeping it where it was.
    """
    from . import secrets_store, site_credentials

    targets = (
        ("ga_sites", "service_account_json",
         site_credentials.ga_secret_name, site_credentials.set_ga_credentials),
        ("gsc_sites", "credentials_json",
         site_credentials.gsc_secret_name, site_credentials.set_gsc_credentials),
    )
    for table, column, name_for, set_fn in targets:
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        if exists is None:
            continue
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if column not in cols:
            continue
        rows = conn.execute(
            f"SELECT id, {column} FROM {table} WHERE {column} IS NOT NULL AND {column} != ''"
        ).fetchall()
        for site_id, blob in rows:
            try:
                set_fn(site_id, blob)
            except Exception:
                log.warning("could not move the credentials of %s %s into the secrets store",
                            table, site_id, exc_info=True)
                continue
            # Only empty the column when the value really landed in the store.
            if not secrets_store.get_secret(name_for(site_id)):
                log.warning("the secrets store did not keep the credentials of %s %s; "
                            "they stay in the database", table, site_id)
                continue
            conn.execute(f"UPDATE {table} SET {column} = NULL WHERE id = ?", (site_id,))


MIGRATIONS.append((43, "ga_sites/gsc_sites: the Google credentials move to the secrets store",
                    _mig_43_site_credentials_to_secrets))


# ── 44: the token plan (a session with no budget at all) ─────────────────────
# A session used to have to carry a budget: the table refused anything that
# was not ``CHECK (budget_cost_cents > 0)``. With a token plan (a subscription:
# what a token costs does not matter) the budget is 0 — "no limit" — and the
# session must not stop when it passes it.
#
# SQLite cannot relax a CHECK in place, so the table is rebuilt from the SQL it
# already has (with that one constraint relaxed): the rows are copied one by
# one and the indexes are recreated. Same procedure as migration 20 (FKs off,
# rebuild in one transaction, foreign_key_check, restore). No row is lost.
_OLD_BUDGET_CHECK = re.compile(r"CHECK\s*\(\s*budget_cost_cents\s*>\s*0\s*\)")
_NEW_BUDGET_CHECK = "CHECK (budget_cost_cents >= 0)"


def _fk_problems(conn: sqlite3.Connection) -> set[tuple]:
    """The rows that break a foreign key, as a set.

    Empty when the check cannot run at all (a foreign key of some other table
    is already broken): this migration must not be the one that stops.
    """
    try:
        return {tuple(r) for r in conn.execute("PRAGMA foreign_key_check")}
    except sqlite3.Error:
        return set()


def _mig_44_session_budget_zero(conn: sqlite3.Connection) -> None:
    """agent_sessions: a budget of 0 cents — no limit (token plan).

    The constraint that said "a session must have a budget" is replaced by
    "a session has a budget of 0 or more". The rows of the table (and of every
    table that points at it) stay exactly as they are.
    """
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' "
                       "AND name = 'agent_sessions'").fetchone()
    if row is None:
        return  # sessions not installed (migration 8 absent): nothing to do
    sql = str(row[0])
    if not _OLD_BUDGET_CHECK.search(sql):
        return  # already relaxed (a fresh DB, or another build): nothing to do
    sql = _OLD_BUDGET_CHECK.sub(_NEW_BUDGET_CHECK, sql, count=1)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(agent_sessions)")]
    sql = _rename_table_in_create(sql, "agent_sessions", "agent_sessions__v44", "migration 44")
    indexes = [r[0] for r in conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'index' AND tbl_name = 'agent_sessions' "
        "AND sql IS NOT NULL")]
    collist = ", ".join(f'"{c}"' for c in cols)
    # SQLite's documented table-rebuild procedure: foreign_keys OFF (only
    # possible outside a transaction, so earlier migrations of this run are
    # committed first), rebuild in one transaction, foreign_key_check, restore.
    fk_was_on = bool(conn.execute("PRAGMA foreign_keys").fetchone()[0])
    if conn.in_transaction:
        conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.execute("SAVEPOINT mig44")
        try:
            problems_before = _fk_problems(conn)
            conn.execute("DROP TABLE IF EXISTS agent_sessions__v44")
            conn.execute(sql)
            conn.execute(f"INSERT INTO agent_sessions__v44 ({collist}) "
                         f"SELECT {collist} FROM agent_sessions")
            conn.execute("DROP TABLE agent_sessions")
            conn.execute("ALTER TABLE agent_sessions__v44 RENAME TO agent_sessions")
            for idx in indexes:
                conn.execute(idx)
            # Only a reference broken BY this rebuild is a failure: one that
            # was already broken before it is not this migration's business.
            broken = _fk_problems(conn) - problems_before
            if broken:
                raise RuntimeError(f"migration 44: {len(broken)} dangling session references")
            conn.execute("RELEASE mig44")
        except Exception:
            conn.execute("ROLLBACK TO mig44")
            conn.execute("RELEASE mig44")
            raise
    finally:
        if fk_was_on:
            conn.execute("PRAGMA foreign_keys = ON")


MIGRATIONS.append((44, "agent_sessions: a budget of 0 cents (no limit, token plan)",
                    _mig_44_session_budget_zero))


# ── 45: what the code sessions learn from their own failures (task #16) ───
def _mig_45_learning_observations(conn: sqlite3.Connection) -> None:
    """One row per failure pattern of the code sessions.

    A pattern is a kind (``blocked`` / ``failed``) plus a signature (the
    reason, reduced to a code) plus the repository (a hash of its path, never
    the path). The row counts how many times the pattern happened and when it
    was seen for the last time: the same pattern three times in a row is what
    the owner has to look at.

    No text of the session, no path and no secret land here."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS learning_observations ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  kind TEXT NOT NULL CHECK (kind IN ('blocked', 'failed')),"
        "  signature TEXT NOT NULL,"
        "  detail TEXT,"
        "  repo_hash TEXT NOT NULL DEFAULT '',"
        "  occurrences INTEGER NOT NULL DEFAULT 1,"
        "  session_id INTEGER,"
        "  task_id INTEGER,"
        "  first_seen INTEGER NOT NULL,"
        "  last_seen INTEGER NOT NULL,"
        "  created_at INTEGER NOT NULL,"
        "  UNIQUE (kind, signature, repo_hash))"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_learning_observations_last "
                 "ON learning_observations(last_seen)")


MIGRATIONS.append((45, "learning_observations: what the sessions learn from their failures",
                    _mig_45_learning_observations))


# ── 46: what the owner did with an observation (task #17/#18) ─────────────
def _mig_46_learning_observations_decided(conn: sqlite3.Connection) -> None:
    """The two columns that say the owner already dealt with an observation.

    ``lesson_id`` is the lesson the observation became (the owner approved
    it with one click) and ``dismissed_at`` is when the owner threw it away.
    Both are NULL for the observations that are still waiting for a click:
    those are the ones the learning page offers.
    """
    columns = {row[1] for row in conn.execute("PRAGMA table_info(learning_observations)")}
    if not columns:
        return  # no table in this DB (partial install): nothing to do
    if "lesson_id" not in columns:
        conn.execute("ALTER TABLE learning_observations ADD COLUMN lesson_id INTEGER")
    if "dismissed_at" not in columns:
        conn.execute("ALTER TABLE learning_observations ADD COLUMN dismissed_at INTEGER")


MIGRATIONS.append((46, "learning_observations: the owner's decision (lesson or dismissed)",
                    _mig_46_learning_observations_decided))


# ── 47: did the injected rules help? (task #19) ───────────────────────────
def _mig_47_learning_outcomes(conn: sqlite3.Connection) -> None:
    """How the tasks that started with a rule went.

    One row per rule (``kind``: a lesson or an observation) and per task:
    ``outcome`` is ``helpful`` when the task came through and ``neutral``
    when it failed. The same rule is measured again in every task it is in,
    and the verdict of a task replaces the one it had before.

    Only ids and a code: no text of the task, no path, no secret."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS learning_outcomes ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  kind TEXT NOT NULL CHECK (kind IN ('lesson', 'observation')),"
        "  ref_id INTEGER NOT NULL,"
        "  outcome TEXT NOT NULL CHECK (outcome IN ('helpful', 'neutral')),"
        "  session_id INTEGER NOT NULL DEFAULT 0,"
        "  task_id INTEGER NOT NULL DEFAULT 0,"
        "  created_at INTEGER NOT NULL,"
        "  UNIQUE (kind, ref_id, session_id, task_id))"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_learning_outcomes_ref "
                 "ON learning_outcomes(kind, ref_id)")


MIGRATIONS.append((47, "learning_outcomes: did the injected rules help?", _mig_47_learning_outcomes))


# ── 48: the conversations the owner keeps at hand (task #47) ───────────────
def _mig_48_chat_threads_pinned(conn: sqlite3.Connection) -> None:
    """A flag on the chat thread: this conversation is one to keep at hand.

    ``pinned`` is a number (0 or 1) on the row of the thread. The sidebar
    puts the pinned conversations above the rest, so the ones that matter do
    not scroll away with the others.

    Additive and safe: the column is added here and nowhere else, so an old
    database gets it exactly once. The table of the chats is created on
    demand by the chat itself (team_chat._ensure_schema), so a machine that
    has never had a conversation has no table to change — nothing to do.
    """
    columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(chat_threads)")}
    if not columns:
        return  # no chats yet: the table is created the first time one is had
    if "pinned" not in columns:
        conn.execute("ALTER TABLE chat_threads ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0")


MIGRATIONS.append((48, "chat_threads.pinned: the conversations the owner keeps at hand",
                    _mig_48_chat_threads_pinned))


# ── 49: the local Mini-CRM (task #76) ─────────────────────────────────────
def _mig_49_leads(conn: sqlite3.Connection) -> None:
    """The table of the prospects: the local Mini-CRM (/leads).

    One row per lead: who it is, where to find it, how well it fits the ICP
    and where it is in the outreach workflow. The workflow of a lead is
    ``new -> draft_ready -> approved -> sent -> replied``, plus
    ``dismissed`` for the ones that are written off.

    The row keeps the draft of the outreach (``draft_subject`` and
    ``draft_body``) next to the prospect, so the draft can be written, read
    and approved without leaving the machine.

    Additive and safe: the table is created here and nowhere else, so a
    machine that never had a prospect simply gets an empty table.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS leads ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  name TEXT NOT NULL,"
        "  company TEXT DEFAULT '',"
        "  email TEXT DEFAULT '',"
        "  website TEXT DEFAULT '',"
        "  icp_fit TEXT DEFAULT '',"
        "  notes TEXT DEFAULT '',"
        "  draft_subject TEXT DEFAULT '',"
        "  draft_body TEXT DEFAULT '',"
        "  status TEXT NOT NULL DEFAULT 'new',"
        "  source TEXT DEFAULT 'manual',"
        "  created_at INTEGER NOT NULL,"
        "  updated_at INTEGER NOT NULL)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_leads_status ON leads(status, created_at)")


MIGRATIONS.append((49, "leads: the local Mini-CRM (the prospects and their outreach)",
                    _mig_49_leads))


# ── 50: the email connector (task #77) ───────────────────────────────────
def _mig_50_email(conn: sqlite3.Connection) -> None:
    """The account of the owner and the count of what was sent today.

    ``email_settings`` holds one row (id = 1): the SMTP and IMAP hosts, the
    user, the name to send from and the daily limit. It holds nothing
    secret — the password lives in the secrets store (the OS keychain).

    ``email_sends`` holds one row per message that really went out, with the
    day it went out. The daily limit is the number of rows of today, so the
    limit counts what was sent and not what was tried.

    Additive and safe: the tables are created here and nowhere else, so a
    machine that never connected an account simply gets two empty tables.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS email_settings ("
        "  id INTEGER PRIMARY KEY CHECK (id = 1),"
        "  smtp_host TEXT NOT NULL DEFAULT '',"
        "  smtp_port INTEGER NOT NULL DEFAULT 587,"
        "  imap_host TEXT NOT NULL DEFAULT '',"
        "  imap_port INTEGER NOT NULL DEFAULT 993,"
        "  username TEXT NOT NULL DEFAULT '',"
        "  from_name TEXT NOT NULL DEFAULT '',"
        "  daily_limit INTEGER NOT NULL DEFAULT 20,"
        "  updated_at INTEGER NOT NULL DEFAULT 0)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS email_sends ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  day TEXT NOT NULL,"
        "  lead_id INTEGER NOT NULL DEFAULT 0,"
        "  sent_at INTEGER NOT NULL)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_email_sends_day ON email_sends(day)")


MIGRATIONS.append((50, "email_settings/email_sends: the email account and the daily limit",
                    _mig_50_email))


# ── 51: the number a task moves (task #158) ─────────────────────────────
def _mig_51_task_metric(conn: sqlite3.Connection) -> None:
    """``session_tasks.metric`` — the number of the product the task moves.

    The queue of this repository filled itself with work that moved no number
    (forty tasks in a row were "add tests to route X"), because nothing asked
    for one. The task now carries the number it moves: an eval score, the
    share of routes that answer 500, a time. A task that names none is not
    started — the session asks for it and the task goes back to the queue.

    Additive: the column is empty on every task that existed before it, and
    a task with an empty metric is a task that has not been answered yet.
    """
    row = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                       "AND name = 'session_tasks'").fetchone()
    if row is None:
        return   # no sessions tables in this DB (partial install): nothing to do
    cols = [r[1] for r in conn.execute("PRAGMA table_info(session_tasks)")]
    if "metric" not in cols:
        conn.execute("ALTER TABLE session_tasks ADD COLUMN metric TEXT")


MIGRATIONS.append((51, "session_tasks.metric: the number of the product the task moves",
                    _mig_51_task_metric))


# ── 52: the rescue of a task is its own fact (task #167) ─────────────────
def _mig_52_learning_outcomes_rescued(conn: sqlite3.Connection) -> None:
    """``learning_outcomes.rescued`` — the task did not come through on its own.

    The outcome of a task says what the SESSION did with it. A task that
    somebody finished by hand (the owner accepted it, the director committed
    it) is a third thing: the rules that were in it did not carry it. The
    verdict of the session stands and the rescue is written down as its own
    fact, so the report of the rules can say "this one did not help" instead
    of saying 100% forever.

    Additive: the column is 0 on every row that existed before it.

    And the rows the loop measured wrong are repaired: a task whose session
    failed and that was then accepted by hand was counted as a success of the
    rules. It is now what it was — a failure that a hand carried.
    """
    row = conn.execute("SELECT name FROM sqlite_master WHERE type='table' "
                       "AND name='learning_outcomes'").fetchone()
    if row is None:
        return   # no learning tables in this DB (partial install): nothing to do
    cols = [r[1] for r in conn.execute("PRAGMA table_info(learning_outcomes)")]
    if "rescued" not in cols:
        conn.execute("ALTER TABLE learning_outcomes ADD COLUMN rescued INTEGER NOT NULL DEFAULT 0")
    # The rows the loop measured wrong: the session failed and a hand carried
    # the task afterwards. Only when the events say so — never a guess.
    for r in conn.execute("SELECT id, task_id FROM learning_outcomes "
                           "WHERE outcome = 'helpful' AND task_id > 0").fetchall():
        if _carried_by_hand(conn, int(r[1])):
            conn.execute("UPDATE learning_outcomes SET outcome = 'neutral', rescued = 1 "
                         "WHERE id = ?", (int(r[0]),))


def _carried_by_hand(conn: sqlite3.Connection, task_id: int) -> bool:
    """Did somebody finish this task by hand after its session failed?

    The session says how a task ended in its events (``task_status``): the
    last word of the session is what the session did with it. When that word
    is a failure and the owner accepted the task afterwards, the work was
    carried by a hand and not by the rules.
    """
    try:
        events = conn.execute("SELECT kind, payload FROM session_events WHERE task_id = ? "
                              "ORDER BY id", (task_id,)).fetchall()
    except sqlite3.Error:
        return False
    failed_at: int | None = None
    accepted_at: int | None = None
    for i, ev in enumerate(events):
        payload = _event_payload(ev[1])
        status = payload.get("task_status") if isinstance(payload, dict) else None
        if status in ("blocked", "failed"):
            failed_at = i
        elif status in ("done", "needs_review"):
            failed_at = None   # the session carried the task after all
        if str(ev[0] or "") == "task.reviewed" \
                and str(payload.get("decision") or "") == "accept":
            accepted_at = i
    if failed_at is None:
        return False
    if accepted_at is not None and accepted_at > failed_at:
        return True
    # The review of the owner says it in the summary of the task too: the
    # store writes that mark, and the route writes the event above.
    return _accepted_by_the_owner(conn, task_id)


def _accepted_by_the_owner(conn: sqlite3.Connection, task_id: int) -> bool:
    """Did the owner accept this task? The review leaves its mark on it."""
    try:
        row = conn.execute("SELECT result_summary FROM session_tasks WHERE id = ?",
                           (task_id,)).fetchone()
    except sqlite3.Error:
        return False
    return bool(row) and "[accepted by user" in str(row[0] or "")


def _event_payload(raw: Any) -> Any:
    """The payload of an event, as a dict (empty when it is not one)."""
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return {}


MIGRATIONS.append((52, "learning_outcomes.rescued: the task a hand carried",
                    _mig_52_learning_outcomes_rescued))


# ── 53: the jobs of the agent (task #171) ─────────────────────────────────
def _mig_53_agent_jobs(conn: sqlite3.Connection) -> None:
    """The jobs that run the work of an agent on a schedule.

    The scheduler of the app runs seven chores of its own and no work of an
    agent: every session of the loop waits for the director to launch it.
    These tables are the other half — a job says what it runs (a task of the
    queue, or a task it carries itself) and when (a cron), and it starts a
    session the same way the director does.

    Three tables:

    * ``agent_jobs`` — the jobs: their name, their cron, what they run, the
      model they use, their budget and their switch;
    * ``agent_job_runs`` — one row per run: when it ran, why (its schedule,
      the slot it missed, or the person asking), what it moved, what it cost
      and whether it worked;
    * ``agent_job_settings`` — the budget of the app for these jobs: a job
      that launches an agent costs money, and it does not start when the
      budget of the app is spent.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS agent_jobs ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  name TEXT NOT NULL UNIQUE CHECK (length(trim(name)) > 0),"
        # The switch of the person: a job that is off never starts.
        "  enabled INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1)),"
        "  cron TEXT NOT NULL CHECK (length(trim(cron)) > 0),"
        # 'named' — the job carries its own task; 'queue' — the job takes the
        # next task of the queue that names a number of the product.
        "  task_kind TEXT NOT NULL DEFAULT 'named' CHECK (task_kind IN ('named', 'queue')),"
        "  task_title TEXT,"
        "  task_prompt TEXT,"
        # The number of the product the job moves: the rule of the loop.
        "  metric TEXT,"
        "  repo_path TEXT NOT NULL DEFAULT '',"
        "  base_ref TEXT NOT NULL DEFAULT 'main',"
        "  provider TEXT NOT NULL DEFAULT '',"
        "  model TEXT NOT NULL DEFAULT '',"
        # The budget of the job, in cents. A job with no budget does not start.
        "  budget_cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (budget_cost_cents >= 0),"
        "  max_iterations INTEGER NOT NULL DEFAULT 60 CHECK (max_iterations >= 1),"
        "  created_at INTEGER NOT NULL,"
        "  updated_at INTEGER NOT NULL)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS agent_job_runs ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  job_id INTEGER NOT NULL REFERENCES agent_jobs(id) ON DELETE CASCADE,"
        "  job_name TEXT NOT NULL,"
        "  status TEXT NOT NULL CHECK (status IN ('running', 'ok', 'error', 'skipped')),"
        "  error TEXT,"
        # Why it ran: on its schedule, because it missed a slot while the app
        # was closed, or because the person asked for it.
        "  kind TEXT NOT NULL DEFAULT 'scheduled',"
        "  session_id INTEGER,"
        "  task_id INTEGER,"
        "  metric TEXT,"
        # What it moved and what it cost.
        "  summary TEXT,"
        "  cost_cents REAL NOT NULL DEFAULT 0,"
        "  duration_ms INTEGER,"
        "  started INTEGER NOT NULL DEFAULT 0,"
        "  ran_at INTEGER NOT NULL,"
        "  finished_at INTEGER)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ajobs_enabled ON agent_jobs(enabled)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ajobruns_job ON agent_job_runs(job_id, ran_at)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS agent_job_settings ("
        "  key TEXT PRIMARY KEY,"
        "  value TEXT NOT NULL,"
        "  updated_at INTEGER NOT NULL)")


MIGRATIONS.append((53, "agent_jobs: the work of an agent, on a schedule (task #171)",
                    _mig_53_agent_jobs))


# ── 54: the timeline of a rule, and one rule one identity (task #174) ─────
def _mig_54_learning_rule_events(conn: sqlite3.Connection) -> None:
    """What happened to a rule, and the name a rule has.

    Two things, and both are about the same defect: a rule that was
    measured and did not help has to be retired, and to retire it the
    product has to know *which* rule it is.

    * ``learning_rule_events`` is the timeline of a rule: the retirement and
      the undo of the person are events of it, with the numbers that said
      so. A retirement is never a silent ``UPDATE``.
    * the verdicts that were written under the name of an observation move
      to the lesson that observation became: a rule has one name, so the
      report (and the retirement) speak of one rule and not of two.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS learning_rule_events ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  kind TEXT NOT NULL CHECK (kind IN ('lesson', 'observation')),"
        "  ref_id INTEGER NOT NULL,"
        "  event TEXT NOT NULL,"
        "  detail TEXT,"
        "  created_at INTEGER NOT NULL)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_learning_rule_events_ref "
                 "ON learning_rule_events(kind, ref_id, id)")
    _mig_54_one_rule_one_identity(conn)


def _mig_54_one_rule_one_identity(conn: sqlite3.Connection) -> None:
    """The verdict of an observation is the verdict of the lesson it became.

    The rule that came from an observation was measured twice: once under
    the name of the observation and once under the name of the lesson. Both
    rows are the same fact, so the row of the observation moves to the
    lesson. When the lesson already has a verdict for that task, the row of
    the observation is dropped: it is the same fact said twice.
    """
    try:
        pairs = conn.execute("SELECT id, lesson_id FROM learning_observations "
                              "WHERE lesson_id IS NOT NULL").fetchall()
    except sqlite3.Error:
        return   # no learning tables in this DB (partial install): nothing to do
    for oid, lid in pairs:
        rows = conn.execute("SELECT id, session_id, task_id FROM learning_outcomes "
                            "WHERE kind = 'observation' AND ref_id = ?", (int(oid),)).fetchall()
        for rid, sid, tid in rows:
            same = conn.execute("SELECT id FROM learning_outcomes WHERE kind = 'lesson' "
                                "AND ref_id = ? AND session_id = ? AND task_id = ?",
                                (int(lid), int(sid), int(tid))).fetchone()
            if same is not None:
                conn.execute("DELETE FROM learning_outcomes WHERE id = ?", (int(rid),))
                continue
            conn.execute("UPDATE learning_outcomes SET kind = 'lesson', ref_id = ? WHERE id = ?",
                         (int(lid), int(rid)))


MIGRATIONS.append((54, "learning_rule_events: the timeline of a rule, and one rule one identity",
                    _mig_54_learning_rule_events))


def _mig_55_run_ticker(conn: sqlite3.Connection) -> None:
    """Who did the run: the app, the daemon or a script of the machine.

    Two processes can tick the same database (task #175): the thread of the
    app and the daemon that launchd keeps alive, which ticks whether the
    window is open or not. A person has to be able to tell where the work
    came from — a job of the agent that ran at 03:00 was run by the daemon,
    not by an app that was closed — so every run says who ran it.

    The default is the app: a run written before this migration was made by
    the app, because the daemon did not exist yet.
    """
    for table in ("system_job_runs", "agent_job_runs"):
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        if row is None:
            continue    # no table in this DB (partial install): nothing to do
        cols = {r[1] for r in conn.execute("PRAGMA table_info(" + table + ")")}
        if "ticker" not in cols:
            conn.execute("ALTER TABLE " + table + " ADD COLUMN ticker TEXT NOT NULL DEFAULT 'app'")


MIGRATIONS.append((55, "runs: who did them (the app, the daemon or a script)",
                   _mig_55_run_ticker))


# ── 55: the numbers of the loop, kept over time (task #178) ───────────────
def _mig_56_loop_nights(conn: sqlite3.Connection) -> None:
    """The numbers of the loop for every night, so the loop can be measured.

    Every number of the loop was a snapshot: the share of the tasks that came
    through on their own, the number of evals that pass, the rules that are
    active. They were true today and there was no "last month" next to them,
    so nobody could say whether the loop was getting better.

    This table keeps the numbers of every night: one row per night (the day
    the report of the night is about), with the sessions that ran, the tasks
    that closed, the ones a hand had to carry, the rules that were retired,
    the jobs that ran and what the night cost.

    The row of a night is written once (``INSERT OR IGNORE`` in
    ``ops_dashboard/trend.py``): the numbers of a night that is over are not
    rewritten, so a task that was rescued by hand the week before last is
    still a rescue the week before last.

    ``empty`` says that the night had nothing in it — which is not the same
    thing as a night that could not be written (a night that is missing is
    not in the table at all, and the trend says which one is missing).
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS loop_nights ("
        "  night TEXT PRIMARY KEY,"              # the day of the night (YYYY-MM-DD)
        "  sessions_ran INTEGER NOT NULL DEFAULT 0,"
        "  sessions_closed INTEGER NOT NULL DEFAULT 0,"
        "  sessions_failed INTEGER NOT NULL DEFAULT 0,"
        "  tasks_closed INTEGER NOT NULL DEFAULT 0,"
        "  tasks_rescued INTEGER NOT NULL DEFAULT 0,"
        "  tasks_failed INTEGER NOT NULL DEFAULT 0,"
        "  tasks_waiting INTEGER NOT NULL DEFAULT 0,"
        "  rules_retired INTEGER NOT NULL DEFAULT 0,"
        "  rules_measured INTEGER NOT NULL DEFAULT 0,"
        "  jobs_ran INTEGER NOT NULL DEFAULT 0,"
        "  jobs_failed INTEGER NOT NULL DEFAULT 0,"
        "  cost_cents REAL NOT NULL DEFAULT 0,"
        "  empty INTEGER NOT NULL DEFAULT 0,"
        "  created_at INTEGER NOT NULL)")


MIGRATIONS.append((56, "loop_nights: the numbers of the loop, kept night by night",
                    _mig_56_loop_nights))


def _mig_57_money_of_the_day(conn: sqlite3.Connection) -> None:
    """The money of the day, and an index to find it.

    The cap of the app is the cap of the day (task #179): what the loop
    spent today is the sum of the events of today, and the panel asks for
    that sum on every visit. The events are the truth about the money (every
    event of a session carries the cost of its turn), and they are read by
    the day they happened: an index on the day of the event is what makes
    that sum cheap on a database with a long history.
    """
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='session_events'"
    ).fetchone()
    if row is None:
        return    # no sessions in this DB (partial install): nothing to do
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sevents_created "
                 "ON session_events(created_at)")


MIGRATIONS.append((57, "sessions: the money of the day (the cap of the app)",
                   _mig_57_money_of_the_day))




def _mig_58_lessons_can_be_disabled(conn: sqlite3.Connection) -> None:
    """A rule the person turns off is not archived (task #185).

    A rule had four states: ``proposed``, ``active``, ``rejected`` and
    ``archived``. Archiving meant "this rule is done" — the retirement of
    the measurement and the decision of the person. Turning a rule off is
    neither: the person wants it to stop going into the first prompt *for
    now*, and to bring it back with one click, with its history intact.

    SQLite cannot alter a CHECK, so the table is rebuilt with the same shape
    plus ``disabled`` and the rows are copied over. The copy keeps the
    self-reference (``supersedes_id``) out of the way until every row is in
    the new table, so the foreign key is never broken while it is copied.
    Idempotent: if the new value is already accepted, nothing is done.
    """
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='lessons'").fetchone()
    if not row or not row[0]:
        return
    if "'disabled'" in row[0]:
        return
    conn.execute("ALTER TABLE lessons RENAME TO lessons_old")
    conn.execute(
        "CREATE TABLE lessons ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  text TEXT NOT NULL CHECK (length(trim(text)) BETWEEN 1 AND 600),"
        "  scope TEXT NOT NULL DEFAULT 'global' CHECK (scope = 'global' OR scope LIKE 'project:_%' OR scope LIKE 'repo:/%'),"
        "  status TEXT NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed','active','rejected','archived','disabled')),"
        "  source_kind TEXT NOT NULL CHECK (source_kind IN ('feedback','session_review','correction','manual')),"
        "  source_ref TEXT,"
        "  supersedes_id INTEGER REFERENCES lessons(id),"
        "  provider TEXT, model TEXT,"
        "  cost_cents_est REAL NOT NULL DEFAULT 0,"
        "  use_count INTEGER NOT NULL DEFAULT 0,"
        "  last_used_at INTEGER,"
        "  created_at INTEGER NOT NULL,"
        "  reviewed_at INTEGER,"
        "  review_note TEXT,"
        "  updated_at INTEGER NOT NULL)")
    conn.execute(
        "INSERT INTO lessons (id, text, scope, status, source_kind, source_ref,"
        " supersedes_id, provider, model, cost_cents_est, use_count, last_used_at,"
        " created_at, reviewed_at, review_note, updated_at)"
        " SELECT id, text, scope, status, source_kind, source_ref, NULL, provider,"
        " model, cost_cents_est, use_count, last_used_at, created_at, reviewed_at,"
        " review_note, updated_at FROM lessons_old")
    # The versions point at each other: the links are restored when every
    # row of the new table is already there (the foreign key is checked on
    # every write, and the parent is the row itself).
    conn.execute(
        "UPDATE lessons SET supersedes_id = (SELECT o.supersedes_id FROM lessons_old o"
        " WHERE o.id = lessons.id)"
        " WHERE EXISTS (SELECT 1 FROM lessons_old o WHERE o.id = lessons.id"
        " AND o.supersedes_id IS NOT NULL)")
    conn.execute("DROP TABLE lessons_old")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_lessons_active ON lessons(status, scope)")


MIGRATIONS.append((58, "lessons: a rule the person turns off is not archived (task #185)",
                   _mig_58_lessons_can_be_disabled))


def _mig_59_session_messages_steer(conn: sqlite3.Connection) -> None:
    """A steering note is a message of its own kind (task #269).

    The owner can correct the course of a session that is working (the
    OpenClaw advisor, in the sessions page): the note is queued in the
    inbox of the session and the runner reads it at the beginning of the
    next iteration, before anything else the session had planned.

    SQLite cannot alter a CHECK, so the table is rebuilt with the same
    shape plus ``steer`` and the rows are copied over. Idempotent: if the
    kind is already accepted, nothing is done.
    """
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='session_messages'"
    ).fetchone()
    if not row or not row[0]:
        return
    if "'steer'" in row[0]:
        return
    conn.execute("ALTER TABLE session_messages RENAME TO session_messages_old")
    conn.execute(
        "CREATE TABLE session_messages ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  from_session INTEGER REFERENCES agent_sessions(id),"   # NULL = human / system
        "  to_session INTEGER REFERENCES agent_sessions(id),"     # NULL = human / broadcast
        "  task_id INTEGER REFERENCES session_tasks(id),"
        "  kind TEXT NOT NULL CHECK (kind IN "
        "('info','request','handoff','conflict','system','steer')),"
        "  body TEXT NOT NULL,"
        "  created_at INTEGER NOT NULL,"
        "  read_at INTEGER)")
    conn.execute(
        "INSERT INTO session_messages (id, from_session, to_session, task_id, kind, body,"
        " created_at, read_at)"
        " SELECT id, from_session, to_session, task_id, kind, body, created_at, read_at"
        " FROM session_messages_old")
    conn.execute("DROP TABLE session_messages_old")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_smessages_to "
                 "ON session_messages(to_session, read_at, id)")


MIGRATIONS.append((59, "session_messages: a steering note of the owner (task #269)",
                   _mig_59_session_messages_steer))


def _mig_60_skill_workshop(conn: sqlite3.Connection) -> None:
    """The Skill Workshop: the reusable skills of the owner (task #271).

    Two tables, and they are two different things:

    * ``skill_workshop_skills`` — the skills the owner wrote in the
      workshop (name, description, instructions and whether they are on).
      They are the owner's own: they can be edited and deleted.
    * ``skill_workshop_builtin_state`` — what the owner decided about the
      skills that ship with the app. Those skills are read-only (their
      text lives in the package), so the only thing the owner owns about
      them is whether they are on or off. The table keeps that decision.

    Idempotent: both tables are created only when they are not there.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS skill_workshop_skills ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  slug TEXT NOT NULL UNIQUE,"         # 'deploy-checklist', 'my-skill-2'
        "  name TEXT NOT NULL,"
        "  description TEXT NOT NULL DEFAULT '',"
        "  instructions TEXT NOT NULL DEFAULT '',"
        "  enabled INTEGER NOT NULL DEFAULT 1,"
        "  created_at INTEGER NOT NULL,"
        "  updated_at INTEGER NOT NULL)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_skill_workshop_enabled "
                 "ON skill_workshop_skills(enabled)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS skill_workshop_builtin_state ("
        "  skill_id TEXT PRIMARY KEY,"          # 'builtin-cto-code-review'
        "  enabled INTEGER NOT NULL DEFAULT 1,"
        "  updated_at INTEGER NOT NULL)")


MIGRATIONS.append((60, "skill_workshop: the reusable skills of the owner (task #271)",
                   _mig_60_skill_workshop))


def _mig_61_project_workspaces(conn: sqlite3.Connection) -> None:
    """The workspace of a project: its instructions and its memory (task #272).

    One row per project key. Two texts, and they are two different things:

    * ``custom_instructions`` — how the owner wants the agents of this
      project to work (the rules of the project);
    * ``memory_notes`` — what is already known about the project (the
      notes that are said again on every turn).

    The chat reads both of them and puts them in the prompt of the turn
    (see ``ops_dashboard/project_workspace.py``).

    Idempotent: the table is created only when it is not there.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS project_workspaces ("
        "  project_key TEXT PRIMARY KEY,"
        "  custom_instructions TEXT NOT NULL DEFAULT '',"
        "  memory_notes TEXT NOT NULL DEFAULT '',"
        "  updated_at INTEGER NOT NULL)")


MIGRATIONS.append((61, "project_workspaces: the instructions and the memory of a project (task #272)",
                   _mig_61_project_workspaces))


def _mig_62_taskflow_runs(conn: sqlite3.Connection) -> None:
    """The runs of the TaskFlows: the 1-click playbooks of /workflows (#273).

    One row per click of the "Run TaskFlow" button. The row says which
    playbook was run (``template_id``), the project it belongs to (if
    any), the note of the person, the state of the run and the steps that
    were queued. The prompt of the run is kept too: it is what the agents
    of the project are going to do.

    Idempotent: the table is created only when it is not there.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS taskflow_runs ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  template_id TEXT NOT NULL,"
        "  project_key TEXT,"
        "  custom_note TEXT NOT NULL DEFAULT '',"
        "  status TEXT NOT NULL DEFAULT 'queued',"
        "  steps TEXT NOT NULL DEFAULT '[]',"
        "  prompt TEXT NOT NULL DEFAULT '',"
        "  created_at INTEGER NOT NULL)")


MIGRATIONS.append((62, "taskflow_runs: the runs of the 1-click playbooks (task #273)",
                   _mig_62_taskflow_runs))


def _mig_63_connector_sync_history(conn: sqlite3.Connection) -> None:
    """The history of the syncs of the connectors (task #276).

    One row per sync that ran: which connector it was (``slug``), how it
    ended (``status``: ``ok``, ``auth_error`` for a 401/403 or ``error``),
    how many documents it ingested (``docs_count``), how long it took
    (``duration_ms``) and, when it failed, why (``error_code`` and
    ``error_message``).

    No secret is ever written here: the row says how the sync ended, not
    what the connector was asked with. The token stays in the keychain.

    The index is on ``(slug, synced_at DESC)``: the page asks for the last
    sync of each connector, and then for the history of one of them.

    Idempotent: the table is created only when it is not there.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS connector_sync_history ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  slug TEXT NOT NULL,"
        "  status TEXT NOT NULL,"
        "  docs_count INTEGER NOT NULL DEFAULT 0,"
        "  duration_ms INTEGER NOT NULL DEFAULT 0,"
        "  error_code TEXT,"
        "  error_message TEXT,"
        "  synced_at INTEGER NOT NULL)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_connector_sync_history_slug_time "
        "ON connector_sync_history(slug, synced_at DESC)")


MIGRATIONS.append((63, "connector_sync_history: the history of the syncs of the connectors (task #276)",
                   _mig_63_connector_sync_history))


def _mig_64_safety_policy(conn: sqlite3.Connection) -> None:
    """The safety policy of the agents: the tools they may use (task #277).

    One row (``id`` is always 1): the policy is one thing, not a list.
    The row says which preset is in place (``preset``), the seven
    capability flags as a JSON object (``flags``) and the moment it was
    last written (``updated_at``).

    No secret is written here: the row says what the agents may do, not
    what they did.

    Idempotent: the table is created only when it is not there.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS safety_policy ("
        "  id INTEGER PRIMARY KEY CHECK (id = 1),"
        "  preset TEXT NOT NULL DEFAULT 'balanced_builder',"
        "  flags TEXT NOT NULL DEFAULT '{}',"
        "  updated_at INTEGER NOT NULL)")


MIGRATIONS.append((64, "safety_policy: the tool allowlist of the agents (task #277)",
                   _mig_64_safety_policy))


def _mig_65_safety_block_rules(conn: sqlite3.Connection) -> None:
    """The custom block rules of the owner: the fence of /settings (task #282).

    One row (``id`` is always 1): the rules are one thing, not a list.
    The row says the globs of the files the agents may not touch
    (``protected_paths``), the substrings of the commands they may not run
    (``blocked_commands``) and the moment it was last written
    (``updated_at``). Both lists are JSON arrays of strings.

    No secret is written here: the row says what the agents may not do,
    not what they did.

    Idempotent: the table is created only when it is not there.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS safety_block_rules ("
        "  id INTEGER PRIMARY KEY CHECK (id = 1),"
        "  protected_paths TEXT NOT NULL DEFAULT '[]',"
        "  blocked_commands TEXT NOT NULL DEFAULT '[]',"
        "  updated_at INTEGER NOT NULL)")


MIGRATIONS.append((65, "safety_block_rules: the protected paths and the blocked commands (task #282)",
                   _mig_65_safety_block_rules))


def _mig_66_inbound_webhooks(conn: sqlite3.Connection) -> None:
    """The signed inbound webhooks: the doors an external service knocks on (task #283).

    One row per webhook: the name it has in the page (``name``), the
    playbook it runs (``taskflow_id``), the SHA-256 of its secret
    (``secret_hash``) and the reference of the secret in the store of
    secrets of the app (``secret_ref``), whether it is on (``enabled``),
    how many deliveries it had (``hit_count``), when the last one was
    (``last_hit_at``) and when it was written (``created_at``).

    The secret itself is never in here: the database holds its hash and a
    pointer to it, so a copy of the database never opens a door.

    Idempotent: the table is created only when it is not there.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS inbound_webhooks ("
        "  slug TEXT PRIMARY KEY,"
        "  name TEXT NOT NULL,"
        "  taskflow_id TEXT NOT NULL,"
        "  secret_hash TEXT NOT NULL,"
        "  secret_ref TEXT,"
        "  enabled INTEGER NOT NULL DEFAULT 1,"
        "  hit_count INTEGER NOT NULL DEFAULT 0,"
        "  last_hit_at INTEGER,"
        "  created_at INTEGER NOT NULL)")


MIGRATIONS.append((66, "inbound_webhooks: the signed webhooks that start a TaskFlow (task #283)",
                   _mig_66_inbound_webhooks))


def _mig_67_usage_cache_tokens(conn: sqlite3.Connection) -> None:
    """What the prompt cache did, in the usage log (task #284).

    Two columns in ``usage_log``: the tokens the provider served from its
    prompt cache (``cache_read_tokens``) and the ones it kept in it
    (``cache_write_tokens``). A row of the log that says nothing about the
    cache is a row of a call whose provider does not have one.

    Idempotent: a column that is already there is not added again, and a
    database that has no usage log at all is left alone (the schema of the
    app creates the table with the two columns).
    """
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'usage_log'"
    ).fetchone()
    if not exists:
        return
    # The rows of PRAGMA table_info are read by position: the connection of
    # a test (or of a tool) may not be a connection of rows.
    columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(usage_log)")}
    for name in ("cache_read_tokens", "cache_write_tokens"):
        if name not in columns:
            conn.execute("ALTER TABLE usage_log ADD COLUMN " + name
                         + " INTEGER NOT NULL DEFAULT 0")


MIGRATIONS.append((67, "usage_log: the tokens of the prompt cache (task #284)",
                   _mig_67_usage_cache_tokens))


def _mig_68_taskflow_schedules(conn: sqlite3.Connection) -> None:
    """Recurring TaskFlow schedules (task #285).

    Idempotent: the table is created only when it is not there.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS taskflow_schedules ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  template_id TEXT NOT NULL,"
        "  cadence TEXT NOT NULL,"
        "  hour_utc INTEGER NOT NULL DEFAULT 8,"
        "  enabled INTEGER NOT NULL DEFAULT 1,"
        "  project_key TEXT,"
        "  custom_note TEXT NOT NULL DEFAULT '',"
        "  last_run_at INTEGER,"
        "  created_at INTEGER NOT NULL)")


MIGRATIONS.append((68, "taskflow_schedules: recurring TaskFlow schedules (task #285)",
                   _mig_68_taskflow_schedules))


def _mig_69_taskflow_run_lifecycle(conn: sqlite3.Connection) -> None:
    """The lifecycle of a TaskFlow run (task #286).

    A run used to be a record of a click: it said which playbook was
    started and when. Now the background executor works on it, so the run
    also says what happened to it:

    * ``output_summary`` — what the playbook said when it was executed;
    * ``error_message`` — why it could not be executed;
    * ``started_at`` — when the executor took it;
    * ``finished_at`` — when the executor was done with it.

    Idempotent: a column that is already there is not added again, and a
    database without the table of the runs is left alone (the schema of
    the app creates it).
    """
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'taskflow_runs'"
    ).fetchone()
    if not exists:
        return
    # The rows of PRAGMA table_info are read by position: the connection of
    # a test (or of a tool) may not be a connection of rows.
    columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(taskflow_runs)")}
    for name, ddl in (("output_summary", "TEXT"), ("error_message", "TEXT"),
                      ("started_at", "INTEGER"), ("finished_at", "INTEGER")):
        if name not in columns:
            conn.execute("ALTER TABLE taskflow_runs ADD COLUMN " + name + " " + ddl)


MIGRATIONS.append((69, "taskflow_runs: the lifecycle of a run (task #286)",
                   _mig_69_taskflow_run_lifecycle))


def _mig_70_connector_auto_sync(conn: sqlite3.Connection) -> None:
    """The schedule of the automatic sync of the connectors (task #291).

    One row holds everything: how often the connected connectors sync
    themselves (``off``, ``every_15m``, ``hourly``, ``daily``), when the
    last automatic sync happened and how many there have been.

    Idempotent: the table is created only when it is not there, and the
    single row is written only when it is missing.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS connector_auto_sync ("
        "  id INTEGER PRIMARY KEY,"
        "  cadence TEXT NOT NULL DEFAULT 'off',"
        "  last_auto_sync_at INTEGER NOT NULL DEFAULT 0,"
        "  last_auto_sync_count INTEGER NOT NULL DEFAULT 0,"
        "  updated_at INTEGER NOT NULL DEFAULT 0)")
    conn.execute(
        "INSERT OR IGNORE INTO connector_auto_sync "
        "(id, cadence, last_auto_sync_at, last_auto_sync_count, updated_at) "
        "VALUES (1,'off',0,0,0)")


MIGRATIONS.append((70, "connector_auto_sync: the schedule of the automatic sync (task #291)",
                   _mig_70_connector_auto_sync))


def _mig_71_outreach_queue(conn: sqlite3.Connection) -> None:
    """The queue of the outreach (task #294).

    One row per message that waits for its turn to go out: the lead it
    belongs to, the step (1 = the first contact, 2 = the follow-up), the
    state (``queued``, ``sent``, ``failed``, ``cancelled``), when it is
    due, when it went out and why it did not (if it did not).

    Idempotent: the table is created only when it is not there, and the
    index that finds the items that are due only when it is missing too.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS outreach_queue ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  lead_id INTEGER NOT NULL,"
        "  step INTEGER NOT NULL DEFAULT 1,"
        "  status TEXT NOT NULL DEFAULT 'queued',"
        "  scheduled_at INTEGER NOT NULL DEFAULT 0,"
        "  sent_at INTEGER,"
        "  last_error TEXT,"
        "  created_at INTEGER NOT NULL DEFAULT 0,"
        "  updated_at INTEGER NOT NULL DEFAULT 0)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_outreach_queue_status "
        "ON outreach_queue (status, scheduled_at)")


MIGRATIONS.append((71, "outreach_queue: the daily-capped queue of the outreach (task #294)",
                   _mig_71_outreach_queue))


def _mig_72_session_checkpoints(conn: sqlite3.Connection) -> None:
    """The checkpoints of a session (task #298).

    One row per checkpoint: the session it belongs to, the label the
    owner gave it, the base of the session, the ``HEAD`` of its worktree
    when the checkpoint was taken, the patch of the tracked files against
    that ``HEAD``, the content of the untracked files (as a JSON map of
    path to text), how many files the checkpoint holds and when it was
    taken.

    Idempotent: the table is created only when it is not there, and the
    index that finds the checkpoints of a session only when it is
    missing too.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS session_checkpoints ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  session_id INTEGER NOT NULL,"
        "  label TEXT NOT NULL DEFAULT '',"
        "  base_ref TEXT NOT NULL DEFAULT '',"
        "  head_sha TEXT NOT NULL DEFAULT '',"
        "  patch_text TEXT NOT NULL DEFAULT '',"
        "  untracked_json TEXT NOT NULL DEFAULT '{}',"
        "  files_count INTEGER NOT NULL DEFAULT 0,"
        "  created_at INTEGER NOT NULL DEFAULT 0)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_session_checkpoints_session "
        "ON session_checkpoints (session_id, id)")


MIGRATIONS.append((72, "session_checkpoints: the checkpoints of a session (task #298)",
                   _mig_72_session_checkpoints))


def _mig_73_brain_memory_pinned_category(conn: sqlite3.Connection) -> None:
    """The pinned flag and the category of a saved memory (task #299).

    A saved memory can be *pinned*: the pinned ones are the memories the
    owner always wants in the prompt of the brain and of the team chat, and
    they are the ones shown first in the manager of /brain. Every memory
    also carries a category (``preference``, ``fact``, ``rule``, ``goal``,
    ``context``), so the manager can filter them.

    Idempotent: a column is added only when it is not there yet, so
    running the migration again (or on a database that already has the
    columns) never fails.
    """
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='brain_memory'"
    ).fetchone()
    if not row:
        # A database that never had the table (the schema of the app
        # creates it): create it with the two columns of this migration.
        conn.execute(
            "CREATE TABLE IF NOT EXISTS brain_memory ("
            "  key TEXT PRIMARY KEY,"
            "  value TEXT NOT NULL,"
            "  updated_at INTEGER NOT NULL,"
            "  pinned INTEGER NOT NULL DEFAULT 0,"
            "  category TEXT NOT NULL DEFAULT 'fact')")
        return
    columns = {r[1] for r in conn.execute("PRAGMA table_info(brain_memory)")}
    if "pinned" not in columns:
        conn.execute(
            "ALTER TABLE brain_memory ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0")
    if "category" not in columns:
        conn.execute(
            "ALTER TABLE brain_memory ADD COLUMN category TEXT NOT NULL DEFAULT 'fact'")


MIGRATIONS.append((73, "brain_memory: the pinned flag and the category of a memory (task #299)",
                   _mig_73_brain_memory_pinned_category))


def _mig_74_embeddings_table(conn: sqlite3.Connection) -> None:
    """The table of the vectors of the documents (task #302).

    The vectors live in their own table, and the table was created only by
    the indexer of the semantic search — the first time something indexed
    a document. On a **fresh install** nothing has ever been indexed, so
    the table was not there, and the page of the servers
    (``GET /api/servers``) counted the vectors of a table that did not
    exist: the count of the indexed documents was lost and the server
    logged a warning on every visit ("no such table: embeddings").

    The schema of the product is complete from day one now: the table is
    there, empty, and the page of the servers answers "0 of 0" quietly.

    The shape of the table is not written here: it is the one of
    ``embeddings.EXTRA_SCHEMA``, so the two can never drift apart.
    Idempotent: the table is created only when it is not there.
    """
    from .embeddings import EXTRA_SCHEMA

    for statement in EXTRA_SCHEMA.split(";"):
        stmt = statement.strip()
        if stmt:
            conn.execute(stmt)


MIGRATIONS.append((74, "embeddings: the table of the vectors of the documents (task #302)",
                   _mig_74_embeddings_table))



def _mig_75_business_goals(conn: sqlite3.Connection) -> None:
    """The goals of a business: one to three numbers for the week (plan step 5).

    One goal per metric and business (``UNIQUE(project_key, metric)``); the
    metrics are the ones of ``business_goals.METRICS``. Idempotent.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS business_goals ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " project_key TEXT NOT NULL,"
        " metric TEXT NOT NULL,"
        " target INTEGER NOT NULL,"
        " created_at INTEGER NOT NULL,"
        " updated_at INTEGER NOT NULL,"
        " UNIQUE(project_key, metric))"
    )


MIGRATIONS.append((75, "business_goals: the goals of a business for the week (plan step 5)",
                   _mig_75_business_goals))


def _mig_76_goal_tasks(conn: sqlite3.Connection) -> None:
    """The work a business does about a goal it is behind on (plan step 5, 10.2).

    One row per task the plan created: the business, the metric of the goal,
    the role the task is for, the task, and the number of the metric at that
    moment (``start_value``, NULL when it could not be read), so a later pass
    can say whether the number moved. Idempotent.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS goal_tasks ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " project_key TEXT NOT NULL,"
        " metric TEXT NOT NULL,"
        " role TEXT NOT NULL,"
        " task_id INTEGER NOT NULL,"
        " start_value INTEGER,"
        " created_at INTEGER NOT NULL)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_goal_tasks_goal ON goal_tasks(project_key, metric, role)"
    )


MIGRATIONS.append((76, "goal_tasks: the tasks a behind goal turned into (plan step 5)",
                   _mig_76_goal_tasks))


def _mig_77_action_trust(conn: sqlite3.Connection) -> None:
    """How far the owner trusts a write of an agent (plan step 6, 11.1).

    ``connector_actions.requested_by`` says which seat asked for a write (NULL
    = nobody in particular). ``action_trust`` counts, per seat, connector and
    action, the writes the owner confirmed in a row (``streak``); a rejection
    puts it back to 0. ``auto`` is the owner's own switch, off until the owner
    turns it on (11.2). Idempotent.
    """
    cols = {r[1] for r in conn.execute("PRAGMA table_info(connector_actions)").fetchall()}
    # A database without the connector tables (upgraded from before they
    # existed) has no write to say who asked for: there is nothing to alter.
    if cols and "requested_by" not in cols:
        conn.execute("ALTER TABLE connector_actions ADD COLUMN requested_by INTEGER")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS action_trust ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " requested_by INTEGER NOT NULL DEFAULT 0,"
        " connector_id TEXT NOT NULL,"
        " action TEXT NOT NULL,"
        " streak INTEGER NOT NULL DEFAULT 0,"
        " auto INTEGER NOT NULL DEFAULT 0,"
        " last_decision TEXT,"
        " updated_at INTEGER NOT NULL,"
        " UNIQUE(requested_by, connector_id, action))"
    )


MIGRATIONS.append((77, "action_trust: the writes the owner confirmed in a row (plan step 6)",
                   _mig_77_action_trust))


def _mig_78_action_trust_switch(conn: sqlite3.Connection) -> None:
    """The owner's switch for all of it: "nothing goes alone" (plan step 6, 11.2).

    One row (``id = 1``): while ``paused`` is 1, every write waits for the
    owner's confirmation again, whatever the switch of each key says; the
    streaks and the switches are kept. Idempotent.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS action_trust_switch ("
        " id INTEGER PRIMARY KEY CHECK (id = 1),"
        " paused INTEGER NOT NULL DEFAULT 0,"
        " updated_at INTEGER NOT NULL)"
    )


MIGRATIONS.append((78, "action_trust_switch: nothing goes alone, the owner's switch for all (plan step 6)",
                   _mig_78_action_trust_switch))


def _mig_79_nudges(conn: sqlite3.Connection) -> None:
    """What the assistant told the owner on its own (plan step 7, 12.1).

    One row per thing worth telling, by a stable ``key`` (the anomaly of a
    business on its day, a goal in its week, a write by its id, an event by
    its start): a key already kept is never told twice. ``told_at`` is NULL
    while the thing waits for the morning (the owner's night). Idempotent.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS nudges ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " key TEXT NOT NULL UNIQUE,"
        " kind TEXT NOT NULL,"
        " project_key TEXT,"
        " text TEXT NOT NULL,"
        " urgent INTEGER NOT NULL DEFAULT 0,"
        " created_at INTEGER NOT NULL,"
        " told_at INTEGER)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_nudges_told ON nudges(told_at)")


MIGRATIONS.append((79, "nudges: what the assistant told the owner on its own (plan step 7)",
                   _mig_79_nudges))
