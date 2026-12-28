// The settings page (/settings, and /setup): the checklist of the install,
// the folders the app reads and writes, the backups, the memory sync and the
// map of the work.
//
// Every request goes through one door (api). A request can fail in three
// ways: the server is not there, it answers with an error, or it answers
// with something that is not JSON. None of them may fail in silence: the
// failure ends in a sentence in the language of the person, and the button
// that was waiting for the server always comes back.
//
// The words of the page come from its own dictionary (web/i18n/setup.*.json).
(function () {
  'use strict';

  var $ = function (id) { return document.getElementById(id); };

  // The words of the page, in the language the person chose.
  function tr(key, vars) {
    if (window._i18n && window._i18n.t) return window._i18n.t(key, vars);
    return key;
  }

  // A request that takes longer than this is not coming.
  var REQUEST_MS = 20000;

  // A node of the page. Built with the DOM, never with innerHTML: the file
  // names and the titles come from the disk of the person.
  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  // A line of the page that says what happened.
  function say(id, text, kind) {
    var node = $(id);
    if (!node) return;
    node.textContent = text || '';
    node.className = kind ? 'note ' + kind : 'note';
  }

  // The failure of the server, said in the words of the page. The status
  // travels with it, so the caller can say what that status means.
  function failure(status, data) {
    var d = data || {};
    var msg = d.message || d.error;
    // The reason the server gave is kept, but the sentence around it is the
    // page's own: the words are the language of the person.
    var err = new Error(msg ? tr('setup.err_http_why', { status: status, msg: String(msg) })
                             : tr('setup.err_http', { status: status }));
    err.status = status;
    return err;
  }

  // The server answered, but it said no: the reason it gave is the sentence.
  function refused(status, data) {
    var d = data || {};
    var msg = d.message || d.error || '';
    var err = new Error(tr('setup.err_request', { msg: String(msg) }));
    err.status = status;
    return err;
  }

  // The body of an answer, or an empty one. The body of an error is not
  // always JSON (the error page of a proxy, for example), and a body that
  // is not JSON is an error, not a crash.
  function parseBody(r) {
    try {
      return r.json().then(function (data) {
        return data || {};
      }, function (e) {
        // A request that was cut short is not a body at all: it goes up, to
        // be said as a timeout.
        if (e && e.name === 'AbortError') throw e;
        return {};
      });
    } catch (e) {
      return Promise.resolve({});
    }
  }

  // The one door to the server. It never fails in silence: a request that
  // does not arrive, that takes too long, or that comes back with an error
  // is rejected with a sentence in the language of the person.
  function api(method, path, body) {
    var opt = { method: method, headers: {} };
    if (body !== undefined) {
      opt.headers['Content-Type'] = 'application/json';
      opt.body = JSON.stringify(body);
    }
    var ctrl = (typeof AbortController === 'function') ? new AbortController() : null;
    var timer = null;
    if (ctrl) {
      opt.signal = ctrl.signal;
      timer = setTimeout(function () { ctrl.abort(); }, REQUEST_MS);
    }
    return fetch(path, opt).then(function (r) {
      return parseBody(r).then(function (data) {
        // The status is read here, so no caller can forget it.
        if (!r.ok) throw failure(r.status, data);
        if (data.ok === false) throw refused(r.status, data);
        return { status: r.status, ok: r.ok, data: data };
      });
    }).catch(function (e) {
      // The answer of the server travels with its status: it is not a
      // network failure, and it is said as it is.
      if (e && e.status) throw e;
      throw new Error(e && e.name === 'AbortError' ? tr('setup.err_timeout') : tr('setup.err_network'));
    }).then(function (r) {
      if (timer) clearTimeout(timer);
      return r;
    }, function (e) {
      if (timer) clearTimeout(timer);
      throw e;
    });
  }

  // The words of the dialog's buttons, in the language of the person.
  // confirm.js keeps English as its default -- the product's default copy is
  // English -- so a page that ships another language passes its own words.
  // Without them the buttons answered in English inside a Spanish app.
  function _confirmLabels() {
    return { confirm: tr('setup.dlg_confirm'), cancel: tr('setup.dlg_cancel') };
  }

  // The question of the page: the app's own dialog, never the browser's.
  function ask(message) {
    try {
      if (typeof confirmAction !== 'function') throw new Error(tr('setup.err_network'));
      return Promise.resolve(confirmAction(message, _confirmLabels()));
    } catch (e) {
      return Promise.reject(e);
    }
  }

  // ---------- the checklist ----------

  function loadChecklist() {
    var bar = $('bar'), count = $('count'), steps = $('steps');
    return api('GET', '/api/setup/checklist').then(function (r) {
      var d = r.data || {};
      var required = Number(d.required) || 0;
      var passed = Number(d.required_passed) || 0;
      // The number is the one the server computes: the bar and the wizard
      // read the same checks, so they cannot tell the person two stories.
      var percent = Number(d.percent) || 0;
      bar.style.width = percent + '%';
      count.textContent = d.ready
        ? tr('setup.all_ready', { n: required, pct: percent })
        : tr('setup.checks_ready', { n: passed, m: required, pct: percent });
      // Built as text: the details carry folder names and error messages.
      var nodes = (d.checks || []).map(function (c) {
        var step = el('div', 'step ' + (c.ok ? 'ok' : c.optional ? 'opt' : 'no'));
        step.appendChild(el('div', 'mark', c.ok ? '✓' : c.optional ? '–' : '✗'));
        var body = el('div', 'body');
        var label = el('div', 'label');
        label.append(el('span', 'num', c.step + '.'), c.label);
        if (c.optional) label.appendChild(el('span', 'tag', tr('setup.optional')));
        body.append(label, el('div', 'detail', c.detail));
        step.appendChild(body);
        return step;
      });
      steps.replaceChildren.apply(steps, nodes);
      return d;
    }, function (e) {
      // The checklist did not load: the page says so instead of showing an
      // install that looks perfect and is not.
      count.textContent = tr('setup.could_not_load_checklist', { msg: e.message });
      return null;
    });
  }

  // ---------- the library ----------

  // How long ago the last index of a kind of notes was.
  function ago(ts) {
    if (!ts) return tr('setup.never');
    var m = Math.round((Date.now() / 1000 - ts) / 60);
    return m < 1 ? tr('setup.just_now')
      : m < 60 ? tr('setup.min_ago', { n: m })
      : m < 1440 ? tr('setup.hours_ago', { n: Math.round(m / 60) })
      : tr('setup.days_ago', { n: Math.round(m / 1440) });
  }

  function loadLibrary() {
    return api('GET', '/api/library').then(function (r) {
      var d = r.data || {};
      var wv = $('lib-writevault');
      wv.value = d.write_vault || '';
      wv.dataset.loaded = wv.value;
      wv.disabled = d.write_vault_source === 'env';
      var pickWv = wv.parentNode.querySelector('button');   // the folder picker, in the app
      if (pickWv) pickWv.disabled = wv.disabled;
      $('lib-writevault-note').textContent = wv.disabled
        ? tr('setup.write_vault_env')
        : (d.write_vault_exists ? '' : tr('setup.write_vault_missing'));
      $('lib-folders').value = (d.index_folders || []).join('\n');
      $('lib-workspace').value = d.memory_workspace || '';
      $('lib-mapfolder').value = d.map_export_folder || '';
      var docs = d.documents || {}, last = d.last_indexed || {};
      say('lib-status',
        (d.indexing ? tr('setup.indexing_status') + ' · ' : '') +
        ['obsidian', 'memory', 'repo'].map(function (s) {
          return tr('setup.docs_indexed', { kind: s, n: docs[s] || 0, when: ago(last[s]) });
        }).join(' · '));
      return d;
    }, function (e) {
      // The folders did not load: the page says so instead of showing empty
      // fields that look like the folders of the person.
      say('lib-status', tr('setup.could_not_load_library', { msg: e.message }), 'bad');
      return null;
    });
  }

  function saveFolders() {
    var btn = $('lib-save');
    var wv = $('lib-writevault');
    var body = {
      index_folders: $('lib-folders').value.split('\n').map(function (s) { return s.trim(); }).filter(Boolean),
      memory_workspace: $('lib-workspace').value.trim(),
      map_export_folder: $('lib-mapfolder').value.trim(),
    };
    if (!wv.disabled && wv.value.trim() !== wv.dataset.loaded) body.write_vault = wv.value.trim();
    btn.disabled = true;
    say('lib-note', '');
    api('POST', '/api/library', body).then(function () {
      say('lib-note', tr('setup.saved_folders'), 'ok');
      return loadLibrary();
    }).catch(function (e) {
      // The folders were not saved: the page says why, and the button comes
      // back so the person can try again.
      say('lib-note', e.message, 'bad');
    }).finally(function () {
      btn.disabled = false;
    });
  }

  // The index runs in the background: the page waits for it, but not for
  // ever. The poll stops when the index is done, when the server stops
  // answering, or when it has waited long enough.
  var INDEX_POLL_MS = 2000;
  var INDEX_POLL_MAX = 60;      // two minutes
  var indexPoll = null;

  function stopIndexPoll() {
    if (indexPoll) { clearInterval(indexPoll); indexPoll = null; }
  }

  function indexNow() {
    var btn = $('lib-index');
    stopIndexPoll();
    btn.disabled = true;
    say('lib-note', tr('setup.indexing'));
    var tries = 0;
    api('POST', '/api/library/index').then(function () {
      // The button stays disabled while the index runs (the page is working
      // on it); it comes back when the index is done, when the server stops
      // answering, or when the wait has lasted long enough. Every one of
      // those ends the wait and frees the button.
      indexPoll = setInterval(function () {
        tries += 1;
        loadLibrary().then(function (d) {
          if (!d) {                 // the server did not answer: the wait ends
            stopIndexPoll();
            btn.disabled = false;
            return;
          }
          if (!d.indexing) {
            stopIndexPoll();
            say('lib-note', tr('setup.library_up_to_date'), 'ok');
            btn.disabled = false;
          } else if (tries >= INDEX_POLL_MAX) {
            stopIndexPoll();
            say('lib-note', tr('setup.err_timeout'), 'bad');
            btn.disabled = false;
          }
        });
      }, INDEX_POLL_MS);
    }).catch(function (e) {
      // The index did not even start: the page says why, and the button
      // comes back.
      say('lib-note', e.message, 'bad');
      btn.disabled = false;
    });
  }

  // ---------- the native folder picker (desktop app only) ----------
  // As on the welcome page: "Choose…" next to each folder field and "Add
  // folder…" for the folders to index (the Tauri command pick_folder). It
  // only fills the field; "Save folders" saves. In a browser there is no
  // button.
  function mountPickers() {
    var ipc = window.__TAURI_INTERNALS__;
    if (!ipc || typeof ipc.invoke !== 'function') return;
    var set = function (field, path) { field.value = path; };
    var add = function (field, path) {
      var lines = field.value.split('\n').map(function (s) { return s.trim(); }).filter(Boolean);
      if (lines.indexOf(path) < 0) lines.push(path);
      field.value = lines.join('\n');
    };
    [['lib-writevault', tr('setup.choose'), set], ['lib-folders', tr('setup.add_folder'), add],
     ['lib-workspace', tr('setup.choose'), set], ['lib-mapfolder', tr('setup.choose'), set]
    ].forEach(function (spec) {
      var field = $(spec[0]);
      if (!field) return;
      var row = document.createElement('div');
      row.className = 'lib-pick';
      field.parentNode.insertBefore(row, field);
      row.appendChild(field);
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'ghost';
      btn.textContent = spec[1];
      btn.addEventListener('click', function () {
        if (field.disabled) return;    // set by an environment variable
        btn.disabled = true;
        var asked;
        try {
          asked = ipc.invoke('pick_folder', {});
        } catch (e) {
          asked = Promise.reject(e);
        }
        asked.then(function (path) {
          if (path) spec[2](field, path);
        }, function () {
          // The picker did not open: the page says so and the button comes
          // back, so the path can be typed instead.
          say('lib-note', tr('setup.picker_failed'), 'bad');
        }).finally(function () {
          btn.disabled = false;
        });
      });
      row.appendChild(btn);
    });
  }

  // ---------- the backups ----------

  // Built with the DOM, never with innerHTML: the file names come from disk.
  function showBackups(d) {
    $('bk-dir').textContent = d.dir ? tr('setup.folder_label', { dir: d.dir }) : '';
    var list = $('bk-list');
    list.replaceChildren();
    var rows = d.backups || [];
    if (!rows.length) { list.textContent = tr('setup.no_backups'); return; }
    rows.slice(0, 10).forEach(function (b) {
      var row = el('div', 'bk-row');
      var label = el('span');
      label.textContent = new Date(b.mtime * 1000).toLocaleString() + ' · ' + (b.reason || tr('setup.backup')) +
        ' · ' + (b.size_kb >= 1024 ? (b.size_kb / 1024).toFixed(1) + ' MB' : b.size_kb + ' KB');
      label.title = b.name;
      var btn = el('button', 'ghost');
      btn.type = 'button';
      btn.textContent = tr('setup.restore');
      btn.addEventListener('click', function () {
        btn.disabled = true;
        restoreBackup(b, btn);
      });
      row.append(label, btn);
      list.appendChild(row);
    });
    if (rows.length > 10) {
      var more = el('div', 'hint');
      more.textContent = tr('setup.older_backups', { n: rows.length - 10 });
      list.appendChild(more);
    }
  }

  function loadBackups() {
    return api('GET', '/api/backups').then(function (r) {
      showBackups(r.data || {});
    }, function (e) {
      // The backups did not load: the list says so instead of looking empty.
      $('bk-list').textContent = tr('setup.could_not_load_backups', { msg: e.message });
      return null;
    });
  }

  function restoreBackup(b, btn) {
    var when = new Date(b.mtime * 1000).toLocaleString();
    ask(tr('setup.restore_confirm', { when: when })).then(function (yes) {
      if (!yes) return null;
      say('bk-note', tr('setup.restoring'));
      return api('POST', '/api/backups/restore', { name: b.name }).then(function (r) {
        say('bk-note', tr('setup.restored'), 'ok');
        showBackups(r.data || {});
        return loadChecklist();
      });
    }).catch(function (e) {
      // The backup was not restored: the page says why, and the button comes
      // back.
      say('bk-note', e.message, 'bad');
    }).finally(function () {
      if (btn) btn.disabled = false;
    });
  }

  function backupNow() {
    var btn = $('bk-now');
    btn.disabled = true;
    say('bk-note', tr('setup.backing_up'));
    api('POST', '/api/backups').then(function (r) {
      say('bk-note', tr('setup.backup_saved'), 'ok');
      showBackups(r.data || {});
    }).catch(function (e) {
      say('bk-note', e.message, 'bad');
    }).finally(function () {
      btn.disabled = false;
    });
  }

  // ---------- the memory sync with the vault ----------

  // Export writes the notes of the Brain into the vault; import reads the
  // edited ones back.
  function sync(dir) {
    var btns = [$('btn-export'), $('btn-import')];
    btns.forEach(function (b) { if (b) b.disabled = true; });
    say('obs-note', dir === 'export' ? tr('setup.exporting') : tr('setup.importing'));
    api('POST', '/api/obsidian/' + dir).then(function (r) {
      var d = r.data || {};
      say('obs-note', dir === 'export'
        ? tr('setup.exported', { n: d.written, dir: d.dir })
        : tr('setup.imported', { n: d.imported, dir: d.dir }), 'ok');
      return loadChecklist();
    }).catch(function (e) {
      say('obs-note', e.message, 'bad');
    }).finally(function () {
      btns.forEach(function (b) { if (b) b.disabled = false; });
    });
  }

  // ---------- the map of the work ----------
  // Built with the DOM, never with innerHTML: the titles come from the
  // files of the person, and a file is not text to trust.
  function mapGroup(title, count) {
    var box = el('div', 'step ok');
    box.appendChild(el('div', 'mark', '·'));
    var body = el('div', 'body');
    body.appendChild(el('div', 'label', title + (count !== undefined ? ' (' + count + ')' : '')));
    box.appendChild(body);
    $('map').appendChild(box);
    return body;
  }

  function loadMap() {
    var box = $('map');
    box.textContent = '';
    return api('GET', '/api/library/structure').then(function (r) {
      var d = r.data || {};
      var totals = d.totals || {};
      box.appendChild(el('p', 'hint', tr('setup.map_totals', {
        notes: totals.documents, projects: totals.attributed, loose: totals.loose })));

      var withNotes = (d.projects || []).filter(function (p) { return p.notes; });
      if (withNotes.length) {
        var body = mapGroup(tr('setup.map_projects'));
        withNotes.forEach(function (p) {
          var row = el('div', 'detail');
          row.textContent = p.name + ' — ' + (p.notes === 1
            ? tr('setup.note_count_one', { n: p.notes }) : tr('setup.note_count_many', { n: p.notes })) +
            (p.known ? '' : tr('setup.from_your_notes'));
          body.appendChild(row);
        });
      }

      var ideas = d.ideas || [];
      if (ideas.length) {
        var body = mapGroup(tr('setup.map_ideas'), ideas.length);
        ideas.forEach(function (group) {
          var row = el('div', 'detail');
          row.textContent = group.area + ' — ' + (group.count === 1
            ? tr('setup.note_count_one', { n: group.count }) : tr('setup.note_count_many', { n: group.count }));
          body.appendChild(row);
        });
      }

      var suggestions = d.suggestions || [];
      if (suggestions.length) {
        var body = mapGroup(tr('setup.map_possible'), suggestions.length);
        suggestions.forEach(function (s) {
          var row = el('div', 'detail');
          row.textContent = s.name + ' — ' + s.why;
          body.appendChild(row);
        });
      }

      var drift = d.drift || {};
      var missing = drift.missing_from_index || [];
      var broken = drift.links_to_nothing || [];
      if (missing.length || broken.length) {
        var body = mapGroup(tr('setup.map_drift'));
        if (missing.length) {
          var row = el('div', 'detail');
          row.textContent = tr('setup.drift_missing', { n: missing.length,
            names: missing.slice(0, 12).join(', ') + (missing.length > 12 ? '…' : '') });
          body.appendChild(row);
        }
        if (broken.length) {
          var row = el('div', 'detail');
          row.textContent = tr('setup.drift_broken', { n: broken.length,
            names: broken.slice(0, 8).join(', ') });
          body.appendChild(row);
        }
        var repeats = drift.repeats_itself || [];
        if (repeats.length) {
          var row = el('div', 'detail');
          row.textContent = tr('setup.drift_repeats', { n: repeats.length,
            names: repeats.slice(0, 8).map(function (one) { return one.stem; }).join(', ') +
                   (repeats.length > 8 ? '…' : '') });
          body.appendChild(row);
        }
        var wanted = (drift.wanted_notes || [])
          .filter(function (w) { return /^[a-z0-9]+([-_][a-z0-9]+)+$/.test(w.stem); });
        if (wanted.length) {
          var row = el('div', 'detail');
          row.textContent = tr('setup.drift_wanted', { n: wanted.length,
            names: wanted.slice(0, 10).map(function (w) { return w.stem; }).join(', ') +
                   (wanted.length > 10 ? '…' : '') });
          body.appendChild(row);
        }
      }

      var unlinked = d.unlinked || [];
      if (unlinked.length) {
        var body = mapGroup(tr('setup.map_unlinked'));
        unlinked.forEach(function (u) {
          var row = el('div', 'detail');
          row.textContent = tr('setup.unlinked_detail', { title: u.title, n: u.count,
            names: u.orphans.slice(0, 6).join(', ') });
          body.appendChild(row);
        });
      }

      // The lines that would put the missing projects back in the index.
      loadProposal();

      var topics = d.topics || [];
      if (topics.length) {
        var body = mapGroup(tr('setup.map_topics'), topics.length);
        topics.forEach(function (topic) {
          var row = el('div', 'detail');
          row.textContent = topic.name + ' — ' + topic.why;
          body.appendChild(row);
        });
      }
      if (!withNotes.length && !ideas.length && !suggestions.length && !topics.length) {
        box.appendChild(el('p', 'hint', tr('setup.map_empty')));
      }
      return d;
    }, function (e) {
      // The map did not come: the box says why instead of staying empty.
      box.appendChild(el('p', 'hint', tr('setup.could_not_draw_map', { msg: e.message })));
      return null;
    });
  }

  function loadProposal() {
    return api('GET', '/api/library/proposal').then(function (r) {
      var d = r.data || {};

      // The ideas that keep coming back: themes with notes in them. They come
      // from the proposal (title + notes), not from the map (area + count).
      var themes = d.ideas || [];
      if (themes.length) {
        var tbody = mapGroup(tr('setup.ideas_returning', { n: themes.length }));
        themes.slice(0, 10).forEach(function (idea) {
          var row = el('div', 'detail');
          row.textContent = idea.title + ' — ' + tr('setup.idea_notes', { n: idea.notes });
          tbody.appendChild(row);
        });
        if (themes.length > 10) {
          var row = el('div', 'detail');
          row.textContent = tr('setup.and_more', { n: themes.length - 10 });
          tbody.appendChild(row);
        }
        var where = el('p', 'hint');
        where.textContent = tr('setup.proposal_where');
        tbody.appendChild(where);
      }
      if (!d.count) return d;
      var body = mapGroup(tr('setup.lines_missing', { n: d.count }));

      // One checkbox per line: which ones go in is the call of the person.
      var picks = [];
      (d.proposals || []).forEach(function (pr) {
        var row = el('div', 'pick');
        var tick = document.createElement('input');
        tick.type = 'checkbox';
        tick.checked = true;
        tick.dataset.stem = pr.stem;
        var label = el('label', 'pick__label');
        label.textContent = pr.line;
        row.appendChild(tick);
        row.appendChild(label);
        // The section is the call of the person: the product knows the
        // status for sure, and a tag can mislead (an app listed under the
        // trading bots pulls every other note with it).
        var sel = document.createElement('select');
        sel.className = 'pick__section';
        sel.dataset.stem = pr.stem;
        var none = document.createElement('option');
        none.value = '';
        none.textContent = pr.status_section ? '§ ' + pr.status_section + '…' : tr('setup.choose_section');
        sel.appendChild(none);
        var lastGroup = null;
        (d.sections || []).forEach(function (sec) {
          if (sec.group !== lastGroup) {
            var og = document.createElement('optgroup');
            og.label = sec.group || sec.title;
            sel.appendChild(og);
            lastGroup = sec.group;
          }
          var one = document.createElement('option');
          one.value = sec.title;
          one.textContent = sec.title;
          sel.appendChild(one);
        });
        if (pr.default_section) sel.value = pr.default_section;
        else if (pr.section) sel.value = pr.section;
        row.appendChild(sel);
        body.appendChild(row);
        picks.push(tick);
      });

      var pre = el('pre', 'map-lines');
      var text = (d.blocks || []).map(function (b) {
        return '### ' + b.status + ' (' + b.count + ')\n' + b.markdown;
      }).join('\n\n');
      pre.textContent = text;
      body.appendChild(pre);

      // The ones that fit nowhere: the index has no section for their
      // status, and inventing one is a decision about the index.
      var unplaced = d.unplaced || [];
      if (unplaced.length) {
        var holder = el('div', 'pick');
        var label = el('label', 'pick__label');
        label.textContent = tr('setup.unplaced', { n: unplaced.length,
          names: unplaced.map(function (u) { return u.stem; }).join(', ') });
        holder.appendChild(label);
        var newSection = document.createElement('input');
        newSection.type = 'text';
        newSection.className = 'pick__section';
        newSection.value = d.unplaced_section || '';
        newSection.title = tr('setup.new_section_title');
        holder.appendChild(newSection);
        body.appendChild(holder);
        var mk = el('button', 'cl-btn cl-btn--ghost small');
        mk.type = 'button';
        mk.textContent = tr('setup.create_section');
        mk.addEventListener('click', function () {
          var title = newSection.value.trim();
          if (!title) return;
          var stems = unplaced.map(function (u) { return { stem: u.stem, section: title }; });
          applyToIndex(stems, mk);
        });
        body.appendChild(mk);
      }

      // The notes of a project that its own page does not link.
      (d.orphans || []).forEach(function (o) {
        var row = el('div', 'pick');
        var label = el('label', 'pick__label');
        label.textContent = tr('setup.orphans_detail', { title: o.title, n: o.count,
          names: o.orphans.join(', ') });
        row.appendChild(label);
        var link = el('button', 'cl-btn cl-btn--ghost small');
        link.type = 'button';
        link.textContent = tr('setup.link_them');
        link.addEventListener('click', function () {
          link.disabled = true;
          api('POST', '/api/library/link-orphans', {
            project: o.project, stems: o.orphans, dry_run: true
          }).then(function (r) {
            var preview = r.data || {};
            return ask(tr('setup.link_confirm', {
              n: (preview.added || []).length, path: preview.path,
              names: (preview.added || []).join('\n') })).then(function (shown) {
              if (!shown) return null;
              return api('POST', '/api/library/link-orphans', {
                project: o.project, stems: o.orphans, dry_run: false
              });
            });
          }).then(function (r) {
            if (!r) return;             // the person said no
            var done = r.data || {};
            say('map-note', tr('setup.links_added', { n: (done.added || []).length, path: done.path }), 'ok');
            return loadMap();
          }).catch(function (e) {
            say('map-note', e.message, 'bad');
          }).finally(function () {
            link.disabled = false;
          });
        });
        row.appendChild(link);
        body.appendChild(row);
      });

      var actions = el('div', 'row row--tight');
      var copy = el('button', 'cl-btn cl-btn--ghost small');
      copy.type = 'button';
      copy.textContent = tr('setup.copy_lines');
      copy.addEventListener('click', function () {
        var written = navigator.clipboard && navigator.clipboard.writeText
          ? navigator.clipboard.writeText(text)
          : Promise.reject(new Error(tr('setup.copy_failed')));
        written.then(function () {
          copy.textContent = tr('setup.copied');
        }, function () {
          copy.textContent = tr('setup.copy_failed');
        });
      });
      actions.appendChild(copy);

      var apply = el('button', 'cl-btn small');
      apply.type = 'button';
      apply.textContent = tr('setup.put_in_index');
      apply.addEventListener('click', function () {
        var stems = picks.filter(function (tick) { return tick.checked; }).map(function (tick) {
          var sel = body.querySelector('select[data-stem="' + tick.dataset.stem + '"]');
          return { stem: tick.dataset.stem, section: sel ? sel.value : '' };
        });
        if (!stems.length) { say('map-note', tr('setup.tick_first'), 'bad'); return; }
        applyToIndex(stems, apply);
      });
      actions.appendChild(apply);
      body.appendChild(actions);
      return d;
    }, function (e) {
      // The proposal did not come: the map is drawn without it, and the page
      // says why the lines are missing.
      $('map').appendChild(el('p', 'hint', tr('setup.could_not_load_proposal', { msg: e.message })));
      return null;
    });
  }

  function applyToIndex(stems, button) {
    if (button) button.disabled = true;
    api('POST', '/api/library/apply', { stems: stems, dry_run: true }).then(function (r) {
      var preview = r.data || {};
      return ask(tr('setup.apply_confirm', {
        n: (preview.added || []).length, path: preview.path,
        names: (preview.added || []).join('\n') })).then(function (shown) {
        if (!shown) return null;
        return api('POST', '/api/library/apply', { stems: stems, dry_run: false });
      });
    }).then(function (r) {
      if (!r) return;                 // the person said no
      var done = r.data || {};
      say('map-note', tr('setup.lines_added', { n: (done.added || []).length, path: done.path }) +
        (done.backup ? tr('setup.copy_before', { path: done.backup }) : ''), 'ok');
      return loadMap();
    }).catch(function (e) {
      say('map-note', e.message, 'bad');
    }).finally(function () {
      if (button) button.disabled = false;
    });
  }

  function writeMap() {
    var btn = $('btn-map-export');
    btn.disabled = true;
    say('map-note', tr('setup.writing_map'));
    api('POST', '/api/library/export').then(function (r) {
      var d = r.data || {};
      var copies = (d.copies || []).map(function (p) { return ' · ' + p; }).join('');
      var pages = d.pages ? tr('setup.map_pages', { n: d.pages.pages, written: d.pages.written,
        folders: (d.pages.folders || []).map(function (f) { return f.path; }).join(', ') }) : '';
      say('map-note', (d.changed ? tr('setup.map_written', { path: d.path })
                                 : tr('setup.map_unchanged', { path: d.path })) + copies + pages, 'ok');
    }).catch(function (e) {
      say('map-note', e.message, 'bad');
    }).finally(function () {
      btn.disabled = false;
    });
  }

  // ---------- the safety policy of the agents ----------

  // The seven flags of the policy, in the order the page shows them. The
  // server is the one that knows them: this list only says where each of
  // them is written in the page.
  var SAFETY_FLAGS = ['read_files', 'write_workspace', 'run_shell', 'browser_read',
                      'browser_write', 'send_email', 'external_webhooks'];

  // A message the person sees without leaving the page: the toast of the
  // app when it is there, the note of the card when it is not.
  function toast(message, kind) {
    if (typeof window.notify === 'function') { window.notify(message, kind); return; }
    say('safety-note', message, kind === 'error' ? 'bad' : 'ok');
  }

  function safetyBox(flag) {
    return document.querySelector('#safety-flags input[data-flag="' + flag + '"]');
  }

  // The switches of the card follow the policy of the server: the page
  // never shows a permission the app did not accept.
  function paintSafety(data) {
    var d = data || {};
    var policy = d.policy || {};
    SAFETY_FLAGS.forEach(function (flag) {
      var box = safetyBox(flag);
      if (box) box.checked = !!policy[flag];
    });
    var preset = d.preset || '';
    var current = $('safety-current');
    if (current) current.textContent = tr('setup.safety.current', { preset: preset || '—' });
    // The preset in place is the button that is on: the owner sees where
    // he is without reading the switches.
    var buttons = document.querySelectorAll('#safety-presets button[data-preset]');
    Array.prototype.forEach.call(buttons, function (btn) {
      var on = btn.getAttribute('data-preset') === preset;
      if (on) btn.classList.add('active');
      else btn.classList.remove('active');
    });
  }

  function loadSafety() {
    return api('GET', '/api/safety/policy').then(function (r) {
      paintSafety(r.data || {});
      return r.data || {};
    }, function (e) {
      say('safety-note', tr('setup.safety.could_not_load', { msg: e.message }), 'bad');
      return null;
    });
  }

  // Every change of the card is written at once: the owner moves a switch
  // and the machine answers whether it took it.
  function saveSafety(patch, message) {
    return api('PATCH', '/api/safety/policy', patch).then(function (r) {
      paintSafety(r.data || {});
      say('safety-note', message, 'ok');
      toast(message);
      return r.data || {};
    }, function (e) {
      say('safety-note', e.message, 'bad');
      toast(e.message, 'error');
      // The server refused it: the switches go back to what it says.
      loadSafety();
      return null;
    });
  }

  function applySafetyPreset(name) {
    var label = tr('setup.safety.preset_' + name);
    saveSafety({ preset: name }, tr('setup.safety.preset_applied', { preset: label }));
  }

  function onSafetyFlag(box) {
    var flag = box.getAttribute('data-flag');
    var patch = {};
    patch[flag] = !!box.checked;
    saveSafety(patch, tr('setup.safety.flag_saved', { name: tr('setup.safety.flag_' + flag) }));
  }

  // ---------- the custom block rules (protected paths, blocked commands) ----------

  // The rules of the owner are one per line: the page shows them as lines
  // and reads them as lines. A line that is empty is not a rule.
  function ruleLines(value) {
    if (!value || !value.length) return '';
    return value.join('\n');
  }

  function parseRules(text) {
    var out = [];
    var lines = String(text || '').split('\n');
    for (var i = 0; i < lines.length; i++) {
      var line = lines[i].trim();
      if (line) out.push(line);
    }
    return out;
  }

  // A message of the rules: the toast of the app when it is there, the
  // note of the card when it is not.
  function rulesToast(message, kind) {
    if (typeof window.notify === 'function') { window.notify(message, kind); return; }
    say('safety-rules-note', message, kind === 'error' ? 'bad' : 'ok');
  }

  // The two textareas follow the rules of the server: the page never
  // shows a rule the app did not accept.
  function paintRules(data) {
    var d = data || {};
    var paths = $('safety-protected-paths');
    var commands = $('safety-blocked-commands');
    if (paths) paths.value = ruleLines(d.protected_paths);
    if (commands) commands.value = ruleLines(d.blocked_commands);
  }

  function loadRules() {
    return api('GET', '/api/safety/rules').then(function (r) {
      paintRules(r.data || {});
      return r.data || {};
    }, function (e) {
      say('safety-rules-note', tr('setup.safety.could_not_load_rules', { msg: e.message }), 'bad');
      return null;
    });
  }

  // One click saves the two lists at once: the owner writes the fence and
  // the machine answers whether it took it.
  function saveRules() {
    var pathsBox = $('safety-protected-paths');
    var commandsBox = $('safety-blocked-commands');
    var patch = {
      protected_paths: parseRules(pathsBox ? pathsBox.value : ''),
      blocked_commands: parseRules(commandsBox ? commandsBox.value : '')
    };
    var btn = $('safety-rules-save');
    if (btn) btn.disabled = true;
    return api('PATCH', '/api/safety/rules', patch).then(function (r) {
      paintRules(r.data || {});
      var message = tr('setup.safety.rules_saved');
      say('safety-rules-note', message, 'ok');
      rulesToast(message);
      return r.data || {};
    }, function (e) {
      say('safety-rules-note', e.message, 'bad');
      rulesToast(e.message, 'error');
      // The server refused it: the textareas go back to what it says.
      loadRules();
      return null;
    }).finally(function () {
      if (btn) btn.disabled = false;
    });
  }

  // ---------- the wiring ----------

  function wire() {
    $('lib-save').addEventListener('click', saveFolders);
    $('lib-index').addEventListener('click', indexNow);
    $('bk-now').addEventListener('click', backupNow);
    $('btn-map').addEventListener('click', function () { loadMap(); });
    $('btn-map-export').addEventListener('click', writeMap);
    $('btn-export').addEventListener('click', function () { sync('export'); });
    $('btn-import').addEventListener('click', function () { sync('import'); });
    var presets = document.querySelectorAll('#safety-presets button[data-preset]');
    Array.prototype.forEach.call(presets, function (btn) {
      btn.addEventListener('click', function () { applySafetyPreset(btn.getAttribute('data-preset')); });
    });
    SAFETY_FLAGS.forEach(function (flag) {
      var box = safetyBox(flag);
      if (box) box.addEventListener('change', function () { onSafetyFlag(box); });
    });
    var saveRulesBtn = $('safety-rules-save');
    if (saveRulesBtn) saveRulesBtn.addEventListener('click', saveRules);
    mountPickers();
  }

  function start() {
    loadChecklist();
    loadLibrary();
    loadBackups();
    loadSafety();
    loadRules();
    if (window._i18n && window._i18n.onLocaleChange) {
      window._i18n.onLocaleChange(function () {
        loadChecklist();
        loadLibrary();
        loadBackups();
        loadSafety();
        loadRules();
      });
    }
  }

  // The words arrive over the network: the page paints when they are here.
  function whenWords() {
    wire();                    // the buttons work even before the words arrive
    var w = window._i18n;
    if (w && w.ready) w.ready().then(start, start);
    else start();
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', whenWords);
  else whenWords();
})();
