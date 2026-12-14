# Task #261

**The number this task moves:** the `token-wistia`, `token-customerio` and
`token-honeycomb` eval suites (2 required cases each: 13 documents ingested,
0 upstream writes): the offline token-eval suites go from 69 to 72 (216 to
225 cases), and the catalogue of `/connectors` shows three more read-only
connectors (video marketing, lifecycle messaging and observability).

**The task:** Add Wistia, Customer.io and Honeycomb read-only token
connectors to connectors_token/.

**What was asked:** Three new read-only token connectors following the
exact architecture and conventions of `ops_dashboard/connectors_token/`
(`vimeo.py`, `discord.py`, `statuspage.py`, `checkly.py`, `brevo.py`):
1. **Wistia** (slug `wistia`): video marketing - the account
   (`/account.json`), the projects (`/projects.json`) and the medias
   (`/medias.json`) via `api.wistia.com/v1` with the
   `Authorization: Bearer <token>` header.
2. **Customer.io** (slug `customerio`): lifecycle messaging - the campaigns
   (`/campaigns`) and the broadcasts (`/broadcasts`) via
   `api.customer.io/v1` with the `Authorization: Bearer <token>` header.
3. **Honeycomb** (slug `honeycomb`): observability - the auth check
   (`/auth`) and the datasets (`/datasets`) via `api.honeycomb.io/1` with
   the `X-Honeycomb-Team: <token>` header.
Register all three in `ops_dashboard/connectors_token/__init__.py`,
`desktop/conductloop_server.spec` and the catalogue check of
`tests/test_connectors_catalog_ui.py`, add the eval specs and the recorded
fixtures, and the unit + recorded-fixture tests. Only clearly fake
alphanumeric test tokens (never hex strings and never a real key prefix, so
GitHub Push Protection does not fire).

**What was done:** three new modules in `ops_dashboard/connectors_token/`:
`wistia.py`, `customerio.py` and `honeycomb.py`, each a read-only
`TokenConnector` in the shape of `checkly.py` (one credential, kept in the
OS keychain (`connector_tokens`), never in the database, never in a
document, never echoed back in an error; the secret travels in exactly one
header and in no URL, no body and no query string; 401/403 get a message
that says what to do without saying what was pasted; the read is capped at
25 rows per resource and a capped read says it did not finish, so nothing is
pruned as if the set were complete; each connector declares a single read
action, so nothing can be written to Wistia, Customer.io or Honeycomb from
the app).

* **Wistia** (`api.wistia.com`): the token travels in
  `Authorization: Bearer`; the connection is tested with
  `GET /account.json`; the sync reads `GET /account.json`,
  `GET /projects.json` and `GET /medias.json`. The account becomes a
  document (its name and its plan), each project a document (its name, what
  it is for, how many videos it holds and when it was last touched) and each
  media a document (its title, its project, how long it lasts and when it
  was last written).
* **Customer.io** (`api.customer.io`): the token travels in
  `Authorization: Bearer`; the connection is tested with
  `GET /campaigns`; the sync reads `GET /campaigns` and
  `GET /broadcasts`. Each campaign becomes a document (its name, its kind
  and when it was last changed) and each broadcast a document (its subject,
  its state, the campaign it belongs to, how many people received it and
  when it was sent).
* **Honeycomb** (`api.honeycomb.io`): Honeycomb does not want the key in an
  `Authorization` header: the connector reads its own credential (the
  `credential` callable of the kit, as `kit.py` does) and sends the header
  `X-Honeycomb-Team` itself, so the key travels in one header and nowhere
  else - no `Authorization` header is sent at all. The connection is tested
  with `GET /auth`; the sync reads `GET /auth` and `GET /datasets`. The team
  becomes a document (its name and its kind) and each dataset a document
  (its name, its slug, what it is for and when it was last written to).

The three connectors are registered in `ops_dashboard/connectors_token/
__init__.py`, named in the `CONNECTOR_TOKEN_MODULES` of
`desktop/conductloop_server.spec` (so the frozen app keeps them) and listed
in the catalogue check of `tests/test_connectors_catalog_ui.py`. Each one
has an eval suite (`docs/evals/token-wistia.json`, `token-customerio.json`,
`token-honeycomb.json`), a recorded fixture
(`tests/fixtures/token/wistia|customerio|honeycomb/recorded.json`) and its
own test file (`tests/test_connector_wistia.py`,
`test_connector_customerio.py`, `test_connector_honeycomb.py`): connection
test (200, 401 and 403), the sync and the documents it produces, the cap and
the `PARTIAL`, the read-only guard and the fact that the credential never
leaks (not in a document, not in the audit trail, not in the state file, not
in a URL, not in a body).

**Checked:** `ruff check .` on the repo (`All checks passed!`) and `pytest
tests/test_connector_wistia.py tests/test_connector_customerio.py
tests/test_connector_honeycomb.py tests/test_pyinstaller_connectors_spec.py
tests/test_connectors_catalog_ui.py tests/test_token_eval_drafts.py -q`
(284 passed), the offline eval suites of the three connectors (`pytest
tests/test_token_eval_drafts.py -q -k "wistia or customerio or honeycomb"`:
9 passed) and the whole family of connector tests (`pytest
tests/test_connector_*.py tests/test_connectors_*.py tests/test_token_*.py
tests/test_vault_conventions.py -q`: 1911 passed, 9 skipped - the skips are
the browser tests, skipped before this change too), plus the MCP and
surface tests (`tests/test_mcp_*.py tests/test_routes_mcp.py
tests/test_human_paths_reach_connectors.py tests/test_new_surfaces_are_shipped.py`:
166 passed). No network was used.
