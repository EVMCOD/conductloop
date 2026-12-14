# Task #234

**The number this task moves:** the `token-datadog` eval suite (2 required
cases, 3 documents ingested, 0 upstream writes): every token connector now
has an offline eval suite of its own, 41 of 41 (it was 40 of 40).

**The task:** Add Datadog read-only token connector to connectors_token/

**What was asked:** Add a new read-only Datadog monitoring connector following
the exact pattern of ops_dashboard/connectors_token/pagerduty.py and
railway.py, and register it in ops_dashboard/connectors_token/__init__.py:
1. Create ops_dashboard/connectors_token/datadog.py using the base
TokenConnector interface: - Authenticate with user-provided Datadog
credentials (api_key:app_key stored in OS Keychain; never log or echo keys;
send via DD-API-KEY and DD-APPLICATION-KEY headers). - Validate connection
via GET https://api.datadoghq.com/api/v1/validate with clear error messages
on 401/403. - Sync monitors via GET
https://api.datadoghq.com/api/v1/monitor?page_size=25 into clean searchable
Brain documents (monitor id, name, type, overall_state, message, tags -
read-only, strictly no writes). 2. Register Datadog in
ops_dashboard/connectors_token/__init__.py so it appears automatically in
/connectors. 3. Add recorded fixture in
tests/fixtures/token/datadog/recorded.json, eval in
docs/evals/token-datadog.json, and targeted unit tests in
tests/test_connector_datadog.py covering connection test (200 & 401), sync of
monitors, and zero key leakage.

**What was done:** the credential of Datadog is two secrets, the API key and
the application key, and they travel in a single paste
(`api_key:app_key`), so the connector is the shape of the Jira one: the whole
credential lives only in the OS keychain, the connector parses its own paste
and only the two headers Datadog asks for travel (`DD-API-KEY` and
`DD-APPLICATION-KEY`), never in a URL, never in a body, never in a document,
and never echoed back in an error. The connection is tested with
`GET /api/v1/validate` (the keys are accepted and Datadog answers, and
401/403 - and a body that says the keys are not valid - get a message that
says what to do without saying what was pasted) and the sync reads
`GET /api/v1/monitor?page_size=25`. Each monitor becomes one clean, untrusted
document (id, name, type, state, message, tags, when it was created and last
changed, with its link), all searchable by the brain; the reads stop at their
cap of 25 and the sync says it is not complete when a full page means there
may be more behind it. The connector declares a single read action, so
nothing can be written to Datadog from the app.

**Checked:** `ruff check` on the touched files, `pytest
tests/test_connector_datadog.py -q` (11 passed), the offline eval suites
(`pytest tests/test_token_eval_drafts.py -q`, 138 passed) and the
registration/catalogue checks of the files touched
(`tests/test_connectors_catalog_ui.py`,
`tests/test_connector_registration_is_frozen_safe.py`,
`tests/test_connector_action_schemas.py`: 166 passed together). No network
was used.
