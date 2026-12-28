# Task #276

**The number this task moves:** Add Zero-500 endpoint `GET /api/connectors/health` returning `{"ok": true, "summary": {"total_tracked": ..., "healthy": ..., "auth_errors": ..., "errors": ...}, "connectors": [...], "alerts": [...]}`…

**The task:** Add Connector Sync History & Token Expiry Alerts API + UI in /connectors

**What was asked:** Implement Connector Sync History & Token Expiry Health Alerts in ConductLoop so users can see when each connector last synced, how many documents it ingested, and get a clear warning banner when any connector's token has expired (401/403). Requirements: 1. Inspect `ops_dashboard/routes_connectors.py`, `ops_dashboard/routes_connectors_token.py`, `ops_dashboard/connectors_token/base.py`, `ops_dashboard/migrations.py`, and `ops_dashboard/web/connectors.html`, `connectors.js`, `connectors.css`, `i18n/connectors.en.json`, `i18n/connectors.es.json`. 2. Add a clean migration (next schema version)…
