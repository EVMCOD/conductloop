# Task #290

**The number this task moves:** - Add Zero-500 local-only endpoint `POST /api/leads/<lead_id>/draft-outreach` accepting optional JSON `{"tone": "concise" | "warm" | "direct", "language": "en" | "es"}`:

**The task:** Fix PyInstaller hiddenimports spec + Add 1-Click Personalized Lead Outreach Drafts in /leads

**What was asked:** Fix all missing hiddenimports in `desktop/conductloop_server.spec` so `tests/test_spec_hiddenimports.py` passes 100%, and add 1-Click Personalized Outreach / Follow-up Email Drafts in ConductLoop's `/leads` Mini-CRM. Requirements: 1. **PyInstaller Spec Completeness**: - Run `pytest tests/test_spec_hiddenimports.py tests/test_pyinstaller_connectors_spec.py tests/test_bundle_includes_the_package.py -q`, inspect every missing module in `desktop/conductloop_server.spec` (such as `connector_health`, `inbound_webhooks`, `project_workspace`, `routes_project_workspace`, `routes_safety`,…
