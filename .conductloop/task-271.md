# Task #271

**The number this task moves:** Add clean, Zero-500 HTTP endpoints (reusing or extending existing skill storage/tables cleanly, adding a migration if needed):

**The task:** Add Skill Workshop API & UI to create, edit, and manage reusable agent skills (inspired by OpenClaw 2.0)

**What was asked:** Implement a Skill Workshop feature in ConductLoop so users can browse, create, edit, enable/disable, and delete reusable agent skills, inspired by OpenClaw 2.0's Skill Workshop. Requirements: 1. Inspect how skills / `agent_skills` are currently stored and exposed in `ops_dashboard/` (e.g., `migrations.py`, `db_agents.py`, `skills.py`, `routes_*.py`, `ops_dashboard/web/workflows.html` or `team.html`). 2. Add clean, Zero-500 HTTP endpoints (reusing or extending existing skill storage/tables cleanly, adding a migration if needed): - `GET /api/skills` — lists all custom & built-in skills with…
