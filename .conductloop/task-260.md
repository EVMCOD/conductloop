# Task #260

**The number this task moves:** the `token-discord`, `token-statuspage` and
`token-checkly` eval suites (2 required cases each: 18 documents ingested, 0
upstream writes): the offline token-eval suites go from 66 to 69 (207 to 216
cases), and the catalogue of `/connectors` shows three more read-only
connectors (team chat, status pages and synthetic monitoring).

**The task:** Add Discord, Statuspage and Checkly read-only token connectors
to connectors_token/.

**What was asked:** Three new read-only token connectors following the
exact architecture and conventions of `ops_dashboard/connectors_token/`
(`miro.py`, `vimeo.py`, `launchdarkly.py`, `betterstack.py`):
1. **Discord** (slug `discord`): community & team chat — the bot profile
   (`/users/@me`), the guilds it is in (`/users/@me/guilds`) and the
   channels of every guild (`/guilds/{id}/channels`) via `discord.com/api/v10`
   with the `Authorization: Bot <token>` header.
2. **Statuspage** (slug `statuspage`): incident & status communication — the
   pages (`/pages`), the components of every page (`/pages/{id}/components`)
   and the recent incidents of every page (`/pages/{id}/incidents`) via
   `api.statuspage.io/v1` with the `Authorization: OAuth <token>` header.
3. **Checkly** (slug `checkly`): synthetic monitoring — the checks (`/checks`)
   and their recent statuses (`/check-statuses`) via `api.checklyhq.com/v1`
   with the `Authorization: Bearer <token>` header.
Register all three in `ops_dashboard/connectors_token/__init__.py`,
`desktop/conductloop_server.spec` and the catalogue check of
`tests/test_connectors_catalog_ui.py`, add the eval specs and the recorded
fixtures, and the unit + recorded-fixture tests. Only clearly fake
alphanumeric test tokens (never hex strings and never a real key prefix, so
GitHub Push Protection does not fire).

**What was done:** three new modules in `ops_dashboard/connectors_token/`:
`discord.py`, `statuspage.py` and `checkly.py`, each a read-only
`TokenConnector` in the shape of `betterstack.py` (one credential, kept in
the OS keychain (`connector_tokens`), never in the database, never in a
document, never echoed back in an error; the secret travels in exactly one
header and in no URL, no body and no query string; 401/403 get a message
that says what to do without saying what was pasted; the read is capped at
25 rows per resource and a capped read says it did not finish, so nothing is
pruned as if the set were complete; each connector declares a single read
action, so nothing can be written to Discord, Statuspage or Checkly from the
app).

* **Discord** (`discord.com`): Discord wants the word `Bot` in front of the
  token, so the header is `Authorization: Bot <token>`; the connection is
  tested with `GET /users/@me`; the sync reads `GET /users/@me`,
  `GET /users/@me/guilds` and the channels of every guild
  (`GET /guilds/{id}/channels`). The bot becomes a document (its id, its
  name, whether it is a bot and whether it is verified), each guild a
  document (its name, what it is for, whether the account owns it and how
  many members it has) and each channel a document (its name, its guild,
  its kind, its topic and whether it is marked NSFW).
* **Statuspage** (`api.statuspage.io`): Statuspage wants the word `OAuth` in
  front of the token, so the header is `Authorization: OAuth <token>`; the
  connection is tested with `GET /pages`; the sync reads `GET /pages`, the
  components of every page (`GET /pages/{id}/components`) and the recent
  incidents of every page (`GET /pages/{id}/incidents`). Each page becomes
  a document (its name, its subdomain and what it is for), each component a
  document (its name, its page, its group and its state) and each incident a
  document (its name, its state, its impact, when it was created, when it
  was resolved and what was said about it).
* **Checkly** (`api.checklyhq.com`): the token travels in
  `Authorization: Bearer`; the connection is tested with `GET /checks`; the
  sync reads `GET /checks` and `GET /check-statuses`. Each check becomes a
  document (its name, its kind, its group and whether it is active) and each
  recent status a document (the check it belongs to, the state of the run
  and when it started and finished).

The three connectors are registered in `ops_dashboard/connectors_token/
__init__.py`, named in the `CONNECTOR_TOKEN_MODULES` of
`desktop/conductloop_server.spec` (so the frozen app keeps them) and listed
in the catalogue check of `tests/test_connectors_catalog_ui.py`. Each one
has an eval suite (`docs/evals/token-discord.json`, `token-statuspage.json`,
`token-checkly.json`), a recorded fixture
(`tests/fixtures/token/discord|statuspage|checkly/recorded.json`) and its own
test file (`tests/test_connector_discord.py`, `test_connector_statuspage.py`,
`test_connector_checkly.py`): connection test (200, 401 and 403), the sync
and the documents it produces, the cap and the `PARTIAL`, the read-only
guard and the fact that the credential never leaks (not in a document, not
in the audit trail, not in the state file, not in a URL, not in a body).

**Checked:** `ruff check .` on the repo (`All checks passed!`) and `pytest
tests/test_connector_discord.py tests/test_connector_statuspage.py
tests/test_connector_checkly.py tests/test_pyinstaller_connectors_spec.py
tests/test_connectors_catalog_ui.py tests/test_token_eval_drafts.py -q`
(274 passed), the offline eval suites of the three connectors (`pytest
tests/test_token_eval_drafts.py -q -k "discord or statuspage or checkly"`:
9 passed), the cross-connector invariants
(`tests/test_connector_action_schemas.py`,
`tests/test_connector_catalog_metadata.py`,
`tests/test_connector_credentials_in_keychain.py`,
`tests/test_bundle_includes_the_package.py`: 313 passed) and the whole family
of connector tests (`pytest tests/test_connector_*.py tests/test_connectors_*.py
-q`: 1580 passed, 8 skipped — the skips are the browser tests, skipped
before this change too). No network was used.

**Known flake (not from this change):** on one run of the family,
`tests/test_connector_circleci.py::test_sync_ingests_the_collaborations_and_the_pipelines`
failed with `unchanged == 3` instead of `5`. The two collaboration documents
carry no upstream timestamp, so their `mtime` is "now": when the two syncs
of that test straddle a second boundary the two documents are rewritten and
count as changed. The test passes on its own and on the next run of the
family; this change touches nothing in that connector.
