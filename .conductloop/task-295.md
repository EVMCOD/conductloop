# Task #295

**The number this task moves:** - Register Zero-500 routes on `router` for:

**The task:** Extract Legacy server.py Ledger Routes into routes_ops_ledger.py & Fix Real TypeError/AttributeError 500 Bugs

**What was asked:** Eliminate genuine latent HTTP 500 `TypeError`/`AttributeError` bugs in `ops_dashboard/server.py` and decompose the legacy inline ledger routes (`/api/code_todos*`, `/api/decisions`, `/api/decision*`, `/api/costs`, `/api/cost*`, `/api/templates*`) into a dedicated, strictly-typed Zero-500 module `ops_dashboard/routes_ops_ledger.py`. Requirements: 1. Inspect `ops_dashboard/server.py` around: - lines 619–756 (`GET /api/code_todos`, `POST /api/code_todos/done`, `GET /api/decisions`, `POST /api/decision`, `GET/PUT/DELETE /api/decision/<id>`, `GET /api/costs`, `POST /api/cost`, `DELETE…
