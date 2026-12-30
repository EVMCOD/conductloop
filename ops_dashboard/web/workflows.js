// The page of the business workflows (/workflows): the catalog of the
// ready-made agents, and the drawer that renders one of them.
//
// The page ships no inline code (the strict policy of the server:
// script-src 'self', style-src 'self'): everything it does lives here and
// every style lives in workflows.css.

// The language is the person's choice: every word the page writes comes
// from the dictionary, and the page repaints itself when it changes.
// A function declaration, not a const: i18n.js declares a global t() as
// well, and two function declarations may share a name (a const t here
// would be a SyntaxError). Whichever is there last does the work.
function t(key, vars) {
  if (window._i18n && window._i18n.t) return window._i18n.t(key, vars);
  return key;
}
// The words arrive over the network: wait for them, or the page would
// paint keys instead of sentences. i18n.js is deferred, so it runs right
// before DOMContentLoaded — that is when the dictionary can be asked for.
function whenWords(fn){
  const go = () => {
    if (window._i18n && window._i18n.ready) window._i18n.ready().then(fn, fn);
    else fn();
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', go);
  else go();
}
// Names, descriptions and the words of a prompt end up in innerHTML:
// escape them or a title like "<img onerror=…>" runs in the app webview,
// which holds the browser_* capabilities (stored XSS -> browser control).
const esc = s => String(s == null ? '' : s)
  .replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;')
  .replace(/"/g,'&quot;').replace(/'/g,'&#39;');

// ---- The API: one door, and every answer is checked before it is used ----
// A request can fail in three ways: the server is not there (the network
// is down), it answers with an error (4xx/5xx), or it answers with
// something that is not JSON (the error page of a proxy, for example).
// None of them may fail silently: they all become an error with a message
// the person can read, in the language they chose.
async function api(path, options){
  var res;
  try{
    res = await fetch(path, options || {});
  }catch(e){
    throw new Error(t('workflows.err_network'));
  }
  // The body of an error is not always JSON: the parse is inside a try, so
  // a page of HTML is an error and not a crash. The answer of the server is
  // kept on the error, so the caller can say which fields are missing.
  var data = null;
  try{ data = await res.json(); }catch(e){ data = null; }
  if(!data) throw new Error(t('workflows.err_http', {status: res.status}));
  if(!res.ok || data.ok === false){
    var err = new Error(t('workflows.err_request', {msg: String(data.message || data.error || res.status)}));
    err.payload = data;
    throw err;
  }
  return data;
}

// ---- The catalog ----
// The workflows are already loaded: the pills and the search only narrow
// what is on the page. Nothing is asked to the server.
let workflows = [];
let counts = {};
let listFailed = false;
const FILTER = { category: 'all', query: '', favoritesOnly: false };
// The workflow of the drawer, and the prompt it wrote the last time.
let current = null;
let prompt = '';
// The button that opened the drawer: the keyboard goes back to it when
// the drawer closes, so the person does not lose their place in the
// catalog.
let drawerReturnFocus = null;

// The fields that are long enough to deserve a box instead of a line: the
// ones a person pastes into (a transcript, an invoice, a crawl).
const LONG_FIELDS = ['context', 'inbox', 'thread', 'clients', 'scope', 'agenda', 'signals',
                      'idea', 'competitors', 'mentions', 'source', 'invoices', 'subscriptions',
                      'contract', 'notes', 'checks', 'metrics', 'previous', 'pages'];

// ---- The pinned workflows (the favorites of the person) ----
// The workflows that are run most are pinned to the top of the catalog:
// the pin is the little star of the card, and the pill of the filter
// shows only the pinned ones. The list of the pins lives in this browser
// (localStorage) and never on the server: it is the choice of this
// browser and it leaves with it.
const FAVORITES_KEY = 'conductloop_favorite_workflows_v1';
// The ids of the pinned workflows, in the order they were pinned.
let favorites = [];

// The pins that are there, read defensively: the storage of the browser
// may be off (a private window), the value may be broken (another
// version of the app wrote it) and the JSON.parse of a broken value
// throws. Every one of those is an empty list of pins, never a broken
// page.
function loadFavorites() {
  let raw = null;
  try { raw = window.localStorage.getItem(FAVORITES_KEY); }
  catch (e) { return []; }
  if (!raw) return [];
  let parsed = null;
  try { parsed = JSON.parse(raw); }
  catch (e) { return []; }
  if (!Array.isArray(parsed)) return [];
  const ids = [];
  for (let i = 0; i < parsed.length; i++) {
    const id = String(parsed[i] == null ? '' : parsed[i]).trim();
    if (id && ids.indexOf(id) === -1) ids.push(id);
  }
  return ids;
}

// The pins are written back the same defensive way: a storage that is
// off must not break the page (the pin still works for this visit).
function saveFavorites(ids) {
  try { window.localStorage.setItem(FAVORITES_KEY, JSON.stringify(ids || [])); }
  catch (e) { /* the storage is off: the pins stay in memory */ }
}

// Whether a workflow is pinned.
function isFavorite(id) {
  return favorites.indexOf(String(id == null ? '' : id)) >= 0;
}

// Pin a workflow, or let it go. The pins are written and the page is
// painted again: the pinned one moves to the top of the catalog.
function toggleFavorite(id) {
  const key = String(id == null ? '' : id).trim();
  if (!key) return;
  const at = favorites.indexOf(key);
  if (at >= 0) favorites.splice(at, 1);
  else favorites.push(key);
  saveFavorites(favorites);
  renderList();
}

// How many of the pinned workflows the pill of the favorites will show: the
// ones of the family that is chosen and the ones that match what was typed
// (the pill and the family and the search work together). With no family
// and no text, it is every pin there is. The number on the pill is the
// number of workflows the person will see when they press it.
function favoriteCount() {
  const q = (FILTER.query || '').trim().toLowerCase();
  let count = 0;
  for (let i = 0; i < workflows.length; i++) {
    const w = workflows[i];
    if (FILTER.category !== 'all' && String(w.category || '') !== FILTER.category) continue;
    if (q && !workflowMatches(w, q)) continue;
    if (isFavorite(w.id)) count += 1;
  }
  return count;
}

// How many workflows are pinned in the whole catalog (not only in the
// family that is chosen): it is the difference between "nobody has pinned
// one yet" and "there is none in this family".
function totalFavoriteCount() {
  let count = 0;
  for (let i = 0; i < workflows.length; i++) {
    if (isFavorite(workflows[i].id)) count += 1;
  }
  return count;
}

// The star of a workflow in the list, by its id: the keyboard goes back
// to it when the list is painted again.
function favoriteButton(id) {
  const wanted = String(id == null ? '' : id);
  const buttons = document.querySelectorAll('#wf-list button[data-fav]');
  for (let i = 0; i < buttons.length; i++) {
    if (buttons[i].getAttribute('data-fav') === wanted) return buttons[i];
  }
  return null;
}

// The word of the object in the language of the person: the API sends both
// languages, so the page can repaint itself when the language changes.
function localized(obj, base){
  if(!obj) return '';
  const i18n = window._i18n;
  const locale = (i18n && i18n.getLocale && i18n.getLocale()) || 'en';
  const key = base + '_' + String(locale).slice(0, 2);
  return obj[key] || obj[base] || '';
}

// The name of a family, in the language of the person.
function categoryWord(category){
  const key = 'workflows.cat_' + String(category || 'all');
  const word = t(key);
  return word === key ? String(category || 'all') : word;
}

// What the search looks at: the things that tell one workflow from another
// — the id, the family, the name and the description, in both languages.
// The family is looked at by its name too ("Ventas" finds the workflows
// of sales when the page speaks Spanish), because the person searches in
// the language they read. The text is compared in lower case, so
// "Proposal" finds "proposal".
function workflowMatches(w, q) {
  const hay = [w.id, w.category, categoryWord(w.category), w.title, w.title_en, w.title_es,
               w.description, w.description_en, w.description_es]
    .join(' ').toLowerCase();
  return hay.indexOf(q) >= 0;
}

// The workflows the page shows: the ones of the chosen family that also
// match what was typed. The pinned ones come first: the workflows the
// person runs most are the ones they should not have to look for. The
// order of the server is kept inside each group.
function visibleWorkflows() {
  let list = workflows.slice();
  if (FILTER.category !== 'all') {
    list = list.filter(w => String(w.category || '') === FILTER.category);
  }
  if (FILTER.favoritesOnly) {
    list = list.filter(w => isFavorite(w.id));
  }
  const q = (FILTER.query || '').trim().toLowerCase();
  if (q) list = list.filter(w => workflowMatches(w, q));
  return sortFavoritesFirst(list);
}

// The pinned workflows first, the others after: the order of the server
// is kept inside each group.
function sortFavoritesFirst(list) {
  const pinned = [];
  const rest = [];
  for (let i = 0; i < list.length; i++) {
    if (isFavorite(list[i].id)) pinned.push(list[i]);
    else rest.push(list[i]);
  }
  return pinned.concat(rest);
}

// The counters describe every workflow there is (not only the ones the
// pills and the search leave visible): they are the summary of the page.
function renderCounts() {
  const c = counts || {};
  document.getElementById('stat-total').textContent = String(c.all || 0);
  document.getElementById('stat-sales').textContent = String(c.sales || 0);
  document.getElementById('stat-marketing').textContent = String(c.marketing || 0);
  document.getElementById('stat-ops').textContent = String(c.ops || 0);
  document.getElementById('stat-product').textContent = String(c.product || 0);
}

// The chosen pill says so (aria-pressed), so the filter is not only a
// colour: it is also what a screen reader reads out. The pill of the
// favorites is a switch of its own: it can be pressed with a family
// chosen (both have to match, the same way the search works).
function renderFilters() {
  const pills = document.querySelectorAll('#wf-filters .filter');
  for (let i = 0; i < pills.length; i++) {
    const filter = pills[i].getAttribute('data-filter');
    if (filter === 'favorites') {
      pills[i].setAttribute('aria-pressed', FILTER.favoritesOnly ? 'true' : 'false');
      continue;
    }
    const chosen = filter === FILTER.category;
    pills[i].setAttribute('aria-pressed', chosen ? 'true' : 'false');
  }
  renderFavoriteCount();
}

// The count of the pinned workflows, on the pill of the favorites: the
// person sees how many there are before pressing it. The name of the
// button says the same thing, so the number is not only a colour.
function renderFavoriteCount() {
  const count = favoriteCount();
  const box = document.getElementById('wf-fav-count');
  if (box) box.textContent = String(count);
  const pill = document.getElementById('wf-fav-pill');
  if (pill) pill.setAttribute('aria-label', t('workflows.fav_pill', {n: String(count)}));
}

// A workflow of the catalog: its family, its name, what it does, the
// star that pins it and the one button that runs it.
function cardHtml(w) {
  const inputs = w.inputs || [];
  const pinned = isFavorite(w.id);
  const favWord = t(pinned ? 'workflows.fav_remove' : 'workflows.fav_add');
  return '<article class="wf-card">' +
    '<div class="wf-card-top"><div class="wf-card-head">' +
    '<span class="pill wf-cat">' + esc(categoryWord(w.category)) + '</span>' +
    '<button type="button" class="wf-fav" data-fav="' + esc(w.id) + '"' +
    ' aria-pressed="' + (pinned ? 'true' : 'false') + '"' +
    ' aria-label="' + esc(favWord) + '" title="' + esc(favWord) + '">' +
    '<span class="wf-fav-mark" aria-hidden="true">' + (pinned ? '★' : '☆') + '</span>' +
    '</button></div>' +
    '<h3 class="wf-title">' + esc(localized(w, 'title')) + '</h3></div>' +
    '<p class="wf-desc">' + esc(localized(w, 'description')) + '</p>' +
    '<div class="wf-card-foot">' +
      '<span class="hint">' + esc(t('workflows.fields', {n: String(inputs.length)})) + '</span>' +
      '<button type="button" class="wf-run" data-id="' + esc(w.id) + '">' +
      esc(t('workflows.run')) + '</button>' +
    '</div></article>';
}

function renderList() {
  const el = document.getElementById('wf-list');
  const empty = document.getElementById('wf-no-match');
  if (listFailed) {
    el.innerHTML = '<span class="hint">' + esc(t('workflows.could_not_load')) + '</span>';
    if (empty) empty.hidden = true;
    renderVisibleCount(0);
    return;
  }
  renderCounts();
  renderFilters();
  const list = visibleWorkflows();
  // The grid shows the cards, or the reason why there are none. A catalog
  // that has no workflows at all says so; a filter that left every one of
  // them out says it in the empty state below, with the way back.
  if (list.length) el.innerHTML = list.map(cardHtml).join('');
  else if (!workflows.length) el.innerHTML = '<span class="hint">' + esc(t('workflows.no_workflows')) + '</span>';
  else el.innerHTML = '';
  // Two different "there is nothing here": no workflow at all, or one that
  // the filter left out. The second one offers the way back.
  const nothing = workflows.length && !list.length;
  if (empty) {
    empty.hidden = !nothing;
    if (nothing) {
      const msg = document.getElementById('wf-no-match-msg');
      if (msg) msg.textContent = emptyMessage();
    }
  }
  renderVisibleCount(list.length);
}

// The sentence of the empty state: why the catalog shows nothing. It
// depends on what was chosen — the family, the pins or the text — and it
// is said in the language of the person.
function emptyMessage() {
  if (FILTER.favoritesOnly) {
    return totalFavoriteCount() === 0 ? t('workflows.fav_none') : t('workflows.fav_none_here');
  }
  const q = (FILTER.query || '').trim();
  if (q) return t('workflows.no_match_query', {q: q});
  if (FILTER.category !== 'all') return t('workflows.no_match');
  return t('workflows.no_workflows');
}

// How many workflows the filter leaves visible, and how many there are:
// the number next to the search says what the filter did.
function renderVisibleCount(shown) {
  const box = document.getElementById('wf-visible-count');
  if (!box) return;
  box.textContent = t('workflows.showing', {
    n: String(shown),
    total: String(workflows.length)
  });
}

// ---- The drawer of a workflow ----
// The form of its fields. It is built here (not in the page) because the
// fields are different in every workflow.
function buildForm(workflow) {
  const form = document.getElementById('wf-form');
  form.innerHTML = '';
  const inputs = workflow.inputs || [];
  inputs.forEach(f => {
    const field = document.createElement('div');
    field.className = 'wf-field';
    const label = document.createElement('label');
    label.setAttribute('for', 'wf-f-' + f.name);
    label.textContent = localized(f, 'label') + (f.required ? ' *' : '');
    const long = LONG_FIELDS.indexOf(f.name) >= 0;
    const control = document.createElement(long ? 'textarea' : 'input');
    control.id = 'wf-f-' + f.name;
    control.className = 'wf-control';
    if (!long) control.type = 'text';
    else control.rows = 4;
    control.placeholder = localized(f, 'placeholder');
    field.appendChild(label);
    field.appendChild(control);
    form.appendChild(field);
  });
}

// Open the drawer of a workflow: its name, what it does, and its form.
function openDrawer(workflow, trigger) {
  current = workflow;
  prompt = '';
  // The button that opened the drawer is remembered: the keyboard goes
  // back to it when the drawer closes.
  drawerReturnFocus = trigger || null;
  document.getElementById('wf-drawer-title').textContent = localized(workflow, 'title');
  document.getElementById('wf-drawer-cat').textContent = categoryWord(workflow.category);
  document.getElementById('wf-drawer-desc').textContent = localized(workflow, 'description');
  buildForm(workflow);
  // The live tools of this workflow (the check of a website, the preview
  // of the inbox): the ones it has, and only those.
  prepareLive(workflow);
  const error = document.getElementById('wf-error');
  error.hidden = true;
  error.textContent = '';
  const pre = document.getElementById('wf-prompt');
  pre.hidden = true;
  pre.textContent = '';
  document.getElementById('wf-prompt-title').hidden = true;
  document.getElementById('wf-copy').disabled = true;
  // Where the result usually goes (the pipeline of the leads, usually).
  const target = document.getElementById('wf-open-target');
  if (workflow.target_route) {
    target.href = workflow.target_route;
    target.hidden = false;
  } else {
    target.hidden = true;
  }
  document.getElementById('wf-drawer').hidden = false;
  // The focus starts inside the drawer: the first field of the workflow
  // (or the drawer itself, when the workflow has no fields).
  const first = document.querySelector('#wf-form .wf-control');
  if (first) first.focus();
  else {
    const panel = document.querySelector('#wf-drawer .wf-panel');
    if (panel) panel.focus();
  }
}

function closeDrawer() {
  document.getElementById('wf-drawer').hidden = true;
  current = null;
  // The live panel goes away with the drawer: its answer belonged to the
  // workflow that was open.
  liveState = null;
  const panel = document.getElementById('wf-live');
  if (panel) panel.hidden = true;
  // The keyboard goes back to the button that opened the drawer.
  const back = drawerReturnFocus;
  drawerReturnFocus = null;
  if (back && typeof back.focus === 'function' && back.isConnected !== false) back.focus();
}

// The controls of the drawer that can take the focus: the keyboard walks
// through them and never leaves the drawer while it is open.
function drawerFocusables() {
  const panel = document.querySelector('#wf-drawer .wf-panel');
  if (!panel) return [];
  const nodes = panel.querySelectorAll('a[href], button, input, select, textarea, [tabindex]:not([tabindex="-1"])');
  const out = [];
  for (let i = 0; i < nodes.length; i++) {
    if (nodes[i].disabled) continue;
    if (nodes[i].closest('[hidden]')) continue;
    out.push(nodes[i]);
  }
  return out;
}

// The words of the drawer in the new language: the fields keep what the
// person typed, only their labels change.
function relabelDrawer() {
  if (!current) return;
  document.getElementById('wf-drawer-title').textContent = localized(current, 'title');
  document.getElementById('wf-drawer-cat').textContent = categoryWord(current.category);
  document.getElementById('wf-drawer-desc').textContent = localized(current, 'description');
  const inputs = current.inputs || [];
  const labels = document.querySelectorAll('#wf-form label');
  labels.forEach(label => {
    const forId = String(label.getAttribute('for') || '');
    if (forId.indexOf('wf-f-') !== 0) return;
    const field = inputs.filter(f => f.name === forId.slice(5))[0];
    if (!field) return;
    label.textContent = localized(field, 'label') + (field.required ? ' *' : '');
    const control = document.getElementById(forId);
    if (control) control.placeholder = localized(field, 'placeholder');
  });
  // The report of the live panel is painted again with the new words.
  renderLive();
}

// The fields of the form, as the server wants them.
function formValues(workflow) {
  const values = {};
  (workflow.inputs || []).forEach(f => {
    const el = document.getElementById('wf-f-' + f.name);
    values[f.name] = el ? String(el.value || '').trim() : '';
  });
  return values;
}

// Render the prompt of the workflow: the server writes it, the page shows
// it. A field that is required and empty is a 400 that names it, and the
// page says which one.
async function renderPrompt(btn) {
  if (!current) return;
  const error = document.getElementById('wf-error');
  error.hidden = true;
  error.textContent = '';
  btn.disabled = true;
  const label = btn.textContent;
  btn.textContent = t('workflows.rendering');
  try {
    const data = await api('/api/workflows/' + encodeURIComponent(current.id) + '/render', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({values: formValues(current)})
    });
    prompt = String(data.prompt || '');
    const pre = document.getElementById('wf-prompt');
    pre.textContent = prompt;
    pre.hidden = false;
    document.getElementById('wf-prompt-title').hidden = false;
    document.getElementById('wf-copy').disabled = !prompt;
    // The chat of the app opens with the prompt in the box: it is put
    // there, not sent, so a link alone never spends a call.
    document.getElementById('wf-open-chat').href =
      '/chat?q=' + encodeURIComponent(prompt);
  } catch (e) {
    const payload = e.payload || {};
    const fields = payload.fields || [];
    error.textContent = fields.length
      ? t('workflows.missing', {fields: fields.join(', ')})
      : t('workflows.error', {msg: e.message});
    error.hidden = false;
  } finally {
    btn.disabled = false;
    btn.textContent = label;
  }
}

// Copy the prompt: the clipboard of the browser, or the text selected, so
// the person can copy it with the keyboard when the clipboard is not there.
async function copyPrompt() {
  if (!prompt) return;
  try {
    await navigator.clipboard.writeText(prompt);
    notify(t('workflows.copied'));
  } catch (e) {
    selectPrompt();
    notifyError(t('workflows.copy_failed'));
  }
}

// Select the prompt, so the person can copy it with the keyboard.
function selectPrompt() {
  const pre = document.getElementById('wf-prompt');
  if (!pre) return;
  try {
    const range = document.createRange();
    range.selectNodeContents(pre);
    const sel = window.getSelection();
    if (sel) { sel.removeAllRanges(); sel.addRange(range); }
    pre.focus();
  } catch (e) { /* the browser does not let us: the text is still there */ }
}

// ---- The live tools of the drawer ----
// Two of the workflows of the catalog need something that the prompt
// cannot know: how the website answers right now (the health of the
// page) and what is in the inbox (the messages to triage). The local
// server has both, and neither of them asks a model: they are instant
// and they cost nothing.
//
// The tools are written here and not in the page: which ones a workflow
// has depends on the workflow, and the drawer is built by this script.
const LIVE_CHECK_WORKFLOWS = ['uptime_monitor', 'website_qa_audit'];
const LIVE_INBOX_WORKFLOWS = ['email_triage'];
// The last answer of the panel. It is kept so the panel can be painted
// again when the language changes: the words are in the dictionary, the
// data of the report is not.
let liveState = null;
// The messages of the inbox that were already saved as a lead. The keys
// are kept (not the messages): the panel is painted again from time to
// time, and a message that is a lead must keep saying so.
const savedLeadKeys = [];

// Which live tool a workflow has: the check of a URL, the preview of the
// inbox, or none.
function liveTool(workflow) {
  const id = String((workflow && workflow.id) || '');
  if (LIVE_CHECK_WORKFLOWS.indexOf(id) >= 0) return 'check';
  if (LIVE_INBOX_WORKFLOWS.indexOf(id) >= 0) return 'inbox';
  return '';
}

// The word of a key that is built while the page runs (the code of a
// warning, the code of an error, the bucket of a message): the one of the
// dictionary when it is there, the text of the server when it is not.
function wordOf(key, vars, fallback) {
  const word = t(key, vars);
  return word === key ? String(fallback == null ? '' : fallback) : word;
}

// The address to check: the first URL of the fields of the workflow, when
// one of them has it. The check is free, so guessing it saves a paste.
const URL_IN_TEXT = /https?:\/\/[^\s"'<>,]+/i;
function guessUrl(workflow) {
  const values = formValues(workflow || {});
  const names = Object.keys(values);
  for (let i = 0; i < names.length; i++) {
    const found = String(values[names[i]] || '').match(URL_IN_TEXT);
    if (found) return found[0];
  }
  return '';
}

// Show the tools of a workflow in the drawer, and hide the ones it does
// not have. The result of the last run is thrown away: it belonged to the
// workflow that was open before.
function prepareLive(workflow) {
  const panel = document.getElementById('wf-live');
  if (!panel) return;
  const tool = liveTool(workflow);
  liveState = null;
  panel.hidden = !tool;
  const urlBox = document.getElementById('wf-live-url-box');
  const checkBtn = document.getElementById('wf-live-check');
  const inboxBtn = document.getElementById('wf-live-inbox');
  if (urlBox) urlBox.hidden = tool !== 'check';
  if (checkBtn) checkBtn.hidden = tool !== 'check';
  if (inboxBtn) inboxBtn.hidden = tool !== 'inbox';
  const field = document.getElementById('wf-live-url');
  if (field) field.value = tool === 'check' ? guessUrl(workflow) : '';
  renderLive();
}

// The live check of a URL: one request to the local server and one report
// on the screen. The server never raises — a site that does not answer
// comes back as a report that says so, and that report is what the panel
// shows.
async function runLiveCheck(btn) {
  const field = document.getElementById('wf-live-url');
  const url = field ? String(field.value || '').trim() : '';
  if (!url) {
    liveState = {kind: 'check', error: t('workflows.live_url_missing')};
    renderLive();
    return;
  }
  btn.disabled = true;
  const label = btn.textContent;
  btn.textContent = t('workflows.live_checking');
  try {
    const report = await api('/api/workflows/check-url', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({url: url})
    });
    liveState = {kind: 'check', report: report};
  } catch (e) {
    // The body of the answer is kept on the error: a report that says the
    // site did not answer is a result, not a failure of the page.
    const payload = e.payload || null;
    liveState = {
      kind: 'check',
      failed: true,
      report: (payload && payload.ok === false) ? payload : null,
      error: e.message
    };
  } finally {
    btn.disabled = false;
    btn.textContent = label;
  }
  renderLive();
}

// The preview of the inbox: the newest messages, with the bucket of the
// triage in front of every one of them. The account may not be connected
// yet: then the panel says so and sends the person to the page where the
// connection is made.
async function previewInbox(btn) {
  btn.disabled = true;
  const label = btn.textContent;
  btn.textContent = t('workflows.live_inbox_loading');
  try {
    const data = await api('/api/email/inbox?limit=10');
    liveState = {kind: 'inbox', data: data};
  } catch (e) {
    const payload = e.payload || {};
    liveState = {
      kind: 'inbox',
      failed: true,
      error: String(payload.error || ''),
      message: String(payload.message || e.message || '')
    };
  } finally {
    btn.disabled = false;
    btn.textContent = label;
  }
  renderLive();
}

// Paint the last answer of the panel. The words come from the dictionary
// every time, so the panel speaks the language of the person even after
// the language changed.
function renderLive() {
  const box = document.getElementById('wf-live-result');
  if (!box) return;
  if (!liveState) {
    box.innerHTML = '';
    box.hidden = true;
    return;
  }
  box.hidden = false;
  box.innerHTML = liveState.kind === 'inbox' ? inboxHtml(liveState) : checkHtml(liveState);
}

// The report of the check: the status of the answer, the time it took,
// the title of the page and what is wrong with it.
function checkHtml(state) {
  const report = state.report;
  if (!report) {
    // Nothing was checked: the address was missing, or the request could
    // not be made. The sentence of the dictionary says which.
    return '<p class="wf-live-error">' + esc(String(state.error || '')) + '</p>';
  }
  if (report.ok !== true) {
    // The report of a site that did not answer: the reason is in the
    // dictionary, and the words of the server are the backup.
    const code = String(report.error || '');
    const reason = wordOf('workflows.live_err_' + code, null,
                          report.message || state.error || '');
    return '<p class="wf-live-error">' +
      esc(t('workflows.live_check_failed', {msg: reason})) + '</p>';
  }
  const warnings = Array.isArray(report.warnings) ? report.warnings : [];
  let html = '<div class="wf-live-stats">' +
    '<div class="wf-live-stat"><b>' + esc(String(report.status_code || '')) + '</b>' +
      '<span>' + esc(t('workflows.live_status')) + '</span></div>' +
    '<div class="wf-live-stat"><b>' + esc(String(report.latency_ms || '')) + ' ms</b>' +
      '<span>' + esc(t('workflows.live_latency')) + '</span></div>' +
    '</div>';
  const title = String(report.title || '');
  if (title) html += '<p class="wf-live-page-title">' + esc(title) + '</p>';
  if (warnings.length) {
    html += '<p class="wf-live-sub">' + esc(t('workflows.live_warnings')) + '</p>' +
            '<ul class="wf-live-warnings">';
    for (let i = 0; i < warnings.length; i++) {
      html += '<li>' + esc(warningText(warnings[i], report)) + '</li>';
    }
    html += '</ul>';
  } else {
    html += '<p class="wf-live-ok">' + esc(t('workflows.live_no_warnings')) + '</p>';
  }
  return html;
}

// The words of a warning of the report: the ones of the dictionary when
// they are there, the words of the server otherwise.
function warningText(warning, report) {
  const code = String((warning && warning.code) || '');
  const vars = {
    ms: String((report && report.latency_ms) || ''),
    status: String((report && report.status_code) || '')
  };
  return wordOf('workflows.live_warn_' + code, vars, (warning && warning.message) || '');
}

// The messages of the inbox: the bucket of the triage in front of every
// one of them, with the sender, the subject and the first lines.
function inboxHtml(state) {
  if (state.failed) {
    // The account is not connected yet: the person has to do it in the
    // page of the email connection, and the panel says so.
    if (state.error === 'not_configured' || state.error === 'no_password') {
      return '<p class="wf-live-error">' + esc(t('workflows.live_inbox_not_configured')) + '</p>' +
             '<p class="wf-live-note"><a class="wf-live-link" href="/leads">' +
             esc(t('workflows.live_inbox_configure')) + '</a></p>';
    }
    return '<p class="wf-live-error">' +
      esc(t('workflows.live_inbox_failed', {msg: state.message})) + '</p>';
  }
  const data = state.data || {};
  const messages = Array.isArray(data.messages) ? data.messages : [];
  if (!messages.length) {
    return '<p class="wf-live-note">' + esc(t('workflows.live_inbox_empty')) + '</p>';
  }
  let html = '<div class="wf-live-counts">' + countBadges(data.counts || {}) + '</div>' +
             '<ul class="wf-live-messages">';
  for (let i = 0; i < messages.length; i++) {
    html += messageHtml(messages[i], i);
  }
  return html + '</ul>';
}

// The counters of the buckets: how many messages of every kind the
// preview found.
function countBadges(counts) {
  const order = ['urgent', 'client', 'invoice', 'noise'];
  let html = '';
  for (let i = 0; i < order.length; i++) {
    const number = Number((counts || {})[order[i]] || 0);
    if (!number) continue;
    html += '<span class="wf-live-badge" data-cat="' + esc(order[i]) + '">' +
      esc(badgeWord(order[i])) + ' ' + esc(String(number)) + '</span>';
  }
  return html;
}

// The word of a bucket of the triage, in the language of the person.
function badgeWord(category) {
  return wordOf('workflows.live_cat_' + category, null, category);
}

// One message of the inbox: its bucket, its subject, who sent it, the
// first lines of the body and the button that turns it into a lead.
function messageHtml(message, index) {
  const m = message || {};
  const category = String(m.category || 'noise');
  const subject = String(m.subject || '').trim() || t('workflows.live_no_subject');
  const sender = String(m.sender || m.from || '').trim();
  const saved = leadSaved(m);
  return '<li class="wf-live-message">' +
    '<div class="wf-live-message-top">' +
      '<span class="wf-live-badge" data-cat="' + esc(category) + '">' +
        esc(badgeWord(category)) + '</span>' +
      '<span class="wf-live-subject">' + esc(subject) + '</span>' +
    '</div>' +
    '<div class="wf-live-from">' + esc(sender) + '</div>' +
    '<div class="wf-live-snippet">' + esc(String(m.snippet || '')) + '</div>' +
    '<div class="wf-live-message-foot">' + leadButton(m, index, saved) + '</div>' +
  '</li>';
}

// The button of a message: one click turns the message into a lead of
// the Mini-CRM. The place of the message in the list is in the button
// (the panel is painted again from time to time, so the button cannot
// carry the message itself).
function leadButton(message, index, saved) {
  const at = Number(index);
  const place = (isFinite(at) && at >= 0) ? String(Math.floor(at)) : '';
  const word = saved ? t('workflows.live_lead_saved') : t('workflows.live_lead_save');
  return '<button type="button" class="wf-live-lead' + (saved ? ' wf-live-lead-done' : '') + '"' +
    ' data-lead-index="' + esc(place) + '"' +
    (saved ? ' disabled' : '') + '>' + esc(word) + '</button>';
}

// The sender of a message: "Alex Marlow <alex@northwind.example>" is a
// name and an address, "billing@acme.example" is only an address. The
// name is empty when the message does not carry one.
function parseSender(sender) {
  const text = String(sender == null ? '' : sender).trim();
  if (!text) return {name: '', email: ''};
  const angled = text.match(/^([^<>]*)<\s*([^<>]+?)\s*>$/);
  if (angled) {
    return {name: unquote(angled[1]), email: unquote(angled[2])};
  }
  const plain = text.match(/[^\s<>,;:]+@[^\s<>,;:]+/);
  return {name: '', email: plain ? unquote(plain[0]) : ''};
}

// A text of the sender without the quotes that some clients put around it
// (the name of a sender, or its address).
function unquote(text) {
  let out = String(text == null ? '' : text).trim();
  while (out.length > 1) {
    const first = out.charAt(0);
    if ((first === '"' || first === "'") && first === out.charAt(out.length - 1)) {
      out = out.slice(1, out.length - 1).trim();
      continue;
    }
    break;
  }
  return out;
}

// The lead that comes from a message of the inbox: the name of the
// sender (the address when there is no name), the address, the subject
// with the first lines of the body, and the place the lead came from.
function leadBody(message) {
  const m = message || {};
  const sender = parseSender(m.sender || m.from || '');
  const subject = String(m.subject || '').trim();
  const snippet = String(m.snippet || '').trim();
  const notes = [subject, snippet].filter(Boolean).join(' — ');
  return {
    name: sender.name || sender.email,
    email: sender.email,
    notes: notes,
    source: 'inbox_triage'
  };
}

// The key of a message: the sender and the subject are enough to tell
// two messages of the preview apart.
function leadKey(message) {
  const m = message || {};
  return String(m.sender || m.from || '').trim() + '|' + String(m.subject || '').trim();
}

// A message that is already a lead: the button of it says so, also when
// the panel is painted again.
function leadSaved(message) {
  return savedLeadKeys.indexOf(leadKey(message)) >= 0;
}

// Remember that a message is a lead now.
function rememberLead(message) {
  const key = leadKey(message);
  if (savedLeadKeys.indexOf(key) === -1) savedLeadKeys.push(key);
}

// One message of the last preview of the inbox: the button of the panel
// says which one it is (its place in the list).
function inboxMessage(index) {
  const state = liveState;
  if (!state || state.kind !== 'inbox' || state.failed) return null;
  const data = state.data || {};
  const messages = Array.isArray(data.messages) ? data.messages : [];
  const at = Number(index);
  if (!isFinite(at) || at < 0) return null;
  return messages[Math.floor(at)] || null;
}

// One click on a message of the inbox: the message becomes a lead of the
// Mini-CRM (/leads). The button waits for the server with its label
// changed, says "Saved" when the lead is there, and comes back with its
// own label when the server says no.
async function saveLeadFromInbox(btn, index) {
  const message = inboxMessage(index);
  if (!message) return;
  const body = leadBody(message);
  if (!body.name) {
    notifyError(t('workflows.live_lead_no_sender'));
    return;
  }
  let saved = false;
  btn.disabled = true;
  const label = btn.textContent;
  btn.textContent = t('workflows.live_lead_saving');
  try {
    await api('/api/leads', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(body)
    });
    saved = true;
    rememberLead(message);
    btn.textContent = t('workflows.live_lead_saved');
    notify(t('workflows.live_lead_created', {name: body.name}));
  } catch (e) {
    // The lead was not saved: the person is told what happened and the
    // button comes back, so the message can be tried again.
    notifyError(t('workflows.live_lead_failed', {msg: e.message}));
  } finally {
    if (!saved) {
      btn.disabled = false;
      btn.textContent = label;
    }
  }
}

// ---- The list of the server ----
async function load() {
  // The pins of this browser are read before the catalog is painted: the
  // pinned workflows have to be at the top from the first moment.
  favorites = loadFavorites();
  try {
    const data = await api('/api/workflows');
    workflows = (data && data.workflows) || [];
    counts = (data && data.counts) || {};
    listFailed = false;
  } catch (e) {
    workflows = [];
    counts = {};
    listFailed = true;
    // The page says what happened: an empty list would look like "there
    // are no workflows", which is a different thing.
    notifyError(t('workflows.error', {msg: e.message}));
  }
  renderList();
}

// ---- The Skill Workshop ----
// The reusable skills of the agents (task #271): the person writes one,
// edits it, switches it on or off, or retires it. The list comes from the
// local server in one request (no model, no cost, no waiting), and every
// change is one more request to the same server.
//
// The words of the panel are the ones of the dictionary, and the panel is
// painted again when the person changes the language.
let workshopSkills = [];
let workshopFailed = false;
// What the person typed in the search of the workshop.
const WORKSHOP = { query: '' };
// What the panel is doing: 'create', 'edit' or 'delete'.
let workshopMode = 'create';
// The skill the panel is working on (the one being edited or retired).
let workshopCurrent = null;

// One skill of the workshop, by its id (a number for a custom skill, a
// text for a built-in one).
function workshopSkill(id) {
  const wanted = String(id == null ? '' : id);
  for (let i = 0; i < workshopSkills.length; i++) {
    if (String(workshopSkills[i].id) === wanted) return workshopSkills[i];
  }
  return null;
}

// What the search looks at: the name, the description and the slug of the
// skill. The text is compared in lower case, so "Deploy" finds "deploy".
function workshopMatches(skill, q) {
  const hay = [skill.id, skill.slug, skill.name, skill.description].join(' ').toLowerCase();
  return hay.indexOf(q) >= 0;
}

// The skills the panel shows: the ones that match what was typed. The
// search never asks the server: it narrows what is already on the page.
function visibleWorkshopSkills() {
  const q = (WORKSHOP.query || '').trim().toLowerCase();
  if (!q) return workshopSkills;
  return workshopSkills.filter(s => workshopMatches(s, q));
}

// Ask the local server for the skills of the workshop.
async function loadWorkshop() {
  try {
    const data = await api('/api/skills');
    workshopSkills = (data && data.skills) || [];
    workshopFailed = false;
  } catch (e) {
    workshopSkills = [];
    workshopFailed = true;
    // The page says what happened: an empty list would look like "there
    // are no skills", which is a different thing.
    notifyError(t('workflows.skills_failed_load', {msg: e.message}));
  }
  renderWorkshop();
}

// One skill of the workshop, as a card: what it is, whether it is on, and
// the things a person can do with it.
function skillCardHtml(skill) {
  const custom = !skill.built_in;
  const kind = custom ? t('workflows.skills_custom') : t('workflows.skills_builtin');
  const state = skill.enabled ? t('workflows.skills_on') : t('workflows.skills_off');
  const toggle = skill.enabled ? t('workflows.skills_disable') : t('workflows.skills_enable');
  let html = '<article class="wf-skill' + (skill.enabled ? '' : ' wf-skill-off') + '">';
  html += '<div class="wf-skill-main">';
  html += '<div class="wf-skill-top"><span class="pill wf-skill-kind">' + esc(kind) + '</span>' +
          '<h3 class="wf-skill-name">' + esc(skill.name) + '</h3></div>';
  if (skill.description) html += '<p class="wf-skill-desc">' + esc(skill.description) + '</p>';
  html += '<p class="hint wf-skill-state">' + esc(state) + '</p>';
  html += '</div>';
  html += '<div class="wf-skill-actions">';
  html += '<button type="button" class="wf-skill-toggle" data-skill-toggle="' + esc(skill.id) + '"' +
          ' aria-pressed="' + (skill.enabled ? 'true' : 'false') + '">' + esc(toggle) + '</button>';
  // The portable form of the skill (task #293): a standard SKILL.md, the
  // shape every agent of the market reads. Every skill leaves the
  // workshop this way, the ones that ship with the app included.
  html += '<button type="button" class="ghost wf-skill-export" data-skill-export="' + esc(skill.id) + '">' +
          esc(t('workflows.skills_export')) + '</button>';
  // A built-in skill ships with the app: it can be switched on and off,
  // but it cannot be edited nor retired.
  if (custom) {
    html += '<button type="button" class="ghost wf-skill-edit" data-skill-edit="' + esc(skill.id) + '">' +
            esc(t('workflows.skills_edit')) + '</button>';
    html += '<button type="button" class="ghost wf-skill-delete" data-skill-delete="' + esc(skill.id) + '">' +
            esc(t('workflows.skills_delete')) + '</button>';
  }
  html += '</div></article>';
  return html;
}

// The list of the workshop, painted again.
function renderWorkshop() {
  const el = document.getElementById('wf-skill-list');
  if (!el) return;
  const list = visibleWorkshopSkills();
  if (workshopFailed) {
    el.innerHTML = '<span class="hint">' + esc(t('workflows.skills_failed_load_short')) + '</span>';
  } else if (list.length) {
    el.innerHTML = list.map(skillCardHtml).join('');
  } else if (workshopSkills.length) {
    el.innerHTML = '<span class="hint">' + esc(t('workflows.skills_no_match')) + '</span>';
  } else {
    el.innerHTML = '<span class="hint">' + esc(t('workflows.skills_empty')) + '</span>';
  }
  // How many skills the search leaves visible, and how many there are in
  // all: the number says what the search did.
  const count = document.getElementById('wf-skill-count');
  if (count) {
    count.textContent = t('workflows.skills_count', {
      n: String(list.length),
      total: String(workshopSkills.length)
    });
  }
}

// The panel of a skill: it writes a new one, edits an existing one and
// asks before retiring one.
function openSkillModal(mode, skill) {
  workshopMode = mode;
  workshopCurrent = skill || null;
  const modal = document.getElementById('wf-skill-modal');
  const title = document.getElementById('wf-skill-modal-title');
  const desc = document.getElementById('wf-skill-modal-desc');
  const form = document.getElementById('wf-skill-form');
  const name = document.getElementById('wf-skill-name');
  const description = document.getElementById('wf-skill-description');
  const instructions = document.getElementById('wf-skill-instructions');
  const error = document.getElementById('wf-skill-error');
  const save = document.getElementById('wf-skill-save');
  const del = document.getElementById('wf-skill-delete');
  if (error) { error.hidden = true; error.textContent = ''; }
  if (mode === 'delete') {
    // The question comes first: the panel says what it is going to do.
    title.textContent = t('workflows.skills_delete_title');
    desc.textContent = t('workflows.skills_delete_confirm', {name: (skill && skill.name) || ''});
    form.hidden = true;
    save.hidden = true;
    del.hidden = false;
    del.textContent = t('workflows.skills_delete_yes');
  } else {
    title.textContent = mode === 'edit' ? t('workflows.skills_edit_title') : t('workflows.skills_new');
    desc.textContent = t('workflows.skills_form_hint');
    form.hidden = false;
    save.hidden = false;
    save.textContent = t('workflows.skills_save');
    del.hidden = mode !== 'edit';
    del.textContent = t('workflows.skills_delete');
    name.value = skill ? (skill.name || '') : '';
    description.value = skill ? (skill.description || '') : '';
    instructions.value = skill ? (skill.instructions || '') : '';
  }
  modal.hidden = false;
  const focus = mode === 'delete' ? del : name;
  if (focus && focus.focus) focus.focus();
}

// Close the panel of a skill.
function closeSkillModal() {
  const modal = document.getElementById('wf-skill-modal');
  if (modal) modal.hidden = true;
  workshopMode = 'create';
  workshopCurrent = null;
}

// Write the skill of the panel: a new one, or the one being edited.
async function saveSkill(button) {
  const error = document.getElementById('wf-skill-error');
  const name = document.getElementById('wf-skill-name').value.trim();
  const description = document.getElementById('wf-skill-description').value;
  const instructions = document.getElementById('wf-skill-instructions').value;
  if (!name) {
    // The name is the one field the server asks for: the panel says so
    // instead of sending a request that would be refused.
    if (error) { error.hidden = false; error.textContent = t('workflows.skills_name_required'); }
    return;
  }
  const editing = workshopMode === 'edit' && workshopCurrent;
  const body = JSON.stringify({name: name, description: description, instructions: instructions});
  if (button) button.disabled = true;
  try {
    if (editing) {
      await api('/api/skills/' + encodeURIComponent(workshopCurrent.id), {
        method: 'PATCH',
        headers: {'Content-Type': 'application/json'},
        body: body
      });
      notify(t('workflows.skills_updated'));
    } else {
      await api('/api/skills', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: body
      });
      notify(t('workflows.skills_created'));
    }
    closeSkillModal();
    await loadWorkshop();
  } catch (e) {
    const message = t('workflows.skills_failed_save', {msg: e.message});
    if (error) { error.hidden = false; error.textContent = message; }
    notifyError(message);
  } finally {
    if (button) button.disabled = false;
  }
}

// Retire the skill of the panel (the person already said yes to it).
async function deleteSkill(button) {
  if (!workshopCurrent) return;
  if (button) button.disabled = true;
  try {
    await api('/api/skills/' + encodeURIComponent(workshopCurrent.id), {method: 'DELETE'});
    notify(t('workflows.skills_deleted'));
    closeSkillModal();
    await loadWorkshop();
  } catch (e) {
    notifyError(t('workflows.skills_failed_delete', {msg: e.message}));
  } finally {
    if (button) button.disabled = false;
  }
}

// Switch a skill on or off. The state of the skill is kept by the server,
// and the list is painted again with it.
async function toggleWorkshopSkill(id, button) {
  const skill = workshopSkill(id);
  if (!skill) return;
  if (button) button.disabled = true;
  try {
    const data = await api('/api/skills/' + encodeURIComponent(skill.id), {
      method: 'PATCH',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({enabled: !skill.enabled})
    });
    const on = !!(data && data.skill && data.skill.enabled);
    notify(t(on ? 'workflows.skills_enabled' : 'workflows.skills_disabled'));
    await loadWorkshop();
  } catch (e) {
    notifyError(t('workflows.skills_failed_toggle', {msg: e.message}));
    if (button) button.disabled = false;
  }
}

// ---- The portable skill: SKILL.md (task #293) ----
// A skill of the workshop can leave the app as a standard SKILL.md (the
// shape Claude Code, OpenClaw 2.0, Hermes and Antigravity all read), and
// a SKILL.md that somebody else wrote can come in the other way. The
// server answers both: it is the local one that knows the skills, and it
// is the one that writes the file.
//
// The words of the panel are the ones of the dictionary, and the panel is
// painted again when the person changes the language.

// A download, not a new tab: the desktop window cannot open tabs.
function downloadSkillMarkdown(markdown, filename) {
  const blob = new Blob([markdown], {type: 'text/markdown;charset=utf-8'});
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(function () { URL.revokeObjectURL(url); }, 2000);
}

// Take a skill out of the workshop: the local server writes it as a
// SKILL.md and the browser saves it.
async function exportWorkshopSkill(id, button) {
  const skill = workshopSkill(id);
  if (!skill) return;
  if (button) button.disabled = true;
  try {
    const data = await api('/api/skills/' + encodeURIComponent(skill.id) + '/export');
    const markdown = String((data && data.markdown) || '');
    const filename = String((data && data.filename) || 'SKILL.md');
    if (!markdown) {
      notifyError(t('workflows.skills_export_empty'));
      return;
    }
    downloadSkillMarkdown(markdown, filename);
    notify(t('workflows.skills_exported'));
  } catch (e) {
    notifyError(t('workflows.skills_export_failed', {msg: e.message}));
  } finally {
    if (button) button.disabled = false;
  }
}

// The panel of the import: it opens, it takes a file or a text, and it
// writes the skill of the workshop.
function toggleImportPanel() {
  const panel = document.getElementById('wf-skill-import-panel');
  if (!panel) return;
  const open = !!panel.hidden;
  panel.hidden = !open;
  const button = document.getElementById('wf-skill-import');
  if (button) button.setAttribute('aria-expanded', open ? 'true' : 'false');
  if (!open) return;
  const error = document.getElementById('wf-skill-import-error');
  if (error) { error.hidden = true; error.textContent = ''; }
  const text = document.getElementById('wf-skill-import-text');
  if (text && text.focus) text.focus();
}

// Close the panel of the import.
function closeImportPanel() {
  const panel = document.getElementById('wf-skill-import-panel');
  if (panel) panel.hidden = true;
  const button = document.getElementById('wf-skill-import');
  if (button) button.setAttribute('aria-expanded', 'false');
}

// The file the person chose: its text goes into the box of the panel, so
// the person can read it before the import.
async function readSkillFile(ev) {
  const input = ev && ev.target;
  const file = input && input.files ? input.files[0] : null;
  if (!file) return;
  const box = document.getElementById('wf-skill-import-text');
  try {
    const text = await file.text();
    if (box) box.value = text;
  } catch (e) {
    notifyError(t('workflows.skills_import_failed', {msg: e.message}));
  }
}

// Import the SKILL.md of the panel: a new skill of the workshop, and the
// list is painted again with it.
async function importSkill(button) {
  const box = document.getElementById('wf-skill-import-text');
  const error = document.getElementById('wf-skill-import-error');
  const markdown = box ? String(box.value || '').trim() : '';
  if (!markdown) {
    // Nothing to import: the panel says so instead of asking the server
    // for a file that is not there.
    if (error) { error.hidden = false; error.textContent = t('workflows.skills_import_empty'); }
    return;
  }
  if (button) button.disabled = true;
  try {
    await api('/api/skills/import', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({markdown: markdown, enabled: true})
    });
    notify(t('workflows.skills_imported'));
    if (box) box.value = '';
    const file = document.getElementById('wf-skill-import-file');
    if (file) file.value = '';
    if (error) { error.hidden = true; error.textContent = ''; }
    closeImportPanel();
    await loadWorkshop();
  } catch (e) {
    const message = t('workflows.skills_import_failed', {msg: e.message});
    if (error) { error.hidden = false; error.textContent = message; }
    notifyError(message);
  } finally {
    if (button) button.disabled = false;
  }
}

// ---- The Skill Doctor (task #280) ----
// The token budget of the skills of the workshop: what they cost in the
// context window of the agent, and what is wrong with them (a skill
// that is too heavy, one without instructions, two with the same name).
// The answer comes from the local server in one request (no model, no
// cost, no waiting), and the panel is written here.
//
// The words of the panel are the ones of the dictionary, and the panel
// is painted again when the person changes the language.
let doctorReport = null;
let doctorFailed = false;
let doctorError = '';

// The word of a problem of a skill, in the language of the person.
function doctorIssueWord(code){
  if (code === 'heavy') return t('workflows.skills_doctor_heavy');
  if (code === 'empty_instructions') return t('workflows.skills_doctor_empty_instructions');
  if (code === 'duplicate_name') return t('workflows.skills_doctor_duplicate_name');
  return String(code == null ? '' : code);
}

// The number of tokens, the way a person reads a number of tokens.
function doctorTokens(value){
  const n = Number(value);
  if (!isFinite(n)) return '0';
  return String(Math.round(n));
}

// The panel of the doctor, painted again.
function renderDoctor(){
  const panel = document.getElementById('wf-skill-doctor-panel');
  if (!panel) return;
  const report = doctorReport || {};
  const skills = Array.isArray(report.skills) ? report.skills : [];
  const warnings = Array.isArray(report.warnings) ? report.warnings : [];
  const tokens = document.getElementById('wf-doctor-tokens');
  const count = document.getElementById('wf-doctor-warnings');
  const total = document.getElementById('wf-doctor-skills');
  const note = document.getElementById('wf-doctor-note');
  const list = document.getElementById('wf-skill-doctor-list');
  if (tokens) tokens.textContent = doctorTokens(report.enabled_tokens);
  if (count) count.textContent = doctorTokens(report.warning_count);
  if (total) total.textContent = doctorTokens(report.total_skills);
  if (note) {
    if (doctorFailed) {
      note.hidden = false;
      note.className = 'hint wf-doctor-note wf-doctor-note-bad';
      note.textContent = t('workflows.skills_doctor_failed', {msg: doctorError});
    } else if (!warnings.length) {
      note.hidden = false;
      note.className = 'hint wf-doctor-note';
      note.textContent = t('workflows.skills_doctor_ok');
    } else {
      note.hidden = false;
      note.className = 'hint wf-doctor-note';
      note.textContent = t('workflows.skills_doctor_found', {n: String(warnings.length)});
    }
  }
  if (!list) return;
  // The skills that have something wrong with them, the heaviest first:
  // those are the ones the person has to look at.
  const flagged = skills.filter(s => s && Array.isArray(s.issues) && s.issues.length);
  if (!flagged.length) {
    list.innerHTML = '';
    return;
  }
  let html = '';
  for (let i = 0; i < flagged.length && i < 8; i++) {
    const skill = flagged[i];
    html += '<li class="wf-doctor-item">';
    html += '<span class="wf-doctor-name">' + esc(skill.name) + '</span>';
    html += '<span class="pill wf-doctor-token">' +
            esc(t('workflows.skills_doctor_of', {n: doctorTokens(skill.est_tokens)})) + '</span>';
    for (let j = 0; j < (skill.issues || []).length; j++) {
      html += '<span class="pill wf-doctor-issue">' + esc(doctorIssueWord(skill.issues[j])) + '</span>';
    }
    html += '</li>';
  }
  list.innerHTML = html;
}

// Ask the local server for the diagnosis of the skills.
async function loadDoctor(){
  try {
    const data = await api('/api/skills/doctor');
    doctorReport = data || null;
    doctorFailed = false;
  } catch (e) {
    doctorReport = null;
    doctorFailed = true;
    doctorError = e.message || '';
    notifyError(t('workflows.skills_doctor_failed', {msg: doctorError}));
  }
  renderDoctor();
}

// The button of the doctor: it opens the panel and asks for the
// diagnosis (or it closes it, if it was open).
async function toggleDoctorPanel(){
  const panel = document.getElementById('wf-skill-doctor-panel');
  const button = document.getElementById('wf-skill-doctor');
  if (!panel) return;
  const open = panel.hidden;
  panel.hidden = !open;
  if (button) button.setAttribute('aria-expanded', open ? 'true' : 'false');
  if (open) await loadDoctor();
}

// ---- The TaskFlows (task #273) ----
// The 1-click playbooks of /workflows: a curated library of multi-step
// sequences that already know their steps. The library comes from the
// local server in one request (no model, no cost, no waiting), the pills
// narrow what is already on the page, and the button of a card writes a
// run.
//
// The words of the section are the ones of the dictionary, and the
// section is painted again when the person changes the language.
let taskflows = [];
let taskflowsFailed = false;
// The family of playbooks that is chosen (the pills).
const TASKFLOW_FILTER = { category: 'all' };
// The runs of the last while, the newest first.
let taskflowRuns = [];

// The word of a family of the library, in the language of the person.
function taskflowCategoryWord(category){
  const key = 'workflows.tf_cat_' + String(category || 'all');
  const word = t(key);
  return word === key ? String(category || 'all') : word;
}

// The steps of a playbook, in the language of the person: the API sends
// the two lists and they always have the same length, so a step is never
// missing its sentence.
function taskflowSteps(template){
  const steps = Array.isArray(template.steps) ? template.steps : [];
  const spanish = Array.isArray(template.steps_es) ? template.steps_es : [];
  const i18n = window._i18n;
  const locale = (i18n && i18n.getLocale && i18n.getLocale()) || 'en';
  if (String(locale).slice(0, 2) === 'es' && spanish.length === steps.length) return spanish;
  return steps;
}

// The playbooks the page shows: the ones of the family that is chosen.
function visibleTaskflows() {
  if (TASKFLOW_FILTER.category === 'all') return taskflows.slice();
  return taskflows.filter(tf => String(tf.category || '') === TASKFLOW_FILTER.category);
}

// One playbook as a card: its family, its name, what it does, the steps
// it is going to run and the one button that starts it.
function taskflowCardHtml(tf) {
  const steps = taskflowSteps(tf);
  const connectors = Array.isArray(tf.recommended_connectors) ? tf.recommended_connectors : [];
  let html = '<article class="tf-card" id="tf-' + esc(tf.id) + '">';
  html += '<div class="tf-card-top"><span class="pill tf-cat">' +
          esc(taskflowCategoryWord(tf.category)) + '</span>';
  html += '<h3 class="tf-title">' + esc(localized(tf, 'name')) + '</h3></div>';
  html += '<p class="tf-desc">' + esc(localized(tf, 'description')) + '</p>';
  html += '<ol class="tf-steps">';
  for (let i = 0; i < steps.length; i++) html += '<li>' + esc(steps[i]) + '</li>';
  html += '</ol>';
  if (connectors.length) {
    html += '<p class="hint tf-connectors"><b>' + esc(t('workflows.tf_connectors')) + '</b> ' +
            esc(connectors.join(', ')) + '</p>';
  }
  html += '<div class="tf-card-foot"><span class="hint">' +
          esc(t('workflows.tf_steps', {n: String(steps.length)})) + '</span>';
  html += '<button type="button" class="tf-run" data-tf-run="' + esc(tf.id) + '">' +
          esc(t('workflows.tf_run')) + '</button></div>';
  html += '</article>';
  return html;
}

// The list of the playbooks, painted again.
function renderTaskflows() {
  const el = document.getElementById('tf-list');
  if (!el) return;
  const list = visibleTaskflows();
  if (taskflowsFailed) {
    el.innerHTML = '<span class="hint">' + esc(t('workflows.tf_failed_load')) + '</span>';
  } else if (list.length) {
    el.innerHTML = list.map(taskflowCardHtml).join('');
  } else {
    el.innerHTML = '';
  }
  // Nothing in this family: the line says so, and the pills are the way
  // back.
  const none = document.getElementById('tf-no-match');
  if (none) none.hidden = !(taskflows.length && !list.length);
  // How many playbooks the pills leave visible, and how many there are.
  const count = document.getElementById('tf-visible-count');
  if (count) {
    count.textContent = t('workflows.tf_showing', {
      n: String(list.length),
      total: String(taskflows.length)
    });
  }
  // The chosen pill says so (aria-pressed), so the filter is not only a
  // colour: it is also what a screen reader reads out.
  const pills = document.querySelectorAll('#tf-filters .filter');
  for (let i = 0; i < pills.length; i++) {
    const chosen = pills[i].getAttribute('data-tf-filter') === TASKFLOW_FILTER.category;
    pills[i].setAttribute('aria-pressed', chosen ? 'true' : 'false');
  }
}

// The name of a playbook, by its id: the list of the runs is painted
// again when the language changes, and the name comes from the library.
function taskflowName(id) {
  const wanted = String(id == null ? '' : id);
  for (let i = 0; i < taskflows.length; i++) {
    if (String(taskflows[i].id) === wanted) return localized(taskflows[i], 'name');
  }
  return wanted;
}

// When a run was written, in the language and the calendar of the person.
function taskflowWhen(seconds) {
  const at = Number(seconds);
  if (!isFinite(at) || at <= 0) return '';
  try {
    return new Date(at * 1000).toLocaleString();
  } catch (e) {
    return String(at);
  }
}

// The state of a run, in the language of the person: the four states the
// executor of the app writes (queued, running, completed, failed). A
// state the app does not know about is shown as it is.
function taskflowStatusWord(status){
  const key = String(status || 'queued');
  let word = '';
  if (key === 'running') word = t('workflows.tf_status_running');
  else if (key === 'completed') word = t('workflows.tf_status_completed');
  else if (key === 'failed') word = t('workflows.tf_status_failed');
  else if (key === 'queued') word = t('workflows.tf_status_queued');
  if (!word || word.indexOf('workflows.tf_status_') === 0) return key;
  return word;
}

// A preview of a text: the first words of it, without cutting a word in
// half when it can be helped.
function taskflowPreview(text, limit){
  const clean = String(text == null ? '' : text).replace(/\s+/g, ' ').trim();
  if (clean.length <= limit) return clean;
  const cut = clean.slice(0, limit);
  const space = cut.lastIndexOf(' ');
  return (space > limit * 0.6 ? cut.slice(0, space) : cut) + '…';
}

// One run of the list: its state, the playbook it came from, the project,
// the moment it was written and what the executor said about it.
function taskflowRunHtml(run) {
  const r = run || {};
  const status = String(r.status || 'queued');
  let html = '<div class="tf-run-row">';
  html += '<span class="pill tf-status tf-status-' + esc(status) + '">' +
          esc(taskflowStatusWord(status)) + '</span>';
  html += '<span class="tf-run-name">' + esc(taskflowName(r.template_id)) + '</span>';
  if (r.project_key) {
    html += '<span class="hint tf-run-project">' + esc(String(r.project_key)) + '</span>';
  }
  const summary = String(r.output_summary || '').trim();
  if (summary) {
    html += '<span class="tf-run-summary" title="' + esc(summary) + '">' +
            esc(taskflowPreview(summary, 240)) + '</span>';
  }
  const error = String(r.error_message || '').trim();
  if (error) {
    html += '<span class="tf-run-error" title="' + esc(error) + '">' +
            esc(taskflowPreview(error, 240)) + '</span>';
  }
  html += '<span class="hint tf-run-when">' + esc(taskflowWhen(r.created_at)) + '</span>';
  html += '</div>';
  return html;
}

// The runs of the last while, painted again.
function renderTaskflowRuns() {
  const el = document.getElementById('tf-runs');
  if (!el) return;
  if (!taskflowRuns.length) {
    el.innerHTML = '<span class="hint">' + esc(t('workflows.tf_runs_empty')) + '</span>';
    return;
  }
  el.innerHTML = taskflowRuns.map(taskflowRunHtml).join('');
}

// Ask the local server for the library of the playbooks.
async function loadTaskflows() {
  try {
    const data = await api('/api/taskflows/templates');
    taskflows = (data && data.templates) || [];
    taskflowsFailed = false;
  } catch (e) {
    taskflows = [];
    taskflowsFailed = true;
    // The page says what happened: an empty list would look like "there
    // are no playbooks", which is a different thing.
    notifyError(t('workflows.error', {msg: e.message}));
  }
  renderTaskflows();
  // The webhooks run a playbook: the list of them is filled now that the
  // library is here.
  fillWebhookTaskflows();
  fillScheduleTaskflows();
}

// Ask the local server for the runs of the last while.
async function loadTaskflowRuns() {
  try {
    const data = await api('/api/taskflows/runs?limit=10');
    taskflowRuns = (data && data.runs) || [];
  } catch (e) {
    taskflowRuns = [];
  }
  renderTaskflowRuns();
}

// The 1-click of the queue (task #286): the person asks the local server
// to work on the runs that are waiting, right now, instead of waiting for
// the next tick of the scheduler. The server answers what the cycle did,
// and the list of the runs is painted again with the new states.
async function processTaskflowQueue(button) {
  if (button) button.disabled = true;
  const label = button ? button.textContent : '';
  if (button) button.textContent = t('workflows.tf_processing');
  try {
    const data = await api('/api/taskflows/tick', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({max_runs: 3})
    });
    const done = Number((data && data.executed) || 0);
    notify(t('workflows.tf_processed', {n: String(done)}));
    await loadTaskflowRuns();
  } catch (e) {
    notifyError(t('workflows.tf_process_failed', {msg: e.message}));
  } finally {
    if (button) {
      button.disabled = false;
      button.textContent = label;
    }
  }
}

// The button of the queue: one click and the executor works on the runs
// that are waiting. The listener is attached to the button of the page,
// not to the rows of the list (those are painted again and again).
const tfProcessQueueBtn = document.getElementById('tf-process-queue');
if (tfProcessQueueBtn) {
  tfProcessQueueBtn.addEventListener('click', () => processTaskflowQueue(tfProcessQueueBtn));
}

// The deep link of the ⌘K palette (task #278): the page is opened with
// ?taskflow=<id> or ?skill=<id>, and the page brings the person to the
// thing they chose instead of leaving them at the top of a long list.
//
// The parameters are read once, when the page is painted: the palette
// sends the person here and the person expects the thing to be there.
function deepLinkTarget() {
  try {
    const params = new URLSearchParams(window.location.search || '');
    return {
      taskflow: String(params.get('taskflow') || '').trim(),
      skill: String(params.get('skill') || '').trim()
    };
  } catch (e) {
    return {taskflow: '', skill: ''};
  }
}

// The playbook the person chose: every family is shown (the one they
// chose may not be the one that was on the screen) and the card of the
// playbook is brought to the eye.
function focusTaskflow(id) {
  if (!id) return;
  TASKFLOW_FILTER.category = 'all';
  renderTaskflows();
  const card = document.getElementById('tf-' + id);
  if (card && card.scrollIntoView) card.scrollIntoView({block: 'center'});
}

// The skill the person chose: the search of the workshop is filled with
// its name, so the list of the workshop shows that one and only that one.
function focusSkill(id) {
  if (!id) return;
  const skill = workshopSkill(id);
  const name = skill ? String(skill.name || '') : '';
  WORKSHOP.query = name || id;
  const box = document.getElementById('wf-skill-search');
  if (box) box.value = WORKSHOP.query;
  renderWorkshop();
  const panel = document.getElementById('wf-workshop');
  if (panel && panel.scrollIntoView) panel.scrollIntoView({block: 'start'});
}

// The click: the run of a playbook. The server writes it, the page says
// so in a toast and the list of the runs is painted again.
async function runTaskflow(id, button) {
  const wanted = String(id == null ? '' : id);
  const template = taskflows.filter(tf => String(tf.id) === wanted)[0];
  if (!template) return;
  if (button) button.disabled = true;
  const label = button ? button.textContent : '';
  if (button) button.textContent = t('workflows.tf_running');
  try {
    await api('/api/taskflows/run', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({template_id: wanted})
    });
    notify(t('workflows.tf_ran', {name: localized(template, 'name')}));
    await loadTaskflowRuns();
  } catch (e) {
    notifyError(t('workflows.tf_failed', {msg: e.message}));
  } finally {
    if (button) {
      button.disabled = false;
      button.textContent = label;
    }
  }
}

// ---- The inbound webhooks (task #283) ----
// The doors an external service knocks on: a webhook is a TaskFlow with a
// signature. The service signs the body of the delivery with the secret
// and sends the signature in the header X-Webhook-Signature-V2; the app
// runs the playbook when the signature is right.
//
// The list comes from the local server (no model, no cost, no waiting)
// and the secret is shown once, when the webhook is created: it is never
// read back from the server, so the page cannot leak it.
let webhooks = [];
let webhooksFailed = false;

// One webhook as a line: its name, the playbook it runs, the address to
// call, how many deliveries it had and the button that forgets it. Every
// value is escaped: they all end up in innerHTML.
function webhookRowHtml(hook) {
  const h = hook || {};
  let html = '<div class="wf-webhook" data-slug="' + esc(h.slug) + '">';
  html += '<div class="wf-webhook-main">';
  html += '<span class="wf-webhook-name">' + esc(String(h.name || h.slug || '')) + '</span>';
  html += '<span class="pill wf-webhook-taskflow">' + esc(taskflowName(h.taskflow_id)) + '</span>';
  html += '<code class="wf-webhook-url">' + esc(String(h.url || '')) + '</code>';
  html += '<span class="hint wf-webhook-hits">' +
          esc(t('workflows.wh_hits', {n: String(h.hit_count || 0)})) + '</span>';
  html += '</div>';
  html += '<div class="wf-webhook-actions">';
  html += '<button type="button" class="ghost wf-webhook-delete" data-wh-delete="' +
          esc(h.slug) + '">' + esc(t('workflows.wh_delete')) + '</button>';
  html += '</div></div>';
  return html;
}

// The list of the webhooks, painted again.
function renderWebhooks() {
  const el = document.getElementById('wf-webhook-list');
  if (!el) return;
  if (webhooksFailed) {
    el.innerHTML = '<span class="hint">' + esc(t('workflows.wh_failed_load')) + '</span>';
  } else if (webhooks.length) {
    el.innerHTML = webhooks.map(webhookRowHtml).join('');
  } else {
    el.innerHTML = '';
  }
  const empty = document.getElementById('wf-webhook-empty');
  if (empty) empty.hidden = !(webhooks.length === 0 && !webhooksFailed);
}

// The playbooks a webhook can run: the ones of the library that is already
// on the page. The choice of the person is kept when the list is painted
// again (the language changes, or the library is read again).
function fillWebhookTaskflows() {
  const select = document.getElementById('wf-webhook-taskflow');
  if (!select) return;
  const chosen = select.value;
  let html = '';
  for (let i = 0; i < taskflows.length; i++) {
    const tf = taskflows[i];
    html += '<option value="' + esc(tf.id) + '">' + esc(localized(tf, 'name')) + '</option>';
  }
  select.innerHTML = html;
  if (chosen) select.value = chosen;
}

// Ask the local server for the webhooks of this machine.
async function loadWebhooks() {
  try {
    const data = await api('/api/webhooks/inbound');
    webhooks = (data && data.webhooks) || [];
    webhooksFailed = false;
  } catch (e) {
    webhooks = [];
    webhooksFailed = true;
    notifyError(t('workflows.wh_failed_load'));
  }
  renderWebhooks();
}

// The one-time secret: it is shown here, when the webhook is created, and
// the server never shows it again.
function showWebhookSecret(data) {
  const box = document.getElementById('wf-webhook-secret');
  const secret = document.getElementById('wf-webhook-secret-value');
  const url = document.getElementById('wf-webhook-url-value');
  const d = data || {};
  if (secret) secret.textContent = String(d.secret || '');
  if (url) url.textContent = String(d.url || '');
  if (box) box.hidden = false;
}

// The new webhook: a name and the playbook it runs.
async function createWebhook(event) {
  if (event) event.preventDefault();
  const nameBox = document.getElementById('wf-webhook-name');
  const flowBox = document.getElementById('wf-webhook-taskflow');
  const error = document.getElementById('wf-webhook-error');
  const button = document.getElementById('wf-webhook-create');
  const name = nameBox ? String(nameBox.value || '').trim() : '';
  const taskflowId = flowBox ? String(flowBox.value || '') : '';
  if (error) {
    error.hidden = true;
    error.textContent = '';
  }
  if (!name) {
    if (error) {
      error.textContent = t('workflows.wh_name_required');
      error.hidden = false;
    }
    return;
  }
  if (!taskflowId) {
    if (error) {
      error.textContent = t('workflows.wh_taskflow_required');
      error.hidden = false;
    }
    return;
  }
  if (button) button.disabled = true;
  try {
    const data = await api('/api/webhooks/inbound', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({name: name, taskflow_id: taskflowId})
    });
    showWebhookSecret(data);
    notify(t('workflows.wh_created', {name: name}));
    if (nameBox) nameBox.value = '';
    await loadWebhooks();
  } catch (e) {
    if (error) {
      error.textContent = t('workflows.wh_failed_create', {msg: e.message});
      error.hidden = false;
    }
  } finally {
    if (button) button.disabled = false;
  }
}

// Copy a value of the panel (the secret or the address) to the clipboard.
async function copyWebhookValue(id, wordKey) {
  const el = document.getElementById(id);
  if (!el) return;
  const text = String(el.textContent || '');
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
    notify(t(wordKey));
  } catch (e) {
    notifyError(t('workflows.wh_copy_failed'));
  }
}

// Forget a webhook: the server forgets it and its secret, and the page
// says so in a toast.
async function deleteWebhook(slug, button) {
  const wanted = String(slug == null ? '' : slug);
  if (!wanted) return;
  if (button) button.disabled = true;
  try {
    await api('/api/webhooks/inbound/' + encodeURIComponent(wanted), {method: 'DELETE'});
    notify(t('workflows.wh_deleted', {name: wanted}));
    await loadWebhooks();
  } catch (e) {
    notifyError(t('workflows.wh_failed_delete', {msg: e.message}));
    if (button) button.disabled = false;
  }
}

// ---- The briefing of the day ----
// Three numbers and one request to the local server: the leads that wait
// for a follow-up, the approvals that wait for a person (the lessons that
// were proposed and are not active yet), and the sessions that are up. No
// model is asked anything, so it is instant and free.
//
// The answer is read defensively: a number that is not there is a zero,
// never a broken page. A server that cannot answer leaves the numbers of
// before on the screen, with a line that says what happened.
function briefingNumber(value) {
  const n = Number(value);
  if (!isFinite(n) || n < 0) return '0';
  return String(Math.floor(n));
}

// Write one number of the briefing. An element that is not there is not an
// error: the page may be a version that does not have it.
function setBriefing(id, value) {
  const el = document.getElementById(id);
  if (!el) return;
  el.textContent = briefingNumber(value);
}

// The sessions that are up: the ones that work, the ones that are free and
// the ones that wait for a person. The three of them are alive.
function activeSessions(sessions) {
  const running = Number(sessions.running) || 0;
  const idle = Number(sessions.idle) || 0;
  const waiting = Number(sessions.waiting_human) || 0;
  return running + idle + waiting;
}

// Ask the local server for the numbers of the day.
async function loadBriefing() {
  const button = document.getElementById('wf-briefing-refresh');
  const note = document.getElementById('wf-briefing-note');
  if (button) button.disabled = true;
  try {
    const data = await api('/api/briefing/daily');
    const leads = (data && data.leads) || {};
    const learning = (data && data.learning) || {};
    const sessions = (data && data.sessions) || {};
    setBriefing('briefing-followup', leads.needs_followup_3d);
    setBriefing('briefing-approvals', learning.pending_review);
    setBriefing('briefing-sessions', activeSessions(sessions));
    if (note) {
      note.textContent = '';
      note.hidden = true;
    }
  } catch (e) {
    // The page says what happened instead of going blank.
    if (note) {
      note.textContent = t('workflows.briefing_error', {msg: e.message});
      note.hidden = false;
    }
  } finally {
    if (button) button.disabled = false;
  }
}

// The pills of the page: they narrow the catalog that is already loaded.
// No request, no scroll between dozens of workflows to find the one to run.
// The pill of the favorites is a switch: it shows only the pinned ones,
// and it works with the family and the search (all of them have to
// match, the same way the search works with the family).
document.getElementById('wf-filters').addEventListener('click', (ev) => {
  const bar = document.getElementById('wf-filters');
  const btn = ev.target && ev.target.closest ? ev.target.closest('.filter') : null;
  if (!btn || !bar.contains(btn)) return;
  const filter = btn.getAttribute('data-filter');
  if (filter === 'favorites') {
    FILTER.favoritesOnly = !FILTER.favoritesOnly;
  } else {
    FILTER.category = filter;
  }
  renderList();
});
// The quick search, next to the pills: it narrows the same catalog as the
// person types, and it combines with the chosen family — both have to
// match. Nothing is asked to the server.
document.getElementById('wf-search').addEventListener('input', (ev) => {
  FILTER.query = ev.target.value;
  renderList();
});
// Escape empties the field, for the people who type instead of clicking
// the little cross the browser draws on it. When the drawer is open, the
// key belongs to the drawer: it closes it (and the search keeps what was
// typed).
document.getElementById('wf-search').addEventListener('keydown', (ev) => {
  if (ev.key !== 'Escape') return;
  const drawer = document.getElementById('wf-drawer');
  if (drawer && !drawer.hidden) return;
  ev.target.value = '';
  FILTER.query = '';
  renderList();
});
// The way back: one click and the page shows every workflow again.
document.getElementById('wf-reset').addEventListener('click', () => {
  FILTER.category = 'all';
  FILTER.query = '';
  FILTER.favoritesOnly = false;
  const field = document.getElementById('wf-search');
  if (field) field.value = '';
  renderList();
});
// The button of the briefing: ask the local server for the numbers again.
document.getElementById('wf-briefing-refresh').addEventListener('click', () => {
  loadBriefing();
});
// The run of a workflow: the drawer of that workflow opens.
document.getElementById('wf-list').addEventListener('click', (ev) => {
  const btn = ev.target && ev.target.closest ? ev.target.closest('button[data-id]') : null;
  if (!btn) return;
  const id = btn.getAttribute('data-id');
  const workflow = workflows.filter(w => w.id === id)[0];
  if (workflow) openDrawer(workflow, btn);
});
// The star of a card: it pins the workflow, or lets it go. The list is
// painted again (the pinned ones move to the top) and the keyboard stays
// on the star that was pressed.
document.getElementById('wf-list').addEventListener('click', (ev) => {
  const btn = ev.target && ev.target.closest ? ev.target.closest('button[data-fav]') : null;
  if (!btn) return;
  const id = btn.getAttribute('data-fav');
  toggleFavorite(id);
  const again = favoriteButton(id);
  if (again) again.focus();
  else {
    // The card is gone (the pill of the favorites was showing only the
    // pinned ones): the focus goes to the pill, so the keyboard is never
    // left nowhere.
    const pill = document.getElementById('wf-fav-pill');
    if (pill) pill.focus();
  }
});
// The drawer: the button that writes the prompt, the one that copies it,
// and the two ways out of it.
document.getElementById('wf-render').addEventListener('click', (ev) => {
  renderPrompt(ev.currentTarget);
});
document.getElementById('wf-copy').addEventListener('click', () => {
  copyPrompt();
});
// The two live tools of the drawer: the check of a website and the preview
// of the inbox. Both ask the local server, and both come back with the
// button usable again.
document.getElementById('wf-live-check').addEventListener('click', (ev) => {
  runLiveCheck(ev.currentTarget);
});
document.getElementById('wf-live-inbox').addEventListener('click', (ev) => {
  previewInbox(ev.currentTarget);
});
// The button of a message of the inbox: it saves the message as a lead
// of the Mini-CRM. The panel is painted again by the script, so the click
// is watched on the box that holds the messages.
document.getElementById('wf-live-result').addEventListener('click', (ev) => {
  const btn = ev.target && ev.target.closest ? ev.target.closest('button[data-lead-index]') : null;
  if (!btn) return;
  saveLeadFromInbox(btn, Number(btn.getAttribute('data-lead-index')));
});
// The TaskFlows: the pills of the families and the button of the cards.
// The pills narrow the playbooks that are already on the page (no
// request), and the button writes the run of the playbook.
document.getElementById('tf-filters').addEventListener('click', (ev) => {
  const bar = document.getElementById('tf-filters');
  const btn = ev.target && ev.target.closest ? ev.target.closest('.filter') : null;
  if (!btn || !bar.contains(btn)) return;
  TASKFLOW_FILTER.category = btn.getAttribute('data-tf-filter');
  renderTaskflows();
});
document.getElementById('tf-list').addEventListener('click', (ev) => {
  const btn = ev.target && ev.target.closest ? ev.target.closest('button[data-tf-run]') : null;
  if (!btn) return;
  runTaskflow(btn.getAttribute('data-tf-run'), btn);
});
// The inbound webhooks: the form that writes one, the list that forgets
// one, and the two buttons that copy the secret and the address.
document.getElementById('wf-webhook-form').addEventListener('submit', (ev) => {
  createWebhook(ev);
});
document.getElementById('wf-webhook-list').addEventListener('click', (ev) => {
  const btn = ev.target && ev.target.closest ? ev.target.closest('button[data-wh-delete]') : null;
  if (!btn) return;
  deleteWebhook(btn.getAttribute('data-wh-delete'), btn);
});
document.getElementById('wf-webhook-copy-secret').addEventListener('click', () => {
  copyWebhookValue('wf-webhook-secret-value', 'workflows.wh_secret_copied');
});
document.getElementById('wf-webhook-copy-url').addEventListener('click', () => {
  copyWebhookValue('wf-webhook-url-value', 'workflows.wh_url_copied');
});
// The Skill Workshop: the panel that writes a skill, the search that
// narrows the list, and the three actions of every skill of it.
document.getElementById('wf-skill-new').addEventListener('click', () => {
  openSkillModal('create', null);
});
// The Skill Doctor: the button opens the panel and asks the local server
// for the diagnosis of the skills.
document.getElementById('wf-skill-doctor').addEventListener('click', () => {
  toggleDoctorPanel();
});
document.getElementById('wf-skill-search').addEventListener('input', (ev) => {
  WORKSHOP.query = ev.target.value;
  renderWorkshop();
});
document.getElementById('wf-skill-list').addEventListener('click', (ev) => {
  const target = ev.target && ev.target.closest ? ev.target.closest('button') : null;
  if (!target) return;
  if (target.hasAttribute('data-skill-toggle')) {
    toggleWorkshopSkill(target.getAttribute('data-skill-toggle'), target);
    return;
  }
  if (target.hasAttribute('data-skill-export')) {
    exportWorkshopSkill(target.getAttribute('data-skill-export'), target);
    return;
  }
  if (target.hasAttribute('data-skill-edit')) {
    const skill = workshopSkill(target.getAttribute('data-skill-edit'));
    if (skill) openSkillModal('edit', skill);
    return;
  }
  if (target.hasAttribute('data-skill-delete')) {
    const skill = workshopSkill(target.getAttribute('data-skill-delete'));
    if (skill) openSkillModal('delete', skill);
  }
});
// The portable skill (task #293): the import of a SKILL.md — a file of
// the machine or a text that was pasted — and the export of every skill.
document.getElementById('wf-skill-import').addEventListener('click', () => {
  toggleImportPanel();
});
document.getElementById('wf-skill-import-close').addEventListener('click', () => {
  closeImportPanel();
});
document.getElementById('wf-skill-import-go').addEventListener('click', (ev) => {
  importSkill(ev.currentTarget);
});
document.getElementById('wf-skill-import-file').addEventListener('change', (ev) => {
  readSkillFile(ev);
});
document.getElementById('wf-skill-save').addEventListener('click', (ev) => {
  saveSkill(ev.currentTarget);
});
document.getElementById('wf-skill-delete').addEventListener('click', (ev) => {
  deleteSkill(ev.currentTarget);
});
document.getElementById('wf-skill-cancel').addEventListener('click', () => {
  closeSkillModal();
});
document.getElementById('wf-skill-close').addEventListener('click', () => {
  closeSkillModal();
});
document.getElementById('wf-skill-backdrop').addEventListener('click', () => {
  closeSkillModal();
});
// The form of a skill: Enter saves it, like every other form.
document.getElementById('wf-skill-form').addEventListener('submit', (ev) => {
  ev.preventDefault();
  saveSkill(document.getElementById('wf-skill-save'));
});
document.getElementById('wf-close').addEventListener('click', () => {
  closeDrawer();
});
document.getElementById('wf-backdrop').addEventListener('click', () => {
  closeDrawer();
});
// Escape closes the drawer, like every other panel of the app.
document.addEventListener('keydown', (ev) => {
  if (ev.key !== 'Escape') return;
  const modal = document.getElementById('wf-skill-modal');
  if (modal && !modal.hidden) {
    ev.preventDefault();
    closeSkillModal();
    return;
  }
  // The panel of the import is not a sheet (the page keeps working
  // behind it), but Escape closes it all the same.
  const importPanel = document.getElementById('wf-skill-import-panel');
  if (importPanel && !importPanel.hidden) {
    ev.preventDefault();
    closeImportPanel();
    return;
  }
  const drawer = document.getElementById('wf-drawer');
  if (!drawer || drawer.hidden) return;
  ev.preventDefault();
  closeDrawer();
});
// Tab walks inside the drawer and never leaves it while it is open: the
// keyboard stays on the fields of the workflow.
document.addEventListener('keydown', (ev) => {
  if (ev.key !== 'Tab') return;
  const drawer = document.getElementById('wf-drawer');
  if (!drawer || drawer.hidden) return;
  const items = drawerFocusables();
  if (!items.length) return;
  const active = document.activeElement;
  const first = items[0];
  const last = items[items.length - 1];
  if (ev.shiftKey) {
    if (active === first || !drawer.contains(active)) {
      ev.preventDefault();
      last.focus();
    }
    return;
  }
  if (active === last || !drawer.contains(active)) {
    ev.preventDefault();
    first.focus();
  }
});

whenWords(() => {
  // When the person switches the language, the words around the page
  // change too.
  if (window._i18n && window._i18n.onLocaleChange) window._i18n.onLocaleChange(() => {
    renderList();
    relabelDrawer();
    renderWorkshop();
    renderDoctor();
    renderTaskflows();
    renderTaskflowRuns();
    renderTaskflowSchedules();
    fillScheduleTaskflows();
    renderWebhooks();
    fillWebhookTaskflows();
  });
  load();
  // The briefing of the day: the numbers of the local server, at once.
  loadBriefing();
  // The Skill Workshop: the skills of the local server, at once.
  loadWorkshop().then(() => focusSkill(deepLinkTarget().skill));
  // The TaskFlows: the library of the playbooks and the runs of the last
  // while, at once.
  loadTaskflows().then(() => focusTaskflow(deepLinkTarget().taskflow));
  loadTaskflowRuns();
  loadTaskflowSchedules();
  // The inbound webhooks: the doors of this machine, at once.
  loadWebhooks();
});

// ---- Scheduled TaskFlows (task #285) ----
let taskflowSchedules = [];

function fillScheduleTaskflows() {
  const sel = document.getElementById('tf-sched-template');
  if (!sel) return;
  const current = sel.value;
  sel.innerHTML = taskflows.map(tf =>
    '<option value="' + esc(tf.id) + '">' + esc(localized(tf, 'name')) + '</option>'
  ).join('');
  if (current) sel.value = current;
}

// The word of a cadence: the four cadences a schedule can have, and each
// one of them has its own word in the dictionary. The words are written
// one by one (and not built with a +), so the page, the dictionary and the
// tests all see the same four keys.
function cadenceWord(cadence) {
  const key = String(cadence || 'daily');
  if (key === 'hourly') return t('workflows.tf_cad_hourly');
  if (key === 'weekdays') return t('workflows.tf_cad_weekdays');
  if (key === 'weekly') return t('workflows.tf_cad_weekly');
  return t('workflows.tf_cad_daily');
}

function renderTaskflowSchedules() {
  const el = document.getElementById('tf-sched-list');
  if (!el) return;
  if (!taskflowSchedules.length) {
    el.innerHTML = '<span class="hint">' + esc(t('workflows.tf_sched_empty')) + '</span>';
    return;
  }
  el.innerHTML = taskflowSchedules.map(s => {
    const stateLabel = s.enabled ? t('workflows.tf_sched_enabled') : t('workflows.tf_sched_paused');
    const toggleLabel = s.enabled ? t('workflows.tf_sched_toggle_pause') : t('workflows.tf_sched_toggle_resume');
    const cadLabel = cadenceWord(s.cadence);
    const hh = String(s.hour_utc != null ? s.hour_utc : 8).padStart(2, '0') + ':00 UTC';
    return '<div class="tf-sched-row" data-sched-id="' + esc(s.id) + '">'
      + '<div class="tf-sched-meta">'
      + '<span class="pill">' + esc(stateLabel) + '</span>'
      + '<strong>' + esc(taskflowName(s.template_id)) + '</strong>'
      + '<span class="hint">' + esc(cadLabel + ' · ' + hh) + '</span>'
      + '</div>'
      + '<div class="tf-sched-btns">'
      + '<button type="button" class="ghost" data-sched-toggle="' + esc(s.id) + '" data-sched-next="' + (s.enabled ? '0' : '1') + '">' + esc(toggleLabel) + '</button>'
      + '<button type="button" class="ghost" data-sched-delete="' + esc(s.id) + '">' + esc(t('workflows.tf_sched_delete')) + '</button>'
      + '</div></div>';
  }).join('');
}

async function loadTaskflowSchedules() {
  try {
    const data = await api('/api/taskflows/schedules');
    taskflowSchedules = (data && data.schedules) || [];
  } catch (e) {
    taskflowSchedules = [];
  }
  renderTaskflowSchedules();
}

const schedForm = document.getElementById('tf-sched-form');
if (schedForm) {
  schedForm.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const tpl = document.getElementById('tf-sched-template');
    const cad = document.getElementById('tf-sched-cadence');
    const hr = document.getElementById('tf-sched-hour');
    if (!tpl || !tpl.value) return;
    try {
      await api('/api/taskflows/schedules', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
          template_id: tpl.value,
          cadence: cad ? cad.value : 'daily',
          hour_utc: hr ? parseInt(hr.value, 10) : 8
        })
      });
      notify(t('workflows.tf_sched_created'));
      await loadTaskflowSchedules();
    } catch (e) {
      notifyError(t('workflows.error', {msg: e.message}));
    }
  });
}

const schedList = document.getElementById('tf-sched-list');
if (schedList) {
  schedList.addEventListener('click', async (ev) => {
    const toggleBtn = ev.target && ev.target.closest ? ev.target.closest('[data-sched-toggle]') : null;
    if (toggleBtn) {
      const id = toggleBtn.getAttribute('data-sched-toggle');
      const next = toggleBtn.getAttribute('data-sched-next') === '1';
      try {
        await api('/api/taskflows/schedules/' + encodeURIComponent(id), {
          method: 'PATCH',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({enabled: next})
        });
        notify(t('workflows.tf_sched_updated'));
        await loadTaskflowSchedules();
      } catch (e) {
        notifyError(t('workflows.error', {msg: e.message}));
      }
      return;
    }
    const delBtn = ev.target && ev.target.closest ? ev.target.closest('[data-sched-delete]') : null;
    if (delBtn) {
      const id = delBtn.getAttribute('data-sched-delete');
      try {
        await api('/api/taskflows/schedules/' + encodeURIComponent(id), {method: 'DELETE'});
        notify(t('workflows.tf_sched_deleted'));
        await loadTaskflowSchedules();
      } catch (e) {
        notifyError(t('workflows.error', {msg: e.message}));
      }
    }
  });
}
