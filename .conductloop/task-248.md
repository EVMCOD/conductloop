# Task #248

**The number this task moves:** the `token-calcom` eval suite (2 required
cases, 3 documents ingested, 0 upstream writes): the offline token-eval
suites go from 55 to 56 (121 to 123 cases), and the catalogue of
`/connectors` shows one more read-only scheduling connector.

**The task:** Add Cal.com read-only token connector to connectors_token/

**What was asked:** Add a new read-only Cal.com scheduling connector
following the exact pattern of ops_dashboard/connectors_token/calendly.py
and buildkite.py, and register it in
ops_dashboard/connectors_token/__init__.py:
1. Create ops_dashboard/connectors_token/calcom.py using the base
TokenConnector interface: - Authenticate with a user-provided Cal.com v2
API Key (stored in OS Keychain; never log or echo the key; send via
Authorization: Bearer <key>). - Validate connection via GET
https://api.cal.com/v2/me with clear error messages on 401/403. - Sync
recent/upcoming bookings via GET
https://api.cal.com/v2/bookings?take=25 into clean searchable Brain
documents (booking uid, title, status, start, end, attendees - read-only,
strictly no writes).
2. Register Cal.com in ops_dashboard/connectors_token/__init__.py so it
appears automatically in /connectors.
3. Add recorded fixture in tests/fixtures/token/calcom/recorded.json,
eval in docs/evals/token-calcom.json, and targeted unit tests in
tests/test_connector_calcom.py covering connection test (200 & 401),
sync of bookings, and zero key leakage (use clearly fake alphanumeric test
keys that cannot trigger secret scanners). Run ONLY ruff check on touched
files and pytest tests/test_connector_calcom.py -q (do not run the full
test suite). Leave no temporary probe files.

**What was done:** `ops_dashboard/connectors_token/calcom.py` is a
read-only token connector in the shape of `calendly.py` and `buildkite.py`
(one Cal.com v2 API key, so the connector reads its own credential, keeps
the key in the parts of the credential and sends the one header Cal.com
asks for itself, `Authorization: Bearer <key>`; the secret is in one header
and in no URL, no body and no document). The credential lives only in the
OS keychain (`connector_tokens`), never in the database, never in a
document and never echoed back in an error (a paste that is not a key is
refused before anything is stored and before any request is made). The
connection is tested with `GET /v2/me` (the credential is accepted and the
account answers; 401 and 403 get a message that says what to do without
saying what was pasted) and the sync reads `GET /v2/bookings?take=25`. Each
booking becomes one clean, untrusted document (the uid, the title, the
status, the start, the end, the attendees and the place of the meeting).
The read is capped (25 bookings) and a capped read says it did not finish,
so nothing is pruned as if the set were complete. The connector declares a
single read action, so nothing can be written to Cal.com from the app.

**Checked:** `ruff check` on the touched files, `pytest
tests/test_connector_calcom.py -q` (12 passed), the offline eval suite of
the connector (`pytest tests/test_token_eval_drafts.py -q -k calcom`:
3 passed) and the registration/catalogue checks of the files touched
(`pytest tests/test_connector_registration_is_frozen_safe.py
tests/test_connectors_catalog_ui.py tests/test_connector_catalog_metadata.py
tests/test_connector_action_schemas.py -q`: 275 passed). No network was
used.
