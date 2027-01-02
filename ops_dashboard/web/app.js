// ConductLoop — app script (extracted from index.html on 2026-10-23).
//
// Extracted verbatim: same file scope, same execution order, so every
// global keeps working. The next step of the design plan is to split
// this into app/shell.js, app/graph.js, app/browser.js, app/markdown.js,
// app/search.js and app/views.js — do it with the globals in mind.

window.addEventListener('error', function(e) {
  console.error('WINDOW ERROR:', e.message, 'at', e.filename + ':' + e.lineno);
  var main = document.getElementById('main-content');
  if (main && !main.dataset.errored) {
    main.dataset.errored = '1';
    main.innerHTML = '<div class="md-view"><h1>' + esc(tr('dashboard.runtime_error')) + '</h1><div style="background:#fee2e2;border:1px solid #dc2626;padding:16px;border-radius:6px;color:#7f1d1d;margin-top:20px"><pre style="font-size:12px;white-space:pre-wrap">' + (e.error ? (e.error.stack || e.error.message) : e.message) + '\nat ' + e.filename + ':' + e.lineno + '</pre></div></div>';
  }
});
window.addEventListener('unhandledrejection', function(e) {
  console.error('UNHANDLED REJECTION:', e.reason);
  var main = document.getElementById('main-content');
  if (main && !main.dataset.errored) {
    main.dataset.errored = '1';
    main.innerHTML = '<div class="md-view"><h1>' + esc(tr('dashboard.runtime_error')) + '</h1><div style="background:#fee2e2;border:1px solid #dc2626;padding:16px;border-radius:6px;color:#7f1d1d;margin-top:20px"><pre style="font-size:12px;white-space:pre-wrap">' + (e.reason && e.reason.stack ? e.reason.stack : e.reason) + '</pre></div></div>';
  }
});
let _view = 'files';
// The landing view is decided once, on the first load: the app opens on what
// needs the person. After that they are left where they are.
let _landingChosen = false;
let _viewAsked = false;
// Another page's sidebar links here as /?view=<name> (app-nav.js): open that
// view, then drop the parameter so a reload lands as usual. A view the person
// asked for is the landing: "Now" must not take its place (even Files, which
// is also the default the landing rule replaces).
(function () {
  try {
    var asked = new URLSearchParams(window.location.search).get('view');
    if (asked && /^[a-z0-9_-]+$/.test(asked) && document.querySelector('.activity-bar [data-view="' + asked + '"]')) {
      _view = asked;
      _viewAsked = true;
      window.history.replaceState(null, '', '/');
    }
  } catch (e) { /* the panel opens as usual */ }
})();
let _q = null, _convId = null;
let _watchInterval = null;
let _projects = [], _playbooks = [], _todos = [], _urls = [], _providers = [], _templates = [], _members = [];
let _allData = {};
let _allTags = [];
let _currentProject = null;
let _history = [];
let _userTodos = [];
let _userTodosSummary = { open: 0, done: 0, total: 0 };
let _ideas = [];
let _ideasSummary = { new: 0, in_progress: 0, done: 0, total: 0 };

// ---- HTTP / utils ----
async function fetchJSON(url) {
  const r = await fetch(url);
  if (r.status === 403) {
    // The session token in the cookie no longer matches. Reloading does not
    // help: the page needs a token too, and handing one out to any browser
    // that asks for the page would give the session away. The token is kept
    // between launches, so this only happens if the app was updated under a
    // window that stayed open — and the way out is to reopen the app.
    throw new Error(
      tr('dashboard.session_expired'));
  }
  if (!r.ok) throw new Error(url + ' HTTP ' + r.status);
  return r.json();
}

// ---- CSRF (audit 2026-06-23) ----
// Server issues ops_csrf cookie on login (non-HttpOnly). We must echo it
// back in X-CSRF-Token header on every state-changing request. Easiest:
// monkey-patch window.fetch so every POST/PUT/DELETE to /api/* gets
// the header automatically — no per-callsite changes needed.
const _realFetch = window.fetch.bind(window);
window.fetch = function(input, init) {
  init = init || {};
  const method = (init.method || (typeof input === 'object' && input.method) || 'GET').toUpperCase();
  const isStateChange = method === 'POST' || method === 'PUT' || method === 'DELETE' || method === 'PATCH';
  const url = typeof input === 'string' ? input : input.url;
  const isApi = url && url.indexOf('/api/') === 0;
  if (isStateChange && isApi) {
    const m = document.cookie.match(/(?:^|;\s*)ops_csrf=([^;]+)/);
    if (m) {
      init.headers = Object.assign({}, init.headers || {}, { 'X-CSRF-Token': m[1] });
    }
  }
  return _realFetch(input, init);
};
function esc(s) {
  return (s || '').replace(/[&<>"']/g, c => ({ '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;' }[c]));
}

// The words of the app are in the language the person chose. Before the
// dictionary arrives it returns the key, which is better than a sentence in
// the wrong language.
function tr(key, vars) {
  return window._i18n ? window._i18n.t(key, vars) : key;
}

// The words on the dialog's buttons, in the language of this page.
// confirm.js keeps English as its default -- the product's default copy is
// English -- so a page that ships another language has to pass its own
// labels. The dashboard did not, and the buttons answered in English inside
// a Spanish app (2026-11-15, prompt-minimax-2026-11-15 P1-2).
function _confirmLabels() {
  return { confirm: tr('dashboard.dlg_confirm'), cancel: tr('dashboard.dlg_cancel') };
}
function _promptLabels(opts) {
  return Object.assign({ ok: tr('dashboard.dlg_ok'), cancel: tr('dashboard.dlg_cancel') }, opts || {});
}

// ---- The actions of the markup the panels write ----
// The buttons and the cards the panels write into the page used to carry an
// inline handler (onclick="zoomBy(1.2)"). An inline handler only runs if the
// policy of the page allows 'unsafe-inline' in script-src, and the strict one
// does not: the action is named in a data attribute and this listener runs
// it. It listens on the document because every panel replaces its markup
// when it renders again.
document.addEventListener('click', function (e) {
  var el = e.target && e.target.closest ? e.target.closest('[data-act]') : null;
  if (!el) return;
  var id = parseInt(el.getAttribute('data-id'), 10);
  switch (el.getAttribute('data-act')) {
    case 'zoom-in': zoomBy(1.2); break;
    case 'zoom-out': zoomBy(1 / 1.2); break;
    case 'zoom-fit': fitToScreen(); break;
    case 'new-doc':
      openDocEditor(null, { source: 'manual', path: 'untitled.md', title: 'Untitled' }, el.getAttribute('data-key'));
      break;
    case 'open-doc': openDocByPath(el.getAttribute('data-path'), el.getAttribute('data-key')); break;
    case 'ask-brain': askBrain(); break;
    case 'briefing': loadBriefing(); break;
    case 'export-chat': exportCurrentChat(); break;
    case 'clear-chat': clearChat(); break;
    case 'add-todo': addUserTodo(); break;
    case 'edit-todo': editUserTodo(id); break;
    case 'delete-todo': deleteUserTodo(id); break;
    case 'add-idea': addIdea(); break;
  }
});

// The checkbox of a todo is a change, not a click.
document.addEventListener('change', function (e) {
  var el = e.target && e.target.closest ? e.target.closest('[data-act="toggle-todo"]') : null;
  if (!el) return;
  toggleUserTodo(parseInt(el.getAttribute('data-id'), 10));
});

// ---- Theme ----
// Light or dark follows the system until the person picks one; appearance.js
// keeps that choice and applies it on every page (theme.css reads the class).
function toggleTheme() {
  if (window.clAppearance) { window.clAppearance.toggle(); return; }
  var isDark = document.body.classList.toggle('dark');
  document.body.classList.toggle('light', !isDark);
  try { localStorage.setItem('ops-theme', isDark ? 'dark' : 'light'); } catch(e) {}
}
document.getElementById('theme-toggle').addEventListener('click', toggleTheme);
document.getElementById('sb-theme').addEventListener('click', toggleTheme);
var _sbToggle = document.getElementById('sb-toggle');
if (_sbToggle) _sbToggle.addEventListener('click', toggleSidebar);

// ---- Outline toggle (audit 2026-06-23) ----
// The outline is an inspector: hidden until the person opens it (the toolbar
// button), then remembered in localStorage so it survives reloads.
var _outlineVisible = localStorage.getItem('ops-outline-visible') === '1';
function toggleOutline() {
  _outlineVisible = !_outlineVisible;
  localStorage.setItem('ops-outline-visible', _outlineVisible ? '1' : '0');
  document.getElementById('app').classList.toggle('no-outline', !_outlineVisible);
}
// Apply initial state
document.getElementById('app').classList.toggle('no-outline', !_outlineVisible);
var _outlineToggle = document.getElementById('outline-toggle');
if (_outlineToggle) _outlineToggle.addEventListener('click', toggleOutline);
var _outlineReopen = document.getElementById('outline-reopen');
if (_outlineReopen) _outlineReopen.addEventListener('click', toggleOutline);

// ---- Activity bar pin/unpin (audit 2026-06-23) ----
// Pinned (the default) = the sidebar with every item named, as macOS draws
// one. Unpinned = a narrow rail of section icons whose items open on hover.
// State persists in localStorage. A narrow window (a phone, a window dragged
// thin) shows the rail even when the sidebar is pinned: a pinned sidebar of
// 212 px left the page 178 px of a 390 px screen. The choice is kept, and it
// comes back when the window is wide again.
var _barPinned = localStorage.getItem('ops-bar-pinned') !== '0';
var _barNarrow = window.matchMedia('(max-width: 720px)');
function toggleBarPin() {
  // The button does what it shows, even in a narrow window.
  var bar = document.getElementById('activity-bar');
  _barPinned = !bar.classList.contains('pinned');
  localStorage.setItem('ops-bar-pinned', _barPinned ? '1' : '0');
  bar.classList.toggle('pinned', _barPinned);
}
function applyBarPinned() {
  document.getElementById('activity-bar').classList.toggle('pinned', _barPinned && !_barNarrow.matches);
}
applyBarPinned();
_barNarrow.addEventListener('change', applyBarPinned);
var _barPin = document.getElementById('activity-bar-pin');
if (_barPin) _barPin.addEventListener('click', toggleBarPin);
var _barReopen = document.getElementById('activity-bar-reopen');
if (_barReopen) _barReopen.addEventListener('click', toggleBarPin);

// ---- View switching ----
function setView(name) {
  _view = name;
  _currentProject = null;
  document.querySelectorAll('.activity-bar button[data-view]').forEach(b => b.classList.toggle('active', b.dataset.view === name));
  document.getElementById('back-btn').style.display = 'none';
  renderAlertsBanner();
  renderMain();
  renderOutline();
  // Refresh sidebar to update active states
  renderSidebar();
}

// ---- Alerts banner: shows high-severity anomalies across the top ----
async function renderAlertsBanner() {
  var banner = document.getElementById('alerts-banner');
  try {
    var r = await fetch('/api/anomalies').then(function(x){return x.json();});
    var highSev = (r.anomalies || []).filter(function(a){return a.severity === 'high' || a.severity === 'medium';}).slice(0, 5);
    if (highSev.length === 0) { banner.style.display = 'none'; banner.innerHTML = ''; return; }
    banner.style.display = 'block';
    banner.style.padding = '8px 20px';
    banner.style.background = 'var(--bg-soft)';
    banner.style.borderBottom = '1px solid var(--border)';
    banner.style.fontSize = '13px';
    var t = window._i18n ? window._i18n.t : function(k) { return k; };
    var plural = highSev.length > 1 ? 's' : '';
    var bannerText = t('alerts.banner_count', { count: highSev.length, s: plural });
    banner.innerHTML = '<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">' +
      '<span style="color:var(--red);font-weight:600">' + bannerText + '</span>' +
      highSev.map(function(a) {
        var color = a.severity === 'high' ? 'var(--red)' : 'var(--amber)';
        var sev = a.severity === 'high' ? '🔴' : '🟡';
        return '<span style="background:var(--bg);border:1px solid var(--border);border-radius:4px;padding:3px 8px;color:' + color + '">' + sev + ' ' + esc(a.message || a.kind) + '</span>';
      }).join('') + '</div>';
  } catch (e) { banner.style.display = 'none'; }
}
document.querySelectorAll('.activity-bar button[data-view]').forEach(b => {
  b.addEventListener('click', () => setView(b.dataset.view));
});

function pushHistory(state) {
  _history.push(state);
  if (_history.length > 20) _history.shift();
  document.getElementById('back-btn').style.display = _history.length > 0 ? 'inline-block' : 'none';
}
function goBack() {
  if (_history.length === 0) return;
  _history.pop();
  document.getElementById('back-btn').style.display = _history.length > 0 ? 'inline-block' : 'none';
  if (_history.length === 0) {
    _currentProject = null;
    renderMain();
    renderOutline();
  } else {
    const last = _history[_history.length - 1];
    if (last.type === 'project') {
      _currentProject = last.key;
      renderProject(_currentProject);
    } else {
      renderMain();
    }
  }
}
document.getElementById('back-btn').addEventListener('click', goBack);

// ---- Sidebar tree ----
// A line icon from the sprite in index.html, for the rows of the file list.
function treeIcon(name) {
  return '<svg class="cl-icon icon" aria-hidden="true"><use href="#i-' + name + '"/></svg>';
}

function renderSidebar() {
  var el = document.getElementById('sidebar-tree');
  var html = '';

  // Top-level pseudo-views (like Obsidian's vault sections)
  html += '<div class="sidebar-section">';
  var tdCount = (_userTodosSummary && _userTodosSummary.open) || 0;
  var idCount = (_ideasSummary && (_ideasSummary.new + _ideasSummary.in_progress)) || 0;
  html += '<div class="sidebar-item" data-view="todo">' + treeIcon('approve') + '<span class="label">' + esc(tr('tree.to_do')) + '</span><span class="count">' + tdCount + '</span></div>';
  html += '<div class="sidebar-item" data-view="ideas">' + treeIcon('sparkle') + '<span class="label">' + esc(tr('tree.ideas')) + '</span><span class="count">' + idCount + '</span></div>';
  html += '<div class="sidebar-item" data-view="tasks">' + treeIcon('tasks') + '<span class="label">' + esc(tr('tree.tasks')) + '</span></div>';
  html += '<div class="sidebar-item" data-view="orgchart">' + treeIcon('org') + '<span class="label">' + esc(tr('tree.org')) + '</span></div>';
  html += '<div class="sidebar-item" data-view="hierarchy">' + treeIcon('tree') + '<span class="label">' + esc(tr('tree.hierarchy')) + '</span></div>';
  html += '</div>';

  // Files section
  html += '<div class="sidebar-section">';
  html += '<div class="sidebar-section-title">' + esc(tr('tree.files')) + ' <span class="sb-item count">' + _projects.length + '</span></div>';

  // Top-level files (projects) — Obsidian-like file list
  _projects.forEach(function(p) {
    var icon = treeIcon(p.parent ? 'doc' : 'folder');
    var hasChildren = _projects.some(function(c) { return c.parent === p.key; });
    var childCount = _projects.filter(function(c) { return c.parent === p.key; }).length;
    var activeKey = (_currentProject === p.key) ? ' active' : '';
    html += '<div class="sidebar-item' + activeKey + '" data-key="' + esc(p.key) + '">';
    html += icon;
    html += '<span class="label">' + esc(p.name) + '</span>';
    if (childCount > 0) html += '<span class="pill">' + childCount + '</span>';
    html += '</div>';
  });
  html += '</div>';

  // URLs section
  html += '<div class="sidebar-section">';
  html += '<div class="sidebar-section-title">' + esc(tr('tree.urls')) + ' <span class="sb-item count">' + _urls.length + '</span></div>';
  _urls.forEach(function(u) {
    var dotClass = u.ok ? 'ok' : 'bad';
    html += '<div class="sidebar-item" data-url="' + esc(u.name) + '">';
    html += treeIcon('globe');
    html += '<span class="label">' + esc(u.name) + '</span>';
    html += '<span class="dot ' + dotClass + '"></span>';
    html += '</div>';
  });
  html += '</div>';

  // Tags section
  if (_allTags && _allTags.length) {
    html += '<div class="sidebar-section">';
    html += '<div class="sidebar-section-title">' + esc(tr('tree.tags')) + ' <span class="sb-item count">' + _allTags.length + '</span></div>';
    _allTags.slice(0, 20).forEach(function(t) {
      html += '<div class="sidebar-item" data-tag-name="' + esc(t.tag) + '"><span class="icon">#</span><span class="label">' + esc(t.tag) + '</span><span class="count">' + t.c + '</span></div>';
    });
    html += '</div>';
  }

  // Sources section
  var sources = {};
  _allData.stats && _allData.stats.per_source && _allData.stats.per_source.forEach(function(s) { sources[s.source] = s.c; });
  html += '<div class="sidebar-section">';
  html += '<div class="sidebar-section-title">' + esc(tr('tree.sources')) + '</div>';
  Object.keys(sources).forEach(function(src) {
    html += '<div class="sidebar-item" data-source-name="' + esc(src) + '">' + treeIcon('folder') + '<span class="label">' + esc(src) + '</span><span class="count">' + sources[src] + '</span></div>';
  });
  html += '</div>';

  el.innerHTML = html;

  // Wire click on To do / Ideas pseudo-items
  el.querySelectorAll('.sidebar-item[data-view]').forEach(function(item) {
    item.addEventListener('click', function() {
      setView(item.dataset.view);
    });
  });

  // Wire click on project items
  el.querySelectorAll('.sidebar-item[data-key]').forEach(function(item) {
    item.addEventListener('click', function() {
      var key = item.dataset.key;
      pushHistory({ type: 'project', key: key });
      _currentProject = key;
      renderProject(key);
      renderSidebar(); // refresh active state
    });
  });
  el.querySelectorAll('.sidebar-item[data-url]').forEach(function(item) {
    item.addEventListener('click', function() {
      var name = item.dataset.url;
      var u = _urls.find(function(x) { return x.name === name; });
      if (u && u.url) window.open(u.url, '_blank');
    });
  });
  // Wire click on Sources items -> browse that source
  el.querySelectorAll('.sidebar-item[data-source-name]').forEach(function(item) {
    item.addEventListener('click', function() { renderSourceView(item.dataset.sourceName); });
  });
  // Wire click on Tags items -> browse that tag
  el.querySelectorAll('.sidebar-item[data-tag-name]').forEach(function(item) {
    item.addEventListener('click', function() { renderTagView(item.dataset.tagName); });
  });
}

// Sidebar search
document.getElementById('sidebar-search').addEventListener('input', function(e) {
  var q = e.target.value.toLowerCase();
  document.querySelectorAll('#sidebar-tree .sidebar-item').forEach(function(it) {
    var text = it.textContent.toLowerCase();
    it.style.display = (!q || text.indexOf(q) !== -1) ? 'flex' : 'none';
  });
});

// ---- Render main view ----
function renderMain() {
  // The sidebar marks the view on screen, however it was reached.
  document.querySelectorAll('.activity-bar button[data-view]').forEach(function (b) { b.classList.toggle('active', b.dataset.view === _view); });
  // The toolbar names the view, in the sidebar's words. A view that knows a
  // better title (a project, an agent) sets its own after this; the ones that
  // set none used to leave the previous view's title, or "ConductLoop".
  var navLabel = document.querySelector('.activity-bar [data-view="' + _view + '"] .nav-text');
  if (navLabel) document.getElementById('breadcrumb').innerHTML = '<span>' + esc(navLabel.textContent) + '</span>';
  if (_view === 'now') {
    renderNowView();
  } else if (_view === 'files') {
    if (_currentProject) {
      renderProject(_currentProject);
    } else if (!_projects.length && _allData.stats) {
      renderNotesHome();
    } else {
      renderOrgChart();
    }
  } else if (_view === 'graph') {
    renderGraphView();
  } else if (_view === 'brain') {
    renderBrainView();
  } else if (_view === 'briefing') {
    renderBriefingView();
  } else if (_view === 'activity') {
    renderActivityView();
  } else if (_view === 'todo') {
    renderTodoView();
  } else if (_view === 'ideas') {
    renderIdeasView();
  } else if (_view === 'skills') {
    renderSkillsView();
  } else if (_view === 'calendar') {
    renderCalendarView();
  } else if (_view === 'feed') {
    renderFeedView();
  } else if (_view === 'teams') {
    renderTeamsView();
  } else if (_view === 'tasks') {
    renderTasksView();
  } else if (_view === 'orgchart') {
    renderOrgChartView();
  } else if (_view === 'hierarchy') {
    renderHierarchyView();
  } else if (_view === 'agents') {
    renderAgentsView();
  } else if (_view === 'approvals') {
    renderApprovalsView();
  } else if (_view === 'connections') {
    renderConnectionsView();
  } else if (_view === 'todos') {
    renderCodeTodosView();
  } else if (_view === 'decisions') {
    renderDecisionsView();
  } else if (_view === 'costs') {
    renderCostsView();
  } else if (_view === 'revenue') {
    renderRevenueView();
  } else if (_view === 'ga') {
    renderGaView();
  } else if (_view === 'gsc') {
    renderGscView();
  } else if (_view === 'sentry') {
    renderSentryView();
  } else if (_view === 'github') {
    renderGithubView();
  } else if (_view === 'voice') {
    renderVoiceView();
  } else if (_view === 'templates') {
    renderTemplatesView();
  }
}

function renderOutline() {
  var html = '<div class="outline-section"><div class="outline-section-title">' + esc(tr('common.outline')) + '</div>';
  if (_currentProject) {
    var p = _projects.find(function(x) { return x.key === _currentProject; });
    if (p) {
      html += '<div class="outline-item h1">' + esc(p.name) + '</div>';
      var children = _projects.filter(function(c) { return c.parent === p.key; });
      if (children.length) {
        html += '<div class="outline-item h2" style="margin-top:6px;color:var(--muted)">' + esc(tr('common.sub_products')) + '</div>';
        children.forEach(function(c) {
          html += '<div class="outline-item h2" data-key="' + esc(c.key) + '">↳ ' + esc(c.name) + '</div>';
        });
      }
      var pb = _playbooks.find(function(x) { return x.project_key === p.key; });
      if (pb) {
        html += '<div class="outline-item h2" style="margin-top:6px">' + esc(tr('common.playbook')) + esc(pb.phase || '—') + '</div>';
      }
    }
  } else {
    html += '<div class="outline-item h1">ConductLoop</div>';
    html += '<div class="outline-item h2">' + esc(tr('common.projects_count', { n: _projects.length })) + '</div>';
    html += '<div class="outline-item h2">' + esc(tr('common.urls_ok', { n: _urls.filter(function(u){return u.ok;}).length, m: _urls.length })) + '</div>';
  }
  html += '</div>';
  document.getElementById('outline-content').innerHTML = html;

  // Wire outline click
  document.querySelectorAll('#outline-content .outline-item[data-key]').forEach(function(item) {
    item.addEventListener('click', function() {
      var key = item.dataset.key;
      _currentProject = key;
      pushHistory({ type: 'project', key: key });
      renderProject(key);
      renderSidebar();
    });
  });
}

// ---- Org chart (graph view) ----
let _zoom = 0.85, _panX = 0, _panY = 0, _isDragging = false, _dragStart = null;
const NODE_W = 200, NODE_H = 80, COLS = 4, GAP_X = 80, GAP_Y = 120, CANVAS_W = 1400, CANVAS_H = 1200;

function applyTransform() {
  var c = document.getElementById('canvas');
  if (c) c.style.transform = 'translate(' + _panX + 'px,' + _panY + 'px) scale(' + _zoom + ')';
  var el = document.getElementById('zoom-level');
  if (el) el.textContent = Math.round(_zoom * 100) + '%';
}
function zoomBy(f) { zoomAt(f, document.getElementById('canvas-wrap').clientWidth/2, document.getElementById('canvas-wrap').clientHeight/2); }
function zoomAt(f, cx, cy) {
  var nz = Math.max(0.25, Math.min(3, _zoom * f));
  if (nz === _zoom) return;
  _panX = cx - (cx - _panX) * (nz / _zoom);
  _panY = cy - (cy - _panY) * (nz / _zoom);
  _zoom = nz;
  applyTransform();
}
function fitToScreen() {
  // Actually fit: the old code hardcoded 0.7 and a fixed pan, so on a narrow
  // window the graph overflowed to the right and the lower rows were cut off
  // (2026-10-23). Fit by width only — the area scrolls vertically, so
  // shrinking to the visible height would make the cards unreadable.
  var wrap = document.getElementById('canvas-wrap');
  var w = (wrap && wrap.clientWidth) || CANVAS_W;
  var scale = Math.min(w / CANVAS_W, 1);
  _zoom = Math.max(0.35, Math.round(scale * 100) / 100);
  _panX = Math.max(0, Math.round((w - CANVAS_W * _zoom) / 2));
  _panY = 0;
  applyTransform();
}
function initCanvasInteractions() {
  var wrap = document.getElementById('canvas-wrap');
  if (!wrap) return;
  wrap.addEventListener('wheel', function(e) {
    e.preventDefault();
    var rect = wrap.getBoundingClientRect();
    var cx = e.clientX - rect.left, cy = e.clientY - rect.top;
    zoomAt(e.deltaY < 0 ? 1.1 : 1/1.1, cx, cy);
  }, { passive: false });
  wrap.addEventListener('mousedown', function(e) {
    if (e.target.closest('.node') || e.target.closest('.node-subitem')) return;
    _isDragging = true; _dragStart = { x: e.clientX - _panX, y: e.clientY - _panY };
    wrap.classList.add('dragging');
  });
  document.addEventListener('mousemove', function(e) {
    if (!_isDragging) return;
    _panX = e.clientX - _dragStart.x; _panY = e.clientY - _dragStart.y;
    applyTransform();
  });
  document.addEventListener('mouseup', function() {
    _isDragging = false; var w = document.getElementById('canvas-wrap');
    if (w) w.classList.remove('dragging');
  });
}

// ---- Home without projects: the notes ----
// The project registry ships empty, so on a fresh install the project graph is
// an empty canvas and search hides behind ⌘P. Show what someone who has just
// pointed the app at their notes can do with them: search, open, ask.
// Built with the DOM (no inline style or handlers: see test_csp_static).
function renderNotesHome() {
  var main = document.getElementById('main-content');
  document.getElementById('breadcrumb').innerHTML = '<span>' + esc(tr('dashboard.your_notes')) + '</span>';
  var total = (_allData.stats && _allData.stats.total) || 0;
  var existing = main.querySelector('.notes-home');
  if (existing && _notesHomeRefresh) {  // a watch refresh: keep the fields, reload the list
    existing.querySelector('.nh-count').textContent = notesHomeCount(total);
    var choose = existing.querySelector('.nh-sub a');
    if (total && choose) choose.remove();
    _notesHomeRefresh();
    return;
  }
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text) n.textContent = text;
    return n;
  }
  function link(href, text) { var a = el('a', '', text); a.href = href; return a; }

  var wrap = el('div', 'notes-home');
  wrap.appendChild(el('h1', '', tr('dashboard.your_notes')));
  var sub = el('p', 'nh-sub');
  sub.appendChild(el('span', 'nh-count', notesHomeCount(total)));
  if (!total) {
    sub.appendChild(document.createTextNode(' '));
    sub.appendChild(link('/setup', tr('dashboard.choose_notes_folder')));
  }
  wrap.appendChild(sub);

  var ask = el('form', 'nh-ask');
  var askIn = el('input');
  askIn.type = 'text';
  askIn.placeholder = tr('dashboard.ask_about_notes_ph');
  askIn.setAttribute('aria-label', tr('dashboard.ask_about_notes'));
  ask.appendChild(askIn);
  ask.appendChild(el('button', '', tr('dashboard.ask')));
  ask.addEventListener('submit', function(e) {
    e.preventDefault();
    var q = askIn.value.trim();
    window.location.href = '/chat?agent=brain' + (q ? '&q=' + encodeURIComponent(q) : '');
  });
  wrap.appendChild(ask);
  var hasKey = _providers.some(function(p) { return p.available && p.name !== 'mock'; });
  if (!hasKey) {
    var hint = el('p', 'nh-hint', tr('dashboard.no_ai_key_hint'));
    hint.appendChild(link('/credentials', tr('dashboard.add_a_key')));
    hint.appendChild(document.createTextNode('.'));
    wrap.appendChild(hint);
  }

  var search = el('input', 'nh-search');
  search.type = 'search';
  search.placeholder = tr('dashboard.search_your_notes_ph');
  search.setAttribute('aria-label', tr('dashboard.search_your_notes'));
  wrap.appendChild(search);
  var heading = el('h2', '', tr('dashboard.recent'));
  wrap.appendChild(heading);
  var list = el('ul', 'nh-list');
  wrap.appendChild(list);
  main.innerHTML = '';
  main.appendChild(wrap);

  function show(rows, empty) {
    list.innerHTML = '';
    if (!rows || !rows.length) { list.appendChild(el('li', 'nh-empty', empty)); return; }
    rows.forEach(function(r) {
      var li = el('li');
      var a = link('/note/' + encodeURIComponent(r.id), r.title || String(r.path || '').split('/').pop());
      li.appendChild(a);
      // content_snip has the words around the match; excerpt is a few words only.
      var excerpt = String(r.content_snip || r.excerpt || '').replace(/\s+/g, ' ').trim();
      if (excerpt) li.appendChild(el('span', 'nh-excerpt', excerpt.slice(0, 160)));
      list.appendChild(li);
    });
  }
  function recent() {
    fetchJSON('/api/find/recent?n=12').then(function(rows) {
      if (search.value.trim()) return;
      heading.textContent = tr('dashboard.recent');
      show(rows, tr('dashboard.nothing_indexed'));
    }).catch(function() {});
  }
  function find(q) {
    fetchJSON('/api/find?q=' + encodeURIComponent(q) + '&n=15').then(function(rows) {
      if (search.value.trim() !== q) return;
      heading.textContent = tr('dashboard.results');
      show(rows, tr('dashboard.no_note_matches', { q: q }));
    }).catch(function() {});
  }
  function refresh() {
    var q = search.value.trim();
    if (q) find(q); else recent();
  }
  var timer = null;
  search.addEventListener('input', function() {
    clearTimeout(timer);
    timer = setTimeout(refresh, search.value.trim() ? 150 : 0);
  });
  _notesHomeRefresh = refresh;
  refresh();
}
var _notesHomeRefresh = null;

function notesHomeCount(total) {
  if (!total) return tr('dashboard.no_notes_indexed');
  var key = total === 1 ? 'dashboard.notes_indexed_one' : 'dashboard.notes_indexed_many';
  return tr(key, { n: total.toLocaleString() });
}

function renderOrgChart() {
  var main = document.getElementById('main-content');
  document.getElementById('breadcrumb').innerHTML = '<span>' + esc(tr(_view === 'graph' ? 'sidebar.graph' : 'sidebar.files')) + '</span>';
  main.innerHTML = '<div class="canvas-wrap" id="canvas-wrap"><div class="canvas" id="canvas"><svg class="lines" id="lines" xmlns="http://www.w3.org/2000/svg"></svg></div><div class="zoom-controls"><button data-act="zoom-in">+</button><span class="zoom-level" id="zoom-level">100%</span><button data-act="zoom-out">−</button><button data-act="zoom-fit">' + esc(tr('dashboard.fit')) + '</button></div></div>';
  var canvas = document.getElementById('canvas');
  var svg = document.getElementById('lines');
  svg.setAttribute('width', CANVAS_W); svg.setAttribute('height', CANVAS_H); svg.setAttribute('viewBox', '0 0 ' + CANVAS_W + ' ' + CANVAS_H);
  // The canvas box has to be as tall as the graph: the nodes are absolutely
  // positioned inside it, and .main-content scrolls, so a short canvas hid
  // the lower rows of the grid (2026-10-23).
  canvas.style.width = CANVAS_W + 'px';
  canvas.style.height = CANVAS_H + 'px';

  var rootX = CANVAS_W / 2 - 90, rootY = 20;
  var root = makeNode('root', '<span class="em">' + esc(tr('tree.your_projects')) + '</span><span class="badge">— ' + esc(tr('tree.second_brain')) + '</span>', rootX, rootY, 180, 60, 'root');
  root.addEventListener('click', function() { setView('files'); });
  canvas.appendChild(root);

  var projectW = 200, projectH = 80;
  var projGapX = (CANVAS_W - COLS * projectW) / (COLS + 1);
  var startY = rootY + 60 + 100;
  var projPositions = [];

  _projects.forEach(function(p, i) {
    var col = i % COLS, row = Math.floor(i / COLS);
    var x = projGapX + col * (projectW + projGapX);
    var y = startY + row * (projectH + GAP_Y);
    var urlIcon = p.all_urls_ok === true ? '<span class="pill ok">' + esc(tr('dashboard.url_up')) + '</span>' : p.all_urls_ok === false ? '<span class="pill bad">' + esc(tr('dashboard.url_down')) + '</span>' : '<span class="pill muted">—</span>';
    var pb = _playbooks.find(function(x) { return x.project_key === p.key; });
    var phase = pb ? (pb.phase || '—') : '—';
    var children = _projects.filter(function(c) { return c.parent === p.key; });
    var childBadge = children.length > 0 ? '<span class="pill phase">' + esc(tr('dashboard.sub_count', { n: children.length })) + '</span>' : '';
    var html = '<div class="node-title">' + esc(p.name) + '</div><div class="node-sub"><span class="pill phase">' + esc(phase) + '</span>' + childBadge + urlIcon + '<span style="color:var(--muted)">·</span><span style="color:var(--muted)">' + esc(tr('dashboard.mentions_count', { n: p.mention_count || 0 })) + '</span></div>';
    var node = makeNode('project-' + p.key, html, x, y, projectW, projectH, 'project');
    if (children.length > 0) node.classList.add('parent');
    node.dataset.key = p.key;
    node.addEventListener('click', function(e) {
      e.stopPropagation();
      pushHistory({ type: 'project', key: p.key });
      _currentProject = p.key;
      renderProject(p.key);
      renderSidebar();
    });
    canvas.appendChild(node);
    projPositions.push({ key: p.key, x: x, y: y, w: projectW, h: projectH });
  });

  var paths = '';
  var rootCx = rootX + 90, rootBottom = rootY + 60;
  projPositions.forEach(function(pp) {
    var px = pp.x + pp.w / 2, py = pp.y;
    paths += '<path d="M ' + rootCx + ' ' + rootBottom + ' C ' + rootCx + ' ' + (rootBottom + 40) + ', ' + px + ' ' + (py - 40) + ', ' + px + ' ' + py + '" stroke="#94a3b8" stroke-width="1.5" fill="none" />';
  });
  // Parent-child links
  projPositions.forEach(function(pp) {
    var p = _projects.find(function(x) { return x.key === pp.key; });
    if (!p || !p.parent) return;
    var parentPos = projPositions.find(function(x) { return x.key === p.parent; });
    if (!parentPos) return;
    var px1 = pp.x + pp.w / 2, py1 = pp.y, px2 = parentPos.x + parentPos.w / 2, py2 = parentPos.y + parentPos.h;
    paths += '<path d="M ' + px1 + ' ' + py1 + ' C ' + px1 + ' ' + (py1 - 30) + ', ' + px2 + ' ' + (py2 + 30) + ', ' + px2 + ' ' + py2 + '" stroke="#2563eb" stroke-width="1.5" stroke-dasharray="5,3" fill="none" opacity="0.6" />';
  });
  svg.innerHTML = paths;
  initCanvasInteractions();
  fitToScreen();
}

function makeNode(id, html, x, y, w, h, type) {
  var el = document.createElement('div');
  el.id = id; el.className = 'node ' + (type || '');
  el.style.left = x + 'px'; el.style.top = y + 'px';
  el.style.width = w + 'px'; el.style.minHeight = h + 'px';
  el.innerHTML = html;
  return el;
}

// ---- Project view (file detail) ----
// ---- Markdown renderer (no library) ----
function renderMarkdown(md) {
  if (!md) return '';
  var html = esc(md);
  // Code blocks first (fenced) so we don't process their content
  var codeBlocks = [];
  html = html.replace(/```(\w*)\n([\s\S]*?)```/g, function(m, lang, code) {
    var i = codeBlocks.length;
    codeBlocks.push('<pre><code class="lang-' + esc(lang) + '">' + code + '</code></pre>');
    return '\x00CB' + i + '\x00';
  });
  // Headers
  html = html.replace(/^###### (.*$)/gim, '<h6>$1</h6>')
             .replace(/^##### (.*$)/gim, '<h5>$1</h5>')
             .replace(/^#### (.*$)/gim, '<h4>$1</h4>')
             .replace(/^### (.*$)/gim, '<h3>$1</h3>')
             .replace(/^## (.*$)/gim, '<h2>$1</h2>')
             .replace(/^# (.*$)/gim, '<h1>$1</h1>');
  // Bold / italic / code
  html = html.replace(/\*\*\*(.+?)\*\*\*/g, '<strong><em>$1</em></strong>')
             .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
             .replace(/(?<!\*)\*(?!\*)(.+?)\*(?!\*)/g, '<em>$1</em>')
             .replace(/`([^`]+)`/g, '<code>$1</code>');
  // Links and images
  html = html.replace(/!\[([^\]]*)\]\(([^)]+)\)/g, '<img alt="$1" src="$2">')
             .replace(/\[([^\]]+)\]\(([^)]+)\)/g, '<a href="$2">$1</a>');
  // Wikilinks [[X]] and [[X|Y]]
  html = html.replace(/\[\[([^\]|]+)\|([^\]]+)\]\]/g, '<a class="wikilink" href="#">$2</a>')
             .replace(/\[\[([^\]]+)\]\]/g, '<a class="wikilink" href="#">$1</a>');
  // Tags #foo (word chars only, not in URL)
  html = html.replace(/(^|\s)#([a-zA-Z][a-zA-Z0-9_\-/.]*)/g, '$1<span class="tag">#$2</span>');
  // Blockquotes
  html = html.replace(/^&gt; ?(.*)$/gim, '<blockquote>$1</blockquote>');
  // Unordered lists
  html = html.replace(/(^|\n)((?:[-*+] .+\n?)+)/g, function(m, p, list) {
    var items = list.trim().split('\n').map(function(l) { return '<li>' + l.replace(/^[-*+] /, '') + '</li>'; }).join('');
    return p + '<ul>' + items + '</ul>';
  });
  // Numbered lists
  html = html.replace(/(^|\n)((?:\d+\. .+\n?)+)/g, function(m, p, list) {
    var items = list.trim().split('\n').map(function(l) { return '<li>' + l.replace(/^\d+\. /, '') + '</li>'; }).join('');
    return p + '<ol>' + items + '</ol>';
  });
  // Restore code blocks
  html = html.replace(/\x00CB(\d+)\x00/g, function(m, i) { return codeBlocks[parseInt(i)]; });
  // Paragraphs: double newlines
  html = html.replace(/\n\n+/g, '</p><p>');
  html = '<p>' + html + '</p>';
  // Clean up empty <p></p>
  html = html.replace(/<p>\s*<\/p>/g, '');
  // Single \n → <br>
  html = html.replace(/\n/g, '<br>');
  return html;
}

async function renderDocView(path) {
  var main = document.getElementById('main-content');
  document.getElementById('breadcrumb').innerHTML = '<span>' + esc(tr('tree.files')) + '</span> <span class="sep">/</span> <span class="current">' + esc(path.split('/').slice(-2).join('/')) + '</span>';
  main.innerHTML = '<div class="empty-state">' + esc(tr('common.loading_tree')) + '</div>';
  try {
    // Exact path first (web clips are stored under their URL, often with no
    // basename); then the historic basename search.
    var rows = await fetchJSON('/api/find?path=' + encodeURIComponent(path));
    if (!rows.length && path.split('/').pop()) {
      rows = await fetchJSON('/api/find?q=' + encodeURIComponent(path.split('/').pop()) + '&n=20');
    }
    var doc = rows.find(function(r) { return r.path === path; }) || rows[0];
    if (!doc) {
      main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.document_not_found')) + '</div>';
      return;
    }
    // Get full content via /api/docs/<id>
    var id = doc.id || doc.source;
    // We don't have a /api/docs/<id>, so use the excerpt from search
    var html = '<div class="md-view">';
    html += '<h1>' + esc(doc.title || doc.path.split('/').pop()) + '</h1>';
    html += '<div class="meta-row"><span><span class="k">' + esc(tr('dashboard.source_label')) + '</span> <span class="v">' + esc(doc.source) + '</span></span>';
    html += '<span><span class="k">' + esc(tr('dashboard.path_label')) + '</span> <span class="v mono" style="font-size:11px">' + esc(doc.path) + '</span></span>';
    if (doc.metadata) {
      try {
        var meta = JSON.parse(doc.metadata);
        if (meta.tags && meta.tags.length) {
          html += '<span><span class="k">' + esc(tr('dashboard.tags_label')) + '</span> ' + meta.tags.map(function(t){ return '<span class="tag">' + esc(t) + '</span>'; }).join(' ') + '</span>';
        }
        if (meta.wikilinks && meta.wikilinks.length) {
          html += '<span><span class="k">' + esc(tr('dashboard.links_label')) + '</span> ' + meta.wikilinks.slice(0, 5).map(function(w){ return '<a class="wikilink" href="#">' + esc(w) + '</a>'; }).join(', ') + '</span>';
        }
      } catch (e) {}
    }
    html += '</div>';
    html += '<div style="margin-top:20px">' + renderMarkdown(doc.excerpt || doc.path) + '</div>';
    // Backlinks (search for docs that mention this title)
    html += '<h2 style="margin-top:40px">' + esc(tr('dashboard.backlinks')) + '</h2>';
    html += '<div id="backlinks-area">' + esc(tr('dashboard.searching')) + '</div>';
    html += '</div>';
    main.innerHTML = html;
    renderOutline();
    // Load backlinks async
    setTimeout(async function() {
      try {
        var bl = await fetchJSON('/api/find?q=' + encodeURIComponent((doc.title || '').slice(0, 30)) + '&n=20');
        var realBl = bl.filter(function(r) { return r.id !== doc.id && r.path !== doc.path; });
        var area = document.getElementById('backlinks-area');
        if (!area) return;
        if (!realBl.length) { area.innerHTML = '<div style="color:var(--muted);font-size:13px">' + esc(tr('dashboard.no_backlinks')) + '</div>'; return; }
        area.innerHTML = '<div style="display:grid;gap:6px">' + realBl.slice(0, 10).map(function(r) {
          return '<div class="backlink-card" data-doc-path="' + esc(r.path) + '" style="background:var(--bg);border:1px solid var(--border);border-radius:6px;padding:8px 12px;cursor:pointer">'
            + '<div style="font-size:13px;color:var(--ink);font-weight:500">' + esc(r.title || r.path.split('/').pop()) + '</div>'
            + '<div style="font-size:11px;color:var(--muted);font-family:SF Mono,monospace;margin-top:2px">' + esc(r.path) + '</div>'
            + '</div>';
        }).join('') + '</div>';
        // Wire click on backlink cards
        area.querySelectorAll('.backlink-card').forEach(function(el) {
          el.addEventListener('click', function() { renderDocView(el.dataset.docPath); });
        });
      } catch (e) {}
    }, 100);
  } catch (e) {
    main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.error_prefix')) + esc(e.message) + '</div>';
  }
}

// ---- Graph view (real) ----
async function renderGraphView() {
  var main = document.getElementById('main-content');
  document.getElementById('breadcrumb').innerHTML = '<span>' + esc(tr('sidebar.graph')) + '</span>';
  main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.loading_graph')) + '</div>';
  try {
    var data = await fetchJSON('/api/graph?limit=200');
    if (!data.nodes.length) {
      main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.no_graph_data')) + '</div>';
      return;
    }
    var nodesById = {};
    data.nodes.forEach(function(n) { nodesById[n.id] = n; });
    // Group by project (for projects that have parent, draw as child of parent)
    var byProject = {};
    // Every node the server sends is a note (Obsidian, or the sample notes
    // a new install explores): it filtered them already.
    var docNodes = data.nodes.slice();
    data.edges.forEach(function(e) {
      if (e.to_project) {
        byProject[e.to_project] = byProject[e.to_project] || [];
        if (nodesById[e.from]) byProject[e.to_project].push(nodesById[e.from]);
      }
    });
    // Render: project hubs + docs around them
    var html = '<div class="md-view">';
    html += '<h1>' + esc(tr('sidebar.graph')) + ' <span style="color:var(--muted);font-weight:400;font-size:14px">' + esc(tr('dashboard.graph_stats', { docs: data.nodes.length, relationships: data.edges.length })) + '</span></h1>';
    html += '<p style="color:var(--muted);font-size:13px;margin-bottom:16px">' + esc(tr('dashboard.graph_explainer')) + '</p>';
    // The drawing scales to the column (viewBox): at a fixed 1200 px only a
    // corner of it fitted and the notes were off screen.
    html += '<div class="graph-wrap">';
    html += '<svg id="graph-svg" class="graph-svg" viewBox="0 0 1200 700" preserveAspectRatio="xMidYMid meet">';
    // Project hubs
    var projects = Object.keys(byProject);
    var cx = 600, cy = 350;
    var projectPositions = {};
    projects.forEach(function(p, i) {
      var angle = (i / projects.length) * Math.PI * 2 - Math.PI / 2;
      var r = 220;
      var x = cx + Math.cos(angle) * r;
      var y = cy + Math.sin(angle) * r;
      projectPositions[p] = { x: x, y: y };
      html += '<circle class="g-hub" cx="' + x + '" cy="' + y + '" r="20" />';
      html += '<text class="g-label" x="' + x + '" y="' + (y + 40) + '" text-anchor="middle">' + esc(p) + '</text>';
    });
    // Doc nodes (around their project)
    docNodes.slice(0, 60).forEach(function(doc, i) {
      // Find which project it belongs to
      var proj = null;
      data.edges.forEach(function(e) { if (e.from === doc.id && e.to_project) proj = e.to_project; });
      if (!proj || !projectPositions[proj]) {
        // Place at random orbit
        var a = (i / 60) * Math.PI * 2;
        var x = cx + Math.cos(a) * 350;
        var y = cy + Math.sin(a) * 280;
        html += '<circle class="g-doc is-loose" cx="' + x + '" cy="' + y + '" r="5" />';
        return;
      }
      // Distribute around the project
      var docs = byProject[proj] || [];
      var idx = docs.indexOf(doc);
      if (idx === -1) idx = i;
      var total = Math.max(docs.length, 1);
      var a = (idx / Math.max(total, 6)) * Math.PI * 2;
      var pr = 60;
      var x = projectPositions[proj].x + Math.cos(a) * pr;
      var y = projectPositions[proj].y + Math.sin(a) * pr;
      // Edge to project
      html += '<line class="g-edge" x1="' + x + '" y1="' + y + '" x2="' + projectPositions[proj].x + '" y2="' + projectPositions[proj].y + '" />';
      html += '<circle class="g-doc" cx="' + x + '" cy="' + y + '" r="5" />';
    });
    html += '</svg></div></div>';
    main.innerHTML = html;
    renderOutline();
  } catch (e) {
    main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.error_prefix')) + esc(e.message) + '</div>';
  }
}

async function renderTagView(tag) {
  var main = document.getElementById('main-content');
  document.getElementById('breadcrumb').innerHTML = '<span>' + esc(tr('tree.tags')) + '</span> <span class="sep">/</span> <span class="current">#' + esc(tag) + '</span>';
  main.innerHTML = '<div class="empty-state">' + esc(tr('common.loading_tree')) + '</div>';
  try {
    var rows = await fetchJSON('/api/tags/by/' + encodeURIComponent(tag));
    var html = '<div class="md-view">';
    html += '<h1>#' + esc(tag) + ' <span style="color:var(--muted);font-weight:400;font-size:14px">' + esc(tr('dashboard.docs_count', { n: rows.length })) + '</span></h1>';
    if (!rows.length) { html += '<p style="color:var(--muted)">' + esc(tr('dashboard.no_docs_with_tag')) + '</p>'; main.innerHTML = html + '</div>'; return; }
    html += '<div style="display:grid;gap:6px">';
    rows.slice(0, 50).forEach(function(r) {
      html += '<div class="tag-doc" data-doc-path="' + esc(r.path) + '" style="background:var(--bg);border:1px solid var(--border);border-radius:6px;padding:8px 12px;cursor:pointer">';
      html += '<div style="font-size:13px;font-weight:500;color:var(--ink)">' + esc(r.title || r.path.split('/').pop()) + '</div>';
      html += '<div style="font-size:11px;color:var(--muted);font-family:SF Mono,monospace;margin-top:2px;word-break:break-all">' + esc(r.path) + '</div>';
      html += '</div>';
    });
    html += '</div></div>';
    main.innerHTML = html;
    renderOutline();
    main.querySelectorAll('.tag-doc').forEach(function(el) {
      el.addEventListener('click', function() { renderDocView(el.dataset.docPath); });
    });
  } catch (e) {
    main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.error_prefix')) + esc(e.message) + '</div>';
  }
}

async function renderSourceView(sourceName) {
  var main = document.getElementById('main-content');
  document.getElementById('breadcrumb').innerHTML = '<span>' + esc(tr('tree.files')) + '</span> <span class="sep">/</span> <span class="current">' + esc(sourceName) + '</span>';
  main.innerHTML = '<div class="empty-state">' + esc(tr('common.loading_tree')) + '</div>';
  try {
    var rows = await fetchJSON('/api/find?q=' + encodeURIComponent(sourceName) + '&n=80');
    // Filter to only that source
    var filtered = rows.filter(function(r) { return r.source === sourceName; });
    var html = '<div class="md-view">';
    html += '<h1>' + esc(sourceName) + ' <span style="color:var(--muted);font-weight:400;font-size:14px">' + esc(tr('dashboard.docs_count', { n: filtered.length })) + '</span></h1>';
    if (filtered.length === 0) {
      html += '<p style="color:var(--muted)">' + esc(tr('dashboard.no_docs_in_source')) + '</p>';
    } else {
      html += '<div style="display:grid;gap:6px">';
      filtered.slice(0, 100).forEach(function(r) {
        html += '<div class="source-doc" data-doc-path="' + esc(r.path) + '" style="background:var(--bg);border:1px solid var(--border);border-radius:6px;padding:8px 12px;cursor:pointer">';
        html += '<div style="font-size:13px;font-weight:500;color:var(--ink)">' + esc(r.title || r.path.split('/').pop()) + '</div>';
        html += '<div style="font-size:11px;color:var(--muted);font-family:SF Mono,monospace;margin-top:2px;word-break:break-all">' + esc(r.path) + '</div>';
        if (r.excerpt) html += '<div style="font-size:12px;color:var(--ink-soft);margin-top:4px">' + esc(r.excerpt.slice(0, 200)) + '</div>';
        html += '</div>';
      });
      html += '</div>';
    }
    html += '</div>';
    main.innerHTML = html;
    renderOutline();
    // Wire click
    main.querySelectorAll('.source-doc').forEach(function(el) {
      el.addEventListener('click', function() { renderDocView(el.dataset.docPath); });
    });
  } catch (e) {
    main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.error_prefix')) + esc(e.message) + '</div>';
  }
}

// ---- Doc editor (manual editing of indexed documents) ----
// Two entry points:
// - openDocByPath(path, projectKey): resolve path -> doc_id, then open editor
// - openDocEditor(doc, fallbackMeta, projectKey): open editor for an existing
//   doc or create a new one (doc === null)
async function openDocByPath(path, projectKey) {
  try {
    var d = await fetchJSON('/api/project?name=' + encodeURIComponent(projectKey));
    var doc = (d.docs || []).find(function(x) { return x.path === path; });
    if (!doc) {
      // Document not indexed yet — create a new one at this path under the project
      openDocEditor(null, { source: 'manual', path: path, title: path.split('/').pop() }, projectKey);
      return;
    }
    openDocEditor(doc, doc, projectKey);
  } catch (e) {
    notify(tr('dashboard.failed_open_doc') + e.message);
  }
}

async function openDocEditor(doc, fallbackMeta, projectKey) {
  // Fetch full content. For an existing doc we have doc.id; for new docs we
  // need to create it server-side first so we get an id, then open the editor.
  var docId = doc && doc.id;
  var title = (doc && doc.title) || (fallbackMeta && fallbackMeta.title) || tr('dashboard.untitled');
  var path = (doc && doc.path) || (fallbackMeta && fallbackMeta.path) || 'untitled.md';
  var source = (doc && doc.source) || (fallbackMeta && fallbackMeta.source) || 'manual';
  if (!docId) {
    try {
      var r = await fetch('/api/docs/create', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ source: source, path: path, title: title, content: '' }),
      });
      var j = await r.json();
      if (!r.ok || !j.ok) {
        notify(tr('dashboard.failed_create_doc') + (j.error || r.status));
        return;
      }
      docId = j.id;
    } catch (e) {
      notify(tr('dashboard.failed_create_doc') + e.message);
      return;
    }
  }
  var content = '';
  if (docId) {
    try {
      var rr = await fetch('/api/notes/' + docId);
      if (rr.ok) {
        var jj = await rr.json();
        content = (jj.document && jj.document.content) || '';
        title = (jj.document && jj.document.title) || title;
      }
    } catch (e) { /* ignore — we'll open with empty content */ }
  }
  showDocEditorModal(docId, title, path, source, content, projectKey);
}

function showDocEditorModal(docId, title, path, source, content, projectKey) {
  // Remove any existing modal
  var old = document.getElementById('doc-editor-modal');
  if (old) old.remove();

  var overlay = document.createElement('div');
  overlay.id = 'doc-editor-modal';
  overlay.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.6);z-index:9999;display:flex;align-items:center;justify-content:center;backdrop-filter:blur(4px)';
  overlay.innerHTML = ''
    + '<div style="background:var(--panel,#111a2e);border:1px solid var(--border,#1f2937);border-radius:10px;width:min(900px,92vw);max-height:88vh;display:flex;flex-direction:column;box-shadow:0 24px 48px rgba(0,0,0,0.5)">'
    +   '<div style="padding:14px 18px;border-bottom:1px solid var(--border,#1f2937);display:flex;align-items:center;gap:10px">'
    +     '<input id="doc-edit-title" value="' + esc(title) + '" placeholder="' + esc(tr('dashboard.title_ph')) + '" style="flex:1;background:var(--bg,#0a0e1a);color:white;border:1px solid var(--border);border-radius:6px;padding:6px 10px;font-size:14px">'
    +     '<input id="doc-edit-path" value="' + esc(path) + '" placeholder="path/to/file.md" style="flex:2;background:var(--bg,#0a0e1a);color:var(--muted,#8b95a8);border:1px solid var(--border);border-radius:6px;padding:6px 10px;font-size:11px;font-family:monospace;margin-left:6px">'
    +     '<span style="font-size:11px;color:var(--muted)">[' + esc(source) + ']</span>'
    +     '<button id="doc-edit-close" title="' + esc(tr('dashboard.close_title')) + '" style="background:transparent;color:var(--muted);border:0;font-size:18px;cursor:pointer;margin-left:6px">×</button>'
    +   '</div>'
    +   '<textarea id="doc-edit-content" placeholder="' + esc(tr('dashboard.write_here_ph')) + '" style="flex:1;min-height:300px;background:var(--bg,#0a0e1a);color:white;border:0;border-radius:0;padding:14px 18px;font-family:monospace;font-size:12px;line-height:1.55;resize:none;outline:none">' + esc(content) + '</textarea>'
    +   '<div style="padding:12px 18px;border-top:1px solid var(--border,#1f2937);display:flex;justify-content:space-between;align-items:center;gap:8px">'
    +     '<div>'
    +       '<button id="doc-edit-delete" style="background:transparent;color:#ef4444;border:1px solid rgba(239,68,68,0.3);padding:6px 12px;border-radius:6px;cursor:pointer;font-size:12px">' + esc(tr('common.delete')) + '</button>'
    +     '</div>'
    +     '<div style="display:flex;gap:8px">'
    +       '<span id="doc-edit-status" style="font-size:11px;color:var(--muted);align-self:center;margin-right:8px"></span>'
    +       '<button id="doc-edit-save" style="background:var(--blue,#2962ff);color:white;border:0;padding:6px 18px;border-radius:6px;cursor:pointer;font-size:13px;font-weight:500">' + esc(tr('common.save')) + '</button>'
    +     '</div>'
    +   '</div>'
    + '</div>';
  document.body.appendChild(overlay);

  // Wire actions
  function close() { overlay.remove(); }
  overlay.addEventListener('click', function(e) { if (e.target === overlay) close(); });
  document.getElementById('doc-edit-close').addEventListener('click', close);
  document.getElementById('doc-edit-save').addEventListener('click', async function() {
    var btn = document.getElementById('doc-edit-save');
    var newTitle = document.getElementById('doc-edit-title').value.trim() || tr('dashboard.untitled');
    var newPath = document.getElementById('doc-edit-path').value.trim() || path;
    var newContent = document.getElementById('doc-edit-content').value;
    var status = document.getElementById('doc-edit-status');
    btn.disabled = true; btn.style.opacity = '0.5';
    status.textContent = tr('dashboard.saving');
    try {
      // Rename (title + path)
      var r1 = await fetch('/api/docs/rename', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ doc_id: docId, title: newTitle, path: newPath }),
      });
      if (!r1.ok) {
        var j1 = await r1.json().catch(function() { return {}; });
        status.textContent = tr('dashboard.rename_failed') + (j1.error || r1.status);
        btn.disabled = false; btn.style.opacity = '1';
        return;
      }
      // Save content
      var r2 = await fetch('/api/docs/save', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ doc_id: docId, content: newContent }),
      });
      if (!r2.ok) {
        var j2 = await r2.json().catch(function() { return {}; });
        status.textContent = tr('dashboard.save_failed') + (j2.error || r2.status);
        btn.disabled = false; btn.style.opacity = '1';
        return;
      }
      status.textContent = tr('dashboard.saved') + new Date().toLocaleTimeString();
      // Re-render the project so the doc list reflects any rename
      if (typeof renderProject === 'function' && projectKey) {
        setTimeout(function() { renderProject(projectKey); }, 600);
      }
      setTimeout(function() { btn.disabled = false; btn.style.opacity = '1'; }, 1200);
    } catch (e) {
      status.textContent = tr('dashboard.error_prefix') + e.message;
      btn.disabled = false; btn.style.opacity = '1';
    }
  });
  document.getElementById('doc-edit-delete').addEventListener('click', async function() {
    if (!await confirmAction(tr('dashboard.confirm_delete_doc'), _confirmLabels())) return;
    try {
      var r = await fetch('/api/docs/delete?doc_id=' + docId, { method: 'DELETE' });
      if (!r.ok) {
        var j = await r.json().catch(function() { return {}; });
        notify(tr('dashboard.delete_failed') + (j.error || r.status));
        return;
      }
      close();
      if (typeof renderProject === 'function' && projectKey) {
        renderProject(projectKey);
      }
    } catch (e) {
      notify(tr('dashboard.delete_error') + e.message);
    }
  });
  // Save on Cmd/Ctrl+S
  overlay.addEventListener('keydown', function(e) {
    if ((e.metaKey || e.ctrlKey) && e.key === 's') {
      e.preventDefault();
      document.getElementById('doc-edit-save').click();
    }
  });
  // Focus the title
  setTimeout(function() { document.getElementById('doc-edit-title').focus(); document.getElementById('doc-edit-title').select(); }, 50);
}

async function renderProject(key) {
  var main = document.getElementById('main-content');
  document.getElementById('breadcrumb').innerHTML = '<span>' + esc(tr('tree.files')) + '</span> <span class="sep">/</span> <span class="current">' + esc(_projects.find(function(x){return x.key===key;})?.name || key) + '</span>';
  main.innerHTML = '<div class="empty-state">' + esc(tr('common.loading_tree')) + '</div>';

  try {
    var d = await fetchJSON('/api/project?name=' + encodeURIComponent(key));
    var p = d.project;
    var html = '<div class="md-view">';
    html += '<h1>' + esc(p.name) + '</h1>';
    if (p.aliases && p.aliases.length) {
      html += '<div class="meta-row">';
      html += '<span><span class="k">' + esc(tr('dashboard.aliases_label')) + '</span> <span class="v">' + p.aliases.slice(0,5).map(esc).join(', ') + '</span></span>';
      html += '<span><span class="k">' + esc(tr('dashboard.key_label')) + '</span> <span class="v mono">' + esc(p.key) + '</span></span>';
      if (p.is_parent) html += '<span class="pill phase">' + esc(tr('dashboard.parent_subproducts', { n: (p.children || []).length })) + '</span>';
      if (p.parent) html += '<span class="pill muted">' + esc(tr('dashboard.child_of', { parent: p.parent })) + '</span>';
      html += '</div>';
    }
    if (d.urls && d.urls.length) {
      html += '<h2>' + esc(tr('tree.urls')) + ' <span style="font-size:13px;color:var(--muted);font-weight:400">— ' + d.urls.length + '</span></h2>';
      d.urls.forEach(function(u) {
        html += '<div class="url-card' + (u.ok ? '' : ' bad') + '">';
        html += '<div><div style="font-weight:500">' + esc(u.name) + '</div><div class="meta">' + esc(u.url) + ' · ' + (u.status_code || '—') + ' · ' + u.latency_ms + 'ms</div></div>';
        html += '<a class="open" href="' + esc(u.url) + '" target="_blank">' + esc(tr('dashboard.open_link')) + '</a>';
        html += '</div>';
      });
    }
    if (d.repos && d.repos.length) {
      html += '<h2>' + esc(tr('dashboard.repos')) + ' <span style="font-size:13px;color:var(--muted);font-weight:400">— ' + d.repos.length + '</span></h2>';
      d.repos.forEach(function(r) {
        html += '<div class="repo-card">📁 ' + esc(r.name) + ' &nbsp; <span style="color:var(--muted)">' + esc(r.path) + '</span></div>';
      });
    }
    if (d.docs && d.docs.length) {
      html += '<div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:6px">';
      html += '<h2 style="margin:0">' + esc(tr('dashboard.documents')) + ' <span style="font-size:13px;color:var(--muted);font-weight:400">— ' + d.docs.length + '</span></h2>';
      html += '<button data-act="new-doc" data-key="' + esc(key) + '" style="background:var(--blue);color:white;border:0;padding:4px 10px;border-radius:4px;cursor:pointer;font-size:11px">' + esc(tr('dashboard.new_doc')) + '</button>';
      html += '</div>';
      d.docs.slice(0, 30).forEach(function(doc) {
        html += '<div class="repo-card" data-act="open-doc" data-path="' + esc(doc.path) + '" data-key="' + esc(key) + '" style="cursor:pointer;display:flex;justify-content:space-between;align-items:center">';
        html += '<span>📄 ' + esc(doc.title || doc.path.split("/").pop()) + '</span>';
        html += '<span style="font-size:10px;color:var(--muted)">' + esc(tr('dashboard.click_to_edit')) + '</span>';
        html += '</div>';
      });
    } else {
      html += '<div style="text-align:center;padding:20px">';
      html += '<button data-act="new-doc" data-key="' + esc(key) + '" style="background:var(--blue);color:white;border:0;padding:8px 16px;border-radius:4px;cursor:pointer;font-size:13px">' + esc(tr('dashboard.create_first_doc', { project: p.name })) + '</button>';
      html += '</div>';
    }
    html += '</div>';
    main.innerHTML = html;
    renderOutline();
  } catch (e) {
    main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.error_prefix')) + esc(e.message) + '</div>';
  }
}

// ---- Brain view ----
// === Brain view v2: radial graph with zoom, pan, filters, search ===

var _brainState = {
  data: null,
  pos: {},
  zoom: 1,
  panX: 0,
  panY: 0,
  lockedSection: null,
};

async function renderBrainView() {
  var main = document.getElementById('main-content');
  document.getElementById('breadcrumb').innerHTML = '<span>' + esc(tr('sidebar.brain')) + '</span>';
  main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.loading_brain_graph')) + '</div>';
  try {
    var data = await fetchJSON('/api/brain/grafo');
    _brainState.data = data;
    renderBrainGrafo(main, data);
  } catch (e) {
    main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.error_prefix')) + esc(e.message) + '</div>';
  }
}

// The brain groups its nodes in sections the server names in English. The
// keys stay as they are (the graph is matched on them); only the words the
// person reads are translated.
var BRAIN_SECTION_KEYS = {
  'Projects': 'dashboard.section_projects',
  'Recent': 'dashboard.section_recent',
  'Tasks': 'dashboard.section_tasks',
  'URLs': 'dashboard.section_urls',
  'To do': 'dashboard.section_todo',
  'People': 'dashboard.section_people',
  'Other': 'dashboard.section_other',
};
function brainSectionLabel(sec) {
  var key = BRAIN_SECTION_KEYS[sec];
  return key ? tr(key) : sec;
}

function renderBrainGrafo(mount, data) {
  _brainState.pos = computeRadialLayout(data);
  _brainState.zoom = 1;
  _brainState.panX = 0;
  _brainState.panY = 0;
  _brainState.lockedSection = null;

  var html = '<div class="md-view" style="max-width:100%">';
  html += '<h1>' + esc(tr('dashboard.brain_title')) + ' <span style="color:var(--muted);font-weight:400;font-size:14px">' + esc(tr('dashboard.brain_subtitle')) + '</span></h1>';

  // Top controls bar
  html += '<div style="display:flex;gap:8px;margin:8px 0 16px;flex-wrap:wrap;align-items:center">';
  html += '<input id="brain-search" type="text" placeholder="' + esc(tr('dashboard.search_nodes_ph')) + '" style="flex:1;min-width:180px;background:var(--bg);border:1px solid var(--border);padding:8px 12px;border-radius:8px;font-size:13px;color:var(--ink);box-shadow:0 1px 2px rgba(15,23,42,0.04)"/>';
  var typeChips = [
    ['project', 'dashboard.chip_projects'], ['obsidian', 'dashboard.chip_docs'], ['memory', 'dashboard.chip_memory'],
    ['task', 'dashboard.chip_tasks'], ['url_ok', 'dashboard.chip_urls_ok'], ['url_down', 'dashboard.chip_urls_down'],
    ['todo', 'dashboard.chip_todos'], ['ai_agent', 'dashboard.chip_agents'], ['human', 'dashboard.chip_humans'], ['system', 'dashboard.chip_system']
  ];
  html += '<div id="brain-type-filters" style="display:flex;gap:6px;flex-wrap:wrap">';
  typeChips.forEach(function(c) {
    html += '<button data-type-filter="' + c[0] + '" data-active="true" title="' + esc(tr('dashboard.toggle_filter_title', { type: c[0] })) + '" style="background:var(--bg);border:0;color:var(--ink-soft);padding:5px 12px;border-radius:14px;cursor:pointer;font-size:12px;box-shadow:0 1px 2px rgba(15,23,42,0.04);transition:all 0.15s">' + esc(tr(c[1])) + '</button>';
  });
  html += '</div>';
  html += '<button data-brain-zoom="in"     style="padding:4px 10px;border:1px solid var(--border);border-radius:4px;background:var(--bg);color:var(--ink);cursor:pointer">+</button>';
  html += '<button data-brain-zoom="out"    style="padding:4px 10px;border:1px solid var(--border);border-radius:4px;background:var(--bg);color:var(--ink);cursor:pointer">−</button>';
  html += '<button data-brain-zoom="reset"  style="padding:4px 10px;border:1px solid var(--border);border-radius:4px;background:var(--bg);color:var(--ink);cursor:pointer">' + esc(tr('dashboard.reset')) + '</button>';
  html += '</div>';

  // Section legend
  var bySection = {};
  data.nodes.forEach(function(n) {
    if (n.id === 'center') return;
    var sec = n.sub || 'Other';
    if (!bySection[sec]) bySection[sec] = [];
    bySection[sec].push(n);
  });
  var sectionNames = Object.keys(bySection);
  var sectionColors = {
    'Projects': '#3b82f6', 'Recent': '#7c3aed', 'Tasks': '#f59e0b', 'URLs': '#10b981', 'To do': '#ef4444', 'People': '#06b6d4', 'Other': '#6b7280'
  };
  html += '<div id="brain-section-legend" style="display:flex;gap:6px;margin:0 0 12px;flex-wrap:wrap">';
  sectionNames.forEach(function(sec) {
    var c = sectionColors[sec] || '#6b7280';
    var count = (bySection[sec] || []).length;
    html += '<span data-section-focus="' + esc(sec) + '" style="background:' + c + '22;color:' + c + ';padding:3px 9px;border-radius:3px;border:1px solid ' + c + ';font-size:11px;cursor:pointer">' + esc(brainSectionLabel(sec)) + ' · ' + count + '</span>';
  });
  html += '</div>';

  // SVG container
  var W = 1100, H = 760;
  var cx = W/2, cy = H/2;
  html += '<div id="brain-grafo-svg" style="background:transparent;border:0;border-radius:14px;overflow:visible;position:relative;cursor:grab;user-select:none;min-height:600px;padding:8px">';
  html += '<svg id="brain-svg" viewBox="0 0 ' + W + ' ' + H + '" preserveAspectRatio="xMidYMid meet" style="width:100%;height:auto;display:block;min-height:600px">';
  html += '<defs><clipPath id="brain-clip"><rect x="0" y="0" width="' + W + '" height="' + H + '"/></clipPath></defs>';
  html += '<g id="brain-svg-root" clip-path="url(#brain-clip)">';

  for (var g = 0; g < 4; g++) {
    var radius = (g + 1) * 90;
    html += '<circle cx="' + cx + '" cy="' + cy + '" r="' + radius + '" fill="none" stroke="rgba(255,255,255,0.03)" stroke-width="1"/>';
  }

  html += '<g class="edges">';
  data.edges.forEach(function(e) {
    var a = _brainState.pos[e.from];
    var b = _brainState.pos[e.to];
    if (!a || !b) return;
    var stroke = e.type === 'layout' ? 'rgba(255,255,255,0.08)' : 'rgba(255,255,255,0.18)';
    var sw = e.type === 'layout' ? 1 : 1.3;
    html += '<line x1="' + a.x.toFixed(1) + '" y1="' + a.y.toFixed(1) + '" x2="' + b.x.toFixed(1) + '" y2="' + b.y.toFixed(1) + '" stroke="' + stroke + '" stroke-width="' + sw + '" data-from="' + esc(e.from) + '" data-to="' + esc(e.to) + '"/>';
  });
  html += '</g>';

  html += '<g class="nodes">';
  Object.keys(_brainState.pos).forEach(function(id) {
    var p = _brainState.pos[id];
    if (p.type === 'center') {
      html += '<g class="node center" data-id="' + esc(id) + '" data-section="center" data-type="center" style="cursor:pointer;transition:opacity 0.2s">';
      html += '<circle cx="' + p.x + '" cy="' + p.y + '" r="' + p.r + '" fill="#1a1a1f" stroke="#a78bfa" stroke-width="2.5" opacity="0.95"/>';
      html += '<circle cx="' + p.x + '" cy="' + p.y + '" r="' + (p.r - 6) + '" fill="none" stroke="#a78bfa" stroke-width="1" stroke-dasharray="3 2" opacity="0.5"/>';
      html += '<text x="' + p.x + '" y="' + (p.y + 4) + '" text-anchor="middle" fill="#c4b5fd" font-size="12" font-weight="600" letter-spacing="0.5">' + esc(p.label) + '</text>';
      html += '</g>';
    } else if (p.type === 'section') {
      var c = sectionColors[p.section] || '#6b7280';
      html += '<g class="node section" data-id="' + esc(id) + '" data-section="' + esc(p.section) + '" data-type="section" style="cursor:pointer;transition:opacity 0.2s">';
      html += '<circle cx="' + p.x + '" cy="' + p.y + '" r="' + p.r + '" fill="#16161a" stroke="' + c + '" stroke-width="2" opacity="0.9"/>';
      html += '<text x="' + p.x + '" y="' + (p.y + 4) + '" text-anchor="middle" fill="' + c + '" font-size="11" font-weight="600" letter-spacing="0.3">' + esc(brainSectionLabel(p.label)) + '</text>';
      html += '<text x="' + p.x + '" y="' + (p.y + p.r + 14) + '" text-anchor="middle" fill="' + c + '" font-size="10" opacity="0.7">' + (bySection[p.section] || []).length + '</text>';
      html += '</g>';
    } else {
      var itemColor = ({
        project: '#3b82f6', obsidian: '#7c3aed', memory: '#7c3aed', repo: '#7c3aed',
        playbook: '#7c3aed', task: '#f59e0b', url_ok: '#10b981', url_down: '#ef4444',
        todo: '#ef4444', ai_agent: '#06b6d4', human: '#22c55e', system: '#6b7280',
        person: '#22c55e'
      })[p.type] || '#6b7280';
      var rOuter = 380;
      var lx = cx + Math.cos(p.angle) * rOuter;
      var ly = cy + Math.sin(p.angle) * rOuter;
      var rotation = (p.angle * 180 / Math.PI);
      if (Math.cos(p.angle) < 0) rotation += 180;
      var anchor = Math.cos(p.angle) > 0 ? 'start' : 'end';
      html += '<g class="node item" data-id="' + esc(id) + '" data-section="' + esc(p.section) + '" data-type="' + esc(p.type) + '" style="cursor:pointer;transition:opacity 0.18s">';
      html += '<circle cx="' + p.x + '" cy="' + p.y + '" r="' + p.r + '" fill="#131316" stroke="' + itemColor + '" stroke-width="1.2" opacity="0.85"/>';
      html += '<circle cx="' + p.x + '" cy="' + p.y + '" r="2" fill="' + itemColor + '"/>';
      html += '<text x="' + lx.toFixed(1) + '" y="' + ly.toFixed(1) + '" text-anchor="' + anchor + '" fill="var(--ink-soft)" font-size="10" letter-spacing="0.2" transform="rotate(' + rotation.toFixed(1) + ' ' + lx.toFixed(1) + ' ' + ly.toFixed(1) + ')" style="pointer-events:none">' + esc(p.label) + '</text>';
      html += '</g>';
    }
  });
  html += '</g>';

  html += '</g>'; // brain-svg-root
  html += '</svg>';
  html += '<div id="brain-zoom-info" style="position:absolute;bottom:8px;right:12px;font-size:11px;color:var(--muted);background:rgba(0,0,0,0.6);padding:2px 8px;border-radius:3px">100%</div>';
  html += '</div>';

  html += '<div style="margin-top:8px;font-size:11px;color:var(--muted);text-align:center">' + esc(tr('dashboard.brain_hints')) + '</div>';

  html += '<div id="brain-detail" style="display:none;margin-top:12px"></div>';
  html += '<div id="brain-chat-mount" style="margin-top:24px"></div>';
  html += '</div>';

  mount.innerHTML = html;
  renderOutline();

  setupBrainZoomPan();
  setupBrainFilters();
  setupBrainSearch();
  setupBrainHover();
  setupBrainSectionLegend();
  mountOriginalBrainChat(mount);
}

function computeRadialLayout(data) {
  var W = 1100, H = 760;
  var cx = W/2, cy = H/2;
  var rSection = 175, rItem = 320;
  var pos = {};
  var center = data.center || { id: 'center', label: 'Brain' };
  pos[center.id] = { x: cx, y: cy, r: 28, label: center.label, type: 'center', section: 'center' };

  var bySection = {};
  data.nodes.forEach(function(n) {
    if (n.id === 'center') return;
    var sec = n.sub || 'Other';
    if (!bySection[sec]) bySection[sec] = [];
    bySection[sec].push(n);
  });
  var sectionNames = Object.keys(bySection);

  sectionNames.forEach(function(sec, i) {
    var angle = (i / sectionNames.length) * 2 * Math.PI - Math.PI / 2;
    pos['section:' + sec] = { x: cx + Math.cos(angle) * rSection, y: cy + Math.sin(angle) * rSection, r: 24, label: sec, type: 'section', section: sec, angle: angle };
  });

  sectionNames.forEach(function(sec, i) {
    var items = bySection[sec];
    var baseAngle = (i / sectionNames.length) * 2 * Math.PI - Math.PI / 2;
    var arcSpan = (2 * Math.PI / sectionNames.length) * 0.85;
    var startAngle = baseAngle - arcSpan / 2;
    items.forEach(function(item, j) {
      var t = items.length === 1 ? 0.5 : j / (items.length - 1);
      var angle = startAngle + arcSpan * t;
      pos[item.id] = {
        x: cx + Math.cos(angle) * rItem, y: cy + Math.sin(angle) * rItem, r: 7,
        label: item.label, type: item.type, section: sec, angle: angle, sub: item.sub,
        count: item.count || 0, originalNode: item
      };
    });
  });
  return pos;
}

// === Zoom & Pan ===

function setupBrainZoomPan() {
  var svgRoot = document.getElementById('brain-svg-root');
  var svg = document.getElementById('brain-svg');
  var info = document.getElementById('brain-zoom-info');
  var container = document.getElementById('brain-grafo-svg');
  if (!svgRoot || !container) return;

  function applyTransform() {
    svgRoot.setAttribute('transform', 'translate(' + _brainState.panX + ',' + _brainState.panY + ') scale(' + _brainState.zoom + ')');
    if (info) info.textContent = Math.round(_brainState.zoom * 100) + '%';
  }

  svg.addEventListener('wheel', function(e) {
    e.preventDefault();
    var factor = e.deltaY < 0 ? 1.15 : 1/1.15;
    _brainState.zoom = Math.max(0.3, Math.min(3, _brainState.zoom * factor));
    applyTransform();
  }, { passive: false });

  var isDragging = false, startX, startY, startPanX, startPanY;
  container.addEventListener('mousedown', function(e) {
    if (e.target.closest('.node')) return;
    isDragging = true;
    startX = e.clientX; startY = e.clientY;
    startPanX = _brainState.panX; startPanY = _brainState.panY;
    container.style.cursor = 'grabbing';
  });
  document.addEventListener('mousemove', function(e) {
    if (!isDragging) return;
    _brainState.panX = startPanX + (e.clientX - startX);
    _brainState.panY = startPanY + (e.clientY - startY);
    applyTransform();
  });
  document.addEventListener('mouseup', function() {
    if (!isDragging) return;
    isDragging = false;
    container.style.cursor = 'grab';
  });

  document.querySelectorAll('[data-brain-zoom]').forEach(function(btn) {
    btn.addEventListener('click', function() {
      var z = btn.dataset.brainZoom;
      if (z === 'in')       _brainState.zoom = Math.min(3, _brainState.zoom * 1.25);
      else if (z === 'out') _brainState.zoom = Math.max(0.3, _brainState.zoom / 1.25);
      else { _brainState.zoom = 1; _brainState.panX = 0; _brainState.panY = 0; }
      applyTransform();
    });
  });
}

// === Type filters ===

function setupBrainFilters() {
  document.querySelectorAll('[data-type-filter]').forEach(function(btn) {
    btn.addEventListener('click', function() {
      var isActive = btn.dataset.active === 'true';
      btn.dataset.active = isActive ? 'false' : 'true';
      btn.style.opacity = isActive ? '0.3' : '1';
      btn.style.textDecoration = isActive ? 'line-through' : 'none';
      applyFiltersAndSearch();
    });
  });
}

function getActiveTypeFilter() {
  var active = {};
  document.querySelectorAll('[data-type-filter]').forEach(function(btn) {
    active[btn.dataset.typeFilter] = btn.dataset.active === 'true';
  });
  return active;
}

function applyFiltersAndSearch() {
  var typeFilter = getActiveTypeFilter();
  var query = ((document.getElementById('brain-search') || {}).value || '').toLowerCase();
  var svg = document.getElementById('brain-svg');
  if (!svg) return;

  svg.querySelectorAll('.node').forEach(function(el) {
    var type = el.dataset.type || '';
    var visible = true;
    if (type === 'section' || type === 'center') {
      visible = true;
    } else if (type === 'url_ok' || type === 'url_down') {
      visible = typeFilter.url_ok || typeFilter.url_down;
    } else {
      visible = typeFilter[type] !== false;
    }
    if (visible && query) {
      var labels = Array.from(el.querySelectorAll('text')).map(function(t) { return t.textContent || ''; });
      if (!labels.some(function(l) { return l.toLowerCase().indexOf(query) >= 0; })) {
        visible = false;
      }
    }
    el.style.opacity = visible ? '' : '0.08';
    el.style.pointerEvents = visible ? '' : 'none';
  });
  svg.querySelectorAll('.edges line').forEach(function(el) {
    var fromEl = svg.querySelector('.node[data-id="' + CSS.escape(el.dataset.from) + '"]');
    var toEl   = svg.querySelector('.node[data-id="' + CSS.escape(el.dataset.to) + '"]');
    if (fromEl && toEl) {
      el.style.opacity = (fromEl.style.opacity === '0.08' || toEl.style.opacity === '0.08') ? '0.04' : '';
    }
  });
}

function setupBrainSearch() {
  var input = document.getElementById('brain-search');
  if (!input) return;
  var timer = null;
  input.addEventListener('input', function() {
    clearTimeout(timer);
    timer = setTimeout(applyFiltersAndSearch, 100);
  });
  input.addEventListener('keydown', function(e) {
    if (e.key === 'Enter') {
      var q = input.value.toLowerCase();
      if (!q) return;
      var svg = document.getElementById('brain-svg');
      if (!svg) return;
      var match = null;
      svg.querySelectorAll('.node').forEach(function(el) {
        if (match) return;
        var labels = Array.from(el.querySelectorAll('text')).map(function(t) { return t.textContent || ''; });
        if (labels.some(function(l) { return l.toLowerCase().indexOf(q) >= 0; })) {
          match = el;
        }
      });
      if (match) zoomToNode(match.dataset.id, true);
    }
  });
}

function zoomToNode(nodeId, openDetail) {
  var p = _brainState.pos[nodeId];
  if (!p) return;
  _brainState.zoom = 1.6;
  _brainState.panX = 550 - p.x * _brainState.zoom;
  _brainState.panY = 380 - p.y * _brainState.zoom;
  var root = document.getElementById('brain-svg-root');
  if (root) root.setAttribute('transform', 'translate(' + _brainState.panX + ',' + _brainState.panY + ') scale(' + _brainState.zoom + ')');
  var info = document.getElementById('brain-zoom-info');
  if (info) info.textContent = Math.round(_brainState.zoom * 100) + '%';
  // Highlight
  var node = document.querySelector('.node[data-id="' + CSS.escape(nodeId) + '"]');
  if (node) {
    node.style.transition = 'transform 0.3s';
    node.setAttribute('transform', 'scale(2.5)');
    setTimeout(function() { node.setAttribute('transform', ''); }, 1200);
  }
  if (openDetail) showBrainDetail(nodeId, p);
}

// === Hover & focus ===

function setupBrainHover() {
  var svg = document.getElementById('brain-svg');
  if (!svg) return;
  function setFocus(section) {
    if (!section) {
      svg.querySelectorAll('.node, .edges line').forEach(function(el) { el.style.opacity = ''; });
      return;
    }
    svg.querySelectorAll('.node').forEach(function(el) {
      var sec = el.dataset.section || '';
      el.style.opacity = (sec === section || sec === 'center') ? '' : '0.08';
    });
    svg.querySelectorAll('.edges line').forEach(function(el) {
      var fromSec = (_brainState.pos[el.dataset.from] || {}).section || '';
      var toSec   = (_brainState.pos[el.dataset.to] || {}).section || '';
      el.style.opacity = (fromSec === section || toSec === section || fromSec === 'center' || toSec === 'center') ? '' : '0.04';
    });
  }
  svg.querySelectorAll('.node.section').forEach(function(el) {
    var sec = el.dataset.section;
    el.addEventListener('mouseenter', function() { if (!_brainState.lockedSection) setFocus(sec); });
    el.addEventListener('mouseleave', function() { if (!_brainState.lockedSection) setFocus(null); });
    el.addEventListener('click', function(e) {
      e.stopPropagation();
      if (_brainState.lockedSection === sec) { _brainState.lockedSection = null; setFocus(null); }
      else { _brainState.lockedSection = sec; setFocus(sec); }
    });
  });
  svg.querySelectorAll('.node.item').forEach(function(el) {
    var sec = el.dataset.section;
    el.addEventListener('mouseenter', function() { if (!_brainState.lockedSection) setFocus(sec); });
    el.addEventListener('mouseleave', function() { if (!_brainState.lockedSection) setFocus(null); });
    el.addEventListener('click', function(e) {
      e.stopPropagation();
      showBrainDetail(el.dataset.id, _brainState.pos[el.dataset.id]);
    });
  });
  var centerNode = svg.querySelector('.node.center');
  if (centerNode) {
    centerNode.addEventListener('mouseenter', function() { if (!_brainState.lockedSection) setFocus(null); });
  }
}

function setupBrainSectionLegend() {
  document.querySelectorAll('[data-section-focus]').forEach(function(btn) {
    btn.addEventListener('click', function() {
      var sec = btn.dataset.sectionFocus;
      var svg = document.getElementById('brain-svg');
      if (!svg) return;
      if (_brainState.lockedSection === sec) {
        _brainState.lockedSection = null;
        svg.querySelectorAll('.node, .edges line').forEach(function(el) { el.style.opacity = ''; });
      } else {
        _brainState.lockedSection = sec;
        svg.querySelectorAll('.node').forEach(function(el) {
          var s = el.dataset.section || '';
          el.style.opacity = (s === sec || s === 'center') ? '' : '0.08';
        });
        svg.querySelectorAll('.edges line').forEach(function(el) {
          var fromSec = (_brainState.pos[el.dataset.from] || {}).section || '';
          var toSec   = (_brainState.pos[el.dataset.to] || {}).section || '';
          el.style.opacity = (fromSec === sec || toSec === sec || fromSec === 'center' || toSec === 'center') ? '' : '0.04';
        });
      }
    });
  });
}

// === Detail panel ===

function showBrainDetail(nodeId, p) {
  if (!p || !p.originalNode) return;
  var mount = document.getElementById('brain-detail');
  if (!mount) return;
  mount.style.display = 'block';
  var n = p.originalNode;
  var typeColor = ({
    project:'#3b82f6', obsidian:'#7c3aed', memory:'#7c3aed', repo:'#7c3aed',
    playbook:'#7c3aed', task:'#f59e0b', url_ok:'#10b981', url_down:'#ef4444',
    todo:'#ef4444', ai_agent:'#06b6d4', human:'#22c55e', system:'#6b7280'
  })[n.type] || '#6b7280';
  var html = '<div style="background:var(--bg-soft);border:1px solid var(--border);border-left:4px solid ' + typeColor + ';border-radius:6px;padding:14px 18px">';
  html += '<div style="display:flex;align-items:baseline;gap:8px;margin-bottom:6px;flex-wrap:wrap">';
  html += '<span class="pill" style="background:' + typeColor + '22;color:' + typeColor + '">' + esc(n.type) + '</span>';
  if (n.sub) html += '<span class="pill" style="background:var(--bg-active);color:var(--blue)">' + esc(n.sub) + '</span>';
  if (n.count) html += '<span class="pill" style="background:var(--bg-active);color:var(--muted)">' + esc(tr('dashboard.related_count', { n: n.count })) + '</span>';
  html += '</div>';
  html += '<div style="font-size:18px;font-weight:600;color:var(--ink);margin-bottom:4px">' + esc(n.label) + '</div>';
  var actions = '';
  actions += '<button data-brain-zoom-node="' + esc(n.id) + '" style="background:var(--bg-soft);border:1px solid var(--border);color:var(--ink);padding:6px 14px;border-radius:4px;cursor:pointer;font-size:12px">' + esc(tr('dashboard.zoom_to_it')) + '</button>';
  if (n.id.startsWith('doc:')) {
    var docId = n.id.slice(4);
    actions += '<button data-brain-open-doc="' + docId + '" style="background:var(--blue);color:white;border:0;padding:6px 14px;border-radius:4px;cursor:pointer;font-size:12px">' + esc(tr('dashboard.open_in_files')) + '</button>';
    actions += '<button data-brain-ask-doc="' + docId + '" style="background:var(--bg-soft);border:1px solid var(--border);color:var(--ink);padding:6px 14px;border-radius:4px;cursor:pointer;font-size:12px">' + esc(tr('dashboard.ask_brain_about_this')) + '</button>';
  } else if (n.id.startsWith('project:')) {
    var key = n.id.slice(7);
    html += '<div style="font-size:12px;color:var(--muted);margin-bottom:6px">' + esc(tr('dashboard.key_label')) + ' ' + esc(key) + '</div>';
  } else if (n.id.startsWith('task:')) {
    var taskId = n.id.slice(5);
    actions += '<button data-brain-open-task="' + taskId + '" style="background:var(--blue);color:white;border:0;padding:6px 14px;border-radius:4px;cursor:pointer;font-size:12px">' + esc(tr('dashboard.open_task')) + '</button>';
  } else if (n.id.startsWith('person:')) {
    var personId = n.id.slice(7);
    actions += '<button data-brain-open-person="' + personId + '" style="background:var(--blue);color:white;border:0;padding:6px 14px;border-radius:4px;cursor:pointer;font-size:12px">' + esc(tr('dashboard.open_profile')) + '</button>';
    actions += '<button data-brain-chat-person="' + personId + '" style="background:var(--bg-soft);border:1px solid var(--border);color:var(--ink);padding:6px 14px;border-radius:4px;cursor:pointer;font-size:12px">' + esc(tr('dashboard.chat')) + '</button>';
  } else if (n.id.startsWith('todo:')) {
    var todoId = n.id.slice(5);
    actions += '<button data-brain-open-todo="' + todoId + '" style="background:var(--blue);color:white;border:0;padding:6px 14px;border-radius:4px;cursor:pointer;font-size:12px">' + esc(tr('dashboard.open_todo')) + '</button>';
  } else if (n.id.startsWith('url:')) {
    var urlName = n.id.slice(4);
    actions += '<button data-brain-open-url="' + esc(urlName) + '" style="background:var(--blue);color:white;border:0;padding:6px 14px;border-radius:4px;cursor:pointer;font-size:12px">' + esc(tr('dashboard.check_status')) + '</button>';
  }
  html += '<div style="display:flex;gap:6px;flex-wrap:wrap">' + actions + '</div>';
  html += '</div>';
  mount.innerHTML = html;
  // Wire
  mount.querySelectorAll('[data-brain-zoom-node]').forEach(function(b) {
    b.addEventListener('click', function() { zoomToNode(b.dataset.brainZoomNode, false); });
  });
  mount.querySelectorAll('[data-brain-open-doc]').forEach(function(b) {
    b.addEventListener('click', function() { setView('files'); });
  });
  mount.querySelectorAll('[data-brain-ask-doc]').forEach(function(b) {
    b.addEventListener('click', function() {
      var input = document.getElementById('brain-q');
      if (input) { input.value = tr('dashboard.ask_doc_question', { id: b.dataset.brainAskDoc }); askBrain(); }
    });
  });
  mount.querySelectorAll('[data-brain-open-task]').forEach(function(b) {
    b.addEventListener('click', function() { setView('tasks'); renderTaskDetail(parseInt(b.dataset.brainOpenTask)); });
  });
  mount.querySelectorAll('[data-brain-open-person]').forEach(function(b) {
    b.addEventListener('click', function() { renderMemberView(parseInt(b.dataset.brainOpenPerson)); });
  });
  mount.querySelectorAll('[data-brain-chat-person]').forEach(function(b) {
    b.addEventListener('click', function() { openChatDrawer(parseInt(b.dataset.brainChatPerson), ''); });
  });
  mount.querySelectorAll('[data-brain-open-todo]').forEach(function(b) {
    b.addEventListener('click', function() { setView('todo'); });
  });
  mount.querySelectorAll('[data-brain-open-url]').forEach(function(b) {
    b.addEventListener('click', function() { setView('activity'); });
  });
}

function mountOriginalBrainChat(mount) {
  var chatMount = mount.querySelector('#brain-chat-mount');
  if (!chatMount) return;
  chatMount.innerHTML =
    '<h2 style="margin-top:24px">' + esc(tr('dashboard.ask_the_brain')) + '</h2>' +
    '<p style="color:var(--ink-soft);font-size:13px">' + esc(tr('dashboard.brain_byok_note')) +
    '<a href="/chat" style="color:var(--blue)">' + esc(tr('dashboard.open_full_chat')) + '</a></p>' +
    '<div class="chat" id="brain-chat"></div>' +
    '<div class="chat-input">' +
    '<input id="brain-q" type="text" placeholder="' + esc(tr('dashboard.brain_input_ph')) + '" style="flex:1;background:var(--bg);border:1px solid var(--border);padding:8px 12px;border-radius:4px;font-size:14px;color:var(--ink)"/>' +
    '<button data-act="ask-brain" style="background:var(--blue);color:white;border:0;padding:8px 18px;border-radius:4px;cursor:pointer;font-weight:500">' + esc(tr('dashboard.ask')) + '</button>' +
    '</div>' +
    '<div style="margin-top:8px;display:flex;gap:8px;flex-wrap:wrap;font-size:12px">' +
    '<select id="brain-provider" style="padding:4px 8px;border:1px solid var(--border);border-radius:4px;background:var(--bg);color:var(--ink)"><option value="">' + esc(tr('dashboard.auto')) + '</option>' + (_providers || []).map(function(p){ return '<option value="' + esc(p.name) + '">' + esc(p.name) + (p.available ? ' ✓' : ' ✗') + '</option>'; }).join('') + '</select>' +
    '<label style="display:flex;align-items:center;gap:4px;color:var(--muted)"><input type="checkbox" id="brain-tools" checked /> ' + esc(tr('dashboard.tools')) + '</label>' +
    '<button data-act="briefing" style="padding:4px 10px;border:1px solid var(--border);border-radius:4px;background:var(--bg);color:var(--ink);cursor:pointer">' + esc(tr('dashboard.briefing_btn')) + '</button>' +
    '<button data-act="export-chat" style="padding:4px 10px;border:1px solid var(--border);border-radius:4px;background:var(--bg);color:var(--ink);cursor:pointer">' + esc(tr('dashboard.save_btn')) + '</button>' +
    '<button data-act="clear-chat" style="padding:4px 10px;border:1px solid var(--border);border-radius:4px;background:var(--bg);color:var(--ink);cursor:pointer">' + esc(tr('dashboard.clear')) + '</button>' +
    '</div>';
  var input = document.getElementById('brain-q');
  if (input) input.addEventListener('keydown', function(e) { if (e.key === 'Enter') askBrain(); });
}
// ---- citations (learning: which sources people actually open) ----
// A citation is a link to the note it came from, so the source is one click
// away instead of something the user has to search for again.
function citationLabel(c) {
  return (c && (c.title || c.path || c.source)) || tr('dashboard.source');
}
function citationHref(c) {
  // doc_id is newer than the citations already stored, so it can be missing:
  // the link still works, it just opens /note instead of the note editor.
  var id = c && c.doc_id;
  if (typeof id === 'number' && isFinite(id)) return '/note/' + encodeURIComponent(id);
  if (typeof id === 'string' && /^\d+$/.test(id)) return '/note/' + encodeURIComponent(id);
  return '/note';
}
// The signal has to survive the navigation, so it is sent before the browser
// leaves the page, and it must never block or break the link.
function recordCitationOpen(c, answer) {
  try {
    fetch('/api/brain/citation-open', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        answer: answer || '',
        path: (c && c.path) || '',
        source: (c && c.source) || '',
        conversation_id: (typeof _convId === 'number' ? _convId : null)
      }),
      keepalive: true
    }).catch(function () {});
  } catch (e) { /* an older server without the endpoint must not break the link */ }
}
// The "📎 N sources" line stays, but it now opens the list of source links.
function buildCitationBlock(citations, answer) {
  var wrap = document.createElement('div');
  wrap.className = 'citations';
  wrap.style.cssText = 'color:var(--muted);font-size:12px;margin-top:4px';
  var btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'citations-toggle';
  btn.style.cssText = 'background:transparent;border:1px solid var(--border);border-radius:999px;padding:3px 10px;font-size:12px;color:var(--muted);cursor:pointer';
  btn.textContent = tr('dashboard.sources_count', { n: citations.length });
  btn.setAttribute('aria-expanded', 'false');
  var list = document.createElement('ol');
  list.className = 'citations-list';
  list.style.cssText = 'margin:8px 0 0;padding-left:20px';
  list.hidden = true;
  citations.forEach(function (c) {
    var li = document.createElement('li');
    var a = document.createElement('a');
    a.href = citationHref(c);
    a.target = '_blank';
    a.style.color = 'var(--blue)';
    a.textContent = citationLabel(c);
    // Fired before the navigation, and only once per link: middle-click and
    // cmd-click open the note in another tab, but the answer is what the
    // server matches the source against.
    var sent = false;
    function record() { if (sent) return; sent = true; recordCitationOpen(c, answer); }
    a.addEventListener('click', record);
    a.addEventListener('auxclick', record);
    li.appendChild(a);
    list.appendChild(li);
  });
  btn.addEventListener('click', function () {
    list.hidden = !list.hidden;
    btn.setAttribute('aria-expanded', list.hidden ? 'false' : 'true');
  });
  wrap.appendChild(btn);
  wrap.appendChild(list);
  return wrap;
}
async function askBrain() {
  var input = document.getElementById('brain-q');
  if (!input) return;
  var q = input.value.trim();
  if (!q) return;
  var btn = document.querySelector('.chat-input button:last-child');
  btn.disabled = true;
  input.value = '';
  var chat = document.getElementById('brain-chat');
  chat.insertAdjacentHTML('beforeend', '<div class="msg user"><div class="bubble">' + esc(q) + '</div></div>');
  chat.insertAdjacentHTML('beforeend', '<div class="msg assistant"><div class="bubble" id="brain-streaming"><em>' + esc(tr('dashboard.thinking')) + '</em></div></div>');
  chat.scrollTop = chat.scrollHeight;
  try {
    var provider = (document.getElementById('brain-provider') || {}).value;
    var useTools = (document.getElementById('brain-tools') || {}).checked;
    var url = '/api/brain/stream?question=' + encodeURIComponent(q) + (provider ? '&provider=' + encodeURIComponent(provider) : '');
    if (useTools) url += '&tools=1';
    var r = await fetch(url);
    var pu = await ProviderErrors.fromResponse(r);
    if (pu) { var pb = chat.querySelectorAll('[id=brain-streaming]'); ProviderErrors.show(pb[pb.length - 1], pu, { selector: 'brain-provider' }); return; }
    if (!r.ok || !r.body) throw new Error('HTTP ' + r.status);
    var reader = r.body.getReader();
    var dec = new TextDecoder();
    var buf = '', meta = null, full = '';
    var bubble = document.getElementById('brain-streaming');
    bubble.innerHTML = '';
    while (true) {
      var chunk = await reader.read();
      if (chunk.done) break;
      buf += dec.decode(chunk.value, { stream: true });
      var lines = buf.split('\n\n');
      buf = lines.pop() || '';
      for (var i = 0; i < lines.length; i++) {
        var line = lines[i].trim();
        if (!line.startsWith('data: ')) continue;
        try { var evt = JSON.parse(line.slice(6)); } catch (e) { continue; }
        if (evt.type === 'meta') meta = evt;
        else if (evt.type === 'delta') { full += evt.content; bubble.textContent = full; chat.scrollTop = chat.scrollHeight; }
        else if (evt.type === 'done') {
          // The bubble holds the answer exactly as the user saw it.
          var answerText = full || (bubble.textContent || '');
          bubble.parentNode.insertAdjacentHTML('afterend', '<div class="meta">' + (meta?esc(meta.provider):'') + (meta && meta.tool_log && meta.tool_log.length ? ' · 🔧'+meta.tool_log.length : '') + '</div>');
          if (meta && meta.citations && meta.citations.length) {
            // The .meta line has to stay right after the bubble (feedback-buttons.js
            // looks for it there), so the list of sources goes after it.
            var metaEl = bubble.parentNode.nextElementSibling;
            metaEl.insertAdjacentElement('afterend', buildCitationBlock(meta.citations, answerText));
          }
        } else if (evt.type === 'error') bubble.textContent = '✗ ' + evt.message;
      }
    }
  } catch (e) {
    var b = document.getElementById('brain-streaming');
    if (b) b.textContent = '✗ ' + e.message;
  } finally { btn.disabled = false; }
}
function clearChat() { _convId = null; var c = document.getElementById('brain-chat'); if (c) c.innerHTML = ''; }
async function loadBriefing() { setView('briefing'); }
async function exportCurrentChat() {
  if (!_convId) { try { var cs = await fetchJSON('/api/brain/conversations'); if (cs.length) _convId = cs[0].id; } catch (e) {} }
  if (!_convId) { notify(tr('dashboard.no_conversations_yet')); return; }
  // A download, not a new tab: the desktop window cannot open tabs, and
  // opening it in one did nothing. The app saves it to Downloads and says so.
  var a = document.createElement('a');
  a.href = '/api/brain/conversation/export?id=' + encodeURIComponent(_convId);
  a.download = 'conversation-' + _convId + '.md';
  a.style.display = 'none';
  document.body.appendChild(a);
  a.click();
  a.remove();
}

// Briefing view
// ---- Skills view ----
let _skills = [];
let _skillsSummary = { total: 0, by_category: [], by_subcategory: [] };
let _skillsFilterCat = '';
let _skillsFilterSub = '';
let _skillsQuery = '';

async function refreshSkills() {
  try {
    var url = '/api/skills';
    var params = [];
    if (_skillsFilterCat) params.push('category=' + encodeURIComponent(_skillsFilterCat));
    if (_skillsFilterSub) params.push('subcategory=' + encodeURIComponent(_skillsFilterSub));
    if (_skillsQuery) params.push('q=' + encodeURIComponent(_skillsQuery));
    if (params.length) url += '?' + params.join('&');
    var d = await fetchJSON(url);
    _skills = d.rows;
    _skillsSummary = d.summary;
  } catch (e) {}
}

async function renderSkillsView() {
  var main = document.getElementById('main-content');
  try {
    document.getElementById('breadcrumb').innerHTML = '<span>' + esc(tr('views.skills')) + '</span>';
    main.innerHTML = '<div class="md-view"><h1>' + esc(tr('dashboard.skills_title')) + '</h1><div class="empty-state">' + esc(tr('dashboard.loading_ellipsis')) + '</div></div>';

    await refreshSkills();

    // Group by category
    var byCat = {};
    _skills.forEach(function(s) {
      if (!byCat[s.category]) byCat[s.category] = [];
      byCat[s.category].push(s);
    });

    // Color per category
    var catColors = {
      ai: '#7c3aed', backend: '#16a34a', frontend: '#2563eb', mobile: '#ea580c',
      devops: '#0891b2', data: '#0d9488', security: '#dc2626', testing: '#d97706',
      design: '#db2777', marketing: '#9333ea', research: '#65a30d', finance: '#059669',
      video: '#1e40af', devtools: '#475569', other: '#6b7280',
    };

    var html = '<div class="md-view">';
    html += '<h1>' + esc(tr('dashboard.skills_title')) + '</h1>';
    html += '<p style="color:var(--muted);font-size:13px;margin-bottom:12px">' + esc(tr('dashboard.skills_intro_pre')) + '<strong>' + _skillsSummary.total + '</strong>' + esc(tr('dashboard.skills_intro_post')) + '</p>';

    // Filters
    html += '<div style="display:flex;gap:8px;margin-bottom:16px;flex-wrap:wrap;align-items:center">';
    html += '<input id="skills-search" type="search" placeholder="' + esc(tr('dashboard.search_skills_ph')) + '" value="' + esc(_skillsQuery) + '" style="flex:1;min-width:200px;background:var(--bg-soft);border:1px solid var(--border);padding:6px 10px;border-radius:4px;font-size:13px;color:var(--ink)">';
    html += '<select id="skills-cat" style="background:var(--bg-soft);border:1px solid var(--border);padding:6px 10px;border-radius:4px;font-size:12px;color:var(--ink)">';
    html += '<option value="">' + esc(tr('dashboard.all_categories')) + '</option>';
    (_skillsSummary.by_category || []).forEach(function(c) {
      var sel = _skillsFilterCat === c.category ? ' selected' : '';
      html += '<option value="' + esc(c.category) + '"' + sel + '>' + esc(c.category) + ' (' + c.c + ')</option>';
    });
    html += '</select>';
    if (_skillsFilterCat) {
      html += '<button id="skills-clear-btn" style="padding:6px 10px;border:1px solid var(--border);background:var(--bg-soft);color:var(--ink);border-radius:4px;cursor:pointer;font-size:12px">' + esc(tr('dashboard.clear_filter')) + '</button>';
    }
    html += '</div>';

    // Stats line
    html += '<div id="skills-pills" style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:18px;font-size:12px">';
    (_skillsSummary.by_category || []).forEach(function(c) {
      var col = catColors[c.category] || '#6b7280';
      var active = _skillsFilterCat === c.category;
      html += '<button data-cat="' + esc(c.category) + '" style="display:flex;align-items:center;gap:6px;padding:5px 10px;border:1px solid ' + (active ? col : 'var(--border)') + ';background:' + (active ? col : 'var(--bg-soft)') + ';color:' + (active ? 'white' : 'var(--ink-soft)') + ';border-radius:14px;cursor:pointer;font-size:12px">';
      html += '<span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:' + col + '"></span>';
      html += esc(c.category) + ' <strong>' + c.c + '</strong>';
      html += '</button>';
    });
    html += '</div>';

    // Build skill cards HTML (capped for performance)
    var cards = '<div id="skills-cards" style="display:grid;gap:6px">';
    if (_skills.length === 0) {
      cards += '<div class="empty-state" style="padding:40px;color:var(--muted)">' + esc(tr('dashboard.no_skills_match')) + '</div>';
    } else {
      var renderLimit = Math.min(_skills.length, 100);
      for (var i = 0; i < renderLimit; i++) {
        var s = _skills[i];
        var col = catColors[s.category] || '#6b7280';
        var origin = s.origin
          ? '<span class="pill" style="background:var(--bg-soft);color:var(--muted);font-size:9px;padding:1px 5px;border-radius:3px;margin-left:6px">' + esc(s.origin) + '</span>'
          : '';
        cards += '<div style="background:var(--bg);border:1px solid var(--border);border-radius:6px;padding:8px 12px;border-left:3px solid ' + col + '">';
        cards += '<div style="display:flex;align-items:start;gap:8px;flex-wrap:wrap">';
        cards += '<div style="flex:1;min-width:240px">';
        cards += '<div style="font-size:13px;font-weight:600;color:var(--ink)">' + esc(s.name) + origin;
        if (s.subcategory) cards += ' <span style="color:var(--muted);font-weight:400;font-size:11px">· ' + esc(s.subcategory) + '</span>';
        cards += '</div>';
        if (s.description) cards += '<div style="font-size:12px;color:var(--ink-soft);margin-top:2px;line-height:1.5">' + esc(s.description) + '</div>';
        cards += '</div>';
        cards += '</div>';
        cards += '</div>';
      }
      if (_skills.length > renderLimit) {
        cards += '<div style="text-align:center;padding:14px;color:var(--muted);font-size:12px">' + esc(tr('dashboard.showing_skills', { shown: renderLimit, total: _skills.length })) + '</div>';
      }
    }
    cards += '</div>';

    // Inject in two steps: shell first (fast), then cards (after layout).
    var shell = '<div class="md-view">'
      + '<h1>' + esc(tr('dashboard.skills_title')) + '</h1>'
      + '<p style="color:var(--muted);font-size:13px;margin-bottom:12px">' + esc(tr('dashboard.skills_intro_pre')) + '<strong>' + _skillsSummary.total + '</strong>' + esc(tr('dashboard.skills_intro_post')) + '</p>'
      + '<div style="display:flex;gap:8px;margin-bottom:16px;flex-wrap:wrap;align-items:center">'
      + '<input id="skills-search" type="search" placeholder="' + esc(tr('dashboard.search_skills_ph')) + '" value="' + esc(_skillsQuery) + '" style="flex:1;min-width:200px;background:var(--bg-soft);border:1px solid var(--border);padding:6px 10px;border-radius:4px;font-size:13px;color:var(--ink)">'
      + '<select id="skills-cat" style="background:var(--bg-soft);border:1px solid var(--border);padding:6px 10px;border-radius:4px;font-size:12px;color:var(--ink)">'
      + '<option value="">' + esc(tr('dashboard.all_categories')) + '</option>'
      + (_skillsSummary.by_category || []).map(function(c) {
          var sel = _skillsFilterCat === c.category ? ' selected' : '';
          return '<option value="' + esc(c.category) + '"' + sel + '>' + esc(c.category) + ' (' + c.c + ')</option>';
        }).join('')
      + '</select>'
      + (_skillsFilterCat ? '<button id="skills-clear-btn" style="padding:6px 10px;border:1px solid var(--border);background:var(--bg-soft);color:var(--ink);border-radius:4px;cursor:pointer;font-size:12px">' + esc(tr('dashboard.clear_filter')) + '</button>' : '')
      + '</div>'
      + '<div id="skills-pills" style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:18px;font-size:12px">'
      + (_skillsSummary.by_category || []).map(function(c) {
          var col = catColors[c.category] || '#6b7280';
          var active = _skillsFilterCat === c.category;
          return '<button data-cat="' + esc(c.category) + '" style="display:flex;align-items:center;gap:6px;padding:5px 10px;border:1px solid ' + (active ? col : 'var(--border)') + ';background:' + (active ? col : 'var(--bg-soft)') + ';color:' + (active ? 'white' : 'var(--ink-soft)') + ';border-radius:14px;cursor:pointer;font-size:12px">'
            + '<span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:' + col + '"></span>'
            + esc(c.category) + ' <strong>' + c.c + '</strong>'
            + '</button>';
        }).join('')
      + '</div>'
      + '<div id="skills-cards-container">' + esc(tr('dashboard.loading_cards')) + '</div>'
      + '</div>';

    main.innerHTML = shell;

    // Render cards on next tick so the shell paints first (perceived performance).
    setTimeout(function() {
      var cont = document.getElementById('skills-cards-container');
      if (cont) cont.innerHTML = cards;
      _wireSkillsView();
    }, 0);
  } catch (e) {
    main.innerHTML = '<div class="md-view"><h1>' + esc(tr('dashboard.skills_title')) + '</h1><div style="background:#fee2e2;border:1px solid #dc2626;padding:16px;border-radius:6px;color:#7f1d1d;margin-top:20px"><strong>' + esc(tr('dashboard.error_loading_skills')) + '</strong><pre style="margin-top:8px;font-size:12px;white-space:pre-wrap">' + esc(e.stack || e.message || String(e)) + '</pre></div></div>';
  }
}

function _wireSkillsView() {
  var searchInput = document.getElementById('skills-search');
  if (searchInput) {
    var timer;
    searchInput.addEventListener('input', function(e) {
      clearTimeout(timer);
      timer = setTimeout(function() {
        _skillsQuery = e.target.value;
        renderSkillsView();
      }, 200);
    });
    if (_skillsQuery) {
      searchInput.focus();
      try {
        var v = searchInput.value;
        searchInput.setSelectionRange(v.length, v.length);
      } catch (e) {}
    }
  }
  var catSel = document.getElementById('skills-cat');
  if (catSel) {
    catSel.addEventListener('change', function(e) {
      _skillsFilterCat = e.target.value;
      _skillsFilterSub = '';
      renderSkillsView();
    });
  }
  // Wire pill buttons
  document.querySelectorAll('[data-cat]').forEach(function(b) {
    b.addEventListener('click', function() {
      _skillsFilterCat = b.dataset.cat === _skillsFilterCat ? '' : b.dataset.cat;
      _skillsFilterSub = '';
      renderSkillsView();
    });
  });
  // Wire clear button
  var clearBtn = document.getElementById('skills-clear-btn');
  if (clearBtn) clearBtn.addEventListener('click', clearSkillsFilter);
}

function filterSkillsCat(cat) {
  _skillsFilterCat = (_skillsFilterCat === cat) ? '' : cat;
  _skillsFilterSub = '';
  renderSkillsView();
}
function clearSkillsFilter() {
  _skillsFilterCat = '';
  _skillsFilterSub = '';
  _skillsQuery = '';
  renderSkillsView();
}

// ---- To do list view ----
function projectBadge(key) {
  if (!key) return '';
  var p = _projects.find(function(x){ return x.key === key; });
  if (!p) return '<span class="pill muted">' + esc(key) + '</span>';
  return '<span class="pill" style="background:var(--bg-active);color:var(--blue);font-size:10px;padding:1px 6px;border-radius:3px">' + esc(p.name) + '</span>';
}

async function refreshUserTodos() {
  try {
    var d = await fetchJSON('/api/user_todos?status=open&limit=200');
    _userTodos = d.rows;
    _userTodosSummary = d.summary;
  } catch (e) { /* */ }
}

async function refreshMembers() {
  try { _members = await fetchJSON('/api/members') || []; }
  catch (e) { _members = []; }
}

async function assignTodoPrompt(todoId) {
  if (!_members || !_members.length) { await refreshMembers(); }
  var choice = await promptAction(tr('dashboard.assign_to_prompt') + _members.map(function(m){ return m.id + '. ' + (m.type === 'ai_agent' ? '🤖' : '👤') + ' ' + m.name + (m.workload ? tr('dashboard.workload_todos', { n: m.workload }) : ''); }).join('\n'), _promptLabels());
  if (choice === null) return;
  choice = choice.trim();
  if (!choice) return;
  var member;
  if (/^\d+$/.test(choice)) {
    member = _members.find(function(m) { return m.id === parseInt(choice); });
  } else {
    var q = choice.toLowerCase();
    member = _members.find(function(m) { return m.name.toLowerCase().includes(q); });
  }
  if (!member) { notify(tr('dashboard.not_found') + choice); return; }
  try {
    var r = await fetch('/api/user_todos/' + todoId, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ assignee_id: member.id }),
    });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    await refreshMembers();
    renderTodoView();
  } catch (e) { notify(tr('dashboard.assign_failed') + e.message); }
}

async function assignTodoInline(todoId, anchor) {
  if (!_members.length) await refreshMembers();
  var existing = document.getElementById('assign-popover');
  if (existing) existing.remove();
  var pop = document.createElement('div');
  pop.id = 'assign-popover';
  pop.style.cssText = 'position:absolute;z-index:100;background:var(--bg);border:1px solid var(--border);border-radius:6px;padding:6px;box-shadow:0 4px 12px rgba(0,0,0,0.15);min-width:220px';
  var html = '<div style="font-size:11px;color:var(--muted);padding:4px 6px;border-bottom:1px solid var(--border);margin-bottom:4px">' + esc(tr('dashboard.assign_to_member')) + '</div>';
  html += '<div data-todo-assign-clear="' + todoId + '" style="padding:4px 8px;cursor:pointer;border-radius:3px;font-size:13px;color:var(--ink)">' + esc(tr('dashboard.clear_assignment')) + '</div>';
  _members.forEach(function(m) {
    var icon = m.type === 'ai_agent' ? '🤖' : '👤';
    var wl = m.workload ? tr('dashboard.workload_open', { n: m.workload }) : '';
    html += '<div data-todo-assign="' + todoId + '" data-member-id="' + m.id + '" style="padding:4px 8px;cursor:pointer;border-radius:3px;font-size:13px;color:var(--ink);display:flex;justify-content:space-between;align-items:center"><span>' + icon + ' ' + esc(m.name) + '</span><span style="font-size:10px;color:var(--muted)">' + esc(m.team_key || '') + wl + '</span></div>';
  });
  pop.innerHTML = html;
  document.body.appendChild(pop);
  var r = anchor.getBoundingClientRect();
  pop.style.top = (r.bottom + 4) + 'px';
  pop.style.left = r.left + 'px';
  pop.querySelectorAll('[data-todo-assign]').forEach(function(el) {
    el.addEventListener('mouseenter', function() { el.style.background = 'var(--bg-soft)'; });
    el.addEventListener('mouseleave', function() { el.style.background = ''; });
    el.addEventListener('click', async function(e) {
      e.stopPropagation();
      var id = parseInt(el.dataset.todoAssign);
      var mid = parseInt(el.dataset.memberId);
      try {
        var rr = await fetch('/api/user_todos/' + id, { method: 'PUT', headers: {'Content-Type':'application/json'}, body: JSON.stringify({ assignee_id: mid }) });
        if (!rr.ok) throw new Error('HTTP ' + rr.status);
        pop.remove();
        await refreshMembers();
        await refreshUserTodos();
        renderTodoView();
      } catch (err) { notify(tr('dashboard.assign_failed') + err.message); }
    });
  });
  var clearBtn = pop.querySelector('[data-todo-assign-clear]');
  if (clearBtn) clearBtn.addEventListener('click', async function(e) {
    e.stopPropagation();
    try {
      var rr = await fetch('/api/user_todos/' + todoId, { method: 'PUT', headers: {'Content-Type':'application/json'}, body: JSON.stringify({ assignee_id: null }) });
      if (!rr.ok) throw new Error('HTTP ' + rr.status);
      pop.remove();
      await refreshMembers();
      await refreshUserTodos();
      renderTodoView();
    } catch (err) { notify(tr('dashboard.clear_failed') + err.message); }
  });
  setTimeout(function() {
    var closeFn = function(ev) { if (!pop.contains(ev.target)) { pop.remove(); document.removeEventListener('click', closeFn); } };
    document.addEventListener('click', closeFn);
  }, 50);
}

async function renderTodoView() {
  var main = document.getElementById('main-content');
  document.getElementById('breadcrumb').innerHTML = '<span>' + esc(tr('tree.to_do')) + '</span>';
  main.innerHTML = '<div class="md-view"><h1>' + esc(tr('dashboard.todo_list')) + '</h1><div class="empty-state">' + esc(tr('dashboard.loading_ellipsis')) + '</div></div>';

  await refreshUserTodos();
  await refreshMembers();

  var html = '<div class="md-view">';
  html += '<h1>' + esc(tr('dashboard.todo_list')) + '</h1>';

  // Quick add
  html += '<div style="display:flex;gap:6px;margin:12px 0 18px;padding:10px;background:var(--bg-soft);border:1px solid var(--border);border-radius:6px;flex-wrap:wrap">';
  html += '<input id="new-todo-input" type="text" placeholder="' + esc(tr('dashboard.new_todo_ph')) + '" style="flex:1;min-width:200px;background:var(--bg);border:1px solid var(--border);padding:8px 12px;border-radius:4px;font-size:14px;color:var(--ink)">';
  html += '<select id="new-todo-project" style="background:var(--bg);border:1px solid var(--border);padding:6px 8px;border-radius:4px;font-size:12px;color:var(--ink)"><option value="">' + esc(tr('common.qc_no_project')) + '</option>' + _projects.map(function(p){ return '<option value="' + esc(p.key) + '">' + esc(p.name) + '</option>'; }).join('') + '</select>';
  html += '<select id="new-todo-assignee" style="background:var(--bg);border:1px solid var(--border);padding:6px 8px;border-radius:4px;font-size:12px;color:var(--ink)"><option value="">' + esc(tr('dashboard.unassigned')) + '</option>' + (_members || []).map(function(m){ return '<option value="' + m.id + '">' + (m.type === 'ai_agent' ? '🤖 ' : '👤 ') + esc(m.name) + (m.workload ? ' (' + m.workload + ')' : '') + '</option>'; }).join('') + '</select>';
  html += '<button data-act="add-todo" style="background:var(--blue);color:white;border:0;padding:6px 14px;border-radius:4px;cursor:pointer;font-weight:500">' + esc(tr('dashboard.add')) + '</button>';
  html += '</div>';

  // Stats
  html += '<div style="display:flex;gap:14px;font-size:12px;color:var(--muted);margin-bottom:14px;padding:8px 12px;background:var(--bg-soft);border-radius:4px">';
  html += '<span><strong style="color:var(--ink)">' + _userTodosSummary.open + '</strong> ' + esc(tr('dashboard.stat_open')) + '</span>';
  html += '<span><strong style="color:var(--ink)">' + _userTodosSummary.done + '</strong> ' + esc(tr('dashboard.stat_done')) + '</span>';
  html += '<span><strong style="color:var(--ink)">' + _userTodosSummary.total + '</strong> ' + esc(tr('dashboard.stat_total')) + '</span>';
  if (_userTodosSummary.by_project && _userTodosSummary.by_project.length) {
    html += '<span style="margin-left:auto">' + esc(tr('dashboard.by_project'));
    html += _userTodosSummary.by_project.slice(0, 4).map(function(p) { return esc(p.project_key || '—') + ' ' + p.c; }).join(', ');
    html += '</span>';
  }
  html += '</div>';

  // Open todos
  if (_userTodos.length === 0) {
    html += '<div class="empty-state" style="padding:40px;color:var(--muted)">' + esc(tr('dashboard.no_open_todos')) + '</div>';
  } else {
    html += '<div style="border:1px solid var(--border);border-radius:6px;overflow:hidden">';
    _userTodos.forEach(function(t) {
      var prio = t.priority === 1 ? '<span class="pill" style="background:#fef3c7;color:#92400e;font-size:10px;padding:1px 5px;border-radius:3px;margin-left:6px">!</span>' : '';
      html += '<div class="md-todo-item" data-id="' + t.id + '" style="display:flex;align-items:center;gap:10px;padding:10px 14px;border-bottom:1px solid var(--border);background:var(--bg)">';
      html += '<input type="checkbox" data-id="' + t.id + '" ' + (t.status === 'done' ? 'checked' : '') + ' data-act="toggle-todo" style="width:16px;height:16px;cursor:pointer">';
      html += '<span data-act="edit-todo" data-id="' + t.id + '" style="flex:1;color:var(--ink);font-size:14px;cursor:pointer">' + esc(t.content) + '</span>';
      html += projectBadge(t.project_key);
      var assign = (t.assignee_id && _members) ? (_members.find(function(m){ return m.id === t.assignee_id; })) : null;
      if (assign) {
        var icon = assign.type === 'ai_agent' ? '🤖' : '👤';
        html += '<span data-assignee-id="' + assign.id + '" data-todo-id="' + t.id + '" class="assignee-chip" style="background:var(--bg-active);color:var(--blue);font-size:10px;padding:1px 6px;border-radius:3px;cursor:pointer" title="' + esc(tr('dashboard.see_member_title')) + '">' + icon + ' ' + esc(assign.name) + '</span>';
      } else {
        html += '<span data-todo-id="' + t.id + '" data-action="assign" class="assign-btn" style="color:var(--muted);font-size:10px;padding:1px 6px;border-radius:3px;border:1px dashed var(--border);cursor:pointer" title="' + esc(tr('dashboard.assign_title')) + '">' + esc(tr('dashboard.assign')) + '</span>';
      }
      html += prio;
      html += '<span style="color:var(--muted);font-size:11px">' + formatTime(t.created_at) + '</span>';
      html += '<button data-act="delete-todo" data-id="' + t.id + '" style="background:transparent;border:0;color:var(--muted);cursor:pointer;font-size:14px;padding:2px 6px" title="' + esc(tr('dashboard.delete_title')) + '">×</button>';
      html += '</div>';
    });
    html += '</div>';
  }

  // From docs (auto-extracted)
  html += '<h2 style="margin-top:32px">' + esc(tr('dashboard.from_your_docs')) + ' <span style="font-size:12px;color:var(--muted);font-weight:400">' + esc(tr('dashboard.auto_extracted')) + '</span></h2>';
  html += '<div id="auto-todos-list">' + esc(tr('dashboard.loading_ellipsis')) + '</div>';

  html += '</div>';
  main.innerHTML = html;

  // Wire add input
  var input = document.getElementById('new-todo-input');
  if (input) input.addEventListener('keydown', function(e) {
    if (e.key === 'Enter' && (e.metaKey || e.ctrlKey || !e.shiftKey)) {
      e.preventDefault();
      addUserTodo();
    }
  });
  // Wire assignee chip click -> jump to Teams
  main.querySelectorAll('.assignee-chip').forEach(function(el) {
    el.addEventListener('click', function(e) {
      e.stopPropagation();
      setView('teams');
    });
  });
  // Wire "+ assign" click
  main.querySelectorAll('.assign-btn').forEach(function(el) {
    el.addEventListener('click', function(e) {
      e.stopPropagation();
      var todoId = parseInt(el.dataset.todoId);
      assignTodoPrompt(todoId);
    });
  });

  // Load auto todos
  try {
    var auto = await fetchJSON('/api/todos?project=&limit=30');
    var ahtml = '';
    if (auto.length === 0) {
      ahtml = '<div style="color:var(--muted);font-size:13px;padding:12px">' + esc(tr('dashboard.no_auto_todos')) + '</div>';
    } else {
      ahtml = '<div style="border:1px solid var(--border);border-radius:6px;overflow:hidden">';
      auto.slice(0, 25).forEach(function(t) {
        ahtml += '<div style="display:flex;align-items:center;gap:10px;padding:8px 14px;border-bottom:1px solid var(--border);background:var(--bg);font-size:13px">';
        ahtml += '<span style="color:var(--green);font-size:14px">●</span>';
        ahtml += '<span style="flex:1;color:var(--ink-soft)">' + esc(t.content.slice(0, 200)) + '</span>';
        ahtml += projectBadge(t.project_key);
        ahtml += '</div>';
      });
      ahtml += '</div>';
    }
    var ael = document.getElementById('auto-todos-list');
    if (ael) ael.innerHTML = ahtml;
  } catch (e) {}
}

async function addUserTodo() {
  var input = document.getElementById('new-todo-input');
  if (!input) return;
  var content = input.value.trim();
  if (!content) return;
  var projSel = document.getElementById('new-todo-project');
  var project_key = projSel && projSel.value ? projSel.value : null;
  var assignSel = document.getElementById('new-todo-assignee');
  var assignee_id = assignSel && assignSel.value ? parseInt(assignSel.value) : null;
  try {
    var r = await fetch('/api/user_todos', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content: content, project_key: project_key, assignee_id: assignee_id })
    });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    input.value = '';
    await renderTodoView();
    renderSidebar();
  } catch (e) { notify(tr('dashboard.error_prefix') + e.message); }
}

async function toggleUserTodo(id) {
  try {
    // Get current state to toggle
    var d = await fetchJSON('/api/user_todos');
    var todo = d.rows.find(function(x) { return x.id === id; });
    if (!todo) {
      // Try done list
      var dd = await fetchJSON('/api/user_todos?status=done');
      todo = dd.rows.find(function(x) { return x.id === id; });
    }
    if (!todo) return;
    var newStatus = todo.status === 'done' ? 'open' : 'done';
    var r = await fetch('/api/user_todos/' + id, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ status: newStatus })
    });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    await renderTodoView();
    renderSidebar();
  } catch (e) { notify(tr('dashboard.error_prefix') + e.message); }
}

async function deleteUserTodo(id) {
  if (!await confirmAction(tr('dashboard.confirm_delete_todo'), _confirmLabels())) return;
  try {
    var r = await fetch('/api/user_todos/' + id, { method: 'DELETE' });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    await renderTodoView();
    renderSidebar();
  } catch (e) { notify(tr('dashboard.error_prefix') + e.message); }
}

async function editUserTodo(id) {
  // In-page dialog: a native prompt does not work in the desktop app.
  var d = _userTodos.find(function(x) { return x.id === id; });
  if (!d) return;
  var nv = await promptAction(tr('dashboard.edit_todo_prompt'), _promptLabels({ defaultValue: d.content }));
  if (nv == null) return;
  fetch('/api/user_todos/' + id, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ content: nv })
  }).then(function(r) {
    if (r.ok) renderTodoView();
  });
}

function formatTime(ts) {
  if (!ts) return '';
  var d = new Date(ts * 1000);
  var now = new Date();
  var diff = (now - d) / 1000;
  if (diff < 60) return tr('dashboard.just_now');
  if (diff < 3600) return Math.floor(diff/60) + 'm';
  if (diff < 86400) return Math.floor(diff/3600) + 'h';
  if (diff < 86400*7) return Math.floor(diff/86400) + 'd';
  return d.toLocaleDateString();
}

// ---- Ideas view ----
async function refreshIdeas() {
  try {
    var d = await fetchJSON('/api/ideas?limit=200');
    _ideas = d.rows;
    _ideasSummary = d.summary;
  } catch (e) { /* */ }
}

async function renderIdeasView() {
  var main = document.getElementById('main-content');
  document.getElementById('breadcrumb').innerHTML = '<span>' + esc(tr('views.ideas')) + '</span>';
  main.innerHTML = '<div class="md-view"><h1>' + esc(tr('dashboard.ideas_title')) + '</h1><div class="empty-state">' + esc(tr('dashboard.loading_ellipsis')) + '</div></div>';

  await refreshIdeas();

  var html = '<div class="md-view">';
  html += '<h1>' + esc(tr('dashboard.ideas_title')) + '</h1>';
  html += '<p style="color:var(--muted);font-size:13px;margin-bottom:12px">' + esc(tr('dashboard.quick_capture_hint')) + '</p>';

  // Quick capture
  html += '<div style="display:flex;gap:6px;margin:12px 0 18px;padding:10px;background:var(--bg-soft);border:1px dashed var(--blue-soft);border-radius:6px">';
  html += '<input id="new-idea-input" type="text" placeholder="' + esc(tr('dashboard.new_idea_ph')) + '" style="flex:1;background:var(--bg);border:1px solid var(--border);padding:8px 12px;border-radius:4px;font-size:14px;color:var(--ink);font-style:italic">';
  html += '<select id="new-idea-project" style="background:var(--bg);border:1px solid var(--border);padding:6px 8px;border-radius:4px;font-size:12px;color:var(--ink)"><option value="">' + esc(tr('common.qc_no_project')) + '</option>' + _projects.map(function(p){ return '<option value="' + esc(p.key) + '">' + esc(p.name) + '</option>'; }).join('') + '</select>';
  html += '<button data-act="add-idea" style="background:var(--blue);color:white;border:0;padding:6px 14px;border-radius:4px;cursor:pointer;font-weight:500">' + esc(tr('dashboard.capture')) + '</button>';
  html += '</div>';

  // Stats
  html += '<div style="display:flex;gap:14px;font-size:12px;color:var(--muted);margin-bottom:14px;padding:8px 12px;background:var(--bg-soft);border-radius:4px">';
  html += '<span><strong style="color:var(--ink)">' + _ideasSummary.new + '</strong> ' + esc(tr('dashboard.stat_new')) + '</span>';
  html += '<span><strong style="color:var(--ink)">' + _ideasSummary.in_progress + '</strong> ' + esc(tr('dashboard.stat_in_progress')) + '</span>';
  html += '<span><strong style="color:var(--ink)">' + _ideasSummary.done + '</strong> ' + esc(tr('dashboard.stat_done')) + '</span>';
  html += '<span><strong style="color:var(--ink)">' + _ideasSummary.total + '</strong> ' + esc(tr('dashboard.stat_total')) + '</span>';
  html += '</div>';

  // Ideas list
  if (_ideas.length === 0) {
    html += '<div class="empty-state" style="padding:60px 20px;color:var(--muted)"><div style="font-size:24px;margin-bottom:8px">✦</div>' + esc(tr('dashboard.no_ideas_yet')) + '</div>';
  } else {
    html += '<div style="display:grid;gap:10px">';
    _ideas.forEach(function(idea) {
      var statusBadge = idea.status === 'new' ? '<span class="pill" style="background:var(--blue-soft);color:var(--blue);font-size:10px;padding:1px 6px;border-radius:3px">' + esc(tr('dashboard.stat_new')) + '</span>'
                     : idea.status === 'in_progress' ? '<span class="pill" style="background:#fef3c7;color:#92400e;font-size:10px;padding:1px 6px;border-radius:3px">' + esc(tr('dashboard.stat_in_progress')) + '</span>'
                     : idea.status === 'done' ? '<span class="pill" style="background:#dcfce7;color:var(--green);font-size:10px;padding:1px 6px;border-radius:3px">' + esc(tr('dashboard.stat_done')) + '</span>'
                     : '<span class="pill muted">' + esc(idea.status) + '</span>';
      html += '<div style="background:var(--bg);border:1px solid var(--border);border-radius:8px;padding:14px 16px;border-left:3px solid var(--blue)">';
      html += '<div style="display:flex;align-items:start;gap:10px">';
      html += '<div style="flex:1">';
      html += '<div style="font-size:14px;color:var(--ink);line-height:1.5;margin-bottom:6px">' + esc(idea.content) + '</div>';
      html += '<div style="display:flex;gap:8px;align-items:center;font-size:11px;color:var(--muted)">';
      html += statusBadge;
      html += projectBadge(idea.project_key);
      html += '<span>' + formatTime(idea.created_at) + '</span>';
      html += '</div>';
      html += '</div>';
      html += '<div style="display:flex;gap:4px">';
      html += '<button data-idea-action="in_progress" data-idea-id="' + idea.id + '" style="background:transparent;border:1px solid var(--border);color:var(--ink-soft);padding:3px 8px;border-radius:3px;cursor:pointer;font-size:11px">' + esc(tr('dashboard.start')) + '</button>';
      html += '<button data-idea-action="done" data-idea-id="' + idea.id + '" style="background:transparent;border:1px solid var(--border);color:var(--green);padding:3px 8px;border-radius:3px;cursor:pointer;font-size:11px">' + esc(tr('dashboard.stat_done')) + '</button>';
      html += '<button data-idea-action="promote" data-idea-id="' + idea.id + '" style="background:var(--blue-soft);border:0;color:var(--blue);padding:3px 8px;border-radius:3px;cursor:pointer;font-size:11px" title="' + esc(tr('dashboard.convert_to_todo_title')) + '">' + esc(tr('dashboard.to_todo')) + '</button>';
      html += '<button data-idea-action="delete" data-idea-id="' + idea.id + '" style="background:transparent;border:0;color:var(--muted);cursor:pointer;font-size:14px;padding:2px 6px" title="' + esc(tr('dashboard.delete_title')) + '">×</button>';
      html += '</div>';
      html += '</div>';
      html += '</div>';
    });
    html += '</div>';
  }

  html += '</div>';
  main.innerHTML = html;

  // Wire input
  var input = document.getElementById('new-idea-input');
  if (input) input.addEventListener('keydown', function(e) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      addIdea();
    }
  });
  // Event delegation for idea action buttons
  var card = document.getElementById('main-content');
  if (card && !card._ideaWired) {
    card._ideaWired = true;
    card.addEventListener('click', function(e) {
      var btn = e.target.closest('[data-idea-action]');
      if (!btn) return;
      var id = parseInt(btn.dataset.ideaId);
      var action = btn.dataset.ideaAction;
      if (action === 'in_progress' || action === 'done') updateIdeaStatus(id, action);
      else if (action === 'promote') promoteIdea(id);
      else if (action === 'delete') deleteIdea(id);
    });
  }
}

async function addIdea() {
  var input = document.getElementById('new-idea-input');
  if (!input) return;
  var content = input.value.trim();
  if (!content) return;
  var projSel = document.getElementById('new-idea-project');
  var project_key = projSel && projSel.value ? projSel.value : null;
  try {
    var r = await fetch('/api/ideas', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content: content, project_key: project_key })
    });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    input.value = '';
    await renderIdeasView();
    renderSidebar();
  } catch (e) { notify(tr('dashboard.error_prefix') + e.message); }
}

async function updateIdeaStatus(id, status) {
  try {
    var r = await fetch('/api/ideas/' + id, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ status: status })
    });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    await renderIdeasView();
    renderSidebar();
  } catch (e) { notify(tr('dashboard.error_prefix') + e.message); }
}

async function deleteIdea(id) {
  if (!await confirmAction(tr('dashboard.confirm_delete_idea'), _confirmLabels())) return;
  try {
    var r = await fetch('/api/ideas/' + id, { method: 'DELETE' });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    await renderIdeasView();
    renderSidebar();
  } catch (e) { notify(tr('dashboard.error_prefix') + e.message); }
}

async function promoteIdea(id) {
  // Convert idea to a todo
  var idea = _ideas.find(function(x) { return x.id === id; });
  if (!idea) return;
  try {
    var r = await fetch('/api/user_todos', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content: idea.content, project_key: idea.project_key })
    });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    // Mark idea as done
    await fetch('/api/ideas/' + id, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ status: 'done' })
    });
    await renderIdeasView();
    renderSidebar();
    notify(tr('dashboard.idea_promoted'));
  } catch (e) { notify(tr('dashboard.error_prefix') + e.message); }
}

// ---- Briefing view ----
async function renderBriefingView() {
  var main = document.getElementById('main-content');
  if (!main) return;
  document.getElementById('breadcrumb').innerHTML = '<span>' + esc(tr('views.briefing')) + '</span>';
  main.innerHTML = '<div class="md-view"><h1>' + esc(tr('dashboard.briefing_title')) + '</h1><pre id="briefing-text" style="white-space:pre-wrap;font-family:inherit;background:var(--bg-soft);padding:16px;border-radius:6px;border:1px solid var(--border);color:var(--ink);font-size:13px;line-height:1.7;margin-top:16px">' + esc(tr('dashboard.loading_briefing')) + '</pre></div>';
  try {
    var r = await fetchJSON('/api/brain/briefing');
    var pre = document.getElementById('briefing-text');
    if (pre) pre.textContent = (r && r.text) || tr('dashboard.empty_response');
  } catch (e) {
    var pre = document.getElementById('briefing-text');
    if (pre) {
      pre.textContent = tr('dashboard.error_prefix') + (e && e.message ? e.message : String(e));
      pre.style.borderColor = '#dc2626';
      pre.style.color = '#ef4444';
    }
  }
}

// Activity view
// === Activity view: heatmap of real events + recent activity stream ===

// The label of each kind is a dictionary key: the words are translated when
// the feed is drawn, not when this file loads (the dictionary arrives later).
var ACTIVITY_KIND_ICONS = {
  todo_added:        {icon: '☑', color: 'var(--blue)',     label: 'dashboard.activity_todo_added'},
  todo_done:         {icon: '✓', color: 'var(--green)',    label: 'dashboard.activity_todo_done'},
  idea_added:        {icon: '✦', color: 'var(--brand)',    label: 'dashboard.activity_idea_added'},
  idea_done:         {icon: '★', color: 'var(--green)',    label: 'dashboard.activity_idea_done'},
  skill_used:        {icon: '⚡', color: 'var(--accent)',   label: 'dashboard.activity_skill_used'},
  note_created:      {icon: '📝', color: 'var(--soft)',     label: 'dashboard.activity_note_created'},
  url_failed:        {icon: '⚠', color: '#ef4444',         label: 'dashboard.activity_url_failed'},
  url_recovered:     {icon: '✓', color: 'var(--green)',    label: 'dashboard.activity_url_recovered'},
  brain_ask:         {icon: '🧠', color: 'var(--brand)',    label: 'dashboard.activity_brain_asked'},
  task_started:      {icon: '▶', color: 'var(--blue)',     label: 'dashboard.activity_task_started'},
  task_done:         {icon: '✓', color: 'var(--green)',    label: 'dashboard.activity_task_done'},
  task_error:        {icon: '✗', color: '#ef4444',         label: 'dashboard.activity_task_error'},
  task_needs_approval: {icon: '⚠', color: 'var(--yellow)', label: 'dashboard.activity_needs_approval'},
  agent_artifact:    {icon: '📄', color: 'var(--accent)',   label: 'dashboard.activity_artifact_written'},
  agent_sub_created: {icon: '🆕', color: 'var(--brand)',    label: 'dashboard.activity_sub_agent_created'},
  member_added:      {icon: '👤', color: 'var(--blue)',     label: 'dashboard.activity_member_added'},
  team_created:      {icon: '👥', color: 'var(--blue)',     label: 'dashboard.activity_team_created'},
};

function formatRelativeTime(ts) {
  if (!ts) return '';
  var now = Math.floor(Date.now() / 1000);
  var diff = now - ts;
  if (diff < 60) return tr('dashboard.just_now');
  if (diff < 3600) return tr('dashboard.min_ago', { n: Math.floor(diff / 60) });
  if (diff < 86400) return tr('dashboard.hour_ago', { n: Math.floor(diff / 3600) });
  if (diff < 604800) return tr('dashboard.day_ago', { n: Math.floor(diff / 86400) });
  return new Date(ts * 1000).toLocaleDateString();
}

async function renderActivityView() {
  var main = document.getElementById('main-content');
  document.getElementById('breadcrumb').innerHTML = '<span>' + esc(tr('views.activity')) + '</span>';
  main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.loading_ellipsis')) + '</div>';
  try {
    var results = await Promise.all([
      fetchJSON('/api/activity?days=91'),
      fetchJSON('/api/activity_feed?limit=50'),
      fetchJSON('/api/snapshot/diff').catch(function() { return { has_previous: false }; }),
    ]);
    renderActivityContent(main, results[0], results[1], results[2]);
  } catch (e) {
    main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.error_prefix')) + esc(e.message) + '</div>';
  }
}

function renderActivityContent(mount, days, feed, diff) {
  // Stats
  var totalEvents = days.reduce(function(s, d) { return s + d.count; }, 0);
  var activeDays = days.filter(function(d) { return d.count > 0; }).length;
  var maxDay = days.reduce(function(m, d) { return d.count > m ? d.count : m; }, 0);
  var todayStr = new Date().toISOString().slice(0, 10);

  var html = '<div class="md-view">';
  html += '<h1>' + esc(tr('views.activity')) + ' <span style="color:var(--muted);font-weight:400;font-size:14px">' +
    esc(tr('dashboard.activity_stats', { events: totalEvents, active_days: activeDays, max: maxDay })) + '</span></h1>';

  // Summary stats
  html += '<div style="display:flex;gap:8px;margin-bottom:24px;padding:12px 16px;background:var(--bg-soft);border:1px solid var(--border);border-radius:6px;flex-wrap:wrap">';
  // Today
  var todayCount = (days.find(function(d) { return d.day === todayStr; }) || {}).count || 0;
  html += '<div style="display:flex;flex-direction:column;min-width:80px"><span style="font-size:18px;font-weight:600;color:var(--ink)">' + todayCount + '</span><span style="font-size:10px;color:var(--muted);text-transform:uppercase">' + esc(tr('dashboard.stat_today')) + '</span></div>';
  // Last 7 days
  var last7 = days.slice(-7).reduce(function(s, d) { return s + d.count; }, 0);
  html += '<div style="display:flex;flex-direction:column;min-width:80px"><span style="font-size:18px;font-weight:600;color:var(--ink)">' + last7 + '</span><span style="font-size:10px;color:var(--muted);text-transform:uppercase">' + esc(tr('dashboard.last_7d')) + '</span></div>';
  // Last 30
  var last30 = days.slice(-30).reduce(function(s, d) { return s + d.count; }, 0);
  html += '<div style="display:flex;flex-direction:column;min-width:80px"><span style="font-size:18px;font-weight:600;color:var(--ink)">' + last30 + '</span><span style="font-size:10px;color:var(--muted);text-transform:uppercase">' + esc(tr('dashboard.last_30d')) + '</span></div>';
  // Streak
  var streak = 0;
  for (var i = days.length - 1; i >= 0; i--) {
    if (days[i].count > 0) streak++;
    else if (i < days.length - 1) break;
  }
  html += '<div style="display:flex;flex-direction:column;min-width:80px"><span style="font-size:18px;font-weight:600;color:var(--green)">' + streak + '</span><span style="font-size:10px;color:var(--muted);text-transform:uppercase">' + esc(tr('dashboard.day_streak')) + '</span></div>';
  // Project count
  var projectCount = 0;
  feed.forEach(function(e) { if (e.project_key) projectCount++; });
  html += '<div style="display:flex;flex-direction:column;min-width:80px"><span style="font-size:18px;font-weight:600;color:var(--accent)">' + projectCount + '</span><span style="font-size:10px;color:var(--muted);text-transform:uppercase">' + esc(tr('dashboard.project_events')) + '</span></div>';
  html += '</div>';

  // Heatmap
  html += '<h2>' + esc(tr('dashboard.heatmap_title')) + '</h2>';
  html += '<div style="background:var(--panel);border:1px solid var(--border);border-radius:8px;padding:12px">';
  // Group into weeks (columns) of 7 days
  // Start with the first day's weekday
  var firstDay = days.length > 0 ? new Date(days[0].day + 'T00:00:00') : new Date();
  // Mon=0 .. Sun=6
  var startWeekday = (firstDay.getDay() + 6) % 7;
  // Pad with empty cells
  html += '<div style="display:grid;grid-template-columns:repeat(13,1fr);gap:3px;align-items:center">';
  // Group days into weeks of 7
  var padded = [];
  for (var i = 0; i < startWeekday; i++) padded.push(null);
  days.forEach(function(d) { padded.push(d); });
  // Render as 13 columns x 7 rows
  var weeks = [];
  for (var i = 0; i < padded.length; i += 7) weeks.push(padded.slice(i, i + 7));
  weeks.forEach(function(week) {
    week.forEach(function(day) {
      if (!day) {
        html += '<div style="height:14px"></div>';
        return;
      }
      var level = 0;
      if (maxDay > 0) {
        var r = day.count / maxDay;
        if (r > 0 && r < 0.25) level = 1;
        else if (r < 0.5) level = 2;
        else if (r < 0.75) level = 3;
        else if (r >= 0.75) level = 4;
      }
      var bg = level === 0 ? 'var(--bg-soft)' : 'rgba(124, 58, 237, ' + (0.2 + level * 0.2) + ')';
      var title = day.day + ' · ' + tr('dashboard.events_count', { n: day.count });
      html += '<div title="' + esc(title) + '" style="height:14px;background:' + bg + ';border-radius:2px;cursor:pointer" data-day="' + day.day + '"></div>';
    });
  });
  html += '</div>';
  // Legend
  html += '<div style="display:flex;gap:4px;align-items:center;margin-top:10px;font-size:10px;color:var(--muted)">';
  html += '<span>' + esc(tr('dashboard.less')) + '</span>';
  for (var l = 0; l < 5; l++) {
    var bgc = l === 0 ? 'var(--bg-soft)' : 'rgba(124, 58, 237, ' + (0.2 + l * 0.2) + ')';
    html += '<div style="width:12px;height:12px;background:' + bgc + ';border-radius:2px"></div>';
  }
  html += '<span>' + esc(tr('dashboard.more')) + '</span>';
  html += '</div>';
  html += '</div>';

  // Recent activity stream
  html += '<h2>' + esc(tr('dashboard.recent_activity')) + ' <span style="color:var(--muted);font-weight:400;font-size:13px">' + esc(tr('dashboard.last_events', { n: feed.length })) + '</span></h2>';
  if (feed.length === 0) {
    html += '<p style="color:var(--muted);font-style:italic">' + esc(tr('dashboard.no_events_yet_activity')) + '</p>';
  } else {
    html += '<div style="background:var(--panel);border:1px solid var(--border);border-radius:8px;overflow:hidden">';
    feed.forEach(function(e, i) {
      var meta = ACTIVITY_KIND_ICONS[e.kind] || {icon: '·', color: 'var(--muted)', label: e.kind};
      var isLast = i === feed.length - 1;
      html += '<div style="display:flex;align-items:center;gap:12px;padding:8px 14px;';
      if (!isLast) html += 'border-bottom:1px solid var(--border);';
      html += '">';
      html += '<div style="font-size:18px;width:24px;text-align:center;color:' + meta.color + '">' + meta.icon + '</div>';
      html += '<div style="flex:1;min-width:0">';
      html += '<div style="font-size:13px;color:var(--ink);overflow:hidden;text-overflow:ellipsis;white-space:nowrap">' + esc(e.summary || tr('dashboard.no_summary')) + '</div>';
      html += '<div style="font-size:10px;color:var(--muted);text-transform:uppercase;letter-spacing:0.5px">' + esc(tr(meta.label)) + (e.project_key ? ' · ' + esc(e.project_key) : '') + '</div>';
      html += '</div>';
      html += '<div style="font-size:11px;color:var(--muted);white-space:nowrap">' + esc(formatRelativeTime(e.created_at)) + '</div>';
      html += '</div>';
    });
    html += '</div>';
  }

  // Snapshot diff
  if (diff && diff.has_previous) {
    html += '<h2>' + esc(tr('dashboard.changes_since', { day: diff.previous ? diff.previous.day : tr('dashboard.previous_snapshot') })) + '</h2>';
    if (diff.changes && diff.changes.length) {
      html += '<div style="background:var(--bg-soft);border:1px solid var(--border);border-radius:8px;padding:8px 14px">';
      diff.changes.forEach(function(c) {
        var icon = c.type === 'docs_total' ? '📄' :
                   c.type === 'urls_failed' ? '🔴' :
                   c.type === 'todos_open' ? '☑' : '·';
        html += '<div style="padding:3px 0;font-size:12px;color:var(--ink-soft)">' + icon + ' ' + esc(c.type) + ': ' + esc(c.value || JSON.stringify(c)) + '</div>';
      });
      html += '</div>';
    } else {
      html += '<p style="color:var(--muted)">' + esc(tr('dashboard.no_changes_snapshot')) + '</p>';
    }
  } else {
    html += '<h2>' + esc(tr('dashboard.snapshot_diff')) + '</h2>';
    html += '<p style="color:var(--muted);font-style:italic;background:var(--bg-soft);border:1px solid var(--border);border-radius:6px;padding:12px 16px">' + esc(tr('dashboard.snapshot_diff_pre')) + '<code style="background:var(--panel);padding:1px 4px;border-radius:2px;font-size:11px">ops snapshot save</code>' + esc(tr('dashboard.snapshot_diff_post')) + '</p>';
  }

  html += '</div>';  // md-view
  mount.innerHTML = html;
  renderOutline();
}

// ---- Voice ----
let _recognition = null;
function toggleVoice() {
  var btn = document.getElementById('brain-mic');
  if (_recognition) { _recognition.stop(); _recognition = null; btn.classList.remove('recording'); return; }
  var SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) { notify(tr('dashboard.voice_not_supported')); return; }
  _recognition = new SR();
  _recognition.lang = 'es-ES';
  btn.classList.add('recording');
  _recognition.onresult = function(e) {
    var transcript = e.results[0][0].transcript;
    document.getElementById('brain-q').value = transcript;
    // #8 Voice → action: parse intent
    var lower = transcript.toLowerCase().trim();
    if (lower.indexOf('a\u00f1ade todo') === 0 || lower.indexOf('a\u00f1adir todo') === 0 || lower.indexOf('nuevo todo') === 0) {
      var content = transcript.replace(/^(a\u00f1ade todo|a\u00f1adir todo|nuevo todo)[\s:]*/i, '').trim();
      if (content) {
        fetch('/api/user_todos', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({ content: content }) });
        notify(tr('dashboard.todo_created') + content);
        return;
      }
    }
    if (lower.indexOf('a\u00f1ade idea') === 0 || lower.indexOf('nueva idea') === 0) {
      var content2 = transcript.replace(/^(a\u00f1ade idea|nueva idea)[\s:]*/i, '').trim();
      if (content2) {
        fetch('/api/ideas', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({ content: content2 }) });
        notify(tr('dashboard.idea_captured') + content2);
        return;
      }
    }
  };
  _recognition.onend = function() { _recognition = null; btn.classList.remove('recording'); };
  _recognition.onerror = function() { _recognition = null; btn.classList.remove('recording'); };
  _recognition.start();
}

// ---- Watch mode ----
function toggleWatch() {
  var btn = document.getElementById('watch-btn');
  if (_watchInterval) {
    clearInterval(_watchInterval); _watchInterval = null;
    btn.classList.remove('active');
    document.getElementById('watch-banner').classList.remove('active');
  } else {
    btn.classList.add('active');
    document.getElementById('watch-banner').classList.add('active');
    _watchInterval = setInterval(function() { loadAll(); }, 30000);
  }
}
document.getElementById('watch-btn').addEventListener('click', toggleWatch);

// ---- Cmd+P palette ----
var _palette = { open: false, results: [], selected: 0 };
function openPalette() {
  document.getElementById('palette').classList.remove('hidden');
  document.getElementById('palette-q').value = '';
  document.getElementById('palette-q').focus();
  _palette.open = true; _palette.results = []; renderPaletteResults();
}
function closePalette() { document.getElementById('palette').classList.add('hidden'); _palette.open = false; }
function renderPaletteResults() {
  var el = document.getElementById('palette-results');
  if (!_palette.results.length) { el.innerHTML = '<div class="empty">' + esc(tr('dashboard.palette_empty')) + '</div>'; return; }
  el.innerHTML = _palette.results.map(function(r, i) {
    return '<div class="pr' + (i === _palette.selected ? ' active' : '') + '" data-idx="' + i + '">'
      + '<span class="src">' + esc(r.source) + '</span>'
      + '<span class="title">' + esc(r.title || r.path.split('/').pop()) + '</span>'
      + '<span class="excerpt">' + esc((r.excerpt || '').slice(0, 80)) + '</span>'
      + '</div>';
  }).join('');
  el.querySelectorAll('.pr').forEach(function(d) {
    d.addEventListener('click', function() { _palette.selected = parseInt(d.dataset.idx); openPaletteResult(); });
  });
}
function openPaletteResult() {
  if (!_palette.results[_palette.selected]) return;
  var r = _palette.results[_palette.selected];
  closePalette();
  notify(r.path + '\n\n' + (r.excerpt || ''));
}
var paletteTimer = null;
document.getElementById('palette-q').addEventListener('input', function(e) {
  clearTimeout(paletteTimer);
  var q = e.target.value.trim();
  if (!q) { _palette.results = []; renderPaletteResults(); return; }
  paletteTimer = setTimeout(async function() {
    try {
      var rows = await fetchJSON('/api/find?q=' + encodeURIComponent(q) + '&n=15');
      _palette.results = rows; _palette.selected = 0; renderPaletteResults();
    } catch (e) {}
  }, 120);
});

// ---- Global hotkeys (Obsidian-style) ----
document.addEventListener('keydown', function(e) {
  var meta = e.metaKey || e.ctrlKey;

  // Cmd+1..7: switch views
  if (meta && e.key >= '1' && e.key <= '7') {
    e.preventDefault();
    var map = { '1': 'files', '2': 'graph', '3': 'brain', '4': 'briefing', '5': 'activity', '6': 'skills', '7': 'calendar', '8': 'teams', '9': 'tasks', '0': 'orgchart', '-': 'hierarchy' };
    setView(map[e.key]);
    return;
  }
  // Cmd+J: toggle theme
  if (meta && e.key === 'j') {
    e.preventDefault();
    toggleTheme();
    return;
  }
  // Cmd+. (Cmd+period): toggle outline panel (audit 2026-06-23)
  if (meta && e.key === '.') {
    e.preventDefault();
    toggleOutline();
    return;
  }
  // Cmd+, (Cmd+comma): toggle activity bar pin (audit 2026-06-23)
  if (meta && e.key === ',') {
    e.preventDefault();
    toggleBarPin();
    return;
  }
  // Cmd+P: command palette
  if (meta && e.key === 'p') {
    e.preventDefault();
    _palette.open ? closePalette() : openPalette();
    return;
  }
  // ?: help
  if (e.key === '?' && !_palette.open && !['INPUT','TEXTAREA'].includes(document.activeElement.tagName)) {
    e.preventDefault();
    document.getElementById('help').classList.remove('hidden');
    return;
  }
  // n: focus brain
  if (e.key === 'n' && !_palette.open && !['INPUT','TEXTAREA'].includes(document.activeElement.tagName)) {
    e.preventDefault();
    setView('brain');
    setTimeout(function() { var bq = document.getElementById('brain-q'); if (bq) bq.focus(); }, 100);
    return;
  }
  // m: voice
  if (e.key === 'm' && !_palette.open && !['INPUT','TEXTAREA'].includes(document.activeElement.tagName)) {
    e.preventDefault();
    if (_view !== 'brain') setView('brain');
    setTimeout(toggleVoice, 100);
    return;
  }
  // Cmd+Shift+I: quick capture
  if (meta && e.shiftKey && e.key === 'I') {
    e.preventDefault();
    openQuickCapture('todo');
    return;
  }
  // Esc
  if (e.key === 'Escape') {
    if (_palette.open) { closePalette(); return; }
    if (!document.getElementById('help').classList.contains('hidden')) {
      document.getElementById('help').classList.add('hidden'); return;
    }
    if (_history.length > 0) { goBack(); return; }
  }
  // Palette navigation
  if (_palette.open) {
    if (e.key === 'ArrowDown') { e.preventDefault(); _palette.selected = Math.min(_palette.selected + 1, _palette.results.length - 1); renderPaletteResults(); }
    if (e.key === 'ArrowUp') { e.preventDefault(); _palette.selected = Math.max(_palette.selected - 1, 0); renderPaletteResults(); }
    if (e.key === 'Enter') {
      e.preventDefault();
      if (meta) {
        var q = document.getElementById('palette-q').value.trim();
        closePalette();
        setView('brain');
        setTimeout(function() { document.getElementById('brain-q').value = q; askBrain(); }, 100);
      } else { openPaletteResult(); }
    }
  }
});
document.getElementById('palette').addEventListener('click', function(e) { if (e.target.id === 'palette') closePalette(); });
document.getElementById('help').addEventListener('click', function(e) { if (e.target.id === 'help') document.getElementById('help').classList.add('hidden'); });

// ---- Mobile sidebar toggle ----
var _sbOpen = false;
function toggleSidebar() {
  _sbOpen = !_sbOpen;
  var sb = document.getElementById('sidebar');
  if (_sbOpen) sb.classList.add('mobile-open');
  else sb.classList.remove('mobile-open');
}

// ---- Quick capture modal (Cmd+Shift+I) ----
var _qcTab = 'todo';
function openQuickCapture(kind) {
  _qcTab = kind || 'todo';
  var overlay = document.getElementById('qc');
  overlay.classList.remove('hidden');
  var tabs = overlay.querySelectorAll('.qc-tab');
  tabs.forEach(function(t) { t.classList.toggle('active', t.dataset.tab === _qcTab); });
  var input = document.getElementById('qc-input');
  setTimeout(function() { input.focus(); }, 50);
}
function closeQuickCapture() {
  document.getElementById('qc').classList.add('hidden');
}
async function qcSubmit() {
  var content = document.getElementById('qc-input').value.trim();
  if (!content) return;
  var proj = document.getElementById('qc-project').value || null;
  try {
    if (_qcTab === 'todo') {
      await fetch('/api/user_todos', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({ content: content, project_key: proj }) });
    } else if (_qcTab === 'idea') {
      await fetch('/api/ideas', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({ content: content, project_key: proj }) });
    } else if (_qcTab === 'note') {
      // Write to vault daily notes
      var notePath = '<vault>/daily/' + new Date().toISOString().slice(0, 10) + '.md';
      // We don't have an endpoint yet; just alert
      notify(tr('dashboard.note_saved') + content);
    }
    document.getElementById('qc-input').value = '';
    closeQuickCapture();
    // Reload current view
    if (_view === 'todo') renderTodoView();
    else if (_view === 'ideas') renderIdeasView();
    else renderMain();
    renderSidebar();
  } catch (e) { notify(tr('dashboard.error_prefix') + e.message); }
}
function qcSwitchTab(kind) {
  _qcTab = kind;
  document.querySelectorAll('.qc-tab').forEach(function(t) { t.classList.toggle('active', t.dataset.tab === kind); });
  var ph = kind === 'todo' ? tr('dashboard.qc_ph_todo') : kind === 'idea' ? tr('dashboard.qc_ph_idea') : tr('dashboard.qc_ph_note');
  document.getElementById('qc-input').placeholder = ph;
}

// The in-app browser only exists inside the desktop app (Tauri IPC).
if (window.__TAURI_INTERNALS__ && document.getElementById('nav-browser')) {
  document.getElementById('nav-browser').hidden = false;
  // Only macOS has the in-app browser: hide the link when the server says no.
  fetch('/api/platform', { credentials: 'same-origin' }).then(function(r) { return r.json(); }).then(function(p) {
    if (p && p.browser && p.browser.available === false) document.getElementById('nav-browser').hidden = true;
  }).catch(function() {});
}

// ---- Service worker (retired) + PWA install ----
// No service worker any more: it served a stale UI after updates (see sw.js).
// Drop any registration left by an older version.
if ('serviceWorker' in navigator && navigator.serviceWorker.getRegistrations) {
  navigator.serviceWorker.getRegistrations().then(function(rs) {
    rs.forEach(function(r) { r.unregister(); });
  }).catch(function() {});
}
let _deferredInstall = null;
window.addEventListener('beforeinstallprompt', function(e) {
  e.preventDefault();
  _deferredInstall = e;
  var btn = document.getElementById('install-btn');
  if (btn) btn.hidden = false;
});
window.addEventListener('appinstalled', function() {
  _deferredInstall = null;
  var btn = document.getElementById('install-btn');
  if (btn) btn.hidden = true;
});
var installBtn = document.getElementById('install-btn');
if (installBtn) {
  installBtn.addEventListener('click', async function() {
    if (!_deferredInstall) {
      notify(tr('dashboard.install_hint'));
      return;
    }
    _deferredInstall.prompt();
    var c = await _deferredInstall.userChoice;
    if (c && c.outcome === 'accepted') installBtn.hidden = true;
    _deferredInstall = null;
  });
}

// ---- Load all data and render ----
async function loadAll() {
  try {
    // The app opens on what needs the person. Only the first load decides:
    // after that the person chose a view and is left where they are.
    if (!_landingChosen) {
      _landingChosen = true;
      try {
        var nowData = await fetchJSON('/api/now');
        setNowBadge(nowData.needs_you || 0);
        // The panel opens on the answer when there is one: something waiting
        // for the person, or something worth a look. A quiet workspace opens
        // where it always did.
        if ((nowData.asks || 0) > 0 && _view === 'files' && !_currentProject && !_viewAsked) {
          _view = 'now';
        }
      } catch (e) { /* the panel opens as usual */ }
    }
    var data = await Promise.all([
      fetchJSON('/api/stats'),
      fetchJSON('/api/projects'),
      fetchJSON('/api/playbooks'),
      fetchJSON('/api/todos?project=&n=40'),
      fetchJSON('/api/urls'),
      fetchJSON('/api/brain/providers'),
      fetchJSON('/api/brain/templates'),
      fetchJSON('/api/tags'),
    ]);
    _allData = { stats: data[0] };
    _projects = data[1]; _playbooks = data[2]; _todos = data[3]; _urls = data[4]; _providers = data[5]; _templates = data[6];
    _allTags = data[7];
    refreshApprovalsBadge();
    refreshNowBadge();

    // Update status bar
    document.getElementById('sb-docs').textContent = data[0].total.toLocaleString();
    document.getElementById('sb-projects').textContent = data[1].length;
    // Populate QC project select
    var qcProj = document.getElementById('qc-project');
    if (qcProj && qcProj.options.length <= 1) {
      qcProj.innerHTML = '<option value="">' + esc(tr('common.qc_no_project')) + '</option>' +
        data[1].map(function(p) { return '<option value="' + esc(p.key) + '">' + esc(p.name) + '</option>'; }).join('');
    }
    var upCount = data[4].filter(function(u){return u.ok;}).length;
    document.getElementById('sb-urls').innerHTML = '<span class="dot ' + (upCount === data[4].length ? 'ok' : 'bad') + '"></span> ' + upCount + '/' + data[4].length + ' ' + esc(tr('common.up'));
    var avail = data[5].filter(function(p){return p.available;});
    document.getElementById('sb-brain').textContent = avail.length > 0 ? avail[0].name : tr('common.no_provider');
    document.getElementById('sb-status').innerHTML = '<span class="dot ok"></span> ' + esc(tr('common.running')) + ' · ' + new Date().toLocaleTimeString();

    renderSidebar();
    renderMain();
    renderOutline();
  } catch (e) {
    console.error('loadAll:', e);
    // Show error in UI for debugging
    try {
      var main = document.getElementById('main-content');
      if (main) {
        main.innerHTML = '<div class="md-view"><h1>' + esc(tr('dashboard.error_loading_dashboard')) + '</h1><div style="background:#fee2e2;border:1px solid #dc2626;padding:16px;border-radius:6px;color:#7f1d1d;margin-top:20px"><pre style="font-size:12px;white-space:pre-wrap">' + (e.stack || e.message || String(e)) + '</pre></div></div>';
      }
    } catch(_) {}
  }
}

// === Tasks view (the execution loop) ===

// === Calendar view: monthly view of todos with due dates ===

async function renderCalendarView() {
  var main = document.getElementById('main-content');
  document.getElementById('breadcrumb').innerHTML = '<span>' + esc(tr('views.calendar')) + '</span>';
  main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.loading_ellipsis')) + '</div>';
  try {
    var data = await fetchJSON('/api/calendar');
    renderCalendar(main, data);
  } catch (e) {
    main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.error_prefix')) + esc(e.message) + '</div>';
  }
}

function renderCalendar(mount, data) {
  var month = data.month || new Date().toISOString().slice(0, 7);  // YYYY-MM
  var rows = data.rows || [];
  var byDay = {};
  rows.forEach(function(r) {
    if (r.due_date_iso) byDay[r.due_date_iso] = byDay[r.due_date_iso] || [];
    if (r.due_date_iso) byDay[r.due_date_iso].push(r);
  });

  // First day of the month + number of days
  var parts = month.split('-');
  var y = parseInt(parts[0]);
  var m = parseInt(parts[1]) - 1;  // 0-indexed
  var first = new Date(y, m, 1);
  var last = new Date(y, m + 1, 0);
  var startWeekday = (first.getDay() + 6) % 7;  // Monday=0
  var numDays = last.getDate();
  var monthName = first.toLocaleString('en', { month: 'long', year: 'numeric' });

  // Group tasks by day (some rows may not have due_date_iso)
  var today = new Date().toISOString().slice(0, 10);

  var html = '<div class="md-view">';
  html += '<h1>' + esc(tr('dashboard.calendar_title')) + ' <span style="color:var(--muted);font-weight:400;font-size:14px">' + esc(tr(rows.length === 1 ? 'dashboard.calendar_stats_one' : 'dashboard.calendar_stats_many', { month: monthName, count: rows.length })) + '</span></h1>';

  // Nav
  var prevMonth = new Date(y, m - 1, 1);
  var nextMonth = new Date(y, m + 1, 1);
  html += '<div style="display:flex;gap:8px;margin:8px 0 16px;align-items:center">';
  html += '<button data-cal-nav="' + prevMonth.toISOString().slice(0, 7) + '" style="background:var(--bg-soft);border:1px solid var(--border);color:var(--ink);padding:4px 10px;border-radius:4px;cursor:pointer">← ' + prevMonth.toLocaleString('en', { month: 'short' }) + '</button>';
  html += '<span style="flex:1;text-align:center;font-weight:500">' + esc(monthName) + '</span>';
  html += '<button data-cal-nav="' + nextMonth.toISOString().slice(0, 7) + '" style="background:var(--bg-soft);border:1px solid var(--border);color:var(--ink);padding:4px 10px;border-radius:4px;cursor:pointer">' + nextMonth.toLocaleString('en', { month: 'short' }) + ' →</button>';
  html += '</div>';

  // Calendar grid
  html += '<div style="background:var(--panel);border:1px solid var(--border);border-radius:8px;overflow:hidden">';
  html += '<div style="display:grid;grid-template-columns:repeat(7,1fr);background:var(--bg-soft);border-bottom:1px solid var(--border)">';
  [tr('dashboard.day_mon'), tr('dashboard.day_tue'), tr('dashboard.day_wed'), tr('dashboard.day_thu'), tr('dashboard.day_fri'), tr('dashboard.day_sat'), tr('dashboard.day_sun')].forEach(function(d) {
    html += '<div style="padding:8px;font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:0.5px;text-align:center;font-weight:500">' + esc(d) + '</div>';
  });
  html += '</div>';
  html += '<div style="display:grid;grid-template-columns:repeat(7,1fr);gap:1px;background:var(--border)">';
  // Empty cells before the first day
  for (var i = 0; i < startWeekday; i++) {
    html += '<div style="background:var(--bg);min-height:80px"></div>';
  }
  // Day cells
  for (var day = 1; day <= numDays; day++) {
    var dateStr = y + '-' + String(m + 1).padStart(2, '0') + '-' + String(day).padStart(2, '0');
    var isToday = dateStr === today;
    var isWeekend = ((day + startWeekday - 1) % 7) >= 5;
    var tasks = byDay[dateStr] || [];
    var cellBg = isToday ? 'rgba(124,58,237,0.10)' : (isWeekend ? 'var(--bg-soft)' : 'var(--bg)');
    var borderLeft = isToday ? 'border-left:3px solid var(--brand)' : '';
    html += '<div style="background:' + cellBg + ';min-height:80px;padding:6px 8px;cursor:pointer;position:relative;overflow:hidden;' + borderLeft + '" data-cal-day="' + dateStr + '">';
    html += '<div style="font-size:11px;color:' + (isToday ? 'var(--brand)' : 'var(--soft)') + ';font-weight:' + (isToday ? '600' : '400') + ';margin-bottom:4px">' + day + (isToday ? esc(tr('dashboard.today_marker')) : '') + '</div>';
    tasks.slice(0, 3).forEach(function(t) {
      var prioColor = t.priority === 1 ? '#ef4444' : t.priority === 2 ? '#f59e0b' : 'var(--blue)';
      html += '<div style="font-size:10px;color:var(--ink);background:' + prioColor + '22;border-left:2px solid ' + prioColor + ';padding:2px 4px;border-radius:2px;margin-bottom:2px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="' + esc(t.content) + '">';
      if (t.project_key) html += '<span style="color:var(--muted)">' + esc(t.project_key) + ' · </span>';
      html += esc(t.content.slice(0, 30));
      html += '</div>';
    });
    if (tasks.length > 3) {
      html += '<div style="font-size:10px;color:var(--muted);margin-top:2px">' + esc(tr('dashboard.more_count', { n: tasks.length - 3 })) + '</div>';
    }
    html += '</div>';
  }
  // Empty cells after the last day to fill the week
  var trailing = (7 - ((numDays + startWeekday) % 7)) % 7;
  for (var j = 0; j < trailing; j++) {
    html += '<div style="background:var(--bg);min-height:80px"></div>';
  }
  html += '</div>';  // end grid
  html += '</div>';  // end panel

  // Tasks with NO due_date
  var noDue = rows.filter(function(r) { return !r.due_date_iso; });
  if (noDue.length) {
    html += '<h2 style="margin-top:24px">' + esc(tr('dashboard.without_due_date')) + ' <span style="color:var(--muted);font-weight:400;font-size:13px">— ' + noDue.length + '</span></h2>';
    html += '<div style="background:var(--panel);border:1px solid var(--border);border-radius:8px;padding:8px">';
    noDue.slice(0, 20).forEach(function(t) {
      html += '<div style="padding:6px 8px;border-bottom:1px solid var(--border);font-size:13px;display:flex;align-items:center;gap:8px">';
      if (t.project_key) html += '<span class="pill" style="background:var(--bg-active);color:var(--blue);font-size:10px">' + esc(t.project_key) + '</span>';
      html += '<span style="flex:1;color:var(--ink)">' + esc(t.content) + '</span>';
      html += '<span style="color:var(--muted);font-size:11px">' + esc(t.status) + '</span>';
      html += '</div>';
    });
    if (noDue.length > 20) {
      html += '<div style="padding:6px 8px;color:var(--muted);font-size:11px">' + esc(tr('dashboard.more_count_spaced', { n: noDue.length - 20 })) + '</div>';
    }
    html += '</div>';
  }

  html += '</div>';  // end md-view

  mount.innerHTML = html;
  renderOutline();

  // Nav buttons
  mount.querySelectorAll('[data-cal-nav]').forEach(function(btn) {
    btn.addEventListener('click', function() {
      var targetMonth = btn.dataset.calNav;
      fetch('/api/calendar?month=' + targetMonth)
        .then(function(r) { return r.json(); })
        .then(function(d) { renderCalendar(mount, d); })
        .catch(function(e) { notify(tr('dashboard.nav_failed') + e.message); });
    });
  });
  // Day click -> jump to todo
  mount.querySelectorAll('[data-cal-day]').forEach(function(cell) {
    cell.addEventListener('click', function() {
      var date = cell.dataset.calDay;
      // Open the todo view filtered to this day (best effort)
      setView('todo');
    });
  });
}
async function renderTasksView() {
  var main = document.getElementById('main-content');
  document.getElementById('breadcrumb').innerHTML = '<span>' + esc(tr('views.tasks')) + '</span>';
  main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.loading_ellipsis')) + '</div>';
  try {
    var data = await fetchJSON('/api/tasks?limit=100');
    var stats = data.summary || { total: 0, by_status: {}, runs_total: 0, runs_done: 0, artifacts: 0 };
    var rows = data.rows || [];

    // Load team members for the agent picker
    if (!_members || !_members.length) await refreshMembers();
    var agents = (_members || []).filter(function(m) { return m.type === 'ai_agent'; });

    var html = '<div class="md-view">';
    html += '<h1>' + esc(tr('dashboard.tasks_title')) + ' <span style="color:var(--muted);font-weight:400;font-size:14px">' + esc(tr('dashboard.tasks_stats', { total: stats.total, runs: stats.runs_done || 0, artifacts: stats.artifacts || 0 })) + '</span></h1>';
    html += '<p style="color:var(--muted);font-size:13px;margin-bottom:16px">' + esc(tr('dashboard.tasks_intro')) + '</p>';

    // New task form
    html += '<form id="new-task-form" style="background:var(--bg-soft);border:1px solid var(--border);border-radius:8px;padding:16px;margin-bottom:20px">';
    html += '<div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-bottom:8px">';
    html += '<input id="nt-title" placeholder="' + esc(tr('dashboard.task_title_ph')) + '" required style="background:var(--bg);border:1px solid var(--border);padding:8px 12px;border-radius:4px;font-size:14px;color:var(--ink)">';
    html += '<select id="nt-project" style="background:var(--bg);border:1px solid var(--border);padding:8px 12px;border-radius:4px;font-size:14px;color:var(--ink)"><option value="">' + esc(tr('common.qc_no_project')) + '</option>' + _projects.map(function(p) { return '<option value="' + esc(p.key) + '">' + esc(p.name) + '</option>'; }).join('') + '</select>';
    html += '</div>';
    html += '<div style="display:grid;grid-template-columns:2fr 1fr;gap:8px;margin-bottom:8px">';
    html += '<textarea id="nt-prompt" placeholder="' + esc(tr('dashboard.task_prompt_ph')) + '" required rows="3" style="background:var(--bg);border:1px solid var(--border);padding:8px 12px;border-radius:4px;font-size:14px;color:var(--ink);resize:vertical"></textarea>';
    html += '<div style="display:flex;flex-direction:column;gap:6px">';
    html += '<select id="nt-agent" style="background:var(--bg);border:1px solid var(--border);padding:6px 10px;border-radius:4px;font-size:12px;color:var(--ink)"><option value="">' + esc(tr('dashboard.auto_pick_agent')) + '</option>' + agents.map(function(a) { return '<option value="' + a.id + '">' + esc(a.name) + (a.model ? ' (' + esc(a.model) + ')' : '') + '</option>'; }).join('') + '</select>';
    html += '<select id="nt-provider" style="background:var(--bg);border:1px solid var(--border);padding:6px 10px;border-radius:4px;font-size:12px;color:var(--ink)"><option value="">' + esc(tr('dashboard.default')) + '</option><option value="ollama">' + esc(tr('dashboard.ollama_local')) + '</option><option value="anthropic">anthropic</option><option value="openai">openai</option><option value="mock">mock</option></select>';
    html += '</div></div>';
    html += '<div style="display:flex;gap:8px;align-items:center">';
    html += '<button type="submit" style="background:var(--blue);color:white;border:0;padding:8px 18px;border-radius:4px;cursor:pointer;font-weight:500">' + esc(tr('dashboard.delegate_to_agent')) + '</button>';
    html += '<span style="color:var(--muted);font-size:11px">' + esc(tr('dashboard.task_form_note_pre')) + 'vault/_agents/&lt;project&gt;/' + esc(tr('dashboard.task_form_note_post')) + '</span>';
    html += '</div>';
    html += '</form>';

    // Tasks list
    if (rows.length === 0) {
      html += '<div style="background:var(--bg-soft);border:1px dashed var(--border);border-radius:8px;padding:40px;text-align:center;color:var(--muted)">' + esc(tr('dashboard.no_tasks_yet')) + '</div>';
    } else {
      html += '<div style="display:grid;gap:8px">';
      rows.forEach(function(t) {
        var statusColor = { 'done': 'var(--green)', 'running': 'var(--blue)', 'error': '#ef4444', 'needs_approval': 'var(--yellow)', 'queued': 'var(--muted)' }[t.status] || 'var(--muted)';
        var statusIcon  = { 'done': '✓', 'running': '⏳', 'error': '✗', 'needs_approval': '⚠', 'queued': '◌' }[t.status] || '·';
        html += '<div data-task-id="' + t.id + '" style="background:var(--bg);border:1px solid var(--border);border-left:4px solid ' + statusColor + ';border-radius:6px;padding:12px 16px;cursor:pointer">';
        html += '<div style="display:flex;align-items:center;gap:8px;margin-bottom:4px">';
        html += '<span style="font-size:14px;color:' + statusColor + '">' + statusIcon + '</span>';
        html += '<div style="flex:1;font-size:14px;font-weight:500;color:var(--ink)">' + esc(t.title) + '</div>';
        if (t.project_key) html += '<span class="pill" style="background:var(--bg-active);color:var(--blue);font-size:10px;padding:1px 6px">' + esc(t.project_key) + '</span>';
        html += '<span style="font-size:10px;color:' + statusColor + ';text-transform:uppercase;letter-spacing:0.5px">' + t.status + '</span>';
        html += '</div>';
        if (t.output_summary) {
          html += '<div style="font-size:12px;color:var(--ink-soft);margin-top:4px;line-height:1.5;overflow:hidden;text-overflow:ellipsis;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical">' + esc(ProviderErrors.friendly(t.output_summary)) + '</div>';
        }
        html += '<div style="display:flex;gap:12px;font-size:10px;color:var(--muted);margin-top:6px">';
        if (t.provider) html += '<span>' + esc(t.provider) + '/' + esc(t.model || 'auto') + '</span>';
        html += '<span>' + formatTime(t.updated_at) + '</span>';
        html += '</div>';
        html += '</div>';
      });
      html += '</div>';
    }

    html += '</div>';
    main.innerHTML = html;
    renderOutline();

    // Wire form
    var f = document.getElementById('new-task-form');
    if (f) f.addEventListener('submit', async function(e) {
      e.preventDefault();
      var payload = {
        title: document.getElementById('nt-title').value.trim(),
        prompt: document.getElementById('nt-prompt').value.trim(),
        project_key: document.getElementById('nt-project').value || null,
        agent_member_id: document.getElementById('nt-agent').value ? parseInt(document.getElementById('nt-agent').value) : null,
        provider: document.getElementById('nt-provider').value || null,
      };
      if (!payload.title || !payload.prompt) return;
      try {
        var r = await fetch('/api/tasks', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
        if (!r.ok) throw new Error('HTTP ' + r.status);
        document.getElementById('nt-title').value = '';
        document.getElementById('nt-prompt').value = '';
        // Poll once after 6s to show the result
        setTimeout(renderTasksView, 6000);
        renderTasksView();
      } catch (e) { notify(tr('dashboard.failed_create_task') + e.message); }
    });

    // Wire task click -> show runs
    main.querySelectorAll('[data-task-id]').forEach(function(el) {
      el.addEventListener('click', function() { renderTaskDetail(parseInt(el.dataset.taskId)); });
    });
  } catch (e) {
    main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.error_prefix')) + esc(e.message) + '</div>';
  }
}

// === Task stream (SSE) ===
// Renders a live log of a task run via Server-Sent Events.

// === Org chart view: visual hierarchy of humans + AI agents per project ===

async function renderOrgChartView() {
  var main = document.getElementById('main-content');
  document.getElementById('breadcrumb').innerHTML = '<span>' + esc(tr('sidebar.orgchart')) + '</span>';
  main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.loading_ellipsis')) + '</div>';
  try {
    var data = await fetchJSON('/api/orgchart');
    renderOrgChartMount(main, data);
  } catch (e) {
    main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.error_prefix')) + esc(e.message) + '</div>';
  }
}

function renderOrgChartMount(mount, data) {
  var stats = data.stats || {};
  var projects = data.projects || [];
  var orphans = (data.orphans && data.orphans.teams) || [];

  var html = '<div class="md-view">';

  // Header
  html += '<h1>' + esc(tr('dashboard.orgchart_title')) + ' <span style="color:var(--muted);font-weight:400;font-size:14px">' +
    esc(tr('dashboard.orgchart_stats', { projects: stats.total_projects, teams: stats.total_teams, members: stats.total_members, humans: stats.humans, ai: stats.ai_agents, sys: stats.systems })) + '</span></h1>';

  // Stats bar
  html += '<div style="display:flex;flex-wrap:wrap;gap:10px;margin-bottom:24px;padding:12px 16px;background:var(--bg-soft);border:1px solid var(--border);border-radius:6px">';
  function stat(label, value, color) {
    return '<div style="display:flex;flex-direction:column;align-items:flex-start;min-width:90px"><span style="font-size:18px;font-weight:600;color:' + (color || 'var(--ink)') + '">' + value + '</span><span style="font-size:10px;color:var(--muted);text-transform:uppercase;letter-spacing:0.5px">' + label + '</span></div>';
  }
  html += stat(tr('dashboard.stat_active'), stats.active, 'var(--green)');
  html += stat(tr('dashboard.stat_paused'), stats.paused, 'var(--yellow)');
  html += stat(tr('dashboard.avg_workload'), stats.avg_workload);
  html += stat(tr('dashboard.max_workload'), stats.max_workload, stats.max_workload > 5 ? '#ef4444' : 'var(--ink)');
  html += '</div>';

  // Legend
  html += '<div style="display:flex;gap:14px;margin-bottom:16px;font-size:11px;color:var(--muted);flex-wrap:wrap">';
  html += '<span><span style="color:#7c3aed">■</span> ' + esc(tr('dashboard.legend_ai_agent')) + '</span>';
  html += '<span><span style="color:#16a34a">■</span> ' + esc(tr('dashboard.legend_human')) + '</span>';
  html += '<span><span style="color:#6b6b75">■</span> ' + esc(tr('dashboard.legend_system')) + '</span>';
  html += '<span><span style="color:var(--blue)">━</span> ' + esc(tr('dashboard.legend_project_team')) + '</span>';
  html += '<span style="margin-left:auto">' + esc(tr('dashboard.click_member_profile')) + '</span>';
  html += '</div>';

  // Tree
  html += '<div class="org-tree">';

  // Level 0: Projects
  for (var pi = 0; pi < projects.length; pi++) {
    var p = projects[pi];
    if (!p.teams || !p.teams.length) continue;
    html += '<div class="org-project">';
    html += '  <div class="org-project-header" style="border-left:4px solid var(--brand)">';
    html += '    <div class="org-project-name">' + esc(p.name) + '</div>';
    html += '    <div class="org-project-meta">' + esc(tr('dashboard.orgchart_project_meta', { teams: p.team_count, members: p.member_count })) + '</div>';
    html += '  </div>';

    // Connector
    html += '  <div class="org-connector-v"></div>';

    // Level 1: Teams
    html += '  <div class="org-teams">';
    for (var ti = 0; ti < p.teams.length; ti++) {
      var t = p.teams[ti];
      var typeColor = t.type === 'ai_squad' ? 'var(--cl-accent)' : t.type === 'human_team' ? 'var(--cl-ok)' : 'var(--cl-info)';
      var typeLabel = t.type === 'ai_squad' ? tr('dashboard.team_type_ai_squad') : t.type === 'human_team' ? tr('dashboard.team_type_human') : tr('dashboard.team_type_mixed');
      html += '    <div class="org-team" style="border-top:3px solid ' + typeColor + '">';
      html += '      <div class="org-team-header">';
      html += '        <div class="org-team-name">' + esc(t.icon || '·') + ' ' + esc(t.name) + '</div>';
      html += '        <div class="org-team-type" style="color:' + typeColor + '">' + typeLabel + '</div>';
      html += '      </div>';

      // Level 2: Members
      if (t.members && t.members.length) {
        html += '      <div class="org-members">';
        for (var mi = 0; mi < t.members.length; mi++) {
          var m = t.members[mi];
          var mColor = m.type === 'ai_agent' ? '#7c3aed' : m.type === 'human' ? '#16a34a' : '#6b6b75';
          var mIcon  = m.type === 'ai_agent' ? '🤖' : m.type === 'system' ? '⚙' : '👤';
          var statusColor = m.status === 'active' ? 'var(--green)' : m.status === 'paused' ? 'var(--yellow)' : 'var(--muted)';
          var wl = m.workload || 0;
          var wlColor = wl === 0 ? 'var(--muted)' : wl < 3 ? 'var(--green)' : wl < 6 ? 'var(--yellow)' : '#ef4444';
          html += '        <div class="org-member" data-member-id="' + m.id + '" style="border-left:3px solid ' + mColor + '">';
          html += '          <div class="org-member-icon">' + mIcon + '</div>';
          html += '          <div class="org-member-body">';
          html += '            <div class="org-member-name">' + esc(m.name) + '</div>';
          html += '            <div class="org-member-role">' + esc(m.role || '—') + (m.model ? ' · <span class="mono">' + esc(m.model) + '</span>' : '') + '</div>';
          html += '            <div class="org-member-foot">';
          html += '              <span class="org-status" style="background:' + statusColor + '"></span><span style="color:' + statusColor + '">' + esc(m.status) + '</span>';
          html += '              <span style="margin-left:auto;color:' + wlColor + '">☑ ' + wl + '</span>';
          html += '            </div>';
          html += '          </div>';
          html += '        </div>';
        }
        html += '      </div>';
      } else {
        html += '      <div style="padding:8px 12px;color:var(--muted);font-size:11px;font-style:italic">' + esc(tr('dashboard.no_members_yet')) + '</div>';
      }
      html += '    </div>';
    }
    html += '  </div>';
    html += '</div>';
  }

  // Orphans
  if (orphans.length) {
    html += '<div class="org-project">';
    html += '  <div class="org-project-header" style="border-left:4px solid var(--muted)">';
    html += '    <div class="org-project-name">' + esc(tr('dashboard.orphan_teams')) + '</div>';
    html += '    <div class="org-project-meta">' + esc(tr('dashboard.orphan_teams_meta', { n: orphans.length })) + '</div>';
    html += '  </div>';
    html += '  <div class="org-connector-v"></div>';
    html += '  <div class="org-teams">';
    for (var oi = 0; oi < orphans.length; oi++) {
      var ot = orphans[oi];
      html += '    <div class="org-team" style="border-top:3px solid var(--muted)">';
      html += '      <div class="org-team-header">';
      html += '        <div class="org-team-name">' + esc(ot.icon || '·') + ' ' + esc(ot.name) + '</div>';
      html += '        <div class="org-team-type" style="color:var(--muted)">' + esc(ot.type) + '</div>';
      html += '      </div>';
      if (ot.members && ot.members.length) {
        html += '      <div class="org-members">';
        for (var omi = 0; omi < ot.members.length; omi++) {
          var om = ot.members[omi];
          var oIcon = om.type === 'ai_agent' ? '🤖' : om.type === 'system' ? '⚙' : '👤';
          html += '        <div class="org-member" data-member-id="' + om.id + '" style="border-left:3px solid var(--muted)">';
          html += '          <div class="org-member-icon">' + oIcon + '</div>';
          html += '          <div class="org-member-body"><div class="org-member-name">' + esc(om.name) + '</div></div>';
          html += '        </div>';
        }
        html += '      </div>';
      }
      html += '    </div>';
    }
    html += '  </div>';
    html += '</div>';
  }

  html += '</div>';  // .org-tree
  html += '</div>';  // .md-view

  mount.innerHTML = html;
  renderOutline();

  // Click member → drill into existing member view
  mount.querySelectorAll('[data-member-id]').forEach(function(el) {
    el.addEventListener('click', function() {
      renderMemberView(parseInt(el.dataset.memberId));
    });
  });
}
// === Hierarchy view (CEO → VP → Director → Manager → Agent) ===

async function renderHierarchyView() {
  var main = document.getElementById('main-content');
  document.getElementById('breadcrumb').innerHTML = '<span>' + esc(tr('sidebar.hierarchy')) + '</span>';
  main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.loading_ellipsis')) + '</div>';
  try {
    var data = await fetchJSON('/api/hierarchy');
    renderHierarchy(main, data);
  } catch (e) {
    main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.error_prefix')) + esc(e.message) + '</div>';
  }
}

var LEVEL_ICONS = { ceo: '👑', vp: '🎖', director: '🏢', manager: '👔', agent: '🤖', observer: '👀' };
var LEVEL_COLORS = {
  ceo:      { bg: 'rgba(245,158,11,0.15)',  fg: '#f59e0b', border: '#f59e0b' },
  vp:       { bg: 'rgba(124,58,237,0.15)',  fg: '#7c3aed', border: '#7c3aed' },
  director: { bg: 'rgba(59,130,246,0.15)',  fg: '#3b82f6', border: '#3b82f6' },
  manager:  { bg: 'rgba(20,184,166,0.15)',  fg: '#14b8a6', border: '#14b8a6' },
  agent:    { bg: 'rgba(107,114,128,0.10)', fg: '#a1a1aa', border: '#6b7280' },
  observer: { bg: 'rgba(107,114,128,0.05)', fg: '#6b7280', border: '#6b7280' },
};

function renderHierarchy(mount, data) {
  var html = '<div class="md-view">';
  html += '<h1>' + esc(tr('dashboard.hierarchy_title')) + ' <span style="color:var(--muted);font-weight:400;font-size:14px">' + esc(tr('dashboard.hierarchy_levels')) + '</span></h1>';

  // Balance suggestions banner
  if (data.balance_suggestions && data.balance_suggestions.length) {
    html += '<div style="background:rgba(245,158,11,0.10);border:1px solid #f59e0b;border-radius:6px;padding:10px 14px;margin-bottom:16px;font-size:12px;color:var(--ink-soft)">';
    html += '<strong style="color:#f59e0b">' + esc(tr('dashboard.balance_suggestions')) + '</strong><ul style="margin:4px 0 0 16px;padding:0">';
    data.balance_suggestions.forEach(function(s) {
      html += '<li>' + esc(s.message) + '</li>';
    });
    html += '</ul></div>';
  }

  // Legend
  html += '<div style="display:flex;gap:10px;margin-bottom:20px;font-size:11px;color:var(--muted);flex-wrap:wrap;align-items:center">';
  Object.keys(LEVEL_ICONS).forEach(function(lv) {
    var c = LEVEL_COLORS[lv];
    html += '<span style="background:' + c.bg + ';color:' + c.fg + ';padding:3px 8px;border-radius:3px;border:1px solid ' + c.border + '">' + LEVEL_ICONS[lv] + ' ' + lv + '</span>';
  });
  html += '<span style="margin-left:auto">' + esc(tr('dashboard.hierarchy_legend')) + '</span>';
  html += '</div>';

  // Render the tree
  html += '<div class="hier-tree">';
  (data.tree || []).forEach(function(root) {
    html += renderHierNode(root, 0);
  });
  html += '</div>';

  html += '</div>';

  mount.innerHTML = html;
  renderOutline();

  // Wire chat buttons
  mount.querySelectorAll('[data-chat-member]').forEach(function(btn) {
    btn.addEventListener('click', function(e) {
      e.stopPropagation();
      openChatDrawer(parseInt(btn.dataset.chatMember), btn.dataset.chatName);
    });
  });
  // Wire add-report buttons
  mount.querySelectorAll('[data-add-report]').forEach(function(btn) {
    btn.addEventListener('click', function(e) {
      e.stopPropagation();
      openAddReportDrawer(parseInt(btn.dataset.addReport), btn.dataset.addName);
    });
  });
  // The actions of a card stop the click of the card. They used to carry an
  // inline handler (onclick="event.stopPropagation()"), which does not run
  // under a strict CSP.
  mount.querySelectorAll('[data-stop]').forEach(function(el) {
    el.addEventListener('click', function(e) { e.stopPropagation(); });
  });
  // Wire profile clicks
  mount.querySelectorAll('[data-profile-member]').forEach(function(el) {
    el.addEventListener('click', function(e) {
      if (e.target.closest('[data-chat-member],[data-add-report]')) return;
      renderMemberView(parseInt(el.dataset.profileMember));
    });
  });
}

function renderHierNode(node, depth) {
  var lv = node.level || 'agent';
  var c = LEVEL_COLORS[lv] || LEVEL_COLORS.agent;
  var statusColor = node.status === 'active' ? 'var(--green)' : node.status === 'paused' ? 'var(--yellow)' : 'var(--muted)';
  var wlColor = (node.workload || 0) === 0 ? 'var(--muted)' : (node.workload || 0) < 3 ? 'var(--green)' : (node.workload || 0) < 6 ? 'var(--yellow)' : '#ef4444';
  var hasReports = (node.reports || []).length > 0;
  var indent = depth * 32;

  var html = '<div class="hier-node" data-profile-member="' + node.id + '" style="margin-left:' + indent + 'px;background:' + c.bg + ';border:1px solid ' + c.border + ';border-radius:8px;padding:10px 14px;margin-bottom:6px;display:flex;align-items:center;gap:12px;cursor:pointer;transition:transform 0.1s">';
  // Hierarchy level line on the left
  if (depth > 0) {
    html += '<div style="position:absolute;left:-' + (indent/2) + 'px;top:0;bottom:0;width:1px;background:' + c.border + '33"></div>';
  }
  // Icon
  html += '<div style="font-size:24px;width:36px;text-align:center">' + (LEVEL_ICONS[lv] || '·') + '</div>';
  // Body
  html += '<div style="flex:1;min-width:0">';
  html += '  <div style="display:flex;align-items:baseline;gap:8px;flex-wrap:wrap">';
  html += '    <span style="font-size:15px;font-weight:600;color:var(--ink)">' + esc(node.name) + '</span>';
  html += '    <span style="font-size:10px;color:' + c.fg + ';text-transform:uppercase;letter-spacing:0.5px;font-weight:500">' + lv + '</span>';
  if (node.role && node.role !== lv) {
    html += '    <span style="font-size:11px;color:var(--muted)">' + esc(tr('dashboard.role_label')) + esc(node.role) + '</span>';
  }
  if (node.model) {
    html += '    <span style="font-size:10px;color:var(--brand2);font-family:SF Mono,monospace">' + esc(node.model) + '</span>';
  }
  html += '  </div>';
  if (hasReports) {
    html += '  <div style="font-size:11px;color:var(--muted);margin-top:2px">' + esc(tr(node.reports.length === 1 ? 'dashboard.reports_count_one' : 'dashboard.reports_count_many', { n: node.reports.length })) + '</div>';
  }
  html += '</div>';
  // Status
  html += '<div style="display:flex;align-items:center;gap:6px;font-size:10px">';
  html += '  <span style="width:6px;height:6px;border-radius:50%;background:' + statusColor + ';display:inline-block"></span>';
  html += '  <span style="color:' + statusColor + '">' + esc(node.status || '?') + '</span>';
  html += '  <span style="color:' + wlColor + ';margin-left:8px">☑ ' + (node.workload || 0) + '</span>';
  html += '</div>';
  // Actions
  html += '<div data-stop style="display:flex;gap:4px;margin-left:8px">';
  html += '  <button data-chat-member="' + node.id + '" data-chat-name="' + esc(node.name) + '" title="' + esc(tr('dashboard.chat_with_title', { name: node.name })) + '" style="background:' + c.bg + ';border:1px solid ' + c.border + ';color:' + c.fg + ';padding:4px 10px;border-radius:4px;cursor:pointer;font-size:12px">💬</button>';
  if (lv === 'ceo' || lv === 'vp' || lv === 'director' || lv === 'manager') {
    html += '  <button data-add-report="' + node.id + '" data-add-name="' + esc(node.name) + '" title="' + esc(tr('dashboard.add_subagent_title')) + '" style="background:' + c.bg + ';border:1px solid ' + c.border + ';color:' + c.fg + ';padding:4px 10px;border-radius:4px;cursor:pointer;font-size:12px">➕</button>';
  }
  html += '</div>';
  html += '</div>';

  // Children
  if (hasReports) {
    html += '<div class="hier-children" style="margin-left:16px;position:relative;padding-left:0">';
    node.reports.forEach(function(child) {
      html += renderHierNode(child, depth + 1);
    });
    html += '</div>';
  }
  return html;
}

// === Chat drawer (right side) ===

function openChatDrawer(memberId, memberName) {
  // Close any existing drawer
  var existing = document.getElementById('chat-drawer');
  if (existing) existing.remove();
  var drawer = document.createElement('div');
  drawer.id = 'chat-drawer';
  drawer.style.cssText = 'position:fixed;top:0;right:0;bottom:0;width:480px;max-width:90vw;background:var(--panel);border-left:1px solid var(--border);box-shadow:-8px 0 24px rgba(0,0,0,0.4);z-index:100;display:flex;flex-direction:column';
  drawer.innerHTML =
    '<div style="padding:14px 18px;border-bottom:1px solid var(--border);display:flex;align-items:center;gap:10px;background:var(--bg-soft)">' +
      '<div style="font-size:18px">💬</div>' +
      '<div style="flex:1"><div style="font-size:14px;font-weight:600;color:var(--ink)">' + esc(tr('dashboard.chat_with', { name: memberName })) + '</div><div id="chat-drawer-status" style="font-size:11px;color:var(--muted)">' + esc(tr('dashboard.connecting')) + '</div></div>' +
      '<button id="chat-drawer-close" style="background:transparent;border:0;color:var(--ink);cursor:pointer;font-size:18px;padding:2px 6px">×</button>' +
    '</div>' +
    '<div id="chat-drawer-messages" style="flex:1;overflow-y:auto;padding:14px 18px;display:flex;flex-direction:column;gap:10px"></div>' +
    '<div style="padding:12px 18px;border-top:1px solid var(--border);background:var(--bg-soft)">' +
      '<div style="display:flex;gap:6px">' +
        '<textarea id="chat-drawer-input" placeholder="' + esc(tr('dashboard.type_message_ph')) + '" rows="2" style="flex:1;background:var(--bg);border:1px solid var(--border);padding:8px 12px;border-radius:6px;font-size:14px;color:var(--ink);resize:vertical;font-family:inherit"></textarea>' +
        '<button id="chat-drawer-send" style="background:var(--blue);color:white;border:0;padding:8px 16px;border-radius:6px;cursor:pointer;font-weight:500">' + esc(tr('dashboard.send')) + '</button>' +
      '</div>' +
    '</div>';
  document.body.appendChild(drawer);
  document.getElementById('chat-drawer-close').addEventListener('click', function() { drawer.remove(); });
  var inputEl = document.getElementById('chat-drawer-input');
  var sendBtn = document.getElementById('chat-drawer-send');
  var msgsEl  = document.getElementById('chat-drawer-messages');
  var statusEl = document.getElementById('chat-drawer-status');

  var conversationId = null;
  var agentName = memberName;
  var agentId   = memberId;

  function appendMessage(role, text) {
    var bg = role === 'user' ? 'var(--bg-active)' : 'var(--bg-soft)';
    var align = role === 'user' ? 'flex-end' : 'flex-start';
    var color = role === 'user' ? 'var(--ink)' : 'var(--ink)';
    var d = document.createElement('div');
    d.style.cssText = 'align-self:' + align + ';max-width:80%;background:' + bg + ';color:' + color + ';padding:8px 12px;border-radius:8px;font-size:13px;line-height:1.5;white-space:pre-wrap;word-wrap:break-word';
    d.textContent = text;
    msgsEl.appendChild(d);
    msgsEl.scrollTop = msgsEl.scrollHeight;
  }

  function appendStreamingMessage() {
    var d = document.createElement('div');
    d.style.cssText = 'align-self:flex-start;max-width:80%;background:var(--bg-soft);color:var(--ink);padding:8px 12px;border-radius:8px;font-size:13px;line-height:1.5;white-space:pre-wrap;word-wrap:break-word;font-style:italic';
    d.textContent = '…';
    d.id = 'chat-streaming-bubble';
    msgsEl.appendChild(d);
    msgsEl.scrollTop = msgsEl.scrollHeight;
    return d;
  }

  async function send() {
    var msg = inputEl.value.trim();
    if (!msg) return;
    inputEl.value = '';
    sendBtn.disabled = true;
    sendBtn.textContent = '…';
    appendMessage('user', msg);
    var bubble = appendStreamingMessage();
    try {
      var r = await fetch('/api/members/' + agentId + '/chat', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message: msg, conversation_id: conversationId }),
      });
      if (ProviderErrors.show(bubble, await ProviderErrors.fromResponse(r))) return;
      var data = await r.json();
      if (data.conversation_id) conversationId = data.conversation_id;
      bubble.style.fontStyle = 'normal';
      bubble.textContent = data.text || tr('dashboard.empty_response');
    } catch (e) {
      bubble.style.fontStyle = 'normal';
      bubble.textContent = tr('dashboard.error_prefix') + e.message;
    } finally {
      sendBtn.disabled = false;
      sendBtn.textContent = tr('dashboard.send');
    }
  }
  sendBtn.addEventListener('click', send);
  inputEl.addEventListener('keydown', function(e) {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); }
  });

  // Initial greeting
  statusEl.textContent = tr('dashboard.chat_ready');
  inputEl.focus();
}

// === Add report drawer (right side) ===

function openAddReportDrawer(managerId, managerName) {
  var existing = document.getElementById('add-report-drawer');
  if (existing) existing.remove();
  var drawer = document.createElement('div');
  drawer.id = 'add-report-drawer';
  drawer.style.cssText = 'position:fixed;top:0;right:0;bottom:0;width:480px;max-width:90vw;background:var(--panel);border-left:1px solid var(--border);box-shadow:-8px 0 24px rgba(0,0,0,0.4);z-index:100;display:flex;flex-direction:column';
  drawer.innerHTML =
    '<div style="padding:14px 18px;border-bottom:1px solid var(--border);display:flex;align-items:center;gap:10px;background:var(--bg-soft)">' +
      '<div style="font-size:18px">➕</div>' +
      '<div style="flex:1"><div style="font-size:14px;font-weight:600;color:var(--ink)">' + esc(tr('dashboard.add_subagent_under', { name: managerName })) + '</div><div style="font-size:11px;color:var(--muted)">' + esc(tr('dashboard.inherit_parent')) + '</div></div>' +
      '<button id="add-report-close" style="background:transparent;border:0;color:var(--ink);cursor:pointer;font-size:18px;padding:2px 6px">×</button>' +
    '</div>' +
    '<form id="add-report-form" style="flex:1;overflow-y:auto;padding:18px;display:flex;flex-direction:column;gap:12px">' +
      '<div><label style="font-size:11px;color:var(--muted);display:block;margin-bottom:4px">' + esc(tr('dashboard.name_label')) + '</label><input id="ar-name" required style="width:100%;background:var(--bg);border:1px solid var(--border);padding:8px 12px;border-radius:4px;font-size:14px;color:var(--ink)"></div>' +
      '<div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">' +
        '<div><label style="font-size:11px;color:var(--muted);display:block;margin-bottom:4px">' + esc(tr('dashboard.level_label')) + '</label><select id="ar-level" style="width:100%;background:var(--bg);border:1px solid var(--border);padding:8px 12px;border-radius:4px;font-size:14px;color:var(--ink)"><option value="agent">agent</option><option value="manager">manager</option><option value="observer">observer</option></select></div>' +
        '<div><label style="font-size:11px;color:var(--muted);display:block;margin-bottom:4px">' + esc(tr('dashboard.type_label')) + '</label><select id="ar-type" style="width:100%;background:var(--bg);border:1px solid var(--border);padding:8px 12px;border-radius:4px;font-size:14px;color:var(--ink)"><option value="ai_agent">ai_agent</option><option value="human">human</option><option value="system">system</option></select></div>' +
      '</div>' +
      '<div><label style="font-size:11px;color:var(--muted);display:block;margin-bottom:4px">' + esc(tr('dashboard.role_label_short')) + '</label><input id="ar-role" placeholder="' + esc(tr('dashboard.role_ph')) + '" style="width:100%;background:var(--bg);border:1px solid var(--border);padding:8px 12px;border-radius:4px;font-size:14px;color:var(--ink)"></div>' +
      '<div><label style="font-size:11px;color:var(--muted);display:block;margin-bottom:4px">' + esc(tr('dashboard.model_label')) + '</label><input id="ar-model" placeholder="e.g. ollama:llama3.2, anthropic:claude-3-5-sonnet" style="width:100%;background:var(--bg);border:1px solid var(--border);padding:8px 12px;border-radius:4px;font-size:14px;color:var(--ink);font-family:SF Mono,monospace"></div>' +
      '<div><label style="font-size:11px;color:var(--muted);display:block;margin-bottom:4px">' + esc(tr('dashboard.capabilities_label')) + '</label><textarea id="ar-caps" rows="4" placeholder="' + esc(tr('dashboard.capabilities_ph')) + '" style="width:100%;background:var(--bg);border:1px solid var(--border);padding:8px 12px;border-radius:4px;font-size:13px;color:var(--ink);resize:vertical;font-family:inherit"></textarea></div>' +
      '<div id="ar-error" style="color:#ef4444;font-size:12px;display:none"></div>' +
      '<div style="display:flex;gap:8px;margin-top:auto;padding-top:12px;border-top:1px solid var(--border)">' +
        '<button type="button" id="ar-cancel" style="flex:1;background:var(--bg-soft);border:1px solid var(--border);color:var(--ink);padding:10px;border-radius:4px;cursor:pointer">' + esc(tr('common.cancel')) + '</button>' +
        '<button type="submit" id="ar-submit" style="flex:2;background:var(--blue);color:white;border:0;padding:10px;border-radius:4px;cursor:pointer;font-weight:500">' + esc(tr('dashboard.create_subagent')) + '</button>' +
      '</div>' +
    '</form>';
  document.body.appendChild(drawer);
  document.getElementById('add-report-close').addEventListener('click', function() { drawer.remove(); });
  document.getElementById('ar-cancel').addEventListener('click', function() { drawer.remove(); });
  document.getElementById('add-report-form').addEventListener('submit', async function(e) {
    e.preventDefault();
    var submit = document.getElementById('ar-submit');
    var err = document.getElementById('ar-error');
    err.style.display = 'none';
    submit.disabled = true;
    submit.textContent = tr('dashboard.creating');
    try {
      var payload = {
        name: document.getElementById('ar-name').value.trim(),
        level: document.getElementById('ar-level').value,
        type: document.getElementById('ar-type').value,
        role: document.getElementById('ar-role').value.trim() || 'agent',
        model: document.getElementById('ar-model').value.trim() || null,
        capabilities: document.getElementById('ar-caps').value.trim() || null,
      };
      var r = await fetch('/api/members/' + managerId + '/reports', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      if (!r.ok) {
        var data = await r.json().catch(function() { return {error: r.statusText}; });
        throw new Error(data.error || r.statusText);
      }
      drawer.remove();
      renderHierarchyView();  // reload
    } catch (e) {
      err.textContent = tr('dashboard.failed_prefix') + e.message;
      err.style.display = 'block';
    } finally {
      submit.disabled = false;
      submit.textContent = tr('dashboard.create_subagent');
    }
  });
}
async function streamTask(taskId, mountId) {
  var mount = document.getElementById(mountId);
  if (!mount) return;
  mount.innerHTML = '<div style="display:flex;align-items:center;gap:8px;color:var(--muted);font-size:12px"><span class="dot pulse" style="width:6px;height:6px;border-radius:50%;background:var(--blue)"></span> ' + esc(tr('dashboard.connecting')) + '</div>';

  var logLines = [];
  function append(line) {
    logLines.push(line);
    if (mount) mount.innerHTML = renderLog(logLines);
  }
  function renderLog(lines) {
    return lines.map(function(l) { return '<div style="font-family:SF Mono,monospace;font-size:11px;padding:2px 0;line-height:1.5">' + l + '</div>'; }).join('');
  }

  try {
    var es = new EventSource('/api/tasks/' + taskId + '/stream');
    es.onerror = function() {
      append('<span style="color:#ef4444">' + esc(tr('dashboard.connection_error')) + '</span>');
      try { es.close(); } catch(e){}
    };
    // EventSource doesn't support custom event types; we use the default 'message' with
    // JSON payload discriminated by the 'type' field.
    es.onmessage = function(ev) {
      try {
        var d = JSON.parse(ev.data);
        if (d.type === 'start') {
          var tag = d.replay ? '<span style="background:var(--bg-active);color:var(--blue);padding:1px 5px;border-radius:3px;font-size:10px;margin-right:4px">' + esc(tr('dashboard.replay')) + '</span>' : '<span style="background:var(--blue);color:white;padding:1px 5px;border-radius:3px;font-size:10px;margin-right:4px">' + esc(tr('dashboard.live')) + '</span>';
          append(tag + '<span style="color:var(--blue)">▶ ' + esc(tr('dashboard.run_number', { n: d.run_id })) + '</span> <span style="color:var(--muted)">' + (d.provider||'') + '/' + (d.model||'') + '</span>');
        } else if (d.type === 'text') {
          var preview = (d.text || '').slice(0, 400);
          if ((d.text || '').length > 400) preview += '…';
          append('<span style="color:var(--brand2)">' + esc(tr('dashboard.log_text')) + '</span> <span style="color:var(--ink-soft)">' + esc(preview) + '</span>');
        } else if (d.type === 'tool_call') {
          var name = d.name || '?';
          var okColor = d.ok ? 'var(--green)' : '#ef4444';
          var argsSummary = '';
          if (d.args) {
            if (d.args.title) argsSummary += ' "' + esc(d.args.title.slice(0, 40)) + '"';
            if (d.args.query) argsSummary += ' query="' + esc(d.args.query.slice(0, 30)) + '"';
            if (d.args.project) argsSummary += ' project=' + esc(d.args.project);
          }
          append('<span style="color:' + okColor + '">' + (d.ok ? '✓' : '✗') + '</span> <span style="color:var(--ink)">' + esc(name) + '</span>' + argsSummary);
        } else if (d.type === 'artifact') {
          if (d.staged) {
            append('<span style="color:var(--yellow)">' + esc(tr('dashboard.staged_needs_approval')) + '</span> doc#?  ' + esc(d.path || ''));
          } else {
            append('<span style="color:var(--green)">' + esc(tr('dashboard.artifact')) + '</span> doc#' + d.doc_id + '  <span style="color:var(--muted)">' + esc(d.path || '') + '</span>');
          }
        } else if (d.type === 'done') {
          var dc = d.status === 'done' ? 'var(--green)' : d.status === 'error' ? '#ef4444' : 'var(--yellow)';
          append('<span style="color:' + dc + ';font-weight:500">' + esc(tr('dashboard.log_done', { status: d.status })) + '</span> <span style="color:var(--muted)">' + (d.duration_ms||0) + 'ms</span>' + (d.artifact_doc_id ? '  <span style="color:var(--green)">→ doc#' + d.artifact_doc_id + '</span>' : ''));
          if (d.error) {
            append(ProviderErrors.providerOf(d) ? '<span style="color:var(--amber,#f59e0b)">⚠ ' + esc(ProviderErrors.friendly(d)) + '</span>' : '<span style="color:#ef4444">' + esc(tr('dashboard.error_prefix')) + esc(d.error) + '</span>');
          }
          try { es.close(); } catch(e){}
          // Refresh the task detail after 500ms
          setTimeout(function() { renderTaskDetail(taskId); }, 500);
        } else if (d.type === 'error') {
          append('<span style="color:#ef4444">' + esc(tr('dashboard.stream_error')) + esc(d.message) + '</span>');
        }
      } catch (e) { /* ignore */ }
    };
  } catch (e) {
    mount.innerHTML = '<div style="color:#ef4444">' + esc(tr('dashboard.failed_open_stream')) + esc(e.message) + '</div>';
  }
}
async function renderTaskDetail(taskId) {
  var main = document.getElementById('main-content');
  main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.loading_ellipsis')) + '</div>';
  try {
    var t = await fetchJSON('/api/tasks/' + taskId);
    document.getElementById('breadcrumb').innerHTML = '<span>' + esc(tr('views.tasks')) + '</span> <span class="sep">/</span> <span class="current">' + esc(t.title) + '</span>';
    var statusColor = { 'done': 'var(--green)', 'running': 'var(--blue)', 'error': '#ef4444', 'needs_approval': 'var(--yellow)', 'queued': 'var(--muted)' }[t.status] || 'var(--muted)';
    var html = '<div class="md-view">';
    html += '<h1>' + esc(t.title) + ' <span class="pill" style="background:' + statusColor + '22;color:' + statusColor + ';font-size:11px;padding:2px 8px;vertical-align:middle;margin-left:8px">' + t.status + '</span></h1>';
    html += '<div class="meta-row">';
    html += '<span><span class="k">' + esc(tr('dashboard.id_label')) + '</span> <span class="v mono">#' + t.id + '</span></span>';
    if (t.project_key) html += '<span><span class="k">' + esc(tr('dashboard.project_label')) + '</span> <span class="v">' + esc(t.project_key) + '</span></span>';
    if (t.provider) html += '<span><span class="k">' + esc(tr('dashboard.provider_label')) + '</span> <span class="v mono">' + esc(t.provider) + '/' + esc(t.model || 'auto') + '</span></span>';
    html += '<span><span class="k">' + esc(tr('dashboard.created_label')) + '</span> <span class="v">' + formatTime(t.created_at) + '</span></span>';
    html += '<span><span class="k">' + esc(tr('dashboard.updated_label')) + '</span> <span class="v">' + formatTime(t.updated_at) + '</span></span>';
    html += '</div>';
    html += '<h2>' + esc(tr('dashboard.prompt_title')) + '</h2>';
    html += '<pre style="background:var(--bg-soft);border:1px solid var(--border);border-radius:6px;padding:12px;font-size:12px;color:var(--ink-soft);white-space:pre-wrap;font-family:SF Mono,monospace;line-height:1.5">' + esc(t.prompt) + '</pre>';
    if (t.output_summary) {
      html += '<h2>' + esc(tr('dashboard.output_summary')) + '</h2>';
      html += '<p style="color:var(--ink-soft)">' + esc(ProviderErrors.friendly(t.output_summary)) + '</p>';
    }
    html += '<h2>' + esc(tr('dashboard.runs_title')) + ' <span style="color:var(--muted);font-weight:400;font-size:13px">— ' + (t.runs || []).length + '</span></h2>';
    if (!(t.runs || []).length) {
      html += '<p style="color:var(--muted)">' + esc(tr('dashboard.no_runs_yet')) + '</p>';
    } else {
      t.runs.forEach(function(r) {
        var rc = { 'done': 'var(--green)', 'running': 'var(--blue)', 'error': '#ef4444', 'needs_approval': 'var(--yellow)' }[r.status] || 'var(--muted)';
        html += '<div style="background:var(--bg);border:1px solid var(--border);border-left:4px solid ' + rc + ';border-radius:6px;padding:12px 16px;margin-bottom:8px">';
        html += '<div style="display:flex;gap:12px;font-size:11px;color:var(--muted);margin-bottom:6px">';
        html += '<span>' + esc(tr('dashboard.run_number', { n: r.id })) + '</span>';
        html += '<span style="color:' + rc + '">' + r.status + '</span>';
        html += '<span>' + esc(r.provider || '?') + '/' + esc(r.model || '?') + '</span>';
        if (r.duration_ms) html += '<span>' + r.duration_ms + 'ms</span>';
        html += '<span>' + formatTime(r.started_at) + '</span>';
        if (r.artifact_doc_id) html += '<span style="color:var(--green)">📄 artifact #' + r.artifact_doc_id + '</span>';
        html += '</div>';
        if (r.error) {
          html += '<pre style="background:#1a0808;border:1px solid #ef444433;border-radius:4px;padding:8px;font-size:11px;color:#fca5a5;white-space:pre-wrap;font-family:SF Mono,monospace">' + esc(ProviderErrors.friendly(r.error)) + '</pre>';
        }
        if (r.output_text) {
          var txt = r.output_text.length > 800 ? r.output_text.slice(0, 800) + '…' : r.output_text;
          html += '<details><summary style="cursor:pointer;color:var(--soft);font-size:12px;margin:4px 0">' + esc(tr('dashboard.output_chars', { n: r.output_text.length })) + '</summary>';
          html += '<pre style="background:var(--bg-soft);border:1px solid var(--border);border-radius:4px;padding:10px;font-size:11px;color:var(--ink-soft);white-space:pre-wrap;font-family:SF Mono,monospace;line-height:1.5;max-height:300px;overflow:auto">' + esc(txt) + '</pre></details>';
        }
        var tcs = [];
        try { tcs = JSON.parse(r.tool_calls || '[]'); } catch (e) { tcs = []; }
        if (tcs.length) {
          html += '<div style="margin-top:6px;font-size:11px;color:var(--muted)">' + esc(tr('dashboard.tool_calls'));
          html += tcs.map(function(c) { return '<span style="background:' + (c.ok ? 'rgba(34,197,94,0.15)' : 'rgba(239,68,68,0.15)') + ';color:' + (c.ok ? 'var(--green)' : '#ef4444') + ';padding:1px 6px;border-radius:3px;margin-right:4px">' + esc(c.name) + '</span>'; }).join('');
          html += '</div>';
        }
        if (r.status === 'needs_approval') {
          html += '<button data-approve-run="' + r.id + '" title="' + esc(tr('dashboard.approve_title')) + '" style="background:var(--yellow);color:#000;border:0;padding:6px 14px;border-radius:4px;cursor:pointer;font-size:12px;font-weight:500;margin-top:6px">' + esc(tr('dashboard.mark_approved')) + '</button>';
        }
        if (r.status === 'done' || r.status === 'error') {
          html += '<button data-save-skill="' + r.id + '" class="skill-from-run-btn">' + esc(tr('skills.save_as_skill')) + '</button>';
        }
        html += '<div class="skill-from-run-suggest" data-suggest-run="' + r.id + '">';
        html += '<p class="skill-from-run-suggest-text">' + esc(tr('skills.suggest_text')) + '</p>';
        html += '<div class="skill-from-run-suggest-actions">';
        html += '<button type="button" data-suggest-review="' + r.id + '" class="skill-from-run-save">' + esc(tr('skills.review')) + '</button>';
        html += '<button type="button" data-suggest-dismiss="' + r.id + '" class="skill-from-run-discard">' + esc(tr('skills.dismiss')) + '</button>';
        html += '</div></div>';
        html += '</div>';
      });
    }
    html += '<div id="skill-from-run-panel" class="skill-from-run-panel">';
    html += '<h2>' + esc(tr('skills.save_as_skill')) + '</h2>';
    html += '<p class="skill-from-run-hint">' + esc(tr('skills.review_hint')) + '</p>';
    html += '<input type="hidden" id="skill-from-run-id" value="">';
    html += '<label for="skill-from-run-name">' + esc(tr('skills.name')) + '</label>';
    html += '<input id="skill-from-run-name">';
    html += '<label for="skill-from-run-description">' + esc(tr('skills.description')) + '</label>';
    html += '<input id="skill-from-run-description">';
    html += '<label for="skill-from-run-body">' + esc(tr('skills.body')) + '</label>';
    html += '<textarea id="skill-from-run-body" rows="16"></textarea>';
    html += '<p id="skill-from-run-msg" class="skill-from-run-msg"></p>';
    html += '<div class="skill-from-run-actions">';
    html += '<button id="skill-from-run-save" class="skill-from-run-save">' + esc(tr('skills.save')) + '</button>';
    html += '<button id="skill-from-run-discard" class="skill-from-run-discard">' + esc(tr('skills.discard')) + '</button>';
    html += '</div></div>';
    html += '<div style="margin-top:24px;display:flex;gap:8px"><button data-task-back="' + t.id + '" style="background:var(--bg-soft);border:1px solid var(--border);padding:6px 14px;border-radius:4px;cursor:pointer;color:var(--ink);font-size:13px">' + esc(tr('dashboard.back_link')) + '</button>';
    html += '<button data-rerun="' + t.id + '" style="background:var(--bg-soft);border:1px solid var(--border);padding:6px 14px;border-radius:4px;cursor:pointer;color:var(--ink);font-size:13px">' + esc(tr('dashboard.rerun')) + '</button></div>';
    html += '</div>';
    main.innerHTML = html;
    renderOutline();
    var back = main.querySelector('[data-task-back]');
    if (back) back.addEventListener('click', function() { renderTasksView(); });
    var rerun = main.querySelector('[data-rerun]');
    if (rerun) rerun.addEventListener('click', async function() {
      rerun.disabled = true; rerun.textContent = tr('dashboard.rerunning');
      try {
        var res = await fetch('/api/tasks/' + t.id + '/run', { method: 'POST' });
        var body = {};
        try { body = await res.json(); } catch (e2) { body = {}; }
        if (!res.ok || body.ok === false) {
          notify((body && (body.error || body.message)) || tr('dashboard.rerun_failed'), 'error');
          rerun.disabled = false;
          rerun.textContent = tr('dashboard.rerun');
          return;
        }
        setTimeout(function() { renderTaskDetail(t.id); }, 6000);
      } catch (e) { notify(tr('dashboard.rerun_failed_prefix') + e.message, 'error'); }
    });
    // Auto-start the live stream if the task is running
    if (t.status === 'running' || t.status === 'queued') {
      var mount = document.getElementById('stream-mount');
      if (mount) streamTask(taskId, 'stream-mount');
    } else {
      var replayBtn = main.querySelector('[data-stream-replay]');
      if (replayBtn) replayBtn.addEventListener('click', function() {
        var m = document.getElementById('stream-mount');
        if (m) m.style.display = 'block';
        streamTask(taskId, 'stream-mount');
        replayBtn.disabled = true;
        replayBtn.textContent = tr('dashboard.replaying');
      });
    }
    function skillFromRunMsg(text, kind) {
      var el = document.getElementById('skill-from-run-msg');
      if (!el) return;
      el.className = 'skill-from-run-msg' + (text ? (kind === 'error' ? ' is-error' : ' is-ok') : '');
      el.textContent = text || '';
    }
    function fillSkillFromRun(draft) {
      var panel = document.getElementById('skill-from-run-panel');
      if (!panel) return;
      document.getElementById('skill-from-run-id').value = String(draft.run_id || '');
      document.getElementById('skill-from-run-name').value = draft.name || '';
      document.getElementById('skill-from-run-description').value = draft.description || '';
      document.getElementById('skill-from-run-body').value = draft.body || '';
      skillFromRunMsg((draft.warnings && draft.warnings[0] && draft.warnings[0].message) || '', draft.exists ? 'error' : '');
      panel.classList.add('is-open');
      panel.scrollIntoView({ block: 'nearest' });
    }
    async function openSkillFromRunDraft(rid, btn) {
      if (btn) btn.disabled = true;
      skillFromRunMsg('');
      try {
        var res = await fetch('/api/learning/skills/from-run', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({run_id: rid})
        });
        var body = {};
        try { body = await res.json(); } catch (e2) { body = {}; }
        if (!res.ok || body.ok === false) {
          notify((body && (body.error || body.message)) || tr('skills.draft_failed'), 'error');
          return;
        }
        fillSkillFromRun(body);
      } catch (e) {
        notify(tr('skills.draft_failed') + ': ' + e.message, 'error');
      } finally {
        if (btn) btn.disabled = false;
      }
    }
    function hideSkillFromRunSuggest(rid) {
      var box = main.querySelector('[data-suggest-run="' + rid + '"]');
      if (box) box.classList.remove('is-open');
    }
    function showSkillFromRunSuggestions(ids) {
      var want = {};
      (ids || []).forEach(function(id) { want[String(id)] = true; });
      main.querySelectorAll('[data-suggest-run]').forEach(function(box) {
        if (want[box.getAttribute('data-suggest-run')]) box.classList.add('is-open');
        else box.classList.remove('is-open');
      });
    }
    fetch('/api/learning/skills/from-run/suggest?task_id=' + t.id).then(function(res) {
      return res.json().then(function(body) { return {ok: res.ok, body: body}; });
    }).then(function(got) {
      if (got.ok && got.body && got.body.ok) showSkillFromRunSuggestions(got.body.run_ids);
    }).catch(function() {});
    main.querySelectorAll('[data-save-skill]').forEach(function(btn) {
      btn.addEventListener('click', function() {
        return openSkillFromRunDraft(parseInt(btn.dataset.saveSkill, 10), btn);
      });
    });
    main.querySelectorAll('[data-suggest-review]').forEach(function(btn) {
      btn.addEventListener('click', function() {
        return openSkillFromRunDraft(parseInt(btn.dataset.suggestReview, 10), btn);
      });
    });
    main.querySelectorAll('[data-suggest-dismiss]').forEach(function(btn) {
      btn.addEventListener('click', async function() {
        var rid = parseInt(btn.dataset.suggestDismiss, 10);
        btn.disabled = true;
        try {
          var res = await fetch('/api/learning/skills/from-run/dismiss', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({run_id: rid})
          });
          var body = {};
          try { body = await res.json(); } catch (e2) { body = {}; }
          if (!res.ok || body.ok === false) {
            notify((body && (body.error || body.message)) || tr('skills.dismiss_failed'), 'error');
            return;
          }
          hideSkillFromRunSuggest(rid);
        } catch (e) {
          notify(tr('skills.dismiss_failed') + ': ' + e.message, 'error');
        } finally {
          btn.disabled = false;
        }
      });
    });
    var skillSave = document.getElementById('skill-from-run-save');
    if (skillSave) skillSave.addEventListener('click', async function() {
      var rid = parseInt(document.getElementById('skill-from-run-id').value, 10);
      skillSave.disabled = true;
      skillFromRunMsg('');
      try {
        var res = await fetch('/api/learning/skills/from-run/save', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({
            run_id: rid,
            name: document.getElementById('skill-from-run-name').value,
            description: document.getElementById('skill-from-run-description').value,
            body: document.getElementById('skill-from-run-body').value
          })
        });
        var body = {};
        try { body = await res.json(); } catch (e2) { body = {}; }
        if (!res.ok || body.ok === false) {
          skillFromRunMsg((body && (body.error || body.message)) || tr('skills.save_failed'), 'error');
          return;
        }
        skillFromRunMsg(tr('skills.saved_as', { name: body.name || body.key || tr('skills.skill_word') }), 'ok');
        notify(tr('skills.saved_as_skill'), 'ok');
        hideSkillFromRunSuggest(rid);
      } catch (e) {
        skillFromRunMsg(tr('skills.save_failed') + ': ' + e.message, 'error');
      } finally {
        skillSave.disabled = false;
      }
    });
    var skillDiscard = document.getElementById('skill-from-run-discard');
    if (skillDiscard) skillDiscard.addEventListener('click', function() {
      var panel = document.getElementById('skill-from-run-panel');
      if (panel) panel.classList.remove('is-open');
      skillFromRunMsg('');
    });
    main.querySelectorAll('[data-approve-run]').forEach(function(btn) {
      btn.addEventListener('click', async function() {
        var rid = parseInt(btn.dataset.approveRun, 10);
        btn.disabled = true;
        try {
          var res = await fetch('/api/tasks/' + t.id + '/approve', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({run_id: rid})
          });
          var body = {};
          try { body = await res.json(); } catch (e2) { body = {}; }
          if (!res.ok || body.ok === false) {
            notify((body && (body.error || body.message)) || tr('dashboard.approve_failed'), 'error');
            btn.disabled = false;
            return;
          }
          renderTaskDetail(t.id);
        } catch (e) { notify(tr('dashboard.approve_failed_prefix') + e.message, 'error'); btn.disabled = false; }
      });
    });
  } catch (e) {
    main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.error_prefix')) + esc(e.message) + '</div>';
  }
}
initCanvasInteractions();
// The words arrive over the network: the first paint waits for them, so the
// app does not show keys instead of sentences.
(function startDashboard() {
  if (window._i18n && window._i18n.ready) {
    window._i18n.ready().then(function () { loadAll(); renderAlertsBanner(); });
  } else {
    loadAll();
    renderAlertsBanner();
  }
})();
setInterval(renderAlertsBanner, 120000);  // refresh alerts every 2 min

// Locale picker — the language is the person's choice, and it is remembered
// (in this browser and in the app's configuration, so the server speaks it
// too).
(function initLocalePicker() {
  var picker = document.getElementById('locale-picker');
  if (!picker) return;
  // Each language calls itself in its own language.
  var NAMES = { en: 'English', es: 'Español' };
  var supported = window._i18n.getSupported();
  picker.textContent = '';
  supported.forEach(function (code) {
    var o = document.createElement('option');
    o.value = code;
    o.textContent = NAMES[code] || code.toUpperCase();
    picker.appendChild(o);
  });
  var current = window._i18n.getLocale() || 'en';
  picker.value = supported.indexOf(current) >= 0 ? current : 'en';
  picker.addEventListener('change', function() {
    window._i18n.setLocale(picker.value).then(function() {
      // Re-render current view to apply translations
      if (window._i18n.apply) window._i18n.apply();
      renderMain();
      renderSidebar();
      renderAlertsBanner();
    });
  });
})();
async function renderTeamsView() {
  var main = document.getElementById('main-content');
  document.getElementById('breadcrumb').innerHTML = '<span>' + esc(tr('views.teams')) + '</span>';
  main.innerHTML = '<div class="empty-state">' + esc(tr('common.loading_tree')) + '</div>';
  try {
    var teams = await fetchJSON('/api/teams');
    var totalMembers = teams.reduce(function(s, t) { return s + t.member_count; }, 0);
    var html = '<div class="md-view">';
    html += '<h1>' + esc(tr('dashboard.teams_title')) + ' <span style="color:var(--muted);font-weight:400;font-size:14px">' + esc(tr('dashboard.teams_stats', { teams: teams.length, members: totalMembers })) + '</span></h1>';
    html += '<p style="color:var(--muted);font-size:13px;margin-bottom:16px">' + esc(tr('dashboard.teams_intro')) + '</p>';
    var byType = {};
    teams.forEach(function(t) {
      if (!byType[t.type]) byType[t.type] = [];
      byType[t.type].push(t);
    });
    var typeLabels = { human_team: tr('dashboard.teams_type_human'), ai_squad: tr('dashboard.teams_type_ai'), mixed: tr('dashboard.teams_type_mixed') };
    Object.keys(byType).sort().forEach(function(type) {
      var items = byType[type];
      html += '<h2 style="margin-top:20px">' + (typeLabels[type] || type) + ' <span style="color:var(--muted);font-weight:400;font-size:13px">· ' + items.length + '</span></h2>';
      html += '<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:10px;margin-bottom:16px">';
      items.forEach(function(t) {
        var typeColor = t.type === 'ai_squad' ? 'var(--cl-accent)' : t.type === 'human_team' ? 'var(--cl-ok)' : 'var(--cl-info)';
        html += '<div data-team-id="' + t.id + '" style="background:var(--bg);border:1px solid var(--border);border-left:4px solid ' + typeColor + ';border-radius:8px;padding:14px 16px;cursor:pointer">';
        html += '<div style="display:flex;align-items:center;gap:8px;margin-bottom:6px"><span style="font-size:20px">' + esc(t.icon || '·') + '</span>';
        html += '<div style="font-size:15px;font-weight:600;color:var(--ink)">' + esc(t.name) + '</div></div>';
        html += '<div style="font-size:11px;color:var(--muted);margin-bottom:6px;font-family:SF Mono,monospace">' + esc(t.key) + ' · ' + t.type + '</div>';
        if (t.description) html += '<div style="font-size:12px;color:var(--ink-soft);margin-bottom:8px;line-height:1.4">' + esc(t.description.slice(0, 120)) + '</div>';
        html += '<div style="display:flex;gap:8px;font-size:11px;color:var(--muted)"><span>👥 ' + t.member_count + '</span><span>☑ ' + t.open_todos + '</span></div></div>';
      });
      html += '</div>';
    });
    html += '<h2 style="margin-top:24px">' + esc(tr('dashboard.new_team')) + '</h2>';
    html += '<form id="new-team-form" style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;background:var(--bg-soft);padding:12px;border:1px solid var(--border);border-radius:6px">';
    html += '<input id="new-team-key" placeholder="' + esc(tr('dashboard.key_ph')) + '" style="flex:1;min-width:120px;background:var(--bg);border:1px solid var(--border);padding:6px 10px;border-radius:4px;font-size:13px;color:var(--ink)">';
    html += '<input id="new-team-name" placeholder="' + esc(tr('dashboard.name_ph')) + '" style="flex:2;min-width:160px;background:var(--bg);border:1px solid var(--border);padding:6px 10px;border-radius:4px;font-size:13px;color:var(--ink)">';
    html += '<select id="new-team-type" style="background:var(--bg);border:1px solid var(--border);padding:6px 10px;border-radius:4px;font-size:13px;color:var(--ink)"><option value="mixed">mixed</option><option value="human_team">human</option><option value="ai_squad">ai_squad</option></select>';
    html += '<input id="new-team-icon" placeholder="' + esc(tr('dashboard.icon_ph')) + '" maxlength="2" style="width:50px;background:var(--bg);border:1px solid var(--border);padding:6px 10px;border-radius:4px;font-size:18px;color:var(--ink);text-align:center">';
    html += '<button type="submit" style="background:var(--blue);color:white;border:0;padding:6px 14px;border-radius:4px;cursor:pointer;font-weight:500">' + esc(tr('dashboard.add')) + '</button>';
    html += '</form></div>';
    main.innerHTML = html;
    renderOutline();
    main.querySelectorAll('[data-team-id]').forEach(function(el) {
      el.addEventListener('click', function() { renderTeamView(parseInt(el.dataset.teamId)); });
    });
    var f = document.getElementById('new-team-form');
    if (f) f.addEventListener('submit', async function(e) {
      e.preventDefault();
      var key = document.getElementById('new-team-key').value.trim();
      var name = document.getElementById('new-team-name').value.trim();
      if (!key || !name) return;
      var r = await fetch('/api/teams', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({ key: key, name: name, type: document.getElementById('new-team-type').value, icon: document.getElementById('new-team-icon').value.trim() || '·' }) });
      if (!r.ok) throw new Error('HTTP ' + r.status);
      renderTeamsView();
    });
  } catch (e) { main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.error_prefix')) + esc(e.message) + '</div>'; }
}

async function renderTeamView(teamId) {
  var main = document.getElementById('main-content');
  main.innerHTML = '<div class="empty-state">' + esc(tr('common.loading_tree')) + '</div>';
  try {
    var t = await fetchJSON('/api/teams/' + teamId);
    document.getElementById('breadcrumb').innerHTML = '<span>' + esc(tr('views.teams')) + '</span> <span class="sep">/</span> <span class="current">' + esc(t.name) + '</span>';
    var typeColor = t.type === 'ai_squad' ? '#7c3aed' : t.type === 'human_team' ? '#16a34a' : '#3b82f6';
    var html = '<div class="md-view">';
    html += '<h1>' + esc(t.icon || '·') + ' ' + esc(t.name) + ' <span class="pill" style="background:' + typeColor + '22;color:' + typeColor + ';font-size:11px;padding:2px 8px;border-radius:3px;margin-left:8px;vertical-align:middle">' + esc(t.type) + '</span></h1>';
    html += '<div class="meta-row"><span><span class="k">' + esc(tr('dashboard.key_label')) + '</span> <span class="v mono">' + esc(t.key) + '</span></span><span><span class="k">' + esc(tr('dashboard.members_label')) + '</span> <span class="v">' + t.members.length + '</span></span></div>';
    if (t.description) html += '<p>' + esc(t.description) + '</p>';
    function memberCard(m) {
      var icon = m.type === 'ai_agent' ? '🤖' : m.type === 'system' ? '⚙' : '👤';
      var statusColor = m.status === 'active' ? 'var(--green)' : m.status === 'paused' ? 'var(--yellow)' : 'var(--muted)';
      return '<div data-member-id="' + m.id + '" style="background:var(--bg);border:1px solid var(--border);border-radius:6px;padding:10px 14px;cursor:pointer">' +
        '<div style="display:flex;align-items:center;gap:8px;margin-bottom:4px"><span style="font-size:18px">' + icon + '</span>' +
        '<div style="flex:1"><div style="font-size:14px;font-weight:500;color:var(--ink)">' + esc(m.name) + '</div>' +
        '<div style="font-size:11px;color:var(--muted)">' + esc(m.role || '—') + (m.model ? ' · ' + esc(m.model) : '') + '</div></div>' +
        '<div style="font-size:10px;color:' + statusColor + '">' + esc(m.status) + '</div></div>' +
        (m.capabilities ? '<div style="font-size:11px;color:var(--ink-soft);margin-top:4px;line-height:1.4">' + esc(m.capabilities.slice(0, 150)) + '</div>' : '') +
        '</div>';
    }
    var humans = t.members.filter(function(m) { return m.type === 'human'; });
    var agents = t.members.filter(function(m) { return m.type === 'ai_agent'; });
    var systems = t.members.filter(function(m) { return m.type === 'system'; });
    if (humans.length) html += '<h2>' + esc(tr('dashboard.humans_title')) + ' <span style="color:var(--muted);font-weight:400;font-size:13px">· ' + humans.length + '</span></h2><div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:8px;margin-bottom:16px">' + humans.map(memberCard).join('') + '</div>';
    if (agents.length) html += '<h2>' + esc(tr('dashboard.ai_agents_title')) + ' <span style="color:var(--muted);font-weight:400;font-size:13px">· ' + agents.length + '</span></h2><div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:8px;margin-bottom:16px">' + agents.map(memberCard).join('') + '</div>';
    if (systems.length) html += '<h2>' + esc(tr('dashboard.system_title')) + ' <span style="color:var(--muted);font-weight:400;font-size:13px">· ' + systems.length + '</span></h2><div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:8px;margin-bottom:16px">' + systems.map(memberCard).join('') + '</div>';
    html += '<h2>' + esc(tr('dashboard.add_member')) + '</h2>';
    html += '<form id="new-member-form" style="display:grid;grid-template-columns:1fr 1fr 1fr 1fr auto;gap:6px;background:var(--bg-soft);padding:12px;border:1px solid var(--border);border-radius:6px">';
    html += '<input id="new-m-name" placeholder="' + esc(tr('dashboard.name_ph')) + '" required style="background:var(--bg);border:1px solid var(--border);padding:6px 10px;border-radius:4px;font-size:13px;color:var(--ink)">';
    html += '<select id="new-m-type" style="background:var(--bg);border:1px solid var(--border);padding:6px 10px;border-radius:4px;font-size:13px;color:var(--ink)"><option value="human">human</option><option value="ai_agent">ai_agent</option><option value="system">system</option></select>';
    html += '<input id="new-m-role" placeholder="' + esc(tr('dashboard.role_ph_short')) + '" style="background:var(--bg);border:1px solid var(--border);padding:6px 10px;border-radius:4px;font-size:13px;color:var(--ink)">';
    html += '<input id="new-m-model" placeholder="' + esc(tr('dashboard.model_ph')) + '" style="background:var(--bg);border:1px solid var(--border);padding:6px 10px;border-radius:4px;font-size:13px;color:var(--ink)">';
    html += '<button type="submit" style="background:var(--blue);color:white;border:0;padding:6px 14px;border-radius:4px;cursor:pointer;font-weight:500">' + esc(tr('dashboard.add')) + '</button>';
    html += '</form>';
    html += '<textarea id="new-m-capabilities" placeholder="' + esc(tr('dashboard.capabilities_ph_short')) + '" style="width:100%;min-height:60px;background:var(--bg);border:1px solid var(--border);padding:6px 10px;border-radius:4px;font-size:12px;color:var(--ink);margin-top:6px;resize:vertical"></textarea>';
    html += '</div>';
    main.innerHTML = html;
    renderOutline();
    main.querySelectorAll('[data-member-id]').forEach(function(el) {
      el.addEventListener('click', function() { renderMemberView(parseInt(el.dataset.memberId)); });
    });
    var f = document.getElementById('new-member-form');
    if (f) f.addEventListener('submit', async function(e) {
      e.preventDefault();
      var name = document.getElementById('new-m-name').value.trim();
      if (!name) return;
      var r = await fetch('/api/members', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({
        team_id: teamId, name: name, type: document.getElementById('new-m-type').value,
        role: document.getElementById('new-m-role').value.trim() || null,
        model: document.getElementById('new-m-model').value.trim() || null,
        capabilities: document.getElementById('new-m-capabilities').value.trim() || null,
      }) });
      if (!r.ok) throw new Error('HTTP ' + r.status);
      renderTeamView(teamId);
    });
  } catch (e) { main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.error_prefix')) + esc(e.message) + '</div>'; }
}

async function renderMemberView(memberId) {
  var main = document.getElementById('main-content');
  main.innerHTML = '<div class="empty-state">' + esc(tr('common.loading_tree')) + '</div>';
  try {
    var m = await fetchJSON('/api/members/' + memberId);
    var icon = m.type === 'ai_agent' ? '🤖' : m.type === 'system' ? '⚙' : '👤';
    var html = '<div class="md-view">';
    html += '<h1>' + icon + ' ' + esc(m.name) + '</h1>';
    html += '<div class="meta-row"><span><span class="k">' + esc(tr('dashboard.type_label_colon')) + '</span> <span class="v">' + esc(m.type) + '</span></span>';
    if (m.role) html += '<span><span class="k">' + esc(tr('dashboard.role_label_colon')) + '</span> <span class="v">' + esc(m.role) + '</span></span>';
    html += '<span><span class="k">' + esc(tr('dashboard.status_label')) + '</span> <span class="v">' + esc(m.status) + '</span></span>';
    if (m.model) html += '<span><span class="k">' + esc(tr('dashboard.model_label_colon')) + '</span> <span class="v mono">' + esc(m.model) + '</span></span>';
    if (m.contact) html += '<span><span class="k">' + esc(tr('dashboard.contact_label')) + '</span> <span class="v">' + esc(m.contact) + '</span></span>';
    html += '</div>';
    if (m.capabilities) html += '<h2>' + esc(tr('dashboard.capabilities_title')) + '</h2><p>' + esc(m.capabilities) + '</p>';
    if (m.notes) html += '<h2>' + esc(tr('dashboard.notes_title')) + '</h2><p>' + esc(m.notes) + '</p>';
    html += '<h2>' + esc(tr('dashboard.assigned_todos')) + ' <span style="color:var(--muted);font-weight:400;font-size:13px">' + esc(tr('dashboard.open_count', { n: m.open_todos.length })) + '</span></h2>';
    if (m.open_todos.length === 0) {
      html += '<p style="color:var(--muted)">' + esc(tr('dashboard.no_open_todos_assigned')) + '</p>';
    } else {
      html += '<div style="display:grid;gap:6px">';
      m.open_todos.forEach(function(t) {
        html += '<div style="background:var(--bg);border:1px solid var(--border);border-radius:6px;padding:8px 12px;display:flex;align-items:center;gap:8px">';
        html += '<input type="checkbox" ' + (t.status === 'done' ? 'checked' : '') + ' disabled style="width:14px;height:14px">';
        html += '<div style="flex:1;font-size:13px;color:var(--ink)">' + esc(t.content) + '</div>';
        if (t.project_key) html += '<span class="pill" style="background:var(--bg-active);color:var(--blue);font-size:10px;padding:1px 6px;border-radius:3px">' + esc(t.project_key) + '</span>';
        html += '</div>';
      });
      html += '</div>';
    }
    html += '<div style="margin-top:24px"><button data-team-back="' + m.team_id + '" style="background:var(--bg-soft);border:1px solid var(--border);padding:6px 14px;border-radius:4px;cursor:pointer;color:var(--ink);font-size:13px">' + esc(tr('dashboard.back_to_team')) + '</button></div>';
    html += '</div>';
    main.innerHTML = html;
    renderOutline();
    var btn = main.querySelector('[data-team-back]');
    if (btn) btn.addEventListener('click', function() { renderTeamView(m.team_id); });
  } catch (e) { main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.error_prefix')) + esc(e.message) + '</div>'; }
}

// ============================================================
// Code TODOs view (📌)
// ============================================================
async function renderApprovalsView() {
  var main = document.getElementById('main-content');
  document.getElementById('breadcrumb').innerHTML = '<span>' + esc(tr('dashboard.approvals_breadcrumb')) + '</span>';
  main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.loading_approvals')) + '</div>';
  try {
    var d = await fetchJSON('/api/approvals');
    var rows = d.rows || [];
    var html = '';
    html += '<div class="md-view">';
    html += '<h1>' + esc(tr('dashboard.approvals_title')) + ' <span style="color:var(--muted);font-weight:400;font-size:14px">' + esc(tr('dashboard.approvals_waiting', { n: rows.length })) + '</span></h1>';
    html += '<p style="color:var(--muted);font-size:13px">' + esc(tr('dashboard.approvals_intro')) + '</p>';
    if (!rows.length) {
      html += '<div class="empty-state">' + esc(tr('dashboard.no_pending_approvals')) + '</div>';
    } else {
      rows.forEach(function(a) {
        var payloadStr = '';
        try { payloadStr = JSON.stringify(a.approval_payload || a.details || {}, null, 2); } catch (e) { payloadStr = ''; }
        html += '<div class="card" style="padding:14px;margin-bottom:12px;border-left:4px solid var(--orange)">';
        html += '<div style="display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:8px">';
        html += '<div><div style="font-size:14px;font-weight:600;color:var(--ink)">' + esc(a.agent_name || tr('dashboard.agent_label', { id: a.agent_id })) + '</div>';
        html += '<div style="font-size:11px;color:var(--muted)">' + esc(a.agent_role || '') + ' \u00b7 ' + new Date(a.created_at * 1000).toLocaleString() + '</div></div>';
        html += '</div>';
        html += '<div style="font-size:13px;color:var(--ink);margin-bottom:8px"><strong>' + esc(tr('dashboard.action_label')) + '</strong> <code style="background:var(--bg-soft);padding:2px 6px;border-radius:3px">' + esc(a.approval_action || a.summary || '') + '</code></div>';
        if (a.summary && a.summary !== a.approval_action) html += '<div style="font-size:12px;color:var(--muted);margin-bottom:8px">' + esc(a.summary) + '</div>';
        if (payloadStr && payloadStr !== '{}') html += '<pre style="background:var(--bg);border:1px solid var(--border);border-radius:4px;padding:8px;font-size:11px;color:var(--ink-soft);max-height:200px;overflow:auto;white-space:pre-wrap;margin-bottom:10px">' + esc(payloadStr) + '</pre>';
        html += '<div style="display:flex;gap:8px">';
        html += '<button data-approval-approve="' + a.id + '" style="background:var(--green);color:#fff;border:none;padding:6px 18px;border-radius:4px;cursor:pointer;font-weight:500">' + esc(tr('dashboard.approve')) + '</button>';
        html += '<button data-approval-reject="' + a.id + '" style="background:transparent;border:1px solid var(--red);color:var(--red);padding:6px 18px;border-radius:4px;cursor:pointer">' + esc(tr('dashboard.reject')) + '</button>';
        html += '</div></div>';
      });
    }
    html += '</div>';
    main.innerHTML = html;
    main.querySelectorAll('[data-approval-approve]').forEach(function(b) {
      b.addEventListener('click', async function() {
        await fetch('/api/approvals/' + b.dataset.approvalApprove + '/approve', {method:'POST'});
        renderApprovalsView();
        refreshApprovalsBadge();
      });
    });
    main.querySelectorAll('[data-approval-reject]').forEach(function(b) {
      b.addEventListener('click', async function() {
        if (!await confirmAction(tr('dashboard.confirm_reject_proposal'), _confirmLabels())) return;
        await fetch('/api/approvals/' + b.dataset.approvalReject + '/reject', {method:'POST'});
        renderApprovalsView();
        refreshApprovalsBadge();
      });
    });
  } catch (e) {
    main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.error_prefix')) + esc(e.message) + '</div>';
  }
}

async function refreshApprovalsBadge() {
  try {
    var d = await fetchJSON('/api/approvals');
    var n = (d.rows || []).length;
    var badge = document.getElementById('approvals-badge');
    if (badge) {
      badge.textContent = n > 0 ? n : '';
      badge.style.display = n > 0 ? 'inline' : 'none';
    }
  } catch (e) {}
}

// ---- Now: what is waiting for the user -------------------------------------
// The app spreads the day's work over a dozen views. This one gathers it:
// the server answers "what is waiting for me" in a single call
// (see ops_dashboard/now.py) and this only draws it, sending the person to
// the place where each thing lives.

// "2 h ago", "yesterday", "now" — in the language of the app.
function relTime(iso) {
  if (!iso) return '';
  var then = new Date(iso).getTime();
  if (isNaN(then)) return '';
  var diff = then - Date.now();
  var abs = Math.abs(diff);
  if (abs < 60000) return tr('now.just_now');
  var units = [['day', 86400000], ['hour', 3600000], ['minute', 60000]];
  var lang = document.documentElement.lang || 'en';
  var rtf;
  try { rtf = new Intl.RelativeTimeFormat(lang, { numeric: 'auto' }); }
  catch (e) { return ''; }
  for (var i = 0; i < units.length; i++) {
    if (abs >= units[i][1] || units[i][0] === 'minute') {
      try { return rtf.format(Math.round(diff / units[i][1]), units[i][0]); }
      catch (e) { return ''; }
    }
  }
  return '';
}

// The words of a section and of a kind are built out of what the server
// sends. The keys are written down here, so the dictionary stays the only
// place that knows how they are called.
var NOW_SECTION_WORDS = {
  blocking: 'now.section_blocking',
  today: 'now.section_today',
  signals: 'now.section_signals',
  context: 'now.section_context'
};
var NOW_KIND_WORDS = {
  approval: 'now.kind_approval',
  task_approval: 'now.kind_task_approval',
  task_error: 'now.kind_task_error',
  todo_due: 'now.kind_todo_due',
  todo_overdue: 'now.kind_todo_overdue',
  anomaly: 'now.kind_anomaly',
  daily_note: 'now.kind_daily_note',
  decision: 'now.kind_decision',
  system_job: 'now.kind_system_job',
  activity: 'now.kind_activity'
};

// How loudly an item asks: the same severity the server sent.
function nowSeverityClass(severity) {
  if (severity >= 3) return 'is-blocking';
  if (severity === 2) return 'is-due';
  return 'is-signal';
}

function nowItemHtml(it) {
  var cls = nowSeverityClass(it.severity);
  var html = '<div class="card now-item ' + cls + '">';
  html += '<div class="now-item-body">';
  // Only the things that ask for something carry a chip; the context below
  // (briefing, decisions, activity) speaks for itself.
  if (it.severity > 0) {
    var kindKey = NOW_KIND_WORDS[it.kind];
    var kindText = kindKey ? tr(kindKey) : it.kind;
    html += '<span class="now-chip ' + cls + '">' + esc(kindText) + '</span> ';
  }
  html += '<span class="now-title">' + esc(it.title || tr('now.untitled')) + '</span>';
  var sub = [];
  if (it.detail) sub.push(it.detail);
  var rel = relTime(it.when);
  if (rel) sub.push(rel);
  if (sub.length) {
    html += '<div class="now-meta">' + esc(sub.join(' · ')) + '</div>';
  }
  html += '</div>';
  html += '<button class="now-open" data-now-view="' + esc(it.view) + '">' + esc(tr('now.open')) + '</button>';
  html += '</div>';
  return html;
}

async function renderNowView() {
  var main = document.getElementById('main-content');
  document.getElementById('breadcrumb').innerHTML = '<span>' + esc(tr('views.now')) + '</span>';
  main.innerHTML = '<div class="empty-state">' + esc(tr('common.loading')) + '</div>';
  var d;
  try {
    d = await fetchJSON('/api/now');
  } catch (e) {
    main.innerHTML = '<div class="empty-state">' + esc(tr('now.error')) + '</div>';
    return;
  }
  var sections = d.sections || [];
  setNowBadge(d.needs_you || 0);
  var html = '<div class="md-view">';
  html += '<h1>' + esc(tr('now.title')) + ' <span class="now-count">' +
    esc(d.needs_you ? tr('now.needs_you_n', { n: d.needs_you }) : tr('now.nothing_waiting')) + '</span></h1>';
  html += '<p class="now-sub">' + esc(tr('now.subtitle')) + '</p>';
  var any = false;
  sections.forEach(function(s) {
    if (!s.items || !s.items.length) return;
    any = true;
    var sectionKey = NOW_SECTION_WORDS[s.id] || NOW_SECTION_WORDS.context;
    html += '<div class="now-section">';
    html += '<div class="now-section-head">';
    html += '<div class="now-section-title">' + esc(tr(sectionKey)) + '</div>';
    html += '<div class="now-section-count">' + esc(tr('now.count_n', { n: s.count })) + '</div>';
    html += '</div>';
    s.items.forEach(function(it) { html += nowItemHtml(it); });
    html += '</div>';
  });
  if (!any) {
    html += '<div class="empty-state">' + esc(tr('now.empty')) + '</div>';
  }
  html += '</div>';
  main.innerHTML = html;
  main.querySelectorAll('[data-now-view]').forEach(function(b) {
    b.addEventListener('click', function() {
      var target = b.dataset.nowView;
      // A view that is a path is another page of the app (the jobs live in
      // their own page); the rest are views of this one.
      if (target && target.charAt(0) === '/') { location.href = target; return; }
      setView(target);
    });
  });
}

// The badge on the sidebar: how many things are waiting for the user.
function setNowBadge(n) {
  var badge = document.getElementById('now-badge');
  if (!badge) return;
  badge.textContent = n > 0 ? n : '';
  badge.style.display = n > 0 ? 'inline' : 'none';
}

async function refreshNowBadge() {
  try {
    var d = await fetchJSON('/api/now');
    setNowBadge(d.needs_you || 0);
  } catch (e) {}
}

// Boardroom (2026-07-01): poll inbox summary and surface blocked/waiting on the activity-bar badge
async function refreshBoardroomBadge() {
  try {
    var d = await fetchJSON('/api/boardroom/summary');
    var blocked = d.blocked || 0;
    var waiting = d.waiting || 0;
    var n = blocked + waiting;
    var badge = document.getElementById('boardroom-badge');
    if (badge) {
      badge.textContent = n > 0 ? n : '';
      badge.style.display = n > 0 ? 'inline' : 'none';
    }
  } catch (e) {}
}
setInterval(refreshBoardroomBadge, 30000);
refreshBoardroomBadge();

var _connCatalog = null;
async function loadConnCatalog() {
  if (_connCatalog) return _connCatalog;
  _connCatalog = await fetchJSON('/api/connections/catalog');
  return _connCatalog;
}

async function renderConnectionsView() {
  var main = document.getElementById('main-content');
  document.getElementById('breadcrumb').innerHTML = '<span>' + esc(tr('dashboard.connections_breadcrumb')) + '</span>';
  main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.loading_connections')) + '</div>';
  try {
    var [catalog, connsData, mcpsData] = await Promise.all([
      loadConnCatalog(),
      fetchJSON('/api/connections'),
      fetchJSON('/api/mcp/servers'),
    ]);
    var conns = connsData.rows || [];
    var mcps = mcpsData.rows || [];
    var html = '';
    html += '<div class="md-view">';
    html += '<div style="display:flex;align-items:center;gap:12px;margin-bottom:16px;flex-wrap:wrap">';
    html += '<h1 style="margin:0">' + esc(tr('dashboard.connections_title')) + '</h1>';
    html += '<span style="color:var(--muted);font-size:14px">' + esc(tr('dashboard.connections_stats', { services: conns.length, mcp: mcps.length })) + '</span>';
    html += '<div style="flex:1"></div>';
    html += '<button id="conn-add-btn" style="background:var(--blue);color:#fff;border:none;padding:6px 12px;border-radius:4px;cursor:pointer;font-size:12px">' + esc(tr('dashboard.add_connection')) + '</button>';
    html += '<button id="mcp-add-btn" style="background:var(--bg-soft);color:var(--ink);border:1px solid var(--border);padding:6px 12px;border-radius:4px;cursor:pointer;font-size:12px">' + esc(tr('dashboard.add_mcp_server')) + '</button>';
    html += '<a href="/connectors" style="color:var(--blue);font-size:12px;text-decoration:none">' + esc(tr('dashboard.oauth_connectors')) + '</a>';
    html += '</div>';
    // Catalog as cards (provider picker)
    html += '<h3 style="margin:18px 0 8px 0;font-size:13px;color:var(--muted)">' + esc(tr('dashboard.available_providers')) + '</h3>';
    html += '<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:10px;margin-bottom:20px">';
    catalog.forEach(function(p) {
      var configured = conns.find(function(c) { return c.provider === p.id; });
      var badge = configured
        ? '<span style="font-size:10px;color:var(--green)">\u25cf ' + esc(tr('dashboard.configured')) + '</span>'
        : '<span style="font-size:10px;color:var(--muted)">' + esc(tr('dashboard.unconfigured')) + '</span>';
      var toolsBadge = p.tools_count != null ? '<span style="font-size:10px;color:var(--muted)">' + esc(tr('dashboard.tools_count', { n: p.tools_count })) + '</span>' : '';
      html += '<div class="card" style="padding:12px;display:flex;flex-direction:column;gap:4px">';
      html += '<div style="display:flex;justify-content:space-between;align-items:center"><strong style="font-size:13px">' + esc(p.name) + '</strong>' + badge + '</div>';
      html += '<div style="font-size:11px;color:var(--muted);flex:1">' + esc(p.description) + toolsBadge + '</div>';
      html += '<div style="font-size:10px;color:var(--muted);text-transform:uppercase;letter-spacing:0.5px">' + esc(p.category) + '</div>';
      html += '<button data-conn-quick-add="' + esc(p.id) + '" style="background:var(--bg);border:1px solid var(--border);color:var(--ink);padding:4px;border-radius:3px;cursor:pointer;font-size:11px;margin-top:4px">' + esc(configured ? tr('dashboard.add_another') : tr('dashboard.add')) + '</button>';
      html += '</div>';
    });
    html += '</div>';
    // Configured connections
    html += '<h3 style="margin:18px 0 8px 0;font-size:13px;color:var(--muted)">' + esc(tr('dashboard.configured')) + '</h3>';
    if (!conns.length) {
      html += '<div class="empty-state">' + esc(tr('dashboard.no_connections_yet')) + '</div>';
    } else {
      conns.forEach(function(c) {
        var statusColor = c.status === 'ok' ? 'var(--green)' : c.status === 'fail' ? 'var(--red)' : 'var(--muted)';
        var statusIcon = c.status === 'ok' ? '\u2713' : c.status === 'fail' ? '\u2717' : '\u00b7';
        var prov = catalog.find(function(p) { return p.id === c.provider; });
        html += '<div class="card" style="padding:12px;margin-bottom:8px;display:flex;gap:12px;align-items:center">';
        html += '<div style="flex:1"><div style="display:flex;gap:6px;align-items:center"><strong>' + esc(prov ? prov.name : c.provider) + '</strong>';
        html += '<span style="font-size:11px;color:var(--muted)">' + esc(c.name) + '</span>';
        if (!c.enabled) html += '<span style="font-size:10px;color:var(--orange)">' + esc(tr('dashboard.stat_paused')) + '</span>';
        html += '</div>';
        html += '<div style="font-size:11px;color:var(--muted);margin-top:2px">' + esc(tr('dashboard.credentials_label')) + (c.credential_keys.join(', ') || tr('dashboard.none')) + (c.last_used_at ? esc(tr('dashboard.last_used')) + new Date(c.last_used_at * 1000).toLocaleString() : '') + '</div>';
        if (c.last_error) html += '<div style="font-size:11px;color:var(--red);margin-top:2px">' + esc(c.last_error.slice(0, 120)) + '</div>';
        html += '</div>';
        html += '<span style="font-size:12px;color:' + statusColor + '">' + statusIcon + ' ' + c.status + '</span>';
        html += '<button data-conn-test="' + c.id + '" style="background:var(--bg);border:1px solid var(--border);padding:5px 10px;border-radius:3px;cursor:pointer;font-size:11px">' + esc(tr('dashboard.test')) + '</button>';
        html += '<button data-conn-del="' + c.id + '" style="background:transparent;border:1px solid var(--red);color:var(--red);padding:5px 10px;border-radius:3px;cursor:pointer;font-size:11px">' + esc(tr('dashboard.delete')) + '</button>';
        html += '</div>';
      });
    }
    // MCP servers
    html += '<h3 style="margin:24px 0 8px 0;font-size:13px;color:var(--muted)">' + esc(tr('dashboard.mcp_servers')) + '</h3>';
    if (!mcps.length) {
      html += '<div class="empty-state">' + esc(tr('dashboard.no_mcp_servers')) + '</div>';
    } else {
      mcps.forEach(function(s) {
        var toolsCount = 0;
        try { toolsCount = (JSON.parse(s.tools_cache || '[]')).length; } catch (e) {}
        html += '<div class="card" style="padding:12px;margin-bottom:8px;display:flex;gap:12px;align-items:center">';
        html += '<div style="flex:1"><div><strong>' + esc(s.name) + '</strong> <span style="font-size:11px;color:var(--muted)">(' + esc(s.transport) + ')</span></div>';
        if (s.url) html += '<div style="font-size:11px;color:var(--muted);margin-top:2px">' + esc(tr('dashboard.url_label')) + '<code style="background:var(--bg-soft);padding:1px 4px;border-radius:2px">' + esc(s.url) + '</code></div>';
        if (s.command) html += '<div style="font-size:11px;color:var(--muted);margin-top:2px">' + esc(tr('dashboard.cmd_label')) + '<code style="background:var(--bg-soft);padding:1px 4px;border-radius:2px">' + esc(JSON.stringify(s.command)) + '</code></div>';
        if (s.last_error) html += '<div style="font-size:11px;color:var(--red);margin-top:2px">' + esc(s.last_error.slice(0, 120)) + '</div>';
        html += '<div style="font-size:11px;color:var(--muted);margin-top:4px">' + esc(tr('dashboard.tools_cached', { n: toolsCount })) + (s.tools_cached_at ? ' · ' + new Date(s.tools_cached_at * 1000).toLocaleString() : '') + '</div>';
        html += '</div>';
        html += '<button data-mcp-discover="' + esc(s.name) + '" style="background:var(--bg);border:1px solid var(--border);padding:5px 10px;border-radius:3px;cursor:pointer;font-size:11px">' + esc(tr('dashboard.discover')) + '</button>';
        html += '<button data-mcp-del="' + esc(s.name) + '" style="background:transparent;border:1px solid var(--red);color:var(--red);padding:5px 10px;border-radius:3px;cursor:pointer;font-size:11px">' + esc(tr('dashboard.delete')) + '</button>';
        html += '</div>';
      });
    }
    html += '</div>';
    main.innerHTML = html;
    renderOutline();
    // Wire buttons
    document.getElementById('conn-add-btn').addEventListener('click', function() { showConnAddDialog(); });
    document.getElementById('mcp-add-btn').addEventListener('click', function() { showMcpAddDialog(); });
    main.querySelectorAll('[data-conn-quick-add]').forEach(function(b) {
      b.addEventListener('click', function() { showConnAddDialog(b.dataset.connQuickAdd); });
    });
    main.querySelectorAll('[data-conn-test]').forEach(function(b) {
      b.addEventListener('click', async function() {
        var r = await fetch('/api/connections/' + b.dataset.connTest + '/test', {method: 'POST'});
        var d = await r.json();
        notify(d.ok ? '\u2713 OK\n' + JSON.stringify(d.info, null, 2) : '\u2717 ' + d.error);
        renderConnectionsView();
      });
    });
    main.querySelectorAll('[data-conn-del]').forEach(function(b) {
      b.addEventListener('click', async function() {
        dialog.confirm({ title: tr('dashboard.delete_connection_title'), message: tr('dashboard.are_you_sure'), onConfirm: async function() {
          await fetch('/api/connections/' + b.dataset.connDel, {method: 'DELETE'});
          renderConnectionsView();
        }});
      });
    });
    main.querySelectorAll('[data-mcp-discover]').forEach(function(b) {
      b.addEventListener('click', async function() {
        b.disabled = true; b.textContent = tr('dashboard.discovering');
        var r = await fetch('/api/mcp/servers/' + b.dataset.mcpDiscover + '/discover', {method: 'POST'});
        var d = await r.json();
        b.disabled = false; b.textContent = tr('dashboard.discover');
        notify(d.ok ? '\u2713 ' + tr('dashboard.found_tools', { n: d.tools.length }) : '\u2717 ' + d.error);
        renderConnectionsView();
      });
    });
    main.querySelectorAll('[data-mcp-del]').forEach(function(b) {
      b.addEventListener('click', async function() {
        dialog.confirm({ title: tr('dashboard.delete_mcp_title'), message: tr('dashboard.are_you_sure'), onConfirm: async function() {
          await fetch('/api/mcp/servers/' + b.dataset.mcpDel, {method: 'DELETE'});
          renderConnectionsView();
        }});
      });
    });
  } catch (e) {
    main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.error_prefix')) + esc(e.message) + '</div>';
  }
}

async function showConnAddDialog(providerId) {
  var catalog = _connCatalog || await loadConnCatalog();
  var prov = providerId ? catalog.find(function(p) { return p.id === providerId; }) : null;
  if (!prov) {
    // Step 1: pick provider
    dialog.show({
      title: tr('dashboard.add_connection_dialog'),
      description: tr('dashboard.pick_provider'),
      fields: [{
        key: 'provider_id', label: tr('dashboard.provider_label'), type: 'select',
        options: catalog.map(function(p) { return { value: p.id, label: p.name + ' (' + p.category + ')' }; }),
        required: true
      }],
      submitLabel: tr('dashboard.next'),
      onSubmit: function(d) {
        var chosen = catalog.find(function(p) { return p.id === d.provider_id; });
        if (chosen) showConnAddDialog(chosen.id);
      }
    });
    return;
  }
  // Step 2: collect credentials
  var fields = [{ key: 'name', label: tr('dashboard.label_field'), type: 'text', required: true }];
  prov.fields.forEach(function(f) {
    fields.push({
      key: f.key, label: f.label, type: f.type || 'text', required: f.required !== false,
      placeholder: f.placeholder || ''
    });
  });
  dialog.show({
    title: tr('dashboard.configure', { name: prov.name }),
    description: prov.description,
    fields: fields,
    submitLabel: tr('dashboard.save_lower'),
    validate: function(d) {
      if (!d.name) return tr('dashboard.label_required');
      var missing = [];
      fields.forEach(function(f) {
        if (f.required && !d[f.key]) missing.push(f.label);
      });
      if (missing.length) return tr('dashboard.missing') + missing.join(', ');
      return null;
    },
    onSubmit: async function(d) {
      var creds = {};
      fields.forEach(function(f) {
        if (f.key !== 'name' && d[f.key]) creds[f.key] = d[f.key];
      });
      var r = await fetch('/api/connections', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({provider: prov.id, name: d.name, credentials: creds})
      });
      var data = await r.json();
      if (data.error) { notify(tr('dashboard.error_prefix') + data.error); return; }
      renderConnectionsView();
    }
  });
}

async function showMcpAddDialog() {
  // Popular MCP servers registry
  var POPULAR_MCP = [
    { name: 'filesystem', transport: 'stdio', command: ['npx', '-y', '@modelcontextprotocol/server-filesystem'], description: tr('dashboard.mcp_desc_filesystem') },
    { name: 'git',        transport: 'stdio', command: ['npx', '-y', '@modelcontextprotocol/server-git'],        description: tr('dashboard.mcp_desc_git') },
    { name: 'github',     transport: 'stdio', command: ['npx', '-y', '@modelcontextprotocol/server-github'],     description: tr('dashboard.mcp_desc_github') },
    { name: 'playwright', transport: 'stdio', command: ['npx', '-y', '@modelcontextprotocol/server-playwright'], description: tr('dashboard.mcp_desc_playwright') },
    { name: 'puppeteer',  transport: 'stdio', command: ['npx', '-y', '@modelcontextprotocol/server-puppeteer'],  description: tr('dashboard.mcp_desc_puppeteer') },
    { name: 'brave-search', transport: 'stdio', command: ['npx', '-y', '@modelcontextprotocol/server-brave-search'], description: tr('dashboard.mcp_desc_brave_search') },
    { name: 'postgres',   transport: 'stdio', command: ['npx', '-y', '@modelcontextprotocol/server-postgres'],   description: tr('dashboard.mcp_desc_postgres') },
    { name: 'sqlite',     transport: 'stdio', command: ['npx', '-y', '@modelcontextprotocol/server-sqlite'],     description: tr('dashboard.mcp_desc_sqlite') },
    { name: 'slack',      transport: 'stdio', command: ['npx', '-y', '@modelcontextprotocol/server-slack'],      description: tr('dashboard.mcp_desc_slack') },
    { name: 'fetch',      transport: 'stdio', command: ['uvx', 'mcp-server-fetch'],                                  description: tr('dashboard.mcp_desc_fetch') },
  ];
  var popularOptions = POPULAR_MCP.map(function(m) { return { value: m.name, label: m.name + ' — ' + m.description }; });
  popularOptions.unshift({ value: '__custom__', label: tr('dashboard.custom_below') });

  dialog.show({
    title: tr('dashboard.add_mcp_server'),
    description: tr('dashboard.pick_or_define'),
    fields: [
      { key: 'popular', label: tr('dashboard.popular_servers'), type: 'select', options: popularOptions, default: '__custom__' },
      { key: 'name', label: tr('dashboard.name_field'), type: 'text', required: true, placeholder: 'e.g. my-server' },
      { key: 'transport', label: tr('dashboard.transport_label'), type: 'select', options: ['stdio', 'http', 'sse'], default: 'stdio' },
      { key: 'command', label: tr('dashboard.command_label'), type: 'text', placeholder: 'e.g. npx -y @modelcontextprotocol/server-git' },
      { key: 'url', label: tr('dashboard.url_field'), type: 'text', placeholder: 'https://example.com/mcp' },
    ],
    submitLabel: tr('dashboard.save_lower'),
    validate: function(d) {
      if (!d.name) return tr('dashboard.name_required');
      if (d.transport === 'stdio') {
        // "popular" dropdown supplies command automatically when a known server is selected.
        var hasPopular = d.popular && d.popular !== '__custom__' &&
          POPULAR_MCP.some(function(m) { return m.name === d.popular; });
        if (!hasPopular && !d.command) return tr('dashboard.command_required');
      }
      if (d.transport !== 'stdio' && !d.url) return tr('dashboard.url_required');
      return null;
    },
    onSubmit: async function(d) {
      var payload = { name: d.name, transport: d.transport };
      if (d.transport === 'stdio') {
        var cmd = d.command;
        if (d.popular && d.popular !== '__custom__') {
          var found = POPULAR_MCP.find(function(m) { return m.name === d.popular; });
          if (found) { cmd = found.command.join(' '); if (!d.name) d.name = found.name; }
        }
        payload.command = cmd ? cmd.split(/\s+/) : null;
      } else {
        payload.url = d.url;
      }
      var r = await fetch('/api/mcp/servers', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(payload)
      });
      var data = await r.json();
      if (data.error) { notify(tr('dashboard.error_prefix') + data.error); return; }
      renderConnectionsView();
    }
  });
}

async function renderCodeTodosView() {
  var main = document.getElementById('main-content');
  main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.loading_code_todos')) + '</div>';
  try {
    var url = '/api/code_todos';
    var resp = await fetch(url);
    var data = await resp.json();
    var rows = data.rows || [];
    var summary = data.summary || {};
    var html = '';
    html += '<div class="view-header"><h1>' + esc(tr('dashboard.code_todos_title')) + '</h1>';
    html += '<div class="muted">' + esc(tr('dashboard.code_todos_stats', { total: summary.total || 0, open: Object.values(summary.by_priority||{}).reduce((a,b)=>a+b,0) })) + '</div></div>';
    // Priority filter
    html += '<div class="filters" style="margin:12px 0;display:flex;gap:8px;align-items:center">';
    html += '<label style="color:var(--muted);font-size:12px">' + esc(tr('dashboard.priority_label')) + '</label>';
    ['urgent','high','normal','low'].forEach(function(p) {
      var c = (summary.by_priority||{})[p] || 0;
      var color = p === 'urgent' ? 'var(--red)' : p === 'high' ? 'var(--orange)' : p === 'low' ? 'var(--muted)' : 'var(--ink)';
      html += '<button data-prio="' + p + '" style="background:var(--bg-soft);border:1px solid var(--border);padding:4px 10px;border-radius:3px;cursor:pointer;font-size:12px;color:' + color + '">' + p + ' (' + c + ')</button>';
    });
    html += '<button data-prio="all" style="background:var(--bg-soft);border:1px solid var(--border);padding:4px 10px;border-radius:3px;cursor:pointer;font-size:12px">' + esc(tr('dashboard.all')) + '</button>';
    html += '</div>';
    // List
    if (rows.length === 0) {
      html += '<div class="empty-state">' + esc(tr('dashboard.code_todos_empty_pre')) + '<code>ops index code_todos</code>' + esc(tr('dashboard.code_todos_empty_post')) + '</div>';
    } else {
      var byProject = {};
      rows.forEach(function(r) {
        var k = r.project_key || 'unassigned';
        byProject[k] = byProject[k] || [];
        byProject[k].push(r);
      });
      Object.keys(byProject).sort().forEach(function(proj) {
        html += '<div class="card" style="margin-bottom:14px">';
        html += '<h3 style="margin:0 0 8px 0;font-size:13px;color:var(--blue)">' + esc(proj) + ' <span style="color:var(--muted);font-weight:400">(' + byProject[proj].length + ')</span></h3>';
        byProject[proj].forEach(function(t) {
          var priColor = t.priority === 'urgent' ? 'var(--red)' : t.priority === 'high' ? 'var(--orange)' : 'var(--muted)';
          html += '<div data-todo-id="' + t.id + '" class="todo-row" style="display:flex;gap:8px;align-items:flex-start;padding:6px 0;border-bottom:1px solid var(--border)">';
          html += '<input type="checkbox" ' + (t.done ? 'checked' : '') + ' style="margin-top:3px;width:14px;height:14px;cursor:pointer">';
          html += '<span style="font-size:11px;font-weight:600;color:' + priColor + ';min-width:60px;margin-top:2px">' + t.priority + '</span>';
          html += '<span style="font-size:11px;color:var(--muted);min-width:50px;margin-top:2px">' + t.kind + '</span>';
          html += '<div style="flex:1;font-size:13px;color:var(--ink)">' + esc(t.content) + '</div>';
          html += '<div style="font-size:11px;color:var(--muted);max-width:280px;text-align:right;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">' + esc(t.file_path.split('/').slice(-2).join('/')) + ':' + t.line + '</div>';
          html += '</div>';
        });
        html += '</div>';
      });
    }
    main.innerHTML = html;
    renderOutline();
    // Wire priority filter
    main.querySelectorAll('[data-prio]').forEach(function(b) {
      b.addEventListener('click', function() {
        var p = b.dataset.prio;
        if (p === 'all') { renderCodeTodosView(); return; }
        fetch('/api/code_todos?priority=' + p).then(function(r){return r.json();}).then(function(d){
          data.rows = d.rows;
          renderCodeTodosView();
        });
      });
    });
    // Wire done toggles
    main.querySelectorAll('.todo-row input[type=checkbox]').forEach(function(cb) {
      cb.addEventListener('change', function() {
        var id = cb.closest('.todo-row').dataset.todoId;
        fetch('/api/code_todos/done', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({id: parseInt(id), done: cb.checked})});
      });
    });
  } catch (e) { main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.error_prefix')) + esc(e.message) + '</div>'; }
}

// ============================================================
// Decisions view (🔖)
// ============================================================
async function renderDecisionsView() {
  var main = document.getElementById('main-content');
  main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.loading_decisions')) + '</div>';
  try {
    var resp = await fetch('/api/decisions');
    var data = await resp.json();
    var rows = data.rows || [];
    var html = '';
    html += '<div class="view-header"><h1>' + esc(tr('dashboard.decisions_title')) + '</h1>';
    html += '<div class="muted">' + esc(tr('dashboard.decisions_stats', { n: rows.length })) + '</div></div>';
    html += '<button id="add-decision" style="background:var(--blue);color:#fff;border:none;padding:6px 14px;border-radius:4px;cursor:pointer;font-size:13px">' + esc(tr('dashboard.new_decision')) + '</button>';
    if (rows.length === 0) {
      html += '<div class="empty-state">' + esc(tr('dashboard.decisions_empty_pre')) + '<code>ops decision \'title\' \'decision\'</code>' + esc(tr('dashboard.decisions_empty_post')) + '</div>';
    } else {
      rows.forEach(function(d) {
        html += '<div class="card" style="margin-bottom:14px;border-left:3px solid var(--blue)">';
        html += '<h3 style="margin:0 0 4px 0;font-size:14px">' + esc(d.title) + '</h3>';
        html += '<div style="font-size:11px;color:var(--muted);margin-bottom:8px">';
        html += esc(d.project_key || 'general') + ' · ' + new Date(d.decided_at * 1000).toLocaleDateString();
        if (d.tags && d.tags.length) html += ' · ' + d.tags.map(function(t){return '<span class="pill" style="background:var(--bg-active);color:var(--blue);font-size:10px;padding:1px 6px;border-radius:3px;margin-right:3px">' + esc(t) + '</span>';}).join('');
        html += '</div>';
        html += '<div style="font-size:13px;color:var(--ink)"><strong>→</strong> ' + esc(d.decision) + '</div>';
        if (d.context) html += '<div style="font-size:12px;color:var(--muted);margin-top:6px"><em>' + esc(tr('dashboard.why_label')) + '</em> ' + esc(d.context) + '</div>';
        if (d.consequences) html += '<div style="font-size:12px;color:var(--muted);margin-top:4px"><em>' + esc(tr('dashboard.consequences_label')) + '</em> ' + esc(d.consequences) + '</div>';
        if (d.links && d.links.length) {
          html += '<div style="font-size:11px;margin-top:6px">';
          d.links.forEach(function(l) {
            html += '<a href="' + esc(l.url || '#') + '" target="_blank" style="color:var(--blue);margin-right:8px">' + esc(l.label || l.url) + '</a>';
          });
          html += '</div>';
        }
        html += '<button data-decision-del="' + d.id + '" style="background:transparent;border:none;color:var(--muted);font-size:11px;cursor:pointer;margin-top:6px">' + esc(tr('dashboard.delete')) + '</button>';
        html += '</div>';
      });
    }
    main.innerHTML = html;
    renderOutline();
    document.getElementById('add-decision').addEventListener('click', async function() {
      var t = await promptAction(tr('dashboard.decision_title_prompt'), _promptLabels());
      if (!t) return;
      var d = await promptAction(tr('dashboard.what_decided_prompt'), _promptLabels());
      if (!d) return;
      fetch('/api/decision', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({title: t, decision: d})}).then(function(){renderDecisionsView();});
    });
    main.querySelectorAll('[data-decision-del]').forEach(function(b) {
      b.addEventListener('click', async function() {
        if (!await confirmAction(tr('dashboard.confirm_delete_decision'), _confirmLabels())) return;
        fetch('/api/decision/' + b.dataset.decisionDel, {method:'DELETE'}).then(function(){renderDecisionsView();});
      });
    });
  } catch (e) { main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.error_prefix')) + esc(e.message) + '</div>'; }
}

// ============================================================
// Costs view (💸)
// ============================================================
async function renderCostsView() {
  var main = document.getElementById('main-content');
  main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.loading_costs')) + '</div>';
  try {
    var resp = await fetch('/api/costs');
    var data = await resp.json();
    var rows = data.rows || [];
    var s = data.summary || {};
    var html = '';
    html += '<div class="view-header"><h1>' + esc(tr('dashboard.costs_title')) + '</h1>';
    html += '<div class="muted">' + esc(tr('dashboard.costs_subtitle')) + '</div></div>';
    // Summary cards
    html += '<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px;margin-bottom:16px">';
    html += '<div class="card" style="padding:14px"><div style="font-size:11px;color:var(--muted);text-transform:uppercase">' + esc(tr('dashboard.stat_total')) + '</div><div style="font-size:24px;font-weight:600;color:var(--ink);margin-top:4px">€' + ((s.total_cents||0)/100).toFixed(2) + '</div></div>';
    if (s.by_provider && s.by_provider.length) {
      s.by_provider.slice(0, 3).forEach(function(p) {
        html += '<div class="card" style="padding:14px"><div style="font-size:11px;color:var(--muted);text-transform:uppercase">' + esc(p.provider) + '</div><div style="font-size:20px;font-weight:600;color:var(--ink);margin-top:4px">' + p.currency + ' ' + (p.total_cents/100).toFixed(2) + '</div></div>';
      });
    }
    html += '</div>';
    // Add button
    html += '<button id="add-cost" style="background:var(--blue);color:#fff;border:none;padding:6px 14px;border-radius:4px;cursor:pointer;font-size:13px">' + esc(tr('dashboard.log_cost')) + '</button>';
    html += '<h3 style="margin-top:20px">' + esc(tr('dashboard.recent')) + '</h3>';
    if (rows.length === 0) {
      html += '<div class="empty-state">' + esc(tr('dashboard.costs_empty_pre')) + '<code>ops cost add --provider cloudflare --amount 5.0</code></div>';
    } else {
      html += '<table style="width:100%;font-size:13px;border-collapse:collapse"><thead><tr style="border-bottom:1px solid var(--border);text-align:left;color:var(--muted);font-size:11px"><th style="padding:6px">' + esc(tr('dashboard.col_period')) + '</th><th style="padding:6px">' + esc(tr('dashboard.col_provider')) + '</th><th style="padding:6px;text-align:right">' + esc(tr('dashboard.col_amount')) + '</th><th style="padding:6px">' + esc(tr('dashboard.col_category')) + '</th><th style="padding:6px">' + esc(tr('dashboard.col_project')) + '</th><th style="padding:6px">' + esc(tr('dashboard.col_description')) + '</th></tr></thead><tbody>';
      rows.slice(0, 50).forEach(function(r) {
        html += '<tr style="border-bottom:1px solid var(--border)">';
        html += '<td style="padding:6px;color:var(--muted)">' + esc(r.period) + '</td>';
        html += '<td style="padding:6px;color:var(--ink)">' + esc(r.provider) + '</td>';
        html += '<td style="padding:6px;text-align:right;color:var(--ink);font-variant-numeric:tabular-nums">' + r.currency + ' ' + (r.amount_cents/100).toFixed(2) + '</td>';
        html += '<td style="padding:6px;color:var(--muted)">' + esc(r.category) + '</td>';
        html += '<td style="padding:6px">' + (r.project_key ? '<span class="pill" style="background:var(--bg-active);color:var(--blue);font-size:10px;padding:1px 6px;border-radius:3px">' + esc(r.project_key) + '</span>' : '—') + '</td>';
        html += '<td style="padding:6px;color:var(--muted);font-size:12px">' + esc((r.description||'').slice(0,60)) + '</td>';
        html += '</tr>';
      });
      html += '</tbody></table>';
    }
    main.innerHTML = html;
    renderOutline();
    document.getElementById('add-cost').addEventListener('click', async function() {
      var provider = await promptAction(tr('dashboard.provider_prompt'), _promptLabels());
      if (!provider) return;
      var amount = await promptAction(tr('dashboard.amount_prompt'), _promptLabels());
      if (!amount) return;
      var currency = await promptAction(tr('dashboard.currency_prompt'), _promptLabels({ defaultValue: 'EUR' })) || 'EUR';
      var desc = await promptAction(tr('dashboard.description_prompt'), _promptLabels()) || '';
      fetch('/api/cost', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({provider: provider, amount: parseFloat(amount), currency: currency, description: desc})}).then(function(){renderCostsView();});
    });
  } catch (e) { main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.error_prefix')) + esc(e.message) + '</div>'; }
}

// ============================================================
// Revenue view (💰) — Apple + Google
// ============================================================
async function renderRevenueView() {
  var main = document.getElementById('main-content');
  main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.loading_revenue')) + '</div>';
  try {
    var rSummary = await fetch('/api/revenue/summary').then(function(r){return r.json();});
    var rDaily = await fetch('/api/revenue/daily').then(function(r){return r.json();});
    var rEvents = await fetch('/api/revenue/events?limit=20').then(function(r){return r.json();});
    var rSources = await fetch('/api/revenue/sources').then(function(r){return r.json();});
    var s = rSummary, daily = rDaily.rows || [], events = rEvents.rows || [], sources = rSources.rows || [];

    function fmtCents(c) { return '€' + (c/100).toLocaleString('en-US', {minimumFractionDigits: 2, maximumFractionDigits: 2}); }
    function fmtDate(ts) { var d = new Date(ts*1000); return d.toISOString().slice(0,10); }

    var html = '';
    html += '<div class="view-header"><h1>' + esc(tr('dashboard.revenue_title')) + '</h1>';
    html += '<div class="muted">' + esc(tr('views.revenue_subtitle', { sources: sources.length, events: s.count })) + '</div>';
    html += '<div style="flex:1"></div>';
    html += '<button id="rev-seed" style="background:var(--bg-soft);color:var(--ink);border:1px solid var(--border);padding:6px 12px;border-radius:4px;cursor:pointer;font-size:12px;margin-right:6px">' + esc(tr('common.seed_mock')) + '</button>';
    html += '<button id="rev-poll" style="background:var(--blue);color:#fff;border:none;padding:6px 12px;border-radius:4px;cursor:pointer;font-size:12px">' + esc(tr('common.poll_all')) + '</button></div>';

    // Summary cards
    html += '<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:10px;margin:14px 0">';
    html += '<div class="card" style="padding:14px"><div style="font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:0.5px">' + esc(tr('revenue.total_revenue')) + '</div>';
    html += '<div style="font-size:24px;font-weight:600;color:var(--green);margin-top:4px">' + fmtCents(s.total_cents) + '</div>';
    html += '<div style="font-size:11px;color:var(--muted);margin-top:2px">' + esc(tr('dashboard.events_count', { n: s.count })) + '</div></div>';
    (s.by_source || []).forEach(function(r) {
      html += '<div class="card" style="padding:14px"><div style="font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:0.5px">' + esc(r.source_type) + '</div>';
      html += '<div style="font-size:24px;font-weight:600;margin-top:4px">' + fmtCents(r.total) + '</div>';
      html += '<div style="font-size:11px;color:var(--muted);margin-top:2px">' + esc(tr('dashboard.events_count', { n: r.cnt })) + '</div></div>';
    });
    html += '</div>';

    // Daily chart (simple SVG bar chart)
    if (daily.length > 0) {
      var max = Math.max.apply(null, daily.map(function(d){return Math.abs(d.total);}).concat([1]));
      var w = 100 / daily.length;
      var svg = '<svg viewBox="0 0 100 30" preserveAspectRatio="none" style="width:100%;height:80px;background:var(--bg-soft);border-radius:6px;padding:6px;box-sizing:border-box">';
      daily.slice(-30).forEach(function(d, i, arr) {
        var x = (i / arr.length) * 100;
        var h = Math.max(0.5, (Math.abs(d.total) / max) * 26);
        var y = 28 - h;
        var color = d.total >= 0 ? 'var(--green)' : 'var(--red)';
        svg += '<rect x="' + x.toFixed(2) + '" y="' + y.toFixed(2) + '" width="' + (100/arr.length - 0.2).toFixed(2) + '" height="' + h.toFixed(2) + '" fill="' + color + '" opacity="0.85"/>';
      });
      svg += '</svg>';
      html += '<div class="card" style="padding:14px;margin-bottom:14px"><div style="font-size:13px;font-weight:500;margin-bottom:8px">' + esc(tr('revenue.recent_days')) + '</div>' + svg + '</div>';
    }

    // By project + by type side by side
    html += '<div style="display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-bottom:14px">';
    html += '<div class="card" style="padding:14px"><div style="font-size:13px;font-weight:500;margin-bottom:10px">' + esc(tr('revenue.by_project')) + '</div>';
    if ((s.by_project || []).length === 0) html += '<div class="muted" style="font-size:12px">' + esc(tr('dashboard.no_revenue_yet')) + '</div>';
    var maxP = Math.max.apply(null, (s.by_project || []).map(function(r){return Math.abs(r.total);}).concat([1]));
    (s.by_project || []).forEach(function(r) {
      var pct = (Math.abs(r.total) / maxP) * 100;
      html += '<div style="margin-bottom:6px"><div style="display:flex;justify-content:space-between;font-size:12px;margin-bottom:2px"><span>' + esc(r.project_key) + '</span><span style="color:var(--muted)">' + fmtCents(r.total) + ' · ' + r.cnt + '</span></div>';
      html += '<div style="background:var(--bg);border-radius:3px;height:6px;overflow:hidden"><div style="background:var(--blue);height:100%;width:' + pct.toFixed(1) + '%"></div></div></div>';
    });
    html += '</div>';
    html += '<div class="card" style="padding:14px"><div style="font-size:13px;font-weight:500;margin-bottom:10px">' + esc(tr('revenue.by_event_type')) + '</div>';
    if ((s.by_type || []).length === 0) html += '<div class="muted" style="font-size:12px">' + esc(tr('dashboard.no_events')) + '</div>';
    (s.by_type || []).forEach(function(r) {
      var color = r.total >= 0 ? 'var(--green)' : 'var(--red)';
      html += '<div style="display:flex;justify-content:space-between;font-size:12px;padding:3px 0"><span>' + esc(r.event_type) + '</span><span style="color:' + color + '">' + fmtCents(r.total) + ' <span style="color:var(--muted)">(' + r.cnt + ')</span></span></div>';
    });
    html += '</div></div>';

    // Margin by project (revenue - costs)
    try {
      var rMargin = await fetch('/api/revenue/margin').then(function(r){return r.json();});
      var mrows = (rMargin.rows || []).filter(function(r){return r.project_key !== 'TOTAL' && (r.revenue_cents > 0 || r.cost_cents > 0);});
      if (mrows.length > 0) {
        html += '<h3 style="margin:18px 0 8px 0;font-size:13px;color:var(--muted)">' + esc(tr('revenue.margin_title')) + '</h3>';
        html += '<div class="card" style="padding:14px">';
        mrows.forEach(function(r) {
          var marginColor = r.margin_cents >= 0 ? 'var(--green)' : 'var(--red)';
          var marginPctStr = r.margin_pct === null ? '—' : r.margin_pct.toFixed(1) + '%';
          html += '<div style="display:grid;grid-template-columns:200px 1fr 1fr 1fr 80px;gap:10px;align-items:center;padding:6px 0;border-bottom:1px solid var(--border);font-size:12px">';
          html += '<div><strong>' + esc(r.project_key) + '</strong></div>';
          html += '<div style="text-align:right;color:var(--blue)">' + fmtCents(r.revenue_cents) + '</div>';
          html += '<div style="text-align:right;color:var(--amber)">' + fmtCents(r.cost_cents) + '</div>';
          html += '<div style="text-align:right;color:' + marginColor + ';font-weight:600">' + fmtCents(r.margin_cents) + '</div>';
          html += '<div style="text-align:right;color:' + marginColor + '">' + marginPctStr + '</div>';
          html += '</div>';
        });
        // Header row
        html = html.replace('<div style="display:grid;grid-template-columns:200px 1fr 1fr 1fr 80px;gap:10px;align-items:center;padding:6px 0;border-bottom:1px solid var(--border);font-size:12px">',
          '<div style="display:grid;grid-template-columns:200px 1fr 1fr 1fr 80px;gap:10px;align-items:center;padding:6px 0;border-bottom:1px solid var(--border);font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:0.5px">' +
          '<div>' + esc(tr('dashboard.col_project')) + '</div><div style="text-align:right">' + esc(tr('dashboard.col_revenue')) + '</div><div style="text-align:right">' + esc(tr('dashboard.col_costs')) + '</div><div style="text-align:right">' + esc(tr('dashboard.col_margin')) + '</div><div style="text-align:right">%</div></div>' +
          '<div style="display:grid;grid-template-columns:200px 1fr 1fr 1fr 80px;gap:10px;align-items:center;padding:6px 0;border-bottom:1px solid var(--border);font-size:12px">');
        // Grand total
        var total = (rMargin.rows || []).find(function(r){return r.project_key === 'TOTAL';});
        if (total) {
          var tColor = total.margin_cents >= 0 ? 'var(--green)' : 'var(--red)';
          var tPct = total.margin_pct === null ? '—' : total.margin_pct.toFixed(1) + '%';
          html += '<div style="display:grid;grid-template-columns:200px 1fr 1fr 1fr 80px;gap:10px;align-items:center;padding:10px 0 0 0;margin-top:6px;border-top:2px solid var(--border);font-size:13px;font-weight:600">';
          html += '<div>' + esc(tr('revenue.total')) + '</div>';
          html += '<div style="text-align:right;color:var(--blue)">' + fmtCents(total.revenue_cents) + '</div>';
          html += '<div style="text-align:right;color:var(--amber)">' + fmtCents(total.cost_cents) + '</div>';
          html += '<div style="text-align:right;color:' + tColor + '">' + fmtCents(total.margin_cents) + '</div>';
          html += '<div style="text-align:right;color:' + tColor + '">' + tPct + '</div>';
          html += '</div>';
        }
        html += '</div>';
      }
    } catch (e) { console.log('margin fetch failed', e); }

    // Sources
    html += '<h3 style="margin:18px 0 8px 0;font-size:13px;color:var(--muted)">' + esc(tr('dashboard.connected_sources')) + '</h3>';
    if (sources.length === 0) {
      html += '<div class="empty-state">' + esc(tr('dashboard.no_sources')) + '</div>';
    } else {
      sources.forEach(function(src) {
        var statusColor = src.last_poll_status === 'ok' ? 'var(--green)' : (src.last_poll_status === 'error' ? 'var(--red)' : 'var(--muted)');
        var enabledBadge = src.enabled ? '<span style="background:var(--green);color:#fff;padding:1px 6px;border-radius:3px;font-size:10px">' + esc(tr('dashboard.on')) + '</span>' : '<span style="background:var(--bg-soft);color:var(--muted);padding:1px 6px;border-radius:3px;font-size:10px">' + esc(tr('dashboard.off')) + '</span>';
        html += '<div class="card" style="padding:10px;margin-bottom:6px;display:flex;justify-content:space-between;align-items:center">';
        html += '<div style="flex:1"><div style="font-size:13px"><strong>' + esc(src.name) + '</strong> ' + enabledBadge + ' <span style="color:var(--muted);font-size:11px;margin-left:6px">' + esc(src.source_type) + ' · ' + esc(src.project_key) + ' · ' + esc(src.currency) + '</span></div>';
        html += '<div style="font-size:11px;color:var(--muted);margin-top:2px">' + esc(tr('dashboard.last_poll')) + (src.last_poll_at ? new Date(src.last_poll_at*1000).toLocaleString() : tr('common.never')) + ' <span style="color:' + statusColor + '">· ' + (src.last_poll_status || '—') + '</span></div>';
        if (src.last_poll_error) html += '<div style="font-size:11px;color:var(--red);margin-top:2px">' + esc(src.last_poll_error) + '</div>';
        html += '</div>';
        html += '<div style="display:flex;gap:4px"><button data-rev-test="' + src.id + '" style="background:var(--bg-soft);color:var(--ink);border:1px solid var(--border);padding:4px 10px;border-radius:3px;cursor:pointer;font-size:11px">' + esc(tr('dashboard.test')) + '</button>';
        html += '<button data-rev-poll="' + src.id + '" style="background:var(--blue);color:#fff;border:none;padding:4px 10px;border-radius:3px;cursor:pointer;font-size:11px">' + esc(tr('dashboard.poll')) + '</button>';
        html += '<button data-rev-del="' + src.id + '" style="background:transparent;color:var(--red);border:1px solid var(--red);padding:4px 8px;border-radius:3px;cursor:pointer;font-size:11px">×</button></div></div>';
      });
    }

    // Recent events
    html += '<h3 style="margin:18px 0 8px 0;font-size:13px;color:var(--muted)">' + esc(tr('revenue.recent_events')) + '</h3>';
    if (events.length === 0) {
      html += '<div class="empty-state">' + esc(tr('dashboard.no_events_yet')) + '</div>';
    } else {
      html += '<table style="width:100%;border-collapse:collapse;font-size:12px"><thead><tr style="border-bottom:1px solid var(--border);text-align:left;color:var(--muted)">';
      html += '<th style="padding:6px">' + esc(tr('dashboard.col_date')) + '</th><th>' + esc(tr('dashboard.col_source')) + '</th><th>' + esc(tr('dashboard.col_project')) + '</th><th>' + esc(tr('dashboard.col_type')) + '</th><th>' + esc(tr('dashboard.col_customer')) + '</th><th>' + esc(tr('dashboard.col_amount')) + '</th><th>' + esc(tr('dashboard.col_status')) + '</th></tr></thead><tbody>';
      events.forEach(function(e) {
        var amtColor = e.amount_cents >= 0 ? 'var(--green)' : 'var(--red)';
        var statusColor = e.status === 'succeeded' ? 'var(--green)' : (e.status === 'failed' ? 'var(--red)' : 'var(--muted)');
        html += '<tr style="border-bottom:1px solid var(--border)">';
        html += '<td style="padding:6px;color:var(--muted)">' + fmtDate(e.occurred_at) + '</td>';
        html += '<td>' + esc(e.source_type) + '</td>';
        html += '<td>' + esc(e.project_key) + '</td>';
        html += '<td style="color:var(--muted)">' + esc(e.event_type) + '</td>';
        html += '<td style="color:var(--muted)">' + esc(e.customer_email || e.customer_ref || '—') + '</td>';
        html += '<td style="color:' + amtColor + ';text-align:right">' + fmtCents(e.amount_cents) + '</td>';
        html += '<td style="color:' + statusColor + '">' + esc(e.status) + '</td>';
        html += '</tr>';
      });
      html += '</tbody></table>';
    }

    main.innerHTML = html;

    // Wire actions
    document.getElementById('rev-seed').addEventListener('click', async function() {
      var r = await fetch('/api/revenue/seed-mock', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'});
      var d = await r.json();
      console.log('seeded', d);
      renderRevenueView();
    });
    document.getElementById('rev-poll').addEventListener('click', async function() {
      // Poll all sources
      for (var i = 0; i < sources.length; i++) {
        await fetch('/api/revenue/sources/' + sources[i].id + '/poll', {method:'POST'});
      }
      renderRevenueView();
    });
    main.querySelectorAll('[data-rev-test]').forEach(function(b) {
      b.addEventListener('click', async function() {
        var r = await fetch('/api/revenue/sources/' + b.dataset.revTest + '/test', {method:'POST'});
        var d = await r.json();
        notify(d.ok ? '✓ ' + d.message : '✗ ' + d.message);
      });
    });
    main.querySelectorAll('[data-rev-poll]').forEach(function(b) {
      b.addEventListener('click', async function() {
        var r = await fetch('/api/revenue/sources/' + b.dataset.revPoll + '/poll', {method:'POST'});
        var d = await r.json();
        console.log('poll result', d);
        renderRevenueView();
      });
    });
    main.querySelectorAll('[data-rev-del]').forEach(function(b) {
      b.addEventListener('click', function() {
        dialog.confirm({ title: tr('dashboard.delete_source_title'), message: tr('dashboard.deletes_events_continue'), onConfirm: async function() {
          await fetch('/api/revenue/sources/' + b.dataset.revDel, {method:'DELETE'});
          renderRevenueView();
        }});
      });
    });
  } catch (e) { main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.error_prefix')) + esc(e.message) + '</div>'; }
}

// ============================================================
// GA4 view (📈) — Google Analytics traffic metrics
// ============================================================
async function renderGaView() {
  var main = document.getElementById('main-content');
  main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.loading_ga')) + '</div>';
  try {
    var rSummary = await fetch('/api/ga/summary').then(function(r){return r.json();});
    var rDaily = await fetch('/api/ga/daily').then(function(r){return r.json();});
    var rSites = await fetch('/api/ga/sites').then(function(r){return r.json();});
    var rMetrics = await fetch('/api/ga/metrics?limit=14').then(function(r){return r.json();});
    var s = rSummary, daily = rDaily.rows || [], sites = rSites.rows || [], recent = rMetrics.rows || [];
    var t = s.totals || {};

    function fmtInt(n) { return (n || 0).toLocaleString('en-US'); }
    function fmtPct(p) { return ((p || 0) * 100).toFixed(0) + '%'; }
    function fmtDur(s) { if (!s) return '—'; var m = Math.floor(s/60), sec = Math.floor(s%60); return m + 'm ' + sec + 's'; }

    var html = '';
    html += '<div class="view-header"><h1>' + esc(tr('views.ga')) + '</h1>';
    html += '<div class="muted">' + esc(tr('views.ga_subtitle', { sites: sites.length })) + '</div>';
    html += '<div style="flex:1"></div>';
    html += '<select id="ga-days" style="background:var(--bg-soft);color:var(--ink);border:1px solid var(--border);padding:6px 10px;border-radius:4px;font-size:12px;margin-right:6px"><option value="7">' + esc(tr('dashboard.last_7d')) + '</option><option value="14" selected>' + esc(tr('dashboard.last_14d')) + '</option><option value="30">' + esc(tr('dashboard.last_30d')) + '</option></select>';
    html += '<button id="ga-seed" style="background:var(--bg-soft);color:var(--ink);border:1px solid var(--border);padding:6px 12px;border-radius:4px;cursor:pointer;font-size:12px;margin-right:6px">' + esc(tr('common.seed_mock')) + '</button>';
    html += '<button id="ga-poll" style="background:var(--blue);color:#fff;border:none;padding:6px 12px;border-radius:4px;cursor:pointer;font-size:12px">' + esc(tr('common.poll_all')) + '</button></div>';

    // Summary cards
    html += '<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;margin:14px 0">';
    html += '<div class="card" style="padding:14px"><div style="font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:0.5px">' + esc(tr('ga.users')) + '</div>';
    html += '<div style="font-size:24px;font-weight:600;color:var(--blue);margin-top:4px">' + fmtInt(t.users) + '</div>';
    html += '<div style="font-size:11px;color:var(--muted);margin-top:2px">' + esc(tr('ga.new_users', { count: fmtInt(t.new_users) })) + '</div></div>';
    html += '<div class="card" style="padding:14px"><div style="font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:0.5px">' + esc(tr('ga.sessions')) + '</div>';
    html += '<div style="font-size:24px;font-weight:600;margin-top:4px">' + fmtInt(t.sessions) + '</div></div>';
    html += '<div class="card" style="padding:14px"><div style="font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:0.5px">' + esc(tr('ga.page_views')) + '</div>';
    html += '<div style="font-size:24px;font-weight:600;margin-top:4px">' + fmtInt(t.page_views) + '</div></div>';
    html += '<div class="card" style="padding:14px"><div style="font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:0.5px">' + esc(tr('ga.engagement')) + '</div>';
    html += '<div style="font-size:24px;font-weight:600;color:var(--green);margin-top:4px">' + fmtPct(t.avg_engagement_rate) + '</div>';
    html += '<div style="font-size:11px;color:var(--muted);margin-top:2px">' + esc(tr('ga.avg_session', { duration: fmtDur(t.avg_session_duration) })) + '</div></div>';
    html += '<div class="card" style="padding:14px"><div style="font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:0.5px">' + esc(tr('ga.bounce')) + '</div>';
    html += '<div style="font-size:24px;font-weight:600;color:var(--amber);margin-top:4px">' + fmtPct(t.avg_bounce_rate) + '</div></div>';
    html += '<div class="card" style="padding:14px"><div style="font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:0.5px">' + esc(tr('ga.events')) + '</div>';
    html += '<div style="font-size:24px;font-weight:600;margin-top:4px">' + fmtInt(t.events) + '</div></div>';
    html += '</div>';

    // Daily users + page views chart (SVG)
    if (daily.length > 0) {
      var maxUsers = Math.max.apply(null, daily.map(function(d){return d.users || 0;}).concat([1]));
      var maxPV = Math.max.apply(null, daily.map(function(d){return d.page_views || 0;}).concat([1]));
      var last14 = daily.slice(-14);
      var w = 100 / last14.length;
      var svg = '<svg viewBox="0 0 100 30" preserveAspectRatio="none" style="width:100%;height:100px;background:var(--bg-soft);border-radius:6px;padding:6px;box-sizing:border-box">';
      last14.forEach(function(d, i, arr) {
        var x = (i / arr.length) * 100;
        var hUsers = (d.users / maxUsers) * 24;
        var hPV = (d.page_views / maxPV) * 24;
        svg += '<rect x="' + x.toFixed(2) + '" y="' + (28 - hUsers).toFixed(2) + '" width="' + (100/arr.length * 0.45).toFixed(2) + '" height="' + hUsers.toFixed(2) + '" fill="var(--blue)" opacity="0.8"/>';
        svg += '<rect x="' + (x + 100/arr.length * 0.5).toFixed(2) + '" y="' + (28 - hPV).toFixed(2) + '" width="' + (100/arr.length * 0.45).toFixed(2) + '" height="' + hPV.toFixed(2) + '" fill="var(--green)" opacity="0.6"/>';
      });
      svg += '</svg>';
      html += '<div class="card" style="padding:14px;margin-bottom:14px"><div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px"><div style="font-size:13px;font-weight:500">' + esc(tr('ga.daily_chart')) + '</div>';
      html += '<div style="font-size:11px;color:var(--muted)"><span style="color:var(--blue)">■</span> ' + esc(tr('dashboard.chart_users')) + ' <span style="color:var(--green);margin-left:8px">■</span> ' + esc(tr('dashboard.chart_page_views')) + '</div></div>' + svg + '</div>';
    }

    // By site
    html += '<div class="card" style="padding:14px;margin-bottom:14px"><div style="font-size:13px;font-weight:500;margin-bottom:10px">' + esc(tr('ga.by_site')) + '</div>';
    if (!s.by_site || s.by_site.length === 0) html += '<div class="muted" style="font-size:12px">' + esc(tr('dashboard.no_traffic_yet')) + '</div>';
    var maxSite = Math.max.apply(null, (s.by_site || []).map(function(r){return r.users;}).concat([1]));
    (s.by_site || []).forEach(function(r) {
      var pct = (r.users / maxSite) * 100;
      html += '<div style="margin-bottom:6px"><div style="display:flex;justify-content:space-between;font-size:12px;margin-bottom:2px"><span>' + esc(r.display_name) + ' <span style="color:var(--muted)">(' + esc(r.project_key) + ')</span></span><span style="color:var(--muted)">' + esc(tr('ga.users_per_session', { users: fmtInt(r.users), sessions: fmtInt(r.sessions) })) + '</span></div>';
      html += '<div style="background:var(--bg);border-radius:3px;height:8px;overflow:hidden"><div style="background:linear-gradient(90deg,var(--blue),var(--green));height:100%;width:' + pct.toFixed(1) + '%"></div></div></div>';
    });
    html += '</div>';

    // Traffic sources (aggregate from recent metrics)
    var srcTotals = {organic: 0, direct: 0, referral: 0, social: 0, email: 0, paid: 0};
    recent.forEach(function(m) {
      srcTotals.organic += m.source_organic || 0;
      srcTotals.direct += m.source_direct || 0;
      srcTotals.referral += m.source_referral || 0;
      srcTotals.social += m.source_social || 0;
      srcTotals.email += m.source_email || 0;
      srcTotals.paid += m.source_paid || 0;
    });
    var srcTotal = Object.values(srcTotals).reduce(function(a, b){return a + b;}, 0);
    if (srcTotal > 0) {
      html += '<div class="card" style="padding:14px;margin-bottom:14px"><div style="font-size:13px;font-weight:500;margin-bottom:10px">' + esc(tr('ga.traffic_sources')) + '</div>';
      var srcList = [
        {k: 'organic', label: tr('ga.organic'), color: 'var(--green)'},
        {k: 'direct', label: tr('ga.direct'), color: 'var(--blue)'},
        {k: 'referral', label: tr('ga.referral'), color: 'var(--amber)'},
        {k: 'social', label: tr('ga.social'), color: '#a855f7'},
        {k: 'email', label: tr('ga.email'), color: '#ec4899'},
        {k: 'paid', label: tr('ga.paid'), color: 'var(--red)'},
      ];
      srcList.forEach(function(s) {
        var n = srcTotals[s.k];
        var pct = (n / srcTotal) * 100;
        html += '<div style="margin-bottom:4px"><div style="display:flex;justify-content:space-between;font-size:12px;margin-bottom:2px"><span>' + s.label + '</span><span style="color:var(--muted)">' + fmtInt(n) + ' (' + pct.toFixed(1) + '%)</span></div>';
        html += '<div style="background:var(--bg);border-radius:3px;height:6px;overflow:hidden"><div style="background:' + s.color + ';height:100%;width:' + pct.toFixed(1) + '%"></div></div></div>';
      });
      html += '</div>';
    }

    // Sites list
    html += '<h3 style="margin:18px 0 8px 0;font-size:13px;color:var(--muted)">' + esc(tr('dashboard.connected_sites')) + '</h3>';
    if (sites.length === 0) {
      html += '<div class="empty-state">' + esc(tr('dashboard.no_sites')) + '</div>';
    } else {
      sites.forEach(function(site) {
        var statusColor = site.last_poll_status === 'ok' ? 'var(--green)' : (site.last_poll_status === 'error' ? 'var(--red)' : 'var(--muted)');
        var enabledBadge = site.enabled ? '<span style="background:var(--green);color:#fff;padding:1px 6px;border-radius:3px;font-size:10px">' + esc(tr('dashboard.on')) + '</span>' : '<span style="background:var(--bg-soft);color:var(--muted);padding:1px 6px;border-radius:3px;font-size:10px">' + esc(tr('dashboard.off')) + '</span>';
        html += '<div class="card" style="padding:10px;margin-bottom:6px;display:flex;justify-content:space-between;align-items:center">';
        html += '<div style="flex:1"><div style="font-size:13px"><strong>' + esc(site.display_name) + '</strong> ' + enabledBadge + ' <span style="color:var(--muted);font-size:11px;margin-left:6px">' + esc(site.property_id) + ' · ' + esc(site.project_key) + '</span></div>';
        html += '<div style="font-size:11px;color:var(--muted);margin-top:2px">' + (site.url ? '<a href="' + esc(site.url) + '" target="_blank" style="color:var(--blue)">' + esc(site.url) + '</a> · ' : '') + esc(tr('dashboard.last_poll')) + (site.last_poll_at ? new Date(site.last_poll_at*1000).toLocaleString() : tr('common.never')) + ' <span style="color:' + statusColor + '">· ' + (site.last_poll_status || '—') + '</span></div>';
        if (site.last_poll_error) html += '<div style="font-size:11px;color:var(--red);margin-top:2px">' + esc(site.last_poll_error) + '</div>';
        html += '</div>';
        html += '<div style="display:flex;gap:4px"><button data-ga-test="' + site.id + '" style="background:var(--bg-soft);color:var(--ink);border:1px solid var(--border);padding:4px 10px;border-radius:3px;cursor:pointer;font-size:11px">' + esc(tr('dashboard.test')) + '</button>';
        html += '<button data-ga-poll="' + site.id + '" style="background:var(--blue);color:#fff;border:none;padding:4px 10px;border-radius:3px;cursor:pointer;font-size:11px">' + esc(tr('dashboard.poll')) + '</button>';
        html += '<button data-ga-del="' + site.id + '" style="background:transparent;color:var(--red);border:1px solid var(--red);padding:4px 8px;border-radius:3px;cursor:pointer;font-size:11px">×</button></div></div>';
      });
    }

    main.innerHTML = html;

    document.getElementById('ga-seed').addEventListener('click', async function() {
      await fetch('/api/ga/seed-mock', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'});
      renderGaView();
    });
    document.getElementById('ga-poll').addEventListener('click', async function() {
      for (var i = 0; i < sites.length; i++) {
        await fetch('/api/ga/sites/' + sites[i].id + '/poll', {method:'POST'});
      }
      renderGaView();
    });
    main.querySelectorAll('[data-ga-test]').forEach(function(b) {
      b.addEventListener('click', async function() {
        var r = await fetch('/api/ga/sites/' + b.dataset.gaTest + '/test', {method:'POST'});
        var d = await r.json();
        notify(d.ok ? '✓ ' + d.message : '✗ ' + d.message);
      });
    });
    main.querySelectorAll('[data-ga-poll]').forEach(function(b) {
      b.addEventListener('click', async function() {
        await fetch('/api/ga/sites/' + b.dataset.gaPoll + '/poll', {method:'POST'});
        renderGaView();
      });
    });
    main.querySelectorAll('[data-ga-del]').forEach(function(b) {
      b.addEventListener('click', function() {
        dialog.confirm({ title: tr('dashboard.delete_site_title'), message: tr('dashboard.deletes_metrics_continue'), onConfirm: async function() {
          await fetch('/api/ga/sites/' + b.dataset.gaDel, {method:'DELETE'});
          renderGaView();
        }});
      });
    });
  } catch (e) { main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.error_prefix')) + esc(e.message) + '</div>'; }
}

// ============================================================
// GSC view (🔍) — Google Search Console search performance
// ============================================================
async function renderGscView(days) {
  days = days || 28;
  var main = document.getElementById('main-content');
  main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.loading_gsc')) + '</div>';
  try {
    var since = new Date(Date.now() - days * 86400000).toISOString().slice(0, 10);
    var rSummary = await fetch('/api/gsc/summary?since=' + since).then(function(r){return r.json();});
    var rDaily = await fetch('/api/gsc/daily?since=' + since).then(function(r){return r.json();});
    var rSites = await fetch('/api/gsc/sites').then(function(r){return r.json();});
    var s = rSummary, sites = rSites.rows || [];
    var t = s.totals || {};

    // Collapse per-site daily rows into per-day totals for the chart
    var byDay = {};
    (rDaily.rows || []).forEach(function(r) {
      var d = byDay[r.date] || (byDay[r.date] = { date: r.date, clicks: 0, impressions: 0 });
      d.clicks += r.clicks || 0; d.impressions += r.impressions || 0;
    });
    var daily = Object.keys(byDay).sort().map(function(k){return byDay[k];});

    function fmtInt(n) { return (n || 0).toLocaleString('en-US'); }

    var html = '';
    html += '<div class="view-header"><h1>' + esc(tr('dashboard.gsc_title')) + '</h1>';
    html += '<div class="muted">' + esc(tr('dashboard.gsc_stats', { sites: sites.length, days: days })) + '</div>';
    html += '<div style="flex:1"></div>';
    html += '<select id="gsc-days" style="background:var(--bg-soft);color:var(--ink);border:1px solid var(--border);padding:6px 10px;border-radius:4px;font-size:12px">';
    [7, 28, 90].forEach(function(d) {
      html += '<option value="' + d + '"' + (d === days ? ' selected' : '') + '>' + esc(tr('dashboard.last_nd', { d: d })) + '</option>';
    });
    html += '</select></div>';

    // Summary cards
    html += '<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;margin:14px 0">';
    html += '<div class="card" style="padding:14px"><div style="font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:0.5px">' + esc(tr('dashboard.col_clicks')) + '</div>';
    html += '<div style="font-size:24px;font-weight:600;color:var(--blue);margin-top:4px">' + fmtInt(t.clicks) + '</div></div>';
    html += '<div class="card" style="padding:14px"><div style="font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:0.5px">' + esc(tr('dashboard.col_impressions')) + '</div>';
    html += '<div style="font-size:24px;font-weight:600;margin-top:4px">' + fmtInt(t.impressions) + '</div></div>';
    html += '<div class="card" style="padding:14px"><div style="font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:0.5px">' + esc(tr('dashboard.col_ctr')) + '</div>';
    html += '<div style="font-size:24px;font-weight:600;color:var(--green);margin-top:4px">' + ((t.ctr || 0) * 100).toFixed(1) + '%</div></div>';
    html += '<div class="card" style="padding:14px"><div style="font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:0.5px">' + esc(tr('dashboard.col_avg_position')) + '</div>';
    html += '<div style="font-size:24px;font-weight:600;color:var(--amber);margin-top:4px">' + (t.position ? t.position.toFixed(1) : '—') + '</div></div>';
    html += '</div>';

    // Daily impressions + clicks chart (SVG, impressions behind, clicks in front)
    if (daily.length > 0) {
      var maxImpr = Math.max.apply(null, daily.map(function(d){return d.impressions;}).concat([1]));
      var maxClicks = Math.max.apply(null, daily.map(function(d){return d.clicks;}).concat([1]));
      var svg = '<svg viewBox="0 0 100 30" preserveAspectRatio="none" style="width:100%;height:100px;background:var(--bg-soft);border-radius:6px;padding:6px;box-sizing:border-box">';
      daily.forEach(function(d, i, arr) {
        var x = (i / arr.length) * 100;
        var hImpr = (d.impressions / maxImpr) * 24;
        var hClicks = (d.clicks / maxClicks) * 24;
        svg += '<rect x="' + x.toFixed(2) + '" y="' + (28 - hImpr).toFixed(2) + '" width="' + (100/arr.length * 0.45).toFixed(2) + '" height="' + hImpr.toFixed(2) + '" fill="var(--muted)" opacity="0.45"/>';
        svg += '<rect x="' + (x + 100/arr.length * 0.5).toFixed(2) + '" y="' + (28 - hClicks).toFixed(2) + '" width="' + (100/arr.length * 0.45).toFixed(2) + '" height="' + hClicks.toFixed(2) + '" fill="var(--blue)" opacity="0.9"/>';
      });
      svg += '</svg>';
      html += '<div class="card" style="padding:14px;margin-bottom:14px"><div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px"><div style="font-size:13px;font-weight:500">' + esc(tr('dashboard.gsc_daily_chart')) + '</div>';
      html += '<div style="font-size:11px;color:var(--muted)"><span style="color:var(--muted)">■</span> ' + esc(tr('dashboard.chart_impressions')) + ' <span style="color:var(--blue);margin-left:8px">■</span> ' + esc(tr('dashboard.chart_clicks')) + '</div></div>' + svg + '</div>';
    }

    // By site
    html += '<div class="card" style="padding:14px;margin-bottom:14px"><div style="font-size:13px;font-weight:500;margin-bottom:10px">' + esc(tr('dashboard.gsc_by_site')) + '</div>';
    if (!s.by_site || s.by_site.length === 0) html += '<div class="muted" style="font-size:12px">' + esc(tr('dashboard.no_search_data')) + '</div>';
    var maxSite = Math.max.apply(null, (s.by_site || []).map(function(r){return r.impressions;}).concat([1]));
    (s.by_site || []).forEach(function(r) {
      var pct = (r.impressions / maxSite) * 100;
      html += '<div style="margin-bottom:6px"><div style="display:flex;justify-content:space-between;font-size:12px;margin-bottom:2px">';
      html += '<span>' + esc(r.display_name) + ' <span style="color:var(--muted)">(' + esc(r.project_key) + ')</span></span>';
      html += '<span style="color:var(--muted)">' + esc(tr('dashboard.gsc_site_stats', { clicks: fmtInt(r.clicks), impr: fmtInt(r.impressions), ctr: ((r.ctr || 0) * 100).toFixed(1), pos: (r.position ? r.position.toFixed(1) : '—') })) + '</span></div>';
      html += '<div style="background:var(--bg);border-radius:3px;height:8px;overflow:hidden"><div style="background:linear-gradient(90deg,var(--blue),var(--green));height:100%;width:' + pct.toFixed(1) + '%"></div></div></div>';
    });
    html += '</div>';

    // Site poll status
    html += '<div class="card" style="padding:14px"><div style="font-size:13px;font-weight:500;margin-bottom:10px">' + esc(tr('dashboard.sites_title')) + '</div>';
    html += '<table style="width:100%;border-collapse:collapse;font-size:12px">';
    html += '<tr style="color:var(--muted);text-align:left"><th style="padding:4px 8px">' + esc(tr('dashboard.col_property')) + '</th><th style="padding:4px 8px">' + esc(tr('dashboard.col_project')) + '</th><th style="padding:4px 8px">' + esc(tr('dashboard.col_last_poll')) + '</th><th style="padding:4px 8px">' + esc(tr('dashboard.col_status')) + '</th></tr>';
    sites.forEach(function(r) {
      var st = r.last_poll_status === 'ok' ? '<span style="color:var(--green)">' + esc(tr('dashboard.ok_lower')) + '</span>'
             : r.last_poll_status === 'error' ? '<span style="color:var(--red)" title="' + esc(r.last_poll_error || '') + '">' + esc(tr('dashboard.error_label')) + '</span>' : '—';
      html += '<tr style="border-top:1px solid var(--border)"><td style="padding:4px 8px">' + esc(r.site_url) + '</td><td style="padding:4px 8px;color:var(--muted)">' + esc(r.project_key) + '</td>';
      html += '<td style="padding:4px 8px;color:var(--muted)">' + (r.last_poll_at ? new Date(r.last_poll_at * 1000).toLocaleString() : '—') + '</td><td style="padding:4px 8px">' + st + '</td></tr>';
    });
    html += '</table><div class="muted" style="font-size:11px;margin-top:8px">' + esc(tr('dashboard.gsc_refresh_pre')) + '<code>ops gsc poll</code>' + esc(tr('dashboard.gsc_refresh_post')) + '</div></div>';

    main.innerHTML = html;
    var sel = document.getElementById('gsc-days');
    if (sel) sel.addEventListener('change', function() { renderGscView(parseInt(sel.value, 10)); });
  } catch (e) { main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.error_prefix')) + esc(e.message) + '</div>'; }
}

// ============================================================
// Sentry view (🐛) — error tracking
// ============================================================
async function renderSentryView() {
  var main = document.getElementById('main-content');
  main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.loading_sentry')) + '</div>';
  try {
    var rSummary = await fetch('/api/sentry/summary').then(function(r){return r.json();});
    var rProjects = await fetch('/api/sentry/projects').then(function(r){return r.json();});
    var rIssues = await fetch('/api/sentry/issues?limit=30').then(function(r){return r.json();});
    var s = rSummary, projects = rProjects.rows || [], issues = rIssues.rows || [];

    function fmtDate(ts) { return new Date(ts*1000).toLocaleString(); }
    function levelColor(l) { return l === 'fatal' ? 'var(--red)' : (l === 'error' ? 'var(--red)' : (l === 'warning' ? 'var(--amber)' : 'var(--blue)')); }
    var SENTRY_STATUS_KEYS = { unresolved: 'dashboard.status_unresolved', resolved: 'dashboard.status_resolved', ignored: 'dashboard.status_ignored' };
    function statusLabel(st) { return esc(tr(SENTRY_STATUS_KEYS[st] || st)); }
    function statusBadge(st) { return st === 'unresolved' ? '<span style="background:var(--red);color:#fff;padding:1px 6px;border-radius:3px;font-size:10px">' + statusLabel(st) + '</span>' : (st === 'resolved' ? '<span style="background:var(--green);color:#fff;padding:1px 6px;border-radius:3px;font-size:10px">' + statusLabel(st) + '</span>' : '<span style="background:var(--bg-soft);color:var(--muted);padding:1px 6px;border-radius:3px;font-size:10px">' + statusLabel(st) + '</span>'); }

    var html = '';
    html += '<div class="view-header"><h1>' + esc(tr('dashboard.sentry_title')) + '</h1>';
    html += '<div class="muted">' + esc(tr('views.sentry_subtitle', { projects: projects.length, issues: s.total })) + '</div>';
    html += '<div style="flex:1"></div>';
    html += '<button id="sentry-seed" style="background:var(--bg-soft);color:var(--ink);border:1px solid var(--border);padding:6px 12px;border-radius:4px;cursor:pointer;font-size:12px;margin-right:6px">' + esc(tr('common.seed_mock')) + '</button>';
    html += '<button id="sentry-poll" style="background:var(--blue);color:#fff;border:none;padding:6px 12px;border-radius:4px;cursor:pointer;font-size:12px">' + esc(tr('common.poll_all')) + '</button></div>';

    // Summary cards
    html += '<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;margin:14px 0">';
    html += '<div class="card" style="padding:14px"><div style="font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:0.5px">' + esc(tr('sentry.total_issues')) + '</div>';
    html += '<div style="font-size:24px;font-weight:600;margin-top:4px">' + s.total + '</div></div>';
    (s.by_level || []).forEach(function(r) {
      html += '<div class="card" style="padding:14px"><div style="font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:0.5px">' + esc(r.level) + '</div>';
      html += '<div style="font-size:24px;font-weight:600;margin-top:4px;color:' + levelColor(r.level) + '">' + r.cnt + '</div></div>';
    });
    html += '</div>';

    // By project + by status side by side
    html += '<div style="display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-bottom:14px">';
    html += '<div class="card" style="padding:14px"><div style="font-size:13px;font-weight:500;margin-bottom:10px">' + esc(tr('sentry.by_project')) + '</div>';
    if ((s.by_project || []).length === 0) html += '<div class="muted" style="font-size:12px">' + esc(tr('dashboard.no_projects')) + '</div>';
    var maxP = Math.max.apply(null, (s.by_project || []).map(function(r){return r.cnt;}).concat([1]));
    (s.by_project || []).forEach(function(r) {
      var pct = (r.cnt / maxP) * 100;
      html += '<div style="margin-bottom:6px"><div style="display:flex;justify-content:space-between;font-size:12px;margin-bottom:2px"><span>' + esc(r.project_key) + '</span><span style="color:var(--muted)">' + esc(tr('sentry.issues_count', { count: r.cnt, events: r.events || 0 })) + '</span></div>';
      html += '<div style="background:var(--bg);border-radius:3px;height:6px;overflow:hidden"><div style="background:var(--red);height:100%;width:' + pct.toFixed(1) + '%"></div></div></div>';
    });
    html += '</div>';
    html += '<div class="card" style="padding:14px"><div style="font-size:13px;font-weight:500;margin-bottom:10px">' + esc(tr('sentry.by_status')) + '</div>';
    if ((s.by_status || []).length === 0) html += '<div class="muted" style="font-size:12px">' + esc(tr('dashboard.no_issues')) + '</div>';
    (s.by_status || []).forEach(function(r) {
      var color = r.status === 'unresolved' ? 'var(--red)' : (r.status === 'resolved' ? 'var(--green)' : 'var(--muted)');
      html += '<div style="display:flex;justify-content:space-between;font-size:12px;padding:3px 0"><span>' + statusLabel(r.status) + '</span><span style="color:' + color + '">' + r.cnt + '</span></div>';
    });
    html += '</div></div>';

    // Issues list
    html += '<h3 style="margin:18px 0 8px 0;font-size:13px;color:var(--muted)">' + esc(tr('sentry.recent_issues')) + '</h3>';
    if (issues.length === 0) {
      html += '<div class="empty-state">' + esc(tr('dashboard.no_issues_yet_sentry')) + '</div>';
    } else {
      html += '<table style="width:100%;border-collapse:collapse;font-size:12px"><thead><tr style="border-bottom:1px solid var(--border);text-align:left;color:var(--muted)">';
      html += '<th style="padding:6px">' + esc(tr('dashboard.col_last_seen')) + '</th><th>' + esc(tr('dashboard.col_level')) + '</th><th>' + esc(tr('dashboard.col_project')) + '</th><th>' + esc(tr('dashboard.col_issue')) + '</th><th>' + esc(tr('dashboard.col_events')) + '</th><th>' + esc(tr('dashboard.col_users')) + '</th><th>' + esc(tr('dashboard.col_status')) + '</th></tr></thead><tbody>';
      issues.forEach(function(it) {
        var lc = levelColor(it.level);
        html += '<tr style="border-bottom:1px solid var(--border)">';
        html += '<td style="padding:6px;color:var(--muted)">' + fmtDate(it.last_seen) + '</td>';
        html += '<td style="color:' + lc + ';font-weight:600;text-transform:uppercase;font-size:11px">' + esc(it.level) + '</td>';
        html += '<td>' + esc(it.project_key) + '</td>';
        html += '<td><div style="font-weight:500">' + esc(it.title) + '</div>';
        if (it.culprit) html += '<div style="font-size:11px;color:var(--muted);font-family:monospace">' + esc(it.culprit) + '</div>';
        html += '</td>';
        html += '<td style="text-align:right;font-weight:600">' + it.event_count + '</td>';
        html += '<td style="text-align:right;color:var(--muted)">' + it.user_count + '</td>';
        html += '<td>' + statusBadge(it.status) + '</td>';
        html += '</tr>';
      });
      html += '</tbody></table>';
    }

    // Projects list
    html += '<h3 style="margin:18px 0 8px 0;font-size:13px;color:var(--muted)">' + esc(tr('sentry.connected_projects')) + '</h3>';
    if (projects.length === 0) {
      html += '<div class="empty-state">' + esc(tr('dashboard.no_projects_yet')) + '</div>';
    } else {
      projects.forEach(function(p) {
        var statusColor = p.last_poll_status === 'ok' ? 'var(--green)' : (p.last_poll_status === 'error' ? 'var(--red)' : 'var(--muted)');
        var enabledBadge = p.enabled ? '<span style="background:var(--green);color:#fff;padding:1px 6px;border-radius:3px;font-size:10px">' + esc(tr('dashboard.on')) + '</span>' : '<span style="background:var(--bg-soft);color:var(--muted);padding:1px 6px;border-radius:3px;font-size:10px">' + esc(tr('dashboard.off')) + '</span>';
        html += '<div class="card" style="padding:10px;margin-bottom:6px;display:flex;justify-content:space-between;align-items:center">';
        html += '<div style="flex:1"><div style="font-size:13px"><strong>' + esc(p.name) + '</strong> ' + enabledBadge + ' <span style="color:var(--muted);font-size:11px;margin-left:6px">' + esc(p.source_type) + ' · ' + esc(p.project_key) + (p.sentry_project ? ' · ' + esc(p.sentry_project) : '') + '</span></div>';
        html += '<div style="font-size:11px;color:var(--muted);margin-top:2px">' + esc(tr('dashboard.last_poll')) + (p.last_poll_at ? fmtDate(p.last_poll_at) : esc(tr('common.never'))) + ' <span style="color:' + statusColor + '">· ' + (p.last_poll_status || '—') + '</span></div>';
        if (p.last_poll_error) html += '<div style="font-size:11px;color:var(--red);margin-top:2px">' + esc(p.last_poll_error) + '</div>';
        html += '</div>';
        html += '<div style="display:flex;gap:4px"><button data-sentry-test="' + p.id + '" style="background:var(--bg-soft);color:var(--ink);border:1px solid var(--border);padding:4px 10px;border-radius:3px;cursor:pointer;font-size:11px">' + esc(tr('dashboard.test')) + '</button>';
        html += '<button data-sentry-poll="' + p.id + '" style="background:var(--blue);color:#fff;border:none;padding:4px 10px;border-radius:3px;cursor:pointer;font-size:11px">' + esc(tr('dashboard.poll')) + '</button>';
        html += '<button data-sentry-del="' + p.id + '" style="background:transparent;color:var(--red);border:1px solid var(--red);padding:4px 8px;border-radius:3px;cursor:pointer;font-size:11px">×</button></div></div>';
      });
    }

    main.innerHTML = html;

    document.getElementById('sentry-seed').addEventListener('click', async function() {
      await fetch('/api/sentry/seed-mock', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'});
      renderSentryView();
    });
    document.getElementById('sentry-poll').addEventListener('click', async function() {
      for (var i = 0; i < projects.length; i++) {
        await fetch('/api/sentry/projects/' + projects[i].id + '/poll', {method:'POST'});
      }
      renderSentryView();
    });
    main.querySelectorAll('[data-sentry-test]').forEach(function(b) {
      b.addEventListener('click', async function() {
        var r = await fetch('/api/sentry/projects/' + b.dataset.sentryTest + '/test', {method:'POST'});
        var d = await r.json();
        notify(d.ok ? '✓ ' + d.message : '✗ ' + d.message);
      });
    });
    main.querySelectorAll('[data-sentry-poll]').forEach(function(b) {
      b.addEventListener('click', async function() {
        await fetch('/api/sentry/projects/' + b.dataset.sentryPoll + '/poll', {method:'POST'});
        renderSentryView();
      });
    });
    main.querySelectorAll('[data-sentry-del]').forEach(function(b) {
      b.addEventListener('click', function() {
        dialog.confirm({ title: tr('dashboard.delete_sentry_title'), message: tr('dashboard.deletes_issues_continue'), onConfirm: async function() {
          await fetch('/api/sentry/projects/' + b.dataset.sentryDel, {method:'DELETE'});
          renderSentryView();
        }});
      });
    });
  } catch (e) { main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.error_prefix')) + esc(e.message) + '</div>'; }
}

// ============================================================
// GitHub view (🐙)
// ============================================================
async function renderGithubView() {
  var main = document.getElementById('main-content');
  main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.loading_github')) + '</div>';
  try {
    var resp = await fetch('/api/github');
    var data = await resp.json();
    var s = data.summary || {};
    var rows = data.rows || [];
    var html = '';
    html += '<div class="view-header"><h1>' + esc(tr('dashboard.github_title')) + '</h1>';
    html += '<div class="muted">' + esc(tr('dashboard.github_subtitle')) + '</div></div>';
    html += '<button id="gh-sync" style="background:var(--blue);color:#fff;border:none;padding:6px 14px;border-radius:4px;cursor:pointer;font-size:13px">' + esc(tr('dashboard.sync_now')) + '</button>';
    // Open PRs
    html += '<h3 style="margin-top:20px">' + esc(tr('dashboard.open_prs')) + ' <span style="color:var(--muted);font-weight:400;font-size:13px">(' + (s.open_prs||[]).length + ')</span></h3>';
    if ((s.open_prs||[]).length === 0) {
      html += '<div class="empty-state">' + esc(tr('dashboard.no_open_prs')) + '</div>';
    } else {
      s.open_prs.forEach(function(p) {
        html += '<div class="card" style="padding:10px;margin-bottom:6px;display:flex;justify-content:space-between;align-items:center">';
        html += '<div><div style="font-size:13px;color:var(--ink)"><strong>' + esc(p.repo_full) + '</strong> #' + p.item_number + ' — ' + esc(p.title||'') + '</div>';
        html += '<div style="font-size:11px;color:var(--muted);margin-top:2px">' + esc(tr('dashboard.updated_prefix')) + new Date((p.updated_at_remote||0)*1000).toLocaleDateString() + '</div></div>';
        html += '<a href="' + esc(p.url) + '" target="_blank" style="color:var(--blue);font-size:12px">' + esc(tr('dashboard.open_link')) + '</a></div>';
      });
    }
    // Open issues
    html += '<h3 style="margin-top:20px">' + esc(tr('dashboard.open_issues_title')) + ' <span style="color:var(--muted);font-weight:400;font-size:13px">(' + (s.open_issues||[]).length + ')</span></h3>';
    if ((s.open_issues||[]).length === 0) {
      html += '<div class="empty-state">' + esc(tr('dashboard.no_open_issues')) + '</div>';
    } else {
      s.open_issues.forEach(function(p) {
        html += '<div class="card" style="padding:10px;margin-bottom:6px;display:flex;justify-content:space-between;align-items:center">';
        html += '<div><div style="font-size:13px;color:var(--ink)"><strong>' + esc(p.repo_full) + '</strong> #' + p.item_number + ' — ' + esc(p.title||'') + '</div>';
        html += '<div style="font-size:11px;color:var(--muted);margin-top:2px">' + esc(tr('dashboard.updated_prefix')) + new Date((p.updated_at_remote||0)*1000).toLocaleDateString() + '</div></div>';
        html += '<a href="' + esc(p.url) + '" target="_blank" style="color:var(--blue);font-size:12px">' + esc(tr('dashboard.open_link')) + '</a></div>';
      });
    }
    // Recent commits
    html += '<h3 style="margin-top:20px">' + esc(tr('dashboard.recent_commits')) + '</h3>';
    var commits = rows.filter(function(r){return r.item_type === 'commit';}).slice(0, 15);
    if (commits.length === 0) {
      html += '<div class="empty-state">' + esc(tr('dashboard.no_commits')) + '</div>';
    } else {
      commits.forEach(function(c) {
        html += '<div style="padding:6px 0;border-bottom:1px solid var(--border);font-size:12px">';
        html += '<span style="color:var(--blue);font-weight:600">' + esc(c.repo_full) + '</span> ';
        html += '<span style="color:var(--ink)">' + esc((c.title||'').slice(0, 80)) + '</span> ';
        html += '<span style="color:var(--muted)">· ' + esc(c.author || tr('dashboard.unknown')) + ' · ' + new Date((c.updated_at_remote||0)*1000).toLocaleDateString() + '</span>';
        html += '</div>';
      });
    }
    main.innerHTML = html;
    renderOutline();
    document.getElementById('gh-sync').addEventListener('click', function() {
      var btn = document.getElementById('gh-sync');
      btn.disabled = true; btn.textContent = tr('dashboard.syncing');
      fetch('/api/github/sync', {method:'POST'}).then(function(){btn.disabled=false;btn.textContent=tr('dashboard.sync_now');renderGithubView();});
    });
  } catch (e) { main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.error_prefix')) + esc(e.message) + '</div>'; }
}

// ============================================================
// Voice notes view (🎙)
// ============================================================
async function renderVoiceView() {
  var main = document.getElementById('main-content');
  main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.loading_voice')) + '</div>';
  try {
    var av = await fetch('/api/voice/available').then(function(r){return r.json();});
    var notes = await fetch('/api/voice/notes').then(function(r){return r.json();});
    var html = '';
    html += '<div class="view-header"><h1>' + esc(tr('dashboard.voice_title')) + '</h1>';
    html += '<div class="muted">' + esc(tr('dashboard.voice_subtitle', { status: tr(av.available ? 'dashboard.ready' : 'dashboard.install_whisper') })) + '</div></div>';
    if (!av.available) {
      html += '<div class="card" style="padding:14px;margin-bottom:16px;border-left:3px solid var(--orange)">';
      html += '<strong>' + esc(tr('dashboard.whisper_not_installed')) + '</strong><br><code style="font-size:12px;color:var(--muted)">pip install faster-whisper</code><br>';
      html += '<span style="font-size:12px;color:var(--muted)">' + esc(tr('dashboard.whisper_restart_note')) + '</span></div>';
    } else {
      html += '<div class="card" style="padding:14px;margin-bottom:16px"><strong>' + esc(tr('dashboard.record_a_note')) + '</strong>';
      html += '<div style="margin-top:8px;display:flex;gap:8px;align-items:center"><button id="rec-btn" style="background:var(--red);color:#fff;border:none;padding:8px 16px;border-radius:4px;cursor:pointer">' + esc(tr('dashboard.record')) + '</button>';
      html += '<span id="rec-status" style="font-size:12px;color:var(--muted)">' + esc(tr('dashboard.ready')) + '</span></div>';
      html += '<audio id="rec-audio" controls style="display:none;margin-top:8px;width:100%"></audio></div>';
    }
    html += '<h3>' + esc(tr('dashboard.notes_count_title', { n: notes.rows.length })) + '</h3>';
    if (notes.rows.length === 0) {
      html += '<div class="empty-state">' + esc(tr('dashboard.no_voice_notes')) + '</div>';
    } else {
      notes.rows.forEach(function(n) {
        html += '<div class="card" style="padding:10px;margin-bottom:8px">';
        html += '<div style="font-size:11px;color:var(--muted);margin-bottom:4px">' + new Date(n.created_at * 1000).toLocaleString() + (n.project_key ? ' · ' + esc(n.project_key) : '');
        if (n.duration_sec) html += ' · ' + n.duration_sec.toFixed(1) + 's';
        html += '</div>';
        html += '<div style="font-size:13px;color:var(--ink);white-space:pre-wrap">' + esc(n.transcript) + '</div>';
        if (n.audio_path) html += '<audio controls src="file://' + esc(n.audio_path) + '" style="width:100%;margin-top:6px"></audio>';
        html += '</div>';
      });
    }
    main.innerHTML = html;
    renderOutline();
    if (av.available) wireRecorder();
  } catch (e) { main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.error_prefix')) + esc(e.message) + '</div>'; }
}

function wireRecorder() {
  var btn = document.getElementById('rec-btn');
  var status = document.getElementById('rec-status');
  var audio = document.getElementById('rec-audio');
  var chunks = [];
  var recorder = null;
  btn.addEventListener('click', function() {
    if (recorder && recorder.state === 'recording') {
      recorder.stop();
      btn.textContent = tr('dashboard.record'); btn.style.background = 'var(--red)';
      status.textContent = tr('dashboard.transcribing');
      return;
    }
    navigator.mediaDevices.getUserMedia({audio: true}).then(function(stream) {
      chunks = [];
      recorder = new MediaRecorder(stream);
      recorder.ondataavailable = function(e) { chunks.push(e.data); };
      recorder.onstop = function() {
        var blob = new Blob(chunks, {type: 'audio/webm'});
        audio.src = URL.createObjectURL(blob);
        audio.style.display = 'block';
        var fd = new FormData();
        fd.append('audio', blob, 'note.webm');
        fetch('/api/voice/transcribe', {method:'POST', body: fd})
          .then(function(r){return r.json();})
          .then(function(d){status.textContent = tr('dashboard.saved_with_id', { id: d.id }); setTimeout(renderVoiceView, 600);})
          .catch(function(e){status.textContent = tr('dashboard.error_prefix') + e.message;});
        stream.getTracks().forEach(function(t){t.stop();});
      };
      recorder.start();
      btn.textContent = tr('dashboard.stop'); btn.style.background = 'var(--bg-soft)';
      status.textContent = tr('dashboard.recording_hint');
    }).catch(function(e){status.textContent = tr('dashboard.mic_denied');});
  });
}

// ============================================================
// Templates view (🧰)
// ============================================================
async function renderTemplatesView() {
  var main = document.getElementById('main-content');
  main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.loading_templates')) + '</div>';
  try {
    var resp = await fetch('/api/templates');
    var data = await resp.json();
    var rows = data.rows || [];
    var html = '';
    html += '<div class="view-header"><h1>' + esc(tr('dashboard.templates_title')) + '</h1>';
    html += '<div class="muted">' + esc(tr('dashboard.templates_subtitle')) + '</div></div>';
    if (rows.length === 0) {
      html += '<div class="empty-state">' + esc(tr('dashboard.templates_empty_pre')) + '<code>ops templates init</code>' + esc(tr('dashboard.templates_empty_post')) + '</div>';
    } else {
      rows.forEach(function(t) {
        html += '<div class="card" style="margin-bottom:14px;padding:14px">';
        html += '<div style="display:flex;align-items:center;gap:10px;margin-bottom:8px">';
        html += '<span style="font-size:20px">' + (t.icon || '📋') + '</span>';
        html += '<h3 style="margin:0;font-size:14px;color:var(--ink)">' + esc(t.name) + '</h3>';
        html += '<span style="font-size:11px;color:var(--muted)">' + esc(t.key) + '</span>';
        html += '<div style="flex:1"></div>';
        html += '<button data-tpl-run="' + esc(t.key) + '" style="background:var(--blue);color:#fff;border:none;padding:4px 12px;border-radius:3px;cursor:pointer;font-size:12px">' + esc(tr('dashboard.run')) + '</button>';
        html += '</div>';
        if (t.description) html += '<div style="font-size:12px;color:var(--muted);margin-bottom:8px">' + esc(t.description) + '</div>';
        html += '<ol style="margin:0;padding-left:20px;font-size:12px;color:var(--ink)">';
        (t.items || []).slice(0, 5).forEach(function(it) {
          html += '<li style="margin-bottom:2px">' + esc(it.title || it.text || '') + (it.description ? ' <span style="color:var(--muted)">— ' + esc(it.description) + '</span>' : '') + '</li>';
        });
        if ((t.items || []).length > 5) html += '<li style="color:var(--muted);list-style:none;margin-top:4px">' + esc(tr('dashboard.and_more', { n: (t.items||[]).length - 5 })) + '</li>';
        html += '</ol>';
        html += '</div>';
      });
    }
    main.innerHTML = html;
    renderOutline();
    main.querySelectorAll('[data-tpl-run]').forEach(function(b) {
      b.addEventListener('click', async function() {
        var proj = await promptAction(tr('dashboard.attach_project_prompt'), _promptLabels());
        fetch('/api/templates/by-key/' + b.dataset.tplRun + '/instantiate', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({project_key: proj || null})})
          .then(function(r){return r.json();})
          .then(function(d){notify(tr('dashboard.created_todos', { n: d.ids.length }));});
      });
    });
  } catch (e) { main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.error_prefix')) + esc(e.message) + '</div>'; }
}


// ============================================================
// Agents Dashboard (🤖)
// ============================================================
//
// Layout:
//   ┌──────────────┬─────────────────────────────────────┐
//   │ Tree         │  Detail panel                        │
//   │ (drag/drop)  │  - Edit form                         │
//   │              │  - Chat (SSE, multi-provider)        │
//   │              │  - Activity (todos, conversations)   │
//   └──────────────┴─────────────────────────────────────┘
//
// Data: same /api/orgchart tree + /api/members list
// Drag: change manager_id via PUT /api/members/{id}
// Chat: POST /api/members/{id}/chat?stream=1 (SSE)
//
var _agentSelectedId = null;
var _agentTreeScroll = null;  // where the tree diagram was scrolled to, kept across re-renders
var _agentTreeZoom = (function() {
  try { var z = parseFloat(localStorage.getItem('cl.agentTree.zoom')); return z > 0 ? z : 1; } catch (e) { return 1; }
})();
var ORG_SLOT = 150, ORG_LEVEL = 200;  // tree diagram: column width, row height
var ORG_ZOOM_MIN = 0.25, ORG_ZOOM_MAX = 2;
var _agentTreeLastFocus;      // the branch the diagram last showed (null: the whole organisation)
// Whose branch is on screen: the head of what the diagram shows. The form
// for a new agent proposes it as the boss (prompt-minimax-2026-11-15 P1-1).
var _agentTreeFocusId = null;
// The node the keyboard is on, and whether the diagram should take the focus
// back after the next render (the diagram is replaced, and with it the
// focus). P1-4.
var _agentTreeFocusNodeId = null;
var _agentTreeFocusCanvas = false;
// What was typed in "Go to an agent…": it lives outside the DOM because the
// panel is re-rendered when the data arrives (P1-4).
var _agentSearchQuery = '';
// Whether the search had the keyboard when the panel started to be rebuilt.
var _agentSearchRefocus = false;
// How many times the diagram has been drawn. The panel is rebuilt when the
// data arrives, and the element that had the focus is replaced with it, so
// anything that drives the tree (a test, a script) can wait for the drawing
// to settle (P1-4).
var _agentTreeRenderCount = 0;
var _agentChatHistory = {};   // member_id -> [{role, content}]
var _agentEditing = false;
var _agentTab = 'edit';       // 'edit' | 'chat' | 'activity'
var _agentProviders = [];

// The tab names are the keys the panel switches on; the words the person
// reads are translated. The keys stay as they are.
var AGENT_TAB_KEYS = {
  edit: 'dashboard.tab_edit',
  chat: 'dashboard.tab_chat',
  memory: 'dashboard.tab_memory',
  triggers: 'dashboard.tab_triggers',
  logs: 'dashboard.tab_logs',
  activity: 'dashboard.tab_activity',
};

function agentTabLabel(tab) {
  var key = AGENT_TAB_KEYS[tab];
  return key ? tr(key) : tab;
}

async function loadProviders() {
  if (_agentProviders.length) return _agentProviders;
  try { _agentProviders = await fetchJSON('/api/brain/providers') || []; }
  catch (e) { _agentProviders = []; }
  return _agentProviders;
}

async function renderAgentsView() {
  var main = document.getElementById('main-content');
  // The panel is replaced below, first by "loading" and then by the new
  // panel, and the person may be typing in the search: what the field holds
  // and whether it has the keyboard are kept, so the next key lands in it.
  var liveSearch = document.getElementById('agent-search');
  if (liveSearch) {
    _agentSearchQuery = liveSearch.value.trim();
    _agentSearchRefocus = document.activeElement === liveSearch;
  }
  document.getElementById('breadcrumb').innerHTML = '<span>' + esc(tr('dashboard.agents_breadcrumb')) + '</span>';
  main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.loading_agents')) + '</div>';
  await loadProviders();
  try {
    var data = await fetchJSON('/api/orgchart');
    renderAgentsMount(main, data);
  } catch (e) {
    main.innerHTML = '<div class="empty-state">' + esc(tr('dashboard.error_prefix')) + esc(e.message) + '</div>';
  }
}

// The round badge in front of a member: an AI agent, a person or the system.
function agentAvatar(type, large) {
  var kind = type === 'ai_agent' ? 'ai' : type === 'system' ? 'system' : 'human';
  var icon = kind === 'ai' ? 'agent' : kind === 'system' ? 'gear' : 'person';
  return '<span class="agent-avatar is-' + kind + (large ? ' is-lg' : '') + '" aria-hidden="true">' +
    '<svg class="cl-icon"><use href="#i-' + icon + '"/></svg></span>';
}

function renderAgentsMount(mount, data) {
  var stats = data.stats || {};
  var projects = data.projects || [];
  var orphans = (data.orphans && data.orphans.teams) || [];

  var html = '<div class="md-view agents-view">';

  // Header
  html += '<div class="agents-head">';
  html += '<h1>' + esc(tr('dashboard.agents_dashboard_title')) + '</h1>';
  html += '<span class="agents-stats">' + esc(tr('dashboard.agents_stats', { members: stats.total_members, ai: stats.ai_agents, humans: stats.humans })) + '</span>';
  html += '<div class="spacer"></div>';
  html += '<div class="org-zoom" role="group" aria-label="Zoom">'
    + '<button class="ui-btn is-quiet" data-org-zoom="out" title="' + esc(tr('dashboard.zoom_out')) + '" aria-label="' + esc(tr('dashboard.zoom_out')) + '">−</button>'
    + '<button class="ui-btn is-quiet org-zoom-level" id="org-zoom-level" data-org-zoom="reset" title="' + esc(tr('dashboard.zoom_reset')) + '">' + Math.round(_agentTreeZoom * 100) + '%</button>'
    + '<button class="ui-btn is-quiet" data-org-zoom="in" title="' + esc(tr('dashboard.zoom_in')) + '" aria-label="' + esc(tr('dashboard.zoom_in')) + '">+</button>'
    + '<button class="ui-btn is-quiet" data-org-zoom="fit" title="' + esc(tr('dashboard.zoom_fit_hint')) + '">' + esc(tr('dashboard.zoom_fit')) + '</button>'
    + '</div>';
  html += '<button id="agent-edit-toggle" class="ui-btn' + (_agentEditing ? ' is-on' : '') + '">' + esc(tr(_agentEditing ? 'dashboard.edit_mode_on' : 'dashboard.edit_mode')) + '</button>';
  html += '<button id="agent-add-btn" class="ui-btn is-primary">' + esc(tr('dashboard.new_agent')) + '</button>';
  html += '</div>';

  // The organisation as a tree diagram, top-down: each manager, and in the
  // row below, joined by straight lines, whoever reports to it. The selected
  // agent's card opens beside it.
  html += '<div class="agents-layout' + (_agentSelectedId ? ' has-detail' : '') + '">';
  html += '<div class="org-col">';

  // Every member once, with where it sits (team, project) for its subtitle.
  var byId = {};
  function collect(teams, projectName) {
    (teams || []).forEach(function(t) {
      (t.members || []).forEach(function(m) {
        if (byId[m.id]) return;
        byId[m.id] = Object.assign({}, m, { _team: t.name || '', _project: projectName || '' });
      });
    });
  }
  projects.forEach(function(p) { collect(p.teams, p.name); });
  collect(orphans, '');

  var children = {};
  Object.keys(byId).forEach(function(id) {
    var m = byId[id];
    var mgr = m.manager_id;
    if (mgr != null && byId[mgr] && mgr !== m.id) (children[mgr] = children[mgr] || []).push(m);
  });
  var LEVEL_RANK = { ceo: 0, vp: 1, director: 2, manager: 3, agent: 4, observer: 5 };
  function sortMembers(list) {
    return list.sort(function(a, b) {
      var ra = LEVEL_RANK[a.level] != null ? LEVEL_RANK[a.level] : 9;
      var rb = LEVEL_RANK[b.level] != null ? LEVEL_RANK[b.level] : 9;
      return ra - rb || String(a.name).localeCompare(String(b.name));
    });
  }
  function teamSize(id, seen) {
    seen = seen || {};
    if (seen[id]) return 0;
    seen[id] = true;
    return (children[id] || []).reduce(function(n, c) { return n + 1 + teamSize(c.id, seen); }, 0);
  }
  function isCeo(m) {
    return !!m.is_ceo && (m.level === 'ceo' || String(m.role || '').toLowerCase() === 'ceo');
  }
  // "vp_mobile" reads "VP Mobile"; left out when the name already says it
  // ("Mira (CMO)"), and then the project or team says where it sits.
  function subtitle(m) {
    var words = String(m.role || '').split(/[_\s]+/).filter(Boolean);
    var role = words.map(function(w) { return w.length <= 3 ? w.toUpperCase() : w.charAt(0).toUpperCase() + w.slice(1); }).join(' ');
    var lowName = String(m.name || '').toLowerCase();
    if (words.length && words.every(function(w) { return lowName.indexOf(w.toLowerCase()) >= 0; })) role = '';
    return role || m._project || m._team || '';
  }

  // The tops: whoever has people under them, or leads (a CEO); the biggest
  // organisation first, so the Holding CEO comes first.
  var roots = Object.keys(byId).map(function(id) { return byId[id]; })
    .filter(function(m) { return m.manager_id == null || !byId[m.manager_id]; });
  var tops = roots.filter(function(m) { return children[m.id] || isCeo(m); })
    .sort(function(a, b) { return teamSize(b.id) - teamSize(a.id) || String(a.name).localeCompare(String(b.name)); });
  var loose = roots.filter(function(m) { return tops.indexOf(m) < 0; });
  // Whoever no top reaches (a loop drawn before loops were refused) still shows.
  var reached = {};
  (function mark(list) {
    list.forEach(function(m) { if (!reached[m.id]) { reached[m.id] = true; mark(children[m.id] || []); } });
  })(tops.concat(loose));
  Object.keys(byId).forEach(function(id) { if (!reached[id]) loose.push(byId[id]); });
  loose = sortMembers(loose);

  // With an agent selected the tree starts from it: only its branch shows.
  // One with nobody under it shows under its manager, beside its peers. The
  // path above leads back up, and to the whole organisation.
  var focusId = null;
  var sel = _agentSelectedId != null ? byId[_agentSelectedId] : null;
  if (sel) {
    if (children[sel.id]) focusId = sel.id;
    else if (sel.manager_id != null && byId[sel.manager_id]) focusId = sel.manager_id;
  }
  if (focusId != null) {
    tops = [byId[focusId]];
    loose = [];
    var chain = [], seenUp = {};
    for (var up = byId[focusId]; up && !seenUp[up.id]; up = up.manager_id != null ? byId[up.manager_id] : null) {
      seenUp[up.id] = true;
      chain.unshift(up);
    }
    if (sel.id !== focusId) chain.push(sel);
    html += '<nav class="org-path" aria-label="' + esc(tr('dashboard.tree_path')) + '">'
      + '<button class="org-path-item" data-org-focus="">' + esc(tr('dashboard.tree_whole')) + '</button>';
    chain.forEach(function(m) {
      html += '<span class="org-path-sep" aria-hidden="true">›</span>';
      html += m.id === sel.id
        ? '<span class="org-path-item is-current" aria-current="page">' + esc(m.name) + '</span>'
        : '<button class="org-path-item" data-org-focus="' + m.id + '">' + esc(m.name) + '</button>';
    });
    html += '</nav>';
  }
  // Whose branch is on screen: the head of what the diagram shows. The form
  // for a new agent proposes it as the boss (P1-1).
  _agentTreeFocusId = focusId != null ? focusId : (tops.length ? tops[0].id : null);

  // Choosing an agent: its card opens beside the diagram and the diagram
  // shows its branch. The mouse, the keyboard and the search all end here.
  function selectNode(id) {
    _agentTreeFocusNodeId = id;
    _agentSelectedId = id;
    _agentChatHistory[id] = _agentChatHistory[id] || [];
    _agentTab = 'edit';
    _agentTreeFocusCanvas = true;
    renderAgentsView();
  }

  // "Go to an agent…": the organisation is big (43 people in a real install),
  // and the diagram is wide. Choosing somebody from here does what pressing
  // Enter on them does (P1-4).
  html += '<div class="org-search">'
    + '<input id="agent-search" type="search" class="org-search-input" autocomplete="off"'
    + ' placeholder="' + esc(tr('dashboard.agent_search_ph')) + '"'
    + ' aria-label="' + esc(tr('dashboard.agent_search_ph')) + '"'
    + ' value="' + esc(_agentSearchQuery) + '" />'
    + '<div id="agent-search-results" class="org-search-results" role="listbox" hidden></div>'
    + '</div>';

  html += '<div class="org-wrap" id="org-wrap">';
  if (!_agentSelectedId) html += '<p class="org-hint">' + esc(tr('dashboard.select_agent')) + '</p>';

  var collapsed = {};
  try { collapsed = JSON.parse(localStorage.getItem('cl.agentTree.collapsed') || '{}') || {}; } catch (e) { collapsed = {}; }

  // Layout: every leaf takes a column, left to right; a manager sits centred
  // over its first and last report; one row per level.
  var SLOT = ORG_SLOT, LEVEL = ORG_LEVEL, PAD = 24, GAP = 56;
  var pos = {}, edges = [], nextX = PAD, maxDepth = 0;
  // The order the nodes are walked in: a manager, then its reports, then
  // theirs. The keyboard follows it (prompt-minimax-2026-11-15 P1-4).
  var order = [];
  function place(m, depth, path) {
    var kids = (path[m.id] || (collapsed[m.id] && m.id !== focusId)) ? [] : sortMembers((children[m.id] || []).slice());
    order.push(m.id);
    maxDepth = Math.max(maxDepth, depth);
    if (!kids.length) {
      pos[m.id] = { x: nextX + SLOT / 2, depth: depth };
      nextX += SLOT;
      return;
    }
    var next = Object.assign({}, path); next[m.id] = true;
    kids.forEach(function(k) { place(k, depth + 1, next); edges.push([m.id, k.id]); });
    pos[m.id] = { x: (pos[kids[0].id].x + pos[kids[kids.length - 1].id].x) / 2, depth: depth };
  }
  tops.forEach(function(t, i) { if (i) nextX += GAP; place(t, 0, {}); });
  var width = nextX + PAD, height = (maxDepth + 1) * LEVEL + 24;

  html += '<div class="org-canvas" id="org-canvas" role="tree" tabindex="0" data-render="' + (++_agentTreeRenderCount) + '"'
    + ' aria-label="' + esc(tr('dashboard.tree_path')) + '"'
    + ' data-w="' + width + '" data-h="' + height + '">';
  // The lines are drawn once the nodes are in place (their labels have a
  // height only then): from under each manager's label down to each report.
  html += '<svg class="org-lines" width="' + width + '" height="' + height + '" aria-hidden="true"></svg>';
  Object.keys(pos).forEach(function(id) {
    var m = byId[id], p = pos[id];
    var kids = (children[id] || []).length;
    var status = m.status === 'active' ? ' is-active' : m.status === 'paused' ? ' is-paused' : '';
    var folded = kids && collapsed[id];
    var sub = subtitle(m);
    html += '<div class="org-node' + (_agentSelectedId === m.id ? ' is-selected' : '') + (tops.length && +id === tops[0].id ? ' is-first' : '') + '"'
      + ' id="org-node-' + m.id + '"'
      + ' data-member-id="' + m.id + '" data-member-name="' + esc(m.name) + '" data-member-type="' + esc(m.type) + '"'
      + ' data-x="' + (p.x - SLOT / 2) + '" data-y="' + (p.depth * LEVEL + 12) + '"'
      + ' draggable="' + (_agentEditing ? 'true' : 'false') + '" role="treeitem" aria-level="' + (p.depth + 1) + '"'
      + ' aria-selected="' + (_agentSelectedId === m.id ? 'true' : 'false') + '">'
      + '<span class="org-dot">' + agentAvatar(m.type) + '<span class="agents-status' + status + '" title="' + esc(m.status || '') + '"></span></span>'
      + '<span class="org-name">' + esc(m.name) + '</span>'
      + (sub ? '<span class="org-sub">' + esc(sub) + '</span>' : '')
      + (kids && +id !== focusId ? '<button class="org-fold' + (folded ? ' is-folded' : '') + '" data-org-toggle="' + id + '" title="' + esc(tr('dashboard.tree_reports', { n: teamSize(+id) })) + '" aria-label="' +
          esc(tr(folded ? 'dashboard.tree_expand' : 'dashboard.tree_collapse')) + '">' + (folded ? '+' + teamSize(+id) : '−') + '</button>' : '')
      + '</div>';
  });
  html += '</div>';  // .org-canvas
  html += '</div>';  // .org-wrap

  // Whoever has no manager, outside the scrolling diagram so it never scrolls away.
  if (loose.length) {
    html += '<div class="org-loose" data-org-unassign="1">';
    html += '<div class="agents-project-name">' + esc(tr('dashboard.tree_unassigned')) + '</div>';
    html += '<div class="org-loose-hint">' + esc(tr('dashboard.tree_unassigned_hint')) + '</div>';
    html += '<div class="org-chips">' + loose.map(function(m) {
      return '<span class="org-chip' + (_agentSelectedId === m.id ? ' is-selected' : '') + '" data-member-id="' + m.id + '" data-member-name="' + esc(m.name) + '" data-member-type="' + esc(m.type) + '" draggable="' + (_agentEditing ? 'true' : 'false') + '">'
        + agentAvatar(m.type) + '<span>' + esc(m.name) + '</span></span>';
    }).join('') + '</div>';
    html += '</div>';
  }
  html += '</div>';  // .org-col

  // The selected agent's card, beside the tree.
  if (_agentSelectedId) {
    html += '<div id="agent-detail-panel" class="agents-detail">';
    html += renderAgentDetail();
    html += '</div>';
  }

  html += '</div>';  // .agents-layout
  html += '</div>';  // .md-view

  // The panel is rebuilt from scratch, and the element that had the focus is
  // about to be replaced with it. Whether the tree had it is remembered, so
  // the keyboard carries on where it was (P1-4).
  var hadTreeFocus = !!(document.activeElement && document.activeElement.id === 'org-canvas');
  mount.innerHTML = html;
  renderOutline();

  // Place the diagram. Positions go through the CSSOM (allowed by the page's
  // style policy), not style attributes.
  var canvas = document.getElementById('org-canvas');
  if (canvas) {
    canvas.style.width = canvas.dataset.w + 'px';
    canvas.style.height = canvas.dataset.h + 'px';
    var nodeOf = {};
    canvas.querySelectorAll('.org-node').forEach(function(n) {
      n.style.left = n.dataset.x + 'px';
      n.style.top = n.dataset.y + 'px';
      nodeOf[n.dataset.memberId] = n;
    });
    var svg = canvas.querySelector('.org-lines');
    edges.forEach(function(e) {
      var from = nodeOf[e[0]], to = nodeOf[e[1]];
      if (!from || !to) return;
      var line = document.createElementNS('http://www.w3.org/2000/svg', 'line');
      line.setAttribute('x1', parseFloat(from.dataset.x) + ORG_SLOT / 2);
      line.setAttribute('y1', parseFloat(from.dataset.y) + from.offsetHeight + 6);
      line.setAttribute('x2', parseFloat(to.dataset.x) + ORG_SLOT / 2);
      line.setAttribute('y2', parseFloat(to.dataset.y) - 6);
      svg.appendChild(line);
    });
    var wrap = document.getElementById('org-wrap');
    var zoomLevel = document.getElementById('org-zoom-level');
    // Zoom scales the whole diagram, lines included (CSS zoom keeps the
    // scroll area in step with it).
    canvas.style.zoom = _agentTreeZoom;
    function centreFirst() {
      var top = canvas.querySelector('.org-node.is-first');
      if (top) wrap.scrollLeft = Math.max(0, (parseFloat(top.dataset.x) + ORG_SLOT / 2) * _agentTreeZoom - wrap.clientWidth / 2);
    }
    // A new branch (or back to the whole organisation) starts at its top.
    if (_agentTreeLastFocus !== focusId) {
      _agentTreeScroll = null;
      _agentTreeLastFocus = focusId;
    }
    if (_agentTreeScroll) {
      wrap.scrollLeft = _agentTreeScroll.left;
      wrap.scrollTop = _agentTreeScroll.top;
    } else {
      centreFirst();  // the top of what shows (the Holding CEO, or the branch's head) in the middle
    }
    wrap.addEventListener('scroll', function() {
      _agentTreeScroll = { left: wrap.scrollLeft, top: wrap.scrollTop };
    });
    // Zoom to z, keeping the point under (ax, ay) — the pointer, or the
    // panel's centre — where it was.
    function setZoom(z, ax, ay) {
      z = Math.round(Math.min(ORG_ZOOM_MAX, Math.max(ORG_ZOOM_MIN, z)) * 100) / 100;
      if (ax == null) { ax = wrap.clientWidth / 2; ay = wrap.clientHeight / 2; }
      var old = _agentTreeZoom;
      var px = (wrap.scrollLeft + ax) / old, py = (wrap.scrollTop + ay) / old;
      _agentTreeZoom = z;
      canvas.style.zoom = z;
      wrap.scrollLeft = px * z - ax;
      wrap.scrollTop = py * z - ay;
      if (zoomLevel) zoomLevel.textContent = Math.round(z * 100) + '%';
      try { localStorage.setItem('cl.agentTree.zoom', String(z)); } catch (e) {}
    }
    mount.querySelectorAll('[data-org-zoom]').forEach(function(btn) {
      btn.addEventListener('click', function() {
        var how = btn.dataset.orgZoom;
        if (how === 'in') setZoom(_agentTreeZoom * 1.2);
        else if (how === 'out') setZoom(_agentTreeZoom / 1.2);
        else if (how === 'reset') { setZoom(1); centreFirst(); }
        else {  // fit: the whole of what shows inside the panel
          var w = parseFloat(canvas.dataset.w) || 1, h = parseFloat(canvas.dataset.h) || 1;
          setZoom(Math.min((wrap.clientWidth - 8) / w, (wrap.clientHeight - 24) / h, 1));
          wrap.scrollLeft = 0;
          wrap.scrollTop = 0;
        }
      });
    });
    function pointIn(e) {
      var r = wrap.getBoundingClientRect();
      return [e.clientX - r.left, e.clientY - r.top];
    }
    // Ctrl/⌘ + scroll, and a pinch on a trackpad in Chrome-based webviews.
    wrap.addEventListener('wheel', function(e) {
      if (!e.ctrlKey && !e.metaKey) return;
      e.preventDefault();
      var d = Math.max(-60, Math.min(60, e.deltaY));
      var at = pointIn(e);
      setZoom(_agentTreeZoom * Math.exp(-d * 0.004), at[0], at[1]);
    }, { passive: false });
    // A pinch in Safari's webview (macOS) arrives as gesture events.
    var pinchFrom = null;
    wrap.addEventListener('gesturestart', function(e) { e.preventDefault(); pinchFrom = _agentTreeZoom; });
    wrap.addEventListener('gesturechange', function(e) {
      e.preventDefault();
      if (pinchFrom == null) return;
      var at = pointIn(e);
      setZoom(pinchFrom * e.scale, at[0], at[1]);
    });
    wrap.addEventListener('gestureend', function(e) { e.preventDefault(); pinchFrom = null; });
    // Drag the background to move around the diagram.
    var pan = null;
    wrap.addEventListener('pointerdown', function(e) {
      if (e.button !== 0 || e.target.closest('.org-node, button, a, input')) return;
      var r = wrap.getBoundingClientRect();
      if (e.clientX - r.left > wrap.clientWidth || e.clientY - r.top > wrap.clientHeight) return;  // the scrollbars
      pan = { x: e.clientX, y: e.clientY, left: wrap.scrollLeft, top: wrap.scrollTop };
      wrap.setPointerCapture(e.pointerId);
      wrap.classList.add('is-panning');
    });
    wrap.addEventListener('pointermove', function(e) {
      if (!pan) return;
      wrap.scrollLeft = pan.left - (e.clientX - pan.x);
      wrap.scrollTop = pan.top - (e.clientY - pan.y);
    });
    function endPan() { pan = null; wrap.classList.remove('is-panning'); }
    wrap.addEventListener('pointerup', endPan);
    wrap.addEventListener('pointercancel', endPan);

    // ---- The keyboard walks the diagram (P1-4) ----
    // The canvas is the tree: the arrows move between the boss, the reports
    // and the colleagues; Enter opens the node the keyboard is on; Escape
    // closes the card and goes back to the whole organisation.
    function markFocus(id) {
      canvas.querySelectorAll('.org-node.is-keyboard').forEach(function(n) { n.classList.remove('is-keyboard'); });
      var el = id != null ? canvas.querySelector('[data-member-id="' + id + '"]') : null;
      if (el) {
        el.classList.add('is-keyboard');
        canvas.setAttribute('aria-activedescendant', el.id);
        _agentTreeFocusNodeId = id;
      } else {
        canvas.removeAttribute('aria-activedescendant');
        _agentTreeFocusNodeId = null;
      }
    }
    function unfold(id) {
      var state = {};
      try { state = JSON.parse(localStorage.getItem('cl.agentTree.collapsed') || '{}') || {}; } catch (e) { state = {}; }
      delete state[id];
      try { localStorage.setItem('cl.agentTree.collapsed', JSON.stringify(state)); } catch (e) {}
      _agentTreeFocusNodeId = id;
      _agentTreeFocusCanvas = true;
      renderAgentsView();
    }
    canvas.addEventListener('keydown', function(e) {
      var id = _agentTreeFocusNodeId;
      var i = id != null ? order.indexOf(id) : -1;
      if (i < 0) {
        // The first arrow puts the keyboard on the first node of the tree.
        if (e.key === 'ArrowDown' || e.key === 'ArrowUp' || e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
          if (order.length) { markFocus(order[0]); e.preventDefault(); }
        }
        return;
      }
      var m = byId[id];
      if (e.key === 'ArrowDown') {
        if (i < order.length - 1) markFocus(order[i + 1]);
        e.preventDefault();
      } else if (e.key === 'ArrowUp') {
        if (i > 0) markFocus(order[i - 1]);
        e.preventDefault();
      } else if (e.key === 'ArrowRight') {
        // Into the first report; a folded branch opens.
        var kids = children[id] || [];
        if (kids.length) {
          if (collapsed[id]) unfold(id);
          else markFocus(kids[0].id);
        }
        e.preventDefault();
      } else if (e.key === 'ArrowLeft') {
        // To the boss.
        if (m && m.manager_id != null && byId[m.manager_id]) markFocus(m.manager_id);
        e.preventDefault();
      } else if (e.key === 'Enter' || e.key === ' ') {
        selectNode(id);
        e.preventDefault();
      } else if (e.key === 'Escape') {
        // Close the card and go back to the whole organisation. The key must
        // not reach the document: its handler navigates back to the files.
        e.preventDefault();
        e.stopPropagation();
        _agentSelectedId = null;
        _agentSelectedMember = null;
        renderAgentsView();
      }
    });
    // The diagram was replaced by the last render: the focus went with it.
    markFocus(_agentTreeFocusNodeId);
    if (hadTreeFocus || _agentTreeFocusCanvas) {
      _agentTreeFocusCanvas = false;
      try { canvas.focus(); } catch (e) { /* no focus in this environment */ }
    }
  }

  // The path above a branch: up to a manager, or back to the whole organisation.
  mount.querySelectorAll('[data-org-focus]').forEach(function(btn) {
    btn.addEventListener('click', function() {
      var id = btn.dataset.orgFocus ? parseInt(btn.dataset.orgFocus) : null;
      _agentSelectedId = id;
      if (id == null) _agentSelectedMember = null;
      else {
        _agentChatHistory[id] = _agentChatHistory[id] || [];
        _agentTab = 'edit';
      }
      renderAgentsView();
    });
    // In edit mode, dropping a member on a name of the path changes its boss
    // to that person: inside a branch nobody could be taken out of it
    // (prompt-minimax-2026-11-15 P1-4).
    if (_agentEditing) btn.setAttribute('data-org-drop', '1');
    btn.addEventListener('dragover', function(e) {
      if (!_agentEditing) return;
      e.preventDefault();
      btn.classList.add('is-drop');
    });
    btn.addEventListener('dragleave', function() { btn.classList.remove('is-drop'); });
    btn.addEventListener('drop', function(e) {
      if (!_agentEditing) return;
      e.preventDefault();
      btn.classList.remove('is-drop');
      var target = btn.dataset.orgFocus ? parseInt(btn.dataset.orgFocus) : null;
      window._agentDrop(target, e);
    });
  });

  // Click member → select + show detail. In edit mode a member can be
  // dragged onto another to change who it reports to.
  mount.querySelectorAll('[data-member-id]').forEach(function(el) {
    var id = parseInt(el.dataset.memberId);
    el.addEventListener('click', function(e) {
      if (e.target.closest('input,button,select,textarea')) return;
      selectNode(id);
    });
    el.addEventListener('dragstart', function(e) {
      window._agentDragId = id;
      e.dataTransfer.effectAllowed = 'move';
    });
    el.addEventListener('dragover', function(e) {
      e.preventDefault();
      el.classList.add('is-drop');
    });
    el.addEventListener('dragleave', function() { el.classList.remove('is-drop'); });
    el.addEventListener('drop', function(e) {
      e.preventDefault();
      el.classList.remove('is-drop');
      window._agentDrop(id, e);
    });
  });

  // Fold or unfold a branch; remembered across visits.
  mount.querySelectorAll('[data-org-toggle]').forEach(function(btn) {
    btn.addEventListener('click', function(e) {
      e.stopPropagation();
      var id = btn.dataset.orgToggle;
      var state = {};
      try { state = JSON.parse(localStorage.getItem('cl.agentTree.collapsed') || '{}') || {}; } catch (err) { state = {}; }
      if (state[id]) delete state[id]; else state[id] = true;
      try { localStorage.setItem('cl.agentTree.collapsed', JSON.stringify(state)); } catch (err) {}
      renderAgentsView();
    });
  });

  // "Go to an agent…": the organisation is big (43 people in a real install)
  // and the diagram is wide. Choosing somebody from here does what pressing
  // Enter on them does (prompt-minimax-2026-11-15 P1-4).
  var searchInput = document.getElementById('agent-search');
  var searchResults = document.getElementById('agent-search-results');
  if (searchInput && searchResults) {
    function plain(s) {
      // "Jefe" has to find "Jefé".
      return String(s || '').toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '');
    }
    function closeSearch() {
      var box = document.getElementById('agent-search-results');
      if (!box) return;
      box.innerHTML = '';
      box.hidden = true;
    }
    function showMatches(q) {
      // The box is looked up now, not taken from the render: the panel can
      // be replaced between the keystroke and the moment it is handled, and
      // the matches belong to the box that is on screen.
      var box = document.getElementById('agent-search-results');
      if (!box) return;
      if (!q) { box.innerHTML = ''; box.hidden = true; return; }
      var matches = Object.keys(byId).map(function(id) { return byId[id]; })
        .filter(function(m) { return plain(m.name).indexOf(q) >= 0; })
        .slice(0, 8);
      if (!matches.length) {
        box.innerHTML = '<div class="org-search-empty">' + esc(tr('dashboard.agent_search_none')) + '</div>';
        box.hidden = false;
        return;
      }
      box.innerHTML = matches.map(function(m) {
        return '<button type="button" class="org-search-item" role="option" data-search-member-id="' + m.id + '">'
          + agentAvatar(m.type) + '<span>' + esc(m.name) + '</span></button>';
      }).join('');
      box.hidden = false;
    }
    searchInput.addEventListener('input', function() {
      _agentSearchQuery = searchInput.value.trim();
      showMatches(plain(_agentSearchQuery));
    });
    searchInput.addEventListener('keydown', function(e) {
      if (e.key === 'Enter') {
        var box = document.getElementById('agent-search-results');
        var first = box && box.querySelector('[data-search-member-id]');
        if (first) {
          e.preventDefault();
          selectNode(parseInt(first.dataset.searchMemberId));
          _agentSearchQuery = '';
          _agentSearchRefocus = false;
          searchInput.value = '';
          closeSearch();
        }
      } else if (e.key === 'Escape') {
        searchInput.value = '';
        closeSearch();
      }
    });
    // The click is delegated from the panel, which outlives the box: the
    // panel is replaced when the data arrives, and a handler bound to the
    // box that went with it would never fire again. It is bound once.
    if (!mount._agentSearchWired) {
      mount._agentSearchWired = true;
      mount.addEventListener('click', function(e) {
        var item = e.target.closest('[data-search-member-id]');
        if (!item) return;
        selectNode(parseInt(item.dataset.searchMemberId));
        _agentSearchQuery = '';
        _agentSearchRefocus = false;
        var input = document.getElementById('agent-search');
        if (input) input.value = '';
        closeSearch();
      });
    }
    // The panel is re-rendered when the data arrives: the query lives outside
    // the DOM, so what was typed is not lost with it.
    if (_agentSearchQuery) showMatches(plain(_agentSearchQuery));
    // Nor is the keyboard: the field that was being typed in has it again,
    // with the caret at the end.
    if (_agentSearchRefocus) {
      _agentSearchRefocus = false;
      searchInput.focus();
      var end = searchInput.value.length;
      try { searchInput.setSelectionRange(end, end); } catch (err) {}
    }
  }

  // In edit mode, dropping a member on "No reporting line" removes its manager.
  var looseBox = mount.querySelector('[data-org-unassign]');
  if (looseBox) {
    looseBox.addEventListener('dragover', function(e) { if (_agentEditing) { e.preventDefault(); looseBox.classList.add('is-drop'); } });
    looseBox.addEventListener('dragleave', function() { looseBox.classList.remove('is-drop'); });
    looseBox.addEventListener('drop', function(e) {
      if (e.target.closest('[data-member-id]')) return;  // dropped on a member: that member's handler reparents
      e.preventDefault();
      looseBox.classList.remove('is-drop');
      window._agentDrop(null, e);
    });
  }

  // Edit mode toggle
  document.getElementById('agent-edit-toggle').addEventListener('click', function() {
    _agentEditing = !_agentEditing;
    renderAgentsView();
  });

  // New agent button.
  // One form, not three questions in a row: the team was a NUMBER typed by
  // hand (defaulting to 1, which filed the agent under the wrong team) and
  // the type was free text (2026-11-15, prompt-minimax-2026-11-15 P1-1).
  document.getElementById('agent-add-btn').addEventListener('click', async function() {
    var teams = _agentTeamsCache || await fetchJSON('/api/teams');
    var members = _agentMembersCache || await fetchJSON('/api/members');
    // The boss defaults to the agent whose branch is being looked at: that
    // is where a new agent usually belongs.
    var boss = _agentSelectedId != null ? _agentSelectedId : _agentTreeFocusId;
    var sel = null;
    for (var i = 0; i < members.length; i++) { if (members[i].id === boss) { sel = members[i]; break; } }
    var d = await openNewAgentDialog({
      teams: teams,
      members: members,
      defaultTeamId: sel ? sel.team_id : (teams.length ? teams[0].id : null),
      defaultManagerId: boss != null ? boss : null
    });
    if (!d) return;
    var body = { name: d.name, type: d.type };
    if (d.team_id != null) body.team_id = d.team_id;
    if (d.manager_id != null) body.manager_id = d.manager_id;
    fetch('/api/members', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(body)
    }).then(function(r){return r.json();}).then(function(res) {
      if (res.id) {
        _agentSelectedId = res.id;
        _agentEditing = false;
        renderAgentsView();
      } else notify(tr('dashboard.error_prefix') + (res.error || tr('dashboard.unknown')));
    });
  });

  // Detail panel: tab switching, save, chat, etc.
  wireAgentDetail();
}

// Global drop handler — reparent a member to another member
window._agentDrop = async function(targetMemberId, ev) {
  ev.preventDefault();
  var sourceId = window._agentDragId;
  window._agentDragId = null;
  if (!sourceId || sourceId === targetMemberId) return;
  if (!_agentEditing) { notify(tr('dashboard.enable_edit_mode')); return; }
  // The question names the people, not their database ids. A boss dropped on
  // a name of the path is not in the diagram, so the path is looked at too.
  function nameOf(id) {
    if (id == null) return '';
    var el = document.querySelector('[data-member-id="' + id + '"]');
    if (el) return el.dataset.memberName;
    var path = document.querySelector('[data-org-focus="' + id + '"]');
    if (path) return path.textContent;
    return '#' + id;
  }
  var question = targetMemberId == null
    ? tr('dashboard.confirm_unassign', { source: nameOf(sourceId) })
    : tr('dashboard.confirm_reparent', { source: nameOf(sourceId), target: nameOf(targetMemberId) });
  if (!await confirmAction(question, _confirmLabels())) return;
  fetch('/api/members/' + sourceId, {
    method: 'PUT', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({manager_id: targetMemberId})
  }).then(function(r) {
    if (r.ok) renderAgentsView();
    else notify(tr(r.status === 409 ? 'dashboard.reparent_loop' : 'dashboard.reparent_failed'));
  });
};

function renderAgentDetail() {
  if (!_agentSelectedId) {
    return '<div class="empty-state">' + esc(tr('dashboard.select_agent')) + '</div>';
  }
  var m = _agentSelectedMember;
  if (!m) return '<div class="empty-state">' + esc(tr('dashboard.loading_agent')) + '</div>';

  var html = '';
  // Who it is
  html += '<div class="agent-head">';
  html += agentAvatar(m.type, true);
  html += '<div class="agent-head-body"><div class="agent-name">' + esc(m.name) + '</div>';
  html += '<div class="agent-role">' + esc(m.role || '—') + (m.model ? ' · ' + esc(m.model) : '') + '</div></div>';
  html += '<button data-agent-del="' + m.id + '" class="ui-btn is-danger">' + esc(tr('dashboard.delete')) + '</button>';
  html += '<button data-agent-wake-btn="' + m.id + '" class="ui-btn is-primary">' + esc(tr('dashboard.wake_now')) + '</button>';
  html += '<button data-agent-close class="ui-btn is-quiet" aria-label="' + esc(tr('dashboard.close')) + '" title="' + esc(tr('dashboard.close')) + '">✕</button>';
  html += '</div>';

  // Tabs as a segmented control
  html += '<div class="agent-toolbar">';
  html += '<div class="agent-tabs" role="tablist">';
  ['edit', 'chat', 'memory', 'triggers', 'logs', 'activity'].forEach(function(t) {
    var active = _agentTab === t;
    html += '<button data-tab="' + t + '" role="tab" aria-selected="' + (active ? 'true' : 'false') + '"' + (active ? ' class="is-active"' : '') + '>' + esc(agentTabLabel(t)) + '</button>';
  });
  html += '</div>';
  html += '</div>';

  // Tab content
  if (_agentTab === 'edit') {
    html += renderAgentEditForm(m);
  } else if (_agentTab === 'chat') {
    html += renderAgentChat(m);
  } else if (_agentTab === 'memory') {
    html += '<div id="agent-memory-mount" class="agent-none">' + esc(tr('dashboard.loading_memory')) + '</div>';
  } else if (_agentTab === 'triggers') {
    html += '<div id="agent-triggers-mount" class="agent-none">' + esc(tr('dashboard.loading_triggers')) + '</div>';
  } else if (_agentTab === 'logs') {
    html += '<div id="agent-logs-mount" class="agent-none">' + esc(tr('dashboard.loading_logs')) + '</div>';
  } else if (_agentTab === 'activity') {
    html += renderAgentActivity(m);
  }
  return html;
}

function renderAgentEditForm(m) {
  var teams = _agentTeamsCache || [];
  var members = _agentMembersCache || [];
  function select(name, labelKey, options, current) {
    var out = '<label>' + esc(tr(labelKey)) + '<select name="' + name + '">';
    options.forEach(function(o) {
      out += '<option value="' + esc(String(o.value)) + '"' + (o.value === current ? ' selected' : '') + '>' + esc(o.label) + '</option>';
    });
    return out + '</select></label>';
  }
  function plain(list) { return list.map(function(v) { return { value: v, label: v }; }); }
  var html = '<form id="agent-edit-form" class="agent-form">';
  html += '<label>' + esc(tr('dashboard.field_name')) + '<input name="name" value="' + esc(m.name) + '"></label>';
  html += '<label>' + esc(tr('dashboard.field_role')) + '<input name="role" value="' + esc(m.role || '') + '"></label>';
  html += '<div class="agent-form-row">';
  html += select('type', 'dashboard.field_type', plain(['human', 'ai_agent', 'system']), m.type);
  html += select('level', 'dashboard.field_level', plain(['ceo', 'vp', 'director', 'manager', 'agent', 'observer']), m.level || 'agent');
  html += '</div>';
  html += '<div class="agent-form-row">';
  html += select('status', 'dashboard.field_status', plain(['active', 'paused', 'retired']), m.status || 'active');
  html += select('team_id', 'dashboard.field_team', teams.map(function(t) { return { value: t.id, label: t.name }; }), m.team_id || 0);
  html += '</div>';
  var managers = [{ value: '', label: tr('dashboard.top_of_tree') }].concat(
    members.filter(function(x) { return x.id !== m.id; }).map(function(x) {
      return { value: x.id, label: x.name + ' (' + (x.role || 'agent') + ')' };
    }));
  html += select('manager_id', 'dashboard.field_reports_to', managers, m.manager_id || '');
  html += '<label>' + esc(tr('dashboard.field_model')) + '<input name="model" class="is-mono" value="' + esc(m.model || '') + '" placeholder="anthropic:claude-3-5-sonnet-latest · openai:gpt-4o · minimax:MiniMax-M3 · ollama:llama3.2 · mock:mock-1"></label>';
  html += '<label>' + esc(tr('dashboard.field_capabilities')) + '<textarea name="capabilities" rows="3">' + esc(m.capabilities || '') + '</textarea></label>';
  html += '<label>' + esc(tr('dashboard.field_contact')) + '<input name="contact" value="' + esc(m.contact || '') + '" placeholder="email, slack, etc"></label>';
  html += '<label>' + esc(tr('dashboard.field_notes')) + '<textarea name="notes" rows="2">' + esc(m.notes || '') + '</textarea></label>';
  html += '<div class="agent-form-foot">';
  html += '<button type="submit" class="ui-btn is-primary">' + esc(tr('dashboard.save_lower')) + '</button>';
  html += '<span class="agent-form-meta">' + esc(tr('dashboard.id_created', { id: m.id, date: new Date((m.created_at||0)*1000).toLocaleDateString() })) + '</span>';
  html += '</div>';
  html += '</form>';
  return html;
}

function renderAgentChat(m) {
  var html = '';
  // Provider + model selector
  html += '<div class="agent-chat-bar">';
  html += '<span>' + esc(tr('dashboard.provider_label_colon')) + '</span>';
  html += '<select id="chat-provider">';
  html += '<option value="">' + esc(tr('dashboard.auto')) + '</option>';
  _agentProviders.forEach(function(p) {
    html += '<option value="' + p.name + '"' + (p.available ? '' : ' disabled') + '>' + p.name + (p.available ? ' ✓' : ' ✗') + '</option>';
  });
  html += '</select>';
  html += '<span>' + esc(tr('dashboard.agent_model_label')) + '</span>';
  html += '<code>' + esc(m.model || 'auto') + '</code>';
  if (m.type !== 'ai_agent') html += '<span class="agent-chat-warn">' + esc(tr('dashboard.not_ai_agent_warning')) + '</span>';
  html += '</div>';

  // Chat history
  var hist = _agentChatHistory[m.id] || [];
  html += '<div id="chat-messages" class="agent-chat-log">';
  if (!hist.length) {
    html += '<div class="agent-chat-empty">' + esc(tr('dashboard.no_messages_yet')) + '</div>';
  } else {
    hist.forEach(function(h) {
      var mine = h.role === 'user';
      html += '<div class="agent-msg' + (mine ? ' is-user' : '') + '"><div class="agent-msg-bubble">';
      html += '<div class="agent-msg-who">' + (mine ? esc(tr('dashboard.you')) : esc(m.name)) + '</div>';
      html += '<div class="bubble-content">' + esc(h.content) + '</div>';
      html += '</div></div>';
    });
  }
  html += '</div>';

  // Input
  html += '<div class="agent-chat-input">';
  html += '<textarea id="chat-input" placeholder="' + esc(tr('dashboard.type_message_to_ph', { name: m.name })) + '" rows="2"></textarea>';
  html += '<button id="chat-clear" class="ui-btn is-quiet">' + esc(tr('dashboard.clear')) + '</button>';
  html += '<button id="chat-send" class="ui-btn is-primary">' + esc(tr('dashboard.send_lower')) + '</button>';
  html += '</div>';
  return html;
}

function renderAgentActivity(m) {
  var html = '';
  // Open todos
  html += '<div class="agent-subhead">' + esc(tr('dashboard.open_todos_count', { n: (m.open_todos || []).length })) + '</div>';
  if (!(m.open_todos || []).length) {
    html += '<div class="agent-none">' + esc(tr('dashboard.no_open_todos')) + '</div>';
  } else {
    html += '<div class="agent-rows">';
    m.open_todos.forEach(function(t) {
      html += '<div class="agent-row">';
      html += '<input type="checkbox"' + (t.status === 'done' ? ' checked' : '') + ' disabled>';
      html += '<span class="agent-row-text">' + esc(t.content) + '</span>';
      if (t.project_key) html += '<span class="agent-chip">' + esc(t.project_key) + '</span>';
      html += '</div>';
    });
    html += '</div>';
  }

  // Recent conversations
  html += '<div class="agent-subhead">' + esc(tr('dashboard.recent_conversations')) + '</div>';
  html += '<div id="agent-conv-list" class="agent-none">' + esc(tr('dashboard.loading_ellipsis_simple')) + '</div>';
  // Lazy-load conversations for this agent
  setTimeout(function() {
    fetch('/api/brain/conversations?member_id=' + m.id).then(function(r){return r.json();}).then(function(cs) {
      var el = document.getElementById('agent-conv-list');
      if (!el) return;
      if (!cs.length) { el.textContent = tr('dashboard.no_conversations_yet'); return; }
      el.className = 'agent-rows';
      el.innerHTML = cs.slice(0, 10).map(function(c) {
        return '<div class="agent-row"><div class="agent-row-text"><div>' + esc(c.title || 'untitled') + '</div><div class="agent-form-meta">' + new Date(c.created_at * 1000).toLocaleString() + esc(tr('dashboard.messages_count', { n: c.message_count || 0 })) + '</div></div></div>';
      }).join('');
    }).catch(function() {});
  }, 100);

  return html;
}

async function loadAgentMemory(mid) {
  var mount = document.getElementById('agent-memory-mount');
  if (!mount) return;
  try {
    var d = await fetchJSON('/api/agents/' + mid + '/memory');
    var rows = d.rows || [];
    var html = '';
    html += '<div class="agent-toolbar">';
    html += '<input id="mem-search" class="cl-input agent-search" placeholder="' + esc(tr('dashboard.search_memory_ph')) + '">';
    html += '<span class="agent-form-meta">' + esc(tr('dashboard.memories_count', { n: rows.length })) + '</span>';
    html += '</div>';
    // Add form
    html += '<div class="agent-compose agent-form">';
    html += '<textarea id="mem-content" placeholder="' + esc(tr('dashboard.add_memory_ph')) + '" rows="2"></textarea>';
    html += '<div class="agent-compose-row">';
    html += '<input id="mem-tags" placeholder="' + esc(tr('dashboard.tags_ph')) + '">';
    html += '<label class="agent-inline-label">' + esc(tr('dashboard.importance_label')) + ' <input id="mem-imp" type="number" min="1" max="10" value="5"></label>';
    html += '<button id="mem-add" class="ui-btn is-primary">' + esc(tr('dashboard.add')) + '</button>';
    html += '</div></div>';
    // List
    if (!rows.length) {
      html += '<div class="agent-chat-empty">' + esc(tr('dashboard.no_memories_yet')) + '</div>';
    } else {
      html += '<div class="agent-rows">';
      rows.forEach(function(r) {
        html += '<div class="agent-row is-top">';
        html += '<span class="agent-chip agent-score">' + r.importance + '</span>';
        html += '<div class="agent-row-text"><div>' + esc(r.content) + '</div>';
        if (r.tags && r.tags.length) html += '<div class="agent-tags">' + r.tags.map(function(t){return '<span class="agent-tag">' + esc(t) + '</span>';}).join('') + '</div>';
        html += '<div class="agent-form-meta">' + new Date(r.created_at * 1000).toLocaleString() + '</div></div>';
        html += '<button data-mem-del="' + r.id + '" class="ui-btn is-danger is-icon" aria-label="' + esc(tr('dashboard.delete')) + '">✕</button>';
        html += '</div>';
      });
      html += '</div>';
    }
    mount.className = '';
    mount.innerHTML = html;
    // Wire actions
    var addBtn = document.getElementById('mem-add');
    if (addBtn) addBtn.addEventListener('click', async function() {
      var content = document.getElementById('mem-content').value.trim();
      if (!content) return;
      var tags = (document.getElementById('mem-tags').value || '').split(',').map(function(s){return s.trim();}).filter(Boolean);
      var imp = parseInt(document.getElementById('mem-imp').value) || 5;
      var r = await fetch('/api/agents/' + mid + '/memory', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({content: content, tags: tags, importance: imp})});
      if (r.ok) loadAgentMemory(mid);
      else notify(tr('dashboard.add_failed'));
    });
    var searchInput = document.getElementById('mem-search');
    if (searchInput) searchInput.addEventListener('input', function() {
      var q = searchInput.value.trim();
      if (q.length < 2) return;
      fetchJSON('/api/agents/' + mid + '/memory?q=' + encodeURIComponent(q)).then(function(d){
        rows = d.rows || [];
        // re-render list portion only (simplification: just re-call)
        loadAgentMemory(mid);
      });
    });
    mount.querySelectorAll('[data-mem-del]').forEach(function(b) {
      b.addEventListener('click', async function() {
        if (!await confirmAction(tr('dashboard.confirm_delete_memory'), _confirmLabels())) return;
        var r = await fetch('/api/agents/' + mid + '/memory/' + b.dataset.memDel, {method:'DELETE'});
        if (r.ok) loadAgentMemory(mid);
      });
    });
  } catch (e) {
    mount.className = 'agent-error';
    mount.textContent = tr('dashboard.error_prefix') + e.message;
  }
}

async function loadAgentTriggers(mid) {
  var mount = document.getElementById('agent-triggers-mount');
  if (!mount) return;
  try {
    var d = await fetchJSON('/api/agents/' + mid + '/triggers');
    var rows = d.rows || [];
    var html = '';
    html += '<div class="agent-compose agent-form">';
    html += '<div class="agent-subhead">' + esc(tr('dashboard.add_trigger')) + '</div>';
    html += '<div class="agent-compose-row">';
    html += '<select id="trig-kind"><option value="cron">cron</option><option value="webhook">webhook</option><option value="event">event</option></select>';
    html += '<input id="trig-spec" placeholder="' + esc(tr('dashboard.cron_spec_ph')) + '">';
    html += '<button id="trig-add" class="ui-btn is-primary">' + esc(tr('dashboard.add')) + '</button>';
    html += '</div>';
    html += '<textarea id="trig-prompt" placeholder="' + esc(tr('dashboard.trigger_prompt_ph')) + '" rows="2"></textarea>';
    html += '</div>';
    if (!rows.length) {
      html += '<div class="agent-chat-empty">' + esc(tr('dashboard.no_triggers_yet')) + '</div>';
    } else {
      html += '<div class="agent-rows">';
      rows.forEach(function(t) {
        html += '<div class="agent-row">';
        html += '<span class="agent-chip">' + esc(t.kind) + '</span>';
        html += '<code class="agent-code">' + esc(t.spec) + '</code>';
        html += '<span class="agent-row-text agent-ellipsis">' + esc(t.prompt || tr('dashboard.no_prompt')) + '</span>';
        html += '<span class="agent-state' + (t.enabled ? ' is-on' : '') + '">' + esc(tr(t.enabled ? 'dashboard.enabled' : 'dashboard.disabled')) + '</span>';
        if (t.fire_count) html += '<span class="agent-form-meta">' + esc(tr('dashboard.fired_count', { n: t.fire_count })) + '</span>';
        html += '<button data-trig-toggle="' + t.id + '" data-enabled="' + (t.enabled ? '0' : '1') + '" class="ui-btn is-quiet">' + esc(tr(t.enabled ? 'dashboard.pause' : 'dashboard.resume')) + '</button>';
        html += '<button data-trig-del="' + t.id + '" class="ui-btn is-danger is-icon" aria-label="' + esc(tr('dashboard.delete')) + '">✕</button>';
        html += '</div>';
      });
      html += '</div>';
    }
    mount.className = '';
    mount.innerHTML = html;
    document.getElementById('trig-add').addEventListener('click', async function() {
      var kind = document.getElementById('trig-kind').value;
      var spec = document.getElementById('trig-spec').value.trim();
      var prompt = document.getElementById('trig-prompt').value.trim();
      if (!kind || !spec) { notify(tr('dashboard.kind_spec_required')); return; }
      var r = await fetch('/api/agents/' + mid + '/triggers', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({kind: kind, spec: spec, prompt: prompt})});
      if (r.ok) loadAgentTriggers(mid);
    });
    mount.querySelectorAll('[data-trig-toggle]').forEach(function(b) {
      b.addEventListener('click', async function() {
        var enabled = b.dataset.enabled === '1';
        var r = await fetch('/api/agents/' + mid + '/triggers/' + b.dataset.trigToggle, {method:'PUT', headers:{'Content-Type':'application/json'}, body: JSON.stringify({enabled: enabled})});
        if (r.ok) loadAgentTriggers(mid);
      });
    });
    mount.querySelectorAll('[data-trig-del]').forEach(function(b) {
      b.addEventListener('click', async function() {
        if (!await confirmAction(tr('dashboard.confirm_delete_trigger'), _confirmLabels())) return;
        var r = await fetch('/api/agents/' + mid + '/triggers/' + b.dataset.trigDel, {method:'DELETE'});
        if (r.ok) loadAgentTriggers(mid);
      });
    });
  } catch (e) {
    mount.className = 'agent-error';
    mount.textContent = tr('dashboard.error_prefix') + e.message;
  }
}

async function loadAgentLogs(mid) {
  var mount = document.getElementById('agent-logs-mount');
  if (!mount) return;
  try {
    var d = await fetchJSON('/api/agents/' + mid + '/logs?limit=50');
    var rows = d.rows || [];
    var html = '';
    html += '<div class="agent-toolbar">';
    html += '<span class="agent-form-meta">' + esc(tr('dashboard.logs_events', { n: rows.length })) + '</span>';
    html += '<div class="spacer"></div>';
    html += '<span id="live-indicator" class="agent-live">' + esc(tr('dashboard.live_dot')) + '</span>';
    html += '</div>';
    html += '<div id="agent-logs-stream" class="agent-log"></div>';
    if (!rows.length) {
      html += '<div class="agent-chat-empty">' + esc(tr('dashboard.no_activity_yet')) + '</div>';
    }
    mount.className = '';
    mount.innerHTML = html;
    var stream = document.getElementById('agent-logs-stream');
    rows.forEach(function(r){ if (stream) stream.insertAdjacentHTML('beforeend', renderLogEntry(r)); });
    // Open SSE stream for live updates
    if (window._agentLogSSE) try { window._agentLogSSE.close(); } catch(e) {}
    try {
      window._agentLogSSE = new EventSource('/api/agents/' + mid + '/stream');
      window._agentLogSSE.addEventListener('log', function(ev) {
        try {
          var r = JSON.parse(ev.data);
          var s = document.getElementById('agent-logs-stream');
          var ind = document.getElementById('live-indicator');
          if (s) {
            s.insertAdjacentHTML('afterbegin', renderLogEntry(r));
            while (s.children.length > 100) s.removeChild(s.lastChild);
          }
          if (ind) {
            ind.style.color = 'var(--blue)';
            setTimeout(function(){ if (ind) ind.style.color = 'var(--green)'; }, 600);
          }
        } catch (e) {}
      });
      window._agentLogSSE.onerror = function() {
        var ind = document.getElementById('live-indicator');
        if (ind) { ind.style.color = 'var(--red)'; ind.textContent = tr('dashboard.disconnected'); }
      };
    } catch (e) {
      console.warn('SSE failed:', e);
    }
  } catch (e) {
    mount.className = 'agent-error';
    mount.textContent = tr('dashboard.error_prefix') + e.message;
  }
}

function renderLogEntry(r) {
  var icon = r.action === 'wake' ? '\u23f0' :
             r.action === 'memory_add' ? '\ud83d\udcbe' :
             r.action === 'run_complete' ? '\u2713' :
             r.action === 'error' ? '\u2717' :
             r.action === 'approval_proposed' ? '\u26a0' : '\u00b7';
  var tone = r.action === 'error' ? ' is-error' :
             r.action === 'run_complete' ? ' is-ok' :
             r.action === 'memory_add' ? ' is-accent' :
             r.action === 'approval_proposed' ? ' is-warn' : '';
  var html = '<div class="agent-log-entry">';
  html += '<span class="agent-log-icon" aria-hidden="true">' + icon + '</span>';
  html += '<div class="agent-row-text"><div class="agent-log-action' + tone + '">' + esc(r.action) + '</div>';
  if (r.summary) html += '<div class="agent-log-summary">' + esc(ProviderErrors.friendly(r.summary)) + '</div>';
  html += '<div class="agent-form-meta">' + new Date(r.created_at * 1000).toLocaleString() + (r.duration_ms ? ' \u00b7 ' + r.duration_ms + 'ms' : '') + '</div></div>';
  html += '</div>';
  return html;
}

async function wireAgentDetail() {
  // Close the card: back to the whole tree.
  var closeBtn = document.querySelector('[data-agent-close]');
  if (closeBtn) closeBtn.addEventListener('click', function() {
    _agentSelectedId = null;
    _agentSelectedMember = null;
    renderAgentsView();
  });
  // Tab switching
  document.querySelectorAll('.agent-tabs [data-tab]').forEach(function(b) {
    b.addEventListener('click', function() {
      _agentTab = b.dataset.tab;
      var panel = document.getElementById('agent-detail-panel');
      if (panel) panel.innerHTML = renderAgentDetail();
      wireAgentDetail();
      // Lazy-load tabs that need data
      if (_agentTab === 'memory') loadAgentMemory(_agentSelectedId);
      else if (_agentTab === 'triggers') loadAgentTriggers(_agentSelectedId);
      else if (_agentTab === 'logs') loadAgentLogs(_agentSelectedId);
    });
  });

  // Wake button
  var wakeBtn = document.querySelector('[data-agent-wake-btn]');
  if (wakeBtn) wakeBtn.addEventListener('click', async function() {
    var wakeText = await promptAction(tr('dashboard.wake_prompt'), _promptLabels()) || '';
    wakeBtn.disabled = true; wakeBtn.textContent = tr('dashboard.waking');
    var r = await fetch('/api/agents/' + wakeBtn.dataset.agentWakeBtn + '/wake', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({prompt: wakeText})
    });
    wakeBtn.disabled = false; wakeBtn.textContent = tr('dashboard.wake_now');
    var pu = await ProviderErrors.fromResponse(r);
    if (pu) { notify(ProviderErrors.friendly(pu)); if (_agentTab === 'logs') loadAgentLogs(_agentSelectedId); return; }
    if (r.ok) {
      var d = await r.json();
      notify(tr('dashboard.agent_response') + (d.response || tr('dashboard.empty_short')));
      if (_agentTab === 'logs') loadAgentLogs(_agentSelectedId);
    } else {
      notify(tr('dashboard.wake_failed'));
    }
  });

  // Delete
  var delBtn = document.querySelector('[data-agent-del]');
  if (delBtn) delBtn.addEventListener('click', async function() {
    if (!await confirmAction(tr('dashboard.confirm_delete_agent'), _confirmLabels())) return;
    var r = await fetch('/api/members/' + delBtn.dataset.agentDel, {method: 'DELETE'});
    if (r.ok) { _agentSelectedId = null; renderAgentsView(); }
    else notify(tr('dashboard.delete_failed_short'));
  });

  // Edit form submit
  var form = document.getElementById('agent-edit-form');
  if (form) {
    form.addEventListener('submit', async function(e) {
      e.preventDefault();
      var fd = new FormData(form);
      var data = {};
      fd.forEach(function(v, k) {
        if (k === 'team_id' || k === 'manager_id') data[k] = v ? parseInt(v) : null;
        else if (v !== '') data[k] = v;
      });
      var r = await fetch('/api/members/' + _agentSelectedId, {
        method: 'PUT', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(data)
      });
      if (r.ok) {
        _agentSelectedMember = null;  // force reload
        await refreshAgentDetail();
        renderAgentsView();
      } else {
        var err = await r.text();
        notify(tr('dashboard.save_failed_prefix') + err);
      }
    });
  }

  // Chat send
  var sendBtn = document.getElementById('chat-send');
  var inputEl = document.getElementById('chat-input');
  if (sendBtn && inputEl) {
    var sendHandler = async function() {
      var q = inputEl.value.trim();
      if (!q) return;
      var providerEl = document.getElementById('chat-provider');
      var provider = providerEl ? providerEl.value : '';
      _agentChatHistory[_agentSelectedId] = _agentChatHistory[_agentSelectedId] || [];
      _agentChatHistory[_agentSelectedId].push({role: 'user', content: q});
      inputEl.value = '';
      sendBtn.disabled = true;
      sendBtn.textContent = '...';
      // Re-render to show user msg + empty assistant
      var panel = document.getElementById('agent-detail-panel');
      if (panel) { panel.innerHTML = renderAgentDetail(); wireAgentDetail(); }
      var msgBox = document.getElementById('chat-messages');
      if (msgBox) msgBox.scrollTop = msgBox.scrollHeight;
      try {
        var url = '/api/members/' + _agentSelectedId + '/chat?stream=1';
        if (provider) url += '&provider=' + encodeURIComponent(provider);
        var r = await fetch(url, {
          method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({message: q, conversation_id: _agentConvId || null})
        });
        var pu = await ProviderErrors.fromResponse(r);
        if (pu) throw { providerUnavailable: pu };
        if (!r.ok || !r.body) throw new Error('HTTP ' + r.status);
        var reader = r.body.getReader();
        var dec = new TextDecoder();
        var buf = '', full = '', meta = null;
        _agentChatHistory[_agentSelectedId].push({role: 'assistant', content: ''});
        var lastIdx = _agentChatHistory[_agentSelectedId].length - 1;
        while (true) {
          var chunk = await reader.read();
          if (chunk.done) break;
          buf += dec.decode(chunk.value, { stream: true });
          var lines = buf.split('\n\n');
          buf = lines.pop() || '';
          for (var i = 0; i < lines.length; i++) {
            var line = lines[i].trim();
            if (!line.startsWith('data: ')) continue;
            try { var evt = JSON.parse(line.slice(6)); } catch (e) { continue; }
            if (evt.type === 'meta') { meta = evt; _agentConvId = evt.conversation_id; }
            else if (evt.type === 'delta') {
              full += evt.text;
              _agentChatHistory[_agentSelectedId][lastIdx].content = full;
              var box = document.getElementById('chat-messages');
              if (box) {
                var lastBubble = box.lastElementChild;
                if (lastBubble) {
                  var contentEl = lastBubble.querySelector('.bubble-content') || lastBubble;
                  contentEl.textContent = full;
                }
                box.scrollTop = box.scrollHeight;
              }
            }
            else if (evt.type === 'done') { /* fine */ }
            else if (evt.type === 'error') { full = '✗ ' + evt.message; _agentChatHistory[_agentSelectedId][lastIdx].content = full; }
          }
        }
        // Refresh detail panel to show provider meta
        if (meta) {
          var panel2 = document.getElementById('agent-detail-panel');
          if (panel2) { panel2.innerHTML = renderAgentDetail(); wireAgentDetail(); }
        }
      } catch (e) {
        _agentChatHistory[_agentSelectedId].push({role: 'assistant', content: e.providerUnavailable ? '⚠ ' + ProviderErrors.friendly(e.providerUnavailable) : '✗ ' + e.message});
        var panel3 = document.getElementById('agent-detail-panel');
        if (panel3) { panel3.innerHTML = renderAgentDetail(); wireAgentDetail(); }
        if (e.providerUnavailable) ProviderErrors.highlight('chat-provider');
      } finally {
        sendBtn.disabled = false;
        sendBtn.textContent = tr('dashboard.send_lower');
      }
    };
    sendBtn.addEventListener('click', sendHandler);
    inputEl.addEventListener('keydown', function(e) {
      if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); sendHandler(); }
    });
  }

  // Chat clear
  var clearBtn = document.getElementById('chat-clear');
  if (clearBtn) clearBtn.addEventListener('click', function() {
    _agentChatHistory[_agentSelectedId] = [];
    _agentConvId = null;
    var panel = document.getElementById('agent-detail-panel');
    if (panel) { panel.innerHTML = renderAgentDetail(); wireAgentDetail(); }
  });
}

var _agentSelectedMember = null;
var _agentTeamsCache = null;
var _agentMembersCache = null;
var _agentConvId = null;

async function refreshAgentDetail() {
  if (!_agentSelectedId) return;
  // Load member + teams + members (for parent select)
  _agentSelectedMember = await fetchJSON('/api/members/' + _agentSelectedId);
  if (!_agentTeamsCache) _agentTeamsCache = await fetchJSON('/api/teams');
  if (!_agentMembersCache) _agentMembersCache = await fetchJSON('/api/members');
}

// Patch renderAgentsMount to load detail async
var _origRenderAgentsMount = renderAgentsMount;
renderAgentsMount = function(mount, data) {
  // Load the card when none is loaded, or when it is another agent's (the
  // one picked before): it would show the previous agent's card.
  if (_agentSelectedId && (!_agentSelectedMember || _agentSelectedMember.id !== _agentSelectedId)) {
    refreshAgentDetail().then(function() {
      _origRenderAgentsMount(mount, data);
    });
  } else {
    _origRenderAgentsMount(mount, data);
  }
};
