// The page of the leads: the prospect list of the local Mini-CRM.
//
// The page ships no inline code (the strict policy of the server:
// script-src 'self', style-src 'self'): everything it does lives here and
// every style lives in leads.css.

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
// Names, companies and notes are free text and end up in innerHTML: escape
// them or a name like "<img onerror=…>" runs in the app webview, which holds
// the browser_* capabilities (stored XSS -> browser control).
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
    throw new Error(t('leads.err_network'));
  }
  // The body of an error is not always JSON: the parse is inside a try, so
  // a page of HTML is an error and not a crash.
  var data = null;
  try{ data = await res.json(); }catch(e){ data = null; }
  if(!res.ok) throw new Error(t('leads.err_http', {status: res.status}));
  if(!data) throw new Error(t('leads.err_http', {status: res.status}));
  if(data.ok === false){
    var detail = String(data.error || data.message || '');
    throw new Error(detail ? t('leads.err_request', {msg: detail}) : t('leads.err_http', {status: res.status}));
  }
  return data;
}

// The same door, for the answers that come with a reason of their own:
// the daily limit of the day, a lead without a draft, a mail server that
// refused. Those answers carry a message the person has to read, so it is
// read (and not replaced by "HTTP 429").
async function apiWithReason(path, options){
  var res;
  try{
    res = await fetch(path, options || {});
  }catch(e){
    throw new Error(t('leads.err_network'));
  }
  var data = null;
  try{ data = await res.json(); }catch(e){ data = null; }
  if(!data) throw new Error(t('leads.err_http', {status: res.status}));
  if(data.ok === false || !res.ok){
    var reason = String(data.message || data.error || '');
    throw new Error(reason || t('leads.err_http', {status: res.status}));
  }
  return data;
}

// The leads of the pipeline, and whether the list could be loaded.
let leads = [];
let listFailed = false;

// ---- The quick filter of the page ----
// The leads are already loaded: the pills and the search only narrow what
// is on the page. Nothing is asked to the server.
//
// The pills, in the order they are shown (and the only filters the page
// knows: a pill with any other name does nothing):
//   all         — every lead.
//   new         — the ones just captured.
//   draft_ready — the ones whose outreach is written and waits.
//   approved    — the ones the owner said yes to.
//   sent        — the ones the outreach went out to.
//   replied     — the ones that answered.
//   dismissed   — the ones that were written off.
const FILTERS = ['all', 'new', 'draft_ready', 'approved', 'sent', 'replied', 'dismissed'];
// What the person chose: the pill and what was typed.
const FILTER = { pill: 'all', query: '' };

// What the search looks at: the things that tell one prospect from another —
// the name, the company, the email, the site, the fit and the notes. The
// text is compared in lower case, so "Northwind" finds "northwind".
function leadMatches(lead, q) {
  const hay = [lead.name, lead.company, lead.email, lead.website, lead.icp_fit, lead.notes]
    .join(' ').toLowerCase();
  return hay.indexOf(q) >= 0;
}

// The leads the page shows: the ones of the chosen pill that also match
// what was typed. The order is the one the server sent.
function visibleLeads() {
  let list = leads.slice();
  if (FILTER.pill !== 'all') list = list.filter(l => String(l.status || '') === FILTER.pill);
  const q = (FILTER.query || '').trim().toLowerCase();
  if (q) list = list.filter(l => leadMatches(l, q));
  return list;
}

// The counters describe every lead there is (not only the ones the pills
// and the search leave visible): they are the summary of the page, the
// list below is what was asked for.
function countLeads() {
  const c = { total: leads.length, new: 0, draft_ready: 0, approved: 0, sent: 0, replied: 0, dismissed: 0 };
  leads.forEach(l => {
    const s = String(l.status || '');
    if (Object.prototype.hasOwnProperty.call(c, s)) c[s] += 1;
  });
  return c;
}

function renderSummary() {
  const c = countLeads();
  document.getElementById('stat-total').textContent = String(c.total);
  document.getElementById('stat-new').textContent = String(c.new);
  document.getElementById('stat-draft_ready').textContent = String(c.draft_ready);
  document.getElementById('stat-approved').textContent = String(c.approved);
  document.getElementById('stat-sent').textContent = String(c.sent);
  document.getElementById('stat-replied').textContent = String(c.replied);
}

// The chosen pill says so (aria-pressed), so the filter is not only a
// colour: it is also what a screen reader reads out.
function renderFilters() {
  const pills = document.querySelectorAll('#lead-filters .filter');
  for (let i = 0; i < pills.length; i++) {
    const chosen = pills[i].getAttribute('data-filter') === FILTER.pill;
    pills[i].setAttribute('aria-pressed', chosen ? 'true' : 'false');
  }
}

// The word of a state of the workflow, in the language of the person.
function statusWord(status) {
  const key = 'leads.status_' + String(status || 'new');
  const word = t(key);
  return word === key ? String(status || 'new') : word;
}

// Can this lead be sent? Only the ones whose outreach is written and waits
// for the owner (draft_ready) or that the owner approved (approved): a
// message nobody approved does not go out, whatever the button says.
function canSend(lead) {
  const s = String(lead.status || '');
  return s === 'draft_ready' || s === 'approved';
}

function renderList(){
  const el = document.getElementById('list');
  const empty = document.getElementById('no-match');
  if (listFailed) {
    el.innerHTML = '<span class="hint">'+esc(t('leads.could_not_load'))+'</span>';
    if (empty) empty.hidden = true;
    return;
  }
  renderSummary();
  renderFilters();
  const list = visibleLeads();
  el.innerHTML = list.length ? list.map(l=>{
    const who = '<div class="lead-who"><div><strong>'+esc(l.name)+'</strong>'+
      (l.company ? ' <span class="hint">'+esc(l.company)+'</span>' : '')+'</div>'+
      '<div class="lead-meta">'+esc(l.email || '—')+
      (l.website ? ' · '+esc(l.website) : '')+'</div></div>';
    const fit = l.icp_fit ? '<div class="lead-fit">'+esc(l.icp_fit)+'</div>' : '';
    const draft = l.draft_subject ? '<div class="lead-draft">'+esc(l.draft_subject)+'</div>' : '';
    const tag = '<span class="pill state">'+esc(statusWord(l.status))+'</span>';
    // The actions of a lead, one click each: send the draft (only when the
    // draft is written and the owner approved it), approve it, write it
    // off, or remove it.
    const send = canSend(l)
      ? '<button type="button" class="send" data-action="send" data-id="'+esc(String(l.id))+'">'+esc(t('leads.send'))+'</button>'
      : '';
    const actions = '<div class="lead-actions">'+send+
      '<button type="button" class="ok" data-action="approve" data-id="'+esc(String(l.id))+'">'+esc(t('leads.approve'))+'</button>'+
      '<button type="button" class="ghost" data-action="dismiss" data-id="'+esc(String(l.id))+'">'+esc(t('leads.dismiss'))+'</button>'+
      '<button type="button" class="danger" data-action="delete" data-id="'+esc(String(l.id))+'">'+esc(t('leads.delete'))+'</button>'+
      '</div>';
    return '<div class="lead">'+who+'<div class="lead-side">'+tag+fit+draft+actions+'</div></div>';
  }).join('')
    : '<span class="hint">'+esc(t('leads.no_leads'))+'</span>';
  // Two different "there is nothing here": no lead at all, or one that the
  // filter left out. The second one offers the way back.
  if (empty) empty.hidden = !(leads.length && !list.length);
}

// ---- The list of the server ----
async function load(){
  try{
    const d = await api('/api/leads');
    leads = (d && d.leads) || [];
    listFailed = false;
  }catch(e){
    leads = [];
    listFailed = true;
    // The page says what happened: an empty list would look like "there
    // are no leads", which is a different thing.
    notifyError(t('leads.error', {msg: e.message}));
  }
  renderList();
}

// ---- The actions of a lead ----
// Send posts the draft of the lead, approve moves it to "approved", dismiss
// writes it off ("dismissed") and delete removes it. Every one of them is a
// write to the server: a row that is not there any more is a 404, and the
// page says so.
async function act(btn){
  const action = btn.getAttribute('data-action');
  const id = btn.getAttribute('data-id');
  if (!action || !id) return;
  btn.disabled = true;
  try{
    if (action === 'delete') {
      await api('/api/leads/'+encodeURIComponent(id), {method: 'DELETE'});
      notify(t('leads.deleted'));
    } else if (action === 'send') {
      // The answer says how many messages went out today, so the page can
      // show the count of the day without asking for it again.
      const data = await apiWithReason('/api/leads/'+encodeURIComponent(id)+'/send', {method: 'POST'});
      notify(t('leads.sent', {sent: String((data && data.sent_today) || 0)}));
    } else {
      const status = action === 'approve' ? 'approved' : 'dismissed';
      await api('/api/leads/'+encodeURIComponent(id), {
        method: 'PATCH',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({status: status})
      });
      notify(action === 'approve' ? t('leads.approved') : t('leads.dismissed'));
    }
    await load();
    await loadEmailConfig();
  }catch(e){
    notifyError(t('leads.error', {msg: e.message}));
  }finally{
    // The button never stays stuck, whatever happened.
    btn.disabled = false;
  }
}

// The pills of the page: they narrow the list that is already loaded. No
// request, no scroll between dozens of leads to find the one to approve.
document.getElementById('lead-filters').addEventListener('click', (ev) => {
  const bar = document.getElementById('lead-filters');
  const btn = ev.target && ev.target.closest ? ev.target.closest('.filter') : null;
  if(!btn || !bar.contains(btn)) return;
  const pill = btn.getAttribute('data-filter');
  if(FILTERS.indexOf(pill) < 0) return;   // a pill we do not know
  FILTER.pill = pill;
  renderList();
});
// The quick search, next to the pills: it narrows the same list as the
// person types (name, company, email, site, fit or notes), and it combines
// with the chosen pill — both have to match. Nothing is asked to the server.
document.getElementById('lead-search').addEventListener('input', (ev) => {
  FILTER.query = ev.target.value;
  renderList();
});
// Escape empties the field, for the people who type instead of clicking
// the little cross the browser draws on it.
document.getElementById('lead-search').addEventListener('keydown', (ev) => {
  if(ev.key !== 'Escape') return;
  ev.target.value = '';
  FILTER.query = '';
  renderList();
});
// The way back: one click and the page shows every lead again.
document.getElementById('reset-filters').addEventListener('click', () => {
  FILTER.pill = 'all';
  FILTER.query = '';
  const field = document.getElementById('lead-search');
  if(field) field.value = '';
  renderList();
});

// ---- The export of the list ----
// The file is the list the page is showing: the pill and the search are
// sent to the server with the request, so the file and the screen never
// disagree. The server writes every cell through its own guard, so a lead
// whose name is a formula travels as the text it is.
function exportUrl(){
  const params = new URLSearchParams();
  if(FILTER.pill && FILTER.pill !== 'all') params.set('status', FILTER.pill);
  const q = (FILTER.query || '').trim();
  if(q) params.set('q', q);
  const query = params.toString();
  return '/api/leads/export.csv' + (query ? '?' + query : '');
}

// A download, not a new tab: the desktop window cannot open tabs.
function downloadCsv(blob, filename){
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(function () { URL.revokeObjectURL(url); }, 2000);
}

async function exportCsv(){
  const btn = document.getElementById('export-csv');
  if(btn) btn.disabled = true;
  try{
    const res = await fetch(exportUrl());
    if(!res.ok) throw new Error(t('leads.err_http', {status: res.status}));
    downloadCsv(await res.blob(), 'leads.csv');
    notify(t('leads.exported'));
  }catch(e){
    notifyError(t('leads.error', {msg: e.message}));
  }finally{
    // The button never stays stuck, whatever happened.
    if(btn) btn.disabled = false;
  }
}

const exportBtn = document.getElementById('export-csv');
if(exportBtn) exportBtn.addEventListener('click', () => { exportCsv(); });
// The three actions of every row, one click each.
document.getElementById('list').addEventListener('click', (ev) => {
  const btn = ev.target && ev.target.closest ? ev.target.closest('button[data-action]') : null;
  if(!btn) return;
  act(btn);
});
// The form that captures a lead.
document.getElementById('create').addEventListener('click', async () => {
  const btn = document.getElementById('create');
  btn.disabled = true;
  const label = btn.textContent;
  btn.textContent = t('leads.creating');
  try{
    const body = {
      name: document.getElementById('name').value.trim(),
      company: document.getElementById('company').value.trim(),
      email: document.getElementById('email').value.trim(),
      website: document.getElementById('website').value.trim(),
      icp_fit: document.getElementById('icp_fit').value.trim(),
      notes: document.getElementById('notes').value.trim(),
      draft_subject: document.getElementById('draft_subject').value.trim(),
      draft_body: document.getElementById('draft_body').value.trim(),
      source: document.getElementById('source').value.trim() || 'manual'
    };
    if(!body.name){ notifyError(t('leads.name_required')); return; }
    await api('/api/leads', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
    document.getElementById('name').value = '';
    document.getElementById('company').value = '';
    document.getElementById('email').value = '';
    document.getElementById('website').value = '';
    document.getElementById('icp_fit').value = '';
    document.getElementById('notes').value = '';
    document.getElementById('draft_subject').value = '';
    document.getElementById('draft_body').value = '';
    await load();
    notify(t('leads.created'));
  }catch(e){
    notifyError(t('leads.error', {msg: e.message}));
  }finally{
    btn.disabled = false;
    btn.textContent = label;
  }
});
// ---- The email connection ----
// The settings of the account live on the server; the password lives in the
// system keychain and the page only learns whether there is one. The field
// of the password starts empty every time: what is saved is never shown.
let emailConfig = null;
// Has the form been filled with the saved settings? It is filled once: after
// that the form belongs to the person.
let emailFormFilled = false;

function emailField(id){
  const el = document.getElementById(id);
  return el ? el.value : '';
}

function emailNumber(id, fallback){
  const value = parseInt(emailField(id), 10);
  return isNaN(value) ? fallback : value;
}

// The status line of the section: is there an account, and how much of the
// day is used.
function renderEmailStatus(){
  const el = document.getElementById('email-status');
  if(!el) return;
  const cfg = emailConfig || {};
  if(cfg.smtp_host && cfg.has_password){
    el.textContent = t('leads.email_status_connected', {
      host: String(cfg.smtp_host),
      sent: String(cfg.sent_today || 0),
      limit: String(cfg.daily_limit || 0)
    });
  } else if(cfg.smtp_host){
    el.textContent = t('leads.email_status_no_password');
  } else {
    el.textContent = t('leads.email_status_none');
  }
}

// Put the saved settings in the form. The password is left alone: it is not
// in the answer, and it must not be either.
//
// Only the first time: the form belongs to the person afterwards, and a
// refresh of the counter must not wipe what they are typing.
function fillEmailForm(cfg){
  document.getElementById('email_smtp_host').value = String(cfg.smtp_host || '');
  document.getElementById('email_smtp_port').value = String(cfg.smtp_port || 587);
  document.getElementById('email_imap_host').value = String(cfg.imap_host || '');
  document.getElementById('email_imap_port').value = String(cfg.imap_port || 993);
  document.getElementById('email_username').value = String(cfg.username || '');
  document.getElementById('email_from_name').value = String(cfg.from_name || '');
  document.getElementById('email_daily_limit').value = String(cfg.daily_limit || 20);
}

// Read the settings of the account and show them.
async function loadEmailConfig(){
  try{
    const data = await api('/api/email/config');
    emailConfig = data || {};
    // The form is filled once: after that it belongs to the person.
    if(!emailFormFilled){
      fillEmailForm(emailConfig);
      emailFormFilled = true;
    }
    renderEmailStatus();
  }catch(e){
    // The section keeps working without the settings: the person can still
    // write them and save them.
    emailConfig = emailConfig || {};
    renderEmailStatus();
  }
}

// The settings of the form, as the server wants them.
function emailFormBody(){
  return {
    smtp_host: emailField('email_smtp_host').trim(),
    smtp_port: emailNumber('email_smtp_port', 587),
    imap_host: emailField('email_imap_host').trim(),
    imap_port: emailNumber('email_imap_port', 993),
    username: emailField('email_username').trim(),
    from_name: emailField('email_from_name').trim(),
    daily_limit: emailNumber('email_daily_limit', 20),
    password: emailField('email_password')
  };
}

// Save the settings of the form. Throws when the server refuses them, so
// the caller can say why.
async function saveEmailConfig(){
  const data = await apiWithReason('/api/email/config', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(emailFormBody())
  });
  emailConfig = data || {};
  // The password is saved: it must not stay in the form either.
  document.getElementById('email_password').value = '';
  renderEmailStatus();
  return emailConfig;
}

// The button of the section: save the settings.
document.getElementById('email_save').addEventListener('click', async () => {
  const btn = document.getElementById('email_save');
  btn.disabled = true;
  try{
    await saveEmailConfig();
    notify(t('leads.email_saved'));
  }catch(e){
    notifyError(t('leads.error', {msg: e.message}));
  }finally{
    btn.disabled = false;
  }
});
// The button of the section: try the connection. The form is saved first,
// so the test is about what the person just wrote.
document.getElementById('email_test').addEventListener('click', async () => {
  const btn = document.getElementById('email_test');
  btn.disabled = true;
  try{
    // A form that cannot be saved is a different thing than a connection
    // that fails, and it says so.
    await saveEmailConfig();
  }catch(e){
    notifyError(t('leads.error', {msg: e.message}));
    btn.disabled = false;
    return;
  }
  try{
    const data = await apiWithReason('/api/email/test', {method: 'POST'});
    notify(data.message || t('leads.email_test_ok'));
  }catch(e){
    notifyError(t('leads.email_test_failed', {msg: e.message}));
  }finally{
    btn.disabled = false;
  }
});

whenWords(() => {
  // When the person switches the language, the words around the page
  // change too.
  if (window._i18n && window._i18n.onLocaleChange) window._i18n.onLocaleChange(() => {
    renderList();
    renderEmailStatus();
  });
  load();
  loadEmailConfig();
});
