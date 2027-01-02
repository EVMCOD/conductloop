// The app's sidebar, on every page.
//
// ConductLoop is one macOS window, so every page carries the same source list
// on the left: the dashboard's views and the pages that live on their own
// (/chat, /sessions, /boardroom…). This file is the one place the list is
// written. It also carries the line icons (an SVG sprite, SF Symbols-like)
// that the sidebar and the rest of the UI draw with <use href="#i-…">.
//
// On the dashboard (index.html) it fills the empty <aside id="activity-bar">
// and app.js wires it (views switch in place, the pin toggle). On any other
// page it adds the sidebar itself; a view entry is then a link to
// /?view=<name>, and the pin toggle is wired here. Labels carry data-i18n
// keys of the shared dictionary, which i18n.js translates on every page.
//
// Load it synchronously as early as possible in <body> (after appearance.js)
// so the page never draws without it.
(function () {
  'use strict';

  var SPRITE = [
    ['now', '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>'],
    ['briefing', '<rect x="4" y="3" width="16" height="18" rx="2.5"/><path d="M8 8h8M8 12h8M8 16h5"/>'],
    ['activity', '<path d="M3 12h4l3-8 4 16 3-8h4"/>'],
    ['calendar', '<rect x="3" y="5" width="18" height="16" rx="2.5"/><path d="M3 10h18M8 3v4M16 3v4"/>'],
    ['mic', '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>'],
    ['approve', '<circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/>'],
    ['folder', '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>'],
    ['sparkle', '<path d="M11 3l1.8 5.2L18 10l-5.2 1.8L11 17l-1.8-5.2L4 10l5.2-1.8z"/><path d="M18.5 15l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z"/>'],
    ['graph', '<circle cx="6" cy="12" r="2.5"/><circle cx="18" cy="6" r="2.5"/><circle cx="18" cy="18" r="2.5"/><path d="m8.2 10.8 7.6-3.6M8.2 13.2l7.6 3.6"/>'],
    ['code', '<path d="m8 8-4 4 4 4M16 8l4 4-4 4M13.5 5l-3 14"/>'],
    ['bolt', '<path d="M13 3 5 14h6l-1 7 8-11h-6z"/>'],
    ['flag', '<path d="M5 21V4h11l-2 4 2 4H5"/>'],
    ['team', '<circle cx="9" cy="8" r="3.2"/><path d="M3 20a6 6 0 0 1 12 0"/><circle cx="17" cy="9" r="2.5"/><path d="M16.5 14a5 5 0 0 1 4.5 5"/>'],
    ['tasks', '<path d="m4 6 1.5 1.5L8 5M4 12l1.5 1.5L8 11M4 18l1.5 1.5L8 17M11 6h9M11 12h9M11 18h9"/>'],
    ['agent', '<rect x="4" y="8" width="16" height="12" rx="3.5"/><path d="M12 4v4M9.5 13v2M14.5 13v2"/>'],
    ['link', '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>'],
    ['template', '<rect x="3" y="3" width="18" height="18" rx="2.5"/><path d="M3 9h18M9 9v12"/>'],
    ['org', '<rect x="9" y="3" width="6" height="5" rx="1.2"/><rect x="3" y="16" width="6" height="5" rx="1.2"/><rect x="15" y="16" width="6" height="5" rx="1.2"/><path d="M12 8v4M6 16v-4h12v4"/>'],
    ['tree', '<path d="M5 3v13a2 2 0 0 0 2 2h4M5 8h6"/><rect x="13" y="5" width="8" height="6" rx="1.5"/><rect x="13" y="15" width="8" height="6" rx="1.5"/>'],
    ['chat', '<path d="M20 15a2 2 0 0 1-2 2H8l-4 4V6a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2z"/>'],
    ['sessions', '<path d="M14 9a2 2 0 0 1-2 2H6l-3 3V5a2 2 0 0 1 2-2h7a2 2 0 0 1 2 2z"/><path d="M18 9h1a2 2 0 0 1 2 2v10l-3-3h-6a2 2 0 0 1-2-2v-1"/>'],
    ['runs', '<path d="M3 12a9 9 0 0 1 15.5-6.2L21 8M21 3v5h-5M21 12a9 9 0 0 1-15.5 6.2L3 16M3 21v-5h5"/>'],
    ['book', '<path d="M3 5a2 2 0 0 1 2-2h5a2 2 0 0 1 2 2v16a2 2 0 0 0-2-2H3zM21 5a2 2 0 0 0-2-2h-5a2 2 0 0 0-2 2v16a2 2 0 0 1 2-2h7z"/>'],
    ['plug', '<path d="M9 3v5M15 3v5M6 8h12v3a6 6 0 0 1-12 0zM12 17v4"/>'],
    ['server', '<rect x="3" y="4" width="18" height="7" rx="2"/><rect x="3" y="13" width="18" height="7" rx="2"/><path d="M7 7.5h.01M7 16.5h.01"/>'],
    ['key', '<circle cx="8" cy="15" r="4"/><path d="m11 12 9-9M17 6l3 3M14 9l2 2"/>'],
    ['photo', '<rect x="3" y="4" width="18" height="16" rx="2.5"/><circle cx="9" cy="10" r="2"/><path d="m21 16-5-5-9 9"/>'],
    ['globe', '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>'],
    ['gear', '<circle cx="12" cy="12" r="3"/><path d="M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3M5.3 5.3l2.1 2.1M16.6 16.6l2.1 2.1M5.3 18.7l2.1-2.1M16.6 7.4l2.1-2.1"/>'],
    ['landmark', '<path d="M3 21h18M5 21v-10M9.5 21v-10M14.5 21v-10M19 21v-10M2.5 10h19L12 3.5z"/>'],
    ['person', '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>'],
    ['archive', '<rect x="3" y="4" width="18" height="5" rx="1.2"/><path d="M5 9v10a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V9M10 13h4"/>'],
    ['briefcase', '<rect x="3" y="7" width="18" height="13" rx="2.5"/><path d="M9 7V5a2 2 0 0 1 2-2h2a2 2 0 0 1 2 2v2M3 13h18"/>'],
    ['chart', '<path d="M5 20V11M11 20V5M17 20v-6M3 20h18"/>'],
    ['plus', '<path d="M12 5v14M5 12h14"/>'],
    ['card', '<rect x="2.5" y="5" width="19" height="14" rx="2.5"/><path d="M2.5 10h19M6 15h4"/>'],
    ['trend', '<path d="m3 17 6-6 4 4 8-8M15 7h6v6"/>'],
    ['search', '<circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/>'],
    ['branch', '<circle cx="6" cy="5" r="2"/><circle cx="6" cy="19" r="2"/><circle cx="18" cy="7" r="2"/><path d="M6 7v10M18 9c0 4-3 6-6 6H8"/>'],
    ['alert', '<path d="M12 3.5 2.5 20h19z"/><path d="M12 10v4M12 17h.01"/>'],
    ['appearance', '<circle cx="12" cy="12" r="9"/><path d="M12 3a9 9 0 0 1 0 18z" fill="currentColor"/>'],
    ['sun', '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M19.1 4.9l-1.4 1.4M6.3 17.7l-1.4 1.4"/>'],
    ['moon', '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>'],
    ['sidebar', '<rect x="3" y="4" width="18" height="16" rx="2.5"/><path d="M9 4v16"/>'],
    ['inspector', '<rect x="3" y="4" width="18" height="16" rx="2.5"/><path d="M15 4v16"/>'],
    ['back', '<path d="m15 18-6-6 6-6"/>'],
    ['chevron', '<path d="m9 6 6 6-6 6"/>'],
    ['doc', '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/>'],
    ['send', '<path d="M21 3 3 10.5l7.5 3L14 21z"/><path d="m10.5 13.5 4-4"/>'],
    // The phone that pairs with this computer (the QR of /pair).
    ['phone', '<rect x="6.5" y="2.5" width="11" height="19" rx="2.5"/><path d="M10.5 5.5h3"/>']
  ];

  // [section key, English label, section icon, items]. An item is
  // ['view', name, key, label, icon, extra] — a view of the dashboard — or
  // ['link', href, key, label, icon, extra] — a page of its own.
  // extra: {badge: id, id: id, hidden: true, action: true, hint: '⌘1'}.
  var SECTIONS = [
    ['sidebar.section_day', 'Day', 'now', [
      ['view', 'now', 'sidebar.now', 'Now', 'now', { badge: 'now-badge' }],
      ['view', 'briefing', 'sidebar.briefing', 'Daily briefing', 'briefing', { hint: '⌘4' }],
      ['link', '/night', 'nav.night', 'The night', 'moon'],
      ['view', 'activity', 'sidebar.activity', 'Activity', 'activity', { hint: '⌘5' }],
      ['view', 'calendar', 'sidebar.calendar', 'Calendar', 'calendar', { hint: '⌘7' }],
      ['view', 'voice', 'sidebar.voice', 'Voice notes', 'mic'],
      ['view', 'approvals', 'sidebar.approvals', 'Approvals', 'approve', { badge: 'approvals-badge' }]
    ]],
    ['sidebar.section_team', 'Team', 'team', [
      ['link', '/chat', 'nav.chat', 'Chat', 'chat'],
      ['view', 'agents', 'sidebar.agents_panel', 'Agent panel', 'agent', { hint: '⇧A' }],
      ['link', '/agents', 'nav.agents', 'Agents', 'sparkle'],
      ['link', '/sessions', 'nav.sessions', 'Sessions', 'sessions'],
      ['link', '/runs', 'nav.runs', 'Runs', 'runs'],
      ['view', 'teams', 'sidebar.teams', 'Teams', 'team', { hint: '⌘8' }],
      ['view', 'tasks', 'sidebar.tasks', 'Tasks', 'tasks', { hint: '⌘9' }],
      ['view', 'orgchart', 'sidebar.orgchart', 'Org chart', 'org', { hint: '⌘0' }],
      ['view', 'hierarchy', 'sidebar.hierarchy', 'Hierarchy', 'tree', { hint: '⌘-' }],
      ['view', 'connections', 'sidebar.connections', 'Connections', 'link'],
      ['view', 'templates', 'sidebar.templates', 'Templates', 'template']
    ]],
    ['sidebar.section_search', 'Search', 'search', [
      ['view', 'files', 'sidebar.files', 'Files', 'folder', { hint: '⌘1' }],
      ['view', 'brain', 'sidebar.brain', 'Brain', 'sparkle', { hint: '⌘3' }],
      ['view', 'graph', 'sidebar.graph', 'Graph', 'graph', { hint: '⌘2' }],
      ['view', 'skills', 'sidebar.skills', 'Skills', 'bolt', { hint: '⌘6' }],
      ['view', 'decisions', 'sidebar.decisions', 'Decisions', 'flag'],
      ['view', 'todos', 'sidebar.code_todos', 'Code TODOs', 'code', { hint: '⌘=' }],
      ['link', '/learning', 'nav.learning', 'Learning', 'book'],
      ['link', '/leads', 'nav.leads', 'Leads', 'card'],
      ['link', '/workflows', 'nav.workflows', 'Workflows', 'sparkle']
    ]],
    ['sidebar.section_boardroom', 'Boardroom', 'landmark', [
      ['link', '/boardroom', 'sidebar.boardroom', 'Boardroom', 'landmark', { badge: 'boardroom-badge' }],
      ['link', '/boardroom/directory', 'sidebar.directory', 'Directory', 'person'],
      ['link', '/boardroom/vault', 'sidebar.vault', 'Vault', 'archive'],
      ['link', '/boardroom/portfolio', 'sidebar.portfolio', 'Portfolio', 'briefcase'],
      ['link', '/boardroom/recap', 'sidebar.daily_recap', 'Daily Recap', 'chart'],
      ['link', '/boardroom/create', 'sidebar.new_ceo', 'New CEO', 'plus', { action: true }]
    ]],
    ['sidebar.section_business', 'Business', 'trend', [
      ['view', 'costs', 'sidebar.costs', 'Costs', 'card'],
      ['view', 'revenue', 'sidebar.revenue', 'Revenue', 'trend'],
      ['view', 'ga', 'sidebar.ga4_traffic', 'GA4 traffic', 'chart'],
      ['view', 'gsc', 'sidebar.gsc', 'Search Console', 'search'],
      ['view', 'github', 'sidebar.github', 'GitHub', 'branch'],
      ['view', 'sentry', 'sidebar.sentry', 'Sentry', 'alert']
    ]],
    ['sidebar.settings', 'Settings', 'gear', [
      ['link', '/setup', 'nav.setup', 'Setup', 'approve'],
      // Pairing a phone used to live only in the palette (⌘K) and in the
      // settings page: a page nobody opens is a page nobody uses. It has a
      // door of its own now, one click away, in the sidebar of every page.
      ['link', '/pair', 'nav.pair', 'Pair phone (QR)', 'phone'],
      // The cockpit of the phone (task #292): the same machine, seen from
      // a thumb. It stands on its own, so it is a door of its own.
      ['link', '/mobile', 'nav.mobile', 'Mobile companion', 'phone'],
      ['link', '/ai', 'nav.connect_ai', 'Connect AI', 'sparkle'],
      ['link', '/connectors', 'nav.connectors', 'Connectors', 'plug'],
      ['link', '/channels', 'nav.channels', 'Channels', 'send'],
      ['link', '/servers', 'nav.servers', 'Servers', 'server'],
      ['link', '/credentials', 'nav.credentials', 'Credentials', 'key'],
      ['link', '/media', 'nav.media', 'Media', 'photo'],
      ['link', '/browser', 'nav.browser', 'Browser', 'globe', { id: 'nav-browser', hidden: true }],
      ['link', '/jobs', 'nav.jobs', 'Jobs', 'gear']
    ]]
  ];

  // Pages that are not part of the app window stand on their own: the
  // setup wizard, the tour, device pairing, and the in-app browser (its tabs
  // are native views laid out against the window edges).
  var STANDALONE = ['/wizard', '/tour', '/pair', '/browser', '/mobile'];

  // Two names for the same door: the server answers "/settings" and
  // "/setup" with the same page, and the nav calls that group "Settings".
  // The alias is declared here so the entry of the page is the one that is
  // marked as open, whichever of the two names the person arrived with.
  var PAGE_ALIASES = { '/settings': '/setup' };

  function esc(s) {
    return String(s).replace(/[&<>"]/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
    });
  }

  function icon(name) {
    return '<svg class="cl-icon" aria-hidden="true"><use href="#i-' + name + '"/></svg>';
  }

  function addSprite() {
    if (document.getElementById('cl-sprite')) return;
    var svg = '<svg id="cl-sprite" class="cl-sprite" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">' +
      SPRITE.map(function (s) {
        return '<symbol id="i-' + s[0] + '" viewBox="0 0 24 24">' + s[1] + '</symbol>';
      }).join('') + '</svg>';
    document.body.insertAdjacentHTML('afterbegin', svg);
  }

  // ── "Actualizar ahora": there is new code on disk ─────────────────────
  // The server knows the commit it booted from and the commit that is on
  // disk right now. When they differ, the code running is old: this pill
  // offers the restart that picks the new code up (the server replaces
  // itself with a fresh process). It sits in the head of the nav bar, on
  // every page, and stays hidden until there is something to update.
  var UPDATE_POLL_MS = 30000;   // how often the server is asked
  var UPDATE_WAIT_MS = 400;     // how often the restart is waited for
  var UPDATE_TRIES = 150;       // ~1 minute before giving up and reloading

  function updatePillHtml() {
    return '<button class="update-pill" id="update-pill" type="button" hidden' +
      ' title="Update now" aria-label="Update now"' +
      ' data-i18n-title="common.update_now" data-i18n-label="common.update_now">' +
      icon('runs') + '<span class="update-pill-text" data-i18n="common.update_now">Update now</span>' +
      '</button>';
  }

  function updatePill() {
    return document.getElementById('update-pill');
  }

  // The words of a button: the dictionary of the app when it has arrived,
  // the sentence written here when it has not (so a button never keeps a
  // word that says something else).
  function say(el, key, fallback) {
    if (!el) return;
    if (window._i18n && window._i18n.t) {
      try {
        var text = window._i18n.t(key);
        // A dictionary that has not arrived yet answers with the key: keep
        // the word that is already on the button instead.
        if (text && text !== key) { el.textContent = text; return; }
      } catch (e) { /* keep the text */ }
    }
    if (fallback) el.textContent = fallback;
  }

  function csrfToken() {
    var m = document.cookie.match(/(?:^|;\s*)ops_csrf=([^;]+)/);
    if (!m) return '';
    try { return decodeURIComponent(m[1]); } catch (e) { return m[1]; }
  }

  // The body of an answer, read without ever throwing. A body that is not
  // JSON (the error page of a proxy, for example) is not a crash: it is
  // simply no data, and the caller decides what to say about it.
  function readJson(res) {
    return res.text().then(function (txt) {
      if (!txt) return null;
      try { return JSON.parse(txt); } catch (e) { return null; }
    }, function () { return null; });
  }

  function showUpdatePill(show) {
    var pill = updatePill();
    if (pill) pill.hidden = !show;
  }

  // A poll that runs in the background: it asks every 30 seconds and it
  // says nothing when it fails (there is nothing to click and the pages
  // that need the server say so themselves). What it must never do is
  // throw: the pill keeps what it had and the next poll asks again.
  function checkForUpdate() {
    if (!updatePill()) return;
    fetch('/api/system/update-status', { credentials: 'same-origin' })
      .then(function (r) { return r.ok ? readJson(r) : null; })
      .then(function (s) {
        if (!s) return;
        showUpdatePill(!!(s.update_available && s.can_reload));
      })
      .catch(function () { /* the server is busy or gone: ask again later */ });
  }

  function reloadNow() {
    var pill = updatePill();
    if (!pill || pill.disabled) return;
    pill.disabled = true;
    say(pill.querySelector('.update-pill-text'), 'common.updating');
    var headers = { 'Content-Type': 'application/json' };
    var token = csrfToken();
    if (token) headers['X-CSRF-Token'] = token;
    fetch('/api/system/reload', {
      method: 'POST',
      credentials: 'same-origin',
      headers: headers,
      body: '{}'
    }).then(function (r) {
      if (!r.ok) throw new Error('the server refused the restart');
      return readJson(r);
    }).then(function () {
      waitForRestart();
    }).catch(function () {
      // The restart did not happen: the pill says so (it is on screen) and
      // it is usable again, so the person can try once more.
      pill.disabled = false;
      say(pill.querySelector('.update-pill-text'), 'common.update_failed', 'The update could not be started');
    });
  }

  // The server replaces itself: the socket dies and comes back. Wait for
  // the new process to answer (the old one still answers for a moment),
  // and then reload the page, so the browser runs the new code too.
  function waitForRestart() {
    var tries = 0;
    var timer = setInterval(function () {
      tries += 1;
      fetch('/api/health', { credentials: 'same-origin' })
        .then(function (r) { return r.ok ? readJson(r) : null; })
        .then(function (h) {
          if (!h) return;   // still restarting
          return fetch('/api/system/update-status', { credentials: 'same-origin' })
            .then(function (r) { return r.ok ? readJson(r) : null; })
            .then(function (s) {
              if (s && s.update_available) return;   // the old process is still up
              clearInterval(timer);
              window.location.reload();
            });
        })
        .catch(function () { /* down: keep waiting (the page reloads anyway) */ });
      if (tries > UPDATE_TRIES) {
        clearInterval(timer);
        window.location.reload();
      }
    }, UPDATE_WAIT_MS);
  }

  function initUpdatePill() {
    var pill = updatePill();
    if (!pill) return;
    pill.addEventListener('click', reloadNow);
    checkForUpdate();
    setInterval(checkForUpdate, UPDATE_POLL_MS);
    window.addEventListener('focus', checkForUpdate);
  }

  // ── The command palette (⌘K / Ctrl+K) ─────────────────────────────────
  // A Raycast-style palette over the whole app: the shortcut opens it, the
  // letters typed filter it, the arrow keys walk the results, Enter opens
  // one and Escape closes it.
  //
  // It knows the main views of the app, the actions that are worth one
  // keystroke and — from two letters on — everything that says what was
  // typed: the chats, the skills, the TaskFlows and the connectors. Those
  // come from one place, the search of the app (GET /api/search, task
  // #278), so the palette and the API can never tell two different
  // stories about what the app holds.
  //
  // It lives in this file, the one every page of the app window loads, so
  // the shortcut is the same everywhere; the words come from the shared
  // dictionary (command_palette.*), so it speaks the language of the person.
  var CMDK = {
    open: false,
    query: '',
    items: [],
    selected: 0,
    results: [],        // what the last search of the app answered
    timer: null,
    seq: 0,
    pending: null,     // the action that waits for a second Enter
    lastFocus: null
  };

  // The commands of the palette. group: the list it belongs to; words: what
  // the search matches besides the label; href: the page it opens; action:
  // what it does instead of opening a page.
  //
  // Every command says in one line what it is: desc is the key of that line
  // in the shared dictionary (the language of the person) and descText the
  // English that stands under the label until the dictionary has arrived.
  // The line is part of what the search matches too, so a word of it finds
  // the command in the language of the person.
  //
  // The words of every command are written in the two languages of the app:
  // the person types "presupuesto" or "budget", "navegador" or "browser",
  // and the same door opens either way. The aliases live here, in the code,
  // because the word the person remembers is not always the word of the
  // dictionary — and a word that finds nothing is a word that is lost.
  //
  // The browser is in the list even when the desktop app is not there: the
  // page says what is missing and opens the web all the same.
  var CMDK_COMMANDS = [
    { group: 'views', icon: 'chat', key: 'command_palette.view_chat', label: 'Chat', desc: 'command_palette.desc_chat', descText: 'The conversations with the agents.', words: 'chat conversations chats conversacion conversaciones', href: '/chat' },
    { group: 'views', icon: 'sessions', key: 'command_palette.view_sessions', label: 'Sessions & Handover', desc: 'command_palette.desc_sessions', descText: 'The sessions of the agents, each one on its own, and the handover it leaves.', words: 'sessions session handover hand-off traspaso relevo entrega entregas', href: '/sessions' },
    { group: 'views', icon: 'calendar', key: 'command_palette.view_jobs', label: 'Jobs & Morning Summary', desc: 'command_palette.desc_jobs', descText: 'The jobs of the agents and the summary of the morning.', words: 'jobs job morning summary resumen presupuesto budget morning', href: '/jobs' },
    { group: 'views', icon: 'book', key: 'command_palette.view_learning', label: 'Self-Measured Learning', desc: 'command_palette.desc_learning', descText: 'What the agents have learned, and how well they are learning it.', words: 'learning learn self-measured measured aprendizaje aprender formacion medido', href: '/learning' },
    { group: 'views', icon: 'moon', key: 'command_palette.view_night', label: 'The night', desc: 'command_palette.desc_night', descText: 'What the loop did while you were asleep.', words: 'night report overnight dormir noche', href: '/night' },
    { group: 'views', icon: 'card', key: 'command_palette.view_leads', label: 'Mini-CRM & Leads', desc: 'command_palette.desc_leads', descText: 'The list of prospects and clients: the mini-CRM.', words: 'leads lead prospects crm pipeline clientes contactos mini-crm', href: '/leads' },
    { group: 'views', icon: 'sparkle', key: 'command_palette.view_workflows', label: '20 Business Workflows', desc: 'command_palette.desc_workflows', descText: 'Business agents that are ready to use.', words: 'workflows workflow business agents sales catalog prompts flujos flujo negocio', href: '/workflows' },
    { group: 'views', icon: 'globe', key: 'command_palette.view_browser', label: 'Smart Browser', desc: 'command_palette.desc_browser', descText: 'The web, inside the app.', words: 'browser web internet tabs url smart navegador navegacion', href: '/browser' },
    { group: 'views', icon: 'agent', key: 'command_palette.view_agents', label: 'Agents', desc: 'command_palette.desc_agents', descText: 'The team of agents.', words: 'agents team roster agentes equipo', href: '/agents' },
    { group: 'views', icon: 'landmark', key: 'command_palette.view_boardroom', label: 'Boardroom', desc: 'command_palette.desc_boardroom', descText: 'The council of the company.', words: 'boardroom council ceo company consejo', href: '/boardroom' },
    { group: 'views', icon: 'folder', key: 'command_palette.view_projects', label: 'Projects', desc: 'command_palette.desc_projects', descText: 'The dashboard of the company.', words: 'projects dashboard', href: '/' },
    { group: 'views', icon: 'sparkle', key: 'command_palette.view_wizard', label: 'Setup wizard', desc: 'command_palette.desc_wizard', descText: 'The install, step by step.', words: 'wizard setup start', href: '/wizard' },
    { group: 'views', icon: 'gear', key: 'command_palette.view_settings', label: 'Settings', desc: 'command_palette.desc_settings', descText: 'The connections, the models and the look.', words: 'settings setup configuration', href: '/setup' },
    { group: 'actions', icon: 'plus', key: 'command_palette.action_new_chat', label: 'New chat', desc: 'command_palette.desc_new_chat', descText: 'Start a new conversation.', words: 'new chat nuevo nueva', href: '/chat' },
    { group: 'actions', icon: 'link', key: 'command_palette.action_pair_phone', label: 'Pair a phone', desc: 'command_palette.desc_pair_phone', descText: 'The QR code the app scans to reach this computer.', words: 'pair phone qr code emparejar movil telefono', href: '/pair' },
    { group: 'actions', icon: 'sessions', key: 'command_palette.action_close_idle', label: 'Close idle sessions', desc: 'command_palette.desc_close_idle', descText: 'Close the sessions that wait for a person.', words: 'close idle sessions cerrar inactivas', action: 'closeIdle', confirm: true },
    { group: 'actions', icon: 'search', key: 'command_palette.action_search_chats', label: 'Search chats', desc: 'command_palette.desc_search_chats', descText: 'Look for a conversation.', words: 'search chats conversations buscar', href: '/chat?search=1' },
    { group: 'actions', icon: 'sun', key: 'command_palette.action_theme_light', label: 'Theme: Light', desc: 'command_palette.desc_theme_light', descText: 'The light look of the app.', words: 'theme light appearance claro', action: 'theme:light' },
    { group: 'actions', icon: 'moon', key: 'command_palette.action_theme_dark', label: 'Theme: Dark', desc: 'command_palette.desc_theme_dark', descText: 'The dark look of the app.', words: 'theme dark appearance oscuro', action: 'theme:dark' },
    { group: 'actions', icon: 'appearance', key: 'command_palette.action_theme_system', label: 'Theme: System', desc: 'command_palette.desc_theme_system', descText: 'Let the system pick the look.', words: 'theme system auto automatico', action: 'theme:system' },
    { group: 'actions', icon: 'key', key: 'command_palette.action_shortcuts', label: 'Keyboard shortcuts', desc: 'command_palette.desc_shortcuts', descText: 'The list of the keyboard shortcuts.', words: 'keyboard shortcuts keys help', action: 'shortcuts' }
  ];

  // The words of the palette, in the language of the person. The dictionary
  // may not have arrived yet (it comes over the network): the English word
  // that is already written in the code stands until it does.
  function phrase(key, fallback, vars) {
    if (window._i18n && window._i18n.t) {
      try {
        var text = window._i18n.t(key, vars);
        if (text && text !== key) return text;
      } catch (e) { /* the dictionary is not here yet */ }
    }
    return fallback;
  }

  function shortcut() {
    var mac = /Mac|iPhone|iPad|iPod/.test(navigator.platform || navigator.userAgent || '');
    return mac ? '⌘K' : 'Ctrl+K';
  }

  // "Aprendizaje" and "aprendizaje" are the same word to the person.
  function fold(text) {
    var s = String(text == null ? '' : text).toLowerCase();
    if (s.normalize) s = s.normalize('NFD').replace(/[\u0300-\u036f]/g, '');
    return s;
  }

  function groupLabel(group) {
    if (group === 'views') return phrase('command_palette.views', 'Views');
    if (group === 'actions') return phrase('command_palette.actions', 'Actions');
    if (group === 'skills') return phrase('command_palette.skills', 'Skills');
    if (group === 'taskflows') return phrase('command_palette.taskflows', 'TaskFlows');
    if (group === 'connectors') return phrase('command_palette.connectors', 'Connectors');
    // The documents of the brain (task #289): the notes of the vault and
    // the pages the connectors have synced.
    if (group === 'documents') return phrase('command_palette.documents', 'Documents');
    return phrase('command_palette.chats', 'Chats');
  }

  function commandItems() {
    var out = [];
    CMDK_COMMANDS.forEach(function (c) {
      var label = phrase(c.key, c.label);
      // The line under the label: the word of the dictionary, or the
      // English that stands until the dictionary has arrived.
      var desc = c.desc ? phrase(c.desc, c.descText || '') : '';
      out.push({
        group: c.group,
        icon: c.icon,
        key: c.key,
        label: label,
        desc: desc,
        // The line is part of what the search matches: the person who
        // writes a word of it finds the command, in their own language.
        words: fold(label + ' ' + c.words + ' ' + c.label + ' ' + desc),
        href: c.href,
        action: c.action,
        confirm: !!c.confirm
      });
    });
    return out;
  }

  // The commands that answer what was typed. They are known by the page
  // itself (they are in the code), so they are here without asking
  // anybody; the rest of the app comes from the server (see searchGlobal).
  function filteredItems() {
    var q = fold(CMDK.query.trim());
    var base = commandItems();
    if (!q) return base;
    return base.filter(function (item) {
      return item.words.indexOf(q) !== -1;
    });
  }

  // The groups of the answer of the search, in the order they are drawn,
  // and the icon of each one.
  var CMDK_GROUPS = [
    { key: 'chats', icon: 'chat' },
    { key: 'skills', icon: 'bolt' },
    { key: 'taskflows', icon: 'sparkle' },
    { key: 'connectors', icon: 'plug' },
    { key: 'documents', icon: 'book' }
  ];

  // The answer of the search, as the rows of the palette: one group of the
  // answer becomes one group of rows, and every row knows the page it
  // opens (the URL the API answered with).
  function searchItems(groups) {
    var out = [];
    CMDK_GROUPS.forEach(function (group) {
      var rows = groups[group.key] || [];
      rows.forEach(function (row) {
        if (!row) return;
        var title = String(row.title || '');
        var subtitle = String(row.subtitle || '');
        if (!title && !subtitle) return;
        out.push({
          group: group.key,
          icon: group.icon,
          label: title || subtitle,
          desc: subtitle,
          words: fold(title + ' ' + subtitle + ' ' + String(row.id || '')),
          href: String(row.url || '')
        });
      });
    });
    return out;
  }

  // The one search of the app (task #278): the chats, the skills, the
  // TaskFlows and the connectors that say what was typed. Two letters are
  // enough to ask: one letter would ask the server for everything.
  function searchGlobal() {
    var q = CMDK.query.trim();
    // The number of the search goes up even when the word is too short:
    // an answer that is already on its way belongs to an older word, and
    // it must not land on the screen of the new one.
    var seq = ++CMDK.seq;
    if (q.length < 2) { CMDK.results = []; cmdkRender(); return; }
    cmdkStatus(phrase('command_palette.searching', 'Searching…'), false);
    fetch('/api/search?q=' + encodeURIComponent(q) + '&limit=8',
      { credentials: 'same-origin' })
      .then(function (r) { return r.ok ? readJson(r) : null; })
      .then(function (data) {
        if (seq !== CMDK.seq) return;   // a newer search has the answer
        if (!data || !data.groups) {
          // The server did not answer: the palette says so instead of
          // showing "nothing found" as if nothing existed.
          cmdkStatus(phrase('command_palette.search_failed',
            'The search could not be completed'), true);
          return;
        }
        CMDK.results = searchItems(data.groups);
        cmdkStatus('', false);
        cmdkRender();
      })
      .catch(function () {
        if (seq !== CMDK.seq) return;
        cmdkStatus(phrase('command_palette.search_failed',
          'The search could not be completed'), true);
      });
  }

  function cmdkRender() {
    var list = document.getElementById('cmdk-list');
    if (!list) return;
    var items = filteredItems().concat(CMDK.results);
    CMDK.items = items;
    if (CMDK.selected >= items.length) CMDK.selected = Math.max(0, items.length - 1);
    if (!items.length) {
      list.innerHTML = '<li class="cmdk-empty">' + esc(phrase('command_palette.empty', 'Nothing found')) + '</li>';
      return;
    }
    var html = '';
    var group = null;
    items.forEach(function (item, i) {
      if (item.group !== group) {
        group = item.group;
        html += '<li class="cmdk-group" role="presentation">' + esc(groupLabel(group)) + '</li>';
      }
      var active = i === CMDK.selected;
      html += '<li class="cmdk-item' + (active ? ' is-active' : '') + '" role="option"' +
        ' id="cmdk-item-' + i + '" aria-selected="' + (active ? 'true' : 'false') + '" data-i="' + i + '">' +
        icon(item.icon) +
        '<span class="cmdk-item-text">' +
        '<span class="cmdk-item-label">' + esc(item.label) + '</span>' +
        (item.desc ? '<span class="cmdk-item-desc">' + esc(item.desc) + '</span>' : '') +
        '</span>' +
        (item.hint ? '<span class="cmdk-item-hint">' + esc(item.hint) + '</span>' : '') +
        '</li>';
    });
    list.innerHTML = html;
    var row = list.querySelector('.cmdk-item.is-active');
    if (!row) return;
    row.scrollIntoView({ block: 'nearest' });
    var input = document.getElementById('cmdk-input');
    if (input) input.setAttribute('aria-activedescendant', row.id);
  }

  // The highlight moves without rebuilding the list: the list the person
  // is looking at does not blink under the pointer.
  function cmdkSelect(i) {
    CMDK.selected = i;
    var list = document.getElementById('cmdk-list');
    if (!list) return;
    var rows = list.querySelectorAll('.cmdk-item');
    for (var k = 0; k < rows.length; k++) {
      var on = k === i;
      rows[k].classList.toggle('is-active', on);
      rows[k].setAttribute('aria-selected', on ? 'true' : 'false');
    }
    var row = list.querySelector('.cmdk-item.is-active');
    if (!row) return;
    row.scrollIntoView({ block: 'nearest' });
    var input = document.getElementById('cmdk-input');
    if (input) input.setAttribute('aria-activedescendant', row.id);
  }

  function cmdkMove(step) {
    if (!CMDK.items.length) return;
    // A question that is waiting for an answer is dropped when the person
    // walks to another result.
    CMDK.pending = null;
    cmdkStatus('', false);
    cmdkSelect(Math.min(Math.max(CMDK.selected + step, 0), CMDK.items.length - 1));
  }

  function cmdkStatus(text, isError) {
    var el = document.getElementById('cmdk-status');
    if (!el) return;
    el.textContent = text || '';
    el.classList.toggle('is-error', !!isError);
    el.hidden = !text;
  }

  // The action that closes the idle sessions is the one that ends work, so
  // it asks first: the second Enter confirms it.
  function cmdkRunSelected() {
    var item = CMDK.items[CMDK.selected];
    if (!item) return;
    if (item.action === 'shortcuts') {
      // The sheet of shortcuts lives in the page that has one (the chat):
      // the palette asks for it and the page opens it.
      cmdkClose();
      try { window.dispatchEvent(new CustomEvent('cl:shortcuts')); }
      catch (e) { /* a page without the sheet */ }
      return;
    }
    if (item.action === 'closeIdle') {
      if (CMDK.pending !== item.key) {
        CMDK.pending = item.key;
        cmdkStatus(phrase('command_palette.confirm_close_idle',
          'Close every session that is waiting for a human?'), false);
        return;
      }
      CMDK.pending = null;
      cmdkCloseIdle();
      return;
    }
    // The theme: the appearance changes under the finger, without a reload.
    if (item.action && item.action.indexOf('theme:') === 0) {
      cmdkClose();
      setTheme(item.action.slice(6));
      return;
    }
    cmdkClose();
    cmdkGo(item);
  }

  function cmdkGo(item) {
    if (!item || !item.href) return;
    // The dashboard is already open: change the view in place instead of
    // loading the whole app again.
    if (item.href === '/' && typeof window.setView === 'function') {
      window.setView('files');
      return;
    }
    window.location.href = item.href;
  }

  function cmdkCloseIdle() {
    var headers = { 'Content-Type': 'application/json' };
    var token = csrfToken();
    if (token) headers['X-CSRF-Token'] = token;
    fetch('/api/sessions/close-idle', {
      method: 'POST',
      credentials: 'same-origin',
      headers: headers,
      body: '{}'
    }).then(function (r) {
      return readJson(r).then(function (data) { return { ok: r.ok, data: data }; });
    }).then(function (res) {
      if (!res.ok) throw new Error('the server refused');
      var n = res.data && typeof res.data.closed === 'number' ? res.data.closed : 0;
      var msg = n
        ? phrase('command_palette.closed_sessions', n + ' idle sessions closed', { n: n })
        : phrase('command_palette.no_idle_sessions', 'There was no idle session to close');
      cmdkStatus(msg, false);
      if (window.notify) window.notify(msg);
    }).catch(function () {
      var msg = phrase('command_palette.close_idle_failed', 'The idle sessions could not be closed');
      cmdkStatus(msg, true);
      if (window.notifyError) window.notifyError(msg);
    });
  }

  function cmdkOnKey(e) {
    if (e.key === 'ArrowDown') { e.preventDefault(); e.stopImmediatePropagation(); cmdkMove(1); return; }
    if (e.key === 'ArrowUp') { e.preventDefault(); e.stopImmediatePropagation(); cmdkMove(-1); return; }
    if (e.key === 'Enter') { e.preventDefault(); e.stopImmediatePropagation(); cmdkRunSelected(); return; }
    if (e.key === 'Escape') { e.preventDefault(); e.stopImmediatePropagation(); cmdkClose(); return; }
    if (e.key === 'Tab') e.preventDefault();   // the keyboard stays in the search box
  }

  // The palette is built the first time it is opened: a page that is never
  // asked for it carries nothing.
  function cmdkBuild() {
    var box = document.getElementById('cmdk');
    if (box) return box;
    if (!document.body) return null;
    box = document.createElement('div');
    box.id = 'cmdk';
    box.className = 'cmdk';
    box.hidden = true;
    box.innerHTML =
      '<div class="cmdk-box" role="dialog" aria-modal="true" aria-label="Command palette"' +
      ' data-i18n-label="command_palette.open">' +
      '<div class="cmdk-head">' +
      icon('search') +
      '<input class="cmdk-input" id="cmdk-input" type="text" autocomplete="off" spellcheck="false"' +
      ' placeholder="Search chats, skills, workflows, connectors and documents..." aria-label="Command palette"' +
      ' data-i18n-ph="command_palette.placeholder" data-i18n-label="command_palette.placeholder" />' +
      '<kbd class="cmdk-kbd">' + esc(shortcut()) + '</kbd>' +
      '</div>' +
      '<ul class="cmdk-list" id="cmdk-list" role="listbox"></ul>' +
      '<div class="cmdk-status" id="cmdk-status" hidden></div>' +
      '<div class="cmdk-foot">' +
      '<span><kbd>↑</kbd> <kbd>↓</kbd> <span data-i18n="command_palette.hint_navigate">navigate</span></span>' +
      '<span><kbd>↵</kbd> <span data-i18n="command_palette.hint_open">open</span></span>' +
      '<span><kbd>esc</kbd> <span data-i18n="command_palette.hint_close">close</span></span>' +
      '</div>' +
      '</div>';
    document.body.appendChild(box);

    var input = document.getElementById('cmdk-input');
    input.addEventListener('input', function () {
      CMDK.query = input.value;
      CMDK.selected = 0;
      CMDK.pending = null;
      cmdkStatus('', false);
      // Fewer than two letters ask the server for nothing.
      if (input.value.trim().length < 2) CMDK.results = [];
      cmdkRender();
      if (CMDK.timer) clearTimeout(CMDK.timer);
      // The wait of the debounce: the server is asked once the person
      // stops typing, not on every letter.
      CMDK.timer = setTimeout(searchGlobal, 200);
    });
    input.addEventListener('keydown', cmdkOnKey);

    var list = document.getElementById('cmdk-list');
    list.addEventListener('click', function (e) {
      var row = e.target.closest ? e.target.closest('.cmdk-item') : null;
      if (!row) return;
      CMDK.selected = parseInt(row.getAttribute('data-i'), 10) || 0;
      cmdkRunSelected();
    });
    list.addEventListener('mousemove', function (e) {
      var row = e.target.closest ? e.target.closest('.cmdk-item') : null;
      if (!row) return;
      var i = parseInt(row.getAttribute('data-i'), 10);
      if (i === CMDK.selected) return;
      cmdkSelect(i);
    });

    // A click outside the box closes the palette, like every other modal.
    box.addEventListener('click', function (e) {
      if (e.target === box) cmdkClose();
    });

    if (window._i18n && window._i18n.apply) {
      try { window._i18n.apply(box); } catch (e) { /* the words stay in English */ }
    }
    if (window._i18n && window._i18n.onLocaleChange) {
      window._i18n.onLocaleChange(function () {
        var b = document.getElementById('cmdk');
        if (!b) return;
        try { window._i18n.apply(b); } catch (e) { /* the words stay as they are */ }
        if (CMDK.open) cmdkRender();
      });
    }
    return box;
  }

  function cmdkOpen() {
    var box = cmdkBuild();
    if (!box) return;
    CMDK.lastFocus = document.activeElement;
    CMDK.open = true;
    CMDK.query = '';
    CMDK.results = [];
    CMDK.selected = 0;
    CMDK.pending = null;
    var input = document.getElementById('cmdk-input');
    input.value = '';
    cmdkStatus('', false);
    box.hidden = false;
    cmdkRender();
    input.focus();
  }

  function cmdkClose() {
    var box = document.getElementById('cmdk');
    if (box) box.hidden = true;
    CMDK.open = false;
    CMDK.pending = null;
    if (CMDK.lastFocus && CMDK.lastFocus.focus) {
      try { CMDK.lastFocus.focus(); } catch (e) { /* the page took it back */ }
    }
    CMDK.lastFocus = null;
  }

  function cmdkToggle() {
    if (CMDK.open) cmdkClose(); else cmdkOpen();
  }

  function initCommandPalette() {
    // The shortcut works everywhere, even with the cursor in a text box:
    // that is how a palette is meant to be used.
    document.addEventListener('keydown', function (e) {
      if (!(e.metaKey || e.ctrlKey) || e.altKey) return;
      if (String(e.key).toLowerCase() !== 'k') return;
      e.preventDefault();
      e.stopImmediatePropagation();
      cmdkToggle();
    });
    var trigger = document.getElementById('cmdk-trigger');
    if (trigger) trigger.addEventListener('click', cmdkToggle);
  }

  // The discreet button that opens the palette, in the head of the nav:
  // the one piece of chrome every page of the app window has.
  function cmdkTriggerHtml() {
    return '<button class="cmdk-trigger" id="cmdk-trigger" type="button"' +
      ' title="Command palette" aria-label="Command palette"' +
      ' data-i18n-title="command_palette.open" data-i18n-label="command_palette.open">' +
      icon('search') + '<kbd class="cmdk-trigger-key">' + esc(shortcut()) + '</kbd>' +
      '</button>';
  }

  // ── The theme: light, dark or system ───────────────────────────────────
  // The choice itself lives in appearance.js: it is applied before the
  // page paints, so the page never flashes the other appearance. Here it
  // is a discreet button in the head of the nav and three entries in the
  // ⌘K palette — the appearance changes under the finger, without a
  // reload and without losing the state of the page.
  function themeChoice() {
    if (window.clAppearance && window.clAppearance.get) return window.clAppearance.get();
    return 'system';
  }

  function themeName(choice) {
    if (choice === 'light') return phrase('common.theme_light', 'Light');
    if (choice === 'dark') return phrase('common.theme_dark', 'Dark');
    return phrase('common.theme_system', 'System');
  }

  // "Theme: Dark". The dictionary may not have arrived yet: the English
  // word that is already written in the code stands until it does.
  function themeTitle(choice) {
    var name = themeName(choice);
    return phrase('common.theme_title', 'Theme: ' + name, { theme: name });
  }

  // The sun, the moon, or the half circle of "the system decides".
  function themeIcon(choice) {
    if (choice === 'light') return icon('sun');
    if (choice === 'dark') return icon('moon');
    return icon('appearance');
  }

  // The button shows the door the app is in.
  function paintThemeButton() {
    var btn = document.getElementById('theme-switch');
    if (!btn) return;
    var choice = themeChoice();
    btn.innerHTML = themeIcon(choice);
    var label = themeTitle(choice);
    btn.setAttribute('title', label);
    btn.setAttribute('aria-label', label);
  }

  // Open one of the three doors.
  function setTheme(choice) {
    if (window.clAppearance && window.clAppearance.set) window.clAppearance.set(choice);
    paintThemeButton();
    if (window.notify) window.notify(themeTitle(choice));
  }

  // The next door: light → dark → system → light.
  function cycleTheme() {
    if (window.clAppearance && window.clAppearance.cycle) window.clAppearance.cycle();
    else setTheme(themeChoice() === 'light' ? 'dark' : 'light');
    paintThemeButton();
  }

  // The discreet button of the theme, in the head of the nav: it is drawn
  // without a word of text, the icon says which door the app is in.
  function themeButtonHtml() {
    return '<button class="activity-bar-theme" id="theme-switch" type="button"></button>';
  }

  // The words of the button follow the language of the person. The
  // dictionary arrives over the network, so it is asked for when it is
  // there.
  function paintThemeWords() {
    if (window._i18n && window._i18n.onLocaleChange) {
      window._i18n.onLocaleChange(paintThemeButton);
      if (window._i18n.ready) {
        try { window._i18n.ready().then(paintThemeButton, function () { /* no dictionary */ }); }
        catch (e) { /* no dictionary */ }
      }
      return;
    }
    // The dictionary has not arrived yet: ask again when the page is
    // ready (i18n.js is loaded with defer).
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', paintThemeWords);
    }
  }

  function initTheme() {
    var btn = document.getElementById('theme-switch');
    if (btn) btn.addEventListener('click', cycleTheme);
    paintThemeButton();
    paintThemeWords();
    if (window.clAppearance && window.clAppearance.onChange) {
      window.clAppearance.onChange(paintThemeButton);
    }
  }

  function item(it, onDashboard) {
    var kind = it[0], target = it[1], key = it[2], label = it[3], ic = it[4], x = it[5] || {};
    var tail = x.badge
      ? ' <span id="' + x.badge + '" class="item-hint nav-badge"></span>'
      : ' <span class="item-hint">' + esc(x.hint || '') + '</span>';
    var text = icon(ic) + '<span class="nav-text" data-i18n="' + key + '">' + esc(label) + '</span>' + tail;
    var attrs = (x.id ? ' id="' + x.id + '"' : '') + (x.hidden ? ' hidden' : '');
    if (kind === 'view' && onDashboard) {
      return '<button data-view="' + target + '"' + attrs + '>' + text + '</button>';
    }
    var href = kind === 'view' ? '/?view=' + target : target;
    var cls = 'nav-link' + (x.action ? ' nav-link--action' : '');
    return '<a class="' + cls + '" href="' + href + '" data-nav-path="' + (kind === 'view' ? '' : target) + '"' + attrs + '>' + text + '</a>';
  }

  function render(aside, onDashboard) {
    var html = '<div class="activity-bar-head">' +
      updatePillHtml() +
      cmdkTriggerHtml() +
      themeButtonHtml() +
      '<button class="activity-bar-pin" id="activity-bar-pin" title="Pin / unpin the activity bar"' +
      ' data-i18n-title="common.pin_activity_bar" aria-label="Pin / unpin the activity bar"' +
      ' data-i18n-label="common.pin_activity_bar">' + icon('sidebar') + '</button></div>';
    SECTIONS.forEach(function (s) {
      html += '<div class="nav-section"><div class="nav-section-label">' + icon(s[2]) +
        '<span data-i18n="' + s[0] + '">' + esc(s[1]) + '</span></div><div class="nav-section-items">' +
        s[3].map(function (it) { return item(it, onDashboard); }).join('') + '</div></div>';
    });
    html += '<div class="spacer"></div>';
    if (onDashboard) html += '<button id="install-btn" class="activity-bar-tool" hidden title="Install as app">i</button>';
    html += '<button id="theme-toggle" class="activity-bar-tool" title="Toggle theme (Ctrl/Cmd+J)" aria-label="Toggle theme"' +
      ' data-i18n-title="common.toggle_theme" data-i18n-label="common.toggle_theme">' + icon('appearance') + '</button>';
    aside.innerHTML = html;
  }

  function pinned() {
    try { return localStorage.getItem('ops-bar-pinned') !== '0'; } catch (e) { return true; }
  }

  // A narrow window (a phone, a window dragged thin) shows the rail even when
  // the sidebar is pinned: a pinned sidebar of 212 px left the page 178 px of
  // a 390 px screen. The choice is kept, and it comes back when the window is
  // wide again.
  var NARROW = '(max-width: 720px)';
  function shownPinned() {
    var narrow = false;
    try { narrow = window.matchMedia(NARROW).matches; } catch (e) { /* no media queries: wide */ }
    return pinned() && !narrow;
  }

  function markActivePage(aside) {
    var path = window.location.pathname.replace(/\/+$/, '') || '/';
    // The name the person arrived with is the door it opens: "/settings"
    // and "/setup" are the same page.
    path = PAGE_ALIASES[path] || path;
    var best = null;
    aside.querySelectorAll('a[data-nav-path]').forEach(function (a) {
      var p = a.getAttribute('data-nav-path');
      if (!p) return;
      // The longest path that contains this page wins: /boardroom/vault
      // marks Vault, a thread under /boardroom marks Boardroom.
      if ((path === p || path.indexOf(p + '/') === 0) && (!best || p.length > best.getAttribute('data-nav-path').length)) best = a;
    });
    if (best) best.classList.add('active');
  }

  function showBrowserEntry() {
    var el = document.getElementById('nav-browser');
    if (!el || !window.__TAURI_INTERNALS__) return;
    el.hidden = false;
    // Only macOS has the in-app browser: hide the entry when the server says
    // no. If the server does not answer, the entry stays (the safe way):
    // a probe in the background never shows an error of its own.
    fetch('/api/platform', { credentials: 'same-origin' })
      .then(function (r) { return r.ok ? readJson(r) : null; })
      .then(function (p) {
        if (p && p.browser && p.browser.available === false) el.hidden = true;
      })
      .catch(function () { /* the server did not answer: the entry stays */ });
  }

  function init() {
    var path = window.location.pathname;
    if (STANDALONE.some(function (p) { return path === p || path.indexOf(p + '/') === 0; })) return;
    addSprite();
    var aside = document.getElementById('activity-bar');
    var onDashboard = !!aside;  // index.html ships the empty <aside>
    if (!aside) {
      aside = document.createElement('aside');
      aside.className = 'activity-bar app-nav';
      aside.id = 'activity-bar';
      aside.setAttribute('aria-label', 'ConductLoop');
      document.body.insertBefore(aside, document.body.firstChild);
    }
    render(aside, onDashboard);
    aside.classList.toggle('pinned', shownPinned());
    initUpdatePill();   // the "Actualizar ahora" pill, on every page
    initCommandPalette();   // the ⌘K palette, on every page
    initTheme();   // the light / dark / system switch, on every page
    if (onDashboard) return;  // app.js wires the dashboard's own sidebar

    document.body.classList.add('has-app-nav');
    try {
      window.matchMedia(NARROW).addEventListener('change', function () {
        aside.classList.toggle('pinned', shownPinned());
      });
    } catch (e) { /* no media queries: the sidebar stays as it is */ }
    markActivePage(aside);
    showBrowserEntry();
    document.getElementById('activity-bar-pin').addEventListener('click', function () {
      var next = !aside.classList.contains('pinned');
      aside.classList.toggle('pinned', next);
      try { localStorage.setItem('ops-bar-pinned', next ? '1' : '0'); } catch (e) { /* storage off */ }
    });
    document.getElementById('theme-toggle').addEventListener('click', function () {
      if (window.clAppearance) window.clAppearance.toggle();
    });
    // The row of links some pages carry at the top (#controls, .nav) only
    // repeats the sidebar now: hide the links the sidebar already has.
    var inSidebar = { '/': true };
    aside.querySelectorAll('a[data-nav-path]').forEach(function (a) { inSidebar[a.getAttribute('data-nav-path')] = true; });
    function hideRepeats() {
      document.querySelectorAll('#controls a[href], .nav a[href]').forEach(function (a) {
        if (aside.contains(a)) return;
        var path = (a.getAttribute('href') || '').replace(/[?#].*$/, '').replace(/(.)\/+$/, '$1');
        if (inSidebar[path]) a.classList.add('is-in-sidebar');
      });
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', hideRepeats);
    else hideRepeats();
  }

  init();
})();
