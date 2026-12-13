# Content Security Policy

ConductLoop has **two** policies. They govern different pages, which is easy to
miss because the desktop app shows one window.

| Policy | Where it lives | What it governs |
|---|---|---|
| `app.security.csp` | `desktop/src-tauri/tauri.conf.json` | The assets Tauri serves itself: `desktop/src-tauri/loading/index.html`, the page shown while the sidecar starts. |
| `LEGACY_PAGE_CSP` and the strict `PAGE_CSP` | `ops_dashboard/server_static.py` (the policy of the legacy pages, re-exported by `ops_dashboard/server.py`), `routes_sessions.py`, `routes_connectors.py`, `routes_learning.py`, `routes_agents.py`, `routes_leads.py`, `routes_workflows.py`, `routes_pairing.py` | The dashboard itself. After start-up the window navigates to `http://localhost:7777` (the bundled Python server), so the WebView applies **the server's `Content-Security-Policy` header**, not the one in `tauri.conf.json`. |

Until now `tauri.conf.json` had `"csp": null` and the server sent only
`object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'`
on the legacy pages, so scripts, styles, images and `fetch` targets were not
restricted at all on most of the UI.

## What the UI really loads (inventory)

Scanned in `ops_dashboard/web/` (HTML, JS, CSS), the loading page and the
Python-built pages:

| Kind | Finding | Directive |
|---|---|---|
| Backend origin | Everything is same-origin and relative (`/api/...`). The window uses `http://localhost:7777`; `make serve` uses `127.0.0.1:7777`. | `'self'` |
| Scripts | All `<script src="/...js">` are same-origin. No CDN, no `eval`, no `new Function`, no string `setTimeout`. | `script-src 'self'` |
| Inline scripts | None: the script of every page is a file of its own (`ai.js`, `brain.js`, `media.js`, ...). | none needed |
| Event handlers | None: the pages and the markup `app.js` builds use listeners (`addEventListener`), never `onclick=`. | none needed |
| Styles | `<style>` blocks in 17 pages, `style=` attributes (about 1,000, almost all in `app.js` strings and `index.html`). `@import url('/theme.css')` is same-origin. | `'unsafe-inline'` (legacy only) |
| Fonts | System font stacks only; no `@font-face`, no web fonts. | `font-src 'self'` |
| Images | Same-origin (`/api/pair/qr.svg`, `/api/media/file/<id>`), `data:` SVG (`apple-touch-icon`, manifest icons). | `img-src 'self' data: blob:` |
| Media | Same-origin generated assets, `blob:` for the voice-note recorder (`URL.createObjectURL`). | `media-src 'self' blob:` |
| `fetch`, `EventSource` | Same-origin only (`/api/...`, SSE streams `/api/tasks/<id>/stream`, `/api/agents/<id>/stream`, `/api/boardroom/ceo/<id>/events`). No WebSocket, no beacons. | `connect-src 'self'` |
| BYOK providers | **Not called by the frontend.** Keys are sent to the local server, which calls the provider (Python). No provider origin is needed in `connect-src`. | none |
| Frames | None (`X-Frame-Options: DENY`, no `<iframe>`). In-app browser tabs are separate native WebViews, not frames. | `frame-src 'none'` |
| Service worker | Retired (`sw.js` only unregisters itself). | none |
| Tauri IPC | `browser.js` and `app.js` use `window.__TAURI_INTERNALS__.invoke`, which uses `ipc:` (macOS/Linux) or `http://ipc.localhost` (Windows). | `connect-src ... ipc: http://ipc.localhost` |
| Updater | Runs in Rust (`tauri-plugin-updater`); no WebView request. | none |
| External links | `<a href="https://...">` and `window.open` (docs, provider consoles, note links). Navigation is not governed by CSP. | none |

### The policies

`tauri.conf.json` (loading page, strictest possible):

```
default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:;
font-src 'self'; connect-src ipc: http://ipc.localhost; frame-src 'none';
object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'
```

Tauri 2 appends hashes (local scripts) and a nonce (`<style>` elements) to
`script-src`/`style-src` at build time, so the page's `<style>` block works
without `'unsafe-inline'`. It does **not** cover `style=""` attributes, which is
why the loading page uses a class. `dangerousDisableAssetCspModification` must
stay unset.

`LEGACY_PAGE_CSP` (all dashboard pages that still have inline styles):

```
default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline';
img-src 'self' data: blob:; media-src 'self' blob:; font-src 'self';
connect-src 'self' ipc: http://ipc.localhost; manifest-src 'self'; frame-src 'none';
object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'
```

`'unsafe-inline'` is there **only** in `style-src`, because of the inline
styles listed above; it is not in `default-src`, there is no `'unsafe-eval'`,
and no remote origin is allowed anywhere. `script-src` needs no
`'unsafe-inline'`: no page has an inline `<script>` block and no page has an
`on*=` handler, so the scripts of the pages are files of their own and the
handlers are listeners. The strict `PAGE_CSP` (sessions, connectors, learning,
chat, agents, leads, workflows, pairing) is unchanged: no inline code at all.

Behaviour changes to be aware of:

* A remote image in a note (`![](https://...)` rendered by `renderMarkdown`) no
  longer loads. That is intended: it closes a tracking-pixel / exfiltration
  channel for content that agents or imported notes can write.
* The voice-notes list builds `<audio src="file://...">`. A page served over
  `http://` cannot load `file:` URLs in any browser, so this never worked; it is
  recorded as a known gap in `tests/test_csp_static.py` (fix: serve the file
  through a local route).

## What to refactor to drop `'unsafe-inline'`

In order of effort. `tests/test_csp_static.py` holds the current counts
(`LEGACY_INLINE`) and fails if any grow; lower them as you go.

1. ~~**Inline `<script>` blocks**~~ — **done**: every page that had one has a
   file of its own (`ai.js`, `boardroom-thread.js`, `brain.js`, `media.js`,
   `note.js`, ...), loaded with `<script src="/<page>.js">`.
2. ~~**`onclick=` / `onchange=`**~~ — **done**: `index.html` listens with
   `addEventListener` (`index-actions.js`), and the markup `app.js` builds names
   its action in `data-act="..."`, which one delegated listener runs. The
   handlers of the pages that ask a question (`media.js`, `pair.js`,
   `boardroom-thread.js`) now pass their own labels to the dialog, so the
   buttons answer in the language of the person.

What is left is only the styles (item 3), and `script-src` is already
`'self'` everywhere: `'unsafe-inline'` in `style-src` is the last one.
3. **`style=` attributes and `<style>` blocks**: move to CSS classes in
   `theme.css` / `app.css`; dynamic values go through CSSOM (`el.style.x = ...`),
   which CSP allows. This is the biggest item (about 1,000 occurrences in
   `app.js`) and the least valuable: style injection is far less dangerous than
   script injection, so `style-src 'unsafe-inline'` can be the last thing to go.
4. When the counts reach zero the test **requires** removing the matching
   `'unsafe-inline'`, and the page can move to the strict `PAGE_CSP`.

## Checks

* CI (`tests/test_csp_static.py`, no Mac needed): `tauri.conf.json` parses and
  its CSP is not null; both policies have the minimum directives, no wildcard,
  no scheme-wide source, no `unsafe-eval`; the Tauri IPC sources are present;
  no UI file loads a resource from outside the local server; every inline
  script/handler/style is covered by the policy of the page that has it; the
  server sends the expected header.
* CI (`tests/test_security_boundaries.py`, no Mac needed): the pages of the
  newest surfaces (`/leads`, `/workflows`) are served with the strict policy
  and with the security headers; no endpoint of them answers with a wildcard
  origin; the password of the email account never comes back.
* Not covered by CI (needs the Mac, WKWebView): see the checklist in issue #32
  ("CSP" section): every screen opens with no violation in the WebView console,
  the updater, external links, IPC.
