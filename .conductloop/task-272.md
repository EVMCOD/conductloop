# Task #272

**The number this task moves:** Add Zero-500 HTTP endpoints:

**The task:** Add Project Workspace Custom Instructions & Project Memory auto-injected in Chat (inspired by ChatGPT Projects)

**What was asked:** Implement ChatGPT Projects-style Persistent Workspaces (per-project Custom Instructions & Project Memory notes automatically injected into Chat turns) in ConductLoop. Requirements: 1. Inspect how projects and project-scoped chat threads work in `ops_dashboard/` (e.g., `migrations.py`, `db_projects.py` or `db.py`, `team_chat.py`, `routes_chat.py` or `routes_meta.py`, and `ops_dashboard/web/chat.html`, `chat.js`, `chat.css`, `i18n/chat.en.json`, `i18n/chat.es.json`). 2. Add a clean migration (next schema version) creating a `project_workspaces` table (keyed by `project_key`, storing…
