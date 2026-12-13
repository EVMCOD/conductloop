# Task #191

**The number this task moves:** no malformed client payload can ever trigger a 500 Internal Server Error:

**The task:** Harden /api/leads and /api/learning write endpoints against malformed inputs (zero-500)

**What was asked:** Audit and harden write endpoints in ops_dashboard/routes_leads.py and ops_dashboard/routes_learning.py so no malformed client payload can ever trigger a 500 Internal Server Error: 1. Ensure malformed JSON bodies, wrong types (e.g. non-dict JSON, string where int/bool expected, negative or non-numeric IDs, missing required fields), and unknown lead/rule/observation IDs always return structured 400 or 404 JSON responses with clear error codes. 2. Ensure all SQL queries touched remain strictly parameterized. 3. Add targeted fuzz/edge-case tests in tests/test_leads_learning_zero500.py covering…
