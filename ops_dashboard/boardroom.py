"""Boardroom API helpers (created 2026-07-01).

Chairman-only control panel for managing the AI C-Suite. Routes registered
in server.py delegate here. Functions are defensive — wrap DB calls in try/except
so a transient issue doesn't 500 the whole inbox.

The context the C-Suite answers with — who the agents work for, the skills
a CEO has, what the other CEOs said, and the prompts that carry it all —
lives in ``boardroom_context.py``; this module re-exports its names, so
every caller that reached for ``boardroom._peers_block`` (or for the rest of
the context) keeps working.

The roles of the C-Suite — what a seat is (persona, autonomy tier,
maturity, tools), the tool catalog, and the statuses a seat is seen in —
live in ``boardroom_roles.py``; this module re-exports those names too.
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any
from urllib.parse import urlparse

from . import boardroom_context, boardroom_roles, db

# The context the C-Suite answers with moved to boardroom_context.py
# (2026-12-02): who the agents work for, the skills a CEO has installed,
# what the other CEOs already answered, and the prompts that carry it all.
# The names are re-exported here, so `boardroom._peers_block` (and the rest
# of them) keeps working.
_owner = boardroom_context.owner
_skills_block = boardroom_context.skills_block
_peer_answers = boardroom_context.peer_answers
_latest_chairman_message = boardroom_context.latest_chairman_message
_peers_block = boardroom_context.peers_block
_static_synthesis = boardroom_context.static_synthesis
_gather_real_analytics = boardroom_context.gather_real_analytics
_HOLDING_CEO_PROMPT = boardroom_context.HOLDING_CEO_PROMPT

# How many peer answers a CEO sees, and how long each one may be.
PEER_ANSWERS_LIMIT = boardroom_context.PEER_ANSWERS_LIMIT
PEER_ANSWER_CHARS = boardroom_context.PEER_ANSWER_CHARS

# The roles of the C-Suite moved to boardroom_roles.py (2026-12-02): the
# shape of a seat (persona, tier, maturity, tools), the catalog of tools it
# may hold, and the statuses it is seen in. The names are re-exported here,
# so `boardroom._badge_for` (and the rest of them) keeps working.
_STATUS_BADGES = boardroom_roles.STATUS_BADGES
_badge_for = boardroom_roles.badge_for
_STATUS_KEYWORDS = boardroom_roles.STATUS_KEYWORDS
_detect_chairman_intent = boardroom_roles.detect_chairman_intent
_TOOL_DEFAULTS_BY_PROJECT = boardroom_roles.TOOL_DEFAULTS_BY_PROJECT
_DEFAULT_TOOLS = boardroom_roles.BASE_TOOLS
_configured_tool_defaults = boardroom_roles.configured_tool_defaults
suggest_tools_for_project = boardroom_roles.suggest_tools_for_project
all_tool_catalog = boardroom_roles.tool_catalog

# --- Authorization --------------------------------------------------------

def _is_chairman_user(user: dict | None) -> bool:
    if not user:
        return False
    # Chairman flag is the source of truth; is_admin is a secondary signal so
    # the test admin user can also experiment locally without a second login.
    if int(user.get("is_chairman") or 0) == 1:
        return True
    if int(user.get("is_admin") or 0) == 1:
        return True
    return False


def require_chairman(user: dict | None) -> tuple[bool, str | None]:
    """Return (ok, error_message). Use at the top of boardroom handlers."""
    if not user:
        return False, "unauthorized"
    if not _is_chairman_user(user):
        return False, "chairman only"
    return True, None


def current_chairman_id() -> int | None:
    """Return chairman_user_id from boardroom_settings, or None."""
    with db.get_connection() as conn:
        row = conn.execute("SELECT chairman_user_id FROM boardroom_settings WHERE id = 1").fetchone()
    return int(row["chairman_user_id"]) if row else None


# --- Inbox ----------------------------------------------------------------

# A reply that is a failure of the provider, not words of the CEO (design
# critique, 2-jan): an older fallback wrote "(configured provider X raised Y:
# ...; falling back)" before the reply, and a reply with no fallback at all
# says "My primary LLM (X) raised Y: ...". The inbox shows it as a state of
# the agent, never as something the CEO said.
_PROVIDER_FAILED = re.compile(
    r"\s*(?:\(configured provider (?P<a>[\w.-]+) raised"
    r"|My primary LLM \((?P<b>[\w.-]+)\) raised)")


# How a provider is written to a person.
_PROVIDER_NAMES = {"minimax": "MiniMax", "openai": "OpenAI", "anthropic": "Anthropic",
                   "ollama": "Ollama", "gemini": "Gemini", "deepseek": "DeepSeek"}


def provider_failure(content: str | None) -> dict | None:
    """The provider and the cause when a message is a provider failure, else None.

    The cause is ``no_credit`` (402, insufficient balance), ``bad_key``
    (401, invalid key) or ``error``.
    """
    found = _PROVIDER_FAILED.match(content or "")
    if not found:
        return None
    text = (content or "").lower()
    if "insufficient_balance" in text or "insufficient balance" in text or "402" in text:
        cause = "no_credit"
    elif "invalid api key" in text or "401" in text:
        cause = "bad_key"
    else:
        cause = "error"
    name = found.group("a") or found.group("b") or ""
    return {"provider": _PROVIDER_NAMES.get(name.lower(), name), "cause": cause}


def inbox() -> dict:
    """Return the chairman's inbox: list of all CEOs (incl. Holding) with last activity."""
    items: list[dict] = []
    with db.get_connection() as conn:
        ceos = conn.execute(
            "SELECT id, name, role, level, capabilities, status, status_detail, "
            "       project_slug, last_active_at "
            "  FROM team_members "
            " WHERE is_ceo = 1 "
            " ORDER BY (level = 'ceo') DESC, level, name COLLATE NOCASE"
        ).fetchall()
        for c in ceos:
            ceo_id = c["id"]
            # Last message preview (may be empty)
            last_msg_row = conn.execute(
                "SELECT role, content, created_at "
                "  FROM ceo_messages WHERE member_id = ? "
                " ORDER BY created_at DESC, id DESC LIMIT 1",
                (ceo_id,),
            ).fetchone()
            last_msg = dict(last_msg_row) if last_msg_row else None
            stored = (c["status"] or "idle").lower()
            shown = boardroom_roles.effective_status(
                stored, c["last_active_at"], last_msg["created_at"] if last_msg else None,
                now=int(time.time()))
            icon, label = _badge_for(shown)
            # Last 24h activity count
            day_ago = int(time.time()) - 86400
            events = conn.execute(
                "SELECT COUNT(*) AS n FROM activity_feed "
                " WHERE created_at >= ? AND summary LIKE ?",
                (day_ago, f"%{c['name']}%"),
            ).fetchone()
            items.append({
                "id": ceo_id,
                "name": c["name"],
                "role": c["role"] or c["level"] or "ceo",
                "level": c["level"],
                "capabilities": c["capabilities"] or "",
                "project_slug": c["project_slug"],
                "status": shown,
                "stored_status": stored,
                "status_label": label,
                "status_icon": icon,
                "status_detail": c["status_detail"],
                "last_active_at": c["last_active_at"],
                "last_message": (
                    _preview(last_msg) if last_msg else None
                ),
                "events_24h": int(events["n"]) if events else 0,
            })
    return {"items": items, "ts": int(time.time())}


def _preview(msg: dict) -> dict:
    """The last message of a CEO as the inbox shows it: 140 characters, or,
    when it is a failure of the provider, no text and the failure."""
    failure = provider_failure(msg["content"])
    return {
        "role": msg["role"],
        "content": "" if failure else (msg["content"] or "")[:140],
        "created_at": msg["created_at"],
        "failure": failure,
    }


def ceo_detail(ceo_id: int) -> dict | None:
    """Return CEO thread: member row + autonomy config + last N messages."""
    with db.get_connection() as conn:
        row = conn.execute(
            "SELECT id, name, role, level, type, capabilities, status, status_detail, "
            "       project_slug, last_active_at, model, notes "
            "  FROM team_members WHERE id = ? AND is_ceo = 1",
            (ceo_id,),
        ).fetchone()
        if not row:
            return None
        autonomy = conn.execute(
            "SELECT default_tier, maturity_stage, per_action, require_chairman "
            "  FROM autonomy_config WHERE member_id = ?",
            (ceo_id,),
        ).fetchone()
        msgs = conn.execute(
            "SELECT id, role, content, created_at, user_id "
            "  FROM ceo_messages WHERE member_id = ? "
            " ORDER BY created_at ASC, id ASC LIMIT 200",
            (ceo_id,),
        ).fetchall()
    out = dict(row)
    out["autonomy"] = dict(autonomy) if autonomy else {
        "default_tier": boardroom_roles.DEFAULT_TIER,
        "maturity_stage": boardroom_roles.DEFAULT_MATURITY,
        "per_action": "{}",
        "require_chairman": 0,
    }
    out["messages"] = [dict(m) for m in msgs]
    if autonomy and isinstance(autonomy["per_action"], str):
        try:
            out["autonomy"]["per_action_obj"] = json.loads(autonomy["per_action"])
        except Exception:
            out["autonomy"]["per_action_obj"] = {}
    return out


def append_ceo_message(member_id: int, user_id: int | None, role: str, content: str) -> dict:
    """Append a message to a CEO's thread. Returns the saved row.
    If role='chairman' and the content contains a status-pivot keyword
    ('approval', 'wait for you', 'go ahead', etc.), the CEO's status field
    is updated automatically so the Inbox badge reflects reality without
    requiring the chairman to click anything."""
    if role not in ("chairman", "ceo", "system"):
        role = "system"
    now = int(time.time())
    status_pivot = None if role != "chairman" else _detect_chairman_intent(content)
    old_status = None
    new_status = None
    member_name = None
    with db.get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO ceo_messages (member_id, user_id, role, content, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (member_id, user_id, role, content, now),
        )
        # Read old status BEFORE updating so we can detect the transition.
        pre = conn.execute(
            "SELECT status, name FROM team_members WHERE id = ?", (member_id,)
        ).fetchone()
        old_status = (pre["status"] if pre else None) or "idle"
        member_name = (pre["name"] if pre else None) or f"#{member_id}"
        # Bump the CEO's last_active_at so the inbox badge reflects activity.
        # If status_pivot was detected, override the status field.
        if status_pivot:
            conn.execute(
                "UPDATE team_members SET last_active_at = ?, status = ?, status_detail = ? WHERE id = ?",
                (now, status_pivot["status"], status_pivot["detail"][:200], member_id),
            )
            new_status = status_pivot["status"]
        else:
            conn.execute(
                "UPDATE team_members SET last_active_at = ?, status = CASE WHEN status = 'idle' THEN 'working' ELSE status END "
                "WHERE id = ?",
                (now, member_id),
            )
            # Re-read to capture the post-update status
            post = conn.execute(
                "SELECT status FROM team_members WHERE id = ?", (member_id,)
            ).fetchone()
            new_status = (post["status"] if post else None) or "idle"
        conn.commit()
        msg_id = cur.lastrowid
        row = conn.execute(
            "SELECT id, member_id, user_id, role, content, created_at FROM ceo_messages WHERE id = ?",
            (msg_id,),
        ).fetchone()
    # Out-of-band: notify Discord bridge on status transitions. Wrapped so
    # a broken bridge never breaks the message persist path.
    if role == "chairman" and new_status != old_status:
        try:
            from . import discord_bridge
            discord_bridge.broadcast_status_change(member_id, old_status, new_status, member_name)
        except Exception:
            pass
    return dict(row) if row else {}


# CEO auto-reply (background task). After chairman posts a message, a daemon
# thread invokes the LLM with the CEO's persona + recent thread and persists
# the response back to ceo_messages. Mock provider returns a canned line so
# the UI flow works without a BYOK key.


def generate_ceo_reply(member_id: int, trigger_msg_id: int | None = None) -> dict | None:
    """Synthesize a CEO reply. Called as background task. Returns the saved
    row (None on failure). Marks the CEO's status as 'working' / 'replied'."""
    try:
        ceo = ceo_detail(member_id)
        if not ceo:
            return None
        ceo_name = ceo.get("name") or "CEO"
        project = ceo.get("project_slug") or ""
        persona = ceo.get("capabilities") or "experienced CEO"
        autonomy = ceo.get("autonomy", {})
        thread = ceo.get("messages", [])[-12:]  # last 12 turns
        tier = autonomy.get("default_tier") or boardroom_roles.DEFAULT_TIER

        system_prompt = boardroom_context.ceo_reply_prompt(
            ceo_name=ceo_name,
            project=project,
            persona=persona,
            tier=tier,
            skills=_skills_block(member_id, _latest_chairman_message(thread)),
        )
        # What the other CEOs on this project already answered (L7b).
        peers_block = _peers_block(member_id, project)
        # Add minimal real-analytics block (per-project only, not global)
        analytics_block = ""
        try:
            with db.get_connection() as conn:
                rev = conn.execute(
                    "SELECT COUNT(*) AS n, COALESCE(SUM(amount_cents), 0) AS total "
                    "  FROM revenue_events "
                    " WHERE event_type = 'payment_succeeded' AND occurred_at >= ? AND project_key = ?",
                    (int(time.time()) - 7 * 86400, project or ""),
                ).fetchone()
                urldiff = conn.execute(
                    "SELECT COUNT(*) AS ok FROM live_urls WHERE ok = 1"
                ).fetchone()
                analytics_block = (
                    f"\nREAL ANALYTICS (last 7d):\n"
                    f"- {project or 'this project'}: {int(rev['n'] or 0)} payment events, "
                    f"{(int(rev['total'] or 0) / 100.0):.2f} USD\n"
                    f"- Live URLs health: {int(urldiff['ok'] or 0)} up (across all monitored sites)\n"
                )
        except Exception:
            pass
        user_prompt = boardroom_context.conversation_prompt(
            ceo_name, thread, peers=peers_block, analytics=analytics_block)

        # LLM call (or graceful fallback chain: configured provider → ollama → mock → canned)
        reply_text = None
        provider_name = None
        try:
            from . import brain
            configured = brain.resolve_provider()
            # Try the configured provider first. If it fails with a transient
            # error (auth, network, 5xx), fall through to ollama if available,
            # else to a canned line. Never silent-fail to a static line on
            # the first attempt — surface that the configured provider raised
            # but continue with whatever fallback succeeds.
            try:
                if configured.name == "mock":
                    reply_text = (
                        f"Noted. Acting within Tier {tier} authority. I'll follow up when I have something concrete."
                    )
                    provider_name = "mock"
                else:
                    # The agent may reach the connectors the user connected
                    # (L8b). The prompt says what it has; the tool results
                    # come back as data, and a write waits for the user.
                    reply_text, _used = brain.ask_with_connector_tools(
                        configured, system_prompt, [{"role": "user", "content": user_prompt}],
                        requested_by=member_id)
                    provider_name = configured.name
            except Exception as e_first:
                # Try ollama as a graceful fallback so the CEO doesn't go silent.
                # We intentionally do NOT prepend the provider error to the reply
                # text — the chairman sees provider_name via the UI badge, and the
                # raw text should read like a real CEO reply. (This mirrors the
                # Holding CEO synthesis fallback at the top of this file.)
                try:
                    fallback = brain.resolve_provider(name="ollama")
                    reply_text = fallback.ask(system_prompt, [{"role": "user", "content": user_prompt}])
                    # Label the fallback cause so the UI can surface it (insufficient
                    # balance vs invalid key vs unknown), matching the Holding CEO
                    # synthesis pattern.
                    e_str = str(e_first).lower() if isinstance(e_first, Exception) else ""
                    if "insufficient balance" in e_str or "402" in e_str:
                        cause = f"{configured.name}_insufficient_balance_402"
                    elif "invalid api key" in e_str or "401" in e_str:
                        cause = f"{configured.name}_invalid_key_401"
                    else:
                        cause = f"{configured.name}_{type(e_first).__name__}"
                    provider_name = f"ollama-from-{cause}"
                except Exception as e_fb:
                    # No fallback available either — short, honest error reply
                    reply_text = (
                        f"My primary LLM ({configured.name}) raised "
                        f"{type(e_first).__name__}: {str(e_first)[:60]}; "
                        f"the local fallback also failed ({type(e_fb).__name__}). "
                        f"Set BRAIN_PROVIDER=ollama or restore the {configured.name} key."
                    )
                    provider_name = f"error:{type(e_first).__name__}+{type(e_fb).__name__}"
        except Exception:
            reply_text = f"No LLM provider configured. Standing by (Tier {tier})."
            provider_name = "fallback"

        if not reply_text or len(reply_text.strip()) < 2:
            reply_text = "No reply available right now. Ping me again later."

        clean = reply_text.strip()
        # Don't reply-to-self loops: if the LLM asked a question, persist it as
        # a ceo message; the chairman sees it next refresh / via SSE.
        msg = append_ceo_message(member_id, None, "ceo", clean)
        # Update CEO status: working + replied
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE team_members SET status = ?, status_detail = ?, last_active_at = ? WHERE id = ?",
                ("working", f"replied via {provider_name or 'provider'}", int(time.time()), member_id),
            )
            conn.commit()
        # Auto-publish to bound channels (telegram / discord). Best-effort;
        # never raise — a misconfigured webhook should never block the reply.
        try:
            from . import ceo_channels as _channels
            publish = _channels.publish_outbound(member_id, clean)
            # Attach the publish summary to the message so the chairman can see
            # which channels got it (visible in the thread view).
            if publish.get("deliveries"):
                parts = []
                for d in publish["deliveries"]:
                    status = "OK" if d["ok"] else str(d.get("error") or "error")
                    parts.append(f"{d['platform']}={d['target_id']}:{status}")
                summary = ", ".join(parts)
                append_ceo_message(
                    member_id, None, "system",
                    f"(auto-published to {len(publish['deliveries'])} channel(s): {summary})"
                )
        except Exception:
            pass
        return msg
    except Exception as e:
        # Always log a system row so the chairman sees the failure
        try:
            append_ceo_message(member_id, None, "system", f"(ceo reply crashed: {type(e).__name__}: {str(e)[:120]})")
        except Exception:
            pass
        return None


def spawn_ceo_reply(member_id: int, trigger_msg_id: int | None = None) -> bool:
    """Spawn a background thread that generates the CEO reply. Returns True
    on success. Failures are logged to ceo_messages as system rows."""
    import threading
    def run():
        try:
            generate_ceo_reply(member_id, trigger_msg_id)
        except Exception:
            pass
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return True


# --- Wizard: create a new CEO --------------------------------------------

def create_ceo(
    *,
    name: str,
    project_slug: str | None,
    persona_summary: str,
    tier: int = 2,
    maturity: str = "traction",
    tools: list[str] | None = None,
    chairman_user_id: int | None = None,
) -> dict:
    """Persist a new team_member as CEO + autonomy_config + decision audit row."""
    if not name or not name.strip():
        raise ValueError("name is required")
    name = name.strip()
    # The shape of the seat — who it is, how far it may act, what it holds —
    # is decided in boardroom_roles.py, so the wizard and the endpoint cannot
    # disagree about it.
    seat = boardroom_roles.seat_template(
        persona=persona_summary, tier=tier, maturity=maturity, tools=tools)
    persona_summary = seat["persona"]
    tier = seat["tier"]
    maturity = seat["maturity"]
    tools = seat["tools"]
    now = int(time.time())

    # The chairman's team owns new CEOs.
    with db.get_connection() as conn:
        team_id = _chairman_team_id(conn)
        if team_id is None:
            raise ValueError("no teams table seed found")

        # Avoid name collisions; suffix ` (n)` if needed
        final_name = name
        n = 2
        while conn.execute("SELECT 1 FROM team_members WHERE name = ?", (final_name,)).fetchone():
            final_name = f"{name} ({n})"
            n += 1

        cur = conn.execute(
            "INSERT INTO team_members "
            "(team_id, name, role, type, level, capabilities, model, notes, "
            " created_at, updated_at, is_ceo, status, status_detail, project_slug, last_active_at) "
            "VALUES (?, ?, 'ceo', 'ai_agent', 'ceo', ?, 'minimax-portal/MiniMax-M3', ?, ?, ?, 1, 'idle', ?, ?, ?)",
            (
                team_id,
                final_name,
                persona_summary,
                boardroom_roles.seat_notes(persona_summary, time.strftime('%Y-%m-%d')),
                now, now,
                seat["status_detail"],
                project_slug,
                now,
            ),
        )
        ceo_id = cur.lastrowid
        conn.execute(
            "INSERT INTO autonomy_config "
            "(member_id, default_tier, maturity_stage, per_action, require_chairman, updated_at) "
            "VALUES (?, ?, ?, ?, 0, ?)",
            (ceo_id, tier, maturity, json.dumps({t: 1 for t in tools}), now),
        )
        # Audit log row
        if chairman_user_id is None:
            chairman_user_id = current_chairman_id()
        if chairman_user_id is not None:
            conn.execute(
                "INSERT INTO boardroom_decisions "
                "(user_id, member_id, kind, title, body, created_at) "
                "VALUES (?, ?, 'ceo_created', ?, ?, ?)",
                (
                    chairman_user_id,
                    ceo_id,
                    boardroom_roles.seat_audit_title(final_name),
                    json.dumps({
                        "project_slug": project_slug,
                        "tier": tier,
                        "maturity": maturity,
                        "tools_count": len(tools),
                        "persona": persona_summary[:280],
                    }, ensure_ascii=False),
                    now,
                ),
            )
        conn.commit()
        row = conn.execute(
            "SELECT id, name, role, level, status, project_slug, last_active_at "
            "  FROM team_members WHERE id = ?",
            (ceo_id,),
        ).fetchone()
    return dict(row) if row else {"id": ceo_id, "name": final_name}


# --- Autonomy config ------------------------------------------------------

def get_autonomy(member_id: int) -> dict | None:
    with db.get_connection() as conn:
        m = conn.execute("SELECT id, name FROM team_members WHERE id = ? AND is_ceo = 1", (member_id,)).fetchone()
        if not m:
            return None
        a = conn.execute(
            "SELECT default_tier, maturity_stage, per_action, require_chairman "
            "  FROM autonomy_config WHERE member_id = ?",
            (member_id,),
        ).fetchone()
    out = dict(m)
    out["autonomy"] = dict(a) if a else {
        "default_tier": boardroom_roles.DEFAULT_TIER,
        "maturity_stage": boardroom_roles.DEFAULT_MATURITY,
        "per_action": "{}",
        "require_chairman": 0,
    }
    try:
        out["autonomy"]["per_action_obj"] = json.loads(out["autonomy"]["per_action"])
    except Exception:
        out["autonomy"]["per_action_obj"] = {}
    return out


# --- Daily Recap ----------------------------------------------------------

def recap() -> dict:
    """Daily Recap payload. Phase 1: pure DB rollup.
    Phase 2 (v1.0): embed synthesis via recap_synthesis()."""
    payload = _recap_payload()
    payload["synthesis"] = recap_synthesis(payload)
    return payload


def _recap_payload() -> dict:
    with db.get_connection() as conn:
        ceos = conn.execute(
            "SELECT id, name, role, level, status, status_detail, last_active_at, project_slug, "
            "       (SELECT MAX(cm.created_at) FROM ceo_messages cm "
            "         WHERE cm.member_id = team_members.id) AS last_msg_at "
            "  FROM team_members WHERE is_ceo = 1 ORDER BY name"
        ).fetchall()
        recent_msgs = conn.execute(
            "SELECT cm.member_id, cm.role, cm.content, cm.created_at, tm.name AS ceo_name "
            "  FROM ceo_messages cm LEFT JOIN team_members tm ON tm.id = cm.member_id "
            " WHERE cm.created_at >= ? ORDER BY cm.created_at DESC LIMIT 12",
            (int(time.time()) - 86400 * 7,),
        ).fetchall()
        projects = conn.execute(
            "SELECT id, name, key FROM teams WHERE id NOT IN (SELECT DISTINCT team_id FROM team_members WHERE is_ceo=1) "
            "ORDER BY name LIMIT 30"
        ).fetchall()
    # The anomalies the detector found: the daily recap must carry them, or a
    # drop of traffic never reaches the Boardroom.
    try:
        from .indexers import anomalies as _anom
        found = _anom.detect_recent_anomalies().get("anomalies") or []
        recap_anomalies = [
            {"kind": a.get("kind"), "severity": a.get("severity"),
             "project": a.get("project"), "message": a.get("message")}
            for a in found if a.get("severity") in ("high", "medium")
        ][:10]
    except Exception:  # noqa: BLE001 - the recap must load even if the detector fails
        recap_anomalies = []
    now = int(time.time())
    recap_ceos = []
    for c in ceos:
        row = dict(c)
        row["stored_status"] = (row.get("status") or "idle").lower()
        row["status"] = boardroom_roles.effective_status(
            row["stored_status"], row.get("last_active_at"), row.get("last_msg_at"), now=now)
        recap_ceos.append(row)
    return {
        "generated_at": int(time.time()),
        "ceos": recap_ceos,
        "recent_messages": [dict(m) for m in recent_msgs],
        "projects": [dict(p) for p in projects],
        "kpi_rollup": [],
        "anomalies": recap_anomalies,
    }


# The Holding-CEO synthesis runs on the HTTP request thread. A slow provider
# (a local Ollama model can generate for up to 120s) would otherwise make the
# /api/boardroom/recap request spin. Cap the LLM call at a wall-clock deadline
# and fall back to the static synthesis when it's exceeded.
_RECAP_LLM_TIMEOUT = float(os.environ.get("RECAP_LLM_TIMEOUT", "25"))


def _ask_with_deadline(provider, system: str, messages: list[dict], seconds: float) -> str:
    """Run ``provider.ask()`` under a wall-clock deadline. Raises ``TimeoutError``
    if it exceeds ``seconds``. The abandoned worker thread is not joined (we
    shut the executor down without waiting), so it ends on its own when the
    underlying HTTP call returns or hits the provider's own timeout."""
    import concurrent.futures as _cf
    ex = _cf.ThreadPoolExecutor(max_workers=1)
    fut = ex.submit(provider.ask, system, messages)
    try:
        return fut.result(timeout=seconds)
    except _cf.TimeoutError as e:
        raise TimeoutError(f"{getattr(provider, 'name', 'llm')} exceeded {seconds:.0f}s deadline") from e
    finally:
        ex.shutdown(wait=False)


def recap_synthesis(payload: dict | None = None, *, force: bool = False, ttl_seconds: int = 6 * 3600) -> dict:
    """Holding CEO synthesis with cache. Falls back to static if LLM unavailable.

    Returns: {text, source, provider, model, generated_at, cached, expires_at}.
    """
    if payload is None:
        payload = _recap_payload()
    # Stable hash of the input so we can invalidate on data drift
    payload_compact = {
        "ceos": payload.get("ceos", [])[:50],
        "recent_messages": payload.get("recent_messages", [])[:12],
        "projects": payload.get("projects", [])[:30],
        "anomalies": payload.get("anomalies", [])[:10],
    }
    payload_str = json.dumps(payload_compact, sort_keys=True, default=str)
    import hashlib
    payload_hash = hashlib.sha256(payload_str.encode()).hexdigest()[:32]
    now = int(time.time())

    # Try cache first
    if not force:
        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT id, synthesis, source, provider, model, generated_at, expires_at "
                "  FROM recap_cache "
                " WHERE kind = 'daily' AND payload_hash = ? AND expires_at > ? "
                " ORDER BY generated_at DESC LIMIT 1",
                (payload_hash, now),
            ).fetchone()
        if row:
            return {
                "text": row["synthesis"],
                "source": row["source"],
                "provider": row["provider"],
                "model": row["model"],
                "generated_at": row["generated_at"],
                "cached": True,
                "expires_at": row["expires_at"],
            }

    # Try LLM synthesis
    synthesis_text = None
    source = "static"
    provider_name = None
    model_name = None
    try:
        from . import brain  # lazy import (brain pulls providers on demand)
        configured = brain.resolve_provider()
        provider_name = configured.name
        if configured.name == "mock":
            # No real key configured → static
            synthesis_text = _static_synthesis(payload)
            source = "static"
        else:
            # Build a tight, structured digest. NO fabricated data.
            ceos = payload.get("ceos", [])
            blocked = sorted({c['name']: c for c in ceos if (c.get('status') or '').lower() == 'blocked'}.values(), key=lambda x: x['name'])
            waiting = sorted({c['name']: c for c in ceos if (c.get('status') or '').lower() == 'waiting'}.values(), key=lambda x: x['name'])
            idle = sorted({c['name']: c for c in ceos if (c.get('status') or '').lower() == 'idle'}.values(), key=lambda x: x['name'])
            msgs = payload.get("recent_messages", [])[:8]
            projects = payload.get("projects", [])
            digest = (
                "STRUCTURED DATA (use exactly this — do NOT invent):\n\n"
                f"CEOs total: {len(ceos)}\n"
                f"  Blocked ({len(blocked)}): {[(c['name'], c.get('status_detail') or '') for c in blocked]}\n"
                f"  Waiting ({len(waiting)}): {[(c['name'], c.get('status_detail') or '') for c in waiting]}\n"
                f"  Idle ({len(idle)}): {[c['name'] for c in idle[:10]]}\n"
                f"Recent messages (7d, newest first): {len(msgs)}\n"
            )
            for m in msgs:
                digest += f"  - [{m.get('ceo_name', '?')}] {m.get('role', '?')}: {(m.get('content') or '')[:140]}\n"
            digest += f"\nProjects on file: {len(projects)}\n"
            for p in projects[:8]:
                digest += f"  - {p.get('name')} ({p.get('key')})\n"
            recap_anoms = payload.get("anomalies", [])[:10]
            digest += f"\nAnomalies found by the detector: {len(recap_anoms)}\n"
            for a in recap_anoms:
                digest += f"  - [{a.get('severity')}] {a.get('message')}\n"
            # Live analytics from revenue + GA so the brief cites real numbers
            real_analytics = _gather_real_analytics()
            digest += "\n--- LIVE ANALYTICS (use these exact numbers, don't invent) ---\n"
            digest += real_analytics + "\n"
            digest += "\nNow write the brief following the rules in the system prompt."
            # Graceful fallback chain: configured → ollama → static
            answer = None
            fallback_used = None
            primary_err_label = None
            fallback_used = None
            try:
                answer = _ask_with_deadline(
                    configured,
                    _HOLDING_CEO_PROMPT.replace("{owner}", _owner()),
                    [{"role": "user", "content": digest}],
                    _RECAP_LLM_TIMEOUT,
                )
                if not answer or not str(answer).strip():
                    raise RuntimeError(f"{configured.name} returned empty answer")
            except Exception as e_first:
                # Classify the primary provider failure so the chairman can
                # tell apart 'insufficient balance' from 'invalid key' from
                # 'no auth header'. We keep this label even when the fallback
                # succeeds, so the UI can surface the real underlying cause.
                e_str = str(e_first).lower() if isinstance(e_first, Exception) else ""
                if "insufficient balance" in e_str or "402" in e_str:
                    primary_err_label = "minimax_insufficient_balance_402"
                elif "invalid api key" in e_str or "401" in e_str:
                    primary_err_label = "minimax_invalid_key_401"
                elif "1004" in e_str:
                    primary_err_label = "minimax_no_auth_header_1004"
                else:
                    primary_err_label = f"minimax_{type(e_first).__name__}"
                # On a timeout, skip the local retry: a slow model won't get
                # faster, so go straight to static. Only retry ollama for real
                # provider errors (auth / balance / network).
                if not isinstance(e_first, TimeoutError):
                    try:
                        fb = brain.resolve_provider(name="ollama")
                        answer = _ask_with_deadline(
                            fb,
                            _HOLDING_CEO_PROMPT.replace("{owner}", _owner()),
                            [{"role": "user", "content": digest}],
                            min(_RECAP_LLM_TIMEOUT, 15),
                        )
                        fallback_used = "ollama"
                    except Exception:
                        pass
                if answer is None:
                    provider_name = primary_err_label
                    raise  # let outer except handle static
            if fallback_used and primary_err_label:
                provider_name = f"{fallback_used}-from-{primary_err_label}"
            elif fallback_used:
                provider_name = f"{fallback_used}-fallback"
            if answer and len(answer.strip()) > 20:
                synthesis_text = answer.strip()
                source = "llm"
                # Try to get model name from config
                try:
                    cfg = brain.get_config()
                    model_name = cfg.get("models", {}).get(provider_name) if isinstance(cfg, dict) else None
                except Exception:
                    pass
    except Exception as e:
        # LLM unavailable — static fallback
        synthesis_text = _static_synthesis(payload)
        source = "static"
        provider_name = f"fallback:{type(e).__name__}"
        # Surface the actual error so we don't hide transient conditions
        # (auth errors, balance errors, etc.) behind a generic 'fallback:' label.
        if isinstance(e, Exception) and "insufficient balance" in str(e).lower():
            provider_name = "minimax_insufficient_balance_402"
        elif isinstance(e, Exception) and "invalid api key" in str(e).lower():
            provider_name = "minimax_invalid_key_401"
        elif isinstance(e, Exception) and "1004" in str(e):
            provider_name = "minimax_no_auth_header_1004"

    if synthesis_text is None or not synthesis_text.strip():
        synthesis_text = _static_synthesis(payload)
        source = "static"

    expires_at = now + ttl_seconds
    # Persist to cache
    try:
        with db.get_connection() as conn:
            conn.execute(
                "INSERT INTO recap_cache (kind, payload_hash, payload, synthesis, source, provider, model, generated_at, expires_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "daily",
                    payload_hash,
                    payload_str,
                    synthesis_text,
                    source,
                    provider_name,
                    model_name,
                    now,
                    expires_at,
                ),
            )
            conn.commit()
    except Exception:
        pass

    return {
        "text": synthesis_text,
        "source": source,
        "provider": provider_name,
        "model": model_name,
        "generated_at": now,
        "cached": False,
        "expires_at": expires_at,
    }


# --- Vault (decisions log): directory + portfolio + vault facets ---

def vault_feed(limit: int = 50, kind: str | None = None, member_id: int | None = None, since: int | None = None) -> list[dict]:
    """Filterable vault feed. All filters optional; combined with AND."""
    where = []
    # The arguments of the query are not all text (the ids and the limit are
    # numbers): without the annotation the list was a list of strings and the
    # numbers did not fit in it.
    args: list[Any] = []
    if kind:
        where.append("bd.kind = ?"); args.append(kind)
    if member_id:
        where.append("bd.member_id = ?"); args.append(int(member_id))
    if since:
        where.append("bd.created_at >= ?"); args.append(int(since))
    where_clause = (" WHERE " + " AND ".join(where)) if where else ""
    args.append(limit)
    with db.get_connection() as conn:
        rows = conn.execute(
            f"SELECT bd.id, bd.user_id, bd.member_id, bd.kind, bd.title, bd.body, bd.created_at, "
            f"       u.name AS user_name, tm.name AS ceo_name, tm.project_slug AS ceo_project "
            f"  FROM boardroom_decisions bd "
            f"  LEFT JOIN users u ON u.id = bd.user_id "
            f"  LEFT JOIN team_members tm ON tm.id = bd.member_id"
            f"{where_clause} ORDER BY bd.created_at DESC, bd.id DESC LIMIT ?",
            args,
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["body_obj"] = json.loads(d.get("body") or "{}")
        except Exception:
            d["body_obj"] = None
        out.append(d)
    return out


def vault_kinds() -> list[dict]:
    """Distinct kinds with counts (for sidebar facets in vault browser)."""
    with db.get_connection() as conn:
        rows = conn.execute(
            "SELECT kind, COUNT(*) AS n FROM boardroom_decisions GROUP BY kind ORDER BY n DESC",
        ).fetchall()
    return [dict(r) for r in rows]


def directory() -> dict:
    """Table view of every CEO with autonomy tier, maturity, tools count, message stats."""
    with db.get_connection() as conn:
        rows = conn.execute(
            "SELECT tm.id, tm.name, tm.role, tm.level, tm.status, tm.status_detail, "
            "       tm.capabilities, tm.project_slug, tm.last_active_at, tm.created_at, "
            "       a.default_tier, a.maturity_stage, a.per_action, a.require_chairman, "
            "       (SELECT COUNT(*) FROM ceo_messages WHERE member_id = tm.id) AS message_count, "
            "       (SELECT MAX(created_at) FROM ceo_messages WHERE member_id = tm.id) AS last_msg_at "
            "  FROM team_members tm LEFT JOIN autonomy_config a ON a.member_id = tm.id "
            " WHERE tm.is_ceo = 1 "
            " ORDER BY (tm.level='ceo') DESC, tm.level, tm.name COLLATE NOCASE",
        ).fetchall()
    items = []
    for r in rows:
        d = dict(r)
        d["stored_status"] = (d.get("status") or "idle").lower()
        d["status"] = boardroom_roles.effective_status(
            d["stored_status"], d.get("last_active_at"), d.get("last_msg_at"), now=int(time.time()))
        try:
            pa = json.loads(d.get("per_action") or "{}")
            d["tools_count"] = len([k for k, v in pa.items() if v])
        except Exception:
            d["tools_count"] = 0
        items.append(d)
    return {"items": items, "ts": int(time.time())}


def _chairman_team_id(conn) -> int | None:
    """The chairman's (holding) team: OPS_CHAIRMAN_TEAM (a team key) if set and
    present, else the first team created."""
    key = os.environ.get("OPS_CHAIRMAN_TEAM", "").strip()
    row = conn.execute("SELECT id FROM teams WHERE key = ? LIMIT 1", (key,)).fetchone() if key else None
    if not row:
        row = conn.execute("SELECT id FROM teams ORDER BY id LIMIT 1").fetchone()
    return int(row["id"]) if row else None


def _site_name(url: str | None) -> str | None:
    """The host of a site as a person reads it: ``https://www.acme.test/x``
    gives ``acme.test``."""
    host = urlparse(url or "").hostname or ""
    if host.startswith("www."):
        host = host[4:]
    return host or None


def portfolio() -> dict:
    """Cross-project summary: every business of the registry, with its CEO + last decision.

    A business of the registry exists even when it has no team yet: the
    projects of ``projects.PROJECTS`` come first (in the order of the
    registry), and the teams that are not in the registry follow (in the
    order of the query).
    """
    # Imported here, not at the top: projects imports the db helpers, and the
    # module cycle would break if the import were at the top.
    from . import business_goals as _goals
    from . import projects as _projects
    registry = list(_projects.PROJECTS)
    registry_keys = {p.key for p in registry}
    names_by_key = {p.key: p.name for p in registry}
    with db.get_connection() as conn:
        project_teams = conn.execute(
            "SELECT id, name, key, created_at FROM teams "
            " WHERE id IS NOT ? AND key NOT IN ('brain-squad','frontend-team','backend-team','marketing-team')"
            " ORDER BY name", (_chairman_team_id(conn),)
        ).fetchall()
        teams_by_key = {t["key"]: t for t in project_teams}
        keys = [p.key for p in registry]
        keys += [t["key"] for t in project_teams if t["key"] not in registry_keys]
        # A CEO made for a business that is in neither list still has one: it
        # shows in the portfolio instead of disappearing.
        for row in conn.execute(
            "SELECT DISTINCT project_slug FROM team_members "
            " WHERE is_ceo = 1 AND project_slug IS NOT NULL AND project_slug != '' "
            " ORDER BY project_slug"
        ).fetchall():
            if row["project_slug"] not in keys:
                keys.append(row["project_slug"])
        project_rows = []
        behind_goal = 0
        has_sites = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'live_urls'"
        ).fetchone() is not None
        for key in keys:
            team = teams_by_key.get(key)
            ceo = conn.execute(
                "SELECT id, name, status, last_active_at, "
                "       (SELECT MAX(cm.created_at) FROM ceo_messages cm "
                "         WHERE cm.member_id = team_members.id) AS last_msg_at "
                "  FROM team_members "
                " WHERE project_slug = ? AND is_ceo = 1 "
                " ORDER BY (level='ceo') DESC, id LIMIT 1",
                (key,),
            ).fetchone()
            ceo_row = None
            if ceo:
                ceo_row = dict(ceo)
                ceo_row["stored_status"] = (ceo_row.get("status") or "idle").lower()
                ceo_row["status"] = boardroom_roles.effective_status(
                    ceo_row["stored_status"], ceo_row.get("last_active_at"),
                    ceo_row.get("last_msg_at"), now=int(time.time()))
            last_dec = conn.execute(
                "SELECT bd.id, bd.title, bd.created_at, bd.kind "
                "  FROM boardroom_decisions bd LEFT JOIN team_members tm ON tm.id = bd.member_id "
                " WHERE tm.project_slug = ? ORDER BY bd.created_at DESC LIMIT 1",
                (key,),
            ).fetchone()
            # The goals of the week and where each one stands (plan step 5).
            goals = _goals.progress(key)
            if any(g["status"] == "behind" for g in goals):
                behind_goal += 1
            # The site of the business, so two businesses with close names
            # can be told apart at a glance (design critique, 2-jan). The
            # table of sites exists once the sites were first checked.
            site = conn.execute(
                "SELECT url FROM live_urls WHERE project = ? "
                " ORDER BY (kind = 'marketing') DESC, id LIMIT 1",
                (key,),
            ).fetchone() if has_sites else None
            project_rows.append({
                "team_id": team["id"] if team else None,
                "name": team["name"] if team else names_by_key.get(key, key),
                "key": key,
                "registered": key in registry_keys,
                "has_team": team is not None,
                "ceo": ceo_row,
                "last_decision": dict(last_dec) if last_dec else None,
                "goals": goals,
                "site": _site_name(site["url"]) if site else None,
                "age_days": (
                    int((time.time() - (team["created_at"] or time.time())) / 86400)
                    if team else None
                ),
            })
    return {
        "projects": project_rows,
        "kpis": {
            "projects_total": len(project_rows),
            "projects_with_ceo": sum(1 for p in project_rows if p["ceo"]),
            "projects_with_decisions": sum(1 for p in project_rows if p["last_decision"]),
            "projects_without_ceo": sum(1 for p in project_rows if not p["ceo"]),
            "projects_behind_goal": behind_goal,
        },
        "generated_at": int(time.time()),
    }


# --- Holding CEO chat reply (shared across bridges: Telegram, Discord) ---

def chat_with_holding_ceo(prompt: str) -> str:
    """Reply to the chairman from the Holding CEO over an external bridge
    (Telegram DMs, Discord channel, future channels). Single LLM call;
    uses brain.resolve_provider() so it picks up the same BYOK config as the
    rest of the Boardroom. On 'mock' provider we return a static fallback
    line so the bridge is functional even before the chairman sets a key."""
    from . import brain
    inbox_data = inbox()
    blocked = [c for c in inbox_data["items"] if (c.get("status") or "").lower() == "blocked"]
    waiting = [c for c in inbox_data["items"] if (c.get("status") or "").lower() == "waiting"]
    context = (
        f"State: {len(inbox_data['items'])} CEOs total. "
        f"{len(blocked)} blocked, {len(waiting)} waiting.\n"
    )
    if blocked:
        context += "Blocked: " + ", ".join(c["name"] for c in blocked[:5]) + "\n"
    if waiting:
        context += "Waiting: " + ", ".join(c["name"] for c in waiting[:5]) + "\n"
    # Attach the most recent synthesis as additional context (cache hit fast)
    try:
        syn = recap_synthesis(_recap_payload())
        context += "\nRecent brief:\n" + (syn.get("text") or "")[:600] + "\n"
    except Exception:
        pass

    system_prompt = boardroom_context.HOLDING_CEO_CHAT_PROMPT
    user_prompt = context + "\nChairman: " + (prompt or "").strip()

    try:
        provider = brain.resolve_provider()
        if provider.name == "mock":
            return (
                f"Boardroom is up. {len(inbox_data['items'])} CEOs active, "
                f"{len(blocked)} blocked, {len(waiting)} waiting. "
                "Set BRAIN_PROVIDER + BYOK key for richer replies."
            )
        # The chairman's quick question can be answered from a connector the
        # user connected, the same as any other answer.
        answer, _used = brain.ask_with_connector_tools(
            provider, system_prompt, [{"role": "user", "content": user_prompt}])
        out = (answer or "").strip()
        return out or "(no answer)"
    except Exception as e:
        return f"(Holding CEO reply failed: {type(e).__name__})"


# --- Holding CEO choice (2026-11-06) ----------------------------------------
# boardroom_settings.holding_ceo_id: the AI agent that is the Holding CEO.
# NULL means none is chosen: whoever asks the Holding CEO (the Telegram
# channel and the Discord bridge) falls back to the Boardroom's own Holding
# CEO reply (chat_with_holding_ceo). Deleting the member clears it
# (ON DELETE SET NULL).

def holding_ceo_candidates() -> list[dict]:
    """AI agents that can be chosen, CEOs first."""
    with db.db() as conn:
        rows = conn.execute(
            "SELECT id, name, role, level, is_ceo, project_slug FROM team_members "
            "WHERE type = 'ai_agent' "
            "ORDER BY (COALESCE(is_ceo, 0) = 1 OR level = 'ceo') DESC, name COLLATE NOCASE, id"
        ).fetchall()
    return [{"id": r["id"], "name": r["name"] or f"#{r['id']}", "role": r["role"] or "",
             "is_ceo": bool(r["is_ceo"]) or r["level"] == "ceo",
             "project": r["project_slug"] or None} for r in rows]


def holding_ceo() -> dict | None:
    """The chosen Holding CEO ({id, name, role}), or None (not chosen, or no
    longer an AI agent)."""
    with db.db() as conn:
        row = conn.execute(
            "SELECT m.id, m.name, m.role FROM boardroom_settings s "
            "JOIN team_members m ON m.id = s.holding_ceo_id "
            "WHERE s.id = 1 AND m.type = 'ai_agent'").fetchone()
    return {"id": row["id"], "name": row["name"] or f"#{row['id']}", "role": row["role"] or ""} \
        if row else None


def set_holding_ceo(member_id: int | None, *, user: dict | None = None) -> dict | None:
    """Choose the Holding CEO (an existing AI agent), or clear it with None.
    Raises ValueError("not_an_ai_agent") for anything else. Returns the new
    Holding CEO, as holding_ceo()."""
    if member_id is not None and (isinstance(member_id, bool) or not isinstance(member_id, int)):
        raise ValueError("not_an_ai_agent")
    now = int(time.time())
    with db.db() as conn:
        name = None
        if member_id is not None:
            row = conn.execute("SELECT name, type FROM team_members WHERE id = ?",
                               (member_id,)).fetchone()
            if row is None or row["type"] != "ai_agent":
                raise ValueError("not_an_ai_agent")
            name = row["name"]
        current = conn.execute("SELECT chairman_user_id FROM boardroom_settings WHERE id = 1").fetchone()
        uid = user.get("id") if user and user.get("id") else None
        if current is None:
            if uid is None:
                found = conn.execute("SELECT id FROM users WHERE is_chairman = 1 ORDER BY id LIMIT 1"
                                     ).fetchone()
                uid = found["id"] if found else None
            conn.execute("INSERT INTO boardroom_settings (id, chairman_user_id, holding_ceo_id, "
                         "updated_at) VALUES (1, ?, ?, ?)", (uid, member_id, now))
        else:
            conn.execute("UPDATE boardroom_settings SET holding_ceo_id = ?, updated_at = ? "
                         "WHERE id = 1", (member_id, now))
            uid = uid or current["chairman_user_id"]
        # Always write the decision log. A local install has no user account:
        # user_id stays NULL and body records the actor as "local".
        title = (f"Holding CEO: {name}" if member_id is not None
                 else "Holding CEO cleared (the Boardroom answers)")
        conn.execute(
            "INSERT INTO boardroom_decisions (user_id, member_id, kind, title, body, created_at) "
            "VALUES (?, ?, 'holding_ceo_changed', ?, ?, ?)",
            (uid, member_id, title, None if uid else "local", now))
    return holding_ceo()
