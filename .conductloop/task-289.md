# Task #289

**The number this task moves:** Add a Zero-500 local-only endpoint `GET /api/brain/documents` supporting optional `?q=...`, `?source=...`, and `?limit=...` (validated positive int 1..50, default 20

**The task:** Add Synced Connector & Vault Document Explorer (GET /api/brain/documents) in /brain + Cmd+K Documents Group

**What was asked:** Build a Unified Synced Knowledge & Connector Document Explorer in ConductLoop's `/brain` (and extend `GET /api/search` for `⌘K`), letting users search and filter documents ingested across all 80 native connectors and the local Vault by source. Requirements: 1. Inspect how connector-synced documents and vault documents are stored in SQLite (e.g., `ops_dashboard/connectors_token/base.py`, `ops_dashboard/db*.py`, `ops_dashboard/routes_search.py`, `ops_dashboard/routes_brain.py` / `routes_meta.py`, and `ops_dashboard/web/brain.html`, `brain.js`, `brain.css`, `i18n/brain.en.json`,…
