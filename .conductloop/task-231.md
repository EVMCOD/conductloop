# Task #231

**The number this task moves:** - Validate connection via GET https://api.render.com/v1/owners?limit=1 with clear error messages on 401/403.

**The task:** Add Render read-only token connector to connectors_token/

**What was asked:** Add a new read-only Render cloud connector following the exact pattern of ops_dashboard/connectors_token/digitalocean.py and netlify.py, and register it in ops_dashboard/connectors_token/__init__.py: 1. Create ops_dashboard/connectors_token/render.py using the base TokenConnector interface: - Authenticate with a user-provided Render API Key (stored in OS Keychain; never log or echo the key; send via Authorization: Bearer <key>). - Validate connection via GET https://api.render.com/v1/owners?limit=1 with clear error messages on 401/403. - Sync services via GET…
