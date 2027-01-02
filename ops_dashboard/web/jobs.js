// The jobs of the app: what they are, how the last run went, and the button
// that runs one now.
//
// The words are the person's: every word the page writes comes from the
// dictionary (i18n/jobs.<locale>.json), and the page repaints itself when
// the language changes. The times ("hace 2 minutos", "2 minutes ago") are the
// browser's own, so they need no words of ours.
(function () {
  'use strict';

  var jobs = [];
  var tickers = [];
  var budget = null;
  var listFailed = false;
  // The summary of the morning: the document the person copies.
  var morning = { markdown: '', date: '' };

  function t(key, vars) {
    if (window._i18n && window._i18n.t) return window._i18n.t(key, vars);
    return key;
  }

  function whenWords(fn) {
    var go = function () {
      if (window._i18n && window._i18n.ready) window._i18n.ready().then(fn, fn);
      else fn();
    };
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', go);
    else go();
  }

  // Job names and error messages end up in innerHTML: escape them.
  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  // The name of each job, in the language of the person. The keys are
  // written out: a key built by concatenation would be a key nobody checks.
  var JOB_KEYS = {
    backup: 'jobs.job_backup',
    learning_maintenance: 'jobs.job_learning_maintenance',
    briefing: 'jobs.job_briefing',
    heartbeat: 'jobs.job_heartbeat',
    goal_work: 'jobs.job_goal_work',
    goal_runs: 'jobs.job_goal_runs',
    obsidian_export: 'jobs.job_obsidian_export',
    analytics_poll: 'jobs.job_analytics_poll',
    library_index: 'jobs.job_library_index',
    daily_note: 'jobs.job_daily_note'
  };

  function labelFor(name) {
    var key = JOB_KEYS[name];
    if (!key) return name;
    var word = t(key);
    // The dictionary does not know this job yet: show the name, not the key.
    return word === key ? name : word;
  }

  function stateLabel(state) {
    if (state === 'ok') return t('jobs.state_ok');
    if (state === 'error') return t('jobs.state_error');
    if (state === 'overdue') return t('jobs.state_overdue');
    if (state === 'off') return t('jobs.state_off');
    return t('jobs.state_never');
  }

  // Why the run happened: on its schedule, because it missed a slot while
  // the app was closed, or because the person asked for it. The keys are
  // written out: a key built by concatenation would be a key nobody checks.
  var KIND_KEYS = {
    scheduled: 'jobs.run_scheduled',
    catchup: 'jobs.run_catchup',
    manual: 'jobs.run_manual',
    external: 'jobs.run_external'
  };

  function kindLabel(kind) {
    var key = KIND_KEYS[kind];
    if (!key) return '';
    var word = t(key);
    return word === key ? '' : word;
  }

  // Who did the run: the thread of the app, the daemon that launchd keeps
  // alive, or a scheduled script of the machine. The keys are written out:
  // a key built by concatenation would be a key nobody checks.
  var TICKER_KEYS = {
    app: 'jobs.ticker_by_app',
    daemon: 'jobs.ticker_by_daemon',
    script: 'jobs.ticker_by_script'
  };

  function tickerLabel(ticker) {
    var key = TICKER_KEYS[ticker];
    if (!key) return '';
    var word = t(key);
    return word === key ? '' : word;
  }

  // "3 minutes ago" in the language the person chose, without a word of our
  // own: the browser knows how to say it.
  function ago(ts) {
    if (!ts) return '';
    var locale = (window._i18n && window._i18n.getLocale) ? window._i18n.getLocale() : 'en';
    var secs = Math.max(0, Math.round((Date.now() / 1000) - ts));
    var value = -secs, unit = 'second';
    if (secs >= 86400) { value = -Math.round(secs / 86400); unit = 'day'; }
    else if (secs >= 3600) { value = -Math.round(secs / 3600); unit = 'hour'; }
    else if (secs >= 60) { value = -Math.round(secs / 60); unit = 'minute'; }
    try {
      return new Intl.RelativeTimeFormat(locale, { numeric: 'auto' }).format(value, unit);
    } catch (e) {
      return t('jobs.never');
    }
  }

  function duration(ms) {
    if (ms == null) return '';
    if (ms < 1000) return ms + ' ms';
    return (ms / 1000).toFixed(1) + ' s';
  }

  // Who is ticking: the app and the daemon (task #175). The daemon ticks
  // whether the window is open or not, so the panel can say which process
  // did the work.
  function renderTickers() {
    var el = document.getElementById('tickers');
    if (!el) return;
    if (!tickers.length) {
      el.innerHTML = '<span class="hint">' + esc(t('jobs.no_tickers')) + '</span>';
      return;
    }
    el.innerHTML = tickers.map(function (tk) {
      var last = tk.last || {};
      var meta = last.ran_at
        ? esc(t('jobs.last_tick')) + ' ' + esc(ago(last.ran_at))
        : esc(t('jobs.never'));
      var did = tk.did ? '<div class="job-did">' + esc(tk.did) + '</div>' : '';
      var msg = tk.message ? '<div class="job-error">' + esc(tk.message) + '</div>' : '';
      return '<div class="job"><div>' +
        '<div class="job-name">' + esc(tk.label || tk.name) + '</div>' +
        '<div class="job-meta">' + meta + '</div>' + did + msg +
        '</div><div class="job-side">' +
        '<span class="badge ' + esc(tk.state) + '">' + esc(stateLabel(tk.state)) + '</span>' +
        '</div></div>';
    }).join('');
  }

  // The cap of the day: what the person allowed, what the loop spent and
  // what is left of it (task #179). The money of the loop is one account:
  // the sessions and the jobs of the agent.
  function money(cents) {
    return (Number(cents || 0) / 100).toFixed(2) + ' €';
  }

  function renderBudget() {
    var cap = document.getElementById('b-cap');
    var spent = document.getElementById('b-spent');
    var left = document.getElementById('b-left');
    if (!cap || !spent || !left) return;
    if (!budget) {
      cap.textContent = '—';
      spent.textContent = '—';
      left.textContent = '—';
      return;
    }
    var c = Number(budget.cap_cents) || 0;
    cap.textContent = c > 0 ? money(c) : t('jobs.budget_none');
    spent.textContent = money(budget.spent_cents);
    left.textContent = c > 0 ? money(budget.left_cents) : t('jobs.budget_none');
    var field = document.getElementById('cap-budget');
    if (field && document.activeElement !== field) {
      field.value = c > 0 ? (c / 100).toFixed(2) : '0';
    }
    markPreset(c);
  }

  // The quick cap that is the cap of the day right now is the one that
  // looks like the chosen one: the person sees where the money stands.
  function markPreset(cents) {
    var box = document.getElementById('cap-presets');
    if (!box) return;
    var buttons = box.querySelectorAll('button[data-cents]');
    for (var i = 0; i < buttons.length; i++) {
      var value = parseInt(buttons[i].getAttribute('data-cents'), 10);
      buttons[i].classList.toggle('on', value === cents);
    }
  }

  function render() {
    renderTickers();
    renderBudget();
    var counts = { ok: 0, error: 0, never: 0, overdue: 0 };
    jobs.forEach(function (j) { counts[j.state] = (counts[j.state] || 0) + 1; });
    document.getElementById('c-ok').textContent = counts.ok;
    document.getElementById('c-error').textContent = counts.error;
    document.getElementById('c-overdue').textContent = counts.overdue;
    document.getElementById('c-never').textContent = counts.never;

    var el = document.getElementById('list');
    if (listFailed) {
      el.innerHTML = '<span class="hint">' + esc(t('jobs.could_not_load')) + '</span>';
      return;
    }
    if (!jobs.length) {
      el.innerHTML = '<span class="hint">' + esc(t('jobs.no_jobs')) + '</span>';
      return;
    }
    el.innerHTML = jobs.map(function (j) {
      var last = j.last;
      var meta = '<code>' + esc(j.cron) + '</code>';
      if (last && last.ran_at) {
        meta += ' &middot; ' + esc(t('jobs.last_run')) + ' ' + esc(ago(last.ran_at));
        if (last.duration_ms != null) meta += ' &middot; ' + esc(duration(last.duration_ms));
      } else {
        meta += ' &middot; ' + esc(t('jobs.never'));
      }
      if (j.failures_7d) meta += ' &middot; ' + esc(t('jobs.failed_n_times', { n: j.failures_7d }));
      var why = (last && last.kind) ? kindLabel(last.kind) : '';
      if (why) meta += ' &middot; ' + esc(why);
      // Who ran it: the app, the daemon or a script of the machine.
      var who = (last && last.ticker) ? tickerLabel(last.ticker) : '';
      if (who) meta += ' &middot; ' + esc(who);
      var err = (last && last.error) ? '<div class="job-error">' + esc(last.error) + '</div>' : '';
      // What the run said it did: "rows saved: 12". The words are the
      // server's, in the language of the person.
      var did = j.did ? '<div class="job-did">' + esc(j.did) + '</div>' : '';
      // A job of the agent says what it moved and what it cost.
      var agent = '';
      if (j.agent) {
        var bits = [];
        if (j.metric) bits.push(esc(t('jobs.moved')) + ': ' + esc(j.metric));
        if (j.cost_cents) bits.push(esc(t('jobs.cost')) + ': ' + esc(j.cost_eur) + ' €');
        if (j.task) bits.push(esc(t('jobs.runs')) + ': ' + esc(j.task));
        if (bits.length) agent = '<div class="job-did">' + bits.join(' &middot; ') + '</div>';
      }
      // The switch of the person: a job of the agent that is off never starts.
      var knob = j.agent
        ? '<label class="switch"><input type="checkbox" data-toggle="' + esc(j.name) + '"' +
          (j.enabled ? ' checked' : '') + '><span>' + esc(t('jobs.switch')) + '</span></label>'
        : '';
      return '<div class="job"><div>' +
        '<div class="job-name">' + esc(j.external ? (j.label || j.name) : labelFor(j.name)) + '</div>' +
        '<div class="job-meta">' + meta + '</div>' + did + agent + err +
        '</div><div class="job-side">' +
        '<span class="badge ' + esc(j.state) + '">' + esc(stateLabel(j.state)) + '</span>' +
        knob +
        // A scheduled script is run by launchd, not by the app: no button.
        (j.external ? '' : '<button data-run="' + esc(j.name) + '">' + esc(t('jobs.run_now')) + '</button>') +
        '</div></div>';
    }).join('');
  }

  async function load() {
    try {
      var r = await fetch('/api/system-jobs');
      var d = await r.json();
      jobs = (d && d.jobs) ? d.jobs : [];
      tickers = (d && d.tickers) ? d.tickers : [];
      budget = (d && d.budget) ? d.budget : null;
      listFailed = false;
      render();
    } catch (e) {
      listFailed = true;
      render();
    }
  }

  document.getElementById('list').addEventListener('click', async function (ev) {
    var btn = ev.target.closest('button[data-run]');
    if (!btn) return;
    var name = btn.getAttribute('data-run');
    btn.disabled = true;
    try {
      var r = await fetch('/api/system-jobs/' + encodeURIComponent(name) + '/run', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}'
      });
      var d = await r.json();
      await load();
      if (d && d.ok) notify(t('jobs.ran_ok', { name: labelFor(name) }));
      else notifyError(t('jobs.ran_error', {
        name: labelFor(name),
        msg: (d && (d.message || (d.result && d.result.error))) || 'error'
      }));
    } catch (e) {
      notifyError(t('jobs.ran_error', { name: labelFor(name), msg: e.message }));
    } finally {
      btn.disabled = false;
    }
  });

  whenWords(function () {
    // When the person switches the language, the words around the page
    // change too — and the summary of the morning is written by the server
    // in that language, so it is asked again.
    if (window._i18n && window._i18n.onLocaleChange) window._i18n.onLocaleChange(function () {
      render();
      loadMorning();
    });
    load();
    loadMorning();
  });

  // ── the cap of the day ───────────────────────────────────────────────

  // The cap: the money the loop may spend in one day. The person sets it
  // here; the sessions of the loop and the jobs of the agent obey it.
  //
  // One click is enough: the quick caps (€2, €5, €10 and no cap at all)
  // put the number in the field and save it, without typing. A cap of 0
  // is not a cap: it is the loop spending what the work needs.
  var budgetForm = document.getElementById('budget-form');
  var presets = document.getElementById('cap-presets');

  async function saveCap(cents) {
    var said = document.getElementById('cap-said');
    if (said) said.textContent = t('jobs.cap_saving');
    try {
      var r = await fetch('/api/agent-jobs/budget', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ cents: cents })
      });
      var d = await r.json();
      await load();
      if (d && d.ok) {
        if (said) {
          said.textContent = cents > 0
            ? t('jobs.cap_saved', { amount: money(d.app_budget_cents) })
            : t('jobs.cap_removed');
        }
        return true;
      }
      if (said) said.textContent = t('jobs.cap_failed', { msg: (d && d.message) || 'error' });
    } catch (e) {
      if (said) said.textContent = t('jobs.cap_failed', { msg: e.message });
    }
    return false;
  }

  if (budgetForm) {
    budgetForm.addEventListener('submit', async function (ev) {
      ev.preventDefault();
      var value = parseFloat(document.getElementById('cap-budget').value);
      var cents = Math.round((isNaN(value) ? 0 : value) * 100);
      if (cents < 0) cents = 0;
      await saveCap(cents);
    });
  }

  // The quick caps: one click sets the cap of the day.
  if (presets) {
    presets.addEventListener('click', async function (ev) {
      var btn = ev.target && ev.target.closest ? ev.target.closest('button[data-cents]') : null;
      if (!btn) return;
      ev.preventDefault();
      var cents = parseInt(btn.getAttribute('data-cents'), 10);
      if (isNaN(cents) || cents < 0) return;
      var field = document.getElementById('cap-budget');
      if (field) field.value = cents > 0 ? (cents / 100).toFixed(2) : '0';
      btn.disabled = true;
      try {
        await saveCap(cents);
      } finally {
        btn.disabled = false;
      }
    });
  }

  // ── the summary of the morning ────────────────────────────────────────

  // The night the person slept through, as the document they paste into
  // their notes or into Slack: the numbers and the text, in Markdown.
  function morningCounts(summary) {
    var sessions = document.getElementById('m-sessions');
    var tasks = document.getElementById('m-tasks');
    var ran = document.getElementById('m-jobs');
    var cost = document.getElementById('m-cost');
    if (!sessions || !tasks || !ran || !cost) return;
    if (!summary) {
      sessions.textContent = '—';
      tasks.textContent = '—';
      ran.textContent = '—';
      cost.textContent = '—';
      return;
    }
    sessions.textContent = summary.sessions || 0;
    tasks.textContent = summary.tasks || 0;
    ran.textContent = summary.jobs || 0;
    cost.textContent = money(summary.cost_cents);
  }

  async function loadMorning() {
    var text = document.getElementById('morning-text');
    var said = document.getElementById('morning-said');
    if (!text) return;
    try {
      var r = await fetch('/api/morning-summary');
      var d = await r.json();
      if (!d || !d.ok) {
        morning.markdown = '';
        text.textContent = '';
        morningCounts(null);
        if (said) said.textContent = t('jobs.morning_failed');
        return;
      }
      morning.markdown = d.markdown || '';
      morning.date = d.date || '';
      morningCounts(d.summary || {});
      text.textContent = morning.markdown;
      if (said) said.textContent = '';
    } catch (e) {
      morning.markdown = '';
      text.textContent = '';
      morningCounts(null);
      if (said) said.textContent = t('jobs.morning_failed');
    }
  }

  // The copy: what lands in the clipboard is the document, not the page.
  function copyOld(text) {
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

  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      // The clipboard of the browser may refuse (the page is not secure,
      // the permission was not given): the old way is tried then.
      return navigator.clipboard.writeText(text).catch(function () {
        return copyOld(text);
      });
    }
    return copyOld(text);
  }

  // When the clipboard is not there at all, the text is selected instead:
  // the person copies it with the keys of the keyboard.
  function selectMorning() {
    var text = document.getElementById('morning-text');
    if (!text || !window.getSelection) return;
    try {
      var range = document.createRange();
      range.selectNodeContents(text);
      var sel = window.getSelection();
      sel.removeAllRanges();
      sel.addRange(range);
    } catch (e) { /* the browser will not: the person copies it by hand */ }
  }

  var copyBtn = document.getElementById('copy-morning');
  if (copyBtn) {
    copyBtn.addEventListener('click', function () {
      var said = document.getElementById('morning-said');
      if (!morning.markdown) {
        if (said) said.textContent = t('jobs.morning_failed');
        notifyError(t('jobs.morning_failed'));
        return;
      }
      copyText(morning.markdown).then(function () {
        if (said) said.textContent = t('jobs.morning_copied');
        notify(t('jobs.morning_copied'));
      }, function () {
        selectMorning();
        if (said) said.textContent = t('jobs.morning_copy_failed');
        notifyError(t('jobs.morning_copy_failed'));
      });
    });
  }

  // ── the jobs of the agent: the switch and the form ───────────────────

  // The switch: a job of the agent that is off never starts. The panel says
  // which state it is in, so the switch is never a guess.
  document.getElementById('list').addEventListener('change', async function (ev) {
    var box = ev.target.closest('input[data-toggle]');
    if (!box) return;
    var name = box.getAttribute('data-toggle');
    box.disabled = true;
    try {
      var r = await fetch('/api/agent-jobs/' + encodeURIComponent(name) + '/toggle', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: !!box.checked })
      });
      var d = await r.json();
      await load();
      if (d && d.ok) notify(t('jobs.switched', { name: name, on: box.checked ? t('jobs.on') : t('jobs.off') }));
      else notifyError(t('jobs.switch_failed', { name: name }));
    } catch (e) {
      notifyError(t('jobs.switch_failed', { name: name }));
      await load();
    } finally {
      box.disabled = false;
    }
  });

  // The form: a new job of the agent. It is created off — the person turns
  // it on with the switch when they want it to run.
  var form = document.getElementById('new-job');
  if (form) {
    var kind = document.getElementById('job-kind');
    var named = form.querySelectorAll('.named-only');
    function syncKind() {
      var own = kind.value !== 'queue';
      for (var i = 0; i < named.length; i++) named[i].style.display = own ? '' : 'none';
    }
    kind.addEventListener('change', syncKind);
    syncKind();

    form.addEventListener('submit', async function (ev) {
      ev.preventDefault();
      var said = document.getElementById('job-said');
      var budget = parseFloat(document.getElementById('job-budget').value);
      var body = {
        name: document.getElementById('job-name').value.trim(),
        cron: document.getElementById('job-cron').value.trim(),
        task_kind: kind.value,
        task_title: document.getElementById('job-title').value.trim(),
        task_prompt: document.getElementById('job-prompt').value,
        metric: document.getElementById('job-metric').value.trim(),
        repo_path: document.getElementById('job-repo').value,
        budget_cost_cents: Math.round((isNaN(budget) ? 0 : budget) * 100)
      };
      said.textContent = t('jobs.saving');
      try {
        var r = await fetch('/api/agent-jobs', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body)
        });
        var d = await r.json();
        if (d && d.ok) {
          said.textContent = t('jobs.added', { name: body.name });
          form.reset();
          document.getElementById('job-cron').value = '0 3 * * *';
          syncKind();
          await load();
        } else {
          said.textContent = t('jobs.not_added', { msg: (d && d.message) || 'error' });
        }
      } catch (e) {
        said.textContent = t('jobs.not_added', { msg: e.message });
      }
    });
  }

  // The repositories a job can work in: the ones marked for code sessions.
  (async function loadRepos() {
    var sel = document.getElementById('job-repo');
    if (!sel) return;
    try {
      var r = await fetch('/api/agent-jobs');
      var d = await r.json();
      var repos = (d && d.repos) || [];
      sel.innerHTML = repos.map(function (repo) {
        return '<option value="' + esc(repo.repo_path) + '">' + esc(repo.repo_path) + '</option>';
      }).join('');
    } catch (e) {
      sel.innerHTML = '';
    }
  })();
})();
