# Task #297

**The number this task moves:** Eliminate genuine runtime `TypeError`/`AttributeError` crash bugs discovered across 11 core runtime modules (`scheduler.py`, `daily.py`, `routes_browser.py`, `routes_taskflows.py`…

**The task:** Fix Real Runtime TypeError/AttributeError Bugs in Core Runtime Modules & Lock into mypy-ratchet.txt

**What was asked:** Eliminate genuine runtime `TypeError`/`AttributeError` crash bugs discovered across 11 core runtime modules (`scheduler.py`, `daily.py`, `routes_browser.py`, `routes_taskflows.py`, `inbound_webhooks.py`, `team_chat.py`, `credentials.py`, `db_connections.py`, `boardroom.py`, `ceo_channels.py`, `system_jobs.py`), add regression & Zero-500 tests, and lock all 11 modules into `scripts/mypy-ratchet.txt` with 0 errors! Requirements: 1. Run `mypy --follow-imports=silent ops_dashboard/scheduler.py ops_dashboard/daily.py ops_dashboard/routes_browser.py ops_dashboard/routes_taskflows.py…
