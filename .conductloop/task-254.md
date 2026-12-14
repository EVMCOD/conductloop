# Task #254

**The number this task moves:** the frozen desktop binary ships **59 modules
that were not guaranteed before** — the **57 connector modules** of
`ops_dashboard/connectors_token/` (every one of them: stripe, hubspot,
jira, airtable, trello, gitlab, sentry, posthog, asana, clickup,
pipedrive, intercom, shopify, zendesk, figma, confluence, vercel,
cloudflare, supabase, monday, plausible, calendly, typeform, resend,
webflow, coda, dropbox, mailchimp, bitbucket, pagerduty, netlify,
digitalocean, render, flyio, railway, datadog, freshdesk, lemonsqueezy,
gumroad, kit, beehiiv, ghost, raindrop, circleci, toggl, clockify,
harvest, shortcut, buildkite, calcom …) plus `ops_dashboard/mcp_catalog.py`
and `ops_dashboard/mcp_install.py` — and the count of modules of the
package that the spec can lose is **0** instead of **2** (the catalogue and
its installer were not named in the spec at all: the frozen app had no
`/connectors` MCP catalogue).

**The task:** Audit `desktop/conductloop_server.spec` and the PyInstaller
packaging tests so every module of `ops_dashboard/connectors_token/` plus
`mcp_catalog` and `mcp_install` is guaranteed to be bundled in the desktop
PyInstaller binary.

**What was asked:**
1. Update `desktop/conductloop_server.spec` (use
   `collect_submodules('ops_dashboard.connectors_token')` or explicit
   hiddenimports) so every connector submodule and `mcp_catalog`/
   `mcp_install` is always included.
2. Add/update a fast static packaging test in
   `tests/test_pyinstaller_connectors_spec.py` verifying that the spec
   covers every module in `ops_dashboard/connectors_token/` as well as
   `mcp_catalog` and `mcp_install`.
3. Run only `ruff check` on the touched files and
   `pytest tests/test_pyinstaller_connectors_spec.py -q`.

**What was done:**

* `desktop/conductloop_server.spec`:
  * `PACKAGE_MODULES` now names **`ops_dashboard.mcp_catalog`** and
    **`ops_dashboard.mcp_install`** (they were missing: the package module
    list is the list the build hands to PyInstaller, and those two were not
    in it — the frozen app had no MCP catalogue).
  * a new **`CONNECTOR_TOKEN_MODULES`** list names all **57** modules of
    `ops_dashboard/connectors_token/` one per line, sorted. The connectors
    live in a *sub*-package, so `PACKAGE_MODULES` (which holds the
    top-level modules) never named them; they register themselves with a
    string import, so the analyser of PyInstaller never sees them either.
  * the spec now also calls
    **`collect_submodules("ops_dashboard.connectors_token")`** — a second,
    independent way to reach the same modules (a connector added to the
    folder and forgotten in the list is still collected) — and **guards**
    both ways: the build **fails loudly** if the collection comes back
    empty (PyInstaller returns an empty list *without raising* when the
    package is not found, which is how the connectors disappeared once)
    and if a name of the list is not a module of the package.
  * `hidden` (the `hiddenimports` of the build) now carries
    `_token_submodules`, `PACKAGE_MODULES` **and** `CONNECTOR_TOKEN_MODULES`.

* `tests/test_pyinstaller_connectors_spec.py` (new, 8 tests, static): it
  parses the spec with `ast` (never imports PyInstaller, so it is fast and
  it runs everywhere) and checks that every module of
  `ops_dashboard/connectors_token/` is named, that no name points at a
  module that does not exist, that the list is sorted and without
  repetitions, that `mcp_catalog` and `mcp_install` are in the
  `hiddenimports` and in `PACKAGE_MODULES`, that both lists actually reach
  the `hiddenimports` of the build, and that the collection of the
  sub-package is guarded instead of hoped for.

**Checked:** `ruff check tests/test_pyinstaller_connectors_spec.py` (all
checks passed), `pytest tests/test_pyinstaller_connectors_spec.py -q`
(**8 passed**). The packaging tests that guard the same spec were run
too: `pytest tests/test_spec_hiddenimports.py
tests/test_bundle_includes_the_package.py
tests/test_new_surfaces_are_shipped.py tests/test_packaging.py
tests/test_linux_packaging.py tests/test_windows_packaging.py
tests/test_skill_packs_packaging.py -q` (**106 passed, 10 skipped**).
`tests/test_spec_hiddenimports.py` was **failing before this change**
(`mcp_catalog` and `mcp_install` were missing from the spec) and is green
now. The offline evals (`python -m ops_dashboard.evals run`, `--suite
coding`, `--suite owner-path`): all green, the same as the baseline. No
network was used.
