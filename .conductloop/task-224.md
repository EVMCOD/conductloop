# Task #224

**The number this task moves:** - Sync accessible docs via GET https://coda.io/apis/v1/docs?limit=25 and pages for top docs via GET https://coda.io/apis/v1/docs/{docId}/pages?limit=15 (capped cleanly) into searchable Brain…

**The task:** Add Coda read-only token connector to connectors_token/

**What was asked:** Add a new read-only Coda connector following the exact pattern of ops_dashboard/connectors_token/webflow.py and resend.py, and register it in ops_dashboard/connectors_token/__init__.py: 1. Create ops_dashboard/connectors_token/coda.py using the base TokenConnector interface: - Authenticate with a user-provided Coda API Token (stored in OS Keychain; never log or echo the token; send via Authorization: Bearer <token>). - Validate connection via GET https://coda.io/apis/v1/whoami with clear error messages on 401/403. - Sync accessible docs via GET https://coda.io/apis/v1/docs?limit=25 and pages…
