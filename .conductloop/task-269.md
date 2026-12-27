# Task #269

**The number this task moves:** Add (or extend) a clean, Zero-500 endpoint `POST /api/sessions/<session_id>/steer` accepting JSON `{"message": "..."}` that queues/records a high-priority steering instruction for that session (and…

**The task:** Add Live Session Steering / Course Correction in /sessions (inspired by OpenClaw Advisor)

**What was asked:** Implement Live Session Steering / Course Correction in ConductLoop's `/sessions` UI and API, inspired by OpenClaw's real-time Advisor / mid-run course correction feature. Requirements: 1. Inspect how sessions and session messages/notes are managed in `ops_dashboard/` (e.g., `routes_sessions.py`, `agent_sessions.py`, `db_sessions.py`, and `ops_dashboard/web/sessions.html`, `sessions.js`, `sessions.css`, `i18n/sessions.en.json`, `i18n/sessions.es.json`). 2. Add (or extend) a clean, Zero-500 endpoint `POST /api/sessions/<session_id>/steer` accepting JSON `{"message": "..."}` that queues/records…
