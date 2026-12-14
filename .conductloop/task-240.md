# Task #240

**The number this task moves:** the `token-ghost` eval suite (2 required
cases, 3 documents ingested, 0 upstream writes): the offline token-eval
suites go from 48 to 49 (105 to 107 cases), and the catalogue of
`/connectors` shows one more read-only CMS connector.

**The task:** Add Ghost CMS read-only token connector to connectors_token/

**What was asked:** Add a new read-only Ghost CMS connector following the
exact pattern of ops_dashboard/connectors_token/beehiiv.py and shopify.py,
and register it in ops_dashboard/connectors_token/__init__.py:
1. Create ops_dashboard/connectors_token/ghost.py using the base
TokenConnector interface: - Authenticate with user-provided Ghost site domain
+ Content API Key (stored in OS Keychain; never log or echo the key; pass via
?key=<key>). - Validate connection via GET
https://<domain>/ghost/api/content/settings/?key=<key> with clear error
messages on 401/403. - Sync recent posts via GET
https://<domain>/ghost/api/content/posts/?key=<key>&limit=25&fields=id,title,slug,url,excerpt,published_at,updated_at
into clean searchable Brain documents (read-only, strictly no writes).
2. Register Ghost in ops_dashboard/connectors_token/__init__.py so it appears
automatically in /connectors. 3. Add recorded fixture in
tests/fixtures/token/ghost/recorded.json, eval in docs/evals/token-ghost.json,
and targeted unit tests in tests/test_connector_ghost.py covering connection
test (200 & 401), sync of posts, and zero key leakage.

**What was done:** `ops_dashboard/connectors_token/ghost.py` is a read-only
token connector in the shape of `shopify.py`: the credential is more than one
secret (the domain of the site + the Ghost Content API key) and it travels in
a single paste, `dominio|clave`. The connector reads its own paste, keeps the
domain and the key in the parts of the credential and the kit keeps the whole
thing in the OS keychain (`connector_tokens`); the database keeps no copy of
it. The site is the one host that is not known in advance, so it travels with
the credential and the kit checks that it resolves to a public address (the
same rule the RSS connector applies to the feeds the user configures).

Ghost's Content API does not take the key in a header: it takes it in the
query string (`?key=<clave>`), the way the provider documents it. So the key
travels in the query of the two reads the connector makes and nowhere else:
never in a header, never in a path, never in a body, never in a document and
never echoed back in an error. The connection is tested with
`GET /ghost/api/content/settings/` (the key is accepted and the site
answers; 401 and 403 get a message that says what to do without saying what
was pasted) and the sync reads `GET /ghost/api/content/posts/?limit=25` with
the fields the documents need. Each post becomes one clean, untrusted
document (its id, its title, its slug, when it was published, when it was
updated and its excerpt - the HTML of the excerpt is not copied, the text is)
and the read is capped, so a site with more posts says it did not finish
instead of pruning as if the set were complete. The connector declares a
single read action, so nothing can be written to Ghost from the app.

**Checked:** `ruff check` on the touched files, `pytest
tests/test_connector_ghost.py -q` (9 passed), the offline eval suite of the
connector (`pytest tests/test_token_eval_drafts.py -q -k ghost`: 3 passed) and
the registration/catalogue checks of the files touched (`pytest
tests/test_connector_registration_is_frozen_safe.py
tests/test_connectors_catalog_ui.py -q`: 20 passed). No network was used.
