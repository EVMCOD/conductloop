# Task #232

**The number this task moves:** the `token-flyio` eval suite (2 required
cases, 3 documents ingested, 0 upstream writes): every token connector now
has an offline eval suite of its own, 40 of 40 (it was 39 of 39).

**The task:** Add Fly.io read-only token connector to connectors_token/

**What was asked:** Add a new read-only Fly.io connector following the exact
pattern of ops_dashboard/connectors_token/render.py and digitalocean.py, and
register it in ops_dashboard/connectors_token/__init__.py: 1. Create
ops_dashboard/connectors_token/flyio.py using the base TokenConnector
interface: - Authenticate with a user-provided Fly.io API Token (stored in OS
Keychain; never log or echo the token; send via Authorization: Bearer
<token>) and org_slug (default 'personal'). - Validate connection via GET
https://api.machines.dev/v1/apps?org_slug=<org_slug> with clear error
messages on 401/403. - Sync apps via GET
https://api.machines.dev/v1/apps?org_slug=<org_slug> into clean searchable
Brain documents (app name, id, status, machine_count, network - read-only,
strictly no writes). 2. Register Fly.io in
ops_dashboard/connectors_token/__init__.py so it appears automatically in
/connectors. 3. Add recorded fixture in
tests/fixtures/token/flyio/recorded.json, eval in
docs/evals/token-flyio.json, and targeted unit tests in
tests/test_connector_flyio.py covering connection test (200 & 401), sync of
apps, and zero token leakage.

**What was done:** the credential of Fly.io is one API token, and Fly.io
takes it in a plain `Bearer` header, so the connector is the shape of the
Render one: the token lives only in the OS keychain, travels in
`Authorization: Bearer <token>` and nowhere else (never in a URL, never in a
body, never in a document), and is never echoed back in an error. The
organization is not a secret but configuration: it is a `org_slug` field of
the connector (`personal` when the user says nothing) that travels in the
query string, where the API expects it. The connection is tested with
`GET /v1/apps?org_slug=<org>` (the token is accepted and Fly.io answers,
and 401/403 get a message that says what to do without saying what was
pasted) and the sync reads the same endpoint. Each app becomes one clean,
untrusted document (name, id, status, organization, number of machines,
network and when it was last updated, with its link), all searchable by the
brain; the reads stop at their cap of 25 and the sync says it is not
complete when a full page means there may be more behind it. The connector
declares a single read action, so nothing can be written to Fly.io from the
app.

**Checked:** `ruff check` on the touched files, `pytest
tests/test_connector_flyio.py -q` (12 passed), the offline eval suites
(`pytest tests/test_token_eval_drafts.py -q`, 132 passed) and the
registration/catalogue checks of the files touched
(`tests/test_connectors_catalog_ui.py`,
`tests/test_connector_registration_is_frozen_safe.py`,
`tests/test_connector_action_schemas.py`: 28 passed). No network was used.
