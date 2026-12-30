# Task #291

**The number this task moves:** In `ops_dashboard/routes_connectors.py`, add Zero-500 local-only endpoints:

**The task:** Add Background Connector Auto-Sync Scheduler API, Tick Integration & UI in /connectors

**What was asked:** Implement Background Connector Auto-Sync in ConductLoop so connected read-only token connectors can sync automatically on a recurring interval (`off`, `every_15m`, `hourly`, `daily`), completing item #1 of the Connector Health roadmap. Requirements: 1. Inspect `ops_dashboard/connector_health.py`, `ops_dashboard/connectors_token/base.py`, `ops_dashboard/routes_connectors.py`, `ops_dashboard/scheduler.py`, `ops_dashboard/migrations.py`, and `ops_dashboard/web/connectors.html`, `connectors.js`, `connectors.css`, `i18n/connectors.en.json`, `i18n/connectors.es.json`. 2. In…
