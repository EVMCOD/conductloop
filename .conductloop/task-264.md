# Task #264

**The number this task moves:** the `token-plane`, `token-loops` and
`token-dub` eval suites (2 required cases each: 11 documents ingested, 0
upstream writes): the offline token-eval suites go from 75 to 78 (234 to 243
cases), and the catalogue of `/connectors` shows three more read-only
connectors (project management, email & lifecycle, link attribution).

**The task:** Add Plane, Loops and Dub read-only token connectors to
connectors_token/.

**What was asked:** Three new read-only token connectors following the
exact architecture and conventions of `ops_dashboard/connectors_token/`
(`attio.py`, `front.py`, `productboard.py`, `honeycomb.py`):
1. **Plane** (slug `plane`): project management - the user profile
   (`/users/me/`) and the projects via `api.plane.so/api/v1` with the
   `X-API-Key: <token>` header.
2. **Loops** (slug `loops`): SaaS email & lifecycle - the API key test
   (`/api-key`), the mailing lists (`/lists`) and the transactional
   templates (`/transactional`) via `app.loops.so/api/v1` with the
   `Authorization: Bearer <token>` header.
3. **Dub** (slug `dub`): link attribution & short links - the domains
   (`/domains`) and the recent links (`/links`) via `api.dub.co` with the
   `Authorization: Bearer <token>` header.
Register all three in `ops_dashboard/connectors_token/__init__.py`,
`desktop/conductloop_server.spec` (alphabetically sorted) and the catalogue
check of `tests/test_connectors_catalog_ui.py`, add the eval specs and the
recorded fixtures, and the unit + recorded-fixture tests. Only clearly fake
alphanumeric test tokens (never hex strings and never a real key prefix, so
GitHub Push Protection does not fire).

**What was done:** three new modules in `ops_dashboard/connectors_token/`:
`plane.py`, `loops.py` and `dub.py`, each a read-only `TokenConnector` in
the shape of `attio.py` (one credential, kept in the OS keychain
(`connector_tokens`), never in the database, never in a document, never
echoed back in an error; the secret travels in exactly one header and in no
URL, no body and no query string; 401/403 get a message that says what to do
without saying what was pasted; the read is capped and a capped read says it
did not finish, so nothing is pruned as if the set were complete; each
connector declares a single read action, so nothing can be written to Plane,
Loops or Dub from the app).

* **Plane** (`api.plane.so`): the key travels in `X-API-Key`, the header
  Plane wants it in (the connector reads its own credential and the kit
  sends no `Authorization` header at all); the connection is tested with
  `GET /users/me/`; the sync reads `GET /users/me/`, `GET /workspaces/` and
  `GET /workspaces/<slug>/projects/` - Plane asks for the projects of a
  workspace by its slug, so the workspaces are read first. The profile
  becomes a document (its name, its email and when it was created) and each
  project a document (its name, its state, its workspace, who leads it and
  when it was last changed).
* **Loops** (`app.loops.so`): the token travels in `Authorization: Bearer`;
  the connection is tested with `GET /api-key`; the sync reads
  `GET /lists` and `GET /transactional`. Each mailing list becomes a
  document (its name and when it was last changed) and each transactional
  template a document (its subject, the address it comes from and when it
  was last changed).
* **Dub** (`api.dub.co`): the token travels in `Authorization: Bearer`;
  the connection is tested with `GET /domains`; the sync reads
  `GET /domains` and `GET /links`. Each domain becomes a document (its
  slug, its project and whether it is verified) and each short link a
  document (its key, its URL, how many clicks it got and when it was last
  touched).

The three connectors are registered in `ops_dashboard/connectors_token/
__init__.py`, named in the `CONNECTOR_TOKEN_MODULES` of
`desktop/conductloop_server.spec` (so the frozen app keeps them) and listed
in the catalogue check of `tests/test_connectors_catalog_ui.py`. Each one
has an eval suite (`docs/evals/token-plane.json`, `token-loops.json`,
`token-dub.json`), a recorded fixture
(`tests/fixtures/token/plane|loops|dub/recorded.json`) and its own test
file (`tests/test_connector_plane.py`, `test_connector_loops.py`,
`test_connector_dub.py`): connection test (200, 401 and 403), the sync and
the documents it produces, the cap and the `PARTIAL`, the read-only guard
and the fact that the credential never leaks (not in a document, not in the
audit trail, not in the state file, not in a URL, not in a body).

**Checked:** `ruff check .` on the repo (`All checks passed!`) and `pytest
tests/test_connector_plane.py tests/test_connector_loops.py
tests/test_connector_dub.py tests/test_pyinstaller_connectors_spec.py
tests/test_connectors_catalog_ui.py -q` (59 passed), the offline eval suites
of the three connectors (`pytest tests/test_token_eval_drafts.py -q -k
"plane or loops or dub"`: 9 passed) and the whole family of connector tests
(`pytest tests/test_connector_*.py tests/test_connectors_*.py
tests/test_token_*.py tests/test_vault_conventions.py -q`: 2021 passed, 9
skipped - the skips are the browser tests, skipped before this change too).
No network was used.
