# Task #218

**The number this task moves:** the connectors a user can reach in /connectors
without reading the whole page: from 0 (a grid of thirty-one tiles to scroll
and read) to 31 (every one of them in one keystroke, or with one click on a
pill). The chip on top of the catalogue says how the catalogue stands, so the
state of the connections is read without opening a single card.

**The task:** Add instant search & category filter pills to the /connectors UI

**What was asked:** With 20+ native and token connectors now available in
/connectors, enhance ops_dashboard/web/connectors.html + connectors.js +
connectors.css so users can find any connector instantly: 1. Add a live search
input at the top of the connector catalog in /connectors that filters connector
cards by name, slug, or description in real time. 2. Add quick status/category
filter pills (All, Connected, Available) plus a live count chip showing how many
connectors are connected vs. available. 3. Maintain 100% EN/ES i18n parity in
ops_dashboard/web/i18n/connectors.en.json and connectors.es.json. 4. Maintain
strict CSP compliance (zero inline scripts, styles, or event handlers). 5. Add
targeted tests in tests/test_connectors_catalog_ui.py verifying /connectors
returns 200, all new token connectors are registered, EN/ES i18n parity holds,
and strict CSP holds.

**What was done:** the catalogue of /connectors now opens with a toolbar: the
search box (which looks at the name, the slug and both descriptions, so
"stripe", "facturación" and "payments" find the same tile), the pills of the
state (Todas / Conectadas / Disponibles), the pills of the sections (drawn
from the connectors that are really there), and a chip that says how many are
connected and how many are available. No inline code: the pills are wired
with addEventListener, and the page keeps its strict policy.
