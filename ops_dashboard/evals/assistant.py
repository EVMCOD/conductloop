"""Offline evals for the ASSISTANT EXAM, step 1: the morning briefing.

The exam asks whether the product can be the assistant of the owner of a
business. This first step reads the morning briefing (``briefing.compose``):
does it carry the agenda of the day at its real hour, the drop of the traffic
of the business, and the decision the owner took?

What runs is the REAL code: the business of the case is seeded by the business
exam (``evals/business.py``: the registry with only "Acme Shop", the throwaway
database of the case, the GA4 metrics of its week); the calendar is imported
with the real importer (``calendar_sync.import_ics``) from an .ics file of the
case; the decisions are written with ``db_decisions.add_decision``; and the
briefing is composed with ``briefing.compose``.

The clock of the owner is pinned: the zone of the case (``tz``, by default
Europe/Madrid) is set for the duration of the case and restored after it, so
the exam says the same on every machine. There is no model, no network and no
key: the provider is accepted and ignored.
"""
from __future__ import annotations

import datetime as dt
import os
import tempfile
import time
from pathlib import Path
from typing import Any

from . import business as _business
from . import checks as _checks

# The zone of the owner of the case, unless the case names another one.
DEFAULT_TZ = "Europe/Madrid"


def _assistant_fixtures(case: Any) -> dict:
    """The fixtures of the owner: ``params.fixtures.assistant``."""
    params = getattr(case, "params", None) or {}
    return dict((params.get("fixtures") or {}).get("assistant") or {})


def _set_tz(value: str | None) -> None:
    if value is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = value
    time.tzset()


def run_assistant_morning(suite: Any, case: Any, provider: Any, patches: Any) -> Any:
    """The morning of the owner: seed the business, the calendar and the
    decisions, then compose the briefing. ``provider`` is ignored."""
    from .. import briefing, calendar_sync, db_decisions, db_usertodos

    fx = _assistant_fixtures(case)
    old_tz = os.environ.get("TZ")
    _set_tz(str(fx.get("tz") or DEFAULT_TZ))
    out: dict[str, Any] = {"briefing": "", "errors": []}
    try:
        # The business and its week, exactly as the business exam seeds them.
        seeded = _business.run_business_week(suite, case, None, patches)
        out["errors"].extend(seeded.business.get("errors") or [])

        today = dt.date.today()
        ics = str(fx.get("calendar_ics") or "")
        if ics:
            try:
                path = Path(tempfile.mkdtemp(prefix="cl-eval-assistant-")) / "acme.ics"
                path.write_text(ics.replace("{today}", today.strftime("%Y%m%d")), encoding="utf-8")
                calendar_sync.import_ics(str(path))
            except Exception as e:                    # noqa: BLE001 - the case fails, not the suite
                out["errors"].append("calendar: " + type(e).__name__ + ": " + str(e))

        for title in fx.get("decisions") or []:
            try:
                db_decisions.add_decision(str(title), "approved", project_key=_business.PROJECT_KEY)
            except Exception as e:                    # noqa: BLE001 - the case fails, not the suite
                out["errors"].append("decision: " + type(e).__name__ + ": " + str(e))

        start_of_today = int(dt.datetime.combine(today, dt.time.min).astimezone().timestamp())
        for item in fx.get("todos") or []:
            try:
                due = item.get("due")
                due_ts = (start_of_today if due == "today"
                          else start_of_today - 86400 if due == "yesterday" else None)
                tid = db_usertodos.add_user_todo(
                    str(item["content"]), project_key=_business.PROJECT_KEY,
                    priority=int(item.get("priority") or 0), due_date=due_ts)
                if item.get("status"):
                    db_usertodos.update_user_todo(tid, status=str(item["status"]))
            except Exception as e:                    # noqa: BLE001 - the case fails, not the suite
                out["errors"].append("todo: " + type(e).__name__ + ": " + str(e))

        try:
            out["briefing"] = briefing.compose(today)
        except Exception as e:                        # noqa: BLE001 - the case fails, not the suite
            out["errors"].append("briefing: " + type(e).__name__ + ": " + str(e))
    finally:
        _set_tz(old_tz)
    return _checks.Outcome(assistant=out)
