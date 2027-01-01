"""The context the C-Suite answers with — and the prompts that carry it.

A CEO that answers from memory invents things: a percentage that was never
measured, a competitor that does not exist, a link to a page nobody wrote.
The chairman reads those answers as facts, so before a CEO answers, the
Boardroom hands it the context it is allowed to use — the skills it has
installed, what the other CEOs already said on the same project, the
chairman's last message, the real numbers of the last week — and a prompt
that says plainly what it may not do with them.

This module is that piece. It reads the database (and the environment),
builds the blocks, and writes the prompts. It calls no LLM: the caller
does, and it decides what to do with the answer. It was part of
``boardroom.py``; it lives here because it is a piece with its own rules —
which block goes into which prompt, how much of it, in which order — and
none of the persistence or the provider plumbing.

Split out of ``boardroom.py`` (2026-12-02). That module re-exports the
names, so every caller that reached for ``boardroom._peers_block`` (or for
the rest of the context) keeps working.
"""
from __future__ import annotations

import os
import time

from . import db

# --- who the agents work for ------------------------------------------------

def owner() -> str:
    """Who the agents work for (OPS_OWNER_NAME); never a hardcoded person."""
    return os.environ.get("OPS_OWNER_NAME", "the operator").strip() or "the operator"


# --- the skills a CEO has installed ----------------------------------------

def skills_block(member_id: int, task: str = "") -> str:
    """The skills installed for this CEO (L7), as a prompt block.

    '' when the CEO has none. A broken skill is skipped rather than allowed
    to break the reply.
    """
    try:
        from .skills import packs
        return packs.agent_skills_block(member_id, task=task)
    except Exception:
        return ""


# --- what the other CEOs said ----------------------------------------------

# How many peer answers a CEO sees, and how long each one may be.
PEER_ANSWERS_LIMIT = 4
PEER_ANSWER_CHARS = 280


def peer_answers(member_id: int, project: str | None) -> list[tuple[str, str]]:
    """The recent answers the OTHER CEOs gave on this project.

    Each CEO has its own thread, so without this the C-Suite cannot work
    together: the chairman becomes the only one who knows what everybody
    said. Only PEER answers (role='ceo') are carried — the chairman's own
    words arrive once, in this thread.
    """
    try:
        with db.get_connection() as conn:
            rows = conn.execute(
                "SELECT cm.member_id, tm.name, cm.content, cm.created_at "
                "  FROM ceo_messages cm "
                "  JOIN team_members tm ON tm.id = cm.member_id "
                " WHERE cm.member_id != ? AND cm.role = 'ceo' "
                "   AND (? IS NULL OR tm.project_slug = ?) "
                " ORDER BY cm.created_at DESC, cm.id DESC LIMIT ?",
                (member_id, project, project, PEER_ANSWERS_LIMIT),
            ).fetchall()
    except Exception:
        return []
    out: list[tuple[str, str]] = []
    for r in rows:
        content = (r["content"] or "").strip()
        if not content:
            continue
        out.append((r["name"] or "A colleague", content[:PEER_ANSWER_CHARS]))
    return out


def peers_block(member_id: int, project: str | None) -> str:
    """What the other CEOs on this project recently answered."""
    peers = peer_answers(member_id, project)
    if not peers:
        return ""
    lines = "\n".join(f"- {name}: {content}" for name, content in peers)
    return ("\n\nOTHER CEOs ON THIS PROJECT (what they already answered; build on it, "
            f"correct it if it is wrong, and do not repeat it verbatim):\n{lines}")


def latest_chairman_message(thread: list[dict]) -> str:
    """The chairman's most recent message in this thread.

    It is the task the CEO is answering, so it decides which of the CEO's
    skills are worth their full text in the prompt.
    """
    for m in reversed(thread or []):
        if m.get("role") == "chairman":
            return (m.get("content") or "")[:2000]
    return ""


# --- the prompt a project CEO answers with ---------------------------------

def ceo_reply_prompt(
    *,
    ceo_name: str,
    project: str = "",
    persona: str = "",
    tier: int = 2,
    skills: str = "",
) -> str:
    """The system prompt of a project CEO.

    The rules are strict because the chairman reads the answer as fact: a
    number that was never measured is worse than no number at all. The
    skills block is passed in (not built here) so the prompt itself stays a
    pure function of its arguments.
    """
    return (
        f"You are {ceo_name}, a project CEO in {owner()}'s AI C-Suite."
        + (f" Project: {project}." if project else "")
        + (f" Persona: {persona}" if persona else "")
        + f" Default autonomy tier: {tier}."
        + skills
        + "\n\nREPLY RULES (strict):\n"
        "1. Reply to the chairman's most recent message. Max 3 sentences.\n"
        "2. NUMERIC METRICS are sacred. NEVER invent percentage, count, or dollar figures.\n"
        "   If you don't have data: say 'no data', 'I haven't measured this', "
        "   or 'need to check'. Don't fabricate.\n"
        "3. NEVER invent URLs, emails, usernames, dates, or named resources.\n"
        "4. If the chairman asks about a topic outside your project scope (e.g. cross-"
        "   project revenue, other CEOs' status), ANSWER HONESTLY within your limits, "
        "   or ask the chairman to check with the Holding CEO.\n"
        "5. Never start with 'I', never greet, never sign off. Just answer.\n\n"
        "EXAMPLES (don't be like the bad ones):\n"
        "- BAD: 'Open rate dropped 38%, our weakest channel is LinkedIn'\n"
        "  GOOD: 'No channel-level analytics in the data — check GA per-site before ranking.'\n"
        "- BAD: 'We have 47 active users, $4,250 MRR'\n"
        "  GOOD: 'Recent MRR per revenue_events is $0 this week; want me to run a GA pull?'\n"
    )


def conversation_prompt(
    ceo_name: str,
    thread: list[dict],
    *,
    peers: str = "",
    analytics: str = "",
) -> str:
    """The user half of a CEO's prompt: the thread, the peers, the numbers.

    The thread is the conversation so far (the caller caps it), the peers
    block says what the other CEOs already answered, and the analytics
    block carries the real figures of the project. The last line is the
    instruction to answer now, so nothing else follows it.
    """
    lines = ["Conversation so far (last 12 messages):\n"]
    for m in thread:
        who = "Chairman" if m.get("role") == "chairman" else (ceo_name if m.get("role") == "ceo" else "System")
        lines.append(f"{who}: {(m.get('content') or '')[:280]}\n")
    if peers:
        lines.append(peers if peers.endswith("\n") else peers + "\n")
    if analytics:
        lines.append(analytics)
    lines.append("\nWrite your reply now (max 3 sentences, no fabrication).")
    return "".join(lines)


# --- the Holding CEO: the daily brief --------------------------------------

HOLDING_CEO_PROMPT = (
    "You are the Holding CEO of a one-person AI holding company. The chairman "
    "({owner}) launched a Boardroom section where they manage multiple project "
    "CEOs. Every morning you synthesize a brief that opens with what needs their "
    "attention, then says what is OK.\n\n"
    "RULES (strict, every one applies):\n"
    "1. ONLY use the data below. Do NOT invent CEOs, projects, decisions, or metrics.\n"
    "2. If a metric is missing from the data, SAY SO EXPLICITLY ('no revenue data this "
    "week', 'no GA traffic recorded', 'unknown'). Never fabricate a number.\n"
    "3. Use exact CEO names and project names from the data.\n"
    "4. Lead with the blocked CEOs (highest priority). Then waiting CEOs (need a decision).\n"
    "5. Then 1-2 sentences about recent activity referencing real figures from the data block.\n"
    "6. End with one practical suggestion for today that references a real CEO or project.\n"
    "7. Match the chairman's language: lean English unless the recent_messages are "
    "predominantly Spanish.\n"
    "8. Max 6 lines. No greetings (\"Good morning\"), no signoff, no emojis unless the "
    "data uses them.\n\n"
    "EXAMPLES of bad vs good responses:\n"
    "- BAD: 'Open rates dropped 38%' (invented number).\n"
    "  GOOD: 'No email/channel analytics recorded this week.'\n"
    "- BAD: 'We have 47 active users' (invented count).\n"
    "  GOOD: 'GA recorded <N> users last week — see data block.'\n"
    "- BAD: 'LinkedIn is our weakest channel because engagement dropped.'\n"
    "  GOOD: 'No per-channel breakdown in the data; cannot rank channels yet.'\n"
)


def static_synthesis(payload: dict) -> str:
    """Static fallback synthesis — same shape the LLM would produce, but DB-only."""
    blocked = [c for c in payload["ceos"] if (c.get("status") or "").lower() == "blocked"]
    waiting = [c for c in payload["ceos"] if (c.get("status") or "").lower() == "waiting"]
    total = len(payload["ceos"])
    lines = []
    if blocked:
        lines.append(f"🔴 {len(blocked)} CEO(s) blocked: {', '.join(c['name'] for c in blocked[:5])}.")
    if waiting:
        lines.append(f"🟡 {len(waiting)} CEO(s) waiting on a decision: {', '.join(c['name'] for c in waiting[:5])}.")
    if not blocked and not waiting:
        lines.append("🟢 No CEO is currently blocked or waiting.")
    anoms = payload.get("anomalies") or []
    if anoms:
        shown = "; ".join(str(a.get("message") or a.get("kind") or "?") for a in anoms[:3])
        lines.append(f"⚠️ {len(anoms)} anomal{'y' if len(anoms) == 1 else 'ies'}: {shown}.")
    lines.append(f"Active C-Suite: {total} CEO{'s' if total != 1 else ''}.")
    if payload.get("recent_messages"):
        last = payload["recent_messages"][0]
        preview = (last.get("content") or "")[:80]
        lines.append(f"Last activity: {last.get('ceo_name') or 'CEO'} — \"{preview}\".")
    lines.append("Tip: review blocked CEOs first; they cannot proceed without you.")
    return "\n".join(lines)


def gather_real_analytics() -> str:
    """Pull last-7-day revenue + GA traffic from DB so the Holding CEO's
    synthesis cites real figures instead of fabricating them. Returns a
    multi-line plain-text block, ready to be inlined into the LLM digest."""
    now = int(time.time())
    week_ago = now - 7 * 86400
    two_weeks_ago = now - 14 * 86400
    lines = []

    with db.get_connection() as conn:
        # Revenue: count + sum by project, last 7d
        rev = conn.execute(
            "SELECT project_key, COUNT(*) AS n_events, COALESCE(SUM(amount_cents), 0) AS total_cents, currency "
            "  FROM revenue_events "
            " WHERE event_type = 'payment_succeeded' AND occurred_at >= ? "
            " GROUP BY project_key, currency "
            " ORDER BY total_cents DESC",
            (week_ago,),
        ).fetchall()
        if rev:
            lines.append("Revenue last 7d:")
            for r in rev:
                amount = (r['total_cents'] or 0) / 100.0
                lines.append(f"  - {r['project_key'] or 'unknown'}: {int(r['n_events'])} events, {amount:.2f} {r['currency'] or 'USD'}")
        else:
            lines.append("Revenue last 7d: no successful payments recorded")

        # Revenue compared to previous 7d (delta %)
        prev = conn.execute(
            "SELECT COALESCE(SUM(amount_cents), 0) AS total_cents "
            "  FROM revenue_events "
            " WHERE event_type = 'payment_succeeded' AND occurred_at >= ? AND occurred_at < ?",
            (two_weeks_ago, week_ago),
        ).fetchone()
        prev_total = (prev['total_cents'] or 0) / 100.0 if prev else 0
        cur_total = sum((r['total_cents'] or 0) / 100.0 for r in rev)
        if prev_total > 0 and cur_total > 0:
            delta_pct = ((cur_total - prev_total) / prev_total) * 100
            lines.append(f"Revenue WoW: {'+' if delta_pct >= 0 else ''}{delta_pct:.1f}% vs prior 7d")
        elif cur_total == 0 and prev_total == 0:
            lines.append("Revenue WoW: no data either window")
        elif cur_total > 0:
            lines.append(f"Revenue WoW: +{cur_total:.2f} USD (no prior period)")

        # GA: sessions+users last 14d per site
        ga = conn.execute(
            "SELECT site_id, project_key, date, sessions, users, page_views "
            "  FROM ga_metrics_daily WHERE date >= date('now','-14 days') "
            " ORDER BY date DESC LIMIT 28"
        ).fetchall()
        if ga:
            lines.append("GA traffic (last 14d, newest first):")
            for r in ga[:14]:
                rd = dict(r)
                lines.append(
                    f"  - site#{rd['site_id']} {(rd.get('project_key') or '?')}: {rd['date']} sessions={rd['sessions']} users={rd['users']} page_views={rd.get('page_views') or 0}"
                )
        else:
            lines.append("GA traffic last 14d: no data")

        # URL health (live URLs status)
        urls_ok = conn.execute(
            "SELECT COUNT(*) AS n FROM live_urls WHERE ok = 1"
        ).fetchone()
        urls_bad = conn.execute(
            "SELECT COUNT(*) AS n FROM live_urls WHERE ok = 0"
        ).fetchone()
        if urls_ok or urls_bad:
            lines.append(f"Live URLs health: {int(urls_ok['n'] or 0)} up, {int(urls_bad['n'] or 0)} down")

    if not lines:
        return "(no live analytics available yet)"
    return "\n".join(lines)


# --- the Holding CEO: the quick chat reply ---------------------------------

HOLDING_CEO_CHAT_PROMPT = (
    "You are the Holding CEO responding to the chairman's quick question from a chat bridge. "
    "Be terse — max 4 sentences. Plain text only: no markdown asterisks, no code fences, no emojis. "
    "Lead with the action item if there is one; otherwise state the status succinctly."
)
