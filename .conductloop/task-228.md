# Task #228

**The number this task moves:** - The `token-pagerduty` eval suite (2 required
cases, 5 documents ingested, 0 upstream writes): every token connector now has
an offline eval suite of its own, 37 of 37 (it was 36 of 36).

**The task:** Add PagerDuty read-only token connector to connectors_token/

**What was asked:** Add a new read-only PagerDuty incident connector following
the exact pattern of ops_dashboard/connectors_token/sentry.py and
bitbucket.py, and register it in ops_dashboard/connectors_token/__init__.py:
1. Create ops_dashboard/connectors_token/pagerduty.py using the base
TokenConnector interface: - Authenticate with a user-provided PagerDuty API
Token (stored in OS Keychain; never log or echo the token; send via
Authorization: Token token=<token> and Accept:
application/vnd.pagerduty+json;version=2). - Validate connection via GET
https://api.pagerduty.com/users/me with clear error messages on 401/403. -
Sync recent incidents via GET
https://api.pagerduty.com/incidents?limit=25&sort_by=created_at:desc and
services via GET https://api.pagerduty.com/services?limit=25 into clean
searchable Brain documents (read-only, strictly no writes). 2. Register
PagerDuty in ops_dashboard/connectors_token/__init__.py so it appears
automatically in /connectors. 3. Add recorded fixture in
tests/fixtures/token/pagerduty/recorded.json, eval in
docs/evals/token-pagerduty.json, and targeted unit tests in
tests/test_connector_pagerduty.py covering connection test (200 & 401), sync
of incidents & services, and zero token leakage.

**What was done:** the credential of PagerDuty is one API token, and
PagerDuty does not take it in a plain `Bearer` header: it wants
`Authorization: Token token=<token>`, together with the header that says
which version of the API is asked for (`Accept:
application/vnd.pagerduty+json;version=2`). So the connector reads its own
credential (like the GitLab one), keeps the token in the parts of the
credential and sends those two headers itself: the token never appears in a
URL, a body or a document, and it is never echoed back in an error (a paste
the connector cannot read is refused with `bad_token` before anything is
stored). The connection is tested with `GET /users/me` (the token is accepted
and the account answers) and the sync reads `GET /incidents?limit=25&sort_by=created_at:desc`
and `GET /services?limit=25`. Each incident and each service becomes one
clean, untrusted document (status, urgency, priority, the service it belongs
to, its summary and when it was last updated, with its html link), all
searchable by the brain; the read stops at its cap and the sync says it is
not complete when there may be more behind (`more` in the answer). The
connector declares a single read action, so nothing can be written to
PagerDuty from the app.
