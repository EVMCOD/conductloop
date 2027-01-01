# Task #312

**The number this task moves:** .venv/bin/python -m ops_dashboard.evals run --suite assistant-morning (must be 4/4)

**The task:** 9.2 The agenda is in the zone of the owner

**What was asked:** The number this task moves: the assistant exam (suite assistant-morning) goes from 2/4 to 4/4, and its two cases about the hour of the calendar become required. You work in the ConductLoop repo (Python). The morning briefing shows the agenda at the wrong hour: ops_dashboard/calendar_sync.py ignores the TZID of an event and agenda() cuts the day and writes the hour in UTC, so a call at 09:00 in Madrid is shown at 08:00 and a call at 00:30 falls on the day before. Fix it: the agenda is in the zone of the owner (the local zone of the machine: this is a desktop app). Do EXACTLY these steps, in…
