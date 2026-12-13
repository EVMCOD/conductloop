# Task #213

**The number this task moves:** - Validate connection via GET https://<domain>/wiki/api/v2/spaces?limit=1 with clear error messages on 401/403.

**The task:** Add Confluence Cloud read-only token connector to connectors_token/

**What was asked:** Add a new read-only Confluence Cloud connector following the exact pattern of ops_dashboard/connectors_token/jira.py and figma.py, and register it in ops_dashboard/connectors_token/__init__.py: 1. Create ops_dashboard/connectors_token/confluence.py using the base TokenConnector interface: - Authenticate with user-provided Confluence Cloud credentials (site domain + email:api_token stored in OS Keychain; never log or echo the token). - Validate connection via GET https://<domain>/wiki/api/v2/spaces?limit=1 with clear error messages on 401/403. - Sync recent pages via GET…
