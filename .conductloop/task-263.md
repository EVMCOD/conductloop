# Task #263

**The number this task moves:** the `token-productboard`, `token-front` and
`token-attio` eval suites (2 required cases each: 13 documents ingested, 0
upstream writes): the offline token-eval suites go from 72 to 75 (225 to 234
cases), and the catalogue of `/connectors` shows three more read-only
connectors (product management, a shared team inbox and a CRM).

**The task:** Add Productboard, Front and Attio read-only token connectors
to connectors_token/.

**What was asked:** Three new read-only token connectors following the
exact architecture and conventions of `ops_dashboard/connectors_token/`
(`wistia.py`, `customerio.py`, `miro.py`, `betterstack.py`):
1. **Productboard** (slug `productboard`): product management & roadmap —
   the features (`/features`) and the customer notes (`/notes`) via
   `api.productboard.com` with the `Authorization: Bearer <token>` and
   `X-Version: 1` headers.
2. **Front** (slug `front`): shared team inbox & customer ops — the inboxes
   (`/inboxes`) and the recent conversations (`/conversations`) via
   `api2.frontapp.com` with the `Authorization: Bearer <token>` header.
3. **Attio** (slug `attio`): modern CRM — the workspace self (`/self`), the
   objects (`/objects`) and the lists (`/lists`) via `api.attio.com/v2`
   with the `Authorization: Bearer <token>` header.
Register all three in `ops_dashboard/connectors_token/__init__.py`,
`desktop/conductloop_server.spec` (alphabetically sorted) and the catalogue
check of `tests/test_connectors_catalog_ui.py`, add the eval specs and the
recorded fixtures, and the unit + recorded-fixture tests. Only clearly fake
alphanumeric test tokens (never hex strings and never a real key prefix, so
GitHub Push Protection does not fire).

**What was done:** three new modules in `ops_dashboard/connectors_token/`:
`productboard.py`, `front.py` and `attio.py`, each a read-only
`TokenConnector` in the shape of `wistia.py` (one credential, kept in the
OS keychain (`connector_tokens`), never in the database, never in a
document, never echoed back in an error; the secret travels in exactly one
header and in no URL, no body and no query string; 401/403 get a message
that says what to do without saying what was pasted; the read is capped at
25 rows per resource and a capped read says it did not finish, so nothing is
pruned as if the set were complete; each connector declares a single read
action, so nothing can be written to Productboard, Front or Attio from the
app).

* **Productboard** (`api.productboard.com`): the token travels in
  `Authorization: Bearer`; the connection is tested with
  `GET /features`; the sync reads `GET /features` and `GET /notes`. The
  `X-Version: 1` header travels with every request: it says which version
  of the API is being asked for, and it is not a secret. Each feature
  becomes a document (its name, its state, the roadmap it belongs to and
  when it was last changed) and each customer note a document (its title,
  what the customer said, who wrote it and when).
* **Front** (`api2.frontapp.com`): the token travels in
  `Authorization: Bearer`; the connection is tested with `GET /inboxes`;
  the sync reads `GET /inboxes` and `GET /conversations`. Each inbox
  becomes a document (its name, its address and the team it belongs to) and
  each conversation a document (its subject, its state, the inbox it went
  through, who is handling it and when it was last touched).
* **Attio** (`api.attio.com/v2`): the token travels in `Authorization:
  Bearer`; the connection is tested with `GET /self`; the sync reads
  `GET /self`, `GET /objects` and `GET /lists`. The workspace becomes a
  document (its name and when it was created), each object a document (its
  name, its plural and what it is for) and each list a document (its name,
  the object it hangs from and when it was last changed).

The three connectors are registered in `ops_dashboard/connectors_token/
__init__.py`, named in the `CONNECTOR_TOKEN_MODULES` of
`desktop/conductloop_server.spec` (so the frozen app keeps them) and listed
in the catalogue check of `tests/test_connectors_catalog_ui.py`. Each one
has an eval suite (`docs/evals/token-productboard.json`, `token-front.json`,
`token-attio.json`), a recorded fixture
(`tests/fixtures/token/productboard|front|attio/recorded.json`) and its own
test file (`tests/test_connector_productboard.py`,
`test_connector_front.py`, `test_connector_attio.py`): connection test
(200, 401 and 403), the sync and the documents it produces, the cap and the
`PARTIAL`, the read-only guard and the fact that the credential never leaks
(not in a document, not in the audit trail, not in the state file, not in a
URL, not in a body).

**Checked:** `ruff check .` on the repo (`All checks passed!`) and `pytest
tests/test_connector_productboard.py tests/test_connector_front.py
tests/test_connector_attio.py tests/test_pyinstaller_connectors_spec.py
tests/test_connectors_catalog_ui.py -q` (59 passed), the offline eval suites
of the three connectors (`pytest tests/test_token_eval_drafts.py -q -k
"productboard or front or attio"`: 9 passed) and the whole family of
connector tests (`pytest tests/test_connector_*.py tests/test_connectors_*.py
tests/test_token_*.py tests/test_vault_conventions.py -q`: 1966 passed, 9
skipped - the skips are the browser tests, skipped before this change too),
plus the MCP and surface tests (`tests/test_mcp_*.py tests/test_routes_mcp.py
tests/test_human_paths_reach_connectors.py tests/test_new_surfaces_are_shipped.py`:
187 passed). No network was used.
