# Task #239

**The number this task moves:** the `token-beehiiv` eval suite (2 required
cases, 9 documents ingested, 0 upstream writes): the offline token-eval
suites go from 47 to 48 (105 to 107 cases), and the catalogue of
`/connectors` shows one more read-only newsletter connector.

**The task:** Add Beehiiv read-only token connector to connectors_token/

**What was asked:** Add a new read-only Beehiiv newsletter connector
following the exact pattern of ops_dashboard/connectors_token/kit.py and
resend.py, and register it in ops_dashboard/connectors_token/__init__.py:
1. Create ops_dashboard/connectors_token/beehiiv.py using the base
TokenConnector interface: - Authenticate with a user-provided Beehiiv API
Key (stored in OS Keychain; never log or echo the key; send via
Authorization: Bearer <key>). - Validate connection via GET
https://api.beehiiv.com/v2/publications with clear error messages on
401/403. - Sync publications via GET https://api.beehiiv.com/v2/publications
and recent posts for top publications via GET
https://api.beehiiv.com/v2/publications/{pub_id}/posts?limit=15 (capped
cleanly) into searchable Brain documents (read-only, strictly no writes).
2. Register Beehiiv in ops_dashboard/connectors_token/__init__.py so it
appears automatically in /connectors. 3. Add recorded fixture in
tests/fixtures/token/beehiiv/recorded.json, eval in
docs/evals/token-beehiiv.json, and targeted unit tests in
tests/test_connector_beehiiv.py covering connection test (200 & 401), sync
of publications & posts, and zero key leakage.

**What was done:** `ops_dashboard/connectors_token/beehiiv.py` is a
read-only token connector in the shape of `resend.py` (Beehiiv wants the key
in `Authorization: Bearer`, so the shared kit sends it: the key travels in
one header and nowhere else - never in a URL, never in a body, never in a
document and never echoed back in an error). The connection is tested with
`GET /v2/publications` (the key is accepted and the publications answer;
401 and 403 get a message that says what to do without saying what was
pasted) and the sync reads the same endpoint plus
`GET /v2/publications/{id}/posts?limit=15` for the three publications with
the most subscribers. Each publication becomes one clean, untrusted document
(its name, its description, its status, when it was created, how many
subscribers and posts it has) and each post one document (its title, its
subtitle, its status, its audience, when it was published, how many views,
opens and clicks it got - the HTML body is not copied). The reads are
capped (10 publications, 15 posts each, 3 publications with their posts)
and a capped read says it did not finish, so nothing is pruned as if the
set were complete. The connector declares a single read action, so nothing
can be written to Beehiiv from the app.

**Checked:** `ruff check` on the touched files, `pytest
tests/test_connector_beehiiv.py -q` (12 passed), the offline eval suite of
the connector (`pytest tests/test_token_eval_drafts.py -q -k beehiiv`: 3
passed) and the registration/catalogue checks of the files touched
(`pytest tests/test_connector_registration_is_frozen_safe.py
tests/test_connectors_catalog_ui.py -q`: 20 passed). No network was used.
