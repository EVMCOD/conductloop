"""Tools the brain can invoke (function calling).

Each tool is a function that takes a dict of args and returns a dict.
The brain can call any of these to get live data, not just text from the
retrieved context.

Wire format for LLM providers:
  - Anthropic: tools=[{"name", "description", "input_schema"}]
  - OpenAI:    tools=[{"type": "function", "function": {"name", "description", "parameters"}}]
  - Ollama:    same as OpenAI (newer versions)
"""
from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable
from pathlib import Path as _Path
from typing import Any

from . import db, projects, relpaths, safety_policy
from .indexers import live_urls

log = logging.getLogger(__name__)


def _ok(payload: Any) -> dict:
    return {"ok": True, "result": payload}


def _err(message: str) -> dict:
    return {"ok": False, "error": message}


# ── the safety policy of the machine (task #287) ───────────────────────────
#
# The tools of the Brain are the hands of the agents: they read the vault,
# they write their artifacts, they append to the daily note. The policy of
# /settings says what the agents may do, so every tool asks before it does
# anything: a capability that is closed is a refusal, and a path the owner
# protected is a refusal too. The refusal is a normal answer of the tool
# (the agent reads it and carries on), never a crash.

# The capability each read tool needs. A tool that is not in this table
# needs none: it only looks at what the app already owns.
_READ_CAPABILITY = "read_files"
# The capability the write tools need: they touch the workspace of the
# agents (their artifacts, the daily note, the todos of the person).
_WRITE_CAPABILITY = "write_workspace"

# The tools that only read. Their capability is checked once, here.
_READ_TOOLS = (
    "list_failing_urls",
    "list_url_health",
    "list_open_todos",
    "project_status",
    "vault_search",
    "diff_since_yesterday",
    "recent_documents",
    "business_numbers",
)


def _refuse(capability: str, path: str | None = None) -> str:
    """The reason this action is refused, or ``""`` when it may go on."""
    allowed, reason = safety_policy.check_tool_action(capability=capability, path=path)
    return "" if allowed else reason


# ---- Tool definitions ----

# The flag a write tool refuses to write without. It was checked and never
# offered, so a model learnt of it only from the refusal: an agent that wrote
# its whole deliverable in its last round lost it (2027-01-02).
_CONFIRM = ("Pass true to write: the owner asked for this write (a task you were given counts)."
            " Without it nothing is written.")

TOOLS: list[dict] = [
    {
        "name": "list_failing_urls",
        "description": "Returns URLs that are currently failing (non-2xx) with their status code and latency.",
        "input_schema": {
            "type": "object",
            "properties": {},
            "required": [],
        },
    },
    {
        "name": "list_url_health",
        "description": "Returns the health of all known live URLs (name, URL, status, latency, last check).",
        "input_schema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "description": "Optional project key to filter by (e.g. 'my-project')."},
            },
            "required": [],
        },
    },
    {
        "name": "list_open_todos",
        "description": "Returns open (not-done) TODO items, optionally filtered by project.",
        "input_schema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "description": "Optional project key (e.g. 'my-project')."},
                "limit": {"type": "integer", "description": "Max number of items. Default 20."},
            },
            "required": [],
        },
    },
    {
        "name": "project_status",
        "description": "Returns a status summary for one project: phase, playbook progress, repo count, URL health, mention count, last activity.",
        "input_schema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "description": "Project key (e.g. 'my-project')."},
            },
            "required": ["project"],
        },
    },
    {
        "name": "vault_search",
        "description": "Searches the Obsidian vault + memory for a query string and returns up to N matching documents with title, path, and excerpt.",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query (text)."},
                "limit": {"type": "integer", "description": "Max results. Default 10."},
            },
            "required": ["query"],
        },
    },
    {
        "name": "diff_since_yesterday",
        "description": "Returns the diff between today's snapshot and the previous one: doc count delta, URL changes, TODO open delta, project activity changes.",
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "recent_documents",
        "description": "Returns the most recently modified documents, optionally filtered by source (obsidian, memory, repo, playbook).",
        "input_schema": {
            "type": "object",
            "properties": {
                "source": {"type": "string", "description": "Source filter: obsidian, memory, repo, or playbook."},
                "limit": {"type": "integer", "description": "Max results. Default 10."},
            },
            "required": [],
        },
    },
    {
        "name": "business_numbers",
        "description": (
            "Returns the numbers of one business for the last N days and for the N days before:"
            " GA4 traffic (sessions, users, new users, page views, and sessions by channel),"
            " Google search (clicks, impressions, average position) and payments (how many, and"
            " the amount in cents by currency). Says what is not connected and what the app does"
            " not keep (there is no traffic page by page): never guess those."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "description": "Project key (e.g. 'my-project')."},
                "days": {"type": "integer", "description": "Days in each window, 1 to 28. Default 7."},
            },
            "required": ["project"],
        },
    },
    # ---- WRITE tools (the loop) ----
    {
        "name": "write_artifact",
        "description": (
            "Writes a markdown artifact to the agent-managed folder of the vault "
            "(_agents/<project>/) and indexes it into the knowledge base. "
            "Use this to deliver the result of your task. Returns the new doc_id. "
            "The artifact will appear in search and the graph immediately. "
            "If OPS_REQUIRE_APPROVAL is on, nothing is written: the run ends as "
            "'needs_approval'. Approving it records the decision and does not "
            "write the artifact."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "description": "Project key (e.g. 'my-project'). Required."},
                "title":   {"type": "string", "description": "Artifact title. Used as filename and document title."},
                "markdown": {"type": "string", "description": "Full markdown content of the artifact."},
                "tags":    {"type": "array", "items": {"type": "string"}, "description": "Optional tags to apply."},
                "confirm": {"type": "boolean", "description": _CONFIRM},
            },
            "required": ["project", "title", "markdown"],
        },
    },
    {
        "name": "create_todo",
        "description": "Creates a new user-visible TODO (different from agent tasks). Use for action items you surface to the user.",
        "input_schema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "description": "Optional project key."},
                "text":    {"type": "string", "description": "TODO text. Concise, action-oriented."},
                "priority": {"type": "integer", "description": "0 = normal, 1 = high."},
                "due":     {"type": "string", "description": "Optional day it is due, YYYY-MM-DD, on the calendar of the user (e.g. 'remind me on Friday'). The morning briefing of that day lists it."},
                "confirm": {"type": "boolean", "description": _CONFIRM},
            },
            "required": ["text"],
        },
    },
    {
        "name": "append_to_daily",
        "description": "Appends a section to today's daily note (<vault>/daily/YYYY-MM-DD.md). Useful for 'log this insight' style tasks.",
        "input_schema": {
            "type": "object",
            "properties": {
                "heading": {"type": "string", "description": "Section heading (e.g. '## Agent note')."},
                "text":    {"type": "string", "description": "Body text to append."},
            },
            "required": ["heading", "text"],
        },
    },
]


# ---- Tool implementations ----

def _impl_list_failing_urls(args: dict) -> dict:
    snap = live_urls.latest()
    failing = [u for u in snap if not u["ok"]]
    return _ok(failing)


def _impl_list_url_health(args: dict) -> dict:
    project = args.get("project")
    snap = live_urls.latest()
    if project:
        proj = projects.find_project(project)
        if not proj:
            return _err(f"unknown project: {project}")
        names = set(proj.url_names)
        snap = [u for u in snap if u["name"] in names]
    return _ok(snap)


def _impl_list_open_todos(args: dict) -> dict:
    project = args.get("project")
    limit = int(args.get("limit") or 20)
    rows = db.list_todos(project=project, only_open=True, limit=limit)
    return _ok([dict(r) for r in rows])


def _impl_project_status(args: dict) -> dict:
    project = args.get("project")
    if not project:
        return _err("project is required")
    proj = projects.find_project(project)
    if not proj:
        return _err(f"unknown project: {project}")
    pb = db.get_playbook(proj.key)
    rows = projects.all_projects_summary()
    summary = next((r for r in rows if r["key"] == proj.key), None)
    return _ok({
        "project": proj.name,
        "key": proj.key,
        "phase": pb.get("phase"),
        "playbook_total": sum(1 for e in pb.get("entries", []) if e["entry_kind"] != "phase"),
        "playbook_done": sum(1 for e in pb.get("entries", []) if e["entry_kind"] != "phase" and e["done"]),
        "repos": [r["name"] for r in (summary or {}).get("repos", [])],
        "urls_ok": (summary or {}).get("url_ok", 0),
        "urls_total": (summary or {}).get("url_total", 0),
        "mentions": (summary or {}).get("mention_count", 0),
        "last_activity": (summary or {}).get("last_activity"),
    })


def _impl_vault_search(args: dict) -> dict:
    from .redact import redact_secrets
    q = args.get("query", "")
    if not q:
        return _err("query is required")
    limit = int(args.get("limit") or 10)
    rows = db.search(q, limit=limit)
    # Browser PR 7: web clips are untrusted third-party text; never feed them
    # into the tool loop (it has write tools).
    rows = [r for r in rows if r["source"] != "web"]
    out = []
    for r in rows:
        out.append({
            "source": r["source"],
            # Tool results are fed back to the LLM: never hand it a credential,
            # wherever it sits (filename, H1 or body).
            "title": redact_secrets(str(r["title"] or "")),
            "path": redact_secrets(str(r["path"] or "")),
            "excerpt": redact_secrets((r["excerpt"] or "")[:300]),
        })
    return _ok(out)


def _impl_diff_since_yesterday(args: dict) -> dict:
    from . import snapshots
    return _ok(snapshots.diff())


def _impl_recent_documents(args: dict) -> dict:
    source = args.get("source")
    limit = int(args.get("limit") or 10)
    rows = db.recent(source=source, limit=limit)
    return _ok([dict(r) for r in rows if r["source"] != "web"])  # browser PR 7: see vault_search


# The longest window business_numbers reads: four weeks, and as many before.
_NUMBERS_MAX_DAYS = 28
# The channels GA4 splits the sessions of a day into, as the app keeps them.
_CHANNELS = ("organic", "direct", "referral", "social", "email", "paid")
# What the app does not keep, said to the agent so it does not make it up.
_NO_PAGES = "pages: the app keeps no traffic page by page, only the totals of each day and their channels"


def _impl_business_numbers(args: dict) -> dict:
    """The numbers of one business: its traffic, its Google search and its payments.

    Two windows of ``days`` days: the last one and the one before it, so the
    agent compares them instead of guessing a trend. The windows follow the
    rules of the goals (``business_goals.current_value``), so an agent and the
    goal of its business read the same number: the traffic counts from the UTC
    date ``days`` days ago, the payments from ``days`` times 86400 seconds ago.

    What cannot be read is said in ``missing`` and its block is ``None``: a
    business with no GA4 property, no Search Console site or no payment
    source, and the traffic page by page, which the app never keeps.
    """
    from datetime import UTC, datetime, timedelta

    project = args.get("project") or args.get("project_key")
    if not project:
        return _err("project is required")
    proj = projects.find_project(str(project))
    if not proj:
        return _err(f"unknown project: {project}")
    try:
        days = int(args.get("days") or 7)
    except (TypeError, ValueError):
        return _err("days must be a whole number")
    days = max(1, min(_NUMBERS_MAX_DAYS, days))
    key = proj.key
    now = _now()
    today = datetime.fromtimestamp(now, UTC).date()
    since = (today - timedelta(days=days)).isoformat()
    before = (today - timedelta(days=2 * days)).isoformat()
    # The two windows, as (from, until) with ``until`` left out of the window.
    date_windows = {"last": (since, "9999-12-31"), "previous": (before, since)}
    time_windows = {"last": (now - days * 86400, now + 1),
                    "previous": (now - 2 * days * 86400, now - days * 86400)}
    channel_sums = ", ".join(f"COALESCE(SUM(source_{c}), 0) AS {c}" for c in _CHANNELS)
    missing = [_NO_PAGES]
    out: dict[str, Any] = {"project": proj.name, "key": key, "days": days,
                           "since": since, "previous_since": before,
                           "traffic": None, "search": None, "payments": None}
    with db.get_connection() as conn:
        def connected(table: str) -> bool:
            return conn.execute(f"SELECT 1 FROM {table} WHERE project_key = ? LIMIT 1",
                                (key,)).fetchone() is not None

        if connected("ga_sites"):
            traffic = {}
            for name, (start, end) in date_windows.items():
                row = conn.execute(
                    "SELECT COALESCE(SUM(sessions), 0) AS sessions, COALESCE(SUM(users), 0) AS users,"
                    " COALESCE(SUM(new_users), 0) AS new_users,"
                    " COALESCE(SUM(page_views), 0) AS page_views, " + channel_sums +
                    " FROM ga_metrics_daily WHERE project_key = ? AND date >= ? AND date < ?",
                    (key, start, end),
                ).fetchone()
                channels = {c: int(row[c]) for c in _CHANNELS}
                # GA4 leaves some sessions in no channel: they are counted, so
                # the channels add up to the sessions instead of looking like a gap.
                channels["other"] = max(0, int(row["sessions"]) - sum(channels.values()))
                traffic[name] = {
                    "sessions": int(row["sessions"]), "users": int(row["users"]),
                    "new_users": int(row["new_users"]), "page_views": int(row["page_views"]),
                    "channels": channels,
                }
            out["traffic"] = traffic
        else:
            missing.append("traffic: no GA4 property is connected to this business")

        if connected("gsc_sites"):
            search = {}
            for name, (start, end) in date_windows.items():
                row = conn.execute(
                    "SELECT COALESCE(SUM(clicks), 0) AS clicks, COALESCE(SUM(impressions), 0) AS impressions,"
                    " AVG(position) AS position"
                    " FROM gsc_metrics_daily WHERE project_key = ? AND date >= ? AND date < ?",
                    (key, start, end),
                ).fetchone()
                position = row["position"]
                search[name] = {"clicks": int(row["clicks"]), "impressions": int(row["impressions"]),
                                "position": round(float(position), 1) if position is not None else None}
            out["search"] = search
        else:
            missing.append("search: no Search Console site is connected to this business")

        if connected("revenue_sources"):
            payments = {}
            for name, (start_ts, end_ts) in time_windows.items():
                rows = conn.execute(
                    "SELECT LOWER(COALESCE(currency, '')) AS currency, COUNT(*) AS n,"
                    " COALESCE(SUM(amount_cents), 0) AS cents FROM revenue_events"
                    " WHERE project_key = ? AND event_type = 'payment_succeeded'"
                    " AND occurred_at >= ? AND occurred_at < ? GROUP BY 1 ORDER BY 1",
                    (key, start_ts, end_ts),
                ).fetchall()
                payments[name] = {"count": sum(int(r["n"]) for r in rows),
                                  "cents_by_currency": {str(r["currency"]): int(r["cents"]) for r in rows}}
            out["payments"] = payments
        else:
            missing.append("payments: no payment source is connected to this business")
    out["missing"] = missing
    return _ok(out)


# ---- WRITE tool implementations (the loop) ----

import re
from datetime import date as _date
from datetime import datetime as _datetime
from datetime import time as _dtime


def _agent_vault_root() -> _Path:
    """Where agent artifacts go. Resolved per call so a vault chosen in the app
    applies without a restart."""
    override = os.environ.get("OPS_AGENT_VAULT")
    return _Path(override) if override else db.vault_root() / "_agents"


def _slugify(s: str) -> str:
    s = s.lower().strip()
    s = re.sub(r"[^\w\s-]", "", s, flags=re.UNICODE)
    s = re.sub(r"[\s_]+", "-", s)
    s = re.sub(r"-+", "-", s).strip("-")
    return s[:80] or "artifact"


def _now() -> int:
    return int(time.time())


def _impl_write_artifact(args: dict) -> dict:
    """Write a markdown artifact to vault/_agents/<project>/<slug>-<ts>.md and index it."""
    from . import embeddings  # local import to avoid cycle
    project = (args.get("project") or "").strip().lower()
    title   = (args.get("title")   or "").strip()
    md      = args.get("markdown") or ""
    tags    = args.get("tags") or []

    if not project:  return _err("project is required")
    if not title:    return _err("title is required")
    if not md.strip(): return _err("markdown is empty")
    if len(md) > 200_000:
        return _err(f"markdown too long ({len(md)} chars; max 200000)")

    require_approval = (os.environ.get("OPS_REQUIRE_APPROVAL") or "").lower() in ("1", "true", "yes", "on")
    if require_approval:
        return _ok({
            "staged": True,
            "project": project,
            "title": title,
            "length": len(md),
            "message": (
                "OPS_REQUIRE_APPROVAL is on. Artifact NOT written. "
                "Approving the run records the decision and does not write it to the vault."
            ),
        })

    # Build the file path
    slug = _slugify(title)
    ts = _date.today().isoformat()
    # Add a short timestamp suffix to avoid collisions
    filename = f"{slug}-{ts}.md"
    folder = _agent_vault_root() / project
    path = folder / filename
    if path.exists():
        # Add a numeric suffix until unique
        i = 2
        while True:
            cand = folder / f"{slug}-{ts}-{i}.md"
            if not cand.exists():
                path = cand
                break
            i += 1

    # The policy of the machine first: a closed capability or a protected
    # path is a refusal, and nothing is written (not even the folder).
    reason = _refuse(_WRITE_CAPABILITY, path=str(path))
    if reason:
        return _err(reason)
    folder.mkdir(parents=True, exist_ok=True)

    # Prepend a small frontmatter so the obsidian indexer can pick up project + tags
    frontmatter = (
        f"---\n"
        f"project: {project}\n"
        f"title: {title}\n"
        f"created: {ts}\n"
        f"source: agents\n"
        + (f"tags: [{', '.join(tags)}]\n" if tags else "")
        + "---\n\n"
    )
    final_md = frontmatter + md
    path.write_text(final_md, encoding="utf-8")

    # Index into the documents table
    _vault = db.vault_root()
    # The path of a note of the vault is the same on every platform: the
    # separator is always "/", so the row of a note is the same row
    # everywhere (Windows would write "projects\alex\architecture.md").
    try:
        rel_path = relpaths.relative(path, _vault)
    except ValueError:
        rel_path = relpaths.posix(path)
    try:
        with db.db() as conn:
            # Remove any old doc at the same path (re-write)
            old = conn.execute("SELECT id FROM documents WHERE path = ?", (rel_path,)).fetchone()
            if old:
                conn.execute("DELETE FROM documents WHERE id = ?", (old["id"],))
            cur = conn.execute(
                "INSERT INTO documents (source, path, title, content, mtime, indexed_at) VALUES (?, ?, ?, ?, ?, ?)",
                ("obsidian", rel_path, title, final_md, _now(), _now()),
            )
            doc_id = int(cur.lastrowid or 0)
            # Apply tags
            for t in tags:
                try:
                    conn.execute(
                        "INSERT OR IGNORE INTO doc_tags (doc_id, tag, added_at) VALUES (?, ?, ?)",
                        (doc_id, str(t).lower(), _now()),
                    )
                except Exception: pass
            # Try to embed
            try:
                embeddings.index_document(doc_id, final_md)
            except Exception:
                pass  # embedding is best-effort
    except Exception as e:
        return _err(f"wrote file but failed to index: {e}")

    # Activity feed entry
    try:
        db.add_activity("agent_artifact", f"{project}: {title}", project)
    except Exception: pass

    return _ok({
        "doc_id": doc_id,
        "path": str(path),
        "rel_path": rel_path,
        "size": len(final_md),
        "message": f"Artifact '{title}' written to vault and indexed. It is now searchable and appears in the graph linked to '{project}'.",
    })


def _impl_create_todo(args: dict) -> dict:
    project = args.get("project")
    text = (args.get("text") or "").strip()
    priority = int(args.get("priority") or 0)
    if not text:
        return _err("text is required")
    if len(text) > 500:
        text = text[:500]
    # The day it is due, on the calendar of the person: stored as the start of
    # that LOCAL day, which is what the morning briefing reads.
    due = str(args.get("due") or "").strip()
    due_date: int | None = None
    if due:
        try:
            day = _date.fromisoformat(due)
        except ValueError:
            return _err("due must be a day written as YYYY-MM-DD")
        due_date = int(_datetime.combine(day, _dtime.min).astimezone().timestamp())
    # A todo of the person is a write of the workspace of the app: the
    # policy of the machine decides whether the agents may make one.
    reason = _refuse(_WRITE_CAPABILITY)
    if reason:
        return _err(reason)
    tid = db.add_user_todo(text, project_key=project, priority=priority, due_date=due_date)
    return _ok({"id": tid, "text": text, "project": project, "due": due or None})


def _impl_append_to_daily(args: dict) -> dict:
    heading = (args.get("heading") or "## Note").strip()
    text    = (args.get("text") or "").strip()
    if not text:
        return _err("text is required")
    daily_root = _Path(os.environ.get(
        "OPS_DAILY_VAULT",
        str(db.vault_root() / "daily")
    ))
    today = _date.today().isoformat()
    path = daily_root / f"{today}.md"
    # The policy of the machine first: nothing is written (not even the
    # folder) when the agents may not write or the file is protected.
    reason = _refuse(_WRITE_CAPABILITY, path=str(path))
    if reason:
        return _err(reason)
    daily_root.mkdir(parents=True, exist_ok=True)
    ts_line = f"\n{heading}\n_added {time.strftime('%H:%M')}_\n\n{text}\n"
    if not path.exists():
        path.write_text(f"# {today}\n" + ts_line, encoding="utf-8")
    else:
        with path.open("a", encoding="utf-8") as f:
            f.write(ts_line)
    return _ok({"path": str(path), "appended_chars": len(ts_line)})


IMPL: dict[str, Callable[[dict], dict]] = {
    "list_failing_urls":  _impl_list_failing_urls,
    "list_url_health":    _impl_list_url_health,
    "list_open_todos":    _impl_list_open_todos,
    "project_status":     _impl_project_status,
    "vault_search":       _impl_vault_search,
    "diff_since_yesterday": _impl_diff_since_yesterday,
    "recent_documents":   _impl_recent_documents,
    "business_numbers":   _impl_business_numbers,
    "write_artifact":     _impl_write_artifact,
    "create_todo":        _impl_create_todo,
    "append_to_daily":    _impl_append_to_daily,
}

# Fix #4: explicit allow-list of accepted args per tool. If the LLM passes
# anything outside this set, log a warning (not a hard error — some tools have
# optional kwargs they ignore on purpose). This catches the silent-misuse case
# (e.g. list_open_todos filters by status, model says status=open, but accidentally
# passes status_open as a typo'd key). Bug fixed: 'silent ignore of bad_args'.
# Every argument a tool's schema offers is known here too, or the model gets
# warned for using the schema (tests/test_agent_tools_fit.py keeps them in step).
_KNOWN_ARGS: dict[str, set[str]] = {
    "list_failing_urls":   {"limit"},
    "list_url_health":     {"project"},
    "list_open_todos":     {"project", "project_key", "status", "limit", "since_days"},
    "project_status":      {"project", "project_key"},
    "vault_search":        {"query", "limit", "since_days"},
    "diff_since_yesterday": {"project_key"},
    "recent_documents":    {"source", "limit", "since_days"},
    "business_numbers":    {"project", "project_key", "days"},
    "write_artifact":      {"project", "title", "markdown", "tags", "confirm", "dry_run"},
    "create_todo":         {"text", "project", "priority", "due", "confirm", "dry_run"},
    "append_to_daily":     {"text", "heading", "confirm", "dry_run"},
}

# Fix #6: tools that mutate user data need an explicit confirm flag.
_WRITE_TOOLS: set[str] = {"create_todo", "write_artifact", "append_to_daily"}


def _activate_skill(args: dict) -> dict:
    """L5: progressive disclosure of agentskills.io skills (read only)."""
    from .skills import catalog
    return catalog.activate((args or {}).get("name"))


def _connector_tools() -> list[dict]:
    """The connected connectors' actions, as tools.

    Only connectors the user has connected offer actions, so this list is
    empty in a fresh install and grows as the user connects things. The
    agent can then use the connectors the user set up, instead of the
    user setting them up for the agent to never touch.
    """
    try:
        from . import connector_tools
        return connector_tools.available_tools()
    except Exception:
        # A broken connector must not take the Brain's tools down with it.
        return []


def _browse_tools() -> list[dict]:
    """The ``browse`` tool: agents delegate a task to a visible browser tab.

    Always offered; on non-macOS a call refuses with ``platform_unsupported``.
    A failure importing the module must not take the Brain's tools down.
    """
    try:
        from . import browse_tools
        return browse_tools.available_tools()
    except Exception:
        return []


def _all_tools() -> list[dict]:
    """Static TOOLS + activate_skill + connectors + browse.

    ``activate_skill`` is registered only when the catalog has enabled skills
    (its ``name`` is an enum of those skills). The connector tools are
    registered only for connectors that are actually connected. ``browse`` is
    always registered (macOS runs it; elsewhere it refuses clearly).
    """
    from .skills import catalog
    spec = catalog.tool_spec()
    out = list(TOOLS)
    if spec:
        out.append(spec)
    out.extend(_connector_tools())
    out.extend(_browse_tools())
    return out


def call(name: str, args: dict) -> dict:
    if name == "activate_skill":
        return _activate_skill(args)
    if name == "browse":
        from . import browse_tools
        return browse_tools.call(name, args)
    fn = IMPL.get(name)
    if not fn:
        # A connector tool: ``connector_<id>_<action>``.
        if name.startswith("connector_"):
            from . import connector_tools
            return connector_tools.call(name, args)
        return _err(f"unknown tool: {name}")
    # The policy of the machine decides whether the agents may read at all
    # (the write tools ask again, with the path they touch).
    if name in _READ_TOOLS:
        reason = _refuse(_READ_CAPABILITY)
        if reason:
            return _err(reason)
    # Fix #4: warn about unknown args the LLM may have passed by mistake
    allowed = _KNOWN_ARGS.get(name)
    if allowed is not None and isinstance(args, dict):
        unknown = set(args.keys()) - allowed
        if unknown:
            log.warning(
                "tool %s got unknown args %s (known: %s). Model likely passed "
                "a mis-spelled or unsupported argument.",
                name, sorted(unknown), sorted(allowed),
            )
            # Surface the warning to the caller so it can be observed in audit:
            # we don't hard-fail because some impls accept extra kwargs by design.
    # Fix #6: writes require confirm=true (or dry_run=true)
    if name in _WRITE_TOOLS:
        # append_to_daily is special — it considers any non-empty confirm as yes
        if name == "append_to_daily":
            if not (args.get("confirm") or args.get("dry_run")):
                # Dry-run preview so the model gets a useful response (not blocked
                # completely), but nothing is written.
                preview = {
                    "dry_run": True,
                    "would_write_to": str(_Path(os.environ.get(
                        "OPS_DAILY_VAULT",
                        str(db.vault_root() / "daily")
                    )) / f"{_date.today().isoformat()}.md"),
                    "heading": args.get("heading", "## Note"),
                    "text_length": len((args.get("text") or "").strip()),
                    "instruction": (
                        "Set `confirm: true` to actually write. The user can "
                        "also explicitly authorize this tool call inline."
                    ),
                }
                return _ok(preview)
        # create_todo / write_artifact require explicit confirm too
        elif name in ("create_todo", "write_artifact"):
            if not args.get("confirm"):
                return _err(
                    f"{name} is a write tool. Pass `confirm: true` (or `dry_run: true`) "
                    "to acknowledge the user asked for this write. The user-facing "
                    "ask UI should prompt before invoking."
                )
    try:
        return fn(args)
    except Exception as e:
        log.exception("tool %s crashed", name)
        return _err(f"tool {name} crashed: {e}")


# ---- Provider adapters for tool calling ----

def tools_for_anthropic() -> list[dict]:
    return _all_tools()


def tools_for_openai() -> list[dict]:
    return [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t["description"],
                "parameters": t["input_schema"],
            },
        }
        for t in _all_tools()
    ]


def tools_for_ollama() -> list[dict]:
    return tools_for_openai()
