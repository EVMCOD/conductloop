# Task #227

**The number this task moves:** - The `token-bitbucket` eval suite (2 required
cases, 3 documents ingested, 0 upstream writes): every token connector now has
an offline eval suite of its own, 36 of 36 (it was 35 of 35).

**The task:** Add Bitbucket read-only token connector to connectors_token/

**What was asked:** Add a new read-only Bitbucket Cloud connector following
the exact pattern of ops_dashboard/connectors_token/gitlab.py and
mailchimp.py, and register it in ops_dashboard/connectors_token/__init__.py:
1. Create ops_dashboard/connectors_token/bitbucket.py using the base
TokenConnector interface: - Authenticate with user-provided Bitbucket
credentials (username:app_password stored in OS Keychain; never log or echo
credentials; send via Basic auth). - Validate connection via GET
https://api.bitbucket.org/2.0/user with clear error messages on 401/403. -
Sync accessible repositories via GET
https://api.bitbucket.org/2.0/repositories?role=member&pagelen=25 into clean
searchable Brain documents (full_name, description, language, updated_on, html
link - read-only, strictly no writes). 2. Register Bitbucket in
ops_dashboard/connectors_token/__init__.py so it appears automatically in
/connectors. 3. Add recorded fixture in
tests/fixtures/token/bitbucket/recorded.json, eval in
docs/evals/token-bitbucket.json, and targeted unit tests in
tests/test_connector_bitbucket.py covering connection test (200 & 401), sync
of repositories, and zero credential leakage.

**What was done:** the credential of Bitbucket is one paste that carries two
things - the user name and the app password («user:app_password»). The
connector reads that paste itself and derives the only header Bitbucket
Cloud accepts for an app password,
`Authorization: Basic base64(<user>:<app_password>)`: the credential never
appears in a URL, a body or a document, and it is never echoed back in an
error (a paste the connector cannot read is refused with `bad_token` before
anything is stored). The connection is tested with `GET /2.0/user` (the
credential is accepted and the account answers) and the sync reads
`GET /2.0/repositories?role=member&pagelen=25`. Each repository becomes one
clean, untrusted document (full name, description, language, visibility and
when it was last updated, with its html link), all searchable by the brain;
the read stops at its cap and the sync says it is not complete when there may
be more behind (`next` link or a full page). The connector declares a single
read action, so nothing can be written to Bitbucket from the app.
