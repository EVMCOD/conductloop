# Task #222

**The number this task moves:** - Validate the connection via GET
https://api.resend.com/domains with clear error messages on 401/403, and sync the
domains of the account and its most recent audiences into the vault (the
`token-resend` eval suite: 2 required cases, 4 documents ingested, 0 upstream
writes).

**The task:** Add Resend read-only token connector to connectors_token/

**What was asked:** Add a new read-only Resend email connector following the exact
pattern of ops_dashboard/connectors_token/typeform.py and calendly.py, and
register it in ops_dashboard/connectors_token/__init__.py: 1. Create
ops_dashboard/connectors_token/resend.py using the base TokenConnector interface:
- Authenticate with a user-provided Resend API Key (stored in OS Keychain; never
log or echo the key; send via Authorization: Bearer <key>). - Validate connection
via GET https://api.resend.com/domains with clear error messages on 401/403. -
Sync verified domains (GET https://api.resend.com/domains) and recent
audiences/emails (GET https://api.resend.com/audiences) into clean searchable
Brain documents (read-only, strictly no writes). 2. Register Resend in
ops_dashboard/connectors_token/__init__.py so it appears automatically in
/connectors. 3. Add recorded fixture in tests/fixtures/token/resend/recorded.json,
eval in docs/evals/token-resend.json, and targeted unit tests in
tests/test_connector_resend.py covering connection test (200 & 401), sync of
domains & audiences, and zero key leakage.

**What was done:** the credential of Resend is a single API key, so it travels
only in `Authorization: Bearer <key>`: never in a URL, a body or a document. The
connection is tested with `GET /domains` (the domains the account sends from) and
the sync reads `GET /domains` and `GET /audiences`. Each domain becomes one
clean, untrusted document (name, id, status, region, creation date and the type
and status of its DNS records, without the DNS values) and each audience one
more (name, id and creation date, most recent first), all searchable by the
brain; the read stops at its caps and the sync says it is not complete when
there may be more behind. The connector declares a single read action, so
nothing can be written to Resend from the app.
