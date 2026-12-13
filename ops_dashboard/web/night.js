// The page of the night: what the loop did while the person was asleep.
//
// One page, one report: the numbers of the loop (the sessions that ran, the
// tasks that closed, the ones a hand had to carry, the rules that were
// retired, the jobs that ran and what the night cost), and the night it is
// about. The words are the person's: every word the page writes comes from
// the dictionary (i18n/night.<locale>.json), and the page repaints itself
// when the language changes.
(function () {
  'use strict';

  var report = null;
  var failed = false;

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

  // Names, titles and errors end up in innerHTML: escape them.
  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function setText(id, value) {
    var el = document.getElementById(id);
    if (el) el.textContent = value;
  }

  function money(cents) {
    var n = Number(cents || 0);
    return '€' + (n / 100).toFixed(2);
  }

  // The night the page is about: the one in the address bar, or the last
  // night that is over.
  function wantedDate() {
    var q = new URLSearchParams(window.location.search || '');
    var d = q.get('date');
    return /^\d{4}-\d{2}-\d{2}$/.test(d || '') ? d : '';
  }

  function shiftDate(iso, days) {
    var parts = String(iso || '').split('-');
    if (parts.length !== 3) return '';
    var d = new Date(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2]));
    d.setDate(d.getDate() + days);
    var m = String(d.getMonth() + 1);
    var day = String(d.getDate());
    return d.getFullYear() + '-' + (m.length < 2 ? '0' + m : m) + '-' + (day.length < 2 ? '0' + day : day);
  }

  function line(main, meta, badge, why) {
    return '<div class="line"><div><div class="line-main">' + main + '</div>' +
      (meta ? '<div class="line-meta">' + meta + '</div>' : '') +
      (why ? '<div class="line-why">' + why + '</div>' : '') +
      '</div>' + (badge || '') + '</div>';
  }

  // The state of a session, of a task or of a job, in the language of the
  // person. A state the dictionary does not know shows its own name: the
  // key is not a word.
  function stateWord(state) {
    var key = 'night.state_' + String(state || 'none');
    var word = t(key);
    return word === key ? String(state || '') : word;
  }

  function render() {
    if (failed || !report) {
      setText('c-sessions', '—');
      setText('c-tasks', '—');
      setText('c-rescued', '—');
      setText('c-rules', '—');
      setText('c-jobs', '—');
      setText('c-cost', '—');
      setText('failures', t('night.could_not_load'));
      return;
    }

    var sessions = report.sessions || {};
    var tasks = report.tasks || {};
    var rules = report.rules || {};
    var jobs = report.jobs || {};
    var failures = report.failures || [];

    setText('which', t('night.which', { date: report.date }));
    setText('window', t('night.window'));

    var box = document.getElementById('errors');
    var errors = report.errors || [];
    box.innerHTML = errors.length
      ? '<div class="warnbox">' + esc(t('night.could_not_write')) + ' ' +
        esc(errors.join(' · ')) + '</div>'
      : '';

    setText('c-sessions', sessions.ran || 0);
    setText('c-tasks', tasks.closed || 0);
    setText('c-rescued', tasks.rescued || 0);
    setText('c-rules', rules.retired || 0);
    setText('c-jobs', jobs.ran || 0);
    setText('c-cost', money(report.cost_cents));

    // What failed: a failure of the night is a failure, and it is named.
    document.getElementById('failures').innerHTML = failures.length
      ? failures.map(function (f) {
        return line(esc(f.what), '', '', esc(f.why));
      }).join('')
      : '<span class="empty">' + esc(t('night.no_failures')) + '</span>';

    // The sessions that ran.
    document.getElementById('sessions').innerHTML = (sessions.items || []).length
      ? (sessions.items || []).map(function (s) {
        var badge = '<span class="badge ' + (s.status === 'failed' ? 'error' : 'ok') + '">' +
          esc(stateWord(s.status)) + '</span>';
        var meta = t('night.session_meta', {
          events: s.events || 0,
          iterations: s.iterations || 0,
          cost: money(s.cost_cents)
        });
        return line(esc(s.name || ('#' + s.id)), meta, badge, s.last_error ? esc(s.last_error) : '');
      }).join('')
      : '<span class="empty">' + esc(t('night.no_sessions')) + '</span>';

    // The tasks that closed, and the ones a hand had to carry.
    document.getElementById('tasks').innerHTML = (tasks.items || []).length
      ? (tasks.items || []).map(function (task) {
        var badge = task.rescued
          ? '<span class="badge hand">' + esc(t('night.by_hand')) + '</span>'
          : '<span class="badge ' + (task.status === 'done' ? 'ok' : 'warn') + '">' +
            esc(stateWord(task.status)) + '</span>';
        var meta = task.metric ? t('night.task_meta', { metric: task.metric }) : '';
        return line(esc(task.title || ('#' + task.id)), meta, badge, '');
      }).join('')
      : '<span class="empty">' + esc(t('night.no_tasks')) + '</span>';

    // The jobs that ran.
    document.getElementById('jobs').innerHTML = (jobs.items || []).length
      ? (jobs.items || []).map(function (j) {
        var badge = '<span class="badge ' + (j.status === 'error' ? 'error' : 'ok') + '">' +
          esc(stateWord(j.status)) + '</span>';
        return line(esc(j.name), '', badge, j.error ? esc(j.error) : '');
      }).join('')
      : '<span class="empty">' + esc(t('night.no_jobs')) + '</span>';

    // The rules that were retired, with the numbers that said so.
    document.getElementById('rules').innerHTML = (rules.items || []).length
      ? (rules.items || []).map(function (r) {
        var meta = t('night.rule_meta', {
          rate: r.rate === null || r.rate === undefined ? '—' : r.rate,
          n: r.total || 0,
          rescued: r.rescued || 0
        });
        return line(esc(r.text || ('#' + r.id)), meta, '', '');
      }).join('')
      : '<span class="empty">' + esc(t('night.no_rules')) + '</span>';
  }

  async function load(date) {
    try {
      var url = '/api/night-report' + (date ? ('?date=' + encodeURIComponent(date)) : '');
      var r = await fetch(url);
      var d = await r.json();
      if (!d || !d.report) throw new Error('no report');
      report = d.report;
      failed = false;
      var input = document.getElementById('date');
      if (input) input.value = report.date || '';
    } catch (e) {
      report = null;
      failed = true;
    }
    render();
  }

  function go(date) {
    var q = new URLSearchParams();
    if (date) q.set('date', date);
    var qs = q.toString();
    window.history.replaceState({}, '', qs ? ('/night?' + qs) : '/night');
    load(date);
  }

  var input = document.getElementById('date');
  if (input) {
    input.addEventListener('change', function () {
      go(input.value);
    });
  }
  document.getElementById('prev').addEventListener('click', function () {
    var date = (report && report.date) || wantedDate();
    go(shiftDate(date, -1));
  });
  document.getElementById('next').addEventListener('click', function () {
    var date = (report && report.date) || wantedDate();
    go(shiftDate(date, 1));
  });

  whenWords(function () {
    // When the person switches the language, the words around the page
    // change too.
    if (window._i18n && window._i18n.onLocaleChange) window._i18n.onLocaleChange(function () { render(); });
    load(wantedDate());
  });
})();
