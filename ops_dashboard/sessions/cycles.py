"""The cycles of a session (task #169).

A **cycle** is one run of the CLI plus the gate at its end. The gate (task
#168) says what a run moved: did the branch advance, does it integrate with
the base, do the evals of the repository hold. When it is red — a conflict
with the base, a required eval that fails, a drop of the evals — the session
does not stop: **it goes on**.

The next cycle resumes the CLI with its transcript (``--resume``, the
mechanism the runner already has) and its first prompt carries **what the
gate said**: which of the three things is red, with the evidence, and the
instruction to fix it before doing anything else.

The session ends when:

* the gate is green (the commit, the dry-merge, ``needs_review``), as today;
* a cycle did not advance the branch (the gate of the task before this one);
* two cycles in a row left the gate red (the reason says so);
* the budget is spent (the session is ``paused`` with its work kept, never
  ``blocked``) or the person cancels it.

A session that lives for hours holds its slot, beats and reports like a
session that lives for minutes (task #170): the timeline says what every
cycle cost (EUR and tokens) and what the session has spent in total, and the
card of the session says which cycle it is in, how many it has done and how
long it has been working.

The three limits that stop a session today are **per cycle**: the time of a
run (45 minutes), the resumes of a run (two) and the iterations of a session
(120) are the limits of ONE cycle. The cap of the session is the number of
cycles (``code_agent_max_cycles``, one by default — the behaviour of today —
and ten at most).
"""
from __future__ import annotations

import os
from typing import Any

from . import gate, limits

# The events of the timeline that say what a cycle did.
EVENT = "run.cycle"
STARTED_EVENT = "run.cycle_started"

# Two cycles in a row with the gate red end the session: a gate that stays
# red is not something a third cycle fixes, and a session that goes on
# forever is not a session.
MAX_RED_CYCLES = 2


def _config() -> dict:
    """The config of the app (``config.json``), or nothing."""
    from .. import brain

    try:
        return brain._load_config() or {}
    except Exception:
        return {}


def max_cycles() -> int:
    """How many cycles this session may run.

    The environment variable (``CONDUCTLOOP_SESSIONS_MAX_CYCLES``) wins over
    the setting of the app (``code_agent_max_cycles``), and both win over the
    default of one cycle — the behaviour of today.
    """
    raw = os.environ.get(limits.MAX_CYCLES_ENV)
    if raw is None or raw == "":
        raw = _config().get(limits.MAX_CYCLES_CONFIG_KEY)
    try:
        return limits.resolve_max_cycles(raw)
    except Exception:
        return limits.DEFAULT_MAX_CYCLES


def gate_prompt(m: gate.Measurement) -> str:
    """The first prompt of the next cycle: what the gate said.

    Which of the three things is red, with the evidence, and the instruction
    to fix it before doing anything else. The agent of the next cycle reads
    this before it does anything: it is the reason the session is still
    running.
    """
    lines = ["The gate of the previous cycle is RED. Before doing anything else, fix "
             "what is red: this session is not done until the gate is green.",
             "", "What is red:"]
    if m.evals is False:
        score = ""
        if m.evals_score is not None and m.evals_baseline is not None:
            score = (" (score " + format(m.evals_score, "g") + " against a baseline of "
                     + format(m.evals_baseline, "g") + ")")
        lines.append("- the evals of the repository do not hold" + score + ":")
        for p in m.evals_problems[:10]:
            lines.append("    * " + str(p))
        for note in m.evals_notes[:5]:
            lines.append("    (note) " + str(note))
    if m.integrates is False:
        lines.append("- the branch conflicts with the base in: "
                     + (", ".join(m.conflicts[:20]) or "(the files are not named)"))
    if m.evals is not False and m.integrates is not False:
        lines.append("- the gate is red")
    lines += ["",
              "Fix it, run the tests of the repository again, and end with a short report "
              "of what you changed. Do not stop to announce what you are going to do; do it."]
    return "\n".join(lines)


def cost(tokens_in: int, tokens_out: int, cost_eur: float, *,
         spent_eur: float = 0.0, spent_tokens_in: int = 0,
         spent_tokens_out: int = 0) -> dict[str, Any]:
    """What a cycle cost, and what the session has spent in total.

    A session of hours spends budget in a way a session of minutes does
    not: the timeline says what every cycle cost (EUR and tokens) and what
    the session has spent so far (task #170).
    """
    return dict(
        tokens_in=int(tokens_in),
        tokens_out=int(tokens_out),
        tokens=int(tokens_in) + int(tokens_out),
        cost_eur=round(float(cost_eur), 4),
        spent_eur=round(float(spent_eur), 4),
        spent_tokens_in=int(spent_tokens_in),
        spent_tokens_out=int(spent_tokens_out),
    )


def cost_text(c: dict[str, Any]) -> str:
    """What a cycle cost, in one line, for the report of the session."""
    eur = round(float(c.get("cost_eur") or 0.0), 2)
    tokens = int(c.get("tokens") or 0)
    return f"{eur:.2f} EUR and {tokens} token(s)"


def cycle_event(cycle: int, m: gate.Measurement, kind: str, *, more: bool,
                cost: dict[str, Any] | None = None,
                duration_s: int = 0) -> dict[str, Any]:
    """What a cycle did and what the gate said, for the timeline.

    A session that lasts hours has to be readable: every cycle says what it
    moved and what the gate said about it, whether the session goes on, how
    long it took and what it cost (task #170).
    """
    out = dict(
        cycle=int(cycle),
        kind=kind,                      # "green", "red" or "no_advance"
        red=bool(m.red),
        advanced=bool(m.advanced),
        commits=int(m.commits),
        changed=list(m.changed[:20]),
        measured=list(m.measured),
        what=m.measured_text(),
        red_what=m.red_text() if m.red else "",
        next="another cycle" if more else "the session ends",
        duration_s=int(duration_s),
    )
    out.update(cost or {})
    return out
