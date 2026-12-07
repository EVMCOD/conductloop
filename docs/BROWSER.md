# In-app browser and the `browse` tool

ConductLoop's desktop app (macOS 14+) can open a visible Browser tab that an
agent drives with the same gates as a session you start by hand: new sites are
asked about, and click / type / select wait for your approval (`select` always
does). The agent never receives a screenshot — only a text summary of what it
read or did.

## What agents can call

Team agents (chat, scheduled triggers, Telegram) get a `browse` tool:

| Arg | Meaning |
|---|---|
| `task` (required) | One clear goal for the tab |
| `start_url` | Optional `http(s)` URL to open first |
| `mode` | `read` (default) or `act` |
| `title` | Short label on the Browser tab |

- **read:** `open`, `navigate`, `read`, `back`, `scroll`
- **act:** also `click`, `type`, `select` (every select and any other effect
  waits for your approval in the Browser tab)

On Linux and Windows the tool returns `platform_unsupported` and does not open
a session. Caps default to about 50 ¢ and 5 steps; `OPS_BROWSE_TIMEOUT`
(seconds, max 300) is the wall-clock limit for one delegated run. The session
stays in Browser if it times out, so you can take over.

## The `/browser` page

The window of the browser (the bar, the tab strip and the start page) is plain
HTML, CSS and JavaScript with no inline code: `ops_dashboard/web/browser.html`,
`browser.css` and `browser.js`.

The bar understands two things at once:

| What is typed | What happens |
|---|---|
| `https://example.com` | the address is opened as it is |
| `example.com`, `docs.python.org/3` | `https://` is put in front and it is opened |
| `how to bake bread`, `conductloop` | a search on the engine the person chose |

The engine (Google, DuckDuckGo or Brave) is picked in the start page or in the
bar and is kept in the browser of the person (`localStorage`), so the next
visit starts with the same one. A storage that is off is not an error: the
default (Google) is used instead.

When there is nothing open (no tab, or a new blank tab) the window shows the
start page: the search in the middle, the three engines and a few shortcuts
that open at once. Opened in a plain browser — without the desktop app there
are no native tabs — the page says so and the searches open in a new tab of
the browser that is reading it.

The colours of the page come from the design system of the app
(`/theme.css`), like the rest of it: the window of the browser follows the
three doors (light, dark and system) of the app, so it reads like the page
it was opened from.

### One keystroke away

The browser is one of the doors of the app: the sidebar of every page of the
app window carries it (in the desktop app, where the native tabs are) and
the command palette (⌘K, Ctrl+K) opens it from anywhere, with the line that
says what it is under its name — "The web, inside the app" / "La web, dentro
de la app". The page is listed in the palette even when the desktop app is
not there: it says what is missing and opens the web all the same.

### The keys of the browser

The keys everybody already has in the fingers (⌘ on the Mac, Ctrl
everywhere else):

| Key | What it does |
|---|---|
| `⌘L` / `Ctrl+L` | the address bar takes the keyboard and its text is selected |
| `⌘T` / `Ctrl+T` | a new tab opens, with the cursor in the search of the start page |
| `⌘R` / `Ctrl+R` | the tab that is open loads again (the page itself when there is no tab) |
| `⌘W` / `Ctrl+W` | the tab that is open goes away (with no tab the key is left to the browser) |

The start page writes them in a discreet line under the search, in the way the
platform of the person writes them.

### The recent searches

The last queries and addresses of the person are kept in the browser
(`localStorage`, key `cl.browser.history`, twelve of them at most) and never
on the server. The start page shows them as chips: one click opens the page
again, and the discreet "Clear history" button takes the whole list away. A
storage that is off (a private window, a locked profile) is an empty list,
never a broken page.

### The shortcuts of the person

The start page has a "+ Add shortcut" door next to the shortcuts that come
with it. It opens a small form (a name and an address) that is a real dialog
for the screen reader (`role="dialog"`, `aria-modal="true"`) and for the
keyboard: Escape closes it and the focus comes back to the door.

Only `http` and `https` addresses are kept, and a domain without a scheme
gets `https://` in front (`example.com` → `https://example.com`). The list
lives in the browser of the person (`localStorage`, key
`cl.browser.bookmarks`, sixteen at the most) and never on the server: each
shortcut has a discreet cross that takes it away, and a storage that is off is
an empty list, never a broken page.

### Save the page as a lead

The bar has a discreet "Save as lead" button: the page that is open becomes a
prospect of the local Mini-CRM (`/leads`) with one click. The request is a
`POST /api/leads` with three fields:

| Field | What it holds |
|---|---|
| `name` | the title of the page, or its host when the page has no title |
| `website` | the address that is open |
| `source` | `browser` — the Mini-CRM shows where the prospect was found |

The button is grey when there is nothing to save: a blank tab, a local file,
an address that is not `http(s)` and the local network of the person (the
server of the app itself included) are not prospects. Outside the desktop app
there are no tabs, so the address written in the bar is the page that is
open. The person is told what happened — "Saved to /leads" or the reason the
server gave — and the button comes back even when the server says no, so the
click can be tried again.

### The QA check of the page that is open

Next to it, the bar has a discreet "QA check" button: one click and the
local server looks at the page that is open (the Website Health & SEO check
of `url_qa.py`) and says what it finds. The request is a
`POST /api/workflows/check-url` with one field:

| Field | What it holds |
|---|---|
| `url` | the address that is open |

The report comes back in a small sheet over the page (a real dialog for the
screen reader — `role="dialog"`, `aria-modal="true"` — and for the keyboard:
Escape closes it and the focus comes back to the door). It shows the HTTP
status of the answer, the time the page took, the title of the page and the
warnings of the report (no title, no meta description, a slow answer, an
error), each one in the language of the person.

The button is grey when there is no page of the web to look at: a blank tab,
a local file, an address that is not `http(s)` and the local network of the
person are not pages the server can look at. A site that does not answer, a
server that says no and a server that is not there at all are said in the
sheet — never a silent page — and the button comes back every time.

### The address of the page, on the clipboard

The bar has a discreet "Copy URL" button: one click and the address of the
page that is open is on the clipboard of the person, to paste somewhere else.
The button says "Copied" for a moment when the click worked.

The button is grey when there is no page of the web to copy: a blank tab, a
local file, an address that is not `http(s)` and the local network of the
person are not addresses worth pasting somewhere else.

The clipboard of the browser is asked first (`navigator.clipboard.writeText`,
inside a try). A browser that refuses it — or that has no clipboard of its
own — falls back to the old way of copying (a box out of sight, selected and
copied). If neither way works, the person is told in their language and the
button comes back, so the click can be tried again.

### A narrow window

The window of the browser is used in panes that are not wide (half of a
screen, a phone). Below 768px the stylesheet of the page (`browser.css`)
adapts it: the bar wraps instead of overflowing, the address keeps a line of
its own, the panels of the Brain and of the agent go under the page, the
start page gets smaller and the sheets fit the window
(`max-width: calc(100vw - 24px)`).

## Related

- `ops_dashboard/browse_tools.py` — the tool
- `ops_dashboard/sessions/browser.py` / `browser_runner.py` — the session
- `ops_dashboard/web/browser.html` / `browser.js` / `browser.css` — the page
- `docs/PORTABILITY.md` §3 — platform status of the in-app browser
