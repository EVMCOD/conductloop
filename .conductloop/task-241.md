# Task #241

**The number this task moves:** the `token-raindrop` eval suite (2 required
cases, 4 documents ingested, 0 upstream writes): the offline token-eval
suites go from 49 to 50 (107 to 109 cases), and the catalogue of
`/connectors` shows one more read-only bookmarks connector.

**The task:** Add Raindrop.io read-only token connector to connectors_token/

**What was asked:** Add a new read-only Raindrop.io bookmark connector
following the exact pattern of ops_dashboard/connectors_token/readwise.py and
beehiiv.py, and register it in ops_dashboard/connectors_token/__init__.py:
1. Create ops_dashboard/connectors_token/raindrop.py using the base
TokenConnector interface: - Authenticate with a user-provided Raindrop.io
API Token (stored in OS Keychain; never log or echo the token; send via
Authorization: Bearer <token>). - Validate connection via GET
https://api.raindrop.io/rest/v1/user with clear error messages on 401/403.
- Sync recent bookmarks via GET
https://api.raindrop.io/rest/v1/raindrops/0?perpage=25 into clean searchable
Brain documents (title, link, excerpt, tags, domain, created - read-only,
strictly no writes).
2. Register Raindrop.io in ops_dashboard/connectors_token/__init__.py so it
appears automatically in /connectors.
3. Add recorded fixture in tests/fixtures/token/raindrop/recorded.json, eval
in docs/evals/token-raindrop.json, and targeted unit tests in
tests/test_connector_raindrop.py covering connection test (200 & 401), sync
of bookmarks, and zero token leakage.

**What was done:** `ops_dashboard/connectors_token/raindrop.py` is a
read-only token connector in the shape of `beehiiv.py` (Raindrop.io wants the
token in `Authorization: Bearer`, so the shared kit sends it: the token
travels in one header and nowhere else - never in a URL, never in a body,
never in a document and never echoed back in an error). The connection is
tested with `GET /rest/v1/user` (the token is accepted and the account
answers; 401 and 403 get a message that says what to do without saying what
was pasted) and the sync reads `GET /rest/v1/raindrops/0?perpage=25`, the
recent bookmarks of the account. Each bookmark becomes one clean, untrusted
document (its id, its title, its link, its excerpt, its domain, its tags and
when it was created - the body of the page is not copied). The read is
capped (25 bookmarks) and a capped read says it did not finish, so nothing is
pruned as if the set were complete. The connector declares a single read
action, so nothing can be written to Raindrop.io from the app.

**Checked:** `ruff check` on the touched files, `pytest
tests/test_connector_raindrop.py -q` (11 passed), the offline eval suite of
the connector (`pytest tests/test_token_eval_drafts.py -q -k raindrop`: 3
passed) and the registration/catalogue checks of the files touched (`pytest
tests/test_connector_registration_is_frozen_safe.py
tests/test_connectors_catalog_ui.py -q`: 20 passed). No network was used.

