// brain.js — the script of brain.html, in a file of its own.
//
// It used to be an inline <script> block. An inline block only runs
// if the policy of the page allows 'unsafe-inline' in script-src, and
// the strict policy does not: a file of its own is served by the same
// origin as the page, so 'self' is enough.
    const $ = s => document.querySelector(s);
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
    let analytics = null;
    let captures = null;
    let cacheStats = null;
    function renderAnalytics(d){
      $('#tiles').innerHTML = [
        [t('brain.tile_llm_calls'), d.llm.calls],
        [t('brain.tile_tokens'), d.llm.total_tokens],
        [t('brain.tile_spend'), '€' + (d.spend.total_cents/100).toFixed(2)],
        [t('brain.tile_memories'), d.memory_entries],
        [t('brain.tile_decisions'), d.decisions],
        [t('brain.tile_inbox_open'), d.inbox.open ?? 0],
      ].map(([l,n]) => `<div class="tile"><div class="n">${n}</div><div class="l">${l}</div></div>`).join('');
    }
    // The card of the prompt cache (task #284): how many calls the provider
    // served from its cache, how many tokens that saved and what they were
    // worth. A class, never an inline style: the page is served with a
    // strict policy.
    function renderCacheStats(d){
      const el = $('#cache-tiles');
      if (!el) return;
      if (!d.total_requests) {
        // No call was made yet: there is nothing to say about the cache.
        el.innerHTML = `<div class="muted cache-empty">${t('brain.cache_empty')}</div>`;
        return;
      }
      const hit = Number(d.hit_rate_pct || 0);
      const tokens = Number(d.tokens_saved || 0);
      const usd = Number(d.est_savings_usd || 0);
      el.innerHTML = [
        [t('brain.cache_hit_rate'), hit.toFixed(1) + '%'],
        [t('brain.cache_tokens_saved'), tokens.toLocaleString()],
        [t('brain.cache_savings'), '$' + usd.toFixed(2)],
      ].map(([l,n]) => `<div class="tile"><div class="n">${n}</div><div class="l">${l}</div></div>`).join('')
        + `<div class="muted cache-note">${t('brain.cache_summary', {
            requests: d.total_requests ?? 0, hits: d.cache_hits ?? 0 })}</div>`;
    }
    function renderCacheFailed(){
      const el = $('#cache-tiles');
      if (el) el.innerHTML = `<div class="muted cache-empty">${t('brain.cache_failed')}</div>`;
    }
    function renderInbox(d){
      $('#inbox').innerHTML = d.captures.length ? d.captures.map(c => `
        <div class="item">
          <div><div>${c.content}</div><div class="k">${c.kind}${c.source ? ' · '+c.source : ''}</div></div>
          <button class="cap-done" data-cap-id="${c.id}">${t('brain.done')}</button>
        </div>`).join('') : '<div class="muted">'+t('brain.inbox_empty')+'</div>';
    }

    async function loadAnalytics() {
      const d = await (await fetch('/api/brain/analytics')).json();
      analytics = d;
      renderAnalytics(d);
    }

    async function loadCacheStats() {
      try {
        const response = await fetch('/api/brain/cache-stats');
        const d = await response.json();
        if (!response.ok || (d && d.ok === false)) { renderCacheFailed(); return; }
        cacheStats = d;
        renderCacheStats(d);
      } catch (e) {
        renderCacheFailed();
      }
    }

    async function loadInbox() {
      const d = await (await fetch('/api/capture')).json();
      captures = d;
      renderInbox(d);
    }

    window.processCap = async (id) => {
      await fetch(`/api/capture/${id}/process`, {method:'POST'});
      loadInbox(); loadAnalytics();
    };

    $('#add').onclick = async () => {
      const v = $('#cap').value.trim(); if (!v) return;
      await fetch('/api/capture', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({content:v})});
      $('#cap').value=''; loadInbox(); loadAnalytics();
    };

    $('#recall').onclick = async () => {
      const q = $('#q').value.trim(); if (!q) return;
      const d = await (await fetch('/api/memory/recall?q=' + encodeURIComponent(q))).json();
      $('#recall-out').innerHTML = d.results.length ? d.results.map(r => `
        <div class="item"><div><div>${r.value}</div><div class="k">${r.key}</div></div>
        <div class="score">${(r.score*100|0)}% ${r.method}</div></div>`).join('')
        : '<div class="muted">'+t('brain.no_memories')+'</div>';
    };
    $('#q').addEventListener('keydown', e => { if (e.key === 'Enter') $('#recall').click(); });
    $('#cap').addEventListener('keydown', e => { if (e.key === 'Enter') $('#add').click(); });

    // ── The documents of the brain (task #289) ──────────────────────────
    // Every note of the vault and every page the connectors have synced,
    // in one list, with the word of the person and the source as filters.
    // The words of a document come from the server, so they are escaped
    // before they touch the page.
    let documents = null;
    let docSource = '';

    function esc(s) {
      return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
        return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];
      });
    }
    function docDate(seconds) {
      const when = Number(seconds) || 0;
      if (!when) return '';
      try { return new Date(when * 1000).toLocaleDateString(); }
      catch (e) { return ''; }
    }
    function renderDocPills(sources) {
      const el = $('#doc-pills');
      if (!el) return;
      const list = Array.isArray(sources) ? sources : [];
      const all = list.reduce((sum, s) => sum + (Number(s.count) || 0), 0);
      const pills = [{source: '', label: t('brain.documents_all'), count: all}]
        .concat(list.slice(0, 12).map(s => ({
          source: String(s.source || ''), label: String(s.source || ''), count: Number(s.count) || 0 })));
      el.innerHTML = pills.map(p => `
        <button class="pill${p.source === docSource ? ' is-active' : ''}" type="button"
                data-doc-source="${esc(p.source)}">${esc(p.label)}
          <span class="pill-count">${p.count}</span></button>`).join('');
    }
    function renderDocList(d) {
      const el = $('#doc-list');
      if (!el) return;
      const docs = (d && d.documents) || [];
      if (!docs.length) {
        el.innerHTML = `<div class="muted">${t('brain.documents_empty')}</div>`;
        return;
      }
      el.innerHTML = docs.map(doc => {
        const id = esc(doc.id);
        const note = '/note/' + id;
        const external = String(doc.url || '');
        const link = external || note;
        const when = docDate(doc.updated_at);
        return `
        <div class="doc">
          <div class="doc-main">
            <div class="doc-title"><a class="link" href="${esc(link)}"${external ? ' target="_blank" rel="noopener noreferrer"' : ''}>${esc(doc.title)}</a></div>
            <div class="doc-meta"><span class="badge">${esc(doc.source)}</span>${when ? `<span class="k">${esc(when)}</span>` : ''}</div>
            <div class="doc-snippet">${esc(doc.snippet)}</div>
          </div>
          <div class="doc-actions">
            ${external ? `<a class="doc-open" href="${esc(external)}" target="_blank" rel="noopener noreferrer">${t('brain.documents_open')}</a>` : ''}
            <a class="doc-note" href="${note}">${t('brain.documents_note')}</a>
          </div>
        </div>`;
      }).join('');
    }
    function renderDocuments(d) {
      documents = d;
      renderDocPills((d && d.sources) || []);
      renderDocList(d);
    }
    function renderDocumentsFailed() {
      const el = $('#doc-list');
      if (el) el.innerHTML = `<div class="muted">${t('brain.documents_failed')}</div>`;
    }
    async function loadDocuments() {
      const input = $('#doc-q');
      const q = input ? input.value.trim() : '';
      const source = docSource || '';
      const url = '/api/brain/documents?limit=20&q=' + encodeURIComponent(q)
        + (source ? '&source=' + encodeURIComponent(source) : '');
      try {
        const response = await fetch(url);
        const data = await response.json();
        if (!response.ok || !data || data.ok === false) { renderDocumentsFailed(); return; }
        renderDocuments(data);
      } catch (e) {
        renderDocumentsFailed();
      }
    }
    $('#doc-search').onclick = () => { loadDocuments(); };
    $('#doc-q').addEventListener('keydown', e => { if (e.key === 'Enter') loadDocuments(); });
    // The pills of the sources. A button carries the source it filters by
    // and the list listens: an inline handler does not run under a strict
    // policy.
    $('#doc-pills').addEventListener('click', e => {
      const btn = e.target.closest('button[data-doc-source]');
      if (!btn) return;
      docSource = btn.dataset.docSource || '';
      loadDocuments();
    });

    // The "done" button of every capture. It used to be an inline handler
    // (onclick="processCap(...)"), which does not run under a strict CSP:
    // the button carries the id of its capture and the list listens.
    $('#inbox').addEventListener('click', e => {
      const btn = e.target.closest('button[data-cap-id]');
      if (btn && window.processCap) window.processCap(btn.dataset.capId);
    });

    // ── The saved memories (task #299) ──────────────────────────────────
    // The manager of /brain: the memories the owner saved, with their
    // category and their pinned flag. The pinned ones are the memories that
    // are always in the prompt of the brain and of the team chat.
    let memories = [];
    let memSummary = null;
    let memFilter = 'all';
    let memQuery = '';
    let memEditing = '';
    let memTimer = null;

    // The words of the categories: the five of them, always the same.
    const MEM_CATEGORY_WORDS = {
      preference: 'brain.memories_preference',
      fact: 'brain.memories_fact',
      rule: 'brain.memories_rule',
      goal: 'brain.memories_goal',
      context: 'brain.memories_context',
    };
    function memCategoryWord(category) {
      const key = MEM_CATEGORY_WORDS[category] || MEM_CATEGORY_WORDS.fact;
      return t(key);
    }
    function memCategoryOptions(current) {
      return Object.keys(MEM_CATEGORY_WORDS).map(name =>
        '<option value="' + esc(name) + '"' + (name === current ? ' selected' : '') + '>'
        + esc(memCategoryWord(name)) + '</option>').join('');
    }
    function renderMemSummary(d) {
      const el = $('#mem-summary');
      if (!el) return;
      const s = (d && d.summary) || { total: 0, pinned: 0 };
      el.innerHTML = [
        [t('brain.memories_total'), Number(s.total) || 0],
        [t('brain.memories_pinned_count'), Number(s.pinned) || 0],
      ].map(([label, n]) =>
        '<div class="stat"><div class="stat-value">' + n + '</div>'
        + '<div class="stat-label">' + label + '</div></div>').join('');
    }
    function memCard(m) {
      const key = esc(m.key);
      const badges = '<span class="mem-badge">' + esc(memCategoryWord(m.category)) + '</span>'
        + (m.pinned ? '<span class="mem-badge is-pinned">' + t('brain.memories_pinned_badge') + '</span>' : '');
      if (memEditing === m.key) {
        // The edit of a memory: the value and the category, in the card
        // itself, with the two buttons that close it.
        return '<div class="mem-card is-editing">'
          + '<div class="mem-main">'
          + '<div class="mem-key">' + key + '</div>'
          + '<input class="mem-edit-value" id="mem-edit-value" value="' + esc(m.value) + '" />'
          + '<select class="mem-edit-category" id="mem-edit-category">'
          + memCategoryOptions(m.category) + '</select>'
          + '</div>'
          + '<div class="mem-actions">'
          + '<button type="button" data-mem-save="' + key + '">' + t('brain.memories_save') + '</button>'
          + '<button type="button" data-mem-cancel="1">' + t('brain.memories_cancel') + '</button>'
          + '</div></div>';
      }
      return '<div class="mem-card">'
        + '<div class="mem-main">'
        + '<div class="mem-key">' + key + '</div>'
        + '<div class="mem-value">' + esc(m.value) + '</div>'
        + '<div class="mem-meta">' + badges + '</div>'
        + '</div>'
        + '<div class="mem-actions">'
        + '<button type="button" data-mem-pin="' + key + '">'
        + (m.pinned ? t('brain.memories_unpin') : t('brain.memories_pin')) + '</button>'
        + '<button type="button" data-mem-edit="' + key + '">' + t('brain.memories_edit') + '</button>'
        + '<button type="button" data-mem-forget="' + key + '">' + t('brain.memories_forget') + '</button>'
        + '</div></div>';
    }
    function renderMemories(d) {
      const el = $('#mem-list');
      if (!el) return;
      memories = (d && d.memories) || [];
      memSummary = (d && d.summary) || null;
      renderMemSummary(d);
      if (!memories.length) {
        el.innerHTML = '<div class="muted mem-empty">' + t('brain.memories_empty') + '</div>';
        return;
      }
      el.innerHTML = memories.map(memCard).join('');
    }
    function renderMemoriesFailed() {
      const el = $('#mem-list');
      if (el) el.innerHTML = '<div class="muted mem-empty">' + t('brain.memories_failed') + '</div>';
    }
    async function memApi(method, path, body) {
      const opts = { method: method, headers: { 'Content-Type': 'application/json' } };
      if (body !== undefined) opts.body = JSON.stringify(body);
      const response = await fetch(path, opts);
      let data = {};
      try { data = await response.json(); } catch (e) { data = {}; }
      return { ok: response.ok && data.ok !== false, status: response.status, data: data };
    }
    async function loadMemories() {
      let url = '/api/brain/memories';
      const params = [];
      if (memQuery) params.push('q=' + encodeURIComponent(memQuery));
      if (memFilter === 'pinned') params.push('pinned=1');
      else if (memFilter && memFilter !== 'all') {
        params.push('category=' + encodeURIComponent(memFilter));
      }
      if (params.length) url += '?' + params.join('&');
      try {
        const r = await memApi('GET', url);
        if (!r.ok) { renderMemoriesFailed(); return; }
        renderMemories(r.data);
      } catch (e) {
        renderMemoriesFailed();
      }
    }
    $('#mem-add-button').onclick = async () => {
      const key = $('#mem-key').value.trim();
      const value = $('#mem-value').value.trim();
      if (!key || !value) return;
      const r = await memApi('POST', '/api/brain/memories', {
        key: key,
        value: value,
        category: $('#mem-category').value || 'fact',
        pinned: $('#mem-pinned').checked === true,
      });
      if (!r.ok) { renderMemoriesFailed(); return; }
      $('#mem-key').value = '';
      $('#mem-value').value = '';
      $('#mem-pinned').checked = false;
      loadMemories();
    };
    $('#mem-key').addEventListener('keydown', e => { if (e.key === 'Enter') $('#mem-value').focus(); });
    $('#mem-value').addEventListener('keydown', e => { if (e.key === 'Enter') $('#mem-add-button').click(); });
    // The pills of the filter and the three buttons of every card. The list
    // listens: an inline handler does not run under a strict policy.
    $('#mem-filters').addEventListener('click', e => {
      const btn = e.target.closest('button[data-mem-filter]');
      if (!btn) return;
      memFilter = btn.dataset.memFilter || 'all';
      const pills = $('#mem-filters').querySelectorAll('button[data-mem-filter]');
      for (const pill of pills) pill.classList.toggle('is-active', pill === btn);
      loadMemories();
    });
    $('#mem-q').addEventListener('input', () => {
      memQuery = $('#mem-q').value.trim();
      if (memTimer) clearTimeout(memTimer);
      memTimer = setTimeout(loadMemories, 200);
    });
    $('#mem-list').addEventListener('click', async e => {
      const pin = e.target.closest('button[data-mem-pin]');
      if (pin) {
        const key = pin.dataset.memPin;
        const current = memories.find(m => m.key === key);
        const r = await memApi('PATCH', '/api/brain/memories/' + encodeURIComponent(key),
          { pinned: !(current && current.pinned) });
        if (!r.ok) { renderMemoriesFailed(); return; }
        loadMemories();
        return;
      }
      const edit = e.target.closest('button[data-mem-edit]');
      if (edit) {
        memEditing = edit.dataset.memEdit;
        renderMemories({ memories: memories, summary: memSummary });
        return;
      }
      const forget = e.target.closest('button[data-mem-forget]');
      if (forget) {
        const r = await memApi('DELETE', '/api/brain/memories/' + encodeURIComponent(forget.dataset.memForget));
        if (!r.ok) { renderMemoriesFailed(); return; }
        loadMemories();
        return;
      }
      const save = e.target.closest('button[data-mem-save]');
      if (save) {
        const value = $('#mem-edit-value');
        const category = $('#mem-edit-category');
        const r = await memApi('PATCH', '/api/brain/memories/' + encodeURIComponent(save.dataset.memSave), {
          value: value ? value.value.trim() : '',
          category: category ? category.value : 'fact',
        });
        memEditing = '';
        if (!r.ok) { renderMemoriesFailed(); return; }
        loadMemories();
        return;
      }
      const cancel = e.target.closest('button[data-mem-cancel]');
      if (cancel) {
        memEditing = '';
        renderMemories({ memories: memories, summary: memSummary });
      }
    });

    whenWords(() => {
      // When the person switches the language, the words around the page
      // change too.
      if (window._i18n && window._i18n.onLocaleChange) window._i18n.onLocaleChange(() => {
        if (analytics) renderAnalytics(analytics);
        if (captures) renderInbox(captures);
        if (cacheStats) renderCacheStats(cacheStats);
        if (documents) renderDocuments(documents);
        renderMemories({ memories: memories, summary: memSummary });
      });
      loadAnalytics(); loadCacheStats(); loadInbox(); loadDocuments(); loadMemories();
    });

