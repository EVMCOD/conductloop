# Task #230

**The number this task moves:** the `token-digitalocean` eval suite (2
required cases, 5 documents ingested, 0 upstream writes): every token
connector now has an offline eval suite of its own, 39 of 39 (it was 38 of
38).

**The task:** Add DigitalOcean read-only token connector to connectors_token/

**What was asked:** Add a new read-only DigitalOcean connector following the
exact pattern of ops_dashboard/connectors_token/netlify.py and
cloudflare.py, and register it in ops_dashboard/connectors_token/__init__.py:
1. Create ops_dashboard/connectors_token/digitalocean.py using the base
TokenConnector interface: - Authenticate with a user-provided DigitalOcean
Personal Access Token (stored in OS Keychain; never log or echo the token;
send via Authorization: Bearer <token>). - Validate connection via GET
https://api.digitalocean.com/v2/account with clear error messages on
401/403. - Sync droplets via GET
https://api.digitalocean.com/v2/droplets?per_page=25 and App Platform apps
via GET https://api.digitalocean.com/v2/apps?per_page=25 into clean
searchable Brain documents (read-only, strictly no writes). 2. Register
DigitalOcean in ops_dashboard/connectors_token/__init__.py so it appears
automatically in /connectors. 3. Add recorded fixture in
tests/fixtures/token/digitalocean/recorded.json, eval in
docs/evals/token-digitalocean.json, and targeted unit tests in
tests/test_connector_digitalocean.py covering connection test (200 & 401),
sync of droplets & apps, and zero token leakage.

**What was done:** the credential of DigitalOcean is one personal access
token and DigitalOcean takes it in a plain `Bearer` header, so the connector
is the shape of the Netlify one: the token lives only in the OS keychain,
travels in `Authorization: Bearer <token>` and nowhere else (never in a
URL, never in a body, never in a document), and is never echoed back in an
error. The connection is tested with `GET /v2/account` (the token is
accepted and the account answers, and 401/403 get a message that says what
to do without saying what was pasted) and the sync reads
`GET /v2/droplets?per_page=25` and `GET /v2/apps?per_page=25`. Each
droplet and each App Platform app becomes one clean, untrusted document
(name, status, region, size, image, addresses, tags, domain, services and
when it was last updated, with its link), all searchable by the brain; the
reads stop at their cap of 25 and the sync says it is not complete when a
full page means there may be more behind it. The connector declares a single
read action, so nothing can be written to DigitalOcean from the app.

**Checked:** `ruff check` on the touched files, `pytest
tests/test_connector_digitalocean.py -q` (11 passed), the offline eval suite
(`pytest tests/test_token_eval_drafts.py -q -k digitalocean`, 3 passed) and
the registration/catalogue checks of the files touched
(`tests/test_connector_registration_is_frozen_safe.py`,
`tests/test_connector_action_schemas.py`,
`tests/test_connectors_catalog_ui.py`: 28 passed). No network was used.
