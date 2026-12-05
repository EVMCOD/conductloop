// The page of the agents: the list of them, the shifts and the form that
// creates one.
//
// The page ships no inline code (the strict policy of the server:
// script-src 'self', style-src 'self'): everything it does lives here and
// every style lives in agents.css.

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
// Team and agent names are free text and end up in innerHTML: escape them
// or a name like "<img onerror=…>" runs in the app webview, which holds
// the browser_* capabilities (stored XSS -> browser control). 2026-10-23.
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
    throw new Error(t('agents.err_network'));
  }
  // The body of an error is not always JSON: the parse is inside a try, so
  // a page of HTML is an error and not a crash.
  var data = null;
  try{ data = await res.json(); }catch(e){ data = null; }
  if(!res.ok) throw new Error(t('agents.err_http', {status: res.status}));
  if(!data) throw new Error(t('agents.err_http', {status: res.status}));
  if(data.ok === false){
    var detail = String(data.error || data.message || '');
    throw new Error(detail ? t('agents.err_request', {msg: detail}) : t('agents.err_http', {status: res.status}));
  }
  return data;
}

let teams = [];
let agents = [];
let listFailed = false;

// ---- The quick filter of the page (task #68) ----
// The agents are already loaded: the pills and the search only narrow what
// is on the page. Nothing is asked to the server.
//
// The pills, in the order they are shown (and the only filters the page
// knows: a pill with any other name does nothing):
//   all      — every agent.
//   active   — the ones that work (the status of the member is 'active').
//   inactive — the ones that are paused or retired: they are still agents
//              (they stay in the list) but they do not run.
const FILTERS = ['all', 'active', 'inactive'];
// What the person chose: the pill and what was typed.
const FILTER = { pill: 'all', query: '' };

// Is this agent on duty? The status of a member is 'active', 'paused' or
// 'retired'; only the first one works.
function isActive(a) {
  return String(a.status || '').toLowerCase() === 'active';
}

// The provider of an agent: the model is written "provider:model" (that is
// how the scheduler reads it), but sometimes it is only the provider.
function providerOf(a) {
  const m = String(a.model || '');
  const i = m.indexOf(':');
  return i > 0 ? m.slice(0, i) : m;
}

// What the search looks at: the things that tell one agent from another —
// its name, its role, the provider and the model it runs on, and the
// description of what it can do. The text is compared in lower case, so
// "Brief Bot" finds "brief bot".
function agentMatches(a, q) {
  const hay = [a.name, a.role, providerOf(a), a.model, a.capabilities, a.notes]
    .join(' ').toLowerCase();
  return hay.indexOf(q) >= 0;
}

// The agents the page shows: the ones of the chosen pill that also match
// what was typed. The order is the one the server sent.
function visibleAgents() {
  let list = agents.slice();
  if (FILTER.pill === 'active') list = list.filter(a => isActive(a));
  else if (FILTER.pill === 'inactive') list = list.filter(a => !isActive(a));
  const q = (FILTER.query || '').trim().toLowerCase();
  if (q) list = list.filter(a => agentMatches(a, q));
  return list;
}

// The counters describe every agent there is (not only the ones the pills
// and the search leave visible): they are the summary of the page, the
// list below is what was asked for.
function countAgents() {
  const c = { total: agents.length, active: 0, inactive: 0 };
  agents.forEach(a => { if (isActive(a)) c.active += 1; else c.inactive += 1; });
  return c;
}

function renderSummary() {
  const c = countAgents();
  document.getElementById('stat-total').textContent = String(c.total);
  document.getElementById('stat-active').textContent = String(c.active);
  document.getElementById('stat-inactive').textContent = String(c.inactive);
}

// The chosen pill says so (aria-pressed), so the filter is not only a
// colour: it is also what a screen reader reads out.
function renderFilters() {
  const pills = document.querySelectorAll('#agent-filters .filter');
  for (let i = 0; i < pills.length; i++) {
    const chosen = pills[i].getAttribute('data-filter') === FILTER.pill;
    pills[i].setAttribute('aria-pressed', chosen ? 'true' : 'false');
  }
}

function renderList(){
  const el = document.getElementById('list');
  const empty = document.getElementById('no-match');
  if (listFailed) {
    el.innerHTML = '<span class="hint">'+esc(t('agents.could_not_load'))+'</span>';
    if (empty) empty.hidden = true;
    return;
  }
  renderSummary();
  renderFilters();
  const list = visibleAgents();
  el.innerHTML = list.length ? list.map(a=>{
    // The mark of the identity kit, when the role has one.
    const mark = /^[a-z][a-z0-9_]*$/.test(a.mark||'') ? a.mark : '';
    const face = mark ? '<span class="agent-mark"><img class="mark mark-'+mark+'" src="/assets/agents/'+mark+'.png" alt=""></span>' : '';
    // The status of the agent, so the pill that filters by it means
    // something to the eye and not only to the filter.
    const state = isActive(a) ? 'on' : 'off';
    const stateWord = isActive(a) ? t('agents.stat_active') : t('agents.stat_inactive');
    return '<div class="agent"><div class="agent-who">'+face+
    '<div><strong>'+esc(a.name)+'</strong> <span class="hint">'+esc(a.capabilities||a.role||'')+'</span></div></div>'+
    '<div class="agent-tags"><span class="pill">'+esc(a.model||'—')+'</span>'+
    '<span class="pill state '+state+'">'+esc(stateWord)+'</span></div></div>';
  }).join('')
    : '<span class="hint">'+esc(t('agents.no_agents'))+'</span>';
  // Two different "there is nothing here": no agent at all, or one that
  // the filter left out. The second one offers the way back.
  if (empty) empty.hidden = !(agents.length && !list.length);
}

// The shift of each agent: the brief it works on when nobody asks, and
// whether it is on duty right now.
let shifts = [];
let shiftsFailed = false;
// "3 minutes ago" in the language the person chose, without a word of
// our own: the browser knows how to say it.
function ago(ts){
  if(!ts) return '';
  const locale = (window._i18n && window._i18n.getLocale) ? window._i18n.getLocale() : 'en';
  const secs = Math.max(0, Math.round((Date.now()/1000) - Number(ts)));
  let value = -secs, unit = 'second';
  if(secs >= 86400){ value = -Math.round(secs/86400); unit = 'day'; }
  else if(secs >= 3600){ value = -Math.round(secs/3600); unit = 'hour'; }
  else if(secs >= 60){ value = -Math.round(secs/60); unit = 'minute'; }
  try{ return new Intl.RelativeTimeFormat(locale, {numeric:'auto'}).format(value, unit); }
  catch(e){ return ''; }
}
function renderShifts(){
  const el = document.getElementById('shifts');
  if(!el) return;
  if(shiftsFailed){ el.innerHTML = '<span class="hint">'+esc(t('agents.could_not_load'))+'</span>'; return; }
  if(!shifts.length){ el.innerHTML = '<span class="hint">'+esc(t('agents.no_duty'))+'</span>'; return; }
  el.innerHTML = shifts.map(a=>{
    // The mark of the identity kit, when the role has one.
    const mark = /^[a-z][a-z0-9_]*$/.test(a.mark||'') ? a.mark : '';
    const face = mark ? '<span class="agent-mark"><img class="mark mark-'+mark+'" src="/assets/agents/'+mark+'.png" alt=""></span>' : '';
    const when = a.last_fired_at ? ago(a.last_fired_at) : t('agents.never');
    const meta = '<code>'+esc(a.cron)+'</code> &middot; '+esc(t('agents.shift_last'))+' '+esc(when);
    const err = a.last_error ? '<div class="shift-error">'+esc(a.last_error)+'</div>' : '';
    // The role changed while the agent was on shift: it is still running
    // the old brief, and the person has to be able to stop it.
    const stale = a.has_duty === false ? '<div class="shift-warn">'+esc(t('agents.shift_stale'))+'</div>' : '';
    return '<div class="shift"><div class="shift-who">'+face+
    '<div><strong>'+esc(a.name)+'</strong> <span class="hint">'+esc(a.role)+'</span></div></div>'+
    '<div class="shift-side"><div class="shift-meta">'+meta+'</div>'+
    '<button class="'+(a.on_shift?'on':'')+'" data-agent="'+esc(String(a.id))+'" data-on="'+esc(a.on_shift?'1':'0')+'">'+
    esc(a.on_shift ? t('agents.shift_off') : t('agents.shift_on'))+'</button></div>'+stale+err+'</div>';
  }).join('');
}
async function loadShifts(){
  try{
    const d = await api('/api/agents/duties');
    shifts = (d && d.agents) || [];
    shiftsFailed = false;
  }catch(e){
    shifts = [];
    shiftsFailed = true;
    // The panel says what happened: an empty list would look like
    // "nobody is on shift", which is a different thing.
    notifyError(t('agents.error',{msg:e.message}));
  }
  renderShifts();
}
document.getElementById('shifts').addEventListener('click', async (ev) => {
  const btn = ev.target && ev.target.closest ? ev.target.closest('button[data-agent]') : null;
  if(!btn) return;
  btn.disabled = true;
  const id = btn.getAttribute('data-agent');
  const was = btn.getAttribute('data-on') === '1';
  const who = (shifts.find(s=>String(s.id)===id)||{}).name || '';
  try{
    await api('/api/agents/'+encodeURIComponent(id)+'/shift',{
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({enabled: !was})
    });
    notify(was ? t('agents.shift_off_toast',{name:who}) : t('agents.shift_on_toast',{name:who}));
    await loadShifts();
  }catch(e){ notifyError(t('agents.error',{msg:e.message})); }
  finally{ btn.disabled = false; }   // the button never stays stuck
});
async function load(){
  try{
    teams = await api('/api/teams');
    const sel = document.getElementById('team');
    const squad = teams.find(team=>team.key==='ai-squad') || teams[0];
    sel.innerHTML = teams.map(team=>'<option value="'+esc(team.id)+'"'+(squad&&team.id===squad.id?' selected':'')+'>'+esc(team.name)+'</option>').join('');
  }catch(e){
    // The teams did not load: the form says so instead of showing an
    // empty list of teams with no explanation.
    teams = [];
    notifyError(t('agents.error',{msg:e.message}));
  }
  try{
    const members = await api('/api/members');
    agents = (members || []).filter(m=>m.type==='ai_agent');
    listFailed = false;
    renderList();
  }catch(e){
    agents = [];
    listFailed = true;
    renderList();
    notifyError(t('agents.error',{msg:e.message}));
  }
  loadShifts();
}

// The pills of the page: they narrow the list that is already loaded. No
// request, no scroll between dozens of agents to find the one that runs.
document.getElementById('agent-filters').addEventListener('click', (ev) => {
  const bar = document.getElementById('agent-filters');
  const btn = ev.target && ev.target.closest ? ev.target.closest('.filter') : null;
  if(!btn || !bar.contains(btn)) return;
  const pill = btn.getAttribute('data-filter');
  if(FILTERS.indexOf(pill) < 0) return;   // a pill we do not know
  FILTER.pill = pill;
  renderList();
});
// The quick search, next to the pills: it narrows the same list as the
// person types (name, role, provider, model or description), and it
// combines with the chosen pill — both have to match. Nothing is asked to
// the server.
document.getElementById('agent-search').addEventListener('input', (ev) => {
  FILTER.query = ev.target.value;
  renderList();
});
// Escape empties the field, for the people who type instead of clicking
// the little cross the browser draws on it.
document.getElementById('agent-search').addEventListener('keydown', (ev) => {
  if(ev.key !== 'Escape') return;
  ev.target.value = '';
  FILTER.query = '';
  renderList();
});
// The way back: one click and the page shows every agent again.
document.getElementById('reset-filters').addEventListener('click', () => {
  FILTER.pill = 'all';
  FILTER.query = '';
  const field = document.getElementById('agent-search');
  if(field) field.value = '';
  renderList();
});
document.getElementById('create').addEventListener('click', async () => {
  const btn=document.getElementById('create'); btn.disabled=true; btn.textContent=t('agents.creating');
  try{
    const body={
      name: document.getElementById('name').value.trim(),
      role: document.getElementById('role').value.trim()||'agent',
      model: document.getElementById('model').value.trim()||'minimax',
      team_id: Number(document.getElementById('team').value)||null,
      capabilities: document.getElementById('capabilities').value.trim()||null,
      trigger_cron: document.getElementById('cron').value.trim()||null,
      prompt: document.getElementById('prompt').value.trim()||null,
    };
    if(!body.name){ notifyError(t('agents.name_required')); return; }
    await api('/api/agents/create',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    document.getElementById('name').value=''; document.getElementById('capabilities').value='';
    document.getElementById('cron').value=''; document.getElementById('prompt').value='';
    await load();
    notify(t('agents.created'));
  }catch(e){ notifyError(t('agents.error', {msg:e.message})); }
  finally{ btn.disabled=false; btn.textContent=t('agents.create'); }
});
whenWords(() => {
  // When the person switches the language, the words around the page
  // change too.
  if (window._i18n && window._i18n.onLocaleChange) window._i18n.onLocaleChange(() => { renderList(); renderShifts(); });
  load();
});
