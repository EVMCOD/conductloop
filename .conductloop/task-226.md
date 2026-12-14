# Task #226

**The number this task moves:** - The `token-mailchimp` eval suite (2 required
cases, 4 documents ingested, 0 upstream writes): every token connector now has
an offline eval suite of its own, 35 of 35 (it was 34 of 34).

**The task:** Add Mailchimp read-only token connector to connectors_token/

**What was asked:** Add a new read-only Mailchimp marketing connector following
the exact pattern of ops_dashboard/connectors_token/dropbox.py and resend.py,
and register it in ops_dashboard/connectors_token/__init__.py: 1. Create
ops_dashboard/connectors_token/mailchimp.py using the base TokenConnector
interface: - Authenticate with a user-provided Mailchimp API Key (format
<key>-<dc>, stored in OS Keychain; derive datacenter <dc> safely from suffix
after '-', never log or echo the key; send via Basic auth anystring:<key>). -
Validate connection via GET https://<dc>.api.mailchimp.com/3.0/ping with clear
error messages on 401/403 or missing datacenter suffix. - Sync audiences/lists
via GET https://<dc>.api.mailchimp.com/3.0/lists?count=25 and recent campaigns
via GET https://<dc>.api.mailchimp.com/3.0/campaigns?count=25&sort_field=send_time&sort_dir=DESC
into clean searchable Brain documents (read-only, strictly no writes). 2.
Register Mailchimp in ops_dashboard/connectors_token/__init__.py so it appears
automatically in /connectors. 3. Add recorded fixture in
tests/fixtures/token/mailchimp/recorded.json, eval in
docs/evals/token-mailchimp.json, and targeted unit tests in
tests/test_connector_mailchimp.py covering connection test (200 & 401), sync of
lists & campaigns, and zero key leakage.

**What was done:** the credential of Mailchimp is one paste that carries two
things — the API key and the datacenter of the account in its suffix
(«<key>-<dc>»). The connector reads that suffix itself (after the last dash,
and only when it has the shape Mailchimp gives it), so the host of the account
(«<dc>.api.mailchimp.com») is derived from the key and never typed by hand.
The key travels only in `Authorization: Basic base64(anystring:<key>)`: never
in a URL, a body or a document, and it is never echoed back in an error. The
connection is tested with `GET /3.0/ping` (the datacenter answers and the key
is accepted) and the sync reads `GET /3.0/lists?count=25` and
`GET /3.0/campaigns?count=25&sort_field=send_time&sort_dir=DESC`. Each
audience becomes one clean, untrusted document (name, id, members,
unsubscribes, open rate and its dates) and each campaign one more (subject,
id, status, type, sender, when it was sent, emails sent and its rates), all
searchable by the brain; the read stops at its cap and the sync says it is not
complete when there may be more behind. The connector declares a single read
action, so nothing can be written to Mailchimp from the app.
