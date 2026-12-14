# Task #259

**The number this task moves:** the `token-miro`, `token-vimeo` and
`token-launchdarkly` eval suites (2 required cases each: 11 documents
ingested, 0 upstream writes): the offline token-eval suites go from 63 to 66
(198 to 207 cases), and the catalogue of `/connectors` shows three more
read-only connectors (whiteboards, video hosting and feature flags).

**The task:** Add Miro, Vimeo and LaunchDarkly read-only token connectors to
connectors_token/.

**What was asked:** Three new read-only token connectors following the
exact architecture and conventions of `ops_dashboard/connectors_token/`
(`figma.py`, `paddle.py`, `betterstack.py`, `brevo.py`):
1. **Miro** (slug `miro`): collaborative whiteboards — the boards of the
   workspace and the metadata of each board via the Miro v2 API with a
   Bearer token.
2. **Vimeo** (slug `vimeo`): video hosting and analytics — the account,
   the recent videos, the folders and the projects via the Vimeo API with a
   Bearer token.
3. **LaunchDarkly** (slug `launchdarkly`): feature flags and
   experimentation — the projects and their feature flags via the
   LaunchDarkly v2 API with the token alone in the `Authorization` header.
Register all three in `ops_dashboard/connectors_token/__init__.py` and
`desktop/conductloop_server.spec`, add the eval specs and the recorded
fixtures, and the unit + recorded-fixture tests. Only clearly fake
alphanumeric test tokens (never hex strings and never a real key prefix, so
GitHub Push Protection does not fire).

**What was done:** three new modules in `ops_dashboard/connectors_token/`:
`miro.py`, `vimeo.py` and `launchdarkly.py`, each a read-only
`TokenConnector` in the shape of `betterstack.py` (one credential, kept in
the OS keychain (`connector_tokens`), never in the database, never in a
document, never echoed back in an error; the secret travels in exactly one
header and in no URL, no body and no query string; 401/403 get a message
that says what to do without saying what was pasted; the read is capped at
25 rows per resource and a capped read says it did not finish, so nothing is
pruned as if the set were complete; each connector declares a single read
action, so nothing can be written to Miro, Vimeo or LaunchDarkly from the
app).

* **Miro** (`api.miro.com`): the token travels in
  `Authorization: Bearer`; the connection is tested with `GET /v2/boards`;
  the sync reads `GET /v2/boards` and the metadata of every board
  (`GET /v2/boards/{board_id}`). Each board becomes a document (its name,
  what it is for, who owns it, its team, its tags, when it was created and
  when it was last touched). A board whose metadata cannot be read (it was
  deleted between the list and the call) still yields its document.
* **Vimeo** (`api.vimeo.com`): the token travels in
  `Authorization: Bearer`; the connection is tested with `GET /me`; the
  sync reads `GET /me`, `GET /users/{id}/videos`,
  `GET /users/{id}/folders` and `GET /users/{id}/projects`. Each video
  becomes a document (its name, its length, the plays, the likes, the
  downloads, who can see it and when it was made), each folder a document
  (its name, who can see it) and each project a document (its name). Vimeo
  only shows the projects of an account that belongs to a team: a token
  that may not read them gets no projects, not a broken connection.
* **LaunchDarkly** (`app.launchdarkly.com`): LaunchDarkly wants the token
  alone in `Authorization`, so the connector reads its own credential,
  keeps the token in the parts of the credential and sends that header
  itself (the kit sends no header of its own, and the token is in no URL,
  no body and no document). The connection is tested with
  `GET /api/v2/projects`; the sync reads `GET /api/v2/projects` and the
  flags of every project (`GET /api/v2/flags/{project_key}`). Each project
  becomes a document (its key and its name) and each flag a document (its
  key, its name, its kind, what it is for, its tags, whether it is archived
  and when it was last modified).

The three connectors are registered in `ops_dashboard/connectors_token/
__init__.py`, named in the `CONNECTOR_TOKEN_MODULES` of
`desktop/conductloop_server.spec` (so the frozen app keeps them) and listed
in the catalogue check of `tests/test_connectors_catalog_ui.py`. Each one
has an eval suite (`docs/evals/token-miro.json`, `token-vimeo.json`,
`token-launchdarkly.json`), a recorded fixture
(`tests/fixtures/token/miro|vimeo|launchdarkly/recorded.json`) and its own
test file (`tests/test_connector_miro.py`, `test_connector_vimeo.py`,
`test_connector_launchdarkly.py`): connection test (200, 401 and 403), the
sync and the documents it produces, the cap and the `PARTIAL`, the
read-only guard and the fact that the credential never leaks (not in a
document, not in the audit trail, not in the state file, not in a URL, not
in a body).

**Checked:** `ruff check` on the repo (`ruff check .`: all checks passed) and
`pytest tests/test_connector_miro.py tests/test_connector_vimeo.py
tests/test_connector_launchdarkly.py tests/test_pyinstaller_connectors_spec.py
tests/test_connectors_catalog_ui.py -q` (59 passed), the offline eval
suites of the three connectors (`pytest tests/test_token_eval_drafts.py -q -k
"miro or vimeo or launchdarkly"`: 9 passed), every eval suite of the folder
(`pytest tests/test_token_eval_drafts.py`: 207 passed) and the whole family
of connector tests (`pytest tests/test_connector_*.py
tests/test_connectors_*.py -q`: 1535 passed, 8 skipped — the skips are the
browser tests, skipped before this change too). No network was used.
