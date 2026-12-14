# Task #265

**The number this task moves:** the `token-turso`, `token-neon` and
`token-tinybird` eval suites (2 required cases each: 14 documents ingested,
0 upstream writes): the offline token-eval suites go from 78 to 81 (243 to
252 cases), and the catalogue of `/connectors` shows three more read-only
connectors (edge databases, serverless Postgres, real-time analytics).

**The task:** Add Turso, Neon and Tinybird read-only token connectors to
connectors_token/.

**What was asked:** Three new read-only token connectors following the
exact architecture and conventions of `ops_dashboard/connectors_token/`
(`plane.py`, `loops.py`, `dub.py`, `supabase.py`, `render.py`):
1. **Turso** (slug `turso`): edge SQLite databases - the organizations
   (`/organizations`), the groups of each organization
   (`/organizations/{org}/groups`) and the databases of each organization
   (`/organizations/{org}/databases`) via `api.turso.tech/v1` with the
   `Authorization: Bearer <token>` header.
2. **Neon** (slug `neon`): serverless Postgres - the projects (`/projects`)
   and the branches of each project (`/projects/{id}/branches`) via
   `console.neon.tech/api/v2` with the `Authorization: Bearer <token>`
   header.
3. **Tinybird** (slug `tinybird`): real-time analytics - the datasources
   (`/datasources`) and the pipes (`/pipes`) via `api.tinybird.co/v0` with
   the `Authorization: Bearer <token>` header.
Register all three in `ops_dashboard/connectors_token/__init__.py`,
`desktop/conductloop_server.spec` (alphabetically sorted) and the catalogue
check of `tests/test_connectors_catalog_ui.py`, add the eval specs and the
recorded fixtures, and the unit + recorded-fixture tests. Only clearly fake
alphanumeric test tokens (never hex strings and never a real key prefix, so
GitHub Push Protection does not fire).

**What was done:** three new modules in `ops_dashboard/connectors_token/`:
`turso.py`, `neon.py` and `tinybird.py`, each a read-only `TokenConnector` in
the shape of `dub.py` (one credential, kept in the OS keychain
(`connector_tokens`), never in the database, never in a document, never
echoed back in an error; the secret travels in exactly one header and in no
URL, no body and no query string; 401/403 get a message that says what to do
without saying what was pasted; the read is capped and a capped read says it
did not finish, so nothing is pruned as if the set were complete; each
connector declares a single read action, so nothing can be written to Turso,
Neon or Tinybird from the app).

* **Turso** (`api.turso.tech`): the token travels in `Authorization: Bearer`;
  the connection is tested with `GET /organizations`; the sync reads
  `GET /organizations`, `GET /organizations/<org>/groups` and
  `GET /organizations/<org>/databases` - Turso asks for the groups and the
  databases of an organization by its name, so the organizations are read
  first. The organization becomes a document (its name, its slug and when it
  was created), each group a document (its name, the database it points at
  and when it was last changed) and each database a document (its name, its
  group, its type, its location and its version).
* **Neon** (`console.neon.tech`): the key travels in `Authorization: Bearer`;
  the connection is tested with `GET /projects`; the sync reads
  `GET /projects` and `GET /projects/<id>/branches`. Each project becomes a
  document (its name, its plan, its region, its Postgres version and when it
  was created) and each branch a document (its name, its state, whether it is
  the active one and when it was last active).
* **Tinybird** (`api.tinybird.co`): the token travels in
  `Authorization: Bearer`; the connection is tested with `GET /datasources`;
  the sync reads `GET /datasources` and `GET /pipes`. Each datasource becomes
  a document (its columns, how many rows it holds, whether it is active and
  when it was last updated - the token of the datasource is a secret of the
  provider and never reaches the vault) and each pipe a document (its
  description, the datasource it reads, its type and whether it is active).

The three connectors are registered in `ops_dashboard/connectors_token/
__init__.py`, named in the `CONNECTOR_TOKEN_MODULES` of
`desktop/conductloop_server.spec` (so the frozen app keeps them) and listed
in the catalogue check of `tests/test_connectors_catalog_ui.py`. Each one has
an eval suite (`docs/evals/token-turso.json`, `token-neon.json`,
`token-tinybird.json`), a recorded fixture
(`tests/fixtures/token/turso|neon|tinybird/recorded.json`) and its own test
file (`tests/test_connector_turso.py`, `test_connector_neon.py`,
`test_connector_tinybird.py`): connection test (200, 401 and 403), the sync
and the documents it produces, the cap and the `PARTIAL`, the read-only guard
and the fact that the credential never leaks (not in a document, not in the
audit trail, not in the state file, not in a URL, not in a body).

**Checked:** `ruff check .` on the repo (`All checks passed!`) and `pytest
tests/test_connector_turso.py tests/test_connector_neon.py
tests/test_connector_tinybird.py tests/test_pyinstaller_connectors_spec.py
tests/test_connectors_catalog_ui.py -q` (58 passed), the offline eval suites
of the three connectors (`pytest tests/test_token_eval_drafts.py -q -k
"turso or neon or tinybird"`: 9 passed; the whole draft file: 252 passed) and
the whole family of connector tests (`pytest tests/test_connector_*.py
tests/test_connectors_*.py tests/test_token_*.py -q`: 2034 passed, 9
skipped - the skips are the browser tests). No network was used.
