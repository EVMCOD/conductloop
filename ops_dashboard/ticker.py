"""Who is doing the tick: the app, the daemon or a script of the machine.

The scheduler of the app is a thread of the app's process, so every job it
ran was run by the app. The daemon (task #175) runs **the same tick** in a
process of its own, without a window: a job of the agent at 03:00 runs at
03:00 whether the person opened the app or not.

Two processes can tick the same database, so a person has to be able to
tell where the work came from. Every run says it: the row of the run
carries the name of the process that did it, and the panel shows it next to
the job ("by the daemon", "by the app").

The name comes from the environment (``OPS_TICKER``), because the daemon is
a process of its own and the environment is the only thing it shares with
the code it runs:

* ``app`` — the thread of the app's process (the default);
* ``daemon`` — the script that launchd keeps alive;
* ``script`` — a scheduled script of the machine (``bin/``, ``scripts/``).

This module imports nothing from the rest of the app on purpose: the runs
are written from the bottom of the stack (the jobs of the app, the jobs of
the agent, the scheduled scripts), and a module that everybody imports
cannot import anybody.
"""
from __future__ import annotations

import os

# The name of the variable of the environment that says who is ticking.
ENV_NAME = "OPS_TICKER"

# The three tickers of the product.
APP = "app"
DAEMON = "daemon"
SCRIPT = "script"

# The names a ticker can have. Anything else is the app: a process that
# does not say who it is is the app (the thread of its own process).
NAMES = (APP, DAEMON, SCRIPT)


def current() -> str:
    """Who is ticking right now.

    The environment says it (``OPS_TICKER``): the daemon is a process of
    its own, and the environment is what it shares with the code it runs.
    A name nobody knows is the app.
    """
    name = (os.environ.get(ENV_NAME) or "").strip().lower()
    return name if name in NAMES else APP


def is_daemon(who: str | None = None) -> bool:
    """Whether the tick comes from the daemon and not from the app.

    ``who`` says who is ticking; without it, the environment does.
    """
    return (who or current()) == DAEMON


def kind(who: str | None = None) -> str:
    """Why the run happened, in the words the panel uses.

    The daemon is a scheduled script of the machine: its runs say so, the
    same as the runs of the scripts of ``bin/``. The runs of the app's own
    thread are scheduled runs.
    """
    return "external" if is_daemon(who) else "scheduled"
