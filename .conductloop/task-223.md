# Task #223

**The number this task moves:** - The `token-webflow` eval suite (2 required
cases, 5 documents ingested, 0 upstream writes): every token connector now has
an offline eval suite of its own, 31 of 31 (it was 30 of 30).

**The task:** Add Webflow read-only token connector to connectors_token/

**What was asked:** Add a new read-only Webflow connector following the exact pattern of
ops_dashboard/connectors_token/resend.py and typeform.py, and register it in
ops_dashboard/connectors_token/__init__.py: 1. Create
ops_dashboard/connectors_token/webflow.py using the base TokenConnector interface:
- Authenticate with a user-provided Webflow API v2 Token (stored in OS Keychain; never
log or echo the token; send via Authorization: Bearer <token>). - Validate connection
via GET https://api.webflow.com/v2/sites with clear error messages on 401/403. -
Sync accessible sites via GET https://api.webflow.com/v2/sites and their CMS
collections via GET https://api.webflow.com/v2/sites/{site_id}/collections (capped
cleanly) into searchable Brain documents (read-only, strictly no writes). 2. Register
Webflow in ops_dashboard/connectors_token/__init__.py so it appears automatically in
/connectors. 3. Add recorded fixture in tests/fixtures/token/webflow/recorded.json,
eval in docs/evals/token-webflow.json, and targeted unit tests in
tests/test_connector_webflow.py covering connection test (200 & 401), sync of sites &
collections, and zero token leakage.

**What was done:** the credential of Webflow is a single API v2 token, so it travels
only in `Authorization: Bearer <token>`: never in a URL, a body or a document. The
connection is tested with `GET /v2/sites` (the sites the token can reach) and the
sync reads `GET /v2/sites` and `GET /v2/sites/{site_id}/collections` of the first
five sites. Each site becomes one clean, untrusted document (name, id, short name and
its creation, update and publication dates) and each CMS collection one more (name,
id, slug, type and dates, tagged with the site it belongs to), all searchable by the
brain; the read stops at its caps and the sync says it is not complete when there may
be more behind. A site without a CMS answers 404 and that is not a failure of the
token: the sync goes on with the rest. The connector declares a single read action,
so nothing can be written to Webflow from the app.
