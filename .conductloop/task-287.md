# Task #287

**The number this task moves:** Wire ConductLoop's Safety Policy (`ops_dashboard/safety_policy.py`: `allows`, `is_path_blocked`, `is_command_blocked`) into real runtime enforcement for agent tool execution, and fix the 5 mypy…

**The task:** Enforce Safety Policy & Custom Block Rules at Runtime + Fix mypy ratchet in routes_meta.py

**What was asked:** Wire ConductLoop's Safety Policy (`ops_dashboard/safety_policy.py`: `allows`, `is_path_blocked`, `is_command_blocked`) into real runtime enforcement for agent tool execution, and fix the 5 mypy ratchet errors in `ops_dashboard/routes_meta.py` plus the `sys.modules` cleanup in `tests/test_connector_registration_is_frozen_safe.py`. Requirements: 1. **Runtime Guardrail Enforcement**: - Inspect how ConductLoop's built-in / chat / session tool execution runs shell commands, writes files, browses pages, sends emails, or fires webhooks in `ops_dashboard/` (e.g., `safety_policy.py`, `team_chat.py`,…
