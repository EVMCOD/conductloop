"""The agenda is in the zone of the owner.

A time with Z is UTC, a time with a TZID is in that zone, a floating time is
in the zone of the owner, and an all-day event falls on its date in any zone.
The zone of the owner is pinned in each test and restored after it."""
from __future__ import annotations

import os
import time
from datetime import date

import pytest


@pytest.fixture()
def cal(tmp_path, monkeypatch):
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(tmp_path / "c.db"))
    import ops_dashboard.db as _db
    monkeypatch.setattr(_db, "DB_PATH", tmp_path / "c.db")
    _db.init_db()
    old = os.environ.get("TZ")

    def zone(name: str) -> None:
        os.environ["TZ"] = name
        time.tzset()

    yield zone
    if old is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = old
    time.tzset()


def _import(tmp_path, *events):
    from ops_dashboard import calendar_sync
    path = tmp_path / "c.ics"
    path.write_text("BEGIN:VCALENDAR\n" + "".join(events) + "END:VCALENDAR\n", encoding="utf-8")
    calendar_sync.import_ics(str(path))
    return calendar_sync


def _ev(uid: str, dtstart: str, summary: str) -> str:
    return f"BEGIN:VEVENT\nUID:{uid}\n{dtstart}\nSUMMARY:{summary}\nEND:VEVENT\n"


def test_an_event_with_a_zone_keeps_its_hour(cal, tmp_path):
    cal("Europe/Madrid")
    cs = _import(tmp_path, _ev("a", "DTSTART;TZID=Europe/Madrid:20270115T090000", "Call"))
    assert cs.agenda(date(2027, 1, 15)) == [{"title": "Call", "time": "09:00", "all_day": False}]


def test_an_event_in_another_zone_is_shown_at_the_hour_of_the_owner(cal, tmp_path):
    cal("Europe/Madrid")
    cs = _import(tmp_path, _ev("b", "DTSTART;TZID=America/New_York:20270115T090000", "NY call"))
    assert cs.agenda(date(2027, 1, 15))[0]["time"] == "15:00"


def test_a_utc_event_is_shown_at_the_hour_of_the_owner(cal, tmp_path):
    cal("Europe/Madrid")
    cs = _import(tmp_path, _ev("c", "DTSTART:20270715T090000Z", "Summer standup"))
    assert cs.agenda(date(2027, 7, 15))[0]["time"] == "11:00"


def test_a_floating_event_is_in_the_zone_of_the_owner(cal, tmp_path):
    cal("Europe/Madrid")
    cs = _import(tmp_path, _ev("d", "DTSTART:20270115T093000", "Floating"))
    assert cs.agenda(date(2027, 1, 15))[0]["time"] == "09:30"


def test_a_late_event_stays_on_its_day(cal, tmp_path):
    cal("Europe/Madrid")
    cs = _import(tmp_path, _ev("e", "DTSTART;TZID=Europe/Madrid:20270115T003000", "Late"))
    assert [a["title"] for a in cs.agenda(date(2027, 1, 15))] == ["Late"]
    assert cs.agenda(date(2027, 1, 14)) == []


def test_an_all_day_event_is_on_its_date_in_any_zone(cal, tmp_path):
    for name in ("Europe/Madrid", "America/Los_Angeles", "Asia/Tokyo"):
        cal(name)
        cs = _import(tmp_path, _ev("f", "DTSTART;VALUE=DATE:20270115", "Offsite"))
        assert [a["title"] for a in cs.agenda(date(2027, 1, 15))] == ["Offsite"], name
        assert cs.agenda(date(2027, 1, 14)) == [], name
        assert cs.agenda(date(2027, 1, 16)) == [], name


def test_an_unknown_zone_falls_back_to_the_zone_of_the_owner(cal, tmp_path):
    cal("Europe/Madrid")
    cs = _import(tmp_path, _ev("g", "DTSTART;TZID=Nowhere/Atlantis:20270115T090000", "Odd"))
    assert cs.agenda(date(2027, 1, 15))[0]["time"] == "09:00"
