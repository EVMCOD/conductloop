# Task #235

**The number this task moves:** the `token-freshdesk` eval suite (2 required
cases, 3 documents ingested, 0 upstream writes): every token connector now
has an offline eval suite of its own, 43 of 43 (it was 42 of 42).

**The task:** Add Freshdesk read-only token connector to connectors_token/

**What was asked:** Add a new read-only Freshdesk Support connector following
the exact pattern of ops_dashboard/connectors_token/zendesk.py and
datadog.py, and register it in ops_dashboard/connectors_token/__init__.py:
1. Create ops_dashboard/connectors_token/freshdesk.py using the base
TokenConnector interface: - Authenticate with user-provided Freshdesk
subdomain + API Key (stored in OS Keychain; never log or echo the key; send
via Basic auth `<api_key>:X`). - Validate connection via GET
https://<subdomain>.freshdesk.com/api/v2/agents/me with clear error messages
on 401/403. - Sync recent tickets via GET
https://<subdomain>.freshdesk.com/api/v2/tickets?per_page=25 into clean
searchable Brain documents (ticket id, subject, status, priority,
updated_at - read-only, strictly no writes). 2. Register Freshdesk in
ops_dashboard/connectors_token/__init__.py so it appears automatically in
/connectors. 3. Add recorded fixture in
tests/fixtures/token/freshdesk/recorded.json, eval in
docs/evals/token-freshdesk.json, and targeted unit tests in
tests/test_connector_freshdesk.py covering connection test (200 & 401),
sync of tickets, and zero key leakage.

**What was done:** the credential of Freshdesk is the desk it belongs to and
the API key of that desk, and they travel in a single paste
(`<subdomain>|<api_key>`), so the connector is the shape of the Zendesk one:
the whole credential lives only in the OS keychain, the connector parses its
own paste and only the header Freshdesk asks for travels (Basic, with the
API key as the user and `X` as the password), never in a URL, never in a
body, never in a document, and never echoed back in an error. The desk is
the one host that is not known in advance, so it travels with the credential
and the kit only talks to it over https when it resolves to a public
address. The connection is tested with `GET /api/v2/agents/me` (the key is
accepted and the desk answers; 401 and 403 get a message that says what to
do without saying what was pasted) and the sync reads
`GET /api/v2/tickets?per_page=25`. Each ticket becomes one clean, untrusted
document (id, subject, status and priority - Freshdesk sends them as
numbers, and the connector translates them into the names a person reads
and the brain can search for -, type, when it was created and last changed,
tags, its body and its link). The connector declares a single read action,
so nothing can be written to Freshdesk from the app.

**Checked:** `ruff check` on the touched files, `pytest
tests/test_connector_freshdesk.py -q` (10 passed), the offline eval suites
(`pytest tests/test_token_eval_drafts.py -q`, 141 passed) and the
registration/catalogue checks of the files touched
(`tests/test_connector_registration_is_frozen_safe.py`,
`tests/test_connector_action_schemas.py`,
`tests/test_connectors_catalog_ui.py`: 28 passed together). No network was
used.
