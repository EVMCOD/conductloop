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
const FILTER = { category: 'all', query: '' };
// The workflow of the drawer, and the prompt it wrote the last time.
let current = null;
let prompt = '';

// The fields that are long enough to deserve a box instead of a line: the
// ones a person pastes into (a transcript, an invoice, a crawl).
const LONG_FIELDS = ['context', 'inbox', 'thread', 'clients', 'scope', 'agenda', 'signals',
                      'idea', 'competitors', 'mentions', 'source', 'invoices', 'subscriptions',
                      'contract', 'notes', 'checks', 'metrics', 'previous', 'pages'];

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
// The text is compared in lower case, so "Proposal" finds "proposal".
function workflowMatches(w, q) {
  const hay = [w.id, w.category, w.title, w.title_en, w.title_es,
               w.description, w.description_en, w.description_es]
    .join(' ').toLowerCase();
  return hay.indexOf(q) >= 0;
}

// The workflows the page shows: the ones of the chosen family that also
// match what was typed. The order is the one the server sent.
function visibleWorkflows() {
  let list = workflows.slice();
  if (FILTER.category !== 'all') {
    list = list.filter(w => String(w.category || '') === FILTER.category);
  }
  const q = (FILTER.query || '').trim().toLowerCase();
  if (q) list = list.filter(w => workflowMatches(w, q));
  return list;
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
// colour: it is also what a screen reader reads out.
function renderFilters() {
  const pills = document.querySelectorAll('#wf-filters .filter');
  for (let i = 0; i < pills.length; i++) {
    const chosen = pills[i].getAttribute('data-filter') === FILTER.category;
    pills[i].setAttribute('aria-pressed', chosen ? 'true' : 'false');
  }
}

// A workflow of the catalog: its family, its name, what it does, and the
// one button that runs it.
function cardHtml(w) {
  const inputs = w.inputs || [];
  return '<article class="wf-card">' +
    '<div class="wf-card-top"><span class="pill wf-cat">' + esc(categoryWord(w.category)) + '</span>' +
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
    return;
  }
  renderCounts();
  renderFilters();
  const list = visibleWorkflows();
  el.innerHTML = list.length ? list.map(cardHtml).join('')
    : '<span class="hint">' + esc(t('workflows.no_workflows')) + '</span>';
  // Two different "there is nothing here": no workflow at all, or one that
  // the filter left out. The second one offers the way back.
  if (empty) empty.hidden = !(workflows.length && !list.length);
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
function openDrawer(workflow) {
  current = workflow;
  prompt = '';
  document.getElementById('wf-drawer-title').textContent = localized(workflow, 'title');
  document.getElementById('wf-drawer-cat').textContent = categoryWord(workflow.category);
  document.getElementById('wf-drawer-desc').textContent = localized(workflow, 'description');
  buildForm(workflow);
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
  const first = document.querySelector('#wf-form .wf-control');
  if (first) first.focus();
}

function closeDrawer() {
  document.getElementById('wf-drawer').hidden = true;
  current = null;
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

// ---- The list of the server ----
async function load() {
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
document.getElementById('wf-filters').addEventListener('click', (ev) => {
  const bar = document.getElementById('wf-filters');
  const btn = ev.target && ev.target.closest ? ev.target.closest('.filter') : null;
  if (!btn || !bar.contains(btn)) return;
  FILTER.category = btn.getAttribute('data-filter');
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
// the little cross the browser draws on it.
document.getElementById('wf-search').addEventListener('keydown', (ev) => {
  if (ev.key !== 'Escape') return;
  ev.target.value = '';
  FILTER.query = '';
  renderList();
});
// The way back: one click and the page shows every workflow again.
document.getElementById('wf-reset').addEventListener('click', () => {
  FILTER.category = 'all';
  FILTER.query = '';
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
  if (workflow) openDrawer(workflow);
});
// The drawer: the button that writes the prompt, the one that copies it,
// and the two ways out of it.
document.getElementById('wf-render').addEventListener('click', (ev) => {
  renderPrompt(ev.currentTarget);
});
document.getElementById('wf-copy').addEventListener('click', () => {
  copyPrompt();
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
  const drawer = document.getElementById('wf-drawer');
  if (drawer && !drawer.hidden) closeDrawer();
});

whenWords(() => {
  // When the person switches the language, the words around the page
  // change too.
  if (window._i18n && window._i18n.onLocaleChange) window._i18n.onLocaleChange(() => {
    renderList();
    relabelDrawer();
  });
  load();
  // The briefing of the day: the numbers of the local server, at once.
  loadBriefing();
});
