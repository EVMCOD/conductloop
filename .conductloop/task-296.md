# Task #296

**The number this task moves:** Extract Teams/Members/Hierarchy Routes into routes_teams_org.py & Bring server.py into mypy-ratchet.txt with 0 Errors

**The task:** Extract Teams/Members/Hierarchy Routes into routes_teams_org.py & Bring server.py into mypy-ratchet.txt with 0 Errors

**What was asked:** Decompose the legacy inline Teams, Members, Orgchart, and Hierarchy routes out of `ops_dashboard/server.py` into a dedicated Zero-500 module `ops_dashboard/routes_teams_org.py`, remove dead duplicate branches in `server.py` (including duplicate `/api/teams`, `/api/members`, and duplicate `_clear_session_cookie`), and fix all remaining 37 `mypy` errors in `ops_dashboard/server.py` so `ops_dashboard/server.py` itself is added to `scripts/mypy-ratchet.txt` with 0 errors! Requirements: 1. Inspect `ops_dashboard/server.py` around: - lines 570–618 (notice the duplicate `elif path == "/api/teams":`…
