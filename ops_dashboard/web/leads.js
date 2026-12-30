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
//   all            — every lead.
//   new            — the ones just captured.
//   draft_ready    — the ones whose outreach is written and waits.
//   approved       — the ones the owner said yes to.
//   sent           — the ones the outreach went out to.
//   needs_followup — the sent ones nobody answered for a while (a
//                    question, not a state: see needsFollowup below).
//   replied        — the ones that answered.
//   dismissed      — the ones that were written off.
const FILTERS = ['all', 'new', 'draft_ready', 'approved', 'sent', 'needs_followup', 'replied', 'dismissed'];
// What the person chose: the pill and what was typed.
const FILTER = { pill: 'all', query: '' };

// How many days a sent lead waits before it needs a follow-up. The server
// says it (it filters the export of the list with the same number); the
// page falls back to three days when the answer does not carry it.
const FOLLOWUP_DAYS = 3;
let followupDays = FOLLOWUP_DAYS;

// Take the number the server sent. A number that is not one is ignored:
// the page keeps the three days it knows.
function setFollowupDays(days) {
  const value = Number(days);
  if (value > 0) followupDays = value;
}

// The moment of the last change of a lead, in milliseconds. The server
// writes the seconds of its clock (updated_at).
function updatedMs(lead) {
  const seconds = Number((lead && lead.updated_at) || 0);
  return seconds > 0 ? seconds * 1000 : 0;
}

// The days a lead has been waiting since the last change.
function waitingDays(lead) {
  const ms = updatedMs(lead);
  if (!ms) return 0;
  const days = Math.floor((Date.now() - ms) / 86400000);
  return days > 0 ? days : 0;
}

// Does this lead need a follow-up? A sent lead that has waited at least
// the number of days the server says (three days by default).
//
// The server says it too: the answer of the list carries the flag of
// every row, so the badge of a card follows it.
//
// The line is the same one the server draws ("three days or more"), and it
// has to be: this pill narrows the list of the screen, and the export of
// the file is filtered by the server with the same number. A lead that
// waited exactly three days is in both of them, or in neither.
function needsFollowup(lead) {
  if (lead && lead.needs_followup === true) return true;
  if (String((lead && lead.status) || '') !== 'sent') return false;
  const ms = updatedMs(lead);
  if (!ms) return false;
  return (Date.now() - ms) >= followupDays * 86400000;
}

// ---- The next stage of the workflow ----
// The steps of the workflow, in the order they come. The server sends the
// step that follows each lead (the row carries it), and the page keeps a
// copy of them for the rows that come without it.
const NEXT_STAGES = {new: 'draft_ready', draft_ready: 'approved', approved: 'sent', sent: 'replied'};

// The step that follows this lead, or nothing when it is at the end of the
// road: it was answered, or it was written off.
function nextStage(lead) {
  const said = lead && lead.next_status;
  if (said) return String(said);
  return NEXT_STAGES[String((lead && lead.status) || '')] || '';
}

// The button of the next stage: one click and the lead is one step
// further. Its word says where the lead goes (the approval of the
// draft, the sending, the answer of the prospect), and the action of
// the button is the state it goes to.
function stageButton(lead, stage) {
  const id = esc(String(lead.id));
  if (stage === 'draft_ready') {
    return '<button type="button" class="next" data-action="draft_ready" data-id="'+id+'">'+esc(t('leads.next_draft_ready'))+'</button>';
  }
  if (stage === 'approved') {
    return '<button type="button" class="next" data-action="approved" data-id="'+id+'">'+esc(t('leads.approve'))+'</button>';
  }
  if (stage === 'sent') {
    return '<button type="button" class="next" data-action="sent" data-id="'+id+'">'+esc(t('leads.next_sent'))+'</button>';
  }
  if (stage === 'replied') {
    return '<button type="button" class="next" data-action="replied" data-id="'+id+'">'+esc(t('leads.mark_replied'))+'</button>';
  }
  return '';
}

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
  if (FILTER.pill === 'needs_followup') {
    // The question of the quick filter: the sent ones nobody answered.
    list = list.filter(l => needsFollowup(l));
  } else if (FILTER.pill !== 'all') {
    list = list.filter(l => String(l.status || '') === FILTER.pill);
  }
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

// How many of the leads wait for an answer: the number of the chip of the
// summary and the number of the badges of the list are the same question.
function countFollowup() {
  let n = 0;
  leads.forEach(l => { if (needsFollowup(l)) n += 1; });
  return n;
}

function renderSummary() {
  const c = countLeads();
  document.getElementById('stat-total').textContent = String(c.total);
  document.getElementById('stat-new').textContent = String(c.new);
  document.getElementById('stat-draft_ready').textContent = String(c.draft_ready);
  document.getElementById('stat-approved').textContent = String(c.approved);
  document.getElementById('stat-sent').textContent = String(c.sent);
  document.getElementById('stat-replied').textContent = String(c.replied);
  const due = document.getElementById('stat-followup');
  if (due) due.textContent = String(countFollowup());
}

// The chosen pill says so (aria-pressed), so the filter is not only a
// colour: it is also what a screen reader reads out.
function renderFilters() {
  const pills = document.querySelectorAll('#lead-filters .filter');
  for (let i = 0; i < pills.length; i++) {
    const chosen = pills[i].getAttribute('data-filter') === FILTER.pill;
    pills[i].setAttribute('aria-pressed', chosen ? 'true' : 'false');
  }
  // The chip of the follow-up asks the same question as the pill of the
  // quick filter, so it says so too when it is the chosen one.
  const chip = document.getElementById('followup-chip');
  if (chip) chip.setAttribute('aria-pressed', FILTER.pill === 'needs_followup' ? 'true' : 'false');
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
    // The state of the lead and the badge of the follow-up: the two
    // things the eye reads first on the card.
    const due = needsFollowup(l)
      ? '<span class="pill followup">'+esc(t('leads.followup_due'))+'</span>'
      : '';
    const tag = '<div class="lead-tags"><span class="pill state">'+esc(statusWord(l.status))+'</span>'+due+'</div>';
    // The lead that waits for an answer: the page says how long it has
    // been waiting, so the row says why it is in the list.
    const waiting = needsFollowup(l)
      ? '<div class="lead-waiting">'+esc(t('leads.followup_wait', {days: String(waitingDays(l))}))+'</div>'
      : '';
    // The actions of a lead, one click each: the next stage of the
    // workflow, send the draft (only when it is written and the owner
    // approved it), edit the draft, write the lead off, or remove it.
    const send = canSend(l)
      ? '<button type="button" class="send" data-action="send" data-id="'+esc(String(l.id))+'">'+esc(t('leads.send'))+'</button>'
      : '';
    const next = stageButton(l, nextStage(l));
    const actions = '<div class="lead-actions">'+next+send+
      '<button type="button" class="ghost" data-action="outreach" data-id="'+esc(String(l.id))+'">'+esc(t('leads.outreach_draft'))+'</button>'+
      '<button type="button" class="ghost" data-action="edit" data-id="'+esc(String(l.id))+'">'+esc(t('leads.edit_draft'))+'</button>'+
      '<button type="button" class="ghost" data-action="dismiss" data-id="'+esc(String(l.id))+'">'+esc(t('leads.dismiss'))+'</button>'+
      '<button type="button" class="danger" data-action="delete" data-id="'+esc(String(l.id))+'">'+esc(t('leads.delete'))+'</button>'+
      '</div>';
    return '<div class="lead">'+who+'<div class="lead-side">'+tag+fit+draft+waiting+actions+'</div></div>';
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
    // The server says how long a sent lead waits before it needs a
    // follow-up: the page filters with the same number.
    setFollowupDays(d && d.followup_days);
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
// The moves of the workflow that are a change of state: the next stage of
// the lead (the button of the card) and the write-off. The action of the
// button is the state the lead goes to.
const STAGE_ACTIONS = {draft_ready: 'draft_ready', approved: 'approved', sent: 'sent', replied: 'replied'};
const STAGE_MESSAGES = {draft_ready: 'leads.draft_ready_done', approved: 'leads.approved',
                        sent: 'leads.sent_marked', replied: 'leads.replied'};

// Send posts the draft of the lead, the button of the next stage moves it
// along the workflow, dismiss writes it off ("dismissed") and delete
// removes it. Every one of them is a write to the server: a row that is
// not there any more is a 404, and the page says so.
async function act(btn){
  const action = btn.getAttribute('data-action');
  const id = btn.getAttribute('data-id');
  if (!action || !id) return;
  // The editor of the draft is a sheet over the page: it opens and waits,
  // it writes nothing by itself.
  if (action === 'edit') {
    openDraftEditor(id, btn);
    return;
  }
  // The draft of the outreach is a sheet as well: it opens and asks the
  // server for the message of that lead. It writes nothing by itself.
  if (action === 'outreach') {
    openOutreach(id, btn);
    return;
  }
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
    } else if (action === 'dismiss') {
      // The write-off: the owner decided that this prospect is not one.
      await api('/api/leads/'+encodeURIComponent(id), {
        method: 'PATCH',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({status: 'dismissed'})
      });
      notify(t('leads.dismissed'));
    } else if (STAGE_ACTIONS[action]) {
      // The next stage of the workflow, one click: the button of the card
      // says where the lead goes, and the server writes that state.
      await api('/api/leads/'+encodeURIComponent(id)+'/status', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({status: STAGE_ACTIONS[action]})
      });
      notify(t(STAGE_MESSAGES[action] || 'leads.moved'));
    }
    await load();
    await loadEmailConfig();
    // The list is painted again: the keyboard goes back to the row that
    // was worked on (and to the list itself when the row is gone).
    focusLeadAction(id, action);
  }catch(e){
    notifyError(t('leads.error', {msg: e.message}));
  }finally{
    // The button never stays stuck, whatever happened.
    btn.disabled = false;
  }
}

// ---- The editor of a draft ----
// The draft of a lead can be written before it is sent: the sheet below
// opens with the subject and the body of the message, and saves them with
// a PATCH. Nothing goes out while it is open — the draft still waits for
// the approval of the owner.
let draftLeadId = null;
// The button that opened the sheet: the keyboard goes back to it when the
// sheet closes, so the person does not lose their place in the list.
let draftReturnFocus = null;

// The sheet of the editor (it is in the page, hidden until it opens).
function draftModal(){
  return document.getElementById('draft-modal');
}

// The controls of the sheet that can take the focus: the keyboard walks
// through them and never leaves the sheet while it is open.
function draftFocusables(){
  const modal = draftModal();
  if(!modal) return [];
  const nodes = modal.querySelectorAll('a[href], button, input, select, textarea, [tabindex]:not([tabindex="-1"])');
  const out = [];
  for(let i = 0; i < nodes.length; i++){
    if(nodes[i].disabled) continue;
    if(nodes[i].closest('[hidden]')) continue;
    out.push(nodes[i]);
  }
  return out;
}

// Open the editor of the draft of one lead: the subject and the body of
// the message are put in the fields, so the person edits what is there.
function openDraftEditor(id, trigger){
  const lead = leads.find(l => String(l.id) === String(id));
  if(!lead) return;
  draftLeadId = String(id);
  // The button that opened the sheet is remembered: the focus goes back
  // to it when the sheet closes.
  draftReturnFocus = trigger || null;
  const subject = document.getElementById('draft-modal-subject');
  const body = document.getElementById('draft-modal-body');
  const who = document.getElementById('draft-modal-who');
  if(subject) subject.value = String(lead.draft_subject || '');
  if(body) body.value = String(lead.draft_body || '');
  if(who) who.textContent = String(lead.name || '');
  const modal = draftModal();
  if(modal) modal.hidden = false;
  // The focus starts inside the sheet: the first field of the message.
  if(subject) subject.focus();
  else if(modal) modal.focus();
}

// Close the editor without saving: the draft stays as it was.
function closeDraftEditor(restoreFocus){
  draftLeadId = null;
  const modal = draftModal();
  if(modal) modal.hidden = true;
  // The keyboard goes back to the button that opened the sheet.
  const back = draftReturnFocus;
  draftReturnFocus = null;
  if(restoreFocus === false) return;
  if(back && typeof back.focus === 'function' && back.isConnected !== false) back.focus();
}

// The focus on a row of the list: the button of that row and that action.
// The list is painted again after every change, so the keyboard is put
// back on the row the person was working on.
function focusLeadAction(id, action){
  const buttons = document.querySelectorAll('#list button[data-action]');
  for(let i = 0; i < buttons.length; i++){
    const btn = buttons[i];
    if(String(btn.getAttribute('data-id')) !== String(id)) continue;
    if(btn.getAttribute('data-action') !== action) continue;
    btn.focus();
    return true;
  }
  // The row is still there but the button is not (the lead moved to the
  // next stage): the focus goes to the first button of the row, so the
  // keyboard stays where the person was working.
  for(let i = 0; i < buttons.length; i++){
    if(String(buttons[i].getAttribute('data-id')) !== String(id)) continue;
    buttons[i].focus();
    return true;
  }
  // The row is not there any more (a lead that was deleted): the focus
  // goes to the list, so the keyboard is not left nowhere.
  const list = document.getElementById('list');
  if(list && typeof list.focus === 'function') list.focus();
  return false;
}

// Save the draft: the subject and the body go to the server, and the list
// is read again so the card shows what was written.
async function saveDraft(){
  const btn = document.getElementById('draft-modal-save');
  if(btn) btn.disabled = true;
  try{
    const id = draftLeadId;
    if(!id) return;
    const subject = document.getElementById('draft-modal-subject');
    const body = document.getElementById('draft-modal-body');
    await api('/api/leads/'+encodeURIComponent(id), {
      method: 'PATCH',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        draft_subject: subject ? subject.value : '',
        draft_body: body ? body.value : ''
      })
    });
    // The sheet closes without giving the focus back: the list is painted
    // again right after, and the button that opened the sheet is gone.
    closeDraftEditor(false);
    await load();
    // The keyboard stays on the row that was written: the same button of
    // the new list.
    focusLeadAction(id, 'edit');
    notify(t('leads.draft_saved'));
  }catch(e){
    notifyError(t('leads.error', {msg: e.message}));
  }finally{
    // The button never stays stuck, whatever happened.
    if(btn) btn.disabled = false;
  }
}

// The sheet of the editor: the three ways out of it.
document.getElementById('draft-modal-close').addEventListener('click', () => {
  closeDraftEditor();
});
document.getElementById('draft-modal-cancel').addEventListener('click', () => {
  closeDraftEditor();
});
document.getElementById('draft-modal-save').addEventListener('click', () => {
  saveDraft();
});
// The dark space around the sheet: a click there closes it too.
const draftSheet = draftModal();
if(draftSheet) draftSheet.addEventListener('click', (ev) => {
  if(ev.target === draftSheet) closeDraftEditor();
});
// Escape closes the sheet: the way out for the people who type. The key
// is handled here, once: the search field leaves it to this listener
// when the sheet is open (see below).
document.addEventListener('keydown', (ev) => {
  if(ev.key !== 'Escape') return;
  const modal = draftModal();
  if(!modal || modal.hidden) return;
  ev.preventDefault();
  closeDraftEditor();
});
// Tab walks inside the sheet and never leaves it while it is open: the
// keyboard stays on the message that is being written.
document.addEventListener('keydown', (ev) => {
  if(ev.key !== 'Tab') return;
  const modal = draftModal();
  if(!modal || modal.hidden) return;
  const items = draftFocusables();
  if(!items.length) return;
  const active = document.activeElement;
  const first = items[0];
  const last = items[items.length - 1];
  if(ev.shiftKey){
    if(active === first || !modal.contains(active)){
      ev.preventDefault();
      last.focus();
    }
    return;
  }
  if(active === last || !modal.contains(active)){
    ev.preventDefault();
    first.focus();
  }
});

// ---- The draft of the outreach ----
// One click on a lead and the app writes the message for that lead: the
// server answers with the subject and the body, and the sheet shows them
// to be read, edited and copied. The tone is a choice of the owner: a
// different tone is another draft, written again by the server.
//
// Nothing goes out while the sheet is open: the draft waits for the
// approval of the owner, as every other draft of the page.
let outreachLeadId = null;
// The button that opened the sheet: the keyboard goes back to it when the
// sheet closes, so the person does not lose their place in the list.
let outreachReturnFocus = null;

// The sheet of the outreach (it is in the page, hidden until it opens).
function outreachModal(){
  return document.getElementById('outreach-modal');
}

// The controls of the sheet that can take the focus: the keyboard walks
// through them and never leaves the sheet while it is open.
function outreachFocusables(){
  const modal = outreachModal();
  if(!modal) return [];
  const nodes = modal.querySelectorAll('a[href], button, input, select, textarea, [tabindex]:not([tabindex="-1"])');
  const out = [];
  for(let i = 0; i < nodes.length; i++){
    if(nodes[i].disabled) continue;
    if(nodes[i].closest('[hidden]')) continue;
    out.push(nodes[i]);
  }
  return out;
}

// The language of the person: the draft is written in it.
function outreachLanguage(){
  const locale = (window._i18n && window._i18n.getLocale) ? window._i18n.getLocale() : 'en';
  return locale === 'es' ? 'es' : 'en';
}

// The tone of the sheet: the voice of the draft. A tone the sheet does
// not know is the concise one: the server refuses the others anyway.
function outreachTone(){
  const select = document.getElementById('outreach-tone');
  const value = select && select.value ? String(select.value) : 'concise';
  return ['concise', 'warm', 'direct'].indexOf(value) >= 0 ? value : 'concise';
}

// Open the sheet of the outreach of one lead and ask for its draft.
async function openOutreach(id, trigger){
  const lead = leads.find(l => String(l.id) === String(id));
  if(!lead) return;
  outreachLeadId = String(id);
  // The button that opened the sheet is remembered: the focus goes back
  // to it when the sheet closes.
  outreachReturnFocus = trigger || null;
  const who = document.getElementById('outreach-modal-who');
  if(who) who.textContent = String(lead.name || '');
  const subject = document.getElementById('outreach-subject');
  const body = document.getElementById('outreach-body');
  if(subject) subject.value = '';
  if(body) body.value = '';
  const modal = outreachModal();
  if(modal) modal.hidden = false;
  await writeOutreach();
  // The focus starts inside the sheet: the subject of the message.
  const first = document.getElementById('outreach-subject');
  if(first) first.focus();
  else if(modal) modal.focus();
}

// Ask the server for the draft of the lead, in the tone of the sheet and
// in the language of the person, and put it in the fields.
async function writeOutreach(){
  const id = outreachLeadId;
  if(!id) return;
  try{
    const data = await api('/api/leads/'+encodeURIComponent(id)+'/draft-outreach', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({tone: outreachTone(), language: outreachLanguage()})
    });
    const subject = document.getElementById('outreach-subject');
    const body = document.getElementById('outreach-body');
    if(subject) subject.value = String((data && data.subject) || '');
    if(body) body.value = String((data && data.body) || '');
    // The answer says who wrote the draft: the brain of the app when a
    // key is configured, the templates of the app when there is none.
    const source = document.getElementById('outreach-source');
    if(source){
      source.textContent = (data && data.source) === 'brain'
        ? t('leads.outreach_source_brain')
        : t('leads.outreach_source_template');
    }
  }catch(e){
    notifyError(t('leads.outreach_failed', {msg: e.message}));
  }
}

// Close the sheet without saving: the draft stays as it was.
function closeOutreach(restoreFocus){
  outreachLeadId = null;
  const modal = outreachModal();
  if(modal) modal.hidden = true;
  // The keyboard goes back to the button that opened the sheet.
  const back = outreachReturnFocus;
  outreachReturnFocus = null;
  if(restoreFocus === false) return;
  if(back && typeof back.focus === 'function' && back.isConnected !== false) back.focus();
}

// The copy of the draft: the subject and the body, ready to be pasted in
// the mail of the owner.
async function copyOutreach(){
  const subject = document.getElementById('outreach-subject');
  const body = document.getElementById('outreach-body');
  const text = (subject ? subject.value : '') + '\n\n' + (body ? body.value : '');
  try{
    await copyToClipboard(text);
    notify(t('leads.outreach_copied'));
  }catch(e){
    notifyError(t('leads.outreach_copy_failed'));
  }
}

// The door of the clipboard: the modern one, and the old one for the
// WebView that has no clipboard of its own.
function copyToClipboard(text){
  if(navigator.clipboard && navigator.clipboard.writeText){
    return navigator.clipboard.writeText(text);
  }
  return new Promise((resolve, reject) => {
    const field = document.createElement('textarea');
    field.className = 'copy-helper';
    field.value = text;
    field.setAttribute('readonly', 'readonly');
    document.body.appendChild(field);
    field.select();
    let copied = false;
    try{ copied = document.execCommand('copy'); }catch(e){ copied = false; }
    document.body.removeChild(field);
    if(copied) resolve();
    else reject(new Error('copy'));
  });
}

// Save the draft of the outreach in the lead: the same fields the editor
// of a draft writes, so the message can be sent from the card afterwards.
async function saveOutreach(){
  const btn = document.getElementById('outreach-modal-save');
  if(btn) btn.disabled = true;
  try{
    const id = outreachLeadId;
    if(!id) return;
    const subject = document.getElementById('outreach-subject');
    const body = document.getElementById('outreach-body');
    await api('/api/leads/'+encodeURIComponent(id), {
      method: 'PATCH',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        draft_subject: subject ? subject.value : '',
        draft_body: body ? body.value : ''
      })
    });
    // The sheet closes without giving the focus back: the list is painted
    // again right after, and the button that opened the sheet is gone.
    closeOutreach(false);
    await load();
    // The keyboard stays on the row that was written.
    focusLeadAction(id, 'outreach');
    notify(t('leads.outreach_saved'));
  }catch(e){
    notifyError(t('leads.error', {msg: e.message}));
  }finally{
    // The button never stays stuck, whatever happened.
    if(btn) btn.disabled = false;
  }
}

// The sheet of the outreach: the ways out of it and its two actions.
document.getElementById('outreach-modal-close').addEventListener('click', () => {
  closeOutreach();
});
document.getElementById('outreach-modal-cancel').addEventListener('click', () => {
  closeOutreach();
});
document.getElementById('outreach-modal-copy').addEventListener('click', () => {
  copyOutreach();
});
document.getElementById('outreach-modal-save').addEventListener('click', () => {
  saveOutreach();
});
// The tone is a choice: another tone is another draft, written again by
// the server with the same lead.
document.getElementById('outreach-tone').addEventListener('change', () => {
  writeOutreach();
});
// The dark space around the sheet: a click there closes it too.
const outreachSheet = outreachModal();
if(outreachSheet) outreachSheet.addEventListener('click', (ev) => {
  if(ev.target === outreachSheet) closeOutreach();
});
// Escape closes the sheet: the way out for the people who type.
document.addEventListener('keydown', (ev) => {
  if(ev.key !== 'Escape') return;
  const modal = outreachModal();
  if(!modal || modal.hidden) return;
  ev.preventDefault();
  closeOutreach();
});
// Tab walks inside the sheet and never leaves it while it is open.
document.addEventListener('keydown', (ev) => {
  if(ev.key !== 'Tab') return;
  const modal = outreachModal();
  if(!modal || modal.hidden) return;
  const items = outreachFocusables();
  if(!items.length) return;
  const active = document.activeElement;
  const first = items[0];
  const last = items[items.length - 1];
  if(ev.shiftKey){
    if(active === first || !modal.contains(active)){
      ev.preventDefault();
      last.focus();
    }
    return;
  }
  if(active === last || !modal.contains(active)){
    ev.preventDefault();
    first.focus();
  }
});
// The language of the person changes: the draft of the sheet is written
// again in the new language, so the words on the screen and the words of
// the message are the same language.
if (window._i18n && window._i18n.onLocaleChange) window._i18n.onLocaleChange(() => {
  const modal = outreachModal();
  if(modal && !modal.hidden) writeOutreach();
});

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
});// The quick search, next to the pills: it narrows the same list as the
// person types (name, company, email, site, fit or notes), and it combines
// with the chosen pill — both have to match. Nothing is asked to the server.
document.getElementById('lead-search').addEventListener('input', (ev) => {
  FILTER.query = ev.target.value;
  renderList();
});
// Escape empties the field, for the people who type instead of clicking
// the little cross the browser draws on it. When a sheet is open (the
// editor of a draft, the import of a list), the key belongs to the
// sheet: it closes it (and the search keeps what was typed).
document.getElementById('lead-search').addEventListener('keydown', (ev) => {
  if(ev.key !== 'Escape') return;
  const modal = draftModal();
  if(modal && !modal.hidden) return;
  // The sheet of the import is open too: the key belongs to it.
  const sheet = importModal();
  if(sheet && !sheet.hidden) return;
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
// The chip of the follow-up: one click and the list shows the leads that
// wait for an answer — the same question the pill of the quick filter
// asks, and the same number the badges of the cards show. A second click
// brings the whole list back.
const followupChip = document.getElementById('followup-chip');
if(followupChip) followupChip.addEventListener('click', () => {
  FILTER.pill = FILTER.pill === 'needs_followup' ? 'all' : 'needs_followup';
  renderList();
});

// ---- The export of the list ----
// The file is the list the page is showing: the pill and the search are
// sent to the server with the request, so the file and the screen never
// disagree. The server writes every cell through its own guard, so a lead
// whose name is a formula travels as the text it is.
function exportUrl(){
  const params = new URLSearchParams();
  // The pill travels with the request: the server knows the question of
  // the quick filter too, so the file has the rows the screen has.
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

// ---- The import of a list ----
// A list of prospects comes from somewhere else: a file the person picks,
// or the text of one pasted into the sheet. The server reads it (it
// knows the usual names of the columns), writes the prospects that are
// not in the pipeline yet, and answers how many were written and how
// many rows were skipped.
let importReturnFocus = null;

// The sheet of the import (it is in the page, hidden until it opens).
function importModal(){
  return document.getElementById('import-modal');
}

// The controls of the sheet that can take the focus: the keyboard walks
// through them and never leaves the sheet while it is open.
function importFocusables(){
  const modal = importModal();
  if(!modal) return [];
  const nodes = modal.querySelectorAll('a[href], button, input, select, textarea, [tabindex]:not([tabindex="-1"])');
  const out = [];
  for(let i = 0; i < nodes.length; i++){
    if(nodes[i].disabled) continue;
    if(nodes[i].closest('[hidden]')) continue;
    out.push(nodes[i]);
  }
  return out;
}

// Open the sheet of the import: the file and the text start empty, so
// what is imported is what the person chose.
function openImportModal(trigger){
  // The button that opened the sheet is remembered: the focus goes back
  // to it when the sheet closes.
  importReturnFocus = trigger || null;
  const file = document.getElementById('import-file');
  if(file) file.value = '';
  const text = document.getElementById('import-text');
  if(text) text.value = '';
  const modal = importModal();
  if(modal) modal.hidden = false;
  // The focus starts inside the sheet: the field of the file.
  if(file) file.focus();
  else if(text) text.focus();
  else if(modal) modal.focus();
}

// Close the sheet without importing anything.
function closeImportModal(restoreFocus){
  const modal = importModal();
  if(modal) modal.hidden = true;
  // The keyboard goes back to the button that opened the sheet.
  const back = importReturnFocus;
  importReturnFocus = null;
  if(restoreFocus === false) return;
  if(back && typeof back.focus === 'function' && back.isConnected !== false) back.focus();
}

// The file the person picked: its text goes into the field, so the
// person sees what is going to be imported before pressing the button.
function readImportFile(){
  const file = document.getElementById('import-file');
  const text = document.getElementById('import-text');
  if(!file || !file.files || !file.files.length) return;
  const reader = new FileReader();
  reader.onload = () => {
    if(text) text.value = String(reader.result || '');
  };
  reader.onerror = () => {
    notifyError(t('leads.import_no_file'));
  };
  reader.readAsText(file.files[0]);
}

// The import itself: the text of the list goes to the server, which
// writes the prospects that are not in the pipeline yet.
async function importLeads(){
  const btn = document.getElementById('import-modal-send');
  const field = document.getElementById('import-text');
  const csv = field ? field.value : '';
  if(!csv.trim()){
    notifyError(t('leads.import_empty'));
    return;
  }
  if(btn) btn.disabled = true;
  try{
    const data = await apiWithReason('/api/leads/import', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({csv: csv})
    });
    // The sheet closes and the list is read again: the imported
    // prospects are in it. The focus goes back to the button that opened
    // the sheet: the list behind it is painted again, but the button is
    // still there.
    closeImportModal();
    await load();
    notify(t('leads.imported', {
      imported: String((data && data.imported) || 0),
      skipped: String((data && data.skipped) || 0)
    }));
  }catch(e){
    notifyError(t('leads.import_failed', {msg: e.message}));
  }finally{
    // The button never stays stuck, whatever happened.
    if(btn) btn.disabled = false;
  }
}

const importBtn = document.getElementById('import-csv');
if(importBtn) importBtn.addEventListener('click', () => {
  openImportModal(importBtn);
});
document.getElementById('import-modal-close').addEventListener('click', () => {
  closeImportModal();
});
document.getElementById('import-modal-cancel').addEventListener('click', () => {
  closeImportModal();
});
document.getElementById('import-modal-send').addEventListener('click', () => {
  importLeads();
});
document.getElementById('import-file').addEventListener('change', () => {
  readImportFile();
});
// The dark space around the sheet: a click there closes it too.
const importSheet = importModal();
if(importSheet) importSheet.addEventListener('click', (ev) => {
  if(ev.target === importSheet) closeImportModal();
});
// Escape closes the sheet of the import: the way out for the people who
// type. The key is handled here, once: the sheet of the editor of a
// draft is closed by the listener above.
document.addEventListener('keydown', (ev) => {
  if(ev.key !== 'Escape') return;
  const modal = importModal();
  if(!modal || modal.hidden) return;
  ev.preventDefault();
  closeImportModal();
});
// Tab walks inside the sheet and never leaves it while it is open: the
// keyboard stays on the list that is being imported.
document.addEventListener('keydown', (ev) => {
  if(ev.key !== 'Tab') return;
  const modal = importModal();
  if(!modal || modal.hidden) return;
  const items = importFocusables();
  if(!items.length) return;
  const active = document.activeElement;
  const first = items[0];
  const last = items[items.length - 1];
  if(ev.shiftKey){
    if(active === first || !modal.contains(active)){
      ev.preventDefault();
      last.focus();
    }
    return;
  }
  if(active === last || !modal.contains(active)){
    ev.preventDefault();
    first.focus();
  }
});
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
// ---- The queue of the outreach ----
// The drafts the owner approved wait in the queue for their turn, and
// the day has a limit: the card says how many are waiting, how many
// messages went out today and how many the day still has room for.
//
// Nothing here sends anything by itself: the server decides (the cap of
// the day and the safety policy of the machine), and the page says what
// it decided.
let queueItems = [];
let queueSummary = {};

function setText(id, value){
  const el = document.getElementById(id);
  if(el) el.textContent = String(value);
}

// The items the card shows: the ones that wait and the ones that failed.
// The ones that went out are in the past: the card is not a history.
function queueRows(){
  return queueItems.filter(i => i.status === 'queued' || i.status === 'failed');
}

function renderQueue(){
  const s = queueSummary || {};
  setText('queue-queued', s.queued || 0);
  setText('queue-sent-today', s.sent_today || 0);
  setText('queue-daily-limit', s.daily_limit || 0);
  const list = document.getElementById('queue-list');
  if(!list) return;
  const rows = queueRows();
  if(!rows.length){
    list.innerHTML = '<span class="hint">'+esc(t('leads.queue_empty'))+'</span>';
    return;
  }
  list.innerHTML = rows.map(item => {
    const who = '<div class="queue-who"><strong>'+esc(item.name || item.email || '')+'</strong>'+
      (item.company ? ' <span class="hint">'+esc(item.company)+'</span>' : '')+'</div>';
    const meta = '<div class="queue-meta">'+esc(item.email || '')+
      (item.draft_subject ? ' · '+esc(item.draft_subject) : '')+'</div>';
    // The step of the message: the first contact or the follow-up.
    const step = Number(item.step) === 2 ? t('leads.queue_followup') : t('leads.queue_outreach');
    const failed = String(item.status || '') === 'failed';
    const state = '<span class="pill state">'+esc(failed ? t('leads.queue_failed_state') : t('leads.queue_queued'))+'</span>';
    const tags = '<div class="lead-tags">'+state+'<span class="pill">'+esc(step)+'</span></div>';
    // The reason of a failure: the server cleaned it of anything that
    // looks like a secret, and it is shown as it is.
    const error = item.last_error ? '<div class="queue-error">'+esc(item.last_error)+'</div>' : '';
    const cancel = '<button type="button" class="ghost" data-action="queue-cancel" data-id="'+
      esc(String(item.id))+'">'+esc(t('leads.queue_cancel'))+'</button>';
    return '<div class="queue-item"><div>'+who+meta+tags+error+'</div>'+
      '<div class="queue-side">'+cancel+'</div></div>';
  }).join('');
}

// Read the queue of the server and paint it.
async function loadQueue(){
  try{
    const data = await api('/api/leads/outreach-queue?limit=50');
    queueItems = (data && data.items) || [];
    queueSummary = (data && data.summary) || {};
  }catch(e){
    queueItems = [];
    queueSummary = {};
    // The card says what happened: an empty queue would look like "there
    // is nothing to send", which is a different thing.
    notifyError(t('leads.queue_failed', {msg: e.message}));
  }
  renderQueue();
}

// Queue the approved leads. The box of the follow-ups says whether the
// ones that wait for an answer come too.
async function queueApproved(){
  const btn = document.getElementById('queue-approved');
  const box = document.getElementById('queue-followups');
  const include = !!(box && box.checked);
  if(btn) btn.disabled = true;
  try{
    const data = await api('/api/leads/outreach-queue/enqueue-approved', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({include_followups: include})
    });
    await loadQueue();
    notify(t('leads.queue_queued_done', {
      queued: String((data && data.queued_count) || 0),
      skipped: String((data && data.skipped_count) || 0)
    }));
  }catch(e){
    notifyError(t('leads.error', {msg: e.message}));
  }finally{
    // The button never stays stuck, whatever happened.
    if(btn) btn.disabled = false;
  }
}

// Send what is due: the server sends within the cap of the day and the
// safety policy of the machine, and says what it did.
async function sendDue(){
  const btn = document.getElementById('queue-send-due');
  if(btn) btn.disabled = true;
  try{
    const data = await api('/api/leads/outreach-queue/process', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({max_items: 10})
    });
    await loadQueue();
    await load();
    if(data && data.blocked_by_policy){
      notifyError(t('leads.queue_blocked'));
      return;
    }
    if(data && data.cap_reached){
      notifyError(t('leads.queue_cap'));
      return;
    }
    notify(t('leads.queue_processed', {count: String((data && data.sent) || 0)}));
  }catch(e){
    notifyError(t('leads.error', {msg: e.message}));
  }finally{
    if(btn) btn.disabled = false;
  }
}

// Take one item out of the queue: one click, and it does not go out.
async function cancelQueueItem(id, btn){
  if(btn) btn.disabled = true;
  try{
    await api('/api/leads/outreach-queue/'+encodeURIComponent(id), {method: 'DELETE'});
    await loadQueue();
    notify(t('leads.queue_cancelled'));
  }catch(e){
    notifyError(t('leads.error', {msg: e.message}));
  }finally{
    if(btn) btn.disabled = false;
  }
}

const queueApprovedBtn = document.getElementById('queue-approved');
if(queueApprovedBtn) queueApprovedBtn.addEventListener('click', () => { queueApproved(); });
const queueSendBtn = document.getElementById('queue-send-due');
if(queueSendBtn) queueSendBtn.addEventListener('click', () => { sendDue(); });
const queueRefreshBtn = document.getElementById('queue-refresh');
if(queueRefreshBtn) queueRefreshBtn.addEventListener('click', () => { loadQueue(); });
const queueList = document.getElementById('queue-list');
if(queueList) queueList.addEventListener('click', (ev) => {
  const btn = ev.target && ev.target.closest ? ev.target.closest('button[data-action="queue-cancel"]') : null;
  if(!btn || !queueList.contains(btn)) return;
  const id = btn.getAttribute('data-id');
  if(!id) return;
  cancelQueueItem(id, btn);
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
    renderQueue();
    renderEmailStatus();
  });
  load();
  loadQueue();
  loadEmailConfig();
});
