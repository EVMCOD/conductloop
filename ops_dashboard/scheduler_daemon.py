"""The daemon of the scheduler: the tick that does not need the window.

The scheduler of the app (``ops_dashboard/scheduler.py``) is a thread of the
app's process: the server starts it and the server stops it with the window.
Every job that lives in it — the backup, the maintenance of the learning, the
briefing, the daily note — and every **job of the agent** ran only while the
app was open. A job of the agent at three in the morning ran at three in the
morning only if the window was open; otherwise it ran late, when the app woke
up.

This module is the other half: **the same tick** (``scheduler.tick()``), run
by a process of its own that launchd keeps alive, every thirty seconds. Not a
second implementation of the schedule — two implementations are two truths,
and the one that is wrong is the one nobody reads. The daemon calls the same
function the app's thread calls, and the claim of the minute
(``scheduler.claim_minute``) is what keeps the two apart: a slot never
starts two sessions, and a job of the agent never runs twice.

What the daemon does **not** do:

* **it does not start the chat channels.** The Telegram poller belongs to the
  app: two pollers reading the same bot is an error Telegram itself reports.
  The daemon calls ``scheduler.tick()`` and never the ``Scheduler`` class,
  which is the one that starts the channels.
* **it does not open a window.** It is a process, not an app: no server, no
  port, no browser.
* **it does not hold the database.** The app has it open; the daemon uses the
  same short transactions as everything else (WAL, a busy timeout, a
  connection per operation) and never keeps a write lock.

The daemon writes its runs the way the scheduled scripts of the machine do
(``kind="external"``), so the panel shows where the work came from: the app
or the daemon.

The machine runs it with ``bin/ops_scheduler_daemon.sh`` (a LaunchAgent of
the user, like the ones the machine already has), so it survives a reboot.
"""
from __future__ import annotations

import logging
import os
import signal
import threading
from datetime import datetime

log = logging.getLogger("conductloop.scheduler_daemon")

# How often the daemon ticks. The same thirty seconds the app's thread uses:
# a cron only fires in its own minute, and the tick is what reaches it.
INTERVAL = 30.0

# The name of the environment variable that says who is ticking. The daemon
# sets it before the first tick, so every run it writes says "daemon".
TICKER_ENV = "OPS_TICKER"


def tick_once(now: datetime | None = None) -> list[dict]:
    """One tick of the scheduler: the same code the app uses.

    The tick is the whole truth of the schedule: the chores of the app, the
    jobs of the agent, the recovery of the slots missed. The daemon calls it
    and nothing else.

    The tick is told who is ticking (``daemon``), so every run it writes
    says it and the panel can tell where the work came from.
    """
    from . import scheduler

    return scheduler.tick(now, ticker="daemon")


def run_forever(*, interval: float = INTERVAL, stop_event: threading.Event | None = None,
                max_ticks: int | None = None) -> int:
    """Tick every ``interval`` seconds until the daemon is told to stop.

    ``max_ticks`` stops the loop after that many ticks: it is what the tests
    use to run the daemon without waiting for half a minute.

    A tick that fails does not kill the daemon: the failure is written down
    and the next tick goes on, because a daemon that dies on the first
    problem is a daemon that works only on a good day.
    """
    stop = stop_event or threading.Event()
    ticks = 0
    # The daemon says who it is before the first tick: every run it writes
    # says "daemon", so the panel can tell where the work came from.
    os.environ[TICKER_ENV] = "daemon"
    log.info("the daemon of the scheduler started, interval=%.1fs", interval)
    while not stop.is_set():
        try:
            tick_once()
        except Exception:
            log.exception("the tick of the daemon failed")
        ticks += 1
        if max_ticks is not None and ticks >= max_ticks:
            break
        stop.wait(interval)
    log.info("the daemon of the scheduler stopped after %d tick(s)", ticks)
    return ticks


def prepare() -> None:
    """Prepare the process of the daemon: who it is, and the database.

    The database is prepared once, at the start: the daemon may be the only
    thing that runs on this machine (the app closed, the person asleep), and
    a tick against a database that does not exist yet is a tick that does
    nothing. The preparation is the same one the app does, and it is
    wrapped: a database that is held by the app must not stop the daemon
    from starting — the next tick will find it.
    """
    os.environ[TICKER_ENV] = "daemon"
    try:
        from . import db

        db.init_db(backup_before_upgrade=False)
    except Exception:
        log.warning("the database of the daemon could not be prepared",
                    exc_info=True)


def main(argv: list[str] | None = None) -> int:
    """The entry point of the daemon: ``python -m ops_dashboard.scheduler_daemon``.

    It runs until it is told to stop (SIGTERM, which is what launchd sends
    when the machine shuts down, or SIGINT, which is what a person sends
    with Ctrl-C).
    """
    import argparse

    parser = argparse.ArgumentParser(
        prog="ops_dashboard.scheduler_daemon",
        description="The tick of the scheduler, without the app open.")
    parser.add_argument("--interval", type=float, default=INTERVAL,
                        help="seconds between ticks (default: %(default)s)")
    args = parser.parse_args(argv)

    try:
        from .logging_setup import setup_logging

        setup_logging()
    except Exception:
        logging.basicConfig(level=logging.INFO)

    prepare()
    stop = threading.Event()

    def _stop(_signum, _frame) -> None:
        stop.set()

    for name in ("SIGTERM", "SIGINT"):
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        try:
            signal.signal(sig, _stop)
        except (ValueError, OSError):    # not the main thread, or not supported
            pass

    run_forever(interval=max(1.0, float(args.interval)), stop_event=stop)
    return 0


if __name__ == "__main__":       # pragma: no cover - the entry point
    raise SystemExit(main())
