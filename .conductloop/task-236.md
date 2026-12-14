# Task #236

**The number this task moves:** the `token-lemonsqueezy` eval suite (2
required cases, 6 documents ingested, 0 upstream writes): every token
connector now has an offline eval suite of its own, 44 of 44 (it was 43 of
43).

**The task:** Add Lemon Squeezy read-only token connector to
connectors_token/

**What was asked:** Add a new read-only Lemon Squeezy billing connector
following the exact pattern of ops_dashboard/connectors_token/stripe.py and
freshdesk.py, and register it in
ops_dashboard/connectors_token/__init__.py:
1. Create ops_dashboard/connectors_token/lemonsqueezy.py using the base
TokenConnector interface: - Authenticate with a user-provided Lemon Squeezy
API Key (stored in OS Keychain; never log or echo the key; send via
`Authorization: Bearer <key>` and `Accept: application/vnd.api+json`). -
Validate connection via GET https://api.lemonsqueezy.com/v1/users/me with
clear error messages on 401/403. - Sync recent orders via GET
https://api.lemonsqueezy.com/v1/orders?page[size]=25 and subscriptions via
GET https://api.lemonsqueezy.com/v1/subscriptions?page[size]=25 into clean
searchable Brain documents (read-only, strictly no writes). 2. Register
Lemon Squeezy in ops_dashboard/connectors_token/__init__.py so it appears
automatically in /connectors. 3. Add recorded fixture in
tests/fixtures/token/lemonsqueezy/recorded.json, eval in
docs/evals/token-lemonsqueezy.json, and targeted unit tests in
tests/test_connector_lemonsqueezy.py covering connection test (200 & 401),
sync of orders & subscriptions, and zero key leakage.

**What was done:** Lemon Squeezy needs one secret, the API key, so the
connector is the shape of the Stripe one: the key lives only in the OS
keychain, the kit puts it in `Authorization: Bearer <key>` and the connector
sends the `Accept: application/vnd.api+json` header that JSON:API asks for.
The key is never in a URL, never in a body, never in a document and never
echoed back in an error. The connection is tested with `GET /v1/users/me`
(the key is accepted and the store answers; 401 and 403 get a message that
says what to do without saying what was pasted) and the sync reads
`GET /v1/orders?page[size]=25` and
`GET /v1/subscriptions?page[size]=25`. Each order becomes one clean,
untrusted document (its number, its status, who bought it, what was bought,
how much it was - Lemon Squeezy sends the amount in the smallest unit of
the currency - and when), and each subscription one document (its status,
the product, when it renews, when it ends, when its trial ends). The
connector declares a single read action, so nothing can be written to Lemon
Squeezy from the app.

**Checked:** `ruff check` on the touched files, `pytest
tests/test_connector_lemonsqueezy.py -q` (9 passed), the offline eval suites
(`pytest tests/test_token_eval_drafts.py -q`, 144 passed) and the
registration/catalogue checks of the files touched
(`tests/test_connectors_catalog_ui.py`,
`tests/test_connector_registration_is_frozen_safe.py`,
`tests/test_connector_action_schemas.py`,
`tests/test_connector_catalog_metadata.py`,
`tests/test_connectors_no_account_smoke.py`,
`tests/test_token_view_consistency.py`: 379 passed together). No network
was used.

