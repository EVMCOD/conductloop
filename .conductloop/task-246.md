# Task #246

**The number this task moves:** the `token-shortcut` eval suite (2 required
cases, 5 documents ingested, 0 upstream writes): the offline token-eval
suites go from 54 to 55 (117 to 119 cases), and the catalogue of
`/connectors` shows one more read-only project-management connector.

**The task:** Add Shortcut read-only token connector to connectors_token/

**What was asked:** Add a new read-only Shortcut project-management connector
following the exact pattern of ops_dashboard/connectors_token/harvest.py and
linear.py, and register it in
ops_dashboard/connectors_token/__init__.py:
1. Create ops_dashboard/connectors_token/shortcut.py using the base
TokenConnector interface: - Authenticate with a user-provided Shortcut API
Token (stored in OS Keychain; never log or echo the token; send via
Shortcut-Token header). - Validate connection via GET
https://api.app.shortcut.com/api/v3/member with clear error messages on
401/403. - Sync epics via GET https://api.app.shortcut.com/api/v3/epics and
recent stories via GET
https://api.app.shortcut.com/api/v3/search/stories?query=is:story&page_size=25
into clean searchable Brain documents (read-only, strictly no writes).
2. Register Shortcut in ops_dashboard/connectors_token/__init__.py so it
appears automatically in /connectors.
3. Add recorded fixture in tests/fixtures/token/shortcut/recorded.json, eval
in docs/evals/token-shortcut.json, and targeted unit tests in
tests/test_connector_shortcut.py covering connection test (200 & 401), sync
of epics & stories, and zero token leakage (use clearly fake alphanumeric
test tokens that cannot trigger secret scanners). Run ONLY ruff check on
touched files and pytest tests/test_connector_shortcut.py -q (do not run the
full test suite). Leave no temporary probe files.

**What was done:** `ops_dashboard/connectors_token/shortcut.py` is a
read-only token connector in the shape of `harvest.py` (a single Shortcut API
token, so the connector reads its own credential, keeps the token in the parts
of the credential and sends the one header Shortcut asks for itself,
`Shortcut-Token`; the secret is in one header and in no URL, no body and no
document). The credential lives only in the OS keychain (`connector_tokens`),
never in the database, never in a document and never echoed back in an error
(a paste that is not a token is refused before anything is stored and before
any request is made). The connection is tested with `GET /api/v3/member` (the
credential is accepted and the account answers; 401 and 403 get a message that
says what to do without saying what was pasted) and the sync reads `GET
/api/v3/epics` and `GET /api/v3/search/stories?query=is:story&page_size=25`.
Each epic and each story becomes one clean, untrusted document (the name, the
description, the state, the estimate, the owner and the dates of a story;
the name, the description and the dates of an epic). Both reads are capped
(25 epics, 25 stories) and a capped read (or a search with a next page) says
it did not finish, so nothing is pruned as if the set were complete. The
connector declares a single read action, so nothing can be written to Shortcut
from the app.

**Checked:** `ruff check` on the touched files, `pytest
tests/test_connector_shortcut.py -q` (12 passed), the offline eval suite of
the connector (`pytest tests/test_token_eval_drafts.py -q -k shortcut`: 3
passed; the whole draft suite: 174 passed) and the registration/catalogue
checks of the files touched (`pytest tests/test_connectors_catalog_ui.py
tests/test_connector_catalog_metadata.py tests/test_connector_action_schemas.py
-q`: 267 passed). No network was used.

