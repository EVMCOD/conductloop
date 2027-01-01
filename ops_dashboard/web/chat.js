/* Team chat (/chat). Talk to one agent, or to the CEO in team mode: the CEO
 * splits the request, each agent works in its own card, then the CEO answers.
 * Served under a strict CSP: no inline script or style, every server string is
 * escaped before it reaches innerHTML. */
(function () {
  'use strict';

  var $ = function (id) { return document.getElementById(id); };
  var state = { agents: [], lead: null, builtin: false, providers: [], current: null, threadId: null, busy: false, starter: false, query: '', projects: [], projectKey: '' };

  // The language is the person's choice (the selector in the top bar). Every
  // string the page writes goes through t(); the key is the fallback, so a
  // missing translation shows the key instead of nothing.
  function t(key, vars) {
    if (window._i18n && window._i18n.t) return window._i18n.t(key, vars);
    return key;
  }
  function n(v) { return String(v == null ? '' : v); }

  // The three things to ask, by who you are talking to.
  var SUGGEST_KEYS = {
    brain: ['chat.suggest_brain_1', 'chat.suggest_brain_2', 'chat.suggest_brain_3'],
    lead: ['chat.suggest_lead_1', 'chat.suggest_lead_2', 'chat.suggest_lead_3'],
    member: ['chat.suggest_member_1', 'chat.suggest_member_2', 'chat.suggest_member_3'],
    // The setup wizard sends the person here with three buttons that need no
    // knowledge of the app: what to ask on the very first day.
    starter: ['chat.starter_1', 'chat.starter_2', 'chat.starter_3']
  };
  function suggestions(kind) {
    return (SUGGEST_KEYS[kind] || SUGGEST_KEYS.brain).map(function (k) { return t(k); });
  }

  // ---------- small helpers ----------
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function tint(key) {
    var h = 0;
    for (var i = 0; i < key.length; i++) h = (h * 31 + key.charCodeAt(i)) >>> 0;
    return 'tint-' + (h % 8);
  }
  function avatar(agent, size) {
    // The twelve roles of the starter pack draw their own mark; the mark
    // moves inside the frame, the way the identity kit moves it. Anybody
    // else keeps the emoji.
    var mark = /^[a-z][a-z0-9_]*$/.test(agent.mark || '') ? agent.mark : '';
    if (mark) {
      return '<span class="avatar ' + (size || '') + ' avatar-mark">' +
             '<img class="mark mark-' + mark + '" src="/assets/agents/' + mark + '.png" alt="">' +
             '</span>';
    }
    return '<span class="avatar ' + (size || '') + ' ' + tint(agent.key) + '" aria-hidden="true">' + esc(agent.avatar || '✦') + '</span>';
  }
  function byKey(key) {
    for (var i = 0; i < state.agents.length; i++) if (state.agents[i].key === key) return state.agents[i];
    return null;
  }
  function el(html) {
    var t = document.createElement('template');
    t.innerHTML = html.trim();
    return t.content.firstChild;
  }
  // How long ago something happened, in seconds.
  function agoSeconds(ts) { return Math.max(0, Math.floor(Date.now() / 1000 - (ts || 0))); }
  // A duration a person reads at a glance: 12s, 3m 20s, 1h 05m.
  function fmtDur(s) {
    s = Math.max(0, Math.round(s || 0));
    if (s < 60) return s + 's';
    var m = Math.floor(s / 60);
    if (m < 60) return m + 'm ' + (s % 60) + 's';
    return Math.floor(m / 60) + 'h ' + (m % 60) + 'm';
  }
  // The state of an agent, in the three words the card uses.
  function agentStatusText(status) {
    if (status === 'working') return t('chat.agent_working');
    if (status === 'waiting') return t('chat.agent_waiting');
    if (status === 'failed') return t('chat.failed');
    return t('chat.done');
  }
  // The status of a session, seen from the outside: working, waiting, done…
  function sessionStatus(st) {
    if (st === 'running' || st === 'provisioning' || st === 'closing') return 'working';
    if (st === 'closed') return 'done';
    if (st === 'failed') return 'failed';
    return 'waiting';
  }
  // The steps of a plan, whatever shape the event carried them in.
  function normalizeSteps(steps) {
    if (!Array.isArray(steps)) return [];
    var out = [];
    steps.forEach(function (s) {
      if (!s) return;
      var title = String(s.title || s.content || '').trim();
      if (!title) return;
      var st = String(s.status || '').toLowerCase();
      if (['pending', 'in_progress', 'done'].indexOf(st) < 0) st = 'pending';
      out.push({ title: title.slice(0, 200), status: st });
    });
    return out;
  }
  // Seconds left, from the pace of the steps already finished. No pace, no
  // estimate: saying "2 minutes left" without knowing anything would be a lie.
  function etaSeconds(steps, elapsed) {
    if (!steps.length) return null;
    var done = 0;
    steps.forEach(function (s) { if (s.status === 'done') done++; });
    if (done >= steps.length) return 0;
    if (!done || elapsed <= 0) return null;
    return Math.round((elapsed / done) * (steps.length - done));
  }
  function scrollDown(force) {
    var s = $('scroll');
    if (force || s.scrollHeight - s.scrollTop - s.clientHeight < 160) s.scrollTop = s.scrollHeight;
  }
  // The one door to the server. A request can fail in three ways: the server
  // is not there (the network is down), it answers with an error (4xx/5xx),
  // or it answers with something that is not JSON (the error page of a proxy,
  // for example). None of them may fail in silence: each one comes back as a
  // sentence in the language of the person.
  var REQUEST_MS = 20000;   // a request that takes longer is not coming
  async function api(path, opts) {
    var ctrl = (typeof AbortController === 'function') ? new AbortController() : null;
    var opt = Object.assign({}, opts || {});
    var timer = null;
    if (ctrl) {
      opt.signal = ctrl.signal;
      timer = setTimeout(function () { ctrl.abort(); }, REQUEST_MS);
    }
    var r;
    try {
      r = await fetch(path, opt);
    } catch (e) {
      throw new Error(t(ctrl && e && e.name === 'AbortError' ? 'chat.err_timeout' : 'chat.err_network'));
    } finally {
      if (timer) clearTimeout(timer);
    }
    // The body of an error is not always JSON: the parse is inside a try, so
    // a page of HTML is an error and not a crash.
    var data = null;
    try { data = await r.json(); } catch (e) { data = null; }
    if (!r.ok) throw new Error(t('chat.err_http', { status: r.status }));
    if (!data) throw new Error(t('chat.err_bad_response', { status: r.status }));
    if (data.ok === false) {
      throw new Error(t('chat.err_request', { msg: String(data.error || data.message || '') }));
    }
    return data;
  }
  // A failure the person can see: the column of the conversation says what
  // went wrong, in the language they chose.
  function notice(text) {
    var box = $('messages');
    if (!box || !text) return;
    box.appendChild(el('<div class="error-line">⚠ ' + esc(text) + '</div>'));
    scrollDown(true);
  }
  // The same, in the sidebar: it is the list of the conversations that failed.
  function railNotice(text) {
    var box = $('threads-error');
    if (!box) return;
    if (text) { box.textContent = text; box.hidden = false; }
    else { box.textContent = ''; box.hidden = true; }
  }

  // ---------- feedback buttons ----------
  // The 👍/👎 bars live in feedback-buttons.js, which index.html loads for the
  // Brain Hub. The team chat is a page of its own and chat.html is not ours to
  // edit, so the same script is pulled in from here.
  (function loadFeedbackButtons() {
    if (window.__clFeedbackButtons) return;
    var s = document.createElement('script');
    s.src = '/feedback-buttons.js';
    s.onerror = function () { /* no script, no votes — the chat keeps working */ };
    document.head.appendChild(s);
  })();

  // ---------- markdown (escape first, then format) ----------
  function inline(s) {
    s = esc(s);
    s = s.replace(/`([^`]+)`/g, '<code>$1</code>');
    s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    s = s.replace(/(^|[^*\w])\*([^*\n]+)\*(?!\w)/g, '$1<em>$2</em>');
    s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, function (_m, text, url) {
      return '<a href="' + url + '" target="_blank" rel="noopener noreferrer">' + text + '</a>';
    });
    s = s.replace(/\[(\d{1,2})\]/g, '<span class="cite">$1</span>');
    // Some models cite by source ("[obsidian:Pricing.md]") instead of [N]: show the name as a chip.
    s = s.replace(/\[(obsidian|repo|memory|web|voice|mcp):([^\]\n]{1,120})\]/g, function (_m, kind, name) {
      var label = name.split('/').pop().replace(/\.md$/i, '');
      return '<span class="cite" title="' + kind + ':' + name + '">' + label + '</span>';
    });
    return s;
  }
  var LIST = /^(\s*)([-*•]|\d+[.)])\s+(.*)$/;
  // One list starting at lines[i]. Deeper-indented items nest inside the item
  // above, and an ordered list keeps its first number, so "1. … - note … 2. …"
  // doesn't restart at 1.
  function list(lines, i, indent) {
    var first = LIST.exec(lines[i]), ordered = /\d/.test(first[2]), items = [];
    while (i < lines.length) {
      if (!lines[i].trim() && i + 1 < lines.length) {
        var next = LIST.exec(lines[i + 1]);
        if (next && next[1].length >= indent) { i++; continue; }
        break;
      }
      var m = LIST.exec(lines[i]);
      if (!m || m[1].length < indent) break;
      if (m[1].length > indent && items.length) {
        var sub = list(lines, i, m[1].length);
        items[items.length - 1] += sub.html;
        i = sub.i;
        continue;
      }
      if (/\d/.test(m[2]) !== ordered) break;
      items.push('<li>' + inline(m[3]));
      i++;
    }
    var tag = ordered ? 'ol' : 'ul', n = ordered ? parseInt(first[2], 10) : 1;
    return {
      html: '<' + tag + (n > 1 ? ' start="' + n + '"' : '') + '>' + items.join('</li>') + '</li></' + tag + '>',
      i: i
    };
  }
  function md(src) {
    var out = [], lines = String(src || '').replace(/\r/g, '').split('\n'), i = 0, para = [];
    function flush() { if (para.length) { out.push('<p>' + para.map(inline).join('<br>') + '</p>'); para = []; } }
    while (i < lines.length) {
      var line = lines[i];
      if (/^```/.test(line)) {
        flush();
        var code = [];
        i++;
        while (i < lines.length && !/^```/.test(lines[i])) code.push(lines[i++]);
        i++;
        // A block of code carries its own copy button: the code is what
        // people paste somewhere else. The button is filled in after the
        // markdown is drawn (labelCopyButtons), so the word on it is the one
        // of the language of the person.
        out.push('<div class="code-block"><button class="copy-btn code-copy" type="button" data-copy="code"></button>' +
                 '<pre><code>' + esc(code.join('\n')) + '</code></pre></div>');
        continue;
      }
      var h = /^(#{1,3})\s+(.*)$/.exec(line);
      if (h) { flush(); out.push('<h' + h[1].length + '>' + inline(h[2]) + '</h' + h[1].length + '>'); i++; continue; }
      var item = LIST.exec(line);
      if (item) {
        flush();
        var r = list(lines, i, item[1].length);
        out.push(r.html);
        i = r.i;
        continue;
      }
      if (/^>\s?/.test(line)) { flush(); out.push('<blockquote>' + inline(line.replace(/^>\s?/, '')) + '</blockquote>'); i++; continue; }
      if (!line.trim()) { flush(); i++; continue; }
      para.push(line);
      i++;
    }
    flush();
    return out.join('');
  }
  // Re-render at most once per frame while text streams in.
  function renderer(target) {
    var text = '', queued = false;
    function paint() {
      target.innerHTML = md(text);
      // The copy buttons of the blocks of code are drawn empty: they are
      // filled in here, with the word of the language of the person.
      labelCopyButtons(target);
    }
    return {
      add: function (chunk) {
        text += chunk;
        // The server stores the answer as it was written, and a vote is matched
        // against that text; the rendered markdown would not match it.
        target.rawAnswer = text;
        if (queued) return;
        queued = true;
        requestAnimationFrame(function () { queued = false; paint(); scrollDown(); });
      },
      set: function (value) { text = value || ''; target.rawAnswer = text; paint(); },
      text: function () { return text; }
    };
  }

  // ---------- copy ----------
  // One click copies what the model wrote, in Markdown: what the person
  // pastes into a document is the answer, not the markup around it.
  var FLASH_MS = 1600;

  // The word on a copy button is the one of the language of the person.
  function labelCopyButtons(root) {
    var nodes = (root || document).querySelectorAll('.copy-btn');
    for (var i = 0; i < nodes.length; i++) {
      var b = nodes[i];
      if (b._flash) continue;          // it is saying "Copiado" just now
      b.textContent = t('chat.copy');
    }
  }
  // What a button copies: the Markdown of the answer, the code of a block or
  // the diff of a code session.
  function copyTextOf(btn) {
    var what = btn.getAttribute('data-copy');
    if (what === 'answer') {
      var body = btn.closest('.msg-body');
      var answer = body ? body.querySelector('.answer') : null;
      return answer ? String(answer.rawAnswer || '') : '';
    }
    if (what === 'code') {
      var block = btn.closest('.code-block');
      var code = block ? block.querySelector('pre code') : null;
      return code ? code.textContent : '';
    }
    if (what === 'diff') {
      var wrap = btn.closest('.code-diff-wrap');
      var diff = wrap ? wrap.querySelector('pre.code-diff') : null;
      return diff ? diff.textContent : '';
    }
    return '';
  }
  function copyToClipboard(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(text);
    }
    // A WebView without the async clipboard still copies: a hidden field and
    // the old command do the work.
    return new Promise(function (resolve, reject) {
      var field = document.createElement('textarea');
      field.value = text;
      field.setAttribute('readonly', 'readonly');
      field.style.position = 'fixed';
      field.style.top = '-1000px';
      document.body.appendChild(field);
      field.select();
      var copied = false;
      try { copied = document.execCommand('copy'); } catch (e) { copied = false; }
      field.remove();
      if (copied) resolve(); else reject(new Error('copy failed'));
    });
  }
  // The button says what happened, and then goes back to what it does.
  function flash(btn, label, cls, back) {
    btn.classList.remove('copied', 'failed');
    btn.textContent = label;
    if (cls) btn.classList.add(cls);
    if (btn._flash) clearTimeout(btn._flash);
    btn._flash = setTimeout(function () {
      btn.textContent = back();
      btn.classList.remove('copied', 'failed');
      btn._flash = null;
    }, FLASH_MS);
  }
  function copyBack() { return t('chat.copy'); }
  function copyDone(btn) { flash(btn, t('chat.copied'), 'copied', copyBack); }
  function copyFailed(btn) { flash(btn, t('chat.copy_failed'), 'failed', copyBack); }
  // One listener for every copy button of the page: the buttons are drawn
  // again and again while an answer streams in.
  $('messages').addEventListener('click', function (ev) {
    var btn = ev.target && ev.target.closest ? ev.target.closest('.copy-btn') : null;
    if (!btn) return;
    ev.preventDefault();
    ev.stopPropagation();
    var text = copyTextOf(btn);
    if (!text) return;
    copyToClipboard(text).then(function () { copyDone(btn); }, function () { copyFailed(btn); });
  });

  // ---------- the Canvas (task #270) ----------
  // The answer of an agent opens in a panel beside the chat: the person can
  // edit it there, save it in the vault or take it as a .md file, without
  // leaving the conversation.
  var canvasSource = '';    // the name of the agent whose answer is in the panel

  // The two buttons of the answer. The label is written by the page, so the
  // button says it in the language of the person.
  function canvasAction(action, label) {
    return el('<button class="canvas-action" type="button" data-canvas-action="' +
      esc(action) + '" hidden>' + esc(label) + '</button>');
  }
  // The word on the buttons of the answers, in the language of the person.
  function labelCanvasButtons(root) {
    var nodes = (root || document).querySelectorAll('[data-canvas-action]');
    for (var i = 0; i < nodes.length; i++) {
      var b = nodes[i];
      if (b._flash) continue;      // it is saying "Saved" just now
      b.textContent = b.getAttribute('data-canvas-action') === 'save'
        ? t('chat.canvas_save') : t('chat.canvas_open');
    }
  }
  // The text of the answer a button belongs to: the Markdown the agent
  // wrote, not the markup around it.
  function answerTextOf(btn) {
    var body = btn && btn.closest ? btn.closest('.msg-body') : null;
    var answer = body ? body.querySelector('.answer') : null;
    if (!answer) return '';
    return String(answer.rawAnswer || answer.textContent || '');
  }
  // The name of the agent that wrote it: it names the file of the download.
  function answerNameOf(btn) {
    var body = btn && btn.closest ? btn.closest('.msg-body') : null;
    var name = body ? body.querySelector('.msg-name') : null;
    return name ? String(name.textContent || '') : '';
  }
  function canvasText() {
    var ed = $('canvas-editor');
    return ed ? ed.value : '';
  }
  function canvasIsOpen() {
    var panel = $('canvas');
    return !!(panel && !panel.hidden);
  }
  function openCanvas(text, name) {
    var panel = $('canvas'), ed = $('canvas-editor');
    if (!panel || !ed) return;
    ed.value = String(text == null ? '' : text);
    canvasSource = name || '';
    panel.hidden = false;
    document.body.classList.add('canvas-open');
    ed.focus();
    try { ed.setSelectionRange(ed.value.length, ed.value.length); } catch (e) { /* no selection */ }
  }
  function closeCanvas() {
    var panel = $('canvas');
    if (!panel) return;
    panel.hidden = true;
    document.body.classList.remove('canvas-open');
  }
  // One listener for the buttons of the answers: the answers are drawn again
  // and again while the page lives.
  $('messages').addEventListener('click', function (ev) {
    var btn = ev.target && ev.target.closest ? ev.target.closest('[data-canvas-action]') : null;
    if (!btn) return;
    ev.preventDefault();
    ev.stopPropagation();
    if (btn.getAttribute('data-canvas-action') === 'open') {
      openCanvas(answerTextOf(btn), answerNameOf(btn));
      return;
    }
    saveToVault(answerTextOf(btn), btn);
  });
  // The vault: the note goes to the capture inbox of the app, which is where
  // the quick captures land.
  async function saveToVault(text, btn) {
    var body = String(text || '').trim();
    if (!body) {
      if (btn) flash(btn, t('chat.canvas_empty'), 'failed', vaultBack);
      return;
    }
    var opts = { method: 'POST', credentials: 'same-origin',
                 headers: { 'Content-Type': 'application/json' },
                 body: JSON.stringify({ kind: 'note', text: body }) };
    var c = csrfToken(); if (c) opts.headers['X-CSRF-Token'] = c;
    var data;
    try {
      data = await api('/api/capture', opts);
    } catch (e) {
      // The note did not reach the vault: the column says why, in the
      // language of the person.
      if (btn) flash(btn, t('chat.canvas_save_failed'), 'failed', vaultBack);
      notice(e.message);
      return;
    }
    if (btn) flash(btn, t('chat.canvas_saved'), 'done', vaultBack);
    say(t('chat.canvas_saved_toast'));
  }
  function vaultBack() { return t('chat.canvas_save'); }
  // The buttons of the head of the Canvas.
  function canvasCopyBack() { return t('chat.canvas_copy'); }
  function canvasDownloadBack() { return t('chat.canvas_download'); }
  // The buttons of the head of the Canvas. Every one of them is a listener:
  // the page is served with a strict policy, so an inline handler would not
  // run at all.
  function onCanvasButton(id, fn) {
    var btn = $(id);
    if (!btn) return;
    btn.addEventListener('click', fn);
  }
  onCanvasButton('canvas-copy', function () {
    var btn = $('canvas-copy');
    var text = canvasText();
    if (!text) { flash(btn, t('chat.canvas_empty'), 'failed', canvasCopyBack); return; }
    copyToClipboard(text).then(function () {
      flash(btn, t('chat.copied'), 'copied', canvasCopyBack);
    }, function () {
      flash(btn, t('chat.copy_failed'), 'failed', canvasCopyBack);
    });
  });
  onCanvasButton('canvas-download', function () {
    var btn = $('canvas-download');
    var text = canvasText();
    if (!text) { flash(btn, t('chat.canvas_empty'), 'failed', canvasDownloadBack); return; }
    downloadMarkdown(text, exportFilename(canvasSource || t('chat.canvas_title')));
    flash(btn, t('chat.canvas_downloaded'), 'done', canvasDownloadBack);
  });
  onCanvasButton('canvas-save', function () {
    saveToVault(canvasText(), $('canvas-save'));
  });
  // The handoff to a code session (task #304): the text of the Canvas goes
  // to a session of the app, and the Canvas says what happened.
  onCanvasButton('canvas-delegate', async function () {
    var btn = $('canvas-delegate');
    var text = canvasText();
    if (!String(text || '').trim()) { canvasStatus(t('chat.delegate_empty')); return; }
    if (btn) btn.disabled = true;
    canvasStatus(t('chat.delegate_working'));
    var res = await delegateToSession(text, { thread_id: state.threadId });
    if (btn) btn.disabled = false;
    if (!res.ok) { canvasStatus(res.reason); return; }
    canvasStatus(t('chat.delegate_started', { id: res.data.session_id }), '/sessions',
                 t('chat.code_open_sessions'));
  });
  onCanvasButton('canvas-close', function () { closeCanvas(); focusComposer(); });

  // ---------- theme ----------
  // appearance.js applies the stored choice (or follows the system).
  $('theme').addEventListener('click', function () {
    if (window.clAppearance) { window.clAppearance.toggle(); return; }
    var dark = document.body.classList.toggle('dark');
    try { localStorage.setItem('ops-theme', dark ? 'dark' : 'light'); } catch (e) { /* storage off */ }
  });

  // ---------- rail ----------
  function agentItem(a) {
    var li = el('<li class="agent-item" data-key="' + esc(a.key) + '">' + avatar(a) +
      '<div class="agent-meta"><div class="agent-name">' + esc(a.name) + '</div><div class="agent-title">' +
      esc(a.title) + '</div></div>' + (a.lead ? '<span class="lead-chip">' + esc(t('chat.leads')) + '</span>' : '') + '</li>');
    li.addEventListener('click', function () { selectAgent(a.key); closeRail(); });
    return li;
  }
  function renderRail() {
    var main = $('agents-main'), team = $('agents-team');
    main.textContent = ''; team.textContent = '';
    state.agents.forEach(function (a) {
      if (a.kind === 'brain' || a.lead) main.appendChild(agentItem(a));
      else team.appendChild(agentItem(a));
    });
    $('team-section').hidden = !team.children.length;
    $('team-hint').textContent = state.builtin ? t('chat.built_in') : '';
    markActive();
  }
  function markActive() {
    document.querySelectorAll('.agent-item').forEach(function (n) {
      n.classList.toggle('active', !!state.current && n.dataset.key === state.current.key);
    });
    document.querySelectorAll('.thread-item').forEach(function (n) {
      n.classList.toggle('active', String(state.threadId) === n.dataset.id);
    });
  }
  async function loadThreads() {
    if (!state.current) return;
    var url = '/api/chat/threads?agent=' + encodeURIComponent(state.current.key);
    if (state.query) url += '&q=' + encodeURIComponent(state.query);
    var data;
    try {
      data = await api(url);
    } catch (e) {
      // The list did not load: the sidebar says so instead of showing an
      // empty list that looks like "there are no conversations".
      railNotice(e.message);
      return;
    }
    railNotice('');
    var threads = data.threads || [];
    renderThreads(threads, data.groups || [], state.query);
    $('threads-empty').hidden = threads.length > 0;
    $('threads-no-match').hidden = !(state.query && !threads.length);
    // While the instant search is on, the sidebar shows the results and not
    // the list of recent conversations: the list stays out of the way.
    if (searchOn) setSearchMode(true);
    markActive();
  }
  // The conversations, grouped by project: a header per project with the
  // number of chats it holds, and the header folds the group away. The ones
  // the owner pinned are not in a group: they sit above them, at the top.
  function renderThreads(threads, groups, term) {
    var list = $('threads');
    list.textContent = '';
    var pinnedList = $('threads-pinned'), pinnedBlock = $('pinned-block');
    if (pinnedList) pinnedList.textContent = '';
    if (pinnedBlock) pinnedBlock.hidden = true;
    var names = {};
    (groups || []).forEach(function (g) { names[g.key] = g.name || g.key; });
    var byGroup = {}, order = [], pinned = [];
    (groups || []).forEach(function (g) { order.push(g.key); });
    threads.forEach(function (thread) {
      // A pinned conversation is one to keep at hand: it goes above the
      // groups, so it does not scroll away with the rest.
      if (thread.pinned) { pinned.push(thread); return; }
      var key = thread.project_key || 'general';
      if (!byGroup[key]) { byGroup[key] = []; if (order.indexOf(key) < 0) order.push(key); }
      byGroup[key].push(thread);
      if (!names[key] && thread.project_name) names[key] = thread.project_name;
    });
    if (pinned.length && pinnedList) {
      pinned.forEach(function (thread) { pinnedList.appendChild(threadItem(thread, term)); });
      if (pinnedBlock) pinnedBlock.hidden = false;
    }
    order.forEach(function (key) {
      var items = byGroup[key] || [];
      if (!items.length) return;
      var name = key === 'general' ? t('chat.project_general') : (names[key] || key);
      var li = el('<li class="thread-group" data-key="' + esc(key) + '">' +
        '<button class="thread-group-head" type="button" aria-expanded="true">' +
        '<span class="thread-group-name">' + esc(name) + '</span>' +
        '<span class="thread-group-count">' + items.length + '</span></button>' +
        '<ul class="thread-list-group"></ul></li>');
      var head = li.querySelector('.thread-group-head');
      var group = li.querySelector('.thread-list-group');
      if (collapsedGroups()[key]) { li.classList.add('collapsed'); head.setAttribute('aria-expanded', 'false'); }
      head.addEventListener('click', function () {
        var folded = li.classList.toggle('collapsed');
        head.setAttribute('aria-expanded', folded ? 'false' : 'true');
        var open = collapsedGroups();
        if (folded) { open[key] = 1; } else { delete open[key]; }
        try { localStorage.setItem('chat-folded-groups', JSON.stringify(open)); } catch (e) { /* storage off */ }
      });
      items.forEach(function (thread) { group.appendChild(threadItem(thread, term)); });
      list.appendChild(li);
    });
  }
  // The groups the person folded away: they stay away until they open them.
  function collapsedGroups() {
    try { return JSON.parse(localStorage.getItem('chat-folded-groups') || '{}') || {}; }
    catch (e) { return {}; }
  }
  // The word that was searched for, highlighted where it is written. The text
  // is escaped first: the mark is added after, never before.
  function highlight(text, term) {
    var body = esc(text == null ? '' : text);
    if (!term) return body;
    var safe = esc(term).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    if (!safe) return body;
    try {
      return body.replace(new RegExp('(' + safe + ')', 'gi'), '<mark class="hl">$1</mark>');
    } catch (e) { return body; }
  }
  function threadItem(thread, term) {
    // `thread`, not `t`: `t` is the translation function this list calls.
    var pinWord = thread.pinned ? t('chat.unpin') : t('chat.pin');
    var li = el('<li class="thread-item" data-id="' + esc(thread.id) + '"><span class="thread-title">' +
      highlight(thread.title, term) + '</span>' +
      (thread.snippet ? '<span class="thread-snippet">' + highlight(thread.snippet, term) + '</span>' : '') +
      '<button class="thread-pin' + (thread.pinned ? ' on' : '') + '" type="button" title="' +
      esc(pinWord) + '" aria-label="' + esc(pinWord) + '">📌</button>' +
      '<button class="thread-del" type="button" title="' + esc(t('chat.delete_thread')) + '">×</button></li>');
    li.addEventListener('click', function () { openThread(thread.id); closeRail(); });
    // The tack: one click keeps the conversation at the top of the sidebar.
    var pin = li.querySelector('.thread-pin');
    pin.addEventListener('click', async function (ev) {
      ev.stopPropagation();
      await setPinned(thread.id, !thread.pinned);
    });
    var del = li.querySelector('.thread-del');
    del.addEventListener('click', async function (ev) {
      ev.stopPropagation();
      if (!del.dataset.armed) {          // two clicks: no confirm() dialogs in the app webview
        del.dataset.armed = '1'; del.textContent = t('chat.delete_confirm');
        setTimeout(function () { delete del.dataset.armed; del.textContent = '×'; }, 3000);
        return;
      }
      try {
        await api('/api/chat/threads/' + thread.id + '/delete', { method: 'POST' });
      } catch (e) {
        // The conversation is still there: the sidebar says what happened.
        railNotice(e.message);
        return;
      }
      if (state.threadId === thread.id) newChat();
      loadThreads();
    });
    return li;
  }
  // Keep a conversation at the top of the sidebar (or let it go again).
  // The write is the owner's alone: the page brings the CSRF token back.
  async function setPinned(id, pinned) {
    var opts = { method: 'POST', credentials: 'same-origin',
                 headers: { 'Content-Type': 'application/json' },
                 body: JSON.stringify({ pinned: !!pinned }) };
    var c = csrfToken(); if (c) opts.headers['X-CSRF-Token'] = c;
    try {
      await api('/api/chat/threads/' + id + '/pin', opts);
    } catch (e) {
      // The tack did not move: the sidebar says so (the list is not redrawn,
      // so the person sees the conversation where it really is).
      railNotice(e.message);
      return;
    }
    loadThreads();
  }
  // The search: as the person types, the list is filtered by the server.
  var searchTimer = null;
  function onSearch() {
    var term = $('thread-search').value.trim();
    state.query = term;
    if (searchTimer) clearTimeout(searchTimer);
    searchTimer = setTimeout(function () { loadThreads(); }, 180);
  }
  $('thread-search').addEventListener('input', onSearch);
  $('thread-search-clear').addEventListener('click', function () {
    $('thread-search').value = '';
    state.query = '';
    loadThreads();
    $('thread-search').focus();
  });

  // ---------- the instant search of every chat (task #275) ----------
  // The bar at the top of the sidebar looks in the titles and in the
  // messages of every conversation: the server does the looking (SQLite)
  // and the page draws what it answers — the title, the part of the message
  // that matched and how many matches the conversation holds. A click on a
  // result opens the conversation.
  var SEARCH_DEBOUNCE = 220;      // the search waits for the typing to rest
  var SEARCH_LIMIT = 20;           // how many conversations come back
  var searchTimer275 = null;
  var searchSeq = 0;               // the last search asked wins
  var searchOn = false;            // is the instant search showing its results?

  function searchBox() { return $('chat-search'); }
  function searchList() { return $('chat-search-results'); }

  // While a search is on, the list of recent conversations gives way to the
  // results: the sidebar shows one thing at a time.
  function setSearchMode(on) {
    searchOn = !!on;
    var recent = $('recent-label');
    var threads = $('threads');
    var pinned = $('pinned-block');
    var empty = $('threads-empty');
    var noMatch = $('threads-no-match');
    if (recent) recent.hidden = on;
    if (threads) threads.hidden = on;
    if (pinned) pinned.hidden = on;
    if (empty) empty.hidden = on;
    if (noMatch) noMatch.hidden = on;
  }

  function clearSearchResults() {
    searchSeq++;                    // a search on its way is not wanted any more
    if (searchTimer275) { clearTimeout(searchTimer275); searchTimer275 = null; }
    var list = searchList();
    if (list) { list.textContent = ''; list.hidden = true; }
    var empty = $('chat-search-empty');
    if (empty) empty.hidden = true;
    setSearchMode(false);
    loadThreads();
  }

  // The results of the search: one line per conversation, with the part of
  // the message that matched under its title.
  function showSearchResults(results, term) {
    var list = searchList();
    if (!list) return;
    list.textContent = '';
    var rows = results || [];
    rows.forEach(function (r) {
      // The snippet is the part of the message that matched. When the match
      // is in the title and in no message, it says the title again: the
      // page does not repeat it.
      var snippet = (r.snippet && r.snippet !== r.title) ? r.snippet : '';
      var li = el('<li class="thread-item search-item" data-id="' + esc(r.thread_id) + '">' +
        '<span class="thread-title">' + highlight(r.title, term) + '</span>' +
        '<span class="search-count">' + esc(t('chat.search_matches', { n: r.match_count || 0 })) + '</span>' +
        (snippet ? '<span class="thread-snippet">' + highlight(snippet, term) + '</span>' : '') +
        '</li>');
      li.addEventListener('click', function () { openThread(r.thread_id); closeRail(); });
      list.appendChild(li);
    });
    list.hidden = false;
    var empty = $('chat-search-empty');
    if (empty) empty.hidden = rows.length > 0;
    markActive();
  }

  async function runSearch(term, seq) {
    var data;
    try {
      data = await api('/api/chat/search?q=' + encodeURIComponent(term) +
                       '&limit=' + encodeURIComponent(SEARCH_LIMIT));
    } catch (e) {
      if (seq !== searchSeq) return;      // a newer search won
      // The search did not work: the sidebar says so instead of showing an
      // empty list that looks like "there is nothing".
      railNotice(e.message);
      return;
    }
    if (seq !== searchSeq) return;        // a newer search won
    railNotice('');
    showSearchResults(data.results || [], term);
  }

  function onSearchInput() {
    var box = searchBox();
    var term = box ? box.value.trim() : '';
    var seq = ++searchSeq;
    if (searchTimer275) clearTimeout(searchTimer275);
    if (!term) { clearSearchResults(); return; }
    setSearchMode(true);
    searchTimer275 = setTimeout(function () { runSearch(term, seq); }, SEARCH_DEBOUNCE);
  }
  if (searchBox()) searchBox().addEventListener('input', onSearchInput);
  var searchClear = $('chat-search-clear');
  if (searchClear) searchClear.addEventListener('click', function () {
    if (searchBox()) searchBox().value = '';
    clearSearchResults();
    if (searchBox()) searchBox().focus();
  });

  function closeRail() { $('rail').classList.remove('open'); }
  $('rail-toggle').addEventListener('click', function () { $('rail').classList.toggle('open'); });

  // ---------- header + empty state ----------
  function teamMode() { return !!(state.current && state.current.lead && $('team-toggle').checked); }
  function renderHeader() {
    var a = state.current;
    $('who').innerHTML = avatar(a) + '<div class="agent-meta"><div class="who-name">' + esc(a.name) +
      (a.lead ? '<span class="lead-chip">' + esc(t('chat.leads_the_team')) + '</span>' : '') + '</div><div class="who-sub">' +
      esc(a.title + (a.description ? ' · ' + a.description : '')) + '</div></div>';
    $('team-toggle-wrap').hidden = !a.lead;
    $('input').placeholder = t('chat.placeholder_to', { name: a.name });
    updateHint();
  }
  function teamSize() { return state.agents.filter(function (x) { return x.kind !== 'brain' && !x.lead; }).length; }
  function updateHint() {
    var a = state.current, hint;
    if (teamMode()) hint = t('chat.hint_team', { name: a.name, n: teamSize() });
    else if (a.kind === 'brain') hint = t('chat.hint_brain');
    else hint = t('chat.hint_member', { name: a.name });
    $('hint').textContent = hint;
  }
  $('team-toggle').addEventListener('change', updateHint);

  function renderEmpty() {
    var a = state.current, box = $('messages');
    box.textContent = '';
    var team = state.agents.filter(function (x) { return x.kind !== 'brain' && !x.lead; }).slice(0, 6);
    var html = '<div class="hero">' + avatar(a, 'lg') + '<h1>' + esc(a.lead ? t('chat.ask_and_team', { name: a.name }) : t('chat.ask', { name: a.name })) + '</h1>' +
      '<p>' + esc(a.lead
        ? t('chat.lead_splits', { name: a.name })
        : (a.description || a.title)) + '</p>';
    if (a.lead && team.length) html += '<div class="stack">' + team.map(function (t) { return avatar(t, 'sm'); }).join('') + '</div>';
    html += '<div class="suggestions"></div></div>';
    var hero = el(html);
    var list = state.starter
      ? suggestions('starter')
      : suggestions(a.kind === 'brain' ? 'brain' : (a.lead ? 'lead' : 'member'));
    list.forEach(function (s) {
      var b = el('<button class="suggestion" type="button">' + esc(s) + '</button>');
      b.addEventListener('click', function () { send(s); });
      hero.querySelector('.suggestions').appendChild(b);
    });
    box.appendChild(hero);
  }

  // ---------- conversation blocks ----------
  function userBubble(text, messageId) {
    var hero = document.querySelector('.hero');
    if (hero) hero.remove();
    // The text of the person lives in a span of its own: the button that
    // branches the conversation from this message sits next to it, and the
    // export of the chat writes down the words, not the button.
    var node = el('<div class="msg-user"><span class="msg-text">' + esc(text) + '</span></div>');
    node.appendChild(branchButton(messageId, t('chat.branch_here'), '⑂'));
    // The Remember action (task #300): the words of the person go into the
    // saved memories of the Brain with one click.
    node.appendChild(rememberButton(text));
    $('messages').appendChild(node);
    return node;
  }
  function agentBlock(agent) {
    var node = el('<div class="msg-agent">' + avatar(agent) + '<div class="msg-body"><div class="msg-head"><span class="msg-name">' +
      esc(agent.name) + '</span><span class="msg-meta"></span></div><p class="plan-note" hidden></p>' +
      '<div class="team-panel" hidden><div class="team-head"><span class="stack"></span><span class="grow"></span></div><div class="cards"></div></div>' +
      '<div class="answer md pending"></div>' +
      '<div class="msg-actions"><button class="copy-btn answer-copy" type="button" data-copy="answer" hidden>' +
      esc(t('chat.copy')) + '</button></div>' +
      '<div class="sources" hidden></div></div></div>');
    // The branch of the conversation: it appears when the server has said
    // which message of the conversation this answer is.
    var branch = branchButton(null, t('chat.branch_here'), t('chat.branch_here'));
    // The Canvas (task #270): the answer opens in a panel beside the chat,
    // and the same text can go straight to the vault.
    var openBtn = canvasAction('open', t('chat.canvas_open'));
    var saveBtn = canvasAction('save', t('chat.canvas_save'));
    // The Remember action (task #300): the answer of the agent goes into
    // the saved memories of the Brain with one click. The text is read
    // when the button is pressed: the answer is still being written.
    var rememberBtn = rememberButton(function () {
      var answer = node.querySelector('.answer');
      return answer ? (answer.rawAnswer || answer.textContent || '') : '';
    });
    // It appears with the answer, like the buttons of the Canvas.
    rememberBtn.hidden = true;
    // The handoff to a code session (task #304): the plan of the team,
    // approved, goes to a session that does the work. The text is read
    // when the button is pressed: the answer is still being written.
    var codeBtn = codeSessionButton(function () {
      var answer = node.querySelector('.answer');
      return answer ? (answer.rawAnswer || answer.textContent || '') : '';
    });
    codeBtn.hidden = true;
    var actions = node.querySelector('.msg-actions');
    actions.appendChild(openBtn);
    actions.appendChild(saveBtn);
    actions.appendChild(rememberBtn);
    actions.appendChild(codeBtn);
    actions.appendChild(branch);
    $('messages').appendChild(node);
    return {
      node: node,
      meta: node.querySelector('.msg-meta'),
      answer: renderer(node.querySelector('.answer')),
      answerEl: node.querySelector('.answer'),
      copyBtn: node.querySelector('.answer-copy'),
      canvasOpenBtn: openBtn,
      canvasSaveBtn: saveBtn,
      rememberBtn: rememberBtn,
      codeSessionBtn: codeBtn,
      branch: branch,
      cards: {},
      started: Date.now()
    };
  }
  // The copy button appears when there is something to copy.
  function showCopy(block) {
    if (!block || !block.copyBtn) return;
    var has = !!block.answer.text();
    block.copyBtn.hidden = !has;
    // The buttons of the Canvas appear with the answer: before it, there is
    // nothing to open and nothing to save. The Remember button is one of
    // them: there is nothing to remember before the answer is there.
    if (block.canvasOpenBtn) block.canvasOpenBtn.hidden = !has;
    if (block.canvasSaveBtn) block.canvasSaveBtn.hidden = !has;
    if (block.rememberBtn) block.rememberBtn.hidden = !has;
    // And the pill that hands the answer to a code session (task #304):
    // there is nothing to hand over before the answer is there.
    if (block.codeSessionBtn) block.codeSessionBtn.hidden = !has;
  }
  function setStatus(card, cls, label) {
    card.status.className = 'status ' + cls;
    card.status.innerHTML = '<span class="dot"></span>' + esc(label);
  }
  // What an agent did last, and how long ago it did it. It is what the card
  // shows under the task, so a person watching sees the agent is alive.
  function touchAgent(card, text, ts) {
    if (!card) return;
    var clean = String(text || '').replace(/\s+/g, ' ').trim();
    if (clean) card.step = clean.slice(-120);
    card.ts = ts || Math.floor(Date.now() / 1000);
    renderLive(card);
  }
  function renderLive(card) {
    if (!card || !card.liveStep) return;
    card.liveStep.textContent = card.step ? t('chat.agent_last_step', { step: card.step }) : '';
    if (card.ts) {
      card.liveAge.hidden = false;
      card.liveAge.setAttribute('data-age-ts', String(card.ts));
      card.liveAge.textContent = t('chat.agent_ago', { s: agoSeconds(card.ts) });
    } else {
      card.liveAge.hidden = true;
      card.liveAge.textContent = '';
      card.liveAge.removeAttribute('data-age-ts');
    }
  }
  // The age of every "last seen" on the page, once a second.
  function tickAges() {
    var nodes = document.querySelectorAll('[data-age-ts]');
    for (var i = 0; i < nodes.length; i++) {
      var ts = parseInt(nodes[i].getAttribute('data-age-ts'), 10);
      if (!ts) continue;
      nodes[i].textContent = t('chat.agent_ago', { s: agoSeconds(ts) });
    }
  }
  function showPlan(block, plan) {
    var note = block.node.querySelector('.plan-note');
    if (plan.note) { note.textContent = plan.note; note.hidden = false; }
    if (!plan.assignments || !plan.assignments.length) return;
    var panel = block.node.querySelector('.team-panel');
    panel.hidden = false;
    panel.querySelector('.stack').innerHTML = plan.assignments.map(function (a) {
      return avatar({ key: a.agent, avatar: a.avatar, mark: a.mark }, 'sm');
    }).join('');
    block.teamLabel = panel.querySelector('.team-head .grow');
    block.teamLabel.textContent = plan.assignments.length === 1
      ? t('chat.working_with_one')
      : t('chat.working_with_many', { n: plan.assignments.length });
    var cards = panel.querySelector('.cards');
    plan.assignments.forEach(function (a) {
      var node = el('<div class="agent-card"><button class="agent-row" type="button">' + avatar({ key: a.agent, avatar: a.avatar, mark: a.mark }) +
        '<div class="agent-meta"><div class="agent-name">' + esc(a.name) + ' <span class="agent-title">· ' + esc(a.title) +
        '</span></div><div class="task">' + esc(a.task) + '</div>' +
        '<div class="agent-live"><span class="agent-step"></span><span class="agent-age"></span></div></div>' +
        '<span class="status"></span><span class="chev">▶</span></button>' +
        '<div class="agent-out md"></div></div>');
      var card = { node: node, status: node.querySelector('.status'), out: renderer(node.querySelector('.agent-out')),
                   done: false, step: '', ts: 0,
                   liveStep: node.querySelector('.agent-step'), liveAge: node.querySelector('.agent-age') };
      setStatus(card, '', t('chat.queued'));
      node.querySelector('.agent-row').addEventListener('click', function () {
        if (node.classList.contains('collapsed')) { node.classList.remove('collapsed'); node.classList.add('open'); }
        else if (node.classList.contains('open')) { node.classList.remove('open'); if (card.done) node.classList.add('collapsed'); }
        else node.classList.add('open');
      });
      block.cards[a.agent] = card;
      cards.appendChild(node);
    });
  }
  // ---------- code sessions (a coding task pasted in the chat) ----------
  // The server sent the request to a code session (code_delegate.py). The card
  // follows it: what it is doing, its report when it stops, and the one step
  // that is the person's: look at the changes, push the branch, open the PR.
  var CODE_POLL_MS = 3000;
  // How a finished task reads. The keys are written out: a key built by
  // concatenation is a key nobody checks (tests/test_locale.py).
  var CODE_TASK_DONE = {
    needs_review: 'chat.code_state_needs_review', done: 'chat.code_state_done',
    failed: 'chat.code_state_failed', blocked: 'chat.code_state_blocked',
    cancelled: 'chat.code_state_cancelled'
  };
  var CODE_SESSION_STOPPED = { waiting_human: 1, paused: 1, stalled: 1, closed: 1, failed: 1 };
  function csrfToken() {
    var m = /(?:^|;\s*)ops_csrf=([^;]+)/.exec(document.cookie || '');
    return m ? decodeURIComponent(m[1]) : '';
  }
  // The sessions of a code task: the same door, the same checks. The card of
  // the task shows what went wrong, so a failure here is never silent.
  async function sessionsApi(method, path) {
    var opt = { method: method, credentials: 'same-origin', headers: {} };
    if (method !== 'GET') {
      opt.headers['Content-Type'] = 'application/json';
      opt.body = '{}';
      var c = csrfToken(); if (c) opt.headers['X-CSRF-Token'] = c;
    }
    var ctrl = (typeof AbortController === 'function') ? new AbortController() : null;
    var timer = null;
    if (ctrl) {
      opt.signal = ctrl.signal;
      timer = setTimeout(function () { ctrl.abort(); }, REQUEST_MS);
    }
    var r;
    try {
      r = await fetch(path, opt);
    } catch (e) {
      throw new Error(t(ctrl && e && e.name === 'AbortError' ? 'chat.err_timeout' : 'chat.err_network'));
    } finally {
      if (timer) clearTimeout(timer);
    }
    var d = null;
    try { d = await r.json(); } catch (e) { d = null; }
    if (!r.ok) throw new Error(t('chat.err_http', { status: r.status }));
    if (!d) throw new Error(t('chat.err_bad_response', { status: r.status }));
    if (d.ok === false) throw new Error(t('chat.err_request', { msg: String(d.message || d.error || '') }));
    return d;
  }
  function codeStep(e) {
    var p = e.payload;
    if (typeof p === 'string') { try { p = JSON.parse(p); } catch (x) { p = {}; } }
    p = p || {};
    switch (e.kind) {
      case 'agent.plan': return t('chat.code_step_plan', { plan: String(p.plan || '') });
      case 'tool.write': case 'tool.edit': return t('chat.code_step_edit', { path: n(p.path) });
      case 'tool.read': return t('chat.code_step_read', { path: n(p.path) });
      case 'tool.search': return t('chat.code_step_search');
      case 'tool.run': return t('chat.code_step_run', { cmd: (p.argv || []).join(' '), code: n(p.exit_code) });
      case 'integration.dry_merge': return t('chat.code_step_commit', { sha: n(p.commit).slice(0, 7) });
      case 'task.metric_missing': return t('chat.code_step_metric_question', { question: String(p.question || '') });
      default: return null;
    }
  }
  function setMetricBox(node, value) {
    // The number of the product the task moves (task #158): the card says
    // it, so nobody has to guess what the session is working for.
    var box = node.querySelector('.code-metric');
    var v = String(value || '').trim();
    if (!v) { box.hidden = true; return; }
    box.querySelector('.code-metric-label').textContent = t('chat.code_metric_label');
    box.querySelector('.code-metric-value').textContent = v;
    box.hidden = false;
  }
  function showCodeSession(block, info) {
    if (!info || !info.session_id) return;
    var node = el('<div class="code-card"><div class="code-head"><span class="code-title"></span>' +
      '<span class="code-state"></span></div>' +
      '<div class="code-metric" hidden><span class="code-metric-label"></span>' +
      '<span class="code-metric-value"></span></div>' +
      '<div class="code-progress" hidden><div class="code-progress-top">' +
      '<span class="code-progress-count"></span><span class="code-progress-time"></span></div>' +
      '<div class="code-progress-bar"><span class="code-progress-fill"></span></div>' +
      '<ul class="code-todo"></ul></div>' +
      '<div class="code-agents" hidden><div class="code-agents-head"></div></div>' +
      '<ul class="code-steps"></ul>' +
      '<div class="code-report md" hidden></div><div class="code-error" hidden></div>' +
      '<div class="code-actions" hidden><button type="button" class="code-diff-btn"></button>' +
      '<button type="button" class="code-apply-btn"></button>' +
      '<button type="button" class="code-publish-btn"></button>' +
      '<a class="code-pr" hidden target="_blank" rel="noopener noreferrer"></a>' +
      '<a class="code-open" href="/sessions"></a></div>' +
      '<div class="code-diff-wrap" hidden><button class="copy-btn diff-copy" type="button" data-copy="diff"></button>' +
      '<pre class="code-diff"></pre></div></div>');
    node.querySelector('.code-title').textContent = t('chat.code_title',
      { id: info.session_id, repo: n(info.repo_name), branch: n(info.branch) });
    // The number the task moves (task #158): the card says it, so nobody
    // has to guess what the session is working for.
    setMetricBox(node, info.metric);
    node.querySelector('.code-diff-btn').textContent = t('chat.code_view_changes');
    node.querySelector('.code-apply-btn').textContent = t('chat.code_apply_local');
    node.querySelector('.code-publish-btn').textContent = t('chat.code_publish');
    node.querySelector('.code-open').textContent = t('chat.code_open_sessions');
    block.node.querySelector('.msg-body').appendChild(node);
    labelCopyButtons(node);
    wireCodeCard(node, info);
    followCodeSession(node, info);
  }
  function codeError(node, msg) {
    var e = node.querySelector('.code-error');
    e.textContent = '⚠ ' + msg; e.hidden = false;
  }
  function wireCodeCard(node, info) {
    var sid = info.session_id;
    var diffBtn = node.querySelector('.code-diff-btn');
    var diffWrap = node.querySelector('.code-diff-wrap');
    var pre = node.querySelector('.code-diff');
    diffBtn.addEventListener('click', async function () {
      if (!diffWrap.hidden) { diffWrap.hidden = true; diffBtn.textContent = t('chat.code_view_changes'); return; }
      try {
        var d = await sessionsApi('GET', '/api/sessions/' + sid + '/diff');
        pre.textContent = (d.stat || '') + '\n' + (d.diff || '') + (d.truncated ? '\n…' : '');
        diffWrap.hidden = false; diffBtn.textContent = t('chat.code_hide_changes');
      } catch (e) { codeError(node, e.message); }
    });
    var applyBtn = node.querySelector('.code-apply-btn');
    if (applyBtn) {
      applyBtn.addEventListener('click', async function () {
        applyBtn.disabled = true; applyBtn.textContent = t('chat.code_applying');
        try {
          var d = await sessionsApi('POST', '/api/sessions/' + sid + '/apply-local');
          var sha = (d.commit || '').slice(0, 7);
          applyBtn.textContent = t('chat.code_applied', { sha: sha, branch: d.branch || '' });
          window.dispatchEvent(new Event('focus'));
        } catch (e) {
          applyBtn.disabled = false; applyBtn.textContent = t('chat.code_apply_local'); codeError(node, e.message);
        }
      });
    }
    var pub = node.querySelector('.code-publish-btn');
    pub.addEventListener('click', async function () {
      pub.disabled = true; pub.textContent = t('chat.code_publishing');
      try {
        var d = await sessionsApi('POST', '/api/sessions/' + sid + '/publish');
        pub.textContent = t('chat.code_pushed', { n: d.commits, branch: d.branch });
        if (d.compare_url) {
          var a = node.querySelector('.code-pr');
          a.href = d.compare_url; a.textContent = t('chat.code_open_pr'); a.hidden = false;
        }
      } catch (e) {
        pub.disabled = false; pub.textContent = t('chat.code_publish'); codeError(node, e.message);
      }
    });
  }
  function followCodeSession(node, info) {
    var sid = info.session_id, after = 0, timeline = [], lastEventTs = 0, firstEventTs = 0;
    var plan = [], agents = {}, sess = null;
    var stateEl = node.querySelector('.code-state'), list = node.querySelector('.code-steps');
    var prog = node.querySelector('.code-progress');
    var progCount = node.querySelector('.code-progress-count');
    var progTime = node.querySelector('.code-progress-time');
    var progFill = node.querySelector('.code-progress-fill');
    var progList = node.querySelector('.code-todo');
    var agentBox = node.querySelector('.code-agents');
    function fmtTime(ts) {
      if (!ts) return '';
      var d = new Date(ts * 1000);
      return d.toTimeString().slice(0, 8) + ' · ';
    }
    function agoText(ts) {
      if (!ts) return '';
      var secs = Math.max(0, Math.floor(Date.now() / 1000 - ts));
      // The words come from the dictionary: the card of a code session used
      // to say "hace 5s" in a page that speaks the person's language.
      var text = secs < 60 ? secs + 's' : Math.floor(secs / 60) + 'm ' + (secs % 60) + 's';
      return ' · ' + t('chat.agent_ago', { s: text });
    }
    // The checklist of the task: how far along it is, how long it has been
    // running and how much is left, from the pace of the finished steps.
    function renderProgress() {
      if (!plan.length) { prog.hidden = true; return; }
      prog.hidden = false;
      var done = 0;
      plan.forEach(function (s) { if (s.status === 'done') done++; });
      var total = plan.length;
      var percent = Math.round(done * 100 / total);
      progCount.textContent = t('chat.code_progress_count',
        { done: done, total: total, percent: percent });
      progFill.style.width = percent + '%';
      var elapsed = firstEventTs ? Math.max(0, Date.now() / 1000 - firstEventTs) : 0;
      var eta = etaSeconds(plan, elapsed);
      var bits = [];
      if (elapsed > 0) bits.push(t('chat.code_elapsed', { time: fmtDur(elapsed) }));
      if (eta !== null && eta !== undefined) bits.push(t('chat.code_eta', { time: fmtDur(eta) }));
      progTime.textContent = bits.join(' · ');
      progList.textContent = '';
      plan.forEach(function (s) {
        var li = document.createElement('li');
        li.className = 'code-todo-' + s.status;
        var tick = document.createElement('span');
        tick.className = 'code-todo-tick';
        tick.textContent = s.status === 'done' ? '✓' : (s.status === 'in_progress' ? '▸' : '○');
        var txt = document.createElement('span');
        txt.className = 'code-todo-text';
        txt.textContent = s.title;
        li.appendChild(tick);
        li.appendChild(txt);
        progList.appendChild(li);
      });
    }
    // One row per agent of the session: who it is, what it is doing, and how
    // long ago it did something.
    function renderAgents() {
      var keys = Object.keys(agents);
      if (!keys.length) { agentBox.hidden = true; return; }
      agentBox.hidden = false;
      var head = agentBox.querySelector('.code-agents-head');
      head.textContent = t('chat.code_agents');
      var rows = agentBox.querySelectorAll('.code-agent-row');
      for (var i = rows.length - 1; i >= 0; i--) rows[i].remove();
      keys.forEach(function (k) {
        var a = agents[k];
        var row = document.createElement('div');
        row.className = 'code-agent-row';
        var name = document.createElement('span');
        name.className = 'code-agent-name';
        name.textContent = a.name || '';
        var role = document.createElement('span');
        role.className = 'code-agent-role';
        role.textContent = a.role || '';
        var st = document.createElement('span');
        st.className = 'code-agent-status ' + a.status;
        st.textContent = agentStatusText(a.status);
        var step = document.createElement('span');
        step.className = 'code-agent-step';
        step.textContent = a.step || '';
        var age = document.createElement('span');
        age.className = 'code-agent-age';
        if (a.ts) {
          age.setAttribute('data-age-ts', String(a.ts));
          age.textContent = t('chat.agent_ago', { s: agoSeconds(a.ts) });
        }
        row.appendChild(name);
        row.appendChild(role);
        row.appendChild(st);
        row.appendChild(step);
        row.appendChild(age);
        agentBox.appendChild(row);
      });
    }
    async function tick() {
      if (!document.body.contains(node)) return;     // another conversation is open
      try {
        var d = await sessionsApi('GET', '/api/sessions/' + sid);
        var s = d.session || {};
        var tl = await sessionsApi('GET', '/api/sessions/tasks?session_id=' + sid);
        var task = (tl.items || []).filter(function (x) { return x.id === info.task_id; })[0] || d.task || {};
        // The number the task moves: the answer of the person may have set
        // it after the card was drawn.
        setMetricBox(node, (task && task.metric) || info.metric || '');
        var ev = await sessionsApi('GET', '/api/sessions/' + sid + '/events?after_id=' + after + '&limit=200');
        after = ev.next_after_id || after;
        (ev.items || []).forEach(function (e) {
          if (e.created_at) { lastEventTs = e.created_at; if (!firstEventTs) firstEventTs = e.created_at; }
          var p = e.payload;
          if (typeof p === 'string') { try { p = JSON.parse(p); } catch (x) { p = null; } }
          p = p || {};
          if (e.kind === 'task.plan' && p.steps) { plan = normalizeSteps(p.steps); return; }
          if (e.kind === 'agent.todo' && p.todos) { plan = normalizeSteps(p.todos); return; }
          if (e.kind === 'agent.subtask') {
            var key = 'sub:' + String(p.name || '');
            if (!agents[key]) {
              agents[key] = { name: String(p.name || ''), role: t('chat.code_subagent'),
                              status: 'working', step: '', ts: e.created_at || 0 };
            }
            timeline.push(fmtTime(e.created_at)
                          + t('chat.code_step_subagent', { name: String(p.name || '') }));
            return;
          }
          var line = codeStep(e);
          if (line) {
            timeline.push(fmtTime(e.created_at) + line);
            if (sess) { sess.step = line; sess.ts = e.created_at; }
          }
        });
        list.textContent = '';
        timeline.slice(-12).forEach(function (line) { var li = document.createElement('li'); li.textContent = line; list.appendChild(li); });
        list.scrollTop = list.scrollHeight;
        // The session itself is an agent too: it is the one doing the work.
        sess = agents.session || (agents.session = { name: '', role: '', status: 'waiting', step: '', ts: 0 });
        sess.name = s.name || sess.name;
        sess.role = s.role || sess.role;
        sess.status = sessionStatus(s.status);
        if (!sess.ts) sess.ts = s.updated_at || s.created_at || 0;
        renderAgents();
        renderProgress();
        // The session asked which number the task moves and the task went
        // back to the queue: it is not working, it is waiting for the answer.
        if (task && task.needs_metric) {
          stateEl.textContent = t('chat.code_state_needs_metric');
          return;
        }
        var done = CODE_TASK_DONE[task.status];
        if (done) {
          stateEl.textContent = t(done);
          var rep = node.querySelector('.code-report');
          renderer(rep).set(task.result_summary || t('chat.code_no_report'));
          rep.hidden = false;
          if (task.status === 'needs_review' || task.status === 'done') node.querySelector('.code-actions').hidden = false;
          return;
        }
        if (CODE_SESSION_STOPPED[s.status]) {
          stateEl.textContent = t('chat.code_stopped');
          if (s.last_error) codeError(node, s.last_error);
          node.querySelector('.code-actions').hidden = false;
          node.querySelector('.code-publish-btn').hidden = true;
          return;
        }
        var baseState = s.runner === 'claude-code'
          ? t('chat.code_working_steps', { n: n(s.iterations) })
          : t('chat.code_working', { n: n(s.iterations), max: n(s.max_iterations) });
        stateEl.textContent = '● ' + baseState + agoText(lastEventTs || s.updated_at);
      } catch (e) {
        stateEl.textContent = t('chat.code_unreachable');
      }
      setTimeout(tick, CODE_POLL_MS);
    }
    stateEl.textContent = t('chat.code_starting');
    tick();
  }
  function collapseCards(block) {
    Object.keys(block.cards).forEach(function (k) {
      var c = block.cards[k];
      c.node.classList.remove('open', 'streaming');
      if (c.out.text()) c.node.classList.add('collapsed');
    });
    if (block.teamLabel) {
      var n = Object.keys(block.cards).length;
      block.teamLabel.textContent = (n === 1 ? t('chat.agent_one', { n: n }) : t('chat.agent_many', { n: n }))
        + ' · ' + ((Date.now() - block.started) / 1000).toFixed(1) + 's';
    }
  }
  function showSources(block, citations) {
    if (!citations || !citations.length) return;
    var box = block.node.querySelector('.sources');
    box.hidden = false;
    box.textContent = '';
    var btn = el('<button class="sources-btn" type="button">📎 ' + (citations.length === 1
      ? t('chat.source_one', { n: citations.length })
      : t('chat.sources_many', { n: citations.length })) + '</button>');
    var ol = el('<ol hidden></ol>');
    citations.forEach(function (c) {
      // doc_id is newer than the citations already stored, so it can be
      // missing: the link still works, it just opens /note.
      var id = c && c.doc_id;
      var href = '/note';
      if (typeof id === 'number' && isFinite(id)) href = '/note/' + encodeURIComponent(id);
      else if (typeof id === 'string' && /^\d+$/.test(id)) href = '/note/' + encodeURIComponent(id);
      var li = el('<li><a href="' + href + '" target="_blank" rel="noopener noreferrer">' +
        esc((c && (c.title || c.path || c.source)) || t('chat.source')) + '</a></li>');
      li.querySelector('a').addEventListener('click', function () {
        // The raw answer is what the server stored, and the event is matched
        // against it; the rendered markdown would not match.
        recordCitationOpen(c, block.answer.text() || '');
      });
      ol.appendChild(li);
    });
    btn.addEventListener('click', function () {
      ol.hidden = !ol.hidden;
    });
    box.appendChild(btn);
    box.appendChild(ol);
  }
  // The note opens in a new tab, but the server still wants to know which
  // source was used, so the signal goes out before the click is over. It must
  // never block the link, and it must never throw into the click.
  function recordCitationOpen(c, answer) {
    try {
      fetch('/api/brain/citation-open', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ answer: answer || '', path: (c && c.path) || '',
                               source: (c && c.source) || '', conversation_id: null }),
        keepalive: true
      }).then(function (r) {
        // The beacon is a note for the server, not for the person: the link
        // opens even when the server does not take the note (the status is
        // read, so an error is not mistaken for a note).
        if (!r.ok) return;
      }).catch(function () {
        // The beacon did not arrive at all: the link opens anyway.
      });
    } catch (e) { /* an older server without the endpoint must not break the link */ }
  }

  function handle(block, evt) {
    var c;
    switch (evt.type) {
      case 'start':
        if (state.threadId !== evt.thread_id) { state.threadId = evt.thread_id; syncUrl(); loadThreads(); }
        // The id of the message of the person: the branch of the
        // conversation can start from it.
        if (block.user) showBranch(block.user.querySelector('.branch-btn'), evt.message_id);
        block.meta.textContent = evt.provider + (evt.model ? ' · ' + evt.model : '');
        break;
      case 'context': block.citations = evt.citations; break;
      case 'plan': showPlan(block, evt); break;
      case 'code_session': showCodeSession(block, evt); break;
      case 'agent_start':
        c = block.cards[evt.agent];
        if (c) { setStatus(c, 'working', t('chat.thinking')); c.node.classList.add('open', 'streaming'); touchAgent(c, ''); }
        break;
      case 'agent_delta':
        c = block.cards[evt.agent];
        if (c) { if (!c.writing) { c.writing = true; setStatus(c, 'working', t('chat.writing')); } c.out.add(evt.content); touchAgent(c, evt.content); }
        break;
      case 'agent_done':
        c = block.cards[evt.agent];
        if (c) { c.done = true; setStatus(c, 'done', t('chat.done_in', { s: (evt.ms / 1000).toFixed(1) })); c.node.classList.remove('streaming'); touchAgent(c, ''); }
        break;
      case 'agent_error':
        c = block.cards[evt.agent];
        if (c) { c.done = true; setStatus(c, 'failed', t('chat.failed')); c.out.add('\n\n_' + evt.message + '_'); touchAgent(c, evt.message); }
        break;
      case 'synthesis': collapseCards(block); break;
      case 'delta': block.answer.add(evt.content); showCopy(block); break;
      case 'error':
        block.answerEl.classList.remove('pending');
        block.node.querySelector('.msg-body').appendChild(el('<div class="error-line">⚠ ' +
          esc(window.ProviderErrors ? window.ProviderErrors.friendly(evt) : evt.message) + '</div>'));
        break;
      case 'done':
        block.answerEl.classList.remove('pending');
        showCopy(block);
        showSources(block, block.citations);
        // The answer is a message of the conversation now: the branch can
        // start from it.
        showBranch(block.branch, evt.message_id);
        break;
    }
    scrollDown();
  }

  // ---------- the handoff to a code session (task #304) ----------
  // The Canvas and the answers of the team hand their text to a code
  // session (code_delegate.py) with one click, and the command "/code
  // <task>" of the palette of the slash does the same. The door is
  // POST /api/chat/delegate: it answers with the card of the session, or
  // with the reason it did not open (no repository marked, no provider,
  // the cap of the day spent), in the language of the person.
  var DELEGATE_MS = 20000;
  // The reason of a refusal, in the words of the person.
  function delegateReason(code, message) {
    var reasons = {
      no_repo: 'chat.delegate_no_repo',
      unknown_repo: 'chat.delegate_unknown_repo',
      no_provider: 'chat.delegate_no_provider',
      platform_unsupported: 'chat.delegate_unsupported',
      session_refused: 'chat.delegate_refused',
      budget_spent: 'chat.delegate_budget',
      start_failed: 'chat.delegate_failed',
      delegate_failed: 'chat.delegate_failed',
      local_only: 'chat.delegate_local'
    };
    var key = reasons[String(code || '')];
    if (key) return t(key);
    return t('chat.delegate_error', { msg: String(message || code || '') });
  }
  // The door of the handoff. The answer is read as it is: a refusal says
  // why it refused, and not a generic error.
  async function delegateApi(prompt, extra) {
    var body = { prompt: String(prompt == null ? '' : prompt) };
    var with_ = extra || {};
    if (with_.thread_id) body.thread_id = with_.thread_id;
    if (with_.repo_path) body.repo_path = with_.repo_path;
    var opt = { method: 'POST', credentials: 'same-origin',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(body) };
    var c = csrfToken(); if (c) opt.headers['X-CSRF-Token'] = c;
    var ctrl = (typeof AbortController === 'function') ? new AbortController() : null;
    var timer = null;
    if (ctrl) {
      opt.signal = ctrl.signal;
      timer = setTimeout(function () { ctrl.abort(); }, DELEGATE_MS);
    }
    var r;
    try {
      r = await fetch('/api/chat/delegate', opt);
    } catch (e) {
      throw new Error(t(ctrl && e && e.name === 'AbortError' ? 'chat.err_timeout' : 'chat.err_network'));
    } finally {
      if (timer) clearTimeout(timer);
    }
    var d = null;
    try { d = await r.json(); } catch (e) { d = null; }
    if (!d) throw new Error(t('chat.err_bad_response', { status: r.status }));
    if (d.ok === false) throw new Error(delegateReason(d.error, d.message));
    if (!r.ok) throw new Error(t('chat.err_http', { status: r.status }));
    return d;
  }
  // The card of a session that no turn of the chat owns: the handoff of the
  // Canvas and the command of the palette open a session outside of a turn,
  // and its card goes into the column of the conversation.
  function delegatedBlock() {
    var node = document.createElement('div');
    node.className = 'msg-agent';
    var body = document.createElement('div');
    body.className = 'msg-body';
    var head = document.createElement('div');
    head.className = 'msg-head';
    var name = document.createElement('span');
    name.className = 'msg-name';
    name.textContent = t('chat.code_session');
    head.appendChild(name);
    body.appendChild(head);
    node.appendChild(body);
    var box = $('messages');
    if (box) box.appendChild(node);
    scrollDown(true);
    return { node: node };
  }
  // The handoff: the text goes to a code session and the card of that
  // session follows it in the column.
  async function delegateToSession(prompt, opts) {
    var text = String(prompt == null ? '' : prompt).trim();
    if (!text) return { ok: false, reason: t('chat.delegate_empty') };
    var data;
    try {
      data = await delegateApi(text, opts || {});
    } catch (e) {
      notice(e.message);
      return { ok: false, reason: e.message };
    }
    var block = delegatedBlock();
    showCodeSession(block, data);
    return { ok: true, data: data };
  }
  // The command of the palette of the slash: with a task it opens the
  // session at once, without one it writes the command in the box and the
  // person writes the task.
  function codeCommand(arg) {
    var task = String(arg == null ? '' : arg).trim();
    if (!task) { insertInComposer('/code '); return; }
    delegateToSession(task, { thread_id: state.threadId });
  }
  // The pill of the answers: the plan of the team, approved, goes to a
  // session that does the work.
  function codeSessionButton(textOf) {
    var label = t('chat.code_session');
    var btn = document.createElement('button');
    btn.className = 'code-session-btn';
    btn.type = 'button';
    btn.setAttribute('title', label);
    btn.setAttribute('aria-label', label);
    btn.textContent = label;
    btn.addEventListener('click', async function (ev) {
      if (ev && ev.preventDefault) ev.preventDefault();
      if (ev && ev.stopPropagation) ev.stopPropagation();
      var text = typeof textOf === 'function' ? textOf() : textOf;
      if (!String(text || '').trim()) { notice(t('chat.delegate_empty')); return; }
      btn.disabled = true;
      var res = await delegateToSession(text, { thread_id: state.threadId });
      btn.disabled = false;
      if (!res.ok) return;
      flash(btn, t('chat.delegate_started', { id: res.data.session_id }), 'done', codeSessionBack);
    });
    return btn;
  }
  function codeSessionBack() { return t('chat.code_session'); }
  // The word of the pill is the one of the language of the person: when the
  // language changes, the pills that are on the screen are told the new word.
  function labelCodeSessionButtons(root) {
    var nodes = (root || document).querySelectorAll('.code-session-btn');
    for (var i = 0; i < nodes.length; i++) {
      if (nodes[i]._flash) continue;      // it is saying "Session #7" just now
      var label = t('chat.code_session');
      nodes[i].textContent = label;
      nodes[i].setAttribute('title', label);
      nodes[i].setAttribute('aria-label', label);
    }
  }
  // What the Canvas says about the handoff: the session that opened and the
  // door to the sessions of the app.
  function canvasStatus(text, href, label) {
    var box = $('canvas-status');
    if (!box) return;
    box.textContent = '';
    if (!text) { box.hidden = true; return; }
    box.hidden = false;
    var line = document.createElement('span');
    line.textContent = text;
    box.appendChild(line);
    if (href) {
      var link = document.createElement('a');
      link.className = 'canvas-status-link';
      link.setAttribute('href', href);
      link.textContent = label || href;
      box.appendChild(link);
    }
  }

  // ---------- branching (a conversation branched from a message) ----------
  // A branch is a copy of the conversation up to one of its messages: the
  // page asks the server for the copy, opens it and says that it is there.
  // The button only shows up when the server has said which message it is.
  function branchButton(messageId, label, text) {
    var btn = el('<button class="branch-btn" type="button" title="' + esc(label) + '" aria-label="' +
      esc(label) + '" hidden>' + esc(text) + '</button>');
    btn.addEventListener('click', function (ev) {
      ev.preventDefault();
      ev.stopPropagation();
      forkFrom(btn.getAttribute('data-message-id'));
    });
    if (messageId) showBranch(btn, messageId);
    return btn;
  }
  function showBranch(btn, messageId) {
    if (!btn || !messageId) return;
    btn.setAttribute('data-message-id', String(messageId));
    btn.hidden = false;
  }
  // A word the person can see: the toast of the app, or the column of the
  // conversation when there is no toast.
  function say(text) {
    if (typeof window.notify === 'function') { window.notify(text); return; }
    notice(text);
  }
  async function forkFrom(messageId) {
    if (!state.threadId || state.busy) return;
    var body = {};
    if (messageId) body.message_id = parseInt(messageId, 10);
    var opts = { method: 'POST', credentials: 'same-origin',
                 headers: { 'Content-Type': 'application/json' },
                 body: JSON.stringify(body) };
    var c = csrfToken(); if (c) opts.headers['X-CSRF-Token'] = c;
    var data;
    try {
      data = await api('/api/chat/threads/' + state.threadId + '/fork', opts);
    } catch (e) {
      // The branch was not made: the column says why, in the language of the
      // person.
      notice(e.message);
      return;
    }
    await openThread(data.thread_id);
    say(t('chat.branch_done', { title: data.title || '' }));
  }
  var branchBtn = $('branch-thread');
  if (branchBtn) branchBtn.addEventListener('click', function () { forkFrom(null); });

  // ---------- the Remember action (task #300) ----------
  // One click on a message of the chat, and it goes into the saved memories
  // of the Brain: the person never writes a file to keep a fact. The panel
  // opens with the key, the value, the category and the pin already filled
  // in; the person only has to say yes (or to change the name).
  //
  // The name of the memory is read out of the message: the first fact of
  // it (the same cues the server looks for), or its first clause, in
  // readable words, plus a short hash of the whole message. The hash is
  // what makes the name safe: two different messages never land on the
  // same memory, and the same message always lands on the same one.
  // The server reads the same name (brain_memories.derive_key), so the name
  // the person sees is the name the memory carries.
  var REMEMBER_FACT_CUE = new RegExp(
    '\\b(is|are|uses?|prefers?|likes?|always|never|works? (on|at|with)|' +
    'lives? in|decided|chose|named|called|based (on|in)|runs? on' +
    '|es|son|est[a\u00e1]n?|soy|somos|estoy|estamos|usa(n|mos)?|uso|utiliza(n|mos)?|prefier[eo]n?|preferimos|' +
    '(me|le|les|nos) gustan?|siempre|nunca|jam[a\u00e1]s|trabaj(a|an|o|amos) (en|con|para)|' +
    'viv(e|en|o|imos) en|decid(imos|i[o\u00f3]|ieron|[i\u00ed])|(he|ha|hemos|han) decidido|' +
    'eleg(imos|[i\u00ed])|eligi(\u00f3|o|eron)|escogimos|(se|me) llam(a|an|o)|llamad[oa]s?|' +
    'basad[oa]s? en|con sede en|corre en|funciona (en|con|sobre))\\b', 'i');
  function rememberNormalize(text) {
    var s = String(text == null ? '' : text);
    try { s = s.normalize('NFD').replace(/[\u0300-\u036f]/g, ''); }
    catch (e) { /* a browser without normalize: the words stay as they are */ }
    return s.toLowerCase().replace(/\s+/g, ' ').trim();
  }
  function rememberSlug(text) {
    var s = rememberNormalize(text).replace(/[^a-z0-9]+/g, '-')
             .replace(/-{2,}/g, '-').replace(/^-+|-+$/g, '');
    if (s.length > 60) s = s.slice(0, 60).replace(/-+$/, '');
    return s;
  }
  function rememberChunks(text) {
    // The sentences of the message: the split of the server, without the
    // lookbehind (an old WebView does not know it).
    var s = String(text == null ? '' : text), chunks = [], buf = '', i = 0;
    while (i < s.length) {
      var ch = s.charAt(i);
      if (ch === '\n') {
        if (buf) chunks.push(buf);
        buf = '';
        i++;
        while (i < s.length && s.charAt(i) === '\n') i++;
        continue;
      }
      buf += ch;
      i++;
      if ('.!?'.indexOf(ch) >= 0) {
        var j = i;
        while (j < s.length && /\s/.test(s.charAt(j))) j++;
        if (j > i) { chunks.push(buf); buf = ''; i = j; }
      }
    }
    if (buf) chunks.push(buf);
    return chunks;
  }
  function rememberFirstClause(text) {
    var chunks = rememberChunks(text);
    for (var k = 0; k < chunks.length; k++) {
      var c = chunks[k].replace(/^[ \-*\t]+|[ \-*\t]+$/g, '');
      if (c) return c.slice(0, 120);
    }
    return '';
  }
  function rememberFirstFact(text) {
    // The first durable fact of the message: the same length and the same
    // cues the server uses (memory_ai.propose_from_text).
    var chunks = rememberChunks(text);
    for (var k = 0; k < chunks.length; k++) {
      var c = chunks[k].replace(/^[ \-*\t]+|[ \-*\t]+$/g, '');
      if (c.length < 12 || c.length > 240) continue;
      if (REMEMBER_FACT_CUE.test(c)) return c;
    }
    return '';
  }
  function rememberHash(text) {
    // FNV-1a over the UTF-8 bytes of the text: the same eight characters
    // the server writes.
    var s = rememberNormalize(text), h = 0x811c9dc5, bytes = [], i, c, j;
    for (i = 0; i < s.length; i++) {
      c = s.codePointAt(i);
      if (c > 0xffff) i++;
      if (c < 0x80) bytes.push(c);
      else if (c < 0x800) bytes.push(0xc0 | (c >> 6), 0x80 | (c & 63));
      else if (c < 0x10000) bytes.push(0xe0 | (c >> 12), 0x80 | ((c >> 6) & 63), 0x80 | (c & 63));
      else bytes.push(0xf0 | (c >> 18), 0x80 | ((c >> 12) & 63), 0x80 | ((c >> 6) & 63), 0x80 | (c & 63));
    }
    for (j = 0; j < bytes.length; j++) {
      h ^= bytes[j];
      // Math.imul: the multiplication of two 32-bit numbers, without the
      // rounding a plain multiply would do.
      h = Math.imul(h, 0x01000193) >>> 0;
    }
    var out = (h >>> 0).toString(16);
    while (out.length < 8) out = '0' + out;
    return out;
  }
  function rememberKey(text) {
    var base = rememberSlug(rememberFirstFact(text) || rememberFirstClause(text)) || 'memory';
    return (base + '-' + rememberHash(text)).slice(0, 120);
  }
  // The button of a message: it opens the panel with the text of the
  // message (a function, because the answer of an agent is written while
  // the person reads it).
  function rememberButton(textOf) {
    var label = t('chat.remember');
    var btn = el('<button class="remember-btn" type="button" title="' + esc(label) +
      '" aria-label="' + esc(label) + '">' + esc(label) + '</button>');
    btn.addEventListener('click', function (ev) {
      ev.preventDefault();
      ev.stopPropagation();
      var body = typeof textOf === 'function' ? textOf() : textOf;
      openRemember(body);
    });
    return btn;
  }
  // The word of the button is the one of the language of the person: when
  // the language changes, the buttons that are on the screen are told the
  // new word.
  function labelRememberButtons(root) {
    var nodes = (root || document).querySelectorAll('.remember-btn');
    for (var i = 0; i < nodes.length; i++) {
      var label = t('chat.remember');
      nodes[i].textContent = label;
      nodes[i].setAttribute('title', label);
      nodes[i].setAttribute('aria-label', label);
    }
  }
  function rememberModalOpen() {
    var modal = $('remember-modal');
    return !!(modal && !modal.hidden);
  }
  function openRemember(text) {
    var modal = $('remember-modal');
    if (!modal) return;
    var body = String(text == null ? '' : text).trim();
    var key = $('remember-key'), value = $('remember-value');
    var cat = $('remember-category'), pin = $('remember-pinned');
    var status = $('remember-status');
    if (key) key.value = rememberKey(body);
    if (value) value.value = body;
    if (cat) cat.value = 'fact';
    if (pin) pin.checked = false;
    if (status) { status.textContent = ''; status.hidden = true; }
    modal.hidden = false;
    if (key) key.focus();
  }
  function closeRemember() {
    var modal = $('remember-modal');
    if (modal) modal.hidden = true;
  }
  // The answer of the panel: what happened, and where to see it.
  function rememberStatus(text, ok) {
    var status = $('remember-status');
    if (!status) return;
    status.textContent = '';
    status.hidden = false;
    status.classList.remove('done', 'failed');
    status.classList.add(ok ? 'done' : 'failed');
    status.appendChild(document.createTextNode(text + ' '));
    if (ok) {
      var link = document.createElement('a');
      link.href = '/brain';
      link.textContent = t('chat.remember_open_brain');
      status.appendChild(link);
    }
  }
  async function saveRemember() {
    var key = $('remember-key'), value = $('remember-value');
    var cat = $('remember-category'), pin = $('remember-pinned');
    var text = value ? String(value.value || '').trim() : '';
    if (!text) { rememberStatus(t('chat.remember_empty'), false); return; }
    var payload = { text: text, category: cat ? cat.value : 'fact' };
    var name = key ? String(key.value || '').trim() : '';
    if (name) payload.key = name;
    if (pin && pin.checked) payload.pinned = true;
    var opts = { method: 'POST', credentials: 'same-origin',
                 headers: { 'Content-Type': 'application/json' },
                 body: JSON.stringify(payload) };
    var c = csrfToken(); if (c) opts.headers['X-CSRF-Token'] = c;
    var btn = $('remember-save');
    if (btn) btn.disabled = true;
    try {
      await api('/api/brain/memories/from-message', opts);
      rememberStatus(t('chat.remember_saved'), true);
    } catch (e) {
      rememberStatus(t('chat.remember_failed') + ' ' + e.message, false);
    } finally {
      if (btn) btn.disabled = false;
    }
  }
  var rememberClose = $('remember-close');
  if (rememberClose) rememberClose.addEventListener('click', function () { closeRemember(); focusComposer(); });
  var rememberCancel = $('remember-cancel');
  if (rememberCancel) rememberCancel.addEventListener('click', function () { closeRemember(); focusComposer(); });
  var rememberSave = $('remember-save');
  if (rememberSave) rememberSave.addEventListener('click', saveRemember);
  var rememberModal = $('remember-modal');
  if (rememberModal) {
    rememberModal.addEventListener('click', function (ev) {
      if (ev.target === rememberModal) { closeRemember(); focusComposer(); }
    });
  }

  // ---------- sending ----------
  // The answer comes as a stream: the page reads it while the model writes.
  // A stream that stops without a word is a server that stopped: the watch
  // dog gives up after a while, so the send button never stays disabled and
  // the person is never left in front of a spinner that never ends.
  var STREAM_STALL_MS = 60000;
  async function send(text) {
    text = (text || '').trim();
    if (!text || state.busy || !state.current) return;
    state.busy = true; $('send').disabled = true;
    $('input').value = ''; autosize();
    var bubble = userBubble(text);
    var block = agentBlock(state.current);
    block.user = bubble;
    scrollDown(true);
    var body = { agent: state.current.key, message: text, team: teamMode() };
    if (state.threadId) body.thread_id = state.threadId;
    if (state.projectKey) body.project_key = state.projectKey;
    if ($('provider').value) body.provider = $('provider').value;
    // The context the person attached (task #303): it travels with the
    // request, and the bar of the chips is emptied when the turn starts.
    if (attachments.length) {
      body.attachments = attachments.map(function (item) {
        return { title: item.title, source: item.source, content: item.content };
      });
    }
    attachments = [];
    renderAttachments();
    var ctrl = (typeof AbortController === 'function') ? new AbortController() : null;
    var stall = null;
    function awake() {
      if (!ctrl) return;
      if (stall) clearTimeout(stall);
      stall = setTimeout(function () { ctrl.abort(); }, STREAM_STALL_MS);
    }
    try {
      var opt = { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
      if (ctrl) { opt.signal = ctrl.signal; awake(); }
      var r = await fetch('/api/chat/send', opt);
      var pu = window.ProviderErrors ? await window.ProviderErrors.fromResponse(r) : null;
      if (pu) { handle(block, { type: 'error', message: window.ProviderErrors.friendly(pu) }); return; }
      if (!r.ok || !r.body) {
        var msg = t('chat.err_http', { status: r.status });
        try { var d = await r.json(); if (d && (d.message || d.error)) msg = d.message || d.error; }
        catch (e) { /* the body was not JSON: the sentence of the status stays */ }
        handle(block, { type: 'error', message: msg });
        return;
      }
      var reader = r.body.getReader(), dec = new TextDecoder(), buf = '';
      for (;;) {
        var chunk = await reader.read();
        if (chunk.done) break;
        awake();
        buf += dec.decode(chunk.value, { stream: true });
        var frames = buf.split('\n\n');
        buf = frames.pop() || '';
        frames.forEach(function (f) {
          f = f.trim();
          if (f.indexOf('data: ') !== 0) return;
          try { handle(block, JSON.parse(f.slice(6))); } catch (e) { /* partial frame */ }
        });
      }
    } catch (e) {
      // The network died or the stream stopped: the answer says so, in the
      // language of the person (never the text of the browser).
      var msg = (ctrl && e && e.name === 'AbortError') ? t('chat.err_timeout') : t('chat.err_network');
      handle(block, { type: 'error', message: msg });
    } finally {
      if (stall) clearTimeout(stall);
      block.answerEl.classList.remove('pending');
      state.busy = false; $('send').disabled = false;
      $('input').focus();
    }
  }

  // ---------- threads ----------
  function newChat() {
    state.threadId = null;
    syncUrl();
    renderEmpty();
    markActive();
    // The Canvas held the answer of the conversation that is gone: it goes
    // with it.
    closeCanvas();
    // There is no conversation to branch yet: the button of the header waits
    // for one.
    if ($('branch-thread')) $('branch-thread').hidden = true;
    $('input').focus();
  }
  async function openThread(id) {
    var data;
    try {
      data = await api('/api/chat/threads/' + id);
    } catch (e) {
      // The conversation did not open: the column says why instead of
      // staying empty, as if it were an empty conversation.
      notice(e.message);
      return;
    }
    // `thread`, not `t`: `t` is the translation function used below.
    var thread = data.thread;
    if (!state.current || state.current.key !== thread.agent) {
      var a = byKey(thread.agent);
      if (!a) return;
      state.current = a;
      renderHeader();
    }
    state.threadId = thread.id;
    // The project of the conversation: the picker shows it, and the
    // workspace of that project is what the turns of this conversation
    // are written under.
    state.projectKey = (thread.project_key && thread.project_key !== 'general') ? thread.project_key : '';
    renderProjectPicker();
    syncUrl();
    // The conversation is open: it can be branched (the whole of it, from
    // the header) and each of its messages can be branched on its own.
    if ($('branch-thread')) $('branch-thread').hidden = false;
    var box = $('messages');
    box.textContent = '';
    var block = null;
    thread.messages.forEach(function (m) {
      if (m.role === 'user') { userBubble(m.content, m.id); block = null; return; }
      if (!block) block = agentBlock(state.current);
      if (m.role === 'plan') {
        try { showPlan(block, JSON.parse(m.content)); } catch (e) { /* old row */ }
      } else if (m.role === 'code_session') {
        try { showCodeSession(block, JSON.parse(m.content)); } catch (e) { /* bad row */ }
      } else if (m.role.indexOf('agent:') === 0) {
        var c = block.cards[m.role.slice(6)];
        if (c) {
          c.out.set(m.content); c.done = true; setStatus(c, 'done', t('chat.done'));
          c.node.classList.add('collapsed');
          touchAgent(c, m.content, m.created_at);
        }
      } else if (m.role === 'assistant') {
        block.answer.set(m.content);
        block.answerEl.classList.remove('pending');
        showCopy(block);
        // The answer is a message of the conversation: the branch of the
        // conversation can start from it.
        showBranch(block.branch, m.id);
        block.meta.textContent = m.provider || '';
        if (block.teamLabel) {
          var n = Object.keys(block.cards).length;
          block.teamLabel.textContent = n === 1 ? t('chat.agent_one', { n: n }) : t('chat.agent_many', { n: n });
        }
        block = null;
      }
    });
    document.querySelectorAll('.answer.pending').forEach(function (n) { n.classList.remove('pending'); });
    markActive();
    loadThreads();
    scrollDown(true);
  }
  function syncUrl() {
    var q = '?agent=' + encodeURIComponent(state.current ? state.current.key : '') + (state.threadId ? '&thread=' + state.threadId : '');
    try { history.replaceState(null, '', '/chat' + q); } catch (e) { /* file:// has no address bar */ }
    try { localStorage.setItem('chat-agent', state.current ? state.current.key : ''); } catch (e) { /* storage off */ }
  }
  function selectAgent(key) {
    var a = byKey(key);
    if (!a || state.busy) return;
    state.current = a;
    renderHeader();
    newChat();
    loadThreads();
  }

  // ---------- the project of the conversation (task #272) ----------
  // The picker says which project the conversation belongs to. The workspace
  // of that project (its custom instructions and its memory notes) goes in
  // the prompt of every turn of the conversation.
  function projectName(key) {
    var list = state.projects || [];
    for (var i = 0; i < list.length; i++) {
      if (list[i] && list[i].key === key) return list[i].name || key;
    }
    return key || '';
  }
  function renderProjectPicker() {
    var sel = $('project-picker');
    if (!sel) return;
    var keep = state.projectKey || '';
    var keys = [];
    sel.textContent = '';
    sel.appendChild(el('<option value="">' + esc(t('chat.project_general')) + '</option>'));
    (state.projects || []).forEach(function (p) {
      if (!p || !p.key) return;
      keys.push(p.key);
      sel.appendChild(el('<option value="' + esc(p.key) + '">' + esc(p.name || p.key) + '</option>'));
    });
    // The project of the conversation may not be one of the ones the app
    // knows (a repository that was unmarked): it is still in the picker,
    // or the person would not see where the conversation is.
    if (keep && keys.indexOf(keep) < 0) {
      sel.appendChild(el('<option value="' + esc(keep) + '">' + esc(projectName(keep)) + '</option>'));
    }
    sel.value = keep;
    if (sel.value !== keep) sel.value = '';
    // The button of the workspace is only there when there is a project:
    // the general group is not a project and has no workspace.
    var btn = $('project-instructions');
    if (btn) btn.hidden = !state.projectKey;
  }
  async function setProject(key) {
    key = key || '';
    state.projectKey = key;
    renderProjectPicker();
    // A conversation that does not exist yet takes the project with its
    // first message; one that exists is moved into it now.
    if (!state.threadId) return;
    var path = '/api/chat/threads/' + state.threadId + '/project';
    var opt = { method: 'POST', credentials: 'same-origin',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ project_key: key }) };
    var c = csrfToken(); if (c) opt.headers['X-CSRF-Token'] = c;
    try {
      var data = await api(path, opt);
      state.projectKey = data.project_key || '';
    } catch (e) {
      notice(e.message);
    }
    renderProjectPicker();
    loadThreads();
  }
  // The workspace of the project: the two texts the owner wrote for it.
  function projectModalOpen() {
    var modal = $('project-modal');
    return !!(modal && !modal.hidden);
  }
  function openProjectWorkspace() {
    if (!state.projectKey) return;
    var modal = $('project-modal');
    if (!modal) return;
    var where = $('project-modal-project');
    if (where) where.textContent = projectName(state.projectKey);
    modal.hidden = false;
    var box = $('project-instructions-text');
    if (box) box.value = '';
    var mem = $('project-memory-text');
    if (mem) mem.value = '';
    var path = '/api/projects/' + encodeURIComponent(state.projectKey) + '/workspace';
    api(path).then(function (data) {
      var b = $('project-instructions-text');
      if (b) b.value = n(data.custom_instructions);
      var m = $('project-memory-text');
      if (m) m.value = n(data.memory_notes);
    }).catch(function (e) {
      if (window.notifyError) window.notifyError(e.message);
      closeProjectWorkspace();
    });
  }
  function closeProjectWorkspace() {
    var modal = $('project-modal');
    if (modal) modal.hidden = true;
  }
  async function saveProjectWorkspace() {
    if (!state.projectKey) return;
    var box = $('project-instructions-text');
    var mem = $('project-memory-text');
    var path = '/api/projects/' + encodeURIComponent(state.projectKey) + '/workspace';
    var opt = { method: 'PATCH', credentials: 'same-origin',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ custom_instructions: box ? box.value : '',
                                        memory_notes: mem ? mem.value : '' }) };
    var c = csrfToken(); if (c) opt.headers['X-CSRF-Token'] = c;
    try {
      await api(path, opt);
      closeProjectWorkspace();
      if (window.notify) window.notify(t('chat.project_instructions_saved'));
    } catch (e) {
      if (window.notifyError) window.notifyError(t('chat.project_instructions_failed') + ' ' + e.message);
    }
  }
  var projectPicker = $('project-picker');
  if (projectPicker) {
    projectPicker.addEventListener('change', function () { setProject(projectPicker.value); });
  }
  var projectBtn = $('project-instructions');
  if (projectBtn) projectBtn.addEventListener('click', openProjectWorkspace);
  var projectClose = $('project-modal-close');
  if (projectClose) projectClose.addEventListener('click', closeProjectWorkspace);
  var projectSave = $('project-save');
  if (projectSave) projectSave.addEventListener('click', saveProjectWorkspace);
  var projectModal = $('project-modal');
  if (projectModal) {
    projectModal.addEventListener('click', function (ev) {
      if (ev.target === projectModal) closeProjectWorkspace();
    });
  }

  // ---------- export ----------
  // The conversation, written down: the title, the day it was had and the
  // turns, in the order they happened. The Markdown the model wrote is the
  // Markdown that goes into the file, not the HTML the page shows.
  function exportDate() {
    var d = new Date();
    var loc = (window._i18n && window._i18n.getLocale) ? window._i18n.getLocale() : 'en';
    try { return d.toLocaleDateString(loc, { dateStyle: 'long' }); }
    catch (e) {
      try { return d.toLocaleDateString(loc); }
      catch (x) { return d.toISOString().slice(0, 10); }
    }
  }
  function exportSlug(title) {
    var s = String(title || '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
    return s.slice(0, 60) || 'chat';
  }
  function exportFilename(title) {
    var d = new Date();
    function two(v) { return (v < 10 ? '0' : '') + v; }
    return exportSlug(title) + '-' + d.getFullYear() + '-' + two(d.getMonth() + 1) + '-' + two(d.getDate()) + '.md';
  }
  // The turns of the conversation, as they are on the screen: what the
  // person asked and what the agent answered.
  function turnsOnScreen() {
    var out = [];
    var nodes = $('messages').children;
    for (var i = 0; i < nodes.length; i++) {
      var node = nodes[i];
      if (node.classList.contains('msg-user')) {
        // The words of the person, without the button that sits next to them.
        var said = node.querySelector('.msg-text');
        out.push({ role: 'user', content: (said ? said.textContent : node.textContent) || '' });
      } else if (node.classList.contains('msg-agent')) {
        var answer = node.querySelector('.answer');
        if (answer && answer.rawAnswer) out.push({ role: 'assistant', content: answer.rawAnswer });
      }
    }
    return out;
  }
  function exportBack() { return t('chat.export_md'); }
  function buildThreadMarkdown(title, turns) {
    var out = ['# ' + (title || t('chat.export_untitled')), ''];
    out.push('**' + t('chat.export_date') + ':** ' + exportDate(), '');
    turns.forEach(function (m) {
      var who = m.role === 'user' ? t('chat.export_you')
                                  : (state.current && state.current.name ? state.current.name : t('chat.export_assistant'));
      out.push('## ' + who, '');
      out.push(String(m.content || '').trim(), '');
    });
    return out.join('\n');
  }
  // A download, not a new tab: the desktop window cannot open tabs.
  function downloadMarkdown(text, filename) {
    var blob = new Blob([text], { type: 'text/markdown;charset=utf-8' });
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.href = url;
    a.download = filename;
    a.style.display = 'none';
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 2000);
  }
  async function exportThread() {
    var btn = $('export-md');
    if (!btn) return;
    var title = '', turns = [], failed = null;
    if (state.threadId) {
      try {
        var data = await api('/api/chat/threads/' + state.threadId);
        var thread = data && data.thread ? data.thread : null;
        if (thread) {
          title = thread.title || '';
          // The plan, the notes of the agents and the code session are not
          // turns of the conversation: the file holds what was said.
          turns = (thread.messages || []).filter(function (m) {
            return m && (m.role === 'user' || m.role === 'assistant');
          });
        }
      } catch (e) {
        // The conversation did not come: what is on the screen is exported
        // instead, and the button says that the file is not the whole story.
        failed = e.message;
      }
    }
    if (!turns.length) turns = turnsOnScreen();
    if (!turns.length) {
      flash(btn, t('chat.export_empty'), 'warn', exportBack);
      return;
    }
    downloadMarkdown(buildThreadMarkdown(title, turns), exportFilename(title));
    if (failed) { flash(btn, t('chat.export_partial'), 'warn', exportBack); notice(failed); return; }
    flash(btn, t('chat.export_done'), 'done', exportBack);
  }
  var exportBtn = $('export-md');
  if (exportBtn) exportBtn.addEventListener('click', function () { exportThread(); });

  // ---------- the slash palette (task #301) ----------
  // A slash at the beginning of the box opens the palette: the commands of
  // the chat and the skills of the workshop. It filters as the person
  // types, the arrow keys walk through it, Enter runs what is highlighted
  // and Escape closes it. The palette is drawn with elements (never with a
  // string of markup): the names of the skills come from the server.
  var SLASH_COMMANDS = [
    { cmd: '/new', desc: 'chat.slash_new', run: function () { newChat(); } },
    { cmd: '/remember', desc: 'chat.slash_remember',
      run: function (arg) { openRemember(arg || lastAnswer().text); } },
    { cmd: '/canvas', desc: 'chat.slash_canvas',
      run: function () { var a = lastAnswer(); openCanvas(a.text, a.name); } },
    { cmd: '/branch', desc: 'chat.slash_branch', run: function () { forkFrom(null); } },
    { cmd: '/workspace', desc: 'chat.slash_workspace', run: function () { openWorkspace(); } },
    { cmd: '/export', desc: 'chat.slash_export', run: function () { exportThread(); } },
    { cmd: '/templates', desc: 'chat.slash_templates', run: function () { openTemplates(); } },
    // The handoff to a code session (task #304): "/code <task>" opens a
    // code session with that task, without asking the model what the
    // message is.
    { cmd: '/code', desc: 'chat.slash_code', run: function (arg) { codeCommand(arg); } }
  ];

  var slash = { open: false, items: [], index: 0 };
  var slashSkills = null;      // the skills of the workshop, asked for once
  var slashSkillsBusy = false;

  function slashMenu() { return $('slash-menu'); }
  function slashOpen() {
    var menu = slashMenu();
    return !!(menu && !menu.hidden);
  }
  // The word of the box that starts with a slash: it ends at the first
  // space. It is '' when the box does not start with a slash, or when the
  // person pressed Enter before that space (a new line is not a command).
  function slashToken(value) {
    var text = String(value == null ? '' : value);
    if (text.charAt(0) !== '/') return '';
    var cut = text.indexOf(' ');
    var token = cut < 0 ? text : text.slice(0, cut);
    if (token.indexOf('\n') >= 0 || token.indexOf('\r') >= 0) return '';
    return token;
  }
  // What the person wrote after the command: its argument.
  function slashArg(value) {
    var text = String(value == null ? '' : value);
    var cut = text.indexOf(' ');
    if (cut < 0) return '';
    return text.slice(cut + 1).trim();
  }
  // The command of the chat that a token names (null when there is none).
  function slashCommand(token) {
    for (var i = 0; i < SLASH_COMMANDS.length; i++) {
      if (SLASH_COMMANDS[i].cmd === token) return SLASH_COMMANDS[i];
    }
    return null;
  }
  // The last answer of the conversation: what the Canvas opens and what the
  // Remember panel takes when the person writes no text.
  function lastAnswer() {
    var box = $('messages');
    var nodes = box ? box.querySelectorAll('.msg-agent .answer') : [];
    var last = nodes[nodes.length - 1];
    if (!last) return { text: '', name: '' };
    var body = last.closest ? last.closest('.msg-body') : null;
    var who = body ? body.querySelector('.msg-name') : null;
    return {
      text: String(last.rawAnswer || last.textContent || ''),
      name: who ? String(who.textContent || '') : ''
    };
  }
  // The workspace of the project: the panel of its instructions, or the
  // picker of the project when the conversation has no project yet.
  function openWorkspace() {
    if (state.projectKey) { openProjectWorkspace(); return; }
    var picker = $('project-picker');
    if (picker) picker.focus();
  }
  // The skills of the workshop, asked for once. If the server is not
  // answering, the palette shows the commands of the chat and nothing else.
  async function loadSlashSkills() {
    if (slashSkills || slashSkillsBusy) return;
    slashSkillsBusy = true;
    try {
      var data = await api('/api/skills');
      var list = (data && data.skills) || [];
      slashSkills = [];
      list.forEach(function (skill) {
        if (!skill || !skill.enabled || !skill.slug) return;
        slashSkills.push({
          slug: String(skill.slug),
          name: String(skill.name || skill.slug),
          description: String(skill.description || '')
        });
      });
    } catch (e) {
      // The server is not there: the commands of the chat are enough.
      slashSkills = [];
    } finally {
      slashSkillsBusy = false;
    }
    if (slashOpen()) renderSlash();
  }
  // The items of the palette: the commands of the chat first, then the
  // skills of the workshop. The filter is the word that was typed.
  function slashItems(token) {
    var items = [];
    SLASH_COMMANDS.forEach(function (cmd) {
      items.push({
        kind: 'command', cmd: cmd.cmd, name: '', desc: t(cmd.desc),
        text: cmd.cmd + ' ' + t(cmd.desc), run: cmd.run
      });
    });
    (slashSkills || []).forEach(function (skill) {
      var cmd = '/skill:' + skill.slug;
      items.push({
        kind: 'skill', cmd: cmd, name: skill.name, desc: skill.description,
        text: cmd + ' ' + skill.name + ' ' + skill.description, run: null
      });
    });
    var query = String(token || '').toLowerCase();
    if (!query) return items;
    return items.filter(function (item) {
      return item.text.toLowerCase().indexOf(query) >= 0;
    });
  }
  // The palette is drawn with elements: the words of the server (the names
  // and the descriptions of the skills) are never markup.
  function renderSlash() {
    var menu = slashMenu();
    if (!menu) return;
    var box = $('input');
    var items = slashItems(slashToken(box ? box.value : ''));
    menu.textContent = '';
    slash.items = [];
    slash.index = 0;
    if (!items.length) {
      var empty = document.createElement('p');
      empty.className = 'slash-empty';
      empty.textContent = t('chat.slash_empty');
      menu.appendChild(empty);
      return;
    }
    var groups = [
      { kind: 'command', label: t('chat.slash_commands') },
      { kind: 'skill', label: t('chat.slash_skills') }
    ];
    groups.forEach(function (group) {
      var mine = items.filter(function (item) { return item.kind === group.kind; });
      if (!mine.length) return;
      var section = document.createElement('div');
      section.className = 'slash-group';
      section.setAttribute('role', 'group');
      section.setAttribute('aria-label', group.label);
      var head = document.createElement('div');
      head.className = 'slash-group-label';
      head.textContent = group.label;
      section.appendChild(head);
      mine.forEach(function (item) {
        var row = document.createElement('div');
        row.className = 'slash-item';
        row.setAttribute('role', 'option');
        row.setAttribute('id', 'slash-option-' + slash.items.length);
        row.setAttribute('aria-selected', 'false');
        var cmd = document.createElement('span');
        cmd.className = 'slash-cmd';
        cmd.textContent = item.cmd;
        row.appendChild(cmd);
        if (item.name) {
          var who = document.createElement('span');
          who.className = 'slash-name';
          who.textContent = item.name;
          row.appendChild(who);
        }
        var desc = document.createElement('span');
        desc.className = 'slash-desc';
        desc.textContent = item.desc;
        row.appendChild(desc);
        row.addEventListener('click', function () { pickSlash(item); });
        row.addEventListener('mouseenter', function () { setSlashIndex(slash.items.indexOf(item)); });
        section.appendChild(row);
        slash.items.push(item);
      });
      menu.appendChild(section);
    });
    setSlashIndex(0);
  }
  // The item that is highlighted: the arrow keys walk through the palette.
  function setSlashIndex(index) {
    var items = slash.items || [];
    if (!items.length) { slash.index = 0; return; }
    var at = index;
    if (at < 0) at = items.length - 1;
    if (at >= items.length) at = 0;
    slash.index = at;
    var menu = slashMenu();
    var rows = menu ? menu.querySelectorAll('[role="option"]') : [];
    for (var i = 0; i < rows.length; i++) {
      rows[i].setAttribute('aria-selected', i === at ? 'true' : 'false');
    }
    if (rows[at] && rows[at].scrollIntoView) {
      try { rows[at].scrollIntoView({ block: 'nearest' }); } catch (e) { /* no scroll */ }
    }
    var box = $('input');
    if (box && rows.length) box.setAttribute('aria-activedescendant', 'slash-option-' + at);
  }
  function openSlash() {
    var menu = slashMenu();
    if (!menu) return;
    slash.open = true;
    menu.hidden = false;
    renderSlash();
    loadSlashSkills();
  }
  function closeSlash() {
    var menu = slashMenu();
    slash.open = false;
    slash.items = [];
    slash.index = 0;
    if (menu) menu.hidden = true;
    var box = $('input');
    if (box) box.removeAttribute('aria-activedescendant');
  }
  // The text goes into the box and the cursor waits at its end.
  function insertInComposer(text) {
    var box = $('input');
    if (!box) return;
    box.value = String(text == null ? '' : text);
    var pos = box.value.length;
    try { box.setSelectionRange(pos, pos); } catch (e) { /* no selection */ }
    box.focus();
    autosize();
  }
  // A command of the chat runs: the box is emptied and the command does
  // its work. It says whether there was such a command.
  function runSlash(token, arg) {
    var cmd = slashCommand(token);
    if (!cmd) return false;
    var box = $('input');
    if (box) { box.value = ''; autosize(); }
    closeSlash();
    cmd.run(arg);
    return true;
  }
  // The item that the person chose: a skill goes into the box with its
  // name, the commands that need an argument go into the box too, and the
  // commands that need nothing run at once.
  function pickSlash(item) {
    if (!item) return;
    if (item.kind === 'skill') { insertInComposer(item.cmd + ' '); closeSlash(); return; }
    if (item.cmd === '/remember') { insertInComposer('/remember '); closeSlash(); return; }
    // The command of the handoff (task #304): with a task it runs at once,
    // without one the command waits in the box for the task.
    if (item.cmd === '/code') {
      var box = $('input');
      var arg = slashArg(box ? box.value : '');
      if (arg) { runSlash('/code', arg); return; }
      insertInComposer('/code ');
      closeSlash();
      return;
    }
    runSlash(item.cmd, '');
  }
  // Enter with the palette open: the command that was typed runs with its
  // argument, or the item that is highlighted is chosen.
  function runSlashFromBox() {
    var box = $('input');
    var value = box ? String(box.value || '') : '';
    var token = slashToken(value);
    var hasArg = value.indexOf(' ') >= 0;
    if (hasArg) {
      // The person wrote the command and its argument: it runs now.
      if (runSlash(token, slashArg(value))) return;
      // It is not a command of the chat: it is a message (a skill of the
      // workshop, most of the time) and it goes to the agent.
      closeSlash();
      send(value);
      return;
    }
    // A slash alone is not a command yet: the palette closes and nothing
    // is sent (a stray Enter never starts a new conversation).
    if (token === '/') { closeSlash(); return; }
    // The item that is highlighted is chosen.
    var item = slash.items[slash.index];
    if (item) { pickSlash(item); return; }
    if (runSlash(token, '')) return;
    closeSlash();
    send(value);
  }
  // A click outside closes the palette: the keys of the box keep working.
  document.addEventListener('click', function (ev) {
    if (!slashOpen()) return;
    var menu = slashMenu();
    var box = $('input');
    if (menu.contains(ev.target) || (box && box.contains(ev.target))) return;
    closeSlash();
  });

  // ---------- the attachments and the mentions (task #303) ----------
  // A turn can carry context: a note of the vault, a page of a connector or
  // a local file. The pieces of context travel as chips above the box of the
  // message, and they go into the request as the "attachments" of the turn.
  // The "@" mentions are the way of naming a document of the index: the
  // person types "@" and the server offers the notes he has.
  var MAX_ATTACHMENTS = 5;
  var MAX_ATTACHMENT_CHARS = 12000;
  var MAX_FILE_BYTES = 1048576;
  var MENTION_DEBOUNCE_MS = 220;
  var attachments = [];        // the context of the turn: {icon, title, source, content}
  var mention = { open: false, items: [], index: 0, timer: null, token: null };

  function attachmentsBar() { return $('attachments-bar'); }

  // The chips are drawn with elements: the titles of the documents and the
  // names of the files are text, never markup.
  function renderAttachments() {
    var bar = attachmentsBar();
    if (!bar) return;
    bar.textContent = '';
    attachments.forEach(function (item, index) {
      var chip = document.createElement('span');
      chip.className = 'attach-chip';
      chip.setAttribute('role', 'listitem');
      var mark = document.createElement('span');
      mark.className = 'attach-mark';
      mark.textContent = item.icon || '📄';
      chip.appendChild(mark);
      var name = document.createElement('span');
      name.className = 'attach-name';
      name.textContent = String(item.title || '');
      chip.appendChild(name);
      if (item.source) {
        var source = document.createElement('span');
        source.className = 'attach-source';
        source.textContent = '· ' + String(item.source);
        chip.appendChild(source);
      }
      var remove = document.createElement('button');
      remove.className = 'attach-remove';
      remove.type = 'button';
      remove.textContent = '×';
      remove.setAttribute('aria-label', t('chat.attach_remove'));
      remove.addEventListener('click', function () { removeAttachment(index); });
      chip.appendChild(remove);
      bar.appendChild(chip);
    });
    bar.hidden = !attachments.length;
  }

  function removeAttachment(index) {
    if (index < 0 || index >= attachments.length) return;
    attachments.splice(index, 1);
    renderAttachments();
  }

  // A piece of context that travels with the message. There is a limit:
  // five pieces, and the bar says so when there is one too many.
  function addAttachment(item) {
    if (!item) return false;
    if (attachments.length >= MAX_ATTACHMENTS) {
      notice(t('chat.attach_max', { n: MAX_ATTACHMENTS }));
      return false;
    }
    attachments.push(item);
    renderAttachments();
    return true;
  }

  // A local file: only its text is read, and only the beginning of it. A
  // file that is not text comes with its zeroes: it is refused with a
  // sentence, not sent as a wall of rubbish.
  function readAttachedFile(file) {
    if (!file) return;
    if (file.size > MAX_FILE_BYTES) { notice(t('chat.attach_too_large')); return; }
    var reader = new FileReader();
    reader.onerror = function () { notice(t('chat.attach_failed')); };
    reader.onload = function () {
      var text = String(reader.result || '');
      if (text.indexOf('\u0000') >= 0) { notice(t('chat.attach_binary')); return; }
      addAttachment({
        icon: '📄', title: String(file.name || ''), source: '',
        content: text.slice(0, MAX_ATTACHMENT_CHARS)
      });
    };
    reader.readAsText(file);
  }

  function attachFiles(files) {
    var list = Array.prototype.slice.call(files || []);
    list.forEach(function (file) { readAttachedFile(file); });
  }

  // ---------- the mentions of the documents ----------
  function mentionMenu() { return $('mention-menu'); }
  function mentionOpen() { var menu = mentionMenu(); return !!(menu && !menu.hidden); }

  // The word of the box that names a document: an "@" at the beginning of
  // the box or after a space, and the word that follows it (no space in
  // it: "@pricing" is a mention, "a@b.com" is an address).
  function mentionAt(value, caret) {
    var text = String(value == null ? '' : value);
    var end = (typeof caret === 'number' && caret >= 0) ? Math.min(caret, text.length) : text.length;
    var head = text.slice(0, end);
    var at = head.lastIndexOf('@');
    if (at < 0) return null;
    if (at > 0 && !/\s/.test(head.charAt(at - 1))) return null;
    var query = head.slice(at + 1);
    if (/\s/.test(query)) return null;
    return { start: at, end: end, query: query };
  }

  function closeMention() {
    var menu = mentionMenu();
    mention.open = false;
    mention.items = [];
    mention.index = 0;
    mention.token = null;
    if (menu) menu.hidden = true;
    var box = $('input');
    if (box) box.removeAttribute('aria-activedescendant');
  }

  // The item that is highlighted: the arrow keys walk through the menu.
  function setMentionIndex(index) {
    var items = mention.items || [];
    if (!items.length) { mention.index = 0; return; }
    var at = index;
    if (at < 0) at = items.length - 1;
    if (at >= items.length) at = 0;
    mention.index = at;
    var menu = mentionMenu();
    var rows = menu ? menu.querySelectorAll('[role="option"]') : [];
    for (var i = 0; i < rows.length; i++) {
      rows[i].setAttribute('aria-selected', i === at ? 'true' : 'false');
    }
    if (rows[at] && rows[at].scrollIntoView) {
      try { rows[at].scrollIntoView({ block: 'nearest' }); } catch (e) { /* no scroll */ }
    }
    var box = $('input');
    if (box && rows.length) box.setAttribute('aria-activedescendant', 'mention-option-' + at);
  }

  // The menu is drawn with elements: the titles of the documents come from
  // the server, and they are text, never markup.
  function renderMention(docs) {
    var menu = mentionMenu();
    if (!menu) return;
    menu.textContent = '';
    mention.items = [];
    mention.index = 0;
    if (!docs.length) {
      var empty = document.createElement('p');
      empty.className = 'mention-empty';
      empty.textContent = t('chat.mention_empty');
      menu.appendChild(empty);
      return;
    }
    docs.forEach(function (doc) {
      var row = document.createElement('div');
      row.className = 'mention-item';
      row.setAttribute('role', 'option');
      row.setAttribute('id', 'mention-option-' + mention.items.length);
      row.setAttribute('aria-selected', 'false');
      var mark = document.createElement('span');
      mark.className = 'mention-mark';
      mark.textContent = '📚';
      row.appendChild(mark);
      var title = document.createElement('span');
      title.className = 'mention-title';
      title.textContent = String(doc.title || '');
      row.appendChild(title);
      var source = document.createElement('span');
      source.className = 'mention-source';
      source.textContent = String(doc.source || '');
      row.appendChild(source);
      row.addEventListener('click', function () { pickMention(doc); });
      row.addEventListener('mouseenter', function () { setMentionIndex(mention.items.indexOf(doc)); });
      menu.appendChild(row);
      mention.items.push(doc);
    });
    setMentionIndex(0);
  }

  async function loadMentions(query) {
    try {
      var data = await api('/api/brain/documents?q=' + encodeURIComponent(query || '') + '&limit=8');
      var docs = (data && data.documents) || [];
      var menu = mentionMenu();
      if (!menu) return;
      menu.hidden = false;
      mention.open = true;
      renderMention(docs);
    } catch (e) {
      // The server is not there: the mentions go away, the message goes on.
      closeMention();
    }
  }

  // The mentions follow what the person types: the server is asked once
  // the word rests a moment (a request per keystroke is a request too many).
  function scheduleMentions() {
    var box = $('input');
    if (!box) return;
    var found = mentionAt(box.value, box.selectionStart);
    if (!found) { closeMention(); return; }
    mention.token = found;
    if (mention.timer) clearTimeout(mention.timer);
    mention.timer = setTimeout(function () { loadMentions(found.query); }, MENTION_DEBOUNCE_MS);
  }

  // The document the person chose: its text is read and it becomes a chip.
  async function attachDocument(doc) {
    try {
      var data = await api('/api/brain/documents/' + encodeURIComponent(String(doc.id)));
      var note = (data && data.document) || null;
      if (!note) { notice(t('chat.mention_failed')); return; }
      addAttachment({
        icon: '📚',
        title: String(note.title || (doc && doc.title) || ''),
        source: String(note.source || ''),
        content: String(note.content || '')
      });
    } catch (e) {
      notice(t('chat.mention_failed'));
    }
  }

  // The item that the person chose: the word of the mention goes out of the
  // box (the document travels as a chip, not as a word of the message) and
  // the document is read.
  function pickMention(doc) {
    if (!doc) return;
    var box = $('input');
    var token = mention.token;
    if (box && token) {
      var text = String(box.value || '');
      box.value = text.slice(0, token.start) + text.slice(token.end);
    }
    closeMention();
    autosize();
    attachDocument(doc);
  }

  // The keys of the menu of the mentions: the arrow keys walk through it,
  // Tab and Enter choose the document that is highlighted, and Escape
  // closes it. It answers true when it has taken the key.
  function mentionKey(ev) {
    if (!mentionOpen()) return false;
    var mkey = ev.key;
    if (mkey === 'ArrowDown') { ev.preventDefault(); setMentionIndex(mention.index + 1); return true; }
    if (mkey === 'ArrowUp') { ev.preventDefault(); setMentionIndex(mention.index - 1); return true; }
    if (mkey === 'Escape') { ev.preventDefault(); closeMention(); return true; }
    if (mkey === 'Tab') { ev.preventDefault(); pickMention(mention.items[mention.index]); return true; }
    if (mkey === 'Enter' && !ev.shiftKey && !ev.isComposing && mention.items.length) {
      ev.preventDefault();
      pickMention(mention.items[mention.index]);
      return true;
    }
    return false;
  }
  var mentionBox = $('input');
  if (mentionBox) mentionBox.addEventListener('keydown', function (e) {
    mentionKey(e);
  });
  // The mentions follow what the person types.
  if (mentionBox) mentionBox.addEventListener('input', function () {
    scheduleMentions();
  });

  // A click outside closes the menu of the mentions.
  document.addEventListener('click', function (ev) {
    if (!mentionOpen()) return;
    var menu = mentionMenu();
    var box = $('input');
    if (menu.contains(ev.target) || (box && box.contains(ev.target))) return;
    closeMention();
  });

  // The paperclip: it opens the picker of the local files.
  var attachBtn = $('attach-btn');
  if (attachBtn) attachBtn.addEventListener('click', function () {
    var picker = $('attach-file');
    if (picker) picker.click();
  });
  var attachFile = $('attach-file');
  if (attachFile) attachFile.addEventListener('change', function () {
    attachFiles(attachFile.files);
    try { attachFile.value = ''; } catch (e) { /* the browser keeps the file */ }
  });

  // ---------- composer ----------
  function autosize() {
    var t = $('input');
    t.style.height = 'auto';
    t.style.height = Math.min(t.scrollHeight, 220) + 'px';
  }
  function onComposerInput() {
    autosize();
    // A slash at the beginning of the box opens the palette of the commands
    // and of the skills (task #301), and the palette filters as the person
    // types. When the word stops being a slash, the palette goes away.
    var token = slashToken($('input').value);
    if (token) {
      if (slashOpen()) renderSlash(); else openSlash();
    } else if (slashOpen()) {
      closeSlash();
    }
    // The first slash of an empty box: the palette opens and the skills of
    // the workshop are asked for once (the library of prompts is one of the
    // commands of the palette).
    if ($('input').value === '/') {
      loadSlashSkills();
    }
  }
  $('input').addEventListener('input', onComposerInput);
  $('input').addEventListener('keydown', function (e) {
    // The menu of the mentions (task #303) has already taken the key when
    // it was one of its own: the mention that is highlighted is chosen and
    // the message does not go out.
    if (e.defaultPrevented) return;
    // The palette of the slash: the arrow keys walk through it, Tab and
    // Enter choose what is highlighted, and Escape closes it.
    if (slashOpen()) {
      var key = e.key;
      if (key === 'ArrowDown') { e.preventDefault(); setSlashIndex(slash.index + 1); return; }
      if (key === 'ArrowUp') { e.preventDefault(); setSlashIndex(slash.index - 1); return; }
      if (key === 'Escape') { e.preventDefault(); closeSlash(); return; }
      if (key === 'Tab') { e.preventDefault(); pickSlash(slash.items[slash.index]); return; }
      if (key === 'Enter' && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        runSlashFromBox();
        return;
      }
    }
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      var value = $('input').value;
      // A command of the chat, typed by hand, runs instead of being sent as
      // a message ("/new" is not a question for the agent).
      var token = slashToken(value);
      if (token && runSlash(token, slashArg(value))) return;
      send(value);
    }
  });
  $('composer').addEventListener('submit', function (e) {
    e.preventDefault();
    var value = $('input').value;
    // A command of the chat runs instead of being sent as a message, even
    // when the person pressed the button of the send.
    var token = slashToken(value);
    if (token && runSlash(token, slashArg(value))) return;
    send(value);
  });
  $('new-chat').addEventListener('click', function () { if (!state.busy) newChat(); });
  $('provider').addEventListener('change', function () {
    try { localStorage.setItem('chat-provider', $('provider').value); } catch (e) { /* storage off */ }
  });

  // ---------- prompt templates ----------
  // A small library of prompts: the four the app brings and the ones the
  // person writes. The built-in ones name their words in the dictionary
  // (chat.tpl_*), so they speak the language of the person; the custom ones
  // live in this browser (localStorage), never on the server.
  var TEMPLATES_STORAGE = 'cl_custom_prompts';
  var BUILTIN_TEMPLATES = [
    { id: 'day_summary', title: 'chat.tpl_day_summary', text: 'chat.tpl_day_summary_text', key: true },
    { id: 'code_audit', title: 'chat.tpl_code_audit', text: 'chat.tpl_code_audit_text', key: true },
    { id: 'vault_notes', title: 'chat.tpl_vault_notes', text: 'chat.tpl_vault_notes_text', key: true },
    { id: 'plan_task', title: 'chat.tpl_plan_task', text: 'chat.tpl_plan_task_text', key: true }
  ];

  // The templates the person wrote, read from this browser.
  function customTemplates() {
    var raw = [];
    try { raw = JSON.parse(localStorage.getItem(TEMPLATES_STORAGE) || '[]'); } catch (e) { raw = []; }
    if (!Array.isArray(raw)) return [];
    return raw.filter(function (x) {
      return x && typeof x.title === 'string' && x.title.trim() && typeof x.text === 'string' && x.text.trim();
    }).map(function (x) {
      return { id: String(x.id || ''), title: x.title.slice(0, 60), text: x.text.slice(0, 4000) };
    });
  }
  function storeTemplates(list) {
    try { localStorage.setItem(TEMPLATES_STORAGE, JSON.stringify(list)); } catch (e) { /* storage off */ }
  }
  // The words of a template: the dictionary for the built-in ones, the
  // person's own words for the rest.
  function templateWords(tpl) {
    if (!tpl) return { title: '', text: '' };
    if (tpl.key) return { title: t(tpl.title), text: t(tpl.text) };
    return { title: String(tpl.title || ''), text: String(tpl.text || '') };
  }

  function templatesOpen() { return !$('templates-menu').hidden; }
  function openTemplates() {
    renderTemplates();
    $('templates-menu').hidden = false;
    $('templates-btn').setAttribute('aria-expanded', 'true');
  }
  function closeTemplates() {
    $('templates-menu').hidden = true;
    $('templates-btn').setAttribute('aria-expanded', 'false');
  }

  // The menu: the built-in templates, the ones of the person, and the way to
  // save what is in the box as a new one.
  function renderTemplates() {
    var menu = $('templates-menu');
    menu.textContent = '';
    menu.appendChild(el('<div class="templates-head">' + esc(t('chat.templates_builtin')) + '</div>'));
    BUILTIN_TEMPLATES.forEach(function (tpl) { menu.appendChild(templateRow(tpl, false)); });
    var mine = customTemplates();
    menu.appendChild(el('<div class="templates-head">' + esc(t('chat.templates_custom')) + '</div>'));
    if (!mine.length) menu.appendChild(el('<p class="templates-empty">' + esc(t('chat.templates_none')) + '</p>'));
    mine.forEach(function (tpl) { menu.appendChild(templateRow(tpl, true)); });
    menu.appendChild(el('<div class="templates-sep"></div>'));
    var save = el('<button class="templates-save" type="button">' + esc(t('chat.templates_save')) + '</button>');
    save.addEventListener('click', function () { showTemplateForm(); });
    menu.appendChild(save);
  }

  // One row of the menu: the name of the template, and — for the ones the
  // person wrote — the button that throws them away.
  function templateRow(tpl, custom) {
    var words = templateWords(tpl);
    var row = el('<div class="templates-row"></div>');
    var pick = el('<button class="templates-item" type="button">' + esc(words.title) + '</button>');
    pick.addEventListener('click', function () { applyTemplate(words.text); });
    row.appendChild(pick);
    if (custom) {
      var del = el('<button class="templates-del" type="button" title="' + esc(t('chat.templates_delete')) +
        '" aria-label="' + esc(t('chat.templates_delete')) + '">×</button>');
      del.addEventListener('click', function (ev) {
        ev.stopPropagation();
        deleteTemplate(tpl.id, del);
      });
      row.appendChild(del);
    }
    return row;
  }

  // The template lands in the box, and the cursor waits at its end: the
  // person reads it before sending it.
  function applyTemplate(text) {
    closeTemplates();
    var box = $('input');
    box.focus();
    var start = box.selectionStart == null ? box.value.length : box.selectionStart;
    var end = box.selectionEnd == null ? start : box.selectionEnd;
    var before = box.value.slice(0, start);
    var after = box.value.slice(end);
    box.value = before + text + after;
    var pos = before.length + text.length;
    box.setSelectionRange(pos, pos);
    autosize();
  }

  // Throwing a template away asks first: two clicks, no dialog.
  function deleteTemplate(id, btn) {
    if (!btn.dataset.armed) {
      btn.dataset.armed = '1';
      btn.textContent = '!';
      btn.title = t('chat.templates_delete_confirm');
      setTimeout(function () {
        delete btn.dataset.armed;
        btn.textContent = '×';
        btn.title = t('chat.templates_delete');
      }, 3000);
      return;
    }
    storeTemplates(customTemplates().filter(function (x) { return x.id !== id; }));
    renderTemplates();
  }

  // Saving: the text of the box becomes a template with a name of its own.
  function showTemplateForm() {
    var menu = $('templates-menu');
    menu.textContent = '';
    var form = el('<div class="templates-form"></div>');
    var name = el('<input class="templates-name" type="text" maxlength="60" placeholder="' +
      esc(t('chat.templates_name')) + '" aria-label="' + esc(t('chat.templates_name')) + '" />');
    var actions = el('<div class="templates-actions"></div>');
    var ok = el('<button class="templates-ok" type="button">' + esc(t('chat.templates_save_confirm')) + '</button>');
    var cancel = el('<button class="templates-cancel" type="button">' + esc(t('chat.templates_cancel')) + '</button>');
    function save() {
      var body = $('input').value.trim();
      if (!body) { name.focus(); return; }
      var title = name.value.trim() || body.split('\n')[0].slice(0, 60);
      var list = customTemplates();
      list.push({ id: 'c' + Date.now().toString(36), title: title, text: body });
      storeTemplates(list);
      renderTemplates();
    }
    ok.addEventListener('click', save);
    cancel.addEventListener('click', function () { renderTemplates(); });
    name.addEventListener('keydown', function (ev) {
      if (ev.key === 'Enter') { ev.preventDefault(); save(); }
      if (ev.key === 'Escape') { ev.preventDefault(); closeTemplates(); }
    });
    actions.appendChild(ok);
    actions.appendChild(cancel);
    form.appendChild(name);
    form.appendChild(actions);
    menu.appendChild(form);
    name.focus();
  }

  $('templates-btn').addEventListener('click', function (ev) {
    ev.stopPropagation();
    if (templatesOpen()) closeTemplates(); else openTemplates();
  });
  // A click outside closes the menu; the keys of the box keep working.
  document.addEventListener('click', function (ev) {
    if (!templatesOpen()) return;
    var menu = $('templates-menu');
    if (menu.contains(ev.target) || $('templates-btn').contains(ev.target)) return;
    closeTemplates();
  });

  // ---------- keyboard shortcuts ----------
  // The keys that save the hands, in the style of Raycast or Linear: a new
  // chat, the search of the chats, the palette. And the key that gets out of
  // the way: Escape closes what is open and brings the cursor back.
  var IS_MAC = /Mac|iPhone|iPad|iPod/.test(navigator.platform || navigator.userAgent || '');
  function modKey() { return IS_MAC ? '⌘' : 'Ctrl'; }
  function shiftKey() { return IS_MAC ? '⇧' : 'Shift'; }

  // The sheet of shortcuts: what the keys do, in the keyboard of the person.
  function shortcutRows() {
    return [
      { keys: [modKey(), shiftKey(), 'O'], label: 'chat.shortcut_new_chat' },
      { keys: [modKey(), shiftKey(), 'F'], label: 'chat.shortcut_search' },
      { keys: ['/'], label: 'chat.shortcut_templates' },
      { keys: [modKey(), 'K'], label: 'chat.shortcut_palette' },
      { keys: ['Esc'], label: 'chat.shortcut_escape' },
      { keys: ['Enter'], label: 'chat.shortcut_send' }
    ];
  }
  function renderShortcuts() {
    var list = $('shortcuts-list');
    if (!list) return;
    list.textContent = '';
    shortcutRows().forEach(function (row) {
      var li = el('<li class="shortcuts-row"></li>');
      var keys = el('<span class="shortcuts-keys"></span>');
      row.keys.forEach(function (k) { keys.appendChild(el('<kbd class="shortcuts-kbd">' + esc(k) + '</kbd>')); });
      li.appendChild(keys);
      li.appendChild(el('<span class="shortcuts-label">' + esc(t(row.label)) + '</span>'));
      list.appendChild(li);
    });
  }
  function shortcutsOpen() {
    var modal = $('shortcuts-modal');
    return !!modal && !modal.hidden;
  }
  function openShortcuts() {
    renderShortcuts();
    var modal = $('shortcuts-modal');
    if (!modal) return;
    modal.hidden = false;
    var close = $('shortcuts-close');
    if (close) close.focus();
  }
  function closeShortcuts() {
    var modal = $('shortcuts-modal');
    if (modal) modal.hidden = true;
  }
  // The cursor goes back to the box of the message: that is where the hands
  // were and where they have to be.
  function focusComposer() {
    var box = $('input');
    if (box) box.focus();
  }
  // The person is writing: the keys of the page stay out of the way.
  function writing(target) {
    if (!target) return false;
    var tag = (target.tagName || '').toLowerCase();
    return tag === 'input' || tag === 'textarea' || target.isContentEditable === true;
  }

  document.addEventListener('keydown', function (e) {
    // ⌘⇧O / Ctrl+Shift+O: a new chat, with the cursor in the box.
    if ((e.metaKey || e.ctrlKey) && e.shiftKey && (e.key === 'O' || e.key === 'o')) {
      e.preventDefault();
      if (!state.busy) newChat();
      focusComposer();
      return;
    }
    // ⌘⇧F / Ctrl+Shift+F: the search of the chats by topic.
    if ((e.metaKey || e.ctrlKey) && e.shiftKey && (e.key === 'F' || e.key === 'f')) {
      e.preventDefault();
      var search = $('thread-search');
      if (search) {
        search.focus();
        if (search.select) search.select();
      }
      return;
    }
    // Escape: close the menus that are open and go back to the box.
    if (e.key === 'Escape') {
      var closed = false;
      if (shortcutsOpen()) { closeShortcuts(); closed = true; }
      if (templatesOpen()) { closeTemplates(); closed = true; }
      // The palette of the slash closes too (task #301).
      if (slashOpen()) { closeSlash(); closed = true; }
      // The Canvas closes too: the panel is what is open in front of the
      // person, and Escape is the way out of it.
      if (canvasIsOpen()) { closeCanvas(); closed = true; }
      // The workspace of the project closes too (task #272).
      if (projectModalOpen()) { closeProjectWorkspace(); closed = true; }
      // The panel of the Remember action closes too (task #300).
      if (rememberModalOpen()) { closeRemember(); closed = true; }
      if (closed) e.preventDefault();
      focusComposer();
      return;
    }
    // "?": the sheet of shortcuts, for the hands that are not writing.
    if (e.key === '?' && !writing(e.target)) {
      e.preventDefault();
      openShortcuts();
    }
  });

  var shortcutsBtn = $('shortcuts-btn');
  if (shortcutsBtn) shortcutsBtn.addEventListener('click', function () { openShortcuts(); });
  var shortcutsClose = $('shortcuts-close');
  if (shortcutsClose) shortcutsClose.addEventListener('click', function () { closeShortcuts(); focusComposer(); });
  var shortcutsModal = $('shortcuts-modal');
  if (shortcutsModal) {
    shortcutsModal.addEventListener('click', function (e) {
      if (e.target === shortcutsModal) { closeShortcuts(); focusComposer(); }
    });
  }
  // The command palette (⌘K) can ask for the sheet of shortcuts: the pages
  // that have one open it, the others do nothing.
  window.addEventListener('cl:shortcuts', function () { openShortcuts(); });

  // ---------- boot ----------
  // The age of every "last seen" on the page moves every second: it is the
  // difference between an agent that works and one that is stuck.
  setInterval(tickAges, 1000);
  async function boot() {
    var data;
    try {
      data = await api('/api/chat/agents');
    } catch (e) {
      // The roster did not load: the page says what happened instead of
      // showing an empty chat with nobody to talk to.
      notice(e.message);
      return;
    }
    state.agents = data.agents || [];
    state.lead = data.lead;
    state.builtin = !!data.builtin_team;
    state.providers = data.providers || [];
    state.projects = data.projects || [];
    renderProjectPicker();
    var sel = $('provider'), saved = '';
    try { saved = localStorage.getItem('chat-provider') || ''; } catch (e) { /* storage off */ }
    sel.appendChild(el('<option value="">' + esc(t('chat.auto_model')) + '</option>'));
    (data.providers || []).forEach(function (p) {
      if (!p || !p.name || p.name === 'mock') return;
      var o = el('<option value="' + esc(p.name) + '">' + esc(p.name) + (p.available ? '' : esc(t('chat.provider_not_set_up'))) + '</option>');
      sel.appendChild(o);
    });
    sel.value = saved;
    if (sel.value !== saved) sel.value = '';
    renderRail();
    var params = new URLSearchParams(location.search);
    // The setup wizard ends here: the chat opens with the three buttons that
    // start somebody off, instead of the ones for somebody who knows the app.
    state.starter = params.get('starter') === '1';
    var stored = '';
    try { stored = localStorage.getItem('chat-agent') || ''; } catch (e) { /* storage off */ }
    var key = params.get('agent') || stored || state.lead;
    state.current = byKey(key) || byKey(state.lead) || state.agents[0];
    renderHeader();
    var thread = parseInt(params.get('thread') || '', 10);
    if (thread) openThread(thread); else newChat();
    // "Ask" on the dashboard's notes home: the question is put in the box,
    // not sent, so a link alone never spends a call on the user's key.
    var ask = params.get('q');
    if (ask && !thread) { $('input').value = ask.slice(0, 4000); autosize(); }
    // The command palette sends the person here to look for a chat: the
    // search box is what they came for, so it is the one that gets the focus.
    if (params.get('search')) {
      var box = $('thread-search');
      if (box) box.focus();
    }
    loadThreads();
  }

  // The language is the person's choice: when it changes, the page says the
  // same things in the new language. A conversation in progress is left
  // alone; only the words around it are redrawn.
  window.addEventListener('localechange', function () {
    if (window._i18n && window._i18n.apply) window._i18n.apply();
    // The copy buttons are drawn by the page, not by the dictionary: they
    // are told the new word here.
    labelCopyButtons(document);
    // The same for the buttons of the Canvas: they are drawn by the page.
    labelCanvasButtons(document);
    // And for the buttons of the Remember action (task #300).
    labelRememberButtons(document);
    // And for the pill that hands an answer to a code session (task #304).
    labelCodeSessionButtons(document);
    var sel = $('provider');
    if (sel) {
      var keep = sel.value;
      sel.textContent = '';
      sel.appendChild(el('<option value="">' + esc(t('chat.auto_model')) + '</option>'));
      (state.providers || []).forEach(function (p) {
        if (!p || !p.name || p.name === 'mock') return;
        sel.appendChild(el('<option value="' + esc(p.name) + '">' + esc(p.name) +
          (p.available ? '' : esc(t('chat.provider_not_set_up'))) + '</option>'));
      });
      sel.value = keep;
    }
    renderRail();
    if (state.current) { renderHeader(); updateHint(); }
    renderProjectPicker();
    if (!$('messages').children.length) renderEmpty();
    // The sheet of shortcuts is drawn by the page: it says the same things
    // in the new language.
    if (shortcutsOpen()) renderShortcuts();
    // The palette of the slash is drawn by the page: it is told the new
    // word here (task #301).
    if (slashOpen()) renderSlash();
    loadThreads();
  });

  // The words arrive over the network: wait for them, or the page would
  // show keys instead of sentences.
  if (window._i18n && window._i18n.ready) window._i18n.ready().then(boot, boot);
  else boot();
})();
