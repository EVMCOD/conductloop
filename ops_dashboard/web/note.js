// note.js — the script of note.html, in a file of its own.
//
// It used to be an inline <script> block. An inline block only runs
// if the policy of the page allows 'unsafe-inline' in script-src, and
// the strict policy does not: a file of its own is served by the same
// origin as the page, so 'self' is enough.
const docId = parseInt(location.pathname.split('/')[2] || '0', 10);
const $ = id => document.getElementById(id);
let originalContent = '';
let isDirty = false;
let savedAt = null;

// The language is the person's choice: the words of this page live in its own
// dictionary and the page paints them when they arrive.
const tr = (key, vars) => (window._i18n && window._i18n.t ? window._i18n.t(key, vars) : key);

function setStatus(msg, type) {
  const el = $('status');
  if (!msg) { el.style.display = 'none'; return; }
  el.className = 'status ' + type;
  el.textContent = msg;
  el.style.display = 'block';
}

function escapeHtml(s) {
  if (s == null) return '';
  return String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

async function loadNote() {
  try {
    const r = await fetch('/api/notes/' + docId + '/backlinks');  // reuse endpoint to verify doc exists
    if (!r.ok) throw new Error('HTTP ' + r.status);
    // Fetch the actual content via find/recent — but easier: read via a new endpoint
    // Actually we need content. Let me hit the search endpoint for this doc.
    // Simpler: hit /api/find with title filter, or add /api/notes/<id> GET endpoint.
    // For now, use the indexer's GET endpoint we'll add.
    const resp = await fetch('/api/notes/' + docId);
    if (!resp.ok) throw new Error('HTTP ' + resp.status);
    const d = await resp.json();
    $('title').textContent = d.title || tr('note.fallback_title', {id: docId});
    $('content').value = d.content || '';
    $('lang-pill').textContent = 'doc #' + docId;
    originalContent = d.content || '';
    updateMeta();
  } catch (e) {
    setStatus(tr('note.load_failed', {msg: e.message}), 'error');
  }
}

function updateMeta() {
  const txt = $('content').value;
  $('meta-chars').textContent = tr('note.chars', {n: txt.length});
}

let saveTimer = null;
function scheduleAutoSave() {
  if (saveTimer) clearTimeout(saveTimer);
  setStatus(tr('note.editing'), 'saving');
  saveTimer = setTimeout(save, 3000);
}

async function save() {
  const content = $('content').value;
  if (content === originalContent) {
    setStatus(tr('note.saved'), 'saved');
    setTimeout(() => setStatus(null), 1500);
    return;
  }
  setStatus(tr('note.saving'), 'saving');
  try {
    const r = await fetch('/api/notes/' + docId + '/save', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ content }),
    });
    const d = await r.json();
    if (d.error) throw new Error(d.error);
    originalContent = content;
    savedAt = new Date();
    $('meta-saved').textContent = tr('note.saved_at', {time: savedAt.toLocaleTimeString()});
    setStatus(tr('note.saved_ok'), 'saved');
    setTimeout(() => setStatus(null), 1800);
  } catch (e) {
    setStatus(tr('note.save_failed', {msg: e.message}), 'error');
  }
}

// Sidebar tabs
document.querySelectorAll('.sidebar-tab').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.sidebar-tab').forEach(x => x.classList.remove('active'));
    btn.classList.add('active');
    const tab = btn.dataset.tab;
    $('ai-pane').style.display = tab === 'ai' ? '' : 'none';
    $('links-pane').style.display = tab === 'links' ? '' : 'none';
    if (tab === 'links') loadBacklinks();
  });
});

async function loadBacklinks() {
  $('backlinks-list').innerHTML = '<div class="empty">' + tr('note.loading') + '</div>';
  $('outgoing-list').innerHTML = '';
  try {
    const [incoming, outgoing] = await Promise.all([
      fetch('/api/notes/' + docId + '/backlinks').then(r => r.json()),
      fetch('/api/notes/' + docId + '/links').then(r => r.json()),
    ]);
    $('backlinks-list').innerHTML = incoming.backlinks.length
      ? incoming.backlinks.map(renderBacklink).join('')
      : '<div class="empty">' + tr('note.no_backlinks') + '</div>';
    $('outgoing-list').innerHTML = outgoing.links.length
      ? outgoing.links.map(r => '<div class="backlink"><div class="title">' + escapeHtml(r.target_title || r.target_path) + '</div><div class="meta">' + r.link_type + '</div></div>').join('')
      : '<div class="empty">' + tr('note.no_outgoing') + '</div>';
  } catch (e) {
    $('backlinks-list').innerHTML = '<div class="empty">' + tr('note.error', {msg: escapeHtml(e.message)}) + '</div>';
  }
}

function renderBacklink(r) {
  const ctx = r.context ? escapeHtml(r.context.slice(0, 80)) : '';
  return '<div class="backlink">' +
    '<div class="title">' + escapeHtml(r.source_title || r.source_path.split('/').pop()) + '</div>' +
    '<div class="meta">' + r.link_type + (ctx ? ' · "' + ctx + '…"' : '') + '</div>' +
    '</div>';
}

// AI actions. Key points, Summarize, Action items and Expand answer in the
// language of the app — the one the person chose, not the browser's. The
// Translate buttons name their own.
function uiLang(){
  var w = window._i18n;
  return (w && typeof w.getLocale === 'function' && w.getLocale() === 'es') ? 'es' : 'en';
}
function markAutoActions(){
  const lang = uiLang();
  document.querySelectorAll('.ai-action[data-lang="auto"]').forEach(b => {
    b.dataset.lang = lang;
    const pill = b.querySelector('.lang-pill');
    if (pill) pill.textContent = lang.toUpperCase();
  });
}
document.querySelectorAll('.ai-action').forEach(b => {
  b.addEventListener('click', async () => {
    const action = b.dataset.action;
    const lang = b.dataset.lang || uiLang();
    $('ai-actions').style.display = 'block';
    document.querySelectorAll('.ai-action').forEach(x => x.disabled = true);
    $('ai-result').innerHTML = '<div class="ai-empty">' + tr('note.thinking', {action: action, lang: lang}) + '</div>';
    try {
      const r = await fetch('/api/notes/' + docId + '/ai-action', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ action: action, lang: lang }),
      });
      const d = await r.json();
      if (ProviderErrors.show($('ai-result'), d)) return;
      if (d.error) throw new Error(d.error);
      $('ai-result').innerHTML =
        '<div class="ai-empty">' + d.action + ' · ' + d.model + ' · ' + d.took_ms + 'ms</div>' +
        '<div class="ai-result">' + escapeHtml(d.result) + '</div>' +
        '<div class="ai-result-actions">' +
        '<button class="primary" data-append="1">' + tr('note.append_to_note') + '</button>' +
        '<button data-copy="1">' + tr('note.copy') + '</button>' +
        '</div>';
      // Wire actions
      $('ai-result').querySelector('[data-append]').addEventListener('click', () => {
        const ta = $('content');
        ta.value = ta.value + '\n\n' + tr('note.append_heading', {action: action, lang: lang}) + '\n\n' + d.result + '\n';
        updateMeta();
        scheduleAutoSave();
      });
      const copyBtn = $('ai-result').querySelector('[data-copy]');
      copyBtn.addEventListener('click', async () => {
        // The Copy button reports on itself (it used to relabel the AI
        // action button), and a refused write says so instead of throwing.
        try {
          await navigator.clipboard.writeText(d.result);
          copyBtn.textContent = '✓ Copied';
          if (window._i18n) copyBtn.textContent = tr('note.copied');
        } catch (e) {
          copyBtn.textContent = '✗ ' + (e && e.message ? e.message : tr('note.copy_failed'));
        }
        setTimeout(() => copyBtn.textContent = tr('note.copy'), 1500);
      });
    } catch (e) {
      $('ai-result').innerHTML = '<div class="status error">' + escapeHtml(e.message) + '</div>';
    } finally {
      document.querySelectorAll('.ai-action').forEach(x => x.disabled = false);
    }
  });
});

// Editor events
$('content').addEventListener('input', () => {
  updateMeta();
  scheduleAutoSave();
});

document.addEventListener('keydown', e => {
  if ((e.metaKey || e.ctrlKey) && e.key === 's') {
    e.preventDefault();
    save();
  }
});

$('save-btn').addEventListener('click', save);

// The words arrive over the network: the page paints when they are here,
// and paints again when the person changes the language. The note itself is
// never reloaded: what is being edited stays untouched.
function start() {
  loadNote();
  loadBacklinks();
  markAutoActions();
  if (window._i18n && window._i18n.onLocaleChange) {
    window._i18n.onLocaleChange(function () {
      updateMeta();
      markAutoActions();
      if (savedAt) $('meta-saved').textContent = tr('note.saved_at', {time: savedAt.toLocaleTimeString()});
      loadBacklinks();
    });
  }
}
// The words arrive over the network: the page paints when they are here.
// i18n.js is deferred, so it has run by the time the document is ready.
function whenWords(){
  var w = window._i18n;
  if(w && w.ready) return w.ready().then(start, start);
  return start();
}
if(document.readyState === 'loading') document.addEventListener('DOMContentLoaded', whenWords);
else whenWords();
