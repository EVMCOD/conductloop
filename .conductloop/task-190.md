# Task #190

**The number this task moves:** no malformed client payload can ever trigger a 500 Internal Server Error:

**The task:** Harden /api/sessions and /api/jobs write endpoints against malformed inputs (zero-500)

**What was asked:** Audit and harden write endpoints in ops_dashboard/routes_sessions.py and ops_dashboard/routes_jobs.py so no malformed client payload can ever trigger a 500 Internal Server Error: 1. Ensure malformed JSON bodies, wrong types (e.g. string where int/list expected, negative or non-numeric IDs, missing required fields), and unknown session/job IDs always return structured 400 or 404 JSON responses with clear error codes. 2. Ensure all SQL queries touched remain strictly parameterized. 3. Add targeted fuzz/edge-case tests in tests/test_sessions_jobs_zero500.py covering malformed JSON, wrong field…
