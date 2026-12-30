# Task #286

**The number this task moves:** a failure never crashes the scheduler) into the app's background scheduler tick, AND expose a Zero-500 local-only endpoint `POST /api/taskflows/tick` (optional JSON `{"max_runs": 3}`)

**The task:** Add TaskFlow Background Executor & Recurring Schedule Runner (tick integration + run status lifecycle)

**What was asked:** Wire ConductLoop's TaskFlow runs (`taskflow_runs`) and Recurring TaskFlow Schedules (`taskflow_schedules`) into real background execution and the scheduler tick, completing the end-to-end autonomous loop for 1-click TaskFlows, Scheduled TaskFlows, and Inbound Webhooks. Requirements: 1. Inspect `ops_dashboard/taskflows.py`, `ops_dashboard/routes_taskflows.py`, `ops_dashboard/scheduler.py` (or wherever `tick()` / `run_system_jobs` lives), `ops_dashboard/migrations.py`, and `ops_dashboard/web/workflows.js` / `i18n/workflows.*.json`. 2. Extend `taskflow_runs` (via a clean idempotent migration if…
