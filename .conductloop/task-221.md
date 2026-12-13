# Task #221

**The number this task moves:** - Validate the connection via GET
https://api.typeform.com/me with clear error messages on 401/403, and sync the 25
most recent forms and the 10 most recent responses of the 3 most recent forms into
the vault (the `token-typeform` eval suite: 2 required cases, 6 documents ingested,
0 upstream writes).

**The task:** Add Typeform read-only token connector to connectors_token/

**What was asked:** Add a new read-only Typeform connector following the exact pattern of
ops_dashboard/connectors_token/calendly.py and plausible.py, and register it in
ops_dashboard/connectors_token/__init__.py: 1. Create ops_dashboard/connectors_token/typeform.py
using the base TokenConnector interface: - Authenticate with a user-provided Typeform Personal
Access Token (stored in OS Keychain; never log or echo the token; send via
Authorization: Bearer <token>). - Validate connection via GET https://api.typeform.com/me with
clear error messages on 401/403. - Sync recent forms via GET
https://api.typeform.com/forms?page_size=25 and recent responses for top forms via GET
https://api.typeform.com/forms/{form_id}/responses?page_size=10 (capped cleanly) into clean
searchable Brain documents (read-only, strictly no writes). 2. Register Typeform in
ops_dashboard/connectors_token/__init__.py so it appears automatically in /connectors. 3. Add
recorded fixture in tests/fixtures/token/typeform/recorded.json, eval in
docs/evals/token-typeform.json, and targeted unit tests in tests/test_connector_typeform.py
covering connection test (200 & 401), sync of forms & responses, and zero token leakage.

**What was done:** the credential of Typeform is a single personal access token, so it travels
only in `Authorization: Bearer <token>`: never in a URL, a body or a document. The connection
is tested with `GET /me` (the account the token belongs to) and the sync reads
`GET /forms?page_size=25` and, for the three most recent forms,
`GET /forms/{form_id}/responses?page_size=10`. Each form becomes one clean, untrusted
document (title, id, dates, fields and public link) and each response one more (the
question and the answer, one line per question), all searchable by the brain; the read
stops at its caps and the sync says it is not complete when there may be more behind.
The connector declares a single read action, so nothing can be written to Typeform from
the app.
