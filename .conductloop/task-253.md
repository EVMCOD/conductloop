# Task #253

**The number this task moves:** the catalogue of `/connectors` goes from
**65 to 126 MCP servers** a person can find (and copy) in one click, and
`GET /api/connectors/mcp-catalog` keeps answering **200 with zero 500s**.

**The task:** Expand MCP Connector Catalog to 100+ curated servers across
all categories.

**What was asked:**
1. Add 50+ additional real MCP servers to `ops_dashboard/mcp_catalog.py`
   covering analytics & BI, finance & billing, AI & vector databases, DevOps
   & security, messaging & communications, and e-commerce & content.
2. Every entry: a unique id, a valid category of the catalogue, a clean line
   in English and in Spanish, the command/args template that starts it and
   the page that documents it.
3. Update `tests/test_mcp_catalog.py` (>= 100 unique servers, zero duplicate
   ids, valid EN/ES descriptions) and run only `ruff check` on the touched
   files and `pytest tests/test_mcp_catalog.py tests/test_i18n_and_csp_global.py -q`.

**What was done:** the catalogue of `ops_dashboard/mcp_catalog.py` holds
**126 servers in the same six sections** (databases, developer tools and
code, cloud and infrastructure, productivity and documents, CRM/sales/
support, web/search/automation), the ones of task #250 untouched and **61
new ones** added on top of them:

* databases (7): Metabase, Looker, Pinecone, Qdrant, Weaviate, Chroma, Milvus;
* developer tools, DevOps and security (13): Terraform, Helm, PagerDuty,
  Opsgenie, Snyk, Buildkite, LaunchDarkly, Grafana, Prometheus, Honeycomb,
  Hugging Face, OpenAI, Strapi;
* cloud, analytics and security (8): PostHog, Plausible, Mixpanel, Amplitude,
  Replicate, ElevenLabs, Vault, Tailscale;
* productivity, meetings and schedules (5): 1Password, Microsoft Teams, Zoom,
  Calendly, Cal.com;
* CRM, sales, billing and support (15): QuickBooks, Xero, Paddle, Lemon
  Squeezy, Brex, Mercury, Plaid, Wise, Chargebee, Recurly, Freshdesk,
  WooCommerce, Gumroad, Kit, Beehiiv;
* web, messaging, commerce and content (13): Telegram, WhatsApp, Twilio,
  SendGrid, Postmark, Perplexity, Google Analytics, Webflow, Ghost,
  Contentful, Sanity, YouTube, Spotify.

(Intercom was already in the catalogue of task #250, so it is not listed
twice: no two servers share an id or a name.)

Every entry carries its id, its name, its section, its line in English and in
Spanish, the command that starts it (with its arguments), the hosted address
when it has one, the variables it needs (the secret ones with a placeholder,
never a value) and the page that documents it. The catalogue is data: nothing
in it runs a server and no secret is in it. The word of the page that says
how many servers there are now says 126 in both languages.

**Checked:** `ruff check` on the touched Python files (all checks passed),
`pytest tests/test_mcp_catalog.py tests/test_i18n_and_csp_global.py -q`
(36 + 14 passed). The checks of the files of the page that the change
touches were run too (`pytest tests/test_i18n_parity.py
tests/test_i18n_completeness.py tests/test_csp_static.py
tests/test_connectors_catalog_ui_static.py tests/test_connectors_catalog_ui.py
tests/test_ui_js_syntax.py tests/test_web_assets_integrity.py
tests/test_ui_js_translation_shadowing.py tests/test_routes_connectors.py
tests/test_connectors_routes.py -q`: 129 passed). The offline evals
(`python -m ops_dashboard.evals run`): **60/60**, the same as the baseline.
No network was used.
