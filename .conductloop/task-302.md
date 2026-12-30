# Task #302

**The number this task moves:** the share of the surface of ConductLoop that
a brand-new user can open on a fresh Mac without a single broken door.
The audit covers **33 pages** (every `*.html` of `ops_dashboard/web/`, served
by **35** paths), **74 assets** (every script, stylesheet and image they ask
for), **66 dictionaries** (`/api/i18n/*.json`), **54 scripts**
(`node --check`), **30 bootstrap reads** of the pages, every file of the web
folder at its own path and **every internal link** of the nav and of the
pages: **100%** of them answer `200` with the right MIME type, and **0** of
them answer `404` or `500**. Before this task nobody could say that number:
there was no list of the pages anywhere, so a page that nobody routed (a file
with no path) stayed invisible.

**The task:** Build an End-to-End Full-Surface Real HTTP Smoke, Static
Asset-Link, JS-Syntax & Fresh-Install API Bootstrap Audit across EVERY page
of ConductLoop, and fix whatever it uncovers.

**What was asked:** A `tests/test_full_surface_smoke_audit.py` that boots a
real `ThreadingHTTPServer` over a fresh install (a throwaway database with
the schema of the app and nothing else in it) and sweeps: every page (200,
`text/html`, a body that is not empty, `Content-Security-Policy` and
`X-Content-Type-Options: nosniff`); every asset and every dictionary the
pages ask for (200, the right MIME, valid JSON); every script of the folder
(`node --check` when node is installed, static checks always); the bootstrap
`GET` of every page (200, `application/json`, no 500) against the *registered*
routes of `ops_dashboard/routes_*.py`; and every internal link of the nav
and of the pages (200 or a valid redirect, never 404 or 500).

**What was done:** `tests/test_full_surface_smoke_audit.py` (112 checks) maps
every `*.html` of the web folder to the path that serves it (the map is
checked against the folder both ways, so a page added without a path fails
the audit) and asserts that the path answers with *that* file, byte by byte.
It fetches every `<script src>`, `<link rel=stylesheet href>` and `<img src>`
of every page, every dictionary of every `data-i18n-pages`, every file of the
web folder at its own path, every bootstrap read of the pages (with the
route of each one checked against the registry), and every internal link of
`app-nav.js` and of the pages. It parses every `*.js` with `node --check`
(skipping only when node is absent) and checks statically that no script is
empty, is not UTF-8 or carries a merge-conflict marker.

**What it uncovered and what was fixed:** one real fresh-install defect. The
table of the vectors of the documents (`embeddings`) was created only by the
indexer of the semantic search, so on a fresh install it was not there: the
page of the servers (`GET /api/servers`) counted a table that did not exist,
lost the count of the indexed documents and logged a warning on every visit
("no such table: embeddings"). The schema of the product is complete from
day one now: migration **74** (`ops_dashboard/migrations.py`) creates the
table, taking its shape from `embeddings.EXTRA_SCHEMA` so the two can never
drift apart. The audit guards it (`test_a_fresh_install_has_the_whole_schema`
and `test_the_page_of_the_servers_answers_quietly`, which fails without the
migration).

**What was checked:** `ruff check ops_dashboard tests` (clean),
`mypy --follow-imports=silent` over the 261 modules of
`scripts/mypy-ratchet.txt` (clean), the offline evals (`python -m
ops_dashboard.evals run`: 100.00, 60/60, baseline 100.00) and the tests of
the task: `tests/test_full_surface_smoke_audit.py`,
`tests/test_spec_hiddenimports.py`, `tests/test_locale.py`,
`tests/test_theme_tokens_static.py`, `tests/test_responsive_css_static.py`,
`tests/test_csp_static.py` and `tests/test_i18n_and_csp_global.py` (355
passed), plus the tests of the files it touched (`test_migrations.py`,
`test_billing_tables_retired.py`, `test_db_resilience.py`,
`test_db_public_api.py`, `test_servers.py`, `test_server_smoke.py`,
`test_routes_smoke.py`, `test_server_static.py`, `test_backups.py`,
`test_db_documents.py`, `test_db_search.py`: 156 passed).

**A note about the endpoints of the task:** `/api/taskflows` is not a route
of the product: the library of the playbooks is `GET /api/taskflows/templates`
(`ops_dashboard/routes_taskflows.py`), which is what `web/workflows.js` asks
for. The audit uses the registered path, and it checks that every endpoint
of the sweep is a route of the registry.
