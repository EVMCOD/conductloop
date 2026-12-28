# Task #284

**The number this task moves:** Add Zero-500 local-only endpoint `GET /api/brain/cache-stats` (supporting optional `?days=` validated as positive int 1..365, default 30

**The task:** Add Prompt Cache & Cost Savings Analytics API (GET /api/brain/cache-stats) + UI Card (inspired by Hermes 1.0 & OpenClaw 2.0)

**What was asked:** Implement a Prompt Cache & Cost Savings Analytics endpoint and UI card in ConductLoop, inspired by Hermes 1.0 and OpenClaw 2.0's prompt-caching observability. Requirements: 1. Inspect `ops_dashboard/brain_analytics.py`, `ops_dashboard/brain_cache.py`, `ops_dashboard/routes_meta.py`, `ops_dashboard/routes_brain.py`, and `ops_dashboard/web/brain.html` (or `jobs.html`), its JS/CSS, and its EN/ES i18n JSONs. 2. In `ops_dashboard/brain_analytics.py`, add `cache_stats(days: int = 30) -> dict` that aggregates prompt-cache metrics from the existing DB tables (gracefully returning zeroed metrics if…
