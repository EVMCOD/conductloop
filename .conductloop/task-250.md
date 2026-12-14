# Task #250

**The number this task moves:** the catalogue of `/connectors` goes from
**20 to 65 MCP servers** a person can find (and copy) in one click, grouped
in **six sections** with a pill per section, and the new
`GET /api/connectors/mcp-catalog` keeps answering **200 with zero 500s**.

**The task:** Expand MCP Connector Catalog to 50+ servers with category
filter pills.

**What was asked:**
1. Expand `ops_dashboard/mcp_catalog.py` from 20 to at least 50 real,
   well-known MCP servers, organised in six sections (databases, developer
   tools and code, cloud and infrastructure, productivity and documents,
   CRM/sales/support, and web/search/automation).
2. Add category filter pills above the MCP Catalog grid in
   `ops_dashboard/web/connectors.html` + `connectors.js`, so the list can
   be narrowed down by section and by the live search of the page.
3. Keep 100% EN/ES i18n parity in `connectors.en.json` / `connectors.es.json`
   and strict CSP compliance.
4. Update `tests/test_mcp_catalog.py` (>= 50 unique servers, valid
   categories, EN/ES descriptions, zero duplicates).

**What was done:** the catalogue of `ops_dashboard/mcp_catalog.py` holds
**65 servers in six sections** — databases (PostgreSQL, SQLite, MySQL,
MongoDB, Redis, DuckDB, Snowflake, BigQuery, Neon, Turso), developer tools
and code (GitHub, GitLab, Linear, Jira, Sentry, Datadog, CircleCI, Docker,
Kubernetes, Context7), cloud and infrastructure (Cloudflare, Supabase,
Vercel, AWS, GCP, Fly.io, Render, Netlify, DigitalOcean), productivity and
documents (Notion, Obsidian, Google Drive, Confluence, Coda, Airtable,
Todoist, Asana, ClickUp, Trello), CRM, sales and support (HubSpot, Stripe,
Salesforce, Intercom, Zendesk, Pipedrive, Shopify, Mailchimp, Resend) and
web, search and automation (Brave Search, Exa, Tavily, Firecrawl,
Playwright, Puppeteer, Fetch, Zapier, n8n, Make, Memory, Sequential
Thinking, Filesystem, Figma, Canva, Slack, Discord). Every entry carries
its id, its name, its section, its line in English and in Spanish, the
command that starts it, the hosted address when it has one, the variables
it needs (the secret ones with a placeholder, never a value) and the page
that documents it. The catalogue is data: nothing in it runs a server and
no secret is in it.

The page of the connectors draws a pill per section above the grid (the
same pills the catalogue of the apps uses), and the tiles are grouped by
section: one click on a pill and the list shows one section, the search
box of the page keeps filtering it, and the count says how many servers
are on screen.

The words of the section are in both languages (the dictionaries of the
page and the copy the file carries), the pills say what they are in the
language of the app, and the page keeps the strict policy: no inline
script, no inline style, no inline handler.

**Checked:** `ruff check` on the touched Python files (all checks passed),
`pytest tests/test_mcp_catalog.py tests/test_i18n_and_csp_global.py -q`
(14 + 8 passed) and the checks of the files touched (`pytest
tests/test_i18n_parity.py tests/test_i18n_completeness.py
tests/test_csp_static.py tests/test_connectors_catalog_ui_static.py
tests/test_connectors_catalog_ui.py tests/test_ui_js_syntax.py
tests/test_web_assets_integrity.py tests/test_ui_js_translation_shadowing.py
tests/test_routes_connectors.py tests/test_connectors_routes.py -q`: 129
passed, 5 skipped — the skipped ones are the browser tests, and there is
no Chrome in this machine). The offline evals (`python -m
ops_dashboard.evals run`): **60/60**, the same as the baseline. No network
was used.
