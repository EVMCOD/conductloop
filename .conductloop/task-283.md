# Task #283

**The number this task moves:** Create `ops_dashboard/routes_webhooks.py` (registered in `routes_meta.py`) with Zero-500 endpoints:

**The task:** Add Signed Inbound Webhooks (HMAC-SHA256) to trigger TaskFlows (inspired by Hermes 1.0 & OpenClaw 2.0)

**What was asked:** Implement Signed Inbound Webhooks (HMAC-SHA256 via `X-Webhook-Signature-V2`) in ConductLoop so external services (GitHub, Stripe, Linear, Zapier) can securely trigger TaskFlows, inspired by Hermes Agent 1.0 (`X-Webhook-Signature-V2`) and OpenClaw 2.0 (timing-attack-resistant verification). Requirements: 1. Inspect `ops_dashboard/taskflows.py`, `ops_dashboard/routes_taskflows.py`, `ops_dashboard/routes_meta.py`, `ops_dashboard/migrations.py`, and `ops_dashboard/web/workflows.html`, `workflows.js`, `workflows.css`, `i18n/workflows.en.json`, `i18n/workflows.es.json`. 2. Add a clean migration…
