# Task #225

**The number this task moves:** - The `token-dropbox` eval suite (2 required
cases, 4 documents ingested, 0 upstream writes): every token connector now has
an offline eval suite of its own, 32 of 32 (it was 31 of 31).

**The task:** Add Dropbox read-only token connector to connectors_token/

**What was asked:** Add a new read-only Dropbox connector following the exact
pattern of ops_dashboard/connectors_token/coda.py and monday.py, and register it
in ops_dashboard/connectors_token/__init__.py: 1. Create
ops_dashboard/connectors_token/dropbox.py using the base TokenConnector
interface: - Authenticate with a user-provided Dropbox Access Token (stored in OS
Keychain; never log or echo the token; send via Authorization: Bearer <token>).
- Validate connection via POST https://api.dropboxapi.com/2/users/get_current_account
with clear error messages on 401/403. - Sync recent files & folders via POST
https://api.dropboxapi.com/2/files/list_folder (with JSON body {"path": "",
"recursive": false, "limit": 25}) into clean searchable Brain documents (name,
path_display, tag, size, server_modified — read-only, strictly no writes). 2.
Register Dropbox in ops_dashboard/connectors_token/__init__.py so it appears
automatically in /connectors. 3. Add recorded fixture in
tests/fixtures/token/dropbox/recorded.json, eval in docs/evals/token-dropbox.json,
and targeted unit tests in tests/test_connector_dropbox.py covering connection
test (200 & 401), sync of files & folders, and zero token leakage.

**What was done:** the credential of Dropbox is a single access token, so it
travels only in `Authorization: Bearer <token>`: never in a URL, a body or a
document. The connection is tested with `POST /2/users/get_current_account` (the
account the token belongs to) and the sync reads `POST /2/files/list_folder` of
the root of the account (not recursive, at most 25 entries). Each file and each
folder becomes one clean, untrusted document (name, path, kind, size and when the
server last modified it), searchable by the brain; the read stops at its cap and
the sync says it is not complete when there may be more behind. Dropbox speaks
in POST even for a read, so every request of this connector is marked as a read
in the fixtures: nothing is ever written to Dropbox. The connector declares a
single read action, so nothing can be written to Dropbox from the app.

