"""The roles of the C-Suite — what a seat is, and what it is seen as.

The Boardroom is a table of seats: a project CEO, the Holding CEO, the
C-level around them. Each seat has a shape, and the shape is decided here:
who it is (the persona), how far it may act on its own (the autonomy tier),
where the project stands (the maturity stage), and what it holds (the tools).

That shape is a promise, so it is written down in one place instead of being
re-spelled at every call site: a tier out of range is clamped the same way
everywhere, a maturity stage nobody knows falls back to the same one, and a
tool the catalog does not have never reaches a seat.

A seat is also *seen*: a status is a badge in the Inbox and a keyword the
chairman's own message is scanned for. Both live here, so the badge the
chairman reads and the status the Boardroom stores cannot drift apart.

This module was part of ``boardroom.py``; it lives here because it is a piece
with its own rules — what a valid seat is, what it may hold, how it is seen —
and none of the persistence or the provider plumbing. It reads the config
file (for the per-project tool templates) and nothing else.

Split out of ``boardroom.py`` (2026-12-02). That module re-exports the
names, so every caller that reached for ``boardroom._badge_for`` (or for the
rest of the roles) keeps working.
"""
from __future__ import annotations

import json

# --- the autonomy vocabulary ------------------------------------------------

# How far a seat may act on its own. 1 is the freest, 4 the most careful.
AUTONOMY_TIERS: dict[int, str] = {
    1: "autonomous",
    2: "notify",
    3: "approve",
    4: "escalate",
}

# The tier a seat gets when nobody chooses one.
DEFAULT_TIER = 2

# Where the project a seat works on stands.
MATURITY_STAGES: tuple[str, ...] = ("chaotic", "traction", "scale", "mature", "pause")

# The stage a seat gets when nobody chooses one.
DEFAULT_MATURITY = "traction"

# What a seat says about itself when nobody writes a persona.
DEFAULT_PERSONA = "30-year VC mindset. Reliable, brief, decisive."


def clamp_tier(tier: int) -> int:
    """The tier a seat really has: 1..4, clamped at both ends."""
    return max(1, min(4, int(tier)))


def normalize_maturity(maturity: str | None) -> str:
    """The maturity stage a seat really has: one of ``MATURITY_STAGES``.

    A stage nobody knows is not an error here — the wizard offers five, but a
    hand-written call may carry anything. It falls back to the default so the
    seat is still written.
    """
    stage = maturity or ""
    return stage if stage in MATURITY_STAGES else DEFAULT_MATURITY


# --- the seat a new CEO is given --------------------------------------------

def seat_template(
    *,
    persona: str = "",
    tier: int = DEFAULT_TIER,
    maturity: str = DEFAULT_MATURITY,
    tools: list[str] | None = None,
) -> dict:
    """The seat a new CEO is given: who it is, how far it may act, what it holds.

    Pure: the same inputs always give the same seat, so the wizard, the
    creation endpoint and the tests cannot disagree about what a seat looks
    like. The caller persists it; this only says what it is.
    """
    who = (persona or "").strip() or DEFAULT_PERSONA
    autonomy = clamp_tier(tier)
    stage = normalize_maturity(maturity)
    held = list(tools or [])
    return {
        "persona": who,
        "tier": autonomy,
        "maturity": stage,
        "tools": held,
        "status_detail": f"Tools: {len(held)} enabled · tier {autonomy} · {stage}",
    }


def seat_notes(persona: str, created_on: str) -> str:
    """The note the seat carries: when it was created and who it is."""
    return f"Created by Boardroom on {created_on}. Persona: {persona[:120]}"


def seat_audit_title(name: str) -> str:
    """The title of the audit row written when a seat is created."""
    return f"New CEO created: {name}"


# --- the tools a seat may hold ----------------------------------------------

# The tools every seat gets, whatever the project.
BASE_TOOLS: list[str] = [
    "read_file", "write_file", "search_vault", "write_to_vault",
    "send_message", "request_chairman_decision",
]

# Tool suggestions keyed by project slug — the wizard uses these as defaults.
# Built in: only the generic ``holdco``. Your own projects go in config.json:
#   {"boardroom": {"tool_defaults_by_project": {"my-app": ["publish_blog_post"]}}}
# (a config entry replaces the built-in one for that slug; unknown tool names
# and values of the wrong type are ignored).
TOOL_DEFAULTS_BY_PROJECT: dict[str, list[str]] = {
    "holdco": ["read_analytics_source", "read_finance_report", "schedule_chairman_brief"],
}


def tool_catalog() -> list[dict]:
    """Return the static catalog of tools the wizard shows."""
    return [
        {"name": "read_file",                    "category": "base", "description": "Read a file from the vault or a repo."},
        {"name": "write_file",                   "category": "base", "description": "Write a file to disk."},
        {"name": "search_vault",                 "category": "base", "description": "Full-text search across the indexed vault."},
        {"name": "write_to_vault",               "category": "base", "description": "Append a markdown entry to the vault."},
        {"name": "send_message",                 "category": "base", "description": "Send an outbound message (Slack/Discord/SMS)."},
        {"name": "request_chairman_decision",    "category": "base", "description": "Escalate a choice to the chairman in the Inbox."},
        {"name": "post_to_discord",              "category": "community", "description": "Post a message in the Discord channel."},
        {"name": "schedule_tweet",               "category": "community", "description": "Schedule a tweet for later posting."},
        {"name": "read_analytics_source",        "category": "analytics",        "description": "Pull GA4 / Sentry summary."},
        {"name": "draft_outreach_email",         "category": "marketing",       "description": "Draft an outreach email for chairman approval."},
        {"name": "publish_blog_post",            "category": "marketing",       "description": "Publish a post on the marketing site."},
        {"name": "monitor_signups",              "category": "marketing",       "description": "Watch the waitlist for new signups."},
        {"name": "monitor_support_threads",      "category": "support",         "description": "Watch the support inbox."},
        {"name": "draft_release_notes",          "category": "engineering",     "description": "Draft release notes for a version."},
        {"name": "read_finance_report",          "category": "finance",         "description": "Pull the portfolio revenue forecast."},
        {"name": "schedule_chairman_brief",      "category": "holdco",          "description": "Queue a Daily Recap entry for chairman."},
    ]


def configured_tool_defaults() -> dict[str, list[str]]:
    """``boardroom.tool_defaults_by_project`` from config.json, validated."""
    from . import app_paths

    try:
        raw = json.loads(app_paths.config_path().read_text(encoding="utf-8"))
        cfg = raw["boardroom"]["tool_defaults_by_project"]
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    if not isinstance(cfg, dict):
        return {}
    known = {t["name"] for t in tool_catalog()}
    out: dict[str, list[str]] = {}
    for slug, tools in cfg.items():
        if isinstance(slug, str) and isinstance(tools, list):
            out[slug] = [t for t in tools if isinstance(t, str) and t in known]
    return out


def suggest_tools_for_project(slug: str | None) -> list[str]:
    """The tools the wizard suggests for a project: the base ones, plus the
    project's own templates when it has any."""
    defaults = {**TOOL_DEFAULTS_BY_PROJECT, **configured_tool_defaults()}
    if slug and slug in defaults:
        return list(BASE_TOOLS) + list(defaults[slug])
    return list(BASE_TOOLS)


# --- how a seat is seen ------------------------------------------------------

STATUS_BADGES: dict[str, tuple[str, str]] = {
    "idle":     ("🟢", "idle"),
    "working":  ("🟢", "working"),
    "waiting":  ("🟡", "waiting"),
    "blocked":  ("🔴", "blocked"),
    "paused":   ("⚪", "paused"),
    "active":   ("🟢", "active"),
    "dormant":  ("💤", "dormant"),
}


def badge_for(team_status: str | None) -> tuple[str, str]:
    """The (icon, label) the Inbox shows for a status."""
    return STATUS_BADGES.get((team_status or "").lower(), ("⚪", team_status or "unknown"))


# A seat that says it works but has done nothing for this long is shown as
# dormant: the stored status is kept, the panel tells the truth.
DORMANT_AFTER_SECONDS = 7 * 86400
_BUSY_STATUSES = frozenset({"working", "active", "thinking"})


def effective_status(status: str | None, *activity: int | None, now: int) -> str:
    """The status the panel shows. A busy status (working, active, thinking)
    with no activity in the last DORMANT_AFTER_SECONDS, or never, is shown as
    "dormant"; every other status is shown as it is stored."""
    s = (status or "idle").lower()
    if s not in _BUSY_STATUSES:
        return s
    last = max((int(a) for a in activity if a), default=0)
    return "dormant" if now - last > DORMANT_AFTER_SECONDS else s


# Status intent detection — parses chairman messages and infers status transitions
# so the Inbox badge stays in sync with reality. Pure keyword matching (no LLM)
# keeps it fast and deterministic. The detail field on team_members surfaces the
# reason so the chairman can see why a CEO flipped states.

STATUS_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    # Ordered most-urgent first. We pick the first match in declaration order
    # so 'blocked' wins over 'waiting' wins over 'paused' wins over 'working'.
    # Words are substring-matched case-insensitively (no word boundaries),
    # so ambiguous present-tense 'approve' is intentionally omitted to avoid
    # the false positive that flipped 'approved!' into 'waiting'.
    ("waiting", ("approval", "approval needed", "needs decision", "need decision",
                 "wait for you", "needs you", "your call", "esperando",
                 "necesito decisión", "requires approval",
                 "go/no-go", "go no go", "sign-off", "sign off")),
    ("blocked", ("blocked on", "blocked by", "blocked", "bloqueado",
                 "can't proceed", "cannot proceed", "stuck", "no puedo avanzar",
                 "incident")),
    ("working", ("approved", "go ahead", "proceed", "ship it",
                 "approved,", "approved.", "approved!",
                 "launch", "go.", "adelante", "procede", "sigue", "continue")),
    ("paused", ("pause", "paused", "on hold", "hold", "cancel", "stop")),
]


def detect_chairman_intent(content: str) -> dict | None:
    """Parse the chairman message and return {status, detail} if a status-pivot
    keyword is detected. Returns None when no clear intent (default behavior).

    Strategy: walk ``STATUS_KEYWORDS`` in declaration order and return on first
    match. That's enough — the keywords are tuned so ambiguous ones ('approve'
    without '-d' / '-al') are absent.
    """
    if not content:
        return None
    text = content.lower()
    for status, kws in STATUS_KEYWORDS:
        for kw in kws:
            if kw in text:
                return {
                    "status": status,
                    "detail": f"chairman: '…{kw}…' detected",
                }
    return None
