# Task #219

**The number this task moves:** - Validate the connection via GET
https://plausible.io/api/v1/stats/aggregate?site_id=<domain>&period=30d&metrics=visitors,pageviews,bounce_rate,visit_duration
with clear error messages on 401/403, and sync the 30-day aggregate stats and the 25 top
pages into the vault (the `token-plausible` eval suite: 2 required cases, 3 documents
ingested, 0 upstream writes).

**The task:** Add Plausible Analytics read-only token connector to connectors_token/

**What was asked:** Add a new read-only Plausible Analytics connector following the exact pattern of ops_dashboard/connectors_token/posthog.py and shopify.py, and register it in ops_dashboard/connectors_token/__init__.py: 1. Create ops_dashboard/connectors_token/plausible.py using the base TokenConnector interface: - Authenticate with user-provided Plausible site domain + API Key (stored in OS Keychain; never log or echo the key; send via Authorization: Bearer <key>). - Validate connection via GET https://plausible.io/api/v1/stats/aggregate?site_id=<domain>&period=30d&metrics=visitors,pageviews,bounce_rate,visit_duration with clear error messages on 401/403. - Sync 30-day aggregate stats and top pages (GET https://plausible.io/api/v1/stats/breakdown?site_id=<domain>&period=30d&property=event:page&limit=25) into clean searchable Brain documents (read-only, strictly no writes). 2. Register Plausible in ops_dashboard/connectors_token/__init__.py so it appears automatically in /connectors. 3. Add recorded fixture in tests/fixtures/token/plausible/recorded.json, eval in docs/evals/token-plausible.json, and targeted unit tests in tests/test_connector_plausible.py covering connection test (200 & 401), sync of aggregate stats & top pages, and zero key leakage.

**What was done:** the credential of Plausible is the site and its API key in a single
paste («site|key»), parsed by the connector itself: the key travels only in
`Authorization: Bearer <key>` and the site only in the `site_id` of the query, so
nothing secret is ever in a URL, a body or a document. The connection is tested with
the same aggregate endpoint the sync reads (visitors, pageviews, bounce rate and visit
duration of the last 30 days) and the sync adds the 25 top pages of that period: one
clean, untrusted document for the stats and one per page, all searchable by the brain.
The connector declares a single read action, so nothing can be written to Plausible
from the app.
