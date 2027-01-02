// The setup wizard (/wizard): three steps, sixty seconds, no jargon.
//
//   1 · Connect your AI — paste a key (Anthropic, OpenAI or MiniMax), use the
//       free AI that runs on this Mac (Ollama), or look around with sample
//       data. The endpoint and the model are the app's own: the person is
//       never asked for a URL, a model name or a budget.
//   2 · Your notes or files (optional) — the folders found in ~/Documents are
//       offered; the path can be typed instead, and the step can be skipped.
//   3 · All set — the chat, with three buttons to start with.
//
// The key:
//   * lives in a type=password field, is sent once in a POST body (never in a
//     URL), and the field is emptied as soon as the request is on its way;
//   * is never written to console, storage, the DOM or an error message: what
//     is shown for a failure comes from this file, not from the server's text.
//
// Server data is untrusted: only written with textContent. No HTML sinks.
(function () {
  'use strict';

  var $ = function (id) { return document.getElementById(id); };
  var state = { step: 1, connected: false, demo: false, aiDone: false, notesDone: false };

  // The words of the page come from its own dictionary (web/i18n/wizard.*.json),
  // so the wizard speaks the language the person chose.
  function t(key, vars) {
    if (window._i18n && window._i18n.t) return window._i18n.t(key, vars);
    return key;
  }

  // The language is the person's choice: the app remembers it. The browser's
  // own language is only the guess for someone who has not chosen yet.
  function chosenLocale() {
    if (window._i18n && window._i18n.getLocale) {
      var l = window._i18n.getLocale();
      if (l === 'es' || l === 'en') return l;
    }
    return /^es\b/i.test((navigator && navigator.language) || '') ? 'es' : 'en';
  }

  function csrfToken() {
    var m = /(?:^|;\s*)ops_csrf=([^;]+)/.exec(document.cookie || '');
    if (!m) return '';
    try { return decodeURIComponent(m[1]); } catch (e) { return m[1]; }
  }

  // The one door to the server. It resolves {status, ok, data}; the body of a
  // POST never carries a key in a URL.
  //
  // A request that fails (no network, or a server that does not answer) is
  // rejected with a sentence in the language of the person: the wizard never
  // waits forever and never fails in silence. An answer that is not a
  // success is rejected too, and the status travels with the error, so the
  // caller can say what it means (a passphrase that does not open the file,
  // a key that was not accepted).
  var REQUEST_MS = 20000;   // a request that takes longer is not coming
  async function api(method, path, body) {
    var opt = { method: method, headers: {} };
    if (body !== undefined) {
      opt.headers['Content-Type'] = 'application/json';
      opt.body = JSON.stringify(body);
    }
    if (method !== 'GET') { var c = csrfToken(); if (c) opt.headers['X-CSRF-Token'] = c; }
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
      throw new Error(ctrl && e && e.name === 'AbortError' ? t('wizard.err_timeout') : t('wizard.err_network'));
    } finally {
      if (timer) clearTimeout(timer);
    }
    // The body of an error is not always JSON (the error page of a proxy):
    // the parse is inside a try, so it never crashes the wizard.
    var data = null;
    try { data = await r.json(); } catch (e) { data = null; }
    // The status is read here, so no caller can forget it.
    if (!r.ok) {
      var err = new Error(t('wizard.err_server', { status: r.status }));
      err.status = r.status;
      throw err;
    }
    if (data && data.ok === false) {
      var refused = new Error(t('wizard.err_request', { msg: String(data.message || data.error || '') }));
      refused.status = r.status;
      throw refused;
    }
    return { status: r.status, ok: r.ok, data: data || {} };
  }

  function say(id, text, kind) {
    var el = $(id);
    if (!el) return;
    el.textContent = text || '';
    el.className = 'status' + (kind ? ' ' + kind : '');
  }

  // The one thing that went wrong, said in this file's own words.
  function fail(text) {
    var el = $('global-error');
    if (!el) return;
    el.textContent = text || '';
    el.hidden = false;
  }

  // ---------- the progress bar ----------
  //
  // The bar does not count the steps of this page: it counts the checks of
  // the install, the same ones the setup page shows. A step that only looks
  // done would move the bar without the app being any more ready — and the
  // number is the one the person is asked to trust.
  function stepDone(n) {
    if (n === 1) return state.aiDone;
    if (n === 2) return state.notesDone;
    return false;
  }

  function renderProgress(d) {
    var pct = Math.max(0, Math.min(100, Number(d.percent) || 0));
    var left = d.missing || [];
    var names = left.map(function (m) { return m.label; });

    var fill = $('prog-fill');
    if (fill) fill.style.width = pct + '%';
    var track = $('prog-track');
    if (track) {
      track.setAttribute('aria-valuenow', String(pct));
      track.className = 'prog__track' + (pct >= 100 ? ' full' : '');
    }
    var num = $('prog-pct');
    if (num) num.textContent = pct + ' %';

    var line = $('prog-missing');
    if (line) {
      line.textContent = names.length
        ? t('wizard.prog_left', { n: names.length, items: names.join(' · ') })
        : t('wizard.prog_done');
      line.hidden = false;
    }

    // Which steps are really done: the AI is connected, the notes are read.
    var ids = left.map(function (m) { return m.id; });
    state.aiDone = ids.indexOf('provider') < 0;
    state.notesDone = ids.indexOf('documents') < 0 && ids.indexOf('vault') < 0;
    // "Your key stays too" only when there is a key: with the sample notes
    // or without connecting, the line would speak of a key nobody gave.
    var keyLine = $('step3-key');
    if (keyLine) keyLine.hidden = !state.aiDone;

    // The sentence of the last step, where the person decides what is next.
    var s3 = $('step3-status');
    if (s3) {
      s3.textContent = names.length
        ? t('wizard.step3_left', { n: names.length, items: names.join(' · ') })
        : t('wizard.prog_done');
      s3.hidden = false;
    }
    showStep(state.step);
    return pct;
  }

  function loadProgress() {
    return api('GET', '/api/onboarding/progress').then(function (r) {
      renderProgress(r.data || {});
      return r.data || {};
    }, function (e) {
      // The bar could not be loaded: it says so, instead of showing a 0 %
      // that is a lie (or a 100 % that is worse).
      var line = $('prog-missing');
      if (line) {
        line.textContent = (e && e.message) || t('wizard.err_network');
        line.hidden = false;
      }
      return null;
    });
  }

  // The index runs in the background: the bar follows it until the setup is
  // ready, and stops on its own — it never waits forever.
  var PROGRESS_POLL_MS = 2500;
  var PROGRESS_POLL_MAX = 24;      // one minute
  var progressPoll = null;

  function stopProgressPoll() {
    if (progressPoll) { clearTimeout(progressPoll); progressPoll = null; }
  }

  function pollProgress() {
    stopProgressPoll();
    var tries = 0;
    var tick = function () {
      tries += 1;
      loadProgress().then(function (d) {
        if (!d || d.ready || tries >= PROGRESS_POLL_MAX) { progressPoll = null; return; }
        progressPoll = setTimeout(tick, PROGRESS_POLL_MS);
      });
    };
    progressPoll = setTimeout(tick, PROGRESS_POLL_MS);
  }

  // ---------- the three steps ----------

  function showStep(n) {
    state.step = n;
    [1, 2, 3].forEach(function (i) {
      var section = $('step-' + i);
      if (section) section.hidden = i !== n;
    });
    var tabs = document.querySelectorAll('.tab');
    for (var i = 0; i < tabs.length; i++) {
      var ds = parseInt(tabs[i].getAttribute('data-step'), 10);
      var real = stepDone(ds);
      tabs[i].className = 'tab' + (ds === n ? ' current' : '') +
                          (ds < n || real ? ' done' : '');
      var num = tabs[i].querySelector('.num');
      if (num) num.textContent = (real && ds !== n) ? '✓' : String(ds);
    }
    window.scrollTo(0, 0);
  }

  function showPanel(name) {
    ['key-panel', 'ollama-panel'].forEach(function (id) {
      var el = $(id);
      if (el) el.hidden = id !== name;
    });
  }

  // ---------- step 1: the AI ----------

  // The key goes to the keychain (or the encrypted file). On a Mac without a
  // keychain the vault needs a passphrase first: ask for it before the key is
  // sent, so it never has to be pasted twice.
  function loadVaultState() {
    return api('GET', '/api/credentials').then(function (r) {
      var locked = r.data && r.data.keychain === false && r.data.open === false;
      var block = $('passphrase-block');
      if (block) block.hidden = !locked;
    }, function (e) {
      // The state of the vault is unknown: the person is told, instead of
      // being left waiting for a password box that may never come.
      fail(e.message || t('wizard.err_network'));
    });
  }

  function savePassphrase() {
    var field = $('passphrase');
    var value = field.value;
    if (!value) { say('pass-status', t('wizard.pass_empty'), 'bad'); return; }
    var btn = $('save-passphrase');
    btn.disabled = true;
    say('pass-status', '');
    var req = api('POST', '/api/credentials/unlock', { passphrase: value });
    field.value = '';   // the passphrase is on its way: do not keep it in the page
    value = '';
    req.then(function () {
      say('pass-status', t('wizard.pass_ok'), 'ok');
      $('passphrase-block').hidden = true;
    }).catch(function (e) {
      // The server did not answer, or it refused the passphrase: the person
      // is told which of the two it was, in their language.
      say('pass-status', e && e.status === 401 ? t('wizard.pass_bad')
                                               : ((e && e.message) || t('wizard.pass_failed')), 'bad');
    }).finally(function () { btn.disabled = false; });
  }

  function saveKey() {
    var field = $('api-key');
    var value = field.value.trim();
    if (!value) { say('key-status', t('wizard.key_empty'), 'bad'); return; }
    var provider = $('provider').value;
    var btn = $('save-key');
    btn.disabled = true;
    say('key-status', '');
    var req = api('POST', '/api/onboarding/connect', { provider: provider, api_key: value });
    field.value = '';   // the key is in flight; do not keep it in the page
    value = '';
    req.then(function () {
      state.connected = true;
      say('key-status', t('wizard.key_ok'), 'ok');
      showStep(2);
      loadProgress();
    }).catch(function (e) {
      // The key was not accepted (or the server did not answer): the person
      // is told which of the two it was, in their language.
      var status = e && e.status;
      if (status === 423) {
        say('key-status', t('wizard.key_locked'), 'bad');
        $('passphrase-block').hidden = false;
      } else if (status === 400) {
        say('key-status', t('wizard.key_bad'), 'bad');
      } else {
        say('key-status', (e && e.message) || t('wizard.key_failed'), 'bad');
      }
    }).finally(function () { btn.disabled = false; });
  }

  // The free AI that runs on this Mac: the wizard looks for it and takes the
  // model it has. Nothing is asked of the person.
  function checkOllama() {
    var el = $('ollama-state');
    if (el) el.textContent = t('wizard.ollama_looking');
    return api('GET', '/api/onboarding/ollama').then(function (r) {
      if (el) {
        el.textContent = r.data.running ? t('wizard.ollama_running') : t('wizard.ollama_missing');
      }
      $('connect-ollama').disabled = !r.data.running;
      return r.data;
    }, function (e) {
      // The server is not there: the line says so, in the language of the
      // person (and not "Ollama is missing", which would be a wrong guess).
      if (el) el.textContent = (e && e.message) || t('wizard.err_network');
      return null;
    });
  }

  function connectOllama() {
    var btn = $('connect-ollama');
    btn.disabled = true;
    say('ollama-status', '');
    api('POST', '/api/onboarding/connect', { provider: 'ollama' }).then(function () {
      state.connected = true;
      say('ollama-status', t('wizard.ollama_ok'), 'ok');
      showStep(2);
      loadProgress();
    }).catch(function (e) {
      say('ollama-status', (e && e.message) || t('wizard.ollama_failed'), 'bad');
    }).finally(function () { btn.disabled = false; });
  }

  // The sample data: the product with fictional notes, no key and no folder.
  function tryDemo() {
    var btn = $('opt-demo');
    btn.disabled = true;
    api('POST', '/api/onboarding/demo', { lang: chosenLocale() }).then(function () {
      state.demo = true;
      // The guide has done its job: the sample notes are the workspace now,
      // and the wizard must not grab the user on every launch.
      api('POST', '/api/onboarding/complete', {}).then(function () { showStep(3); loadProgress(); },
                                                        function () { showStep(3); loadProgress(); });
    }).catch(function (e) {
      fail((e && e.message) || t('wizard.demo_failed'));
    }).finally(function () { btn.disabled = false; });
  }

  // ---------- step 2: the notes ----------

  // The native folder picker of the desktop app, behind the "Choose…" button
  // of the folder fields. In a browser there is no such dialog: the buttons
  // are not added and the path is typed instead.
  function addFolderPickers() {
    var ipc = window.__TAURI_INTERNALS__;
    if (!ipc || typeof ipc.invoke !== 'function') return;
    ['notes-folder', 'write-folder'].forEach(function (id) {
      var input = $(id);
      if (!input || !input.parentNode) return;
      var wrap = document.createElement('div');
      wrap.className = 'picker';
      input.parentNode.insertBefore(wrap, input);
      wrap.appendChild(input);
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'ghost';
      btn.textContent = t('wizard.choose');
      btn.addEventListener('click', function () {
        btn.disabled = true;
        ipc.invoke('pick_folder', {}).then(function (path) {
          if (path) input.value = path;
        }, function () {
          say('notes-status', t('wizard.choose_failed'), 'bad');
        }).then(function () { btn.disabled = false; });
      });
      btn.disabled = input.disabled;
      wrap.appendChild(btn);
    });
  }

  // The folders this Mac already has: an Obsidian vault first, then any
  // other folder with notes in it. The person picks one instead of typing a
  // path they do not know.
  function renderVaults(vaults) {
    var box = $('vaults');
    var list = $('vault-list');
    if (!box || !list) return;
    list.textContent = '';
    if (!vaults || !vaults.length) { box.hidden = true; return; }
    box.hidden = false;
    vaults.forEach(function (v) {
      var b = document.createElement('button');
      b.type = 'button';
      b.className = 'vault';
      var name = document.createElement('span');
      name.className = 'vault-name';
      name.textContent = v.name || v.path;
      var path = document.createElement('span');
      path.className = 'vault-path';
      path.textContent = v.path;
      b.appendChild(name);
      b.appendChild(path);
      b.addEventListener('click', function () { $('notes-folder').value = v.path; });
      list.appendChild(b);
    });
  }

  function loadVaults() {
    return api('GET', '/api/onboarding/vaults').then(function (r) {
      renderVaults(r.data.vaults || []);
    }, function (e) {
      // The folders did not come: the person is told (the step can still be
      // done by typing the path).
      fail(e.message || t('wizard.err_network'));
    });
  }

  // The folder where ConductLoop writes its own notes (the daily briefing,
  // the notes of the agents). It is a folder of its own: the app never
  // writes into the notes of the person.
  function loadWriteVault() {
    return api('GET', '/api/library').then(function (r) {
      var field = $('write-folder');
      if (field && !field.value) field.value = r.data.write_vault || '';
      // The folder comes from the environment: it is not ours to change.
      var locked = r.data.write_vault_source === 'env';
      if (field) field.disabled = locked;
      var tick = $('create-folder');
      if (tick) tick.disabled = locked;
      var note = $('write-note');
      if (note && locked) {
        note.textContent = t('wizard.write_env');
        note.hidden = false;
      }
    }, function () {
      // The current folder is unknown: the field stays empty and the person
      // types one, or leaves it as it is.
    });
  }

  function saveNotes() {
    var folder = $('notes-folder').value.trim();
    var write = ($('write-folder') && $('write-folder').value || '').trim();
    if (!folder && !write) { say('notes-status', t('wizard.notes_empty'), 'bad'); return; }
    var btn = $('save-notes');
    btn.disabled = true;
    say('notes-status', '');
    api('GET', '/api/library').then(function (cur) {
      var body = {};
      if (folder) {
        var folders = (cur.data.index_folders || []).slice();
        if (folders.indexOf(folder) < 0) folders.push(folder);
        body.index_folders = folders;
      }
      if (write && cur.data.write_vault_source !== 'env') {
        body.write_vault = write;
        body.create_write_vault = !!($('create-folder') && $('create-folder').checked);
      }
      return api('POST', '/api/library', body);
    }).then(function () {
      if (!folder) {
        // Only the folder of the app's own notes was set: there is nothing
        // to read, so nothing to index.
        say('notes-status', t('wizard.notes_ok'), 'ok');
        showStep(3);
        loadProgress();
        return null;
      }
      // The person's own notes replace the sample ones: two sets of notes in
      // one workspace would make every answer half fiction.
      var clear = state.demo ? api('POST', '/api/onboarding/demo/clear', {}) : Promise.resolve();
      return clear.then(function () { return api('POST', '/api/library/index'); });
    }).then(function () {
      if (!folder) return null;
      say('notes-status', t('wizard.notes_ok'), 'ok');
      showStep(3);
      loadProgress();
      // The index runs in the background: the bar follows it until the notes
      // are really read.
      pollProgress();
    }).catch(function (e) {
      // The failure is said in the language of the person.
      say('notes-status', (e && e.message) || t('wizard.notes_bad'), 'bad');
    }).finally(function () {
      // The button comes back: a failure never leaves the step stuck.
      btn.disabled = false;
    });
  }

  // ---------- step 3: ready ----------

  function finish() {
    // The onboarding is done: the wizard does not grab the user again.
    api('POST', '/api/onboarding/complete', {}).then(function () {
      window.location.replace('/chat?agent=brain&starter=1');
    }, function () {
      window.location.replace('/chat?agent=brain&starter=1');
    });
  }

  // ---------- boot ----------

  function start() {
    $('opt-key').addEventListener('click', function () {
      showPanel('key-panel');
      loadVaultState();
      $('api-key').focus();
    });
    $('opt-ollama').addEventListener('click', function () {
      showPanel('ollama-panel');
      checkOllama();
    });
    $('opt-demo').addEventListener('click', tryDemo);
    $('save-key').addEventListener('click', saveKey);
    $('save-passphrase').addEventListener('click', savePassphrase);
    $('connect-ollama').addEventListener('click', connectOllama);
    $('check-ollama').addEventListener('click', checkOllama);
    $('save-notes').addEventListener('click', saveNotes);
    $('skip-notes').addEventListener('click', function () { showStep(3); loadProgress(); });
    $('next-1').addEventListener('click', function () { showStep(2); });
    $('back-2').addEventListener('click', function () { showStep(1); });
    $('to-chat').addEventListener('click', finish);
    showStep(1);
    loadVaults();
    loadWriteVault();
    addFolderPickers();
    // The bar says where the setup is before anything is done: the person
    // sees how much is left before they start.
    loadProgress();
  }

  // The chosen language arrives with the dictionary: wait for it, so the
  // first screen is already in the right language.
  if (window._i18n && window._i18n.ready) window._i18n.ready().then(start, start);
  else if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
