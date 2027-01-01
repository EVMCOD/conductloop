// boardroom-recap.js — the script of boardroom-recap.html, in a file of its own.
//
// It used to be an inline <script> block. An inline block only runs
// if the policy of the page allows 'unsafe-inline' in script-src, and
// the strict policy does not: a file of its own is served by the same
// origin as the page, so 'self' is enough.
    // The words of the app: the dictionary when it has arrived, the English
    // text written here when it has not.
    const t = (key, fallback, vars) => (window.BoardroomI18n ? window.BoardroomI18n.t(key, fallback, vars)
      : String(fallback == null ? key : fallback).replace(/\{(\w+)\}/g, (m, k) => (vars && vars[k] !== undefined ? vars[k] : m)));
    function escapeHtml(s) { return (s || '').replace(/[&<>\"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
    function statusIcon(s) { const m = { idle:'🟢', working:'🟢', waiting:'🟡', blocked:'🔴', paused:'⚪', active:'🟢', dormant:'💤' }; return m[(s||'').toLowerCase()] || '⚪'; }
    function statusClass(s) { const x=(s||'').toLowerCase(); if (x==='blocked') return 'bad'; if (x==='waiting') return 'warn'; if (x==='paused') return ''; if (x==='dormant') return ''; return 'ok'; }
    function ago(ts) {
      const diff = Math.max(0, Date.now() - ts * 1000);
      const m = Math.floor(diff / 60000);
      if (m < 1) return t('boardroom.just_now', 'just now');
      if (m < 60) return t('boardroom.ago_minutes', '{n}m ago', {n: m});
      const h = Math.floor(m / 60);
      if (h < 24) return t('boardroom.ago_hours', '{n}h ago', {n: h});
      const d = Math.floor(h / 24);
      return t('boardroom.ago_days', '{n}d ago', {n: d});
    }
    const $ = (id) => document.getElementById(id);
    async function load() {
      let data;
      try {
        const r = await fetch('/api/boardroom/recap', { credentials: 'include' });
        data = await r.json();
      } catch (e) {
        document.body.insertAdjacentHTML('beforeend', `<div class="empty">${t('boardroom-recap.could_not_load', 'Could not load recap.')}</div>`);
        return;
      }
      render(data);
    }
    function render(data) {
      $('sub').textContent = t('boardroom-recap.generated', 'Generated {ts}', {ts: ago(data.generated_at)});
      // Top of mind: Holding CEO synthesis (LLM-cached)
      const syn = data.synthesis || {};
      const text = syn.text || t('boardroom-recap.no_synthesis', '(no synthesis yet)');
      $('topOfMind').textContent = text;
      const badge = $('sourceBadge');
      if (syn.source === 'llm') {
        badge.textContent = syn.cached
          ? t('boardroom-recap.llm_cached', 'LLM · {provider} · cached', {provider: syn.provider || '?'})
          : t('boardroom-recap.llm', 'LLM · {provider}', {provider: syn.provider || '?'});
        badge.style.cssText = 'display:inline-block;padding:2px 7px;border-radius:5px;font-size:10px;background:rgba(34,197,94,.15);color:var(--ok);text-transform:uppercase;letter-spacing:.05em;font-weight:600';
      } else if (syn.source === 'static') {
        badge.textContent = t('boardroom-recap.static_badge', 'STATIC (no BYOK provider)');
        badge.style.cssText = 'display:inline-block;padding:2px 7px;border-radius:5px;font-size:10px;background:rgba(245,158,11,.15);color:var(--warn);text-transform:uppercase;letter-spacing:.05em;font-weight:600';
      } else {
        badge.style.display = 'none';
      }
      // Anomalies of the businesses (high and medium, from the detector)
      const anEl = $('anomalies');
      if (!data.anomalies || !data.anomalies.length) {
        anEl.innerHTML = `<div class="empty">${t('boardroom-recap.no_anomalies', 'No anomalies in the businesses.')}</div>`;
      } else {
        anEl.innerHTML = data.anomalies.map(a => `
          <div class="ceo-row">
            <span>${escapeHtml(a.message || a.kind || '')}</span>
            <span class="badge ${a.severity === 'high' ? 'bad' : 'warn'}">${escapeHtml(a.severity || '')}</span>
          </div>
        `).join('');
      }
      // CEOs
      const ceosEl = $('ceos');
      if (!data.ceos || !data.ceos.length) {
        ceosEl.innerHTML = `<div class="empty">${t('boardroom-recap.no_ceos', 'No CEOs yet. Create one to start.')}</div>`;
      } else {
        ceosEl.innerHTML = data.ceos.map(c => `
          <div class="ceo-row">
            <a href="/boardroom/ceo/${c.id}">
              <span class="icon">${statusIcon(c.status)}</span>${escapeHtml(c.name)}
              <span class="badge ${statusClass(c.status)}">${escapeHtml(c.status || 'idle')}</span>
            </a>
            <span style="color:var(--muted);font-size:12px">${escapeHtml(c.project_slug || c.role || '')}</span>
          </div>
        `).join('');
      }
      // Messages
      const msgEl = $('messages');
      if (!data.recent_messages || !data.recent_messages.length) {
        msgEl.innerHTML = `<div class="empty">${t('boardroom-recap.no_messages_7d', 'No chairman ⇄ CEO messages in the last 7 days.')}</div>`;
      } else {
        msgEl.innerHTML = data.recent_messages.map(m => `
          <div class="ceo-row">
            <a href="/boardroom/ceo/${m.member_id || ''}" style="flex:1">
              <strong>${escapeHtml(m.ceo_name || 'CEO')}</strong>: ${escapeHtml((m.content || '').slice(0,140))}
            </a>
            <span style="color:var(--muted);font-size:12px">${ago(m.created_at)}</span>
          </div>
        `).join('');
      }
      // Projects
      const prEl = $('projects');
      if (!data.projects || !data.projects.length) {
        prEl.innerHTML = `<div class="empty">${t('boardroom-recap.no_projects', 'No projects discovered.')}</div>`;
      } else {
        prEl.innerHTML = data.projects.map(p => `
          <div class="ceo-row">
            <span>${escapeHtml(p.name)}</span>
            <span style="color:var(--muted);font-size:12px">${escapeHtml(p.key || '')}</span>
          </div>
        `).join('');
      }
    }
    $('refreshBtn').onclick = async () => {
      $('refreshBtn').disabled = true;
      $('refreshBtn').textContent = t('boardroom-recap.regenerating', '⟳ Regenerating...');
      try {
        const r = await fetch('/api/boardroom/recap/refresh', { method:'POST', credentials:'include' });
        const d = await r.json();
        if (d.synthesis && d.synthesis.text) {
          // Reload the whole recap to get fresh data + the new synthesis
          await load();
        } else {
          notifyError(t('boardroom-recap.refresh_failed', 'Refresh failed'));
        }
      } catch (e) {
        notifyError(t('boardroom-recap.refresh_error', 'Refresh error: {msg}', {msg: e.message}));
      } finally {
        $('refreshBtn').disabled = false;
        $('refreshBtn').textContent = t('boardroom-recap.regenerate', '↻ Regenerate');
      }
    };

    // The words arrive over the network: paint when they are here, and paint
    // again if the person changes the language.
    function start() {
      if (window.BoardroomI18n) {
        BoardroomI18n.ready(load);
        BoardroomI18n.onChange(load);
      } else {
        load();
      }
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
    else start();
  
