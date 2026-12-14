# Task #243

**The number this task moves:** the `token-toggl` eval suite (2 required
cases, 3 documents ingested, 0 upstream writes): the offline token-eval
suites go from 51 to 52 (111 to 113 cases), and the catalogue of
`/connectors` shows one more read-only time-tracking connector.

**The task:** Add Toggl Track read-only token connector to connectors_token/

**What was asked:** Add a new read-only Toggl Track time-tracking connector
following the exact pattern of ops_dashboard/connectors_token/circleci.py
and freshdesk.py, and register it in
ops_dashboard/connectors_token/__init__.py:
1. Create ops_dashboard/connectors_token/toggl.py using the base
TokenConnector interface: - Authenticate with a user-provided Toggl Track
API Token (stored in OS Keychain; never log or echo the token; send via
Basic auth `<token>:api_token`). - Validate connection via GET
https://api.track.toggl.com/api/v9/me with clear error messages on 401/403.
- Sync recent time entries via GET
https://api.track.toggl.com/api/v9/me/time_entries into clean searchable
Brain documents (description, duration, start, stop, tags - read-only,
strictly no writes).
2. Register Toggl Track in ops_dashboard/connectors_token/__init__.py so it
appears automatically in /connectors.
3. Add recorded fixture in tests/fixtures/token/toggl/recorded.json, eval
in docs/evals/token-toggl.json, and targeted unit tests in
tests/test_connector_toggl.py covering connection test (200 & 401), sync
of time entries, and zero token leakage (use clearly fake alphanumeric test
tokens that cannot trigger secret scanners). Run ONLY ruff check on touched
files and pytest tests/test_connector_toggl.py -q (do not run the full test
suite). Leave no temporary probe files.

**What was done:** `ops_dashboard/connectors_token/toggl.py` is a read-only
token connector in the shape of `freshdesk.py` (Toggl wants the token in
`Authorization: Basic` with the token as the user and `api_token` as the
password, so the connector reads its own credential, derives that header and
the kit sends only it: the secret is in one header and in no URL, no body
and no document). The token lives only in the OS keychain
(`connector_tokens`), never in the database, never in a document and never
echoed back in an error (a paste that does not look like a token is refused
before anything is stored). The connection is tested with `GET /api/v9/me`
(the token is accepted and the account answers; 401 and 403 get a message
that says what to do without saying what was pasted) and the sync reads
`GET /api/v9/me/time_entries`, the recent time entries of the account. Each
entry becomes one clean, untrusted document (its id, its description, its
duration - `1:30:00`, or `running` for a timer that is still going -, when
it started and stopped and its tags). The read is capped (50 entries) and a
capped read says it did not finish, so nothing is pruned as if the set were
complete. The connector declares a single read action, so nothing can be
written to Toggl Track from the app.

**Checked:** `ruff check` on the touched files, `pytest
tests/test_connector_toggl.py -q` (12 passed), the offline eval suite of
the connector (`pytest tests/test_token_eval_drafts.py -q -k toggl`: 3
passed) and the registration/catalogue checks of the files touched (`pytest
tests/test_connector_registration_is_frozen_safe.py
tests/test_connectors_catalog_ui.py -q`: 20 passed; `pytest
tests/test_connector_catalog_metadata.py -q`: 227 passed). No network was
used.
