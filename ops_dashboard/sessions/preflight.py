"""The environment of a task, checked before its first turn.

On 11 Dec 2026, 23 of the 155 coding tasks that ran ended blocked, and 18 of
those blocks were about the environment and not about the task:

* 12 by the usage limit of the provider (a 429 "usage limit reached");
* 5 by the 45 minutes a Claude Code run was given;
* 1 by the in-app browser, which this build does not have.

None of the three had to be found in the middle of a task. They can be known
before the first turn, and a task that cannot run yet is not a dead task: it
waits for a human, with the reason written in the timeline of the session.

This module holds the questions; the runners (``runner.SessionRunner``,
``agent_cli.AgentCliRunner``, ``browser_runner.BrowserRunner``) ask them in the
same place where they already ask for the price, the cooldown and the budget,
before the first provider call.
"""
from __future__ import annotations

# The events the checks write in the timeline of the session. The person reads
# them to know why a task did not start.
BROWSER_EVENT = "environment.browser_unavailable"
QUOTA_EVENT = "environment.quota_exhausted"
TIMEOUT_EVENT = "environment.timeout"

# The browser of this build is not there. The same words as before (the
# learning system reads them).
BROWSER_MISSING = "the in-app browser is not available (desktop app, macOS 14+)"


def needs_browser(session: dict, task: dict) -> bool:
    """Whether this task needs the in-app browser.

    A browser session always needs it: driving the browser is the only thing
    it does. A code session has no browser tools at all, so it never needs
    one — the question is asked here so that every runner asks it in the same
    place, and the answer is the same everywhere.
    """
    return str(session.get("browser_mode") or "off") != "off"


def quota_reason(session: dict, wait: int) -> str:
    """The reason a session does not start a task now: the quota is spent."""
    provider = str(session.get("provider") or "the provider")
    return f"{provider}: usage limit reached; wait {wait}s before starting this task"
