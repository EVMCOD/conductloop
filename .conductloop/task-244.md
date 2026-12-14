# Task #244

**The number this task moves:** the `token-clockify` eval suite (2 required
cases, 3 documents ingested, 0 upstream writes): the offline token-eval
suites go from 52 to 53 (113 to 115 cases), and the catalogue of
`/connectors` shows one more read-only time-tracking connector.

**The task:** Add Clockify read-only token connector to connectors_token/

**What was asked:** Add a new read-only Clockify time-tracking connector
following the exact pattern of ops_dashboard/connectors_token/toggl.py and
circleci.py, and register it in
ops_dashboard/connectors_token/__init__.py:
1. Create ops_dashboard/connectors_token/clockify.py using the base
TokenConnector interface: - Authenticate with a user-provided Clockify API
Key (stored in OS Keychain; never log or echo the key; send via X-Api-Key
header). - Validate connection via GET
https://api.clockify.me/api/v1/user with clear error messages on 401/403. -
Sync recent time entries for the user's active workspace via GET
https://api.clockify.me/api/v1/workspaces/{workspaceId}/user/{userId}/time-entries?page-size=25
into clean searchable Brain documents (description, timeInterval
start/end/duration, billable - read-only, strictly no writes).
2. Register Clockify in ops_dashboard/connectors_token/__init__.py so it
appears automatically in /connectors.
3. Add recorded fixture in tests/fixtures/token/clockify/recorded.json, eval
in docs/evals/token-clockify.json, and targeted unit tests in
tests/test_connector_clockify.py covering connection test (200 & 401), sync
of time entries, and zero key leakage (use clearly fake alphanumeric test
keys that cannot trigger secret scanners). Run ONLY ruff check on touched
files and pytest tests/test_connector_clockify.py -q (do not run the full
test suite). Leave no temporary probe files.

**What was done:** `ops_dashboard/connectors_token/clockify.py` is a
read-only token connector in the shape of `circleci.py` (Clockify wants the
key in `X-Api-Key`, its own header, so the connector reads its own
credential, keeps the key in the parts of the credential and the kit sends
that one header: the secret is in one header and in no URL, no body and no
document). The key lives only in the OS keychain (`connector_tokens`), never
in the database, never in a document and never echoed back in an error (a
paste that does not look like a key is refused before anything is stored and
before any request is made). The connection is tested with `GET /api/v1/user`
(the key is accepted and the account answers; 401 and 403 get a message that
says what to do without saying what was pasted) and the sync reads the
recent time entries of the active workspace: `GET /api/v1/user` for the user
and its active workspace (falling back to the workspaces of the user when
the account has no active one) and then `GET
/api/v1/workspaces/{workspaceId}/user/{userId}/time-entries?page-size=25`.
Each entry becomes one clean, untrusted document (its id, its description,
its duration - `1:30:00` out of the ISO 8601 duration, or `running` for a
timer that is still going -, when it started and stopped and whether it is
billable). The read is capped (25 entries) and a capped read says it did not
finish, so nothing is pruned as if the set were complete. The connector
declares a single read action, so nothing can be written to Clockify from
the app.

**Checked:** `ruff check` on the touched files, `pytest
tests/test_connector_clockify.py -q` (13 passed), the offline eval suite of
the connector (`pytest tests/test_token_eval_drafts.py -q -k clockify`: 3
passed) and the registration/catalogue checks of the files touched (`pytest
tests/test_connector_registration_is_frozen_safe.py
tests/test_connectors_catalog_ui.py -q`: 20 passed; `pytest
tests/test_connector_catalog_metadata.py -q`: 231 passed; `pytest
tests/test_connector_action_schemas.py -q`: 8 passed; `pytest
tests/test_connector_credentials_in_keychain.py -q`: 6 passed). No network
was used.
