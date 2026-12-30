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

    whenWords(() => {
      // When the person switches the language, the words around the page
      // change too.
      if (window._i18n && window._i18n.onLocaleChange) window._i18n.onLocaleChange(() => {
        if (analytics) renderAnalytics(analytics);
        if (captures) renderInbox(captures);
        if (cacheStats) renderCacheStats(cacheStats);
        if (documents) renderDocuments(documents);
      });
      loadAnalytics(); loadCacheStats(); loadInbox(); loadDocuments();
    });

