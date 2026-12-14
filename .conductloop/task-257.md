# Task #257

**The number this task moves:** the `token-paddle`, `token-sendgrid` and
`token-brevo` eval suites (2 required cases each: 18 documents ingested,
0 upstream writes): the offline token-eval suites go from 57 to 60 (123 to
129 cases), and the catalogue of `/connectors` shows three more read-only
connectors (billing, email delivery and CRM/campaigns).

**The task:** Add Paddle, SendGrid and Brevo read-only token connectors to
connectors_token/.

**What was asked:** Three new read-only token connectors following the
exact architecture and conventions of `ops_dashboard/connectors_token/`
(`resend.py`, `lemonsqueezy.py`, `mailchimp.py`):
1. **Paddle** (slug `paddle`): billing & SaaS revenue — subscriptions,
   transactions and products/prices via the Paddle Billing API v1 with a
   Bearer token.
2. **SendGrid** (slug `sendgrid`): email delivery & marketing — global
   stats, templates and sender identities via the SendGrid v3 API with a
   Bearer token.
3. **Brevo** (slug `brevo`): CRM & email campaigns — account info, email
   campaigns and contact lists via the Brevo v3 API with the `api-key`
   header.
Register all three in `ops_dashboard/connectors_token/__init__.py` and
`desktop/conductloop_server.spec`, add the eval specs and the recorded
fixtures, and the unit + recorded-fixture tests. Only clearly fake
alphanumeric test tokens (never hex strings, never `SG.` or `xkeysib-`
prefixes, so GitHub Push Protection does not fire).

**What was done:** three new modules in `ops_dashboard/connectors_token/`:
`paddle.py`, `sendgrid.py` and `brevo.py`, each a read-only `TokenConnector`
in the shape of `resend.py` (one credential, kept in the OS keychain
(`connector_tokens`), never in the database, never in a document, never
echoed back in an error; the secret travels in exactly one header and in no
URL, no body and no query string; 401/403 get a message that says what to do
without saying what was pasted; the read is capped at 25 rows per resource
and a capped read says it did not finish, so nothing is pruned as if the set
were complete; each connector declares a single read action, so nothing can
be written to Paddle, SendGrid or Brevo from the app).

* **Paddle** (`api.paddle.com`): the key travels in `Authorization: Bearer`;
  the connection is tested with `GET /products`; the sync reads
  `GET /subscriptions?per_page=25`, `GET /transactions?per_page=25`,
  `GET /products` and `GET /prices`. Each subscription becomes a document
  (status, customer, billing cycle, next billing), each transaction a
  document (status, amount, tax and payout in the currency of the account),
  each product and each price a document. Paddle sends the amounts in the
  smallest unit of the currency, so they are converted to plain money.
* **SendGrid** (`api.sendgrid.com`): the key travels in
  `Authorization: Bearer`; the connection is tested with `GET /v3/scopes`;
  the sync reads `GET /v3/stats`, `GET /v3/templates` and
  `GET /v3/sender_identities`. Each day of stats becomes a document (what
  was delivered, opened, clicked and bounced), each template and each
  sender identity a document.
* **Brevo** (`api.brevo.com`): Brevo does not want the key in
  `Authorization`, so the connector reads its own credential, keeps the key
  in the parts of the credential and sends the header Brevo asks for
  itself, `api-key: <key>` (the kit sends no header of its own, and the
  key is in no URL, no body and no document). A paste that is not a key is
  refused before anything is stored and before any request is made. The
  connection is tested with `GET /v3/account`; the sync reads
  `GET /v3/emailCampaigns` and `GET /v3/contacts/lists`. Each campaign
  becomes a document (subject, status, sender, when it was sent and how it
  performed) and each contact list a document (how many contacts, how many
  blacklisted).

The three connectors are registered in `ops_dashboard/connectors_token/
__init__.py`, named in the `CONNECTOR_TOKEN_MODULES` of
`desktop/conductloop_server.spec` (so the frozen app keeps them) and listed
in the catalogue check of `tests/test_connectors_catalog_ui.py`. Each one
has an eval suite (`docs/evals/token-paddle.json`, `token-sendgrid.json`,
`token-brevo.json`), a recorded fixture
(`tests/fixtures/token/paddle|sendgrid|brevo/recorded.json`) and its own
test file (`tests/test_connector_paddle.py`, `test_connector_sendgrid.py`,
`test_connector_brevo.py`): connection test (200, 401 and 403), the sync and
the documents it produces, the cap and the `PARTIAL`, the read-only guard
and the fact that the credential never leaks (not in a document, not in the
audit trail, not in the state file, not in a URL, not in a body).

**Checked:** `ruff check` on the touched files, `pytest
tests/test_connector_paddle.py tests/test_connector_sendgrid.py
tests/test_connector_brevo.py tests/test_pyinstaller_connectors_spec.py -q`
(39 passed), the offline eval suites of the three connectors (`pytest
tests/test_token_eval_drafts.py -q -k "paddle or sendgrid or brevo"`: 9
passed) and the registration/catalogue checks of the files touched (`pytest
tests/test_connector_registration_is_frozen_safe.py
tests/test_connectors_catalog_ui.py tests/test_connector_catalog_metadata.py
tests/test_connector_action_schemas.py -q`: 287 passed). No network was
used.
