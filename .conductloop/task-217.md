# Task #217

**The number this task moves:** - Validate the connection via the GraphQL query { me { id name email } } with clear error messages on 401/403, and sync the boards and their recent items into the vault (the `token-monday` eval suite: 2 required cases, 5 documents ingested, 0 upstream writes).

**The task:** Add Monday.com read-only token connector to connectors_token/

**What was asked:** Add a new read-only Monday.com connector following the exact pattern of ops_dashboard/connectors_token/supabase.py and linear.py, and register it in ops_dashboard/connectors_token/__init__.py: 1. Create ops_dashboard/connectors_token/monday.py using the base TokenConnector interface: - Authenticate with a user-provided Monday.com API v2 Token (stored in OS Keychain; never log or echo the token; send via Authorization: <token> header to POST https://api.monday.com/v2). - Validate connection via GraphQL query { me { id name email } } with clear error messages on 401/403 or GraphQL auth errors. - Sync boards & recent items via GraphQL query { boards(limit: 10) { id name state items_page(limit: 25) { items { id name state updated_at } } } } into clean searchable Brain documents (read-only, strictly no mutations). 2. Register Monday.com in ops_dashboard/connectors_token/__init__.py so it appears automatically in /connectors. 3. Add recorded fixture in tests/fixtures/token/monday/recorded.json, eval in docs/evals/token-monday.json, and targeted unit tests in tests/test_connector_monday.py covering connection test (200 & 401), sync of boards & items, and zero token leakage.

