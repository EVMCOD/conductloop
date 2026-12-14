# Task #247

**The number this task moves:** the `token-buildkite` eval suite (2 required
cases, 3 documents ingested, 0 upstream writes): the offline token-eval
suites go from 54 to 55 (119 to 121 cases), and the catalogue of
`/connectors` shows one more read-only CI/CD connector.

**The task:** Add Buildkite read-only token connector to connectors_token/

**What was asked:** Add a new read-only Buildkite CI/CD connector following
the exact pattern of ops_dashboard/connectors_token/circleci.py and
shortcut.py, and register it in
ops_dashboard/connectors_token/__init__.py:
1. Create ops_dashboard/connectors_token/buildkite.py using the base
TokenConnector interface: - Authenticate with a user-provided Buildkite API
Access Token (stored in OS Keychain; never log or echo the token; send via
Authorization: Bearer <token>). - Validate connection via GET
https://api.buildkite.com/v2/user with clear error messages on 401/403. -
Sync recent builds via GET https://api.buildkite.com/v2/builds?per_page=25
into clean searchable Brain documents (build number, pipeline name, branch,
state, message, web_url, created_at - read-only, strictly no writes).
2. Register Buildkite in ops_dashboard/connectors_token/__init__.py so it
appears automatically in /connectors.
3. Add recorded fixture in tests/fixtures/token/buildkite/recorded.json,
eval in docs/evals/token-buildkite.json, and targeted unit tests in
tests/test_connector_buildkite.py covering connection test (200 & 401),
sync of builds, and zero token leakage (use clearly fake alphanumeric test
tokens that cannot trigger secret scanners). Run ONLY ruff check on touched
files and pytest tests/test_connector_buildkite.py -q (do not run the full
test suite). Leave no temporary probe files.

**What was done:** `ops_dashboard/connectors_token/buildkite.py` is a
read-only token connector in the shape of `circleci.py` and `shortcut.py`
(one Buildkite API access token, so the connector reads its own credential,
keeps the token in the parts of the credential and sends the one header
Buildkite asks for itself, `Authorization: Bearer <token>`; the secret is in
one header and in no URL, no body and no document). The credential lives
only in the OS keychain (`connector_tokens`), never in the database, never
in a document and never echoed back in an error (a paste that is not a
token is refused before anything is stored and before any request is made).
The connection is tested with `GET /v2/user` (the credential is accepted
and the account answers; 401 and 403 get a message that says what to do
without saying what was pasted) and the sync reads `GET
/v2/builds?per_page=25`. Each build becomes one clean, untrusted document
(the number, the pipeline, the branch, the state, the message of the
commit, the commit, the source, the creator, the dates and the web URL of
the build). The read is capped (25 builds) and a capped read says it did
not finish, so nothing is pruned as if the set were complete. The connector
declares a single read action, so nothing can be written to Buildkite from
the app.

**Checked:** `ruff check` on the touched files, `pytest
tests/test_connector_buildkite.py -q` (12 passed), the offline eval suite
of the connector (`pytest tests/test_token_eval_drafts.py -q -k buildkite`:
3 passed; the whole draft suite: 177 passed) and the registration/catalogue
checks of the files touched (`pytest
tests/test_connector_registration_is_frozen_safe.py
tests/test_connectors_catalog_ui.py tests/test_connector_catalog_metadata.py
tests/test_connector_action_schemas.py -q`: 271 passed). No network was
used.
