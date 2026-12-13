# Task #220

**The number this task moves:** - Validate the connection via GET
https://api.calendly.com/users/me with clear error messages on 401/403, and sync the 25
scheduled events into the vault (the `token-calendly` eval suite: 2 required cases, 3
documents ingested, 0 upstream writes).

**The task:** Add Calendly read-only token connector to connectors_token/

**What was asked:** Add a new read-only Calendly connector following the exact pattern of
ops_dashboard/connectors_token/plausible.py and posthog.py, and register it in
ops_dashboard/connectors_token/__init__.py: 1. Create ops_dashboard/connectors_token/calendly.py
using the base TokenConnector interface: - Authenticate with a user-provided Calendly Personal
Access Token (stored in OS Keychain; never log or echo the token; send via
Authorization: Bearer <token>). - Validate connection via GET
https://api.calendly.com/users/me with clear error messages on 401/403. - Sync
recent/upcoming scheduled events via GET
https://api.calendly.com/scheduled_events?user=<user_uri>&count=25&sort=start_time:desc
into clean searchable Brain documents (event name, status, start_time, end_time,
location/join_url — read-only, strictly no writes). 2. Register Calendly in
ops_dashboard/connectors_token/__init__.py so it appears automatically in /connectors. 3. Add
recorded fixture in tests/fixtures/token/calendly/recorded.json, eval in
docs/evals/token-calendly.json, and targeted unit tests in tests/test_connector_calendly.py
covering connection test (200 & 401), sync of scheduled events, and zero token leakage.

**What was done:** the credential of Calendly is a single personal access token, so it travels
only in `Authorization: Bearer <token>`: never in a URL, a body or a document. The connection
is tested with `GET /users/me` (the account the token belongs to), and the sync reads
`GET /scheduled_events?user=<user_uri>&count=25&sort=start_time:desc` with the user URI that
the same endpoint returns. Each event becomes one clean, untrusted document (name, status,
start, end, location and join link), all searchable by the brain, and the sync says it is not
complete when there may be more events behind the 25 it read. The connector declares a single
read action, so nothing can be written to Calendly from the app.

