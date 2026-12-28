# Task #277

**The number this task moves:** Add Zero-500 HTTP endpoints (in `ops_dashboard/routes_safety.py`, registered in `routes_meta.py`, local-only):

**The task:** Add Agent Safety & Tool Allowlist Policy API + Presets UI in /settings (inspired by OpenClaw 2.0 Guardrails)

**What was asked:** Implement an Agent Safety & Tool Allowlist Policy API and UI in ConductLoop's `/settings`, inspired by OpenClaw 2.0's tool allowlists and enterprise guardrails. Requirements: 1. Inspect `ops_dashboard/routes_meta.py`, `ops_dashboard/migrations.py`, and `ops_dashboard/web/settings.html`, `settings.js`, `settings.css`, `i18n/settings.en.json`, `i18n/settings.es.json` (or wherever `/settings` is served). 2. Create `ops_dashboard/safety_policy.py` defining: - Tool capability flags: `read_files` (default True), `write_workspace` (default True), `run_shell` (default True), `browser_read` (default…
