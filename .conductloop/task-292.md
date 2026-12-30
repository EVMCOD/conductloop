# Task #292

**The number this task moves:** - Accessible to local loopback AND authenticated paired devices (follow the repo's paired-device auth check in `server.py` rather than blocking paired phones with `local_only`, while still refusing…

**The task:** Add Mobile Companion View (/mobile) & Paired-Device Overview API (GET /api/mobile/overview) for QR Phone Pairing

**What was asked:** Build a thumb-friendly Mobile Companion experience (`/mobile` + `GET /api/mobile/overview`) in ConductLoop so that scanning the Pair Phone QR gives the user an instant mobile remote-control cockpit (inspired by OpenClaw 2.0's QR Mobile Companion and Hermes 1.0's remote control). Requirements: 1. Inspect how QR phone pairing, static pages, auth/session cookies for paired devices, `/api/sessions`, `/api/capture`, and `/api/connectors/health` work in `ops_dashboard/` (e.g., `server_static.py`, `server.py`, `routes_meta.py`, `routes_sessions.py`, `web/app-nav.js`, `tests/test_csp_static.py`,…
