// boardroom.js — the script of boardroom.html, in a file of its own.
//
// It used to be an inline <script> block. An inline block only runs
// if the policy of the page allows 'unsafe-inline' in script-src, and
// the strict policy does not: a file of its own is served by the same
// origin as the page, so 'self' is enough.
    // The words of the app: the dictionary when it has arrived, the English
    // text written here when it has not.
    const t = (key, fallback, vars) => (window.BoardroomI18n ? window.BoardroomI18n.t(key, fallback, vars)
      : String(fallback == null ? key : fallback).replace(/\{(\w+)\}/g, (m, k) => (vars && vars[k] !== undefined ? vars[k] : m)));

    async function load() {
      const el = document.getElementById('list');
      try {
        const r = await fetch('/api/boardroom/inbox', { credentials: 'include' });
        const data = await r.json();
        if (!data.items || data.items.length === 0) {
          // Empty boardroom — offer the curated starter pack (2026-07-16).
          el.innerHTML = await renderStarterPackPrompt();
          return;
        }
        // A last message that is a failure of the provider is a state of the
        // agent, not words of the CEO: one line that says what failed and
        // that the thread is where to try again (design critique, 2-jan).
        const failed = (f) => {
          const cause = ['no_credit', 'bad_key'].includes(f.cause) ? f.cause : 'error';
          const fallback = {
            no_credit: 'Could not answer: {provider} has no credit left. Open to try again.',
            bad_key: 'Could not answer: {provider} refused the key. Open to try again.',
            error: 'Could not answer: {provider} failed. Open to try again.',
          }[cause];
          return `<span class="failed">${escapeHtml(t('boardroom.failed_' + cause, fallback, {provider: f.provider || '?'}))}</span>`;
        };
        const card = (c) => {
          const m = c.last_message;
          const preview = m && m.failure
            ? failed(m.failure)
            : m
              ? `<span class="prefix">${m.role === 'chairman' ? t('boardroom.you_prefix', '📤 You') : t('boardroom.ceo_prefix', '🧑 CEO')}:</span>${escapeHtml(m.content || '…')}`
              : `<em>${t('boardroom.no_activity', 'No recent activity')}</em>`;
          // A time only when there is one: an agent that never did anything
          // shows none, never an invented "just now".
          const ago = m ? `${formatAgo(m.created_at * 1000)}` : (c.events_24h ? t('boardroom.events_24h', '{n} events · 24h', {n: c.events_24h}) : '');
          return `
            <a class="ceo" href="/boardroom/ceo/${c.id}" style="text-decoration:none;color:inherit;display:block">
              <div class="head">
                <span class="name">${escapeHtml(c.name)}</span>
                <span class="status"><span class="dot s-${escapeHtml(stateOf(c))}" aria-hidden="true"></span>${escapeHtml(m && m.failure ? t('boardroom.state_failed', 'failed') : c.status_label)}</span>
              </div>
              <div class="preview">${preview}</div>
              <div class="meta">
                <span>${escapeHtml(c.role || c.level || '')}${c.project_slug ? ' · ' + escapeHtml(c.project_slug) : ''}</span>
                <span>${ago}</span>
              </div>
            </a>`;
        };
        // The cards in groups, the ones that need the owner first; the
        // dormant ones folded away (design critique, 2-jan).
        const groups = [
          ['needs', t('boardroom.group_needs', 'Needs you')],
          ['working', t('boardroom.group_working', 'Working')],
          ['idle', t('boardroom.group_idle', 'Waiting for work')],
          ['dormant', null],
        ];
        el.innerHTML = groups.map(([key, title]) => {
          const cards = data.items.filter(c => groupOf(c) === key);
          if (!cards.length) return '';
          const body = `<div class="cards">${cards.map(card).join('')}</div>`;
          if (key === 'dormant') {
            return `<details class="group" data-group="dormant"><summary>${escapeHtml(t('boardroom.group_dormant', 'Dormant ({n})', {n: cards.length}))}</summary>${body}</details>`;
          }
          return `<section class="group" data-group="${key}"><h2>${escapeHtml(title)} <span class="count">${cards.length}</span></h2>${body}</section>`;
        }).join('');
      } catch (e) {
        el.innerHTML = `<div class="empty">${t('boardroom.could_not_load', 'Could not load. Retry?')}</div>`;
      }
    }

    // Empty-state CTA: ship the curated starter C-Suite in one click.
    async function renderStarterPackPrompt() {
      let pack = [];
      try {
        const r = await fetch('/api/boardroom/starter-pack', { credentials: 'include' });
        if (r.ok) {
          const d = await r.json();
          pack = d.items || [];
        }
      } catch (e) {}
      const tiles = pack.map(p => `
        <div class="pack-tile">
          <span class="pack-avatar">${p.avatar}</span>
          <div class="pack-name">${escapeHtml(p.name)}</div>
          <div class="pack-title">${escapeHtml(p.title)}</div>
        </div>`).join('');
      return `
        <div class="empty pack-empty">
          <div class="pack-headline">${t('boardroom.pack_headline', '🏛️ Your Boardroom is empty')}</div>
          <p class="pack-lead">${t('boardroom.pack_lead', 'Spin up a curated C-Suite of 12 AI CEOs — each one a specialist in their domain (strategy, finance, engineering, design, marketing, sales, legal, customer success…). They join your inbox in seconds.')}</p>
          <div class="pack-grid">${tiles}</div>
          <div class="pack-actions">
            <button class="btn primary" id="seedPackBtn">${t('boardroom.pack_add', '🚀 Add the full C-Suite')}</button>
            <a class="btn ghost" href="/boardroom/create">${t('boardroom.pack_create_manual', '+ Create one manually')}</a>
          </div>
          <p class="pack-foot">${t('boardroom.pack_foot', 'Idempotent: you can re-run this anytime without duplicates.')}</p>
        </div>`;
    }

    document.addEventListener('click', async (e) => {
      if (e.target && e.target.id === 'seedPackBtn') {
        const btn = e.target;
        btn.disabled = true; btn.textContent = t('boardroom.adding', '⏳ Adding C-Suite…');
        try {
          const r = await fetch('/api/boardroom/seed-starter', {
            method: 'POST', credentials: 'include',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({}),
          });
          const data = await r.json();
          const n = (data.created || []).length;
          const s = (data.skipped_existing || []).length;
          btn.textContent = n > 0 ? t('boardroom.added', '✅ Added {n} CEOs', {n}) : t('boardroom.up_to_date', '✅ Already up to date ({n} present)', {n: s});
          setTimeout(() => load(), 800);
        } catch (err) {
          btn.textContent = t('boardroom.reach_error', '❌ Could not reach server');
          btn.disabled = false;
        }
      }
    });
    // The state of a card, one word the styles know: a failure of the
    // provider and a blocked agent are "blocked", a busy agent is "working".
    function stateOf(c) {
      const m = c.last_message;
      if (m && m.failure) return 'blocked';
      const s = String(c.status || '').toLowerCase();
      if (s === 'active' || s === 'thinking') return 'working';
      return ['working', 'waiting', 'blocked', 'paused', 'dormant', 'idle'].includes(s) ? s : 'idle';
    }
    // The group of a card: what needs the owner, what works, what waits,
    // and what has been asleep for a week.
    function groupOf(c) {
      const s = stateOf(c);
      if (s === 'blocked' || s === 'waiting') return 'needs';
      if (s === 'working') return 'working';
      if (s === 'dormant') return 'dormant';
      return 'idle';
    }
    function escapeHtml(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
    function formatAgo(ms) {
      const m = Math.floor(Math.max(0, Date.now() - ms) / 60000);
      if (m < 1) return t('boardroom.just_now', 'just now');
      if (m < 60) return t('boardroom.ago_minutes', '{n}m ago', {n: m});
      const h = Math.floor(m / 60);
      if (h < 24) return t('boardroom.ago_hours', '{n}h ago', {n: h});
      const d = Math.floor(h / 24);
      return t('boardroom.ago_days', '{n}d ago', {n: d});
    }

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
  
