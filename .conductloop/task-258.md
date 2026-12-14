# Task #258

**The number this task moves:** the `token-postmark`, `token-helpscout` and
`token-betterstack` eval suites (2 required cases each: 17 documents
ingested, 0 upstream writes): the offline token-eval suites go from 60 to 63
(129 to 135 cases), and the catalogue of `/connectors` shows three more
read-only connectors (transactional email, customer support and uptime
monitoring).

**The task:** Add Postmark, Help Scout and Better Stack read-only token
connectors to connectors_token/.

**What was asked:** Three new read-only token connectors following the
exact architecture and conventions of `ops_dashboard/connectors_token/`
(`resend.py`, `brevo.py`, `paddle.py`):
1. **Postmark** (slug `postmark`): transactional email — servers, delivery
   stats, recent bounces and templates via the Postmark API with the
   `X-Postmark-Server-Token` header.
2. **Help Scout** (slug `helpscout`): customer support — mailboxes and
   recent conversations via the Help Scout v2 API with a Bearer token.
3. **Better Stack** (slug `betterstack`): uptime monitoring and incidents —
   monitors and recent incidents via the Better Stack v2 API with a Bearer
   token.
Register all three in `ops_dashboard/connectors_token/__init__.py` and
`desktop/conductloop_server.spec`, add the eval specs and the recorded
fixtures, and the unit + recorded-fixture tests. Only clearly fake
alphanumeric test tokens (never hex strings and never a real key prefix, so
GitHub Push Protection does not fire).

**What was done:** three new modules in `ops_dashboard/connectors_token/`:
`postmark.py`, `helpscout.py` and `betterstack.py`, each a read-only
`TokenConnector` in the shape of `resend.py` (one credential, kept in the OS
keychain (`connector_tokens`), never in the database, never in a document,
never echoed back in an error; the secret travels in exactly one header and
in no URL, no body and no query string; 401/403 get a message that says
what to do without saying what was pasted; the read is capped at 25 rows per
resource and a capped read says it did not finish, so nothing is pruned as
if the set were complete; each connector declares a single read action, so
nothing can be written to Postmark, Help Scout or Better Stack from the
app).

* **Postmark** (`api.postmarkapp.com`): Postmark does not want the token in
  `Authorization`, so the connector reads its own credential, keeps the
  token in the parts of the credential and sends the header Postmark asks
  for itself, `X-Postmark-Server-Token: <token>` (the kit sends no header
  of its own, and the token is in no URL, no body and no document). A paste
  that is not a token is refused before anything is stored and before any
  request is made. The connection is tested with `GET /servers`; the sync
  reads `GET /servers`, `GET /delivery-stats`, `GET /bounces` and
  `GET /templates`. Each server becomes a document (name, type, when it was
  created, whether the opens are tracked), the delivery stats become a
  document of totals and one document per day (what was sent, delivered and
  bounced), each bounce a document (type, tag, details, when it bounced)
  and each template a document (subject, description, when it was last
  edited). The API key of a server is never read: it is a secret.
* **Help Scout** (`api.helpscout.net`): the token travels in
  `Authorization: Bearer`; the connection is tested with `GET /v2/mailboxes`;
  the sync reads `GET /v2/mailboxes` and `GET /v2/conversations`. Each
  mailbox becomes a document (who answers it, where it writes from) and
  each recent conversation a document (the customer, the assignee, the
  tags, a short preview and how it stands).
* **Better Stack** (`uptime.betterstack.com`): the token travels in
  `Authorization: Bearer`; the connection is tested with
  `GET /api/v2/monitors`; the sync reads `GET /api/v2/monitors` and
  `GET /api/v2/incidents`. Each monitor becomes a document (what is
  watched, whether it is up, the status code and how fast it answers) and
  each recent incident a document (the monitor, the impact, when it started,
  when it was resolved and what was said about it).

The three connectors are registered in `ops_dashboard/connectors_token/
__init__.py`, named in the `CONNECTOR_TOKEN_MODULES` of
`desktop/conductloop_server.spec` (so the frozen app keeps them) and listed
in the catalogue check of `tests/test_connectors_catalog_ui.py`. Each one
has an eval suite (`docs/evals/token-postmark.json`, `token-helpscout.json`,
`token-betterstack.json`), a recorded fixture
(`tests/fixtures/token/postmark|helpscout|betterstack/recorded.json`) and
its own test file (`tests/test_connector_postmark.py`,
`test_connector_helpscout.py`, `test_connector_betterstack.py`): connection
test (200, 401 and 403), the sync and the documents it produces, the cap and
the `PARTIAL`, the read-only guard and the fact that the credential never
leaks (not in a document, not in the audit trail, not in the state file, not
in a URL, not in a body).

**Checked:** `ruff check` on the touched files, `pytest
tests/test_connector_postmark.py tests/test_connector_helpscout.py
tests/test_connector_betterstack.py tests/test_pyinstaller_connectors_spec.py
tests/test_connectors_catalog_ui.py -q` (58 passed), the offline eval
suites of the three connectors (`pytest tests/test_token_eval_drafts.py -q -k
"postmark or helpscout or betterstack"`: 9 passed), every eval suite of the
folder (`pytest tests/test_token_eval_drafts.py`: 198 passed) and the whole
family of connector tests (`pytest tests/test_connector_*.py
tests/test_connectors_*.py -q`: 1489 passed, 8 skipped — the skips are the
browser tests, skipped before this change too). No network was used.
