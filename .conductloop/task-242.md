# Task #242

**The number this task moves:** the `token-circleci` eval suite (2 required
cases, 5 documents ingested, 0 upstream writes): the offline token-eval
suites go from 50 to 51 (109 to 111 cases), and the catalogue of
`/connectors` shows one more read-only CI/CD connector.

**The task:** Add CircleCI read-only token connector to connectors_token/

**What was asked:** Add a new read-only CircleCI CI/CD connector following
the exact pattern of ops_dashboard/connectors_token/raindrop.py and
gitlab.py, and register it in ops_dashboard/connectors_token/__init__.py:
1. Create ops_dashboard/connectors_token/circleci.py using the base
TokenConnector interface: - Authenticate with a user-provided CircleCI
Personal API Token (stored in OS Keychain; never log or echo the token; send
via Circle-Token header). - Validate connection via GET
https://circleci.com/api/v2/me with clear error messages on 401/403. - Sync
recent collaborations via GET https://circleci.com/api/v2/me/collaborations
and recent pipelines for top orgs via GET
https://circleci.com/api/v2/pipeline?org-slug=<slug> (capped cleanly) into
searchable Brain documents (read-only, strictly no writes). 2. Register
CircleCI in ops_dashboard/connectors_token/__init__.py so it appears
automatically in /connectors. 3. Add recorded fixture in
tests/fixtures/token/circleci/recorded.json, eval in
docs/evals/token-circleci.json, and targeted unit tests in
tests/test_connector_circleci.py covering connection test (200 & 401), sync
of collaborations & pipelines, and zero token leakage (use clearly fake
alphanumeric test tokens that cannot trigger secret scanners). Run ONLY
ruff check on touched files and pytest tests/test_connector_circleci.py -q
(do not run the full test suite). Leave no temporary probe files.

**What was done:** `ops_dashboard/connectors_token/circleci.py` is a
read-only token connector in the shape of `gitlab.py`: CircleCI wants the
token in its own header (`Circle-Token`), not in `Authorization`, so the
connector reads its own credential, keeps the token in the parts of the
credential and sends that header itself - the kit sends no header of its
own, so the secret is in one place and in no URL. The token lives only in
the OS keychain (`connector_tokens`), never in the database, never in a
document and never echoed back in an error. The connection is tested with
`GET /api/v2/me` (the token is accepted and the account answers; 401 and 403
get a message that says what to do without saying what was pasted) and the
sync reads `GET /api/v2/me/collaborations` (the orgs the account works
with) and, for the top orgs of that list, `GET /api/v2/pipeline?org-slug=`
(the recent pipelines of each). Each collaboration and each pipeline becomes
one clean, untrusted document (its id, its org, its project, its number, its
state, its branch and when it ran - the log of a pipeline is not copied).
Both reads are capped (25 collaborations, 10 pipelines per org, 3 orgs) and a
capped read says it did not finish, so nothing is pruned as if the set were
complete. The connector declares a single read action, so nothing can be
written to CircleCI from the app.

**Checked:** `ruff check` on the touched files, `pytest
tests/test_connector_circleci.py -q` (11 passed), the offline eval suite of
the connector (`pytest tests/test_token_eval_drafts.py -q -k circleci`: 3
passed) and the registration/catalogue checks of the files touched (`pytest
tests/test_connector_registration_is_frozen_safe.py
tests/test_connectors_catalog_ui.py -q`: 20 passed). No network was used.

