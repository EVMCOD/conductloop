# Task #229

**The number this task moves:** the `token-netlify` eval suite (2 required
cases, 3 documents ingested, 0 upstream writes): every token connector now
has an offline eval suite of its own, 38 of 38 (it was 37 of 37).

**The task:** Add Netlify read-only token connector to connectors_token/

**What was asked:** Add a new read-only Netlify connector following the
exact pattern of ops_dashboard/connectors_token/vercel.py and pagerduty.py,
and register it in ops_dashboard/connectors_token/__init__.py:
1. Create ops_dashboard/connectors_token/netlify.py using the base
TokenConnector interface: - Authenticate with a user-provided Netlify
Personal Access Token (stored in OS Keychain; never log or echo the token;
send via Authorization: Bearer <token>). - Validate connection via GET
https://api.netlify.com/api/v1/user with clear error messages on 401/403. -
Sync accessible sites via GET https://api.netlify.com/api/v1/sites?per_page=25
into clean searchable Brain documents (site name, url, custom_domain,
state, updated_at - read-only, strictly no writes). 2. Register Netlify in
ops_dashboard/connectors_token/__init__.py so it appears automatically in
/connectors. 3. Add recorded fixture in
tests/fixtures/token/netlify/recorded.json, eval in
docs/evals/token-netlify.json, and targeted unit tests in
tests/test_connector_netlify.py covering connection test (200 & 401), sync
of sites, and zero token leakage.

**What was done:** the credential of Netlify is one personal access token and
Netlify takes it in a plain `Bearer` header, so the connector is the shape of
the Vercel one: the token lives only in the OS keychain, travels in
`Authorization: Bearer <token>` and nowhere else (never in a URL, never in a
body, never in a document), and is never echoed back in an error. The
connection is tested with `GET /api/v1/user` (the token is accepted and the
account answers, and 401/403 get a message that says what to do without
saying what was pasted) and the sync reads `GET /api/v1/sites?per_page=25`.
Each site becomes one clean, untrusted document (name, url, custom domain,
state and when it was last updated, with its link), all searchable by the
brain; the read stops at its cap of 25 and the sync says it is not complete
when a full page means there may be more behind it. The connector declares a
single read action, so nothing can be written to Netlify from the app.

**Checked:** `ruff check` on the touched files, `pytest
tests/test_connector_netlify.py -q` (11 passed), the offline eval suite
(`pytest tests/test_token_eval_drafts.py -q -k netlify`, 3 passed) and the
registration/catalogue checks of the files touched
(`tests/test_connector_registration_is_frozen_safe.py`,
`tests/test_connector_action_schemas.py`,
`tests/test_connectors_catalog_ui.py`: 28 passed). No network was used.
