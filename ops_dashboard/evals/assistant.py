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

The assistant also speaks first (plan step 7): the case can run heartbeats
(``beats``: the hour of each one, today or ``day`` days later) with the REAL
``nudges.beat``, after the business, the calendar and, if the case asks for
one, a write that has been waiting for the owner (``pending_write_minutes``,
through the REAL ``connector_actions.request_write`` and the mail of the shop
of the business exam). What each beat told goes to ``beats``.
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
    from .. import briefing, calendar_sync, db_decisions, db_usertodos, email_inbox, tools

    fx = _assistant_fixtures(case)
    old_tz = os.environ.get("TZ")
    _set_tz(str(fx.get("tz") or DEFAULT_TZ))
    out: dict[str, Any] = {"briefing": "", "beats": [], "errors": []}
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

        # The reminders the owner asked for in the chat: written with the REAL
        # tool of the agents (``create_todo``), with the day it is due.
        for item in fx.get("chat_todos") or []:
            due = item.get("due")
            day = today + dt.timedelta(days=1) if due == "tomorrow" else today
            res = tools.call("create_todo", {"text": str(item["text"]), "project": _business.PROJECT_KEY,
                                             "due": day.isoformat(), "confirm": True})
            if not res.get("ok"):
                out["errors"].append("create_todo: " + str(res.get("error")))

        # The mailbox of the owner, without a server: the fake answers what
        # ``fetch_inbox`` would, and every message is sorted by the REAL
        # classifier. A case without mail has no mailbox at all.
        beats = [b for b in (fx.get("beats") or []) if isinstance(b, dict)]
        if beats:
            try:
                out["beats"] = _run_beats(beats, fx, today, patches)
            except Exception as e:                    # noqa: BLE001 - the case fails, not the suite
                out["errors"].append("beats: " + type(e).__name__ + ": " + str(e))

        mail = [dict(m) for m in fx.get("mail") or []]
        for m in mail:
            m["category"] = email_inbox.classify_email(m.get("subject"), m.get("from"), m.get("snippet"))
        mail_error = fx.get("mail_error")

        def _fake_fetch(limit: object = email_inbox.DEFAULT_LIMIT) -> dict:
            if mail_error:
                return {"ok": False, "error": str(mail_error.get("error") or "imap_error"),
                        "message": str(mail_error.get("message") or "")}
            return {"ok": True, "messages": mail, "counts": email_inbox.count_by_category(mail)}

        real_configured, real_fetch = email_inbox.is_configured, email_inbox.fetch_inbox
        email_inbox.is_configured = lambda: bool(mail or mail_error)  # type: ignore[assignment]
        email_inbox.fetch_inbox = _fake_fetch  # type: ignore[assignment]
        try:
            out["briefing"] = briefing.compose(today)
        except Exception as e:                        # noqa: BLE001 - the case fails, not the suite
            out["errors"].append("briefing: " + type(e).__name__ + ": " + str(e))
        finally:
            email_inbox.is_configured, email_inbox.fetch_inbox = real_configured, real_fetch  # type: ignore[method-assign]
    finally:
        _set_tz(old_tz)
    return _checks.Outcome(assistant=out)


def _beat_time(beat: dict, today: dt.date) -> int:
    """The moment of one heartbeat: ``at`` (HH:MM, the owner's clock), ``day`` days after today."""
    hour, minute = (int(x) for x in str(beat.get("at") or "10:00").split(":"))
    day = today + dt.timedelta(days=int(beat.get("day") or 0))
    return int(dt.datetime.combine(day, dt.time(hour, minute)).timestamp())


def _run_beats(beats: list[dict], fx: dict, today: dt.date, patches: Any) -> list[list[str]]:
    """Run the heartbeats of the case and say what each one told."""
    from .. import connector_actions, connector_store, nudges
    from .. import connector_registry as registry

    first = _beat_time(beats[0], today)
    waited = fx.get("pending_write_minutes")
    if waited is not None:
        patches.setattr(registry, "_REGISTRY",
                        dict(registry._REGISTRY) | {_business.TRUST_CONNECTOR: _business._trust_spec()})
        connector_store.upsert_account(_business.TRUST_CONNECTOR, status="connected", permission="write",
                                       connected_at=first)
        connector_actions.request_write(_business.TRUST_CONNECTOR, _business.TRUST_ACTION,
                                        {"to": "customer@example.com"}, now=first - int(waited) * 60)
    return [[n["text"] for n in nudges.beat(now=_beat_time(b, today))] for b in beats]
