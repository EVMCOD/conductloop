// boardroom-thread.js — the script of boardroom-thread.html, in a file of its own.
//
// It used to be an inline <script> block. An inline block only runs
// if the policy of the page allows 'unsafe-inline' in script-src, and
// the strict policy does not: a file of its own is served by the same
// origin as the page, so 'self' is enough.
    // The words of the app: the dictionary when it has arrived, the English
    // text written here when it has not.
    const t = (key, fallback, vars) => (window.BoardroomI18n ? window.BoardroomI18n.t(key, fallback, vars)
      : String(fallback == null ? key : fallback).replace(/\{(\w+)\}/g, (m, k) => (vars && vars[k] !== undefined ? vars[k] : m)));
    // The buttons of the dialog speak the language of the person: the shared
    // dictionary holds them in every language.
    const _confirmLabels = () => ({
      confirm: t('common.confirm', 'Confirm'),
      cancel: t('common.cancel', 'Cancel'),
    });
    const ceoId = parseInt(location.pathname.split('/').pop(), 10) || 0;
    const $ = (id) => document.getElementById(id);
    let ceo = null;

    async function load() {
      try {
        const r = await fetch(`/api/boardroom/ceo/${ceoId}`, { credentials: 'include' });
        if (!r.ok) {
          $('name').textContent = t('boardroom-thread.not_found', 'CEO not found');
          return;
        }
        ceo = await r.json();
        document.title = `${ceo.name} — Boardroom`;
        $('name').textContent = ceo.name;
        $('role').textContent = (ceo.role || ceo.level || '') + (ceo.project_slug ? ' · ' + ceo.project_slug : '');
        $('status').textContent = `${statusIcon(ceo.status)} ${ceo.status || 'idle'}`;
        $('cfg').href = `/boardroom/autonomy/${ceo.id}`;
        $('navAutonomy').href = `/boardroom/autonomy/${ceo.id}`;
        const a = ceo.autonomy || {};
        $('tierPill').textContent = t('boardroom-thread.tier_value', 'Tier {n}', {n: a.default_tier || 2});
        $('maturity').textContent = a.maturity_stage || '—';
        const pa = a.per_action_obj || (typeof a.per_action === 'string' ? safeJson(a.per_action) : a.per_action) || {};
        $('toolsN').textContent = Object.keys(pa).length;
        $('require').textContent = a.require_chairman
          ? t('boardroom-thread.require_every_action', 'Required for every action')
          : t('boardroom-thread.per_tier_rules', 'Per-tier rules');
        renderMessages();
      } catch (e) {
        $('name').textContent = t('boardroom-thread.could_not_load', 'Could not load');
      }
    }

    function renderMessages() {
      const box = $('messages');
      const list = ceo.messages || [];
      if (!list.length) {
        box.innerHTML = `<div style="color:var(--muted);font-size:13px;text-align:center;padding:20px">${t('boardroom-thread.no_messages', 'No messages yet. Say hi 👋')}</div>`;
        return;
      }
      box.innerHTML = list.map(m => {
        const isUser = m.role === 'chairman';
        const isSys = m.role === 'system';
        return `
          <div class="msg ${isUser ? 'you' : isSys ? 'system' : ''}">
            <div class="who">${isUser ? t('boardroom-thread.you', 'You') : escapeHtml(ceo.name)}</div>
            <div class="body">${escapeHtml(m.content)}
              <div class="ts">${formatTs(m.created_at)}</div>
            </div>
          </div>`;
      }).join('');
      box.scrollTop = box.scrollHeight;
    }

    $('send').onclick = async () => {
      const txt = $('input').value.trim();
      if (!txt) return;
      $('send').disabled = true;
      $('send').classList.add('btn-loading');
      try {
        const r = await fetch(`/api/boardroom/ceo/${ceoId}/chat`, {
          method: 'POST', credentials: 'include',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ content: txt }),
        });
        const d = await r.json();
        if (d.ok && d.message) {
          ceo.messages.push(d.message);
          $('input').value = '';
          renderMessages();
          // If accepted (background LLM is generating), show thinking + subscribe to SSE.
          if (r.status === 202) {
            $('thinking').style.display = '';
            subscribeToStream(d.message.id);
          } else {
            showToast(t('boardroom-thread.sent', 'Sent'), false);
          }
        } else {
          showToast(t('boardroom-thread.send_failed', 'Send failed: {msg}', {msg: d.error || 'unknown'}), true);
        }
      } catch (e) {
        showToast(t('boardroom-thread.send_error', 'Send error: {msg}', {msg: e.message}), true);
      } finally {
        $('send').disabled = false;
        $('send').classList.remove('btn-loading');
        $('input').focus();
      }
    };
    let evtSource = null;
    function subscribeToStream(sinceId) {
      try { if (evtSource) evtSource.close(); } catch (_) {}
      evtSource = new EventSource(`/api/boardroom/ceo/${ceoId}/events?from_id=${sinceId}`, { withCredentials: true });
      evtSource.addEventListener('message', (ev) => {
        try {
          const m = JSON.parse(ev.data);
          if (m && ceo.messages.find(x => x.id === m.id)) return;  // dedupe
          ceo.messages.push(m);
          renderMessages();
          $('thinking').style.display = 'none';
        } catch (_) {}
      });
      evtSource.addEventListener('error', () => {
        // SSE connection closed or failed — silently stop. UI can re-poll
        // on demand if needed; we don't auto-retry to avoid runaway loops.
        try { if (evtSource) evtSource.close(); } catch (_) {}
        evtSource = null;
        $('thinking').style.display = 'none';
      });
    }
    $('input').addEventListener('keydown', (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') $('send').click();
    });

    function showToast(msg, isErr) {
      const t = document.getElementById('toast');
      t.textContent = msg;
      t.className = 'toast show' + (isErr ? ' err' : '');
      clearTimeout(showToast._h);
      showToast._h = setTimeout(() => { t.className = 'toast'; }, 3500);
    }
    function statusIcon(s) {
      const m = { idle: '🟢', working: '🟢', waiting: '🟡', blocked: '🔴', paused: '⚪' };
      return m[(s || '').toLowerCase()] || '⚪';
    }
    function escapeHtml(s) { return (s || '').replace(/[&<>\"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
    function formatTs(ts) { return new Date(ts * 1000).toLocaleString(); }
    function safeJson(s) { try { return JSON.parse(s); } catch (_) { return {}; } }

    // The words arrive over the network: paint when they are here, and paint
    // again if the person changes the language.
    function start() {
      if (window.BoardroomI18n) {
        BoardroomI18n.ready(function () { load(); loadChannels(); loadSkills(); });
        BoardroomI18n.onChange(function () { load(); loadChannels(); loadSkills(); });
      } else {
        load();
        loadChannels();
        loadSkills();
      }
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
    else start();

    // Skills panel (L7): the packs this CEO has, and the skills it actually runs.
    let allPacks = [];
    async function loadSkills() {
      try {
        const [pr, ar] = await Promise.all([
          fetch('/api/skills/packs', { credentials: 'include' }),
          fetch(`/api/agents/${ceoId}/skills`, { credentials: 'include' }),
        ]);
        const pd = await pr.json();
        const ad = await ar.json();
        allPacks = pd.packs || [];
        const installed = new Set(ad.packs || []);
        const sel = $('skillPackSelect');
        sel.innerHTML = allPacks
          .map(p => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.title)} — ${t('boardroom-thread.skills_count', '{n} skills', {n: p.skills.length})}</option>`)
          .join('');
        renderSkills(ad.skills || [], installed);
      } catch (e) {
        $('skillsList').innerHTML = `<div class="ch-empty">${t('boardroom-thread.failed_skills', 'Failed to load skills.')}</div>`;
      }
    }
    function renderSkills(skills, installedPacks) {
      const box = $('skillsList');
      if (!skills.length) {
        box.innerHTML = `<div class="ch-empty">${t('boardroom-thread.no_skills', 'No skills installed for this CEO yet. Install a pack so it works to its own playbook.')}</div>`;
        return;
      }
      const byPack = allPacks.filter(p => installedPacks.has(p.id));
      const descOf = {};
      for (const p of allPacks) for (const s of p.skills) descOf[s.name] = s.description;
      box.innerHTML = skills.map(s => `
        <div class="ch-row" data-skill="${escapeHtml(s.key)}">
          <div class="ch-meta">
            <div class="ch-name">${escapeHtml(s.key)}</div>
            <div class="ch-sub">${escapeHtml(descOf[s.key] || '')}</div>
          </div>
          <button class="ch-btn ghost sm" data-act="skill-toggle" data-skill="${escapeHtml(s.key)}" data-en="${s.enabled ? 0 : 1}">${s.enabled ? t('boardroom-thread.disable', 'Disable') : t('boardroom-thread.enable', 'Enable')}</button>
        </div>`).join('')
        + (byPack.length ? `<div class="ch-empty" style="padding-top:10px">${t('boardroom-thread.packs', 'Packs: {titles}', {titles: byPack.map(p => escapeHtml(p.title)).join(', ')})}</div>` : '');
    }
    async function showSkillsPreview() {
      const box = $('skillsPreview');
      box.hidden = false;
      box.innerHTML = `<div class="ch-empty">${t('boardroom-thread.loading', 'Loading…')}</div>`;
      try {
        const r = await fetch(`/api/agents/${ceoId}/skills/preview`, { credentials: 'include' });
        const d = await r.json();
        if (!r.ok) { box.innerHTML = `<div class="ch-empty">${escapeHtml(d.message || t('boardroom-thread.failed', 'Failed'))}</div>`; return; }
        const inc = (d.included || []).map(s => `<div class="ch-row"><div class="ch-meta"><div class="ch-name">${escapeHtml(s.name)}</div><div class="ch-sub">${escapeHtml(s.description || '')}</div></div></div>`).join('');
        const om = (d.omitted || []).map(s => `<div class="ch-row"><div class="ch-meta"><div class="ch-name">${escapeHtml(s.name)}</div><div class="ch-sub">${escapeHtml(s.description || '')} — ${escapeHtml(s.reason === 'too_large' ? t('boardroom-thread.too_large', 'too large to read whole') : t('boardroom-thread.did_not_fit', 'did not fit the prompt'))}</div></div></div>`).join('');
        box.innerHTML =
          `<div class="ch-name">${t('boardroom-thread.preview_heading', 'What this agent reads ({n} in full, {m} listed only)', {n: (d.included||[]).length, m: (d.omitted||[]).length})}</div>` +
          (inc || `<div class="ch-empty">${t('boardroom-thread.none_in_full', 'None in full.')}</div>`) +
          (om ? `<div class="ch-empty" style="padding-top:10px">${t('boardroom-thread.listed_only', 'Listed only:')}</div>${om}` : '');
      } catch (e) {
        box.innerHTML = `<div class="ch-empty">${t('boardroom-thread.failed_preview', 'Failed to load the preview.')}</div>`;
      }
    }
    async function skillAction(path, body) {
      const r = await fetch(`/api/agents/${ceoId}/skills/${path}`, {
        method: 'POST', credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      const d = await r.json();
      if (r.ok) { loadSkills(); return true; }
      showToast(d.message || d.error || t('boardroom-thread.failed', 'Failed'), true);
      return false;
    }

    // Channels panel (2026-07-16)
    async function loadChannels() {
      try {
        const r = await fetch(`/api/boardroom/ceo/${ceoId}/channels`, { credentials: 'include' });
        const d = await r.json();
        renderChannels(d.items || []);
      } catch (e) {
        $('channelsList').innerHTML = `<div class="ch-empty">${t('boardroom-thread.failed_channels', 'Failed to load channels.')}</div>`;
      }
    }
    function renderChannels(items) {
      const box = $('channelsList');
      if (!items.length) {
        box.innerHTML = `<div class="ch-empty">${t('boardroom-thread.no_channels', "No channels bound yet. Bind a Discord or Slack channel to receive this CEO's replies automatically.")}</div>`;
        return;
      }
      const iconFor = p => p === 'telegram' ? 'T' : p === 'discord' ? 'D' : '?';
      box.innerHTML = items.map(c => `
        <div class="ch-row" data-cid="${c.id}">
          <span class="ch-icon">${iconFor(c.platform)}</span>
          <div class="ch-meta">
            <div class="ch-name">${escapeHtml(c.target_name || c.target_id)}</div>
            <div class="ch-sub">${escapeHtml(c.platform)} - ${escapeHtml(c.direction)} - ${c.enabled ? t('boardroom-thread.enabled', 'enabled') : t('boardroom-thread.disabled', 'disabled')}${c.last_error ? ' - <span class="ch-err" title=\'' + escapeHtml(c.last_error) + '\'>[err]</span>' : ''}</div>
          </div>
          <button class="ch-btn ghost sm" data-act="toggle" data-cid="${c.id}" data-en="${c.enabled ? 0 : 1}">${c.enabled ? t('boardroom-thread.disable', 'Disable') : t('boardroom-thread.enable', 'Enable')}</button>
          <button class="ch-btn ghost sm" data-act="delete" data-cid="${c.id}">${t('boardroom-thread.remove', 'Remove')}</button>
        </div>`).join('');
    }
    document.addEventListener('click', async (e) => {
      const el = e.target;
      const act = el.dataset && el.dataset.act;
      if (act === 'skill-toggle') {
        const key = el.dataset.skill;
        const enabled = !!parseInt(el.dataset.en, 10);
        await skillAction('toggle', { skill: key, enabled });
        return;
      }
      if (el.id === 'previewSkillsBtn') {
        await showSkillsPreview();
        return;
      }
      if (el.id === 'installPackBtn') {
        const pack = $('skillPackSelect').value;
        if (!pack) { showToast(t('boardroom-thread.no_pack', 'No pack selected'), true); return; }
        el.disabled = true;
        const ok = await skillAction('install', { pack: pack });
        el.disabled = false;
        if (ok) showToast(t('boardroom-thread.pack_installed', 'Pack installed'));
        return;
      }
      if (act === 'toggle' || act === 'delete') {
        const cid = parseInt(el.dataset.cid, 10);
        if (act === 'delete' && !await confirmAction(t('boardroom-thread.unbind_confirm', 'Unbind this channel?'), _confirmLabels())) return;
        const method = act === 'delete' ? 'DELETE' : 'POST';
        const body = act === 'toggle' ? JSON.stringify({enabled: !!parseInt(el.dataset.en, 10)}) : null;
        const r = await fetch(`/api/boardroom/ceo/${ceoId}/channels/${cid}`, {
          method, credentials: 'include',
          headers: body ? {'Content-Type': 'application/json'} : undefined,
          body,
        });
        const d = await r.json();
        if (r.ok) loadChannels(); else showToast(d.error || t('boardroom-thread.failed', 'Failed'), true);
        return;
      }
      if (el.id === 'bindChannelBtn') {
        $('channelsForm').style.display = $('channelsForm').style.display === 'none' ? '' : 'none';
        return;
      }
      if (el.id === 'chCancelBtn') { $('channelsForm').style.display = 'none'; return; }
      if (el.id === 'chSaveBtn') {
        const platform = $('chPlatform').value.trim();
        const target_id = $('chTargetId').value.trim();
        const target_name = $('chTargetName').value.trim();
        const direction = $('chDirection').value;
        if (!platform || !target_id) { showToast(t('boardroom-thread.need_target', 'platform + target_id required'), true); return; }
        const r = await fetch(`/api/boardroom/ceo/${ceoId}/channels`, {
          method: 'POST', credentials: 'include',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({platform, target_id, target_name, direction}),
        });
        const d = await r.json();
        if (r.ok) {
          showToast(t('boardroom-thread.bound_ok', 'Bound OK'));
          $('channelsForm').style.display = 'none';
          $('chTargetId').value = ''; $('chTargetName').value = '';
          loadChannels();
        } else showToast(d.error || 'Failed', true);
        return;
      }
      if (el.id === 'testChannelBtn') {
        el.disabled = true; el.textContent = '...';
        try {
          const r = await fetch(`/api/boardroom/ceo/${ceoId}/channels/test`, {
            method: 'POST', credentials: 'include',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({text: 'test from ' + (ceo && ceo.name || 'CEO')}),
          });
          const d = await r.json();
          const ok = (d.deliveries || []).filter(x => x.ok).length;
          const total = (d.deliveries || []).length;
          const note = total === 0
            ? t('boardroom-thread.no_channels_toast', 'No channels bound yet')
            : t('boardroom-thread.test_sent', 'Sent {ok}/{total} OK', {ok: ok, total: total});
          showToast(note, ok !== total);
          loadChannels();
        } finally {
          el.disabled = false; el.textContent = t('boardroom-thread.test', '📤 Test');
        }
        return;
      }
    });
  
