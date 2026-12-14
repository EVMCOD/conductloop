# Task #245

**The number this task moves:** the `token-harvest` eval suite (2 required
cases, 5 documents ingested, 0 upstream writes): the offline token-eval
suites go from 53 to 54 (115 to 117 cases), and the catalogue of
`/connectors` shows one more read-only time-tracking and invoicing
connector.

**The task:** Add Harvest read-only token connector to connectors_token/

**What was asked:** Add a new read-only Harvest time & invoicing connector
following the exact pattern of ops_dashboard/connectors_token/clockify.py
and datadog.py, and register it in
ops_dashboard/connectors_token/__init__.py:
1. Create ops_dashboard/connectors_token/harvest.py using the base
TokenConnector interface: - Authenticate with user-provided Harvest
credentials (account_id:access_token stored in OS Keychain; never log or echo
credentials; send via Authorization: Bearer <token> and Harvest-Account-Id:
<account_id> headers). - Validate connection via GET
https://api.harvestapp.com/v2/users/me with clear error messages on
401/403. - Sync recent invoices via GET
https://api.harvestapp.com/v2/invoices?per_page=25 and recent time entries
via GET https://api.harvestapp.com/v2/time_entries?per_page=25 into clean
searchable Brain documents (read-only, strictly no writes).
2. Register Harvest in ops_dashboard/connectors_token/__init__.py so it
appears automatically in /connectors.
3. Add recorded fixture in tests/fixtures/token/harvest/recorded.json, eval
in docs/evals/token-harvest.json, and targeted unit tests in
tests/test_connector_harvest.py covering connection test (200 & 401), sync
of invoices & time entries, and zero credential leakage (use clearly fake
alphanumeric test tokens that cannot trigger secret scanners). Run ONLY ruff
check on touched files and pytest tests/test_connector_harvest.py -q (do not
run the full test suite). Leave no temporary probe files.

**What was done:** `ops_dashboard/connectors_token/harvest.py` is a
read-only token connector in the shape of `datadog.py` (a credential of two
parts in one paste - `account_id:access_token` - so the connector reads its
own credential, keeps the two parts and sends the two headers Harvest asks
for itself: `Authorization: Bearer <token>` and `Harvest-Account-Id:
<account_id>`; the secret is in one header and in no URL, no body and no
document). The credential lives only in the OS keychain (`connector_tokens`),
never in the database, never in a document and never echoed back in an error
(a paste that is not an account id and a token is refused before anything is
stored and before any request is made). The connection is tested with `GET
/v2/users/me` (the credential is accepted and the account answers; 401 and
403 get a message that says what to do without saying what was pasted) and
the sync reads `GET /v2/invoices?per_page=25` and `GET
/v2/time_entries?per_page=25`. Each invoice and each time entry becomes one
clean, untrusted document (the invoice number, the client, the project, the
dates, the currency, the subtotal, the tax and the total, whether it is
draft, open or closed; the notes, the project, the task, the date, the
hours, whether it is billable and whether the timer is still running). The
read is capped (25 rows per list) and a capped read says it did not finish,
so nothing is pruned as if the set were complete. The connector declares a
single read action, so nothing can be written to Harvest from the app.

**Checked:** `ruff check` on the touched files, `pytest
tests/test_connector_harvest.py -q` (11 passed), the offline eval suite of
the connector (`pytest tests/test_token_eval_drafts.py -q -k harvest`: 3
passed) and the registration/catalogue checks of the files touched (`pytest
tests/test_connector_registration_is_frozen_safe.py
tests/test_connectors_catalog_ui.py -q`: 20 passed; `pytest
tests/test_connector_catalog_metadata.py tests/test_connector_action_schemas.py
-q`: 243 passed). No network was used.

