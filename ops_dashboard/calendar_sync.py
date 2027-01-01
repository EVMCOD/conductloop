"""Calendar import (ICS) + agenda.

Imports events from an iCalendar (.ics) file or URL — as exported by Google
Calendar, Apple Calendar, etc. — into ``calendar_events`` so the morning
briefing can surface today's agenda. Minimal, dependency-free VEVENT parser:
handles SUMMARY + DTSTART (date and datetime forms).
"""
from __future__ import annotations

import logging
import re
import time
from datetime import UTC, date, datetime, timedelta
from datetime import time as dtime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import db

log = logging.getLogger("conductloop.calendar")

_UNFOLD = re.compile(r"\r?\n[ \t]")  # ICS line folding


def _zone(tzid: str | None) -> ZoneInfo | None:
    """The zone of an event: its TZID when Python knows it; None means the
    zone of the owner (the local zone of the machine)."""
    if tzid:
        try:
            return ZoneInfo(tzid.strip().strip('"'))
        except (ZoneInfoNotFoundError, ValueError):
            pass
    return None


def _parse_dt(val: str, tzid: str | None = None) -> tuple[int, bool]:
    """Return (epoch_seconds, all_day). Accepts YYYYMMDD or YYYYMMDDTHHMMSS[Z].

    A time with Z is UTC; a time with a TZID is in that zone; a time with
    neither ("floating") is in the zone of the owner. An all-day date is kept
    as midnight UTC of that date, and the agenda matches it by its date."""
    val = val.strip()
    if "T" in val:
        if val.endswith("Z"):
            dt = datetime.strptime(val, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        else:
            naive = datetime.strptime(val, "%Y%m%dT%H%M%S")
            zone = _zone(tzid)
            dt = naive.replace(tzinfo=zone) if zone else naive.astimezone()
        return int(dt.timestamp()), False
    dt = datetime.strptime(val, "%Y%m%d").replace(tzinfo=UTC)
    return int(dt.timestamp()), True


def parse_ics(text: str) -> list[dict]:
    text = _UNFOLD.sub("", text)  # unfold continued lines
    events = []
    for block in re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", text, re.S):
        fields: dict[str, str] = {}
        params: dict[str, dict[str, str]] = {}
        for line in block.splitlines():
            if ":" not in line:
                continue
            key, val = line.split(":", 1)
            name, *rest = key.split(";")
            name = name.strip().upper()
            fields[name] = val.strip()
            params[name] = {p.split("=", 1)[0].strip().upper(): p.split("=", 1)[1].strip()
                            for p in rest if "=" in p}
        if "DTSTART" not in fields or "SUMMARY" not in fields:
            continue
        try:
            starts_at, all_day = _parse_dt(fields["DTSTART"], params.get("DTSTART", {}).get("TZID"))
        except Exception:
            continue
        events.append({
            "uid": fields.get("UID"),
            "title": fields["SUMMARY"],
            "starts_at": starts_at,
            "all_day": all_day,
        })
    return events


def import_ics(source: str) -> dict:
    """Import events from an .ics file path or http(s) URL. Upserts by UID."""
    if source.startswith("http://") or source.startswith("https://"):
        import httpx
        text = httpx.get(source, timeout=15, follow_redirects=True).text
    else:
        from pathlib import Path
        text = Path(source).expanduser().read_text(encoding="utf-8")
    events = parse_ics(text)
    now = int(time.time())
    with db.get_connection() as conn:
        for e in events:
            conn.execute(
                "INSERT INTO calendar_events (uid, title, starts_at, all_day, source, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(uid) DO UPDATE SET title=excluded.title, "
                "starts_at=excluded.starts_at, all_day=excluded.all_day",
                (e["uid"], e["title"], e["starts_at"], 1 if e["all_day"] else 0, source, now),
            )
        conn.commit()
    log.info("imported %d calendar events from %s", len(events), source)
    return {"imported": len(events), "source": source}


def agenda(day: date | None = None) -> list[dict]:
    """Events of the given day (default today) in the zone of the owner.

    A timed event falls on the local day it starts and shows its local hour;
    an all-day event falls on its date, whatever the zone. All-day events
    first, then by start time."""
    day = day or date.today()
    start = int(datetime.combine(day, dtime.min).astimezone().timestamp())
    end = int(datetime.combine(day + timedelta(days=1), dtime.min).astimezone().timestamp())
    midnight_utc = int(datetime(day.year, day.month, day.day, tzinfo=UTC).timestamp())
    with db.get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM calendar_events "
            " WHERE (all_day = 0 AND starts_at >= ? AND starts_at < ?) "
            "    OR (all_day = 1 AND starts_at = ?) "
            " ORDER BY all_day DESC, starts_at",
            (start, end, midnight_utc),
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        t = "" if d["all_day"] else datetime.fromtimestamp(d["starts_at"]).strftime("%H:%M")
        out.append({"title": d["title"], "time": t, "all_day": bool(d["all_day"])})
    return out
