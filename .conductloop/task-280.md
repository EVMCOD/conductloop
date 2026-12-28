# Task #280

**The number this task moves:** In `ops_dashboard/routes_skills_workshop.py`, add Zero-500 local-only endpoint `GET /api/skills/doctor` (supporting optional `?warn_tokens=` validated cleanly as positive int, returning clean 400 on…

**The task:** Add Skill Doctor (token budget & health analyzer) API + UI in /workflows (inspired by Claude Code /skill-doctor)

**What was asked:** Implement Skill Doctor — a context-window token budget & health analyzer for ConductLoop's Skill Workshop, inspired by Claude Code's `/skill-doctor`. Requirements: 1. Inspect `ops_dashboard/skills/workshop.py`, `ops_dashboard/routes_skills_workshop.py`, and `ops_dashboard/web/workflows.html`, `workflows.js`, `workflows.css`, `i18n/workflows.en.json`, `i18n/workflows.es.json`. 2. In `ops_dashboard/skills/workshop.py`, add `diagnose_skills(warn_tokens: int = 1500) -> dict` that analyzes all enabled and disabled skills (both built-in and custom): - Estimates token cost per skill cleanly (e.g.,…
