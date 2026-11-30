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
  var state = { step: 1, connected: false, demo: false };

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

  // Resolves {status, data}; never throws on an HTTP error, so the caller can
  // map it. The body of a POST never carries a key in a URL.
  function api(method, path, body) {
    var opt = { method: method, headers: {} };
    if (body !== undefined) {
      opt.headers['Content-Type'] = 'application/json';
      opt.body = JSON.stringify(body);
    }
    if (method !== 'GET') { var c = csrfToken(); if (c) opt.headers['X-CSRF-Token'] = c; }
    return fetch(path, opt).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (data) {
        return { status: r.status, data: data || {} };
      });
    });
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
      tabs[i].className = 'tab' + (ds === n ? ' current' : (ds < n ? ' done' : ''));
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
      if (r.status !== 200) return;
      var locked = r.data && r.data.keychain === false && r.data.open === false;
      var block = $('passphrase-block');
      if (block) block.hidden = !locked;
    }, function () {});
  }

  function savePassphrase() {
    var field = $('passphrase');
    var value = field.value;
    if (!value) { say('pass-status', t('wizard.pass_empty'), 'bad'); return; }
    var btn = $('save-passphrase');
    btn.disabled = true;
    say('pass-status', '');
    api('POST', '/api/credentials/unlock', { passphrase: value }).then(function (r) {
      field.value = '';
      if (r.status === 200) {
        say('pass-status', t('wizard.pass_ok'), 'ok');
        $('passphrase-block').hidden = true;
      } else if (r.status === 401) {
        say('pass-status', t('wizard.pass_bad'), 'bad');
      } else {
        say('pass-status', t('wizard.pass_failed'), 'bad');
      }
    }).catch(function () {
      say('pass-status', t('wizard.pass_failed'), 'bad');
    }).then(function () { btn.disabled = false; });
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
    req.then(function (r) {
      if (r.status === 200) {
        state.connected = true;
        say('key-status', t('wizard.key_ok'), 'ok');
        showStep(2);
      } else if (r.status === 423) {
        say('key-status', t('wizard.key_locked'), 'bad');
        $('passphrase-block').hidden = false;
      } else if (r.status === 400) {
        say('key-status', t('wizard.key_bad'), 'bad');
      } else {
        say('key-status', t('wizard.key_failed'), 'bad');
      }
    }).catch(function () {
      say('key-status', t('wizard.key_failed'), 'bad');
    }).then(function () { btn.disabled = false; });
  }

  // The free AI that runs on this Mac: the wizard looks for it and takes the
  // model it has. Nothing is asked of the person.
  function checkOllama() {
    var el = $('ollama-state');
    if (el) el.textContent = t('wizard.ollama_looking');
    return api('GET', '/api/onboarding/ollama').then(function (r) {
      if (r.status !== 200) {
        if (el) el.textContent = t('wizard.ollama_missing');
        return null;
      }
      if (el) {
        el.textContent = r.data.running ? t('wizard.ollama_running') : t('wizard.ollama_missing');
      }
      $('connect-ollama').disabled = !r.data.running;
      return r.data;
    }, function () {
      if (el) el.textContent = t('wizard.ollama_missing');
      return null;
    });
  }

  function connectOllama() {
    var btn = $('connect-ollama');
    btn.disabled = true;
    say('ollama-status', '');
    api('POST', '/api/onboarding/connect', { provider: 'ollama' }).then(function (r) {
      if (r.status === 200) {
        state.connected = true;
        say('ollama-status', t('wizard.ollama_ok'), 'ok');
        showStep(2);
      } else {
        say('ollama-status', t('wizard.ollama_failed'), 'bad');
        btn.disabled = false;
      }
    }).catch(function () {
      say('ollama-status', t('wizard.ollama_failed'), 'bad');
      btn.disabled = false;
    });
  }

  // The sample data: the product with fictional notes, no key and no folder.
  function tryDemo() {
    var btn = $('opt-demo');
    btn.disabled = true;
    api('POST', '/api/onboarding/demo', { lang: chosenLocale() }).then(function (r) {
      if (r.status !== 200) {
        fail(t('wizard.demo_failed'));
        btn.disabled = false;
        return;
      }
      state.demo = true;
      // The guide has done its job: the sample notes are the workspace now,
      // and the wizard must not grab the user on every launch.
      api('POST', '/api/onboarding/complete', {}).then(function () { showStep(3); },
                                                        function () { showStep(3); });
    }, function () {
      fail(t('wizard.demo_failed'));
      btn.disabled = false;
    });
  }

  // ---------- step 2: the notes ----------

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
      if (r.status !== 200) return;
      renderVaults(r.data.vaults || []);
    }, function () {});
  }

  function saveNotes() {
    var folder = $('notes-folder').value.trim();
    if (!folder) { say('notes-status', t('wizard.notes_empty'), 'bad'); return; }
    var btn = $('save-notes');
    btn.disabled = true;
    say('notes-status', '');
    api('GET', '/api/library').then(function (cur) {
      var folders = (cur.data.index_folders || []).slice();
      if (folders.indexOf(folder) < 0) folders.push(folder);
      return api('POST', '/api/library', { index_folders: folders });
    }).then(function (r) {
      // A folder that is not there comes back as an error: the step stays
      // open, with this file's own words.
      if (r.status !== 200) throw new Error('not saved');
      // The person's own notes replace the sample ones: two sets of notes in
      // one workspace would make every answer half fiction.
      var clear = state.demo ? api('POST', '/api/onboarding/demo/clear', {}) : Promise.resolve();
      return clear.then(function () { return api('POST', '/api/library/index'); });
    }).then(function () {
      say('notes-status', t('wizard.notes_ok'), 'ok');
      showStep(3);
    }).catch(function () {
      say('notes-status', t('wizard.notes_bad'), 'bad');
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
    $('skip-notes').addEventListener('click', function () { showStep(3); });
    $('next-1').addEventListener('click', function () { showStep(2); });
    $('back-2').addEventListener('click', function () { showStep(1); });
    $('to-chat').addEventListener('click', finish);
    showStep(1);
    loadVaults();
  }

  // The chosen language arrives with the dictionary: wait for it, so the
  // first screen is already in the right language.
  if (window._i18n && window._i18n.ready) window._i18n.ready().then(start, start);
  else if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
