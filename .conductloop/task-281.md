# Task #281

**The number this task moves:** Add a Zero-500 local-only endpoint `GET /api/sessions/<session_id>/diff` (supporting optional `?max_bytes=` validated as positive int, clamped to 1024..200000, default 32768):

**The task:** Add Live Diff Viewer API (GET /api/sessions/<id>/diff) & UI in /sessions (inspired by Claude Code /diff)

**What was asked:** Implement a Live Diff Viewer for agent sessions in ConductLoop's `/sessions` UI and API, inspired by Claude Code's `/diff` panel. Requirements: 1. Inspect `ops_dashboard/routes_sessions.py`, `ops_dashboard/sessions/`, and `ops_dashboard/web/sessions.html`, `sessions.js`, `sessions.css`, `i18n/sessions.en.json`, `i18n/sessions.es.json`. 2. Add a Zero-500 local-only endpoint `GET /api/sessions/<session_id>/diff` (supporting optional `?max_bytes=` validated as positive int, clamped to 1024..200000, default 32768): - Looks up the session by numeric `session_id` (non-numeric or unknown id → clean…
