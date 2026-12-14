# Task #238

**The number this task moves:** the `token-kit` eval suite (2 required cases,
6 documents ingested, 0 upstream writes): every token connector now has an
offline eval suite of its own, 46 of 46 (it was 44 of 44).

**The task:** Add Kit (ConvertKit) read-only token connector to
connectors_token/

**What was asked:** Add a new read-only Kit (formerly ConvertKit) newsletter
connector following the exact pattern of
ops_dashboard/connectors_token/gumroad.py and resend.py, and register it in
ops_dashboard/connectors_token/__init__.py:
1. Create ops_dashboard/connectors_token/kit.py using the base TokenConnector
interface: - Authenticate with a user-provided Kit v4 API Key (stored in OS
Keychain; never log or echo the key; send via X-Kit-Api-Key header). -
Validate connection via GET https://api.kit.com/v4/account with clear error
messages on 401/403. - Sync recent broadcasts via GET
https://api.kit.com/v4/broadcasts?per_page=25 and tags via GET
https://api.kit.com/v4/tags?per_page=25 into clean searchable Brain
documents (read-only, strictly no writes). 2. Register Kit in
ops_dashboard/connectors_token/__init__.py so it appears automatically in
/connectors. 3. Add recorded fixture in
tests/fixtures/token/kit/recorded.json, eval in docs/evals/token-kit.json,
and targeted unit tests in tests/test_connector_kit.py covering connection
test (200 & 401), sync of broadcasts & tags, and zero key leakage.

**What was done:** Kit wants the key in a header of its own, not in
`Authorization`, so the connector reads its own credential (the shape of the
Datadog one) and sends `X-Kit-Api-Key` itself: the key travels in one header
and nowhere else - never in a URL, never in a body, never in a document and
never echoed back in an error. The connection is tested with
`GET /v4/account` (the key is accepted and the account answers; 401 and 403
get a message that says what to do without saying what was pasted) and the
sync reads `GET /v4/broadcasts?per_page=25` and
`GET /v4/tags?per_page=25`. Each broadcast becomes one clean, untrusted
document (its subject, its description, its status, when it was sent, how
many people received it, how it performed - the HTML body is not copied) and
each tag one document (its name and how many subscribers carry it). The
connector declares a single read action, so nothing can be written to Kit
from the app.

The eval suite of the kit itself (`docs/evals/token-kit.json`, the fake
connector) was renamed to `docs/evals/token-fake-kit.json` so that
`docs/evals/token-kit.json` could be the suite of the Kit connector, as the
task asks: no suite was lost, the drafts runner globs both files.

**Checked:** `ruff check` on the touched files, `pytest
tests/test_connector_kit.py -q` (10 passed), the offline eval suites
(`pytest tests/test_token_eval_drafts.py -q`, 150 passed) and the
registration/catalogue checks of the files touched
(`tests/test_connectors_catalog_ui.py`,
`tests/test_connector_registration_is_frozen_safe.py`,
`tests/test_connector_action_schemas.py`,
`tests/test_connector_catalog_metadata.py`,
`tests/test_connectors_no_account_smoke.py`,
`tests/test_token_view_consistency.py`: 243 passed together). No network was
used.
