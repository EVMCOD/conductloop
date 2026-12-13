# Task #192

**The number this task moves:** no malformed client payload can ever trigger a 500 Internal Server Error:

**The task:** Harden /api/workflows and /api/email write endpoints against malformed inputs (zero-500)

**What was asked:** Audit and harden write endpoints in ops_dashboard/routes_workflows.py and ops_dashboard/routes_email.py (or the relevant workflow/email route modules) so no malformed client payload can ever trigger a 500 Internal Server Error: 1. Ensure malformed JSON bodies, non-dict JSON, wrong field types (e.g. non-int port/daily_limit, negative values, empty/invalid workflow IDs), and unknown workflow/draft IDs always return structured 400 or 404 JSON responses with clear error codes. 2. Ensure all SQL queries touched remain strictly parameterized and no secrets/passwords are ever leaked in error…
