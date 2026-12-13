# Task #199

**The number this task moves:** - Validate connection via GET https://api.hubapi.com/crm/v3/objects/contacts?limit=1 with clear error messages on 401/403.

**The task:** Add HubSpot read-only token connector to connectors_token/

**What was asked:** Add a new read-only HubSpot connector following the exact pattern of ops_dashboard/connectors_token/stripe.py and register it in ops_dashboard/connectors_token/__init__.py: 1. Create ops_dashboard/connectors_token/hubspot.py using the base TokenConnector interface: - Authenticate with a user-provided HubSpot Private App access token (stored in OS Keychain; never log or echo the token). - Validate connection via GET https://api.hubapi.com/crm/v3/objects/contacts?limit=1 with clear error messages on 401/403. - Sync recent contacts…
