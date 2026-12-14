# Task #249

**The number this task moves:** the catalogue of `/connectors` goes from
**0 to 20 MCP servers** a person can find (and copy) in one click, next to
the native and token connectors, and the new
`GET /api/connectors/mcp-catalog` answers **200 with zero 500s**.

**The task:** Add curated 1-click MCP Connector Catalog to /connectors UI

**What was asked:**
1. Create `ops_dashboard/mcp_catalog.py` with a clean curated list of 20
   popular official/community MCP servers (Postgres, SQLite, Brave Search,
   Fetch, Filesystem, Playwright, Puppeteer, Memory, Sequential Thinking,
   Exa, Cloudflare, Supabase, Stripe, Sentry, Figma, Zapier, Slack, GitHub,
   Linear, Notion) — each with id, name, category, description_en,
   description_es, command/args template and docs_url.
2. Expose `GET /api/connectors/mcp-catalog` in
   `ops_dashboard/routes_connectors.py`, returning the catalogue as clean
   JSON (zero 500s).
3. In `ops_dashboard/web/connectors.html` + `connectors.js` +
   `connectors.css`, render a clean "MCP Catalog" section showing the 20
   servers, searchable with the existing search bar, with a 1-click
   "Copy MCP JSON" button (with toast confirmation).
4. Keep 100% EN/ES i18n parity in
   `ops_dashboard/web/i18n/connectors.en.json` / `connectors.es.json` and
   strict CSP compliance (zero inline scripts/styles/handlers).
5. Add targeted tests in `tests/test_mcp_catalog.py`; run only `ruff check`
   on the touched files and
   `pytest tests/test_mcp_catalog.py tests/test_i18n_and_csp_global.py -q`.

**What was done:** `ops_dashboard/mcp_catalog.py` is the curated list of
twenty servers, written in the code (what a person finds in one click is a
product decision, not something the machine learns at runtime). Every entry
carries its id, name, category (six sections: databases, search, browser,
developer tools, productivity, SaaS), its line in English and in Spanish,
the command that starts it (a program and its arguments, no shell), the
hosted address when it has one (the hosted servers are reached over HTTP,
and the command is the bridge for the clients that only speak stdio), the
variables it needs — the secret ones with a placeholder, never a value —
and the page that documents it. The catalogue is data: nothing in it runs
a server and no secret is in it.

`GET /api/connectors/mcp-catalog` answers with the whole catalogue
(`ok`, `catalog`, `count`), each entry with the JSON of the server ready
to be pasted into a client. It is guarded like the rest of the group
(local-only, same-origin), and a catalogue that cannot be read is an empty
catalogue — the page shows what it can, and it is not a 500.

The page of the connectors shows a new "MCP catalog" section right below
the catalogue of the apps: one tile per server with its mark, its name,
its section, what it is for (in the language of the app), the command that
starts it and the link to its documentation. The search box of the page
(the one of the apps) filters this list too: one box, one word, both
catalogues. Two ways in: **Copy MCP JSON** puts the JSON of the server on
the clipboard and says so in a toast (with a hidden-field fallback for a
WebView without the async clipboard), and **Use this server** fills the
form of the app with the server (the secret is not filled: there is none
here — the person types it and it goes to the keychain).

The words of the section are in both languages (the dictionaries of the
page and the copy the file carries), and the page keeps the strict policy:
no inline script, no inline style, no inline handler.

**Checked:** `ruff check` on the touched files (all checks passed),
`pytest tests/test_mcp_catalog.py tests/test_i18n_and_csp_global.py -q`
(10 + 8 passed), and the checks of the files touched
(`pytest tests/test_connectors_catalog_ui.py tests/test_i18n_parity.py
tests/test_i18n_completeness.py tests/test_csp_static.py
tests/test_connectors_routes.py tests/test_connectors_catalog_ui_static.py
tests/test_routes_connectors.py tests/test_mcp_routes.py
tests/test_routes_mcp.py tests/test_connectors_framework.py
tests/test_connectors_no_account_smoke.py
tests/test_human_paths_reach_connectors.py tests/test_connectors_guide.py
tests/test_token_kit.py tests/test_a11y_modals_static.py -q`: 263 passed,
5 skipped — the skipped ones are the browser tests, and there is no Chrome
in this machine). The offline evals (`python -m ops_dashboard.evals run`):
**100.00 (60/60)**, the same as the baseline. No network was used.

