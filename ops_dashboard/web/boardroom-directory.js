// boardroom-directory.js — the script of boardroom-directory.html, in a file of its own.
//
// It used to be an inline <script> block. An inline block only runs
// if the policy of the page allows 'unsafe-inline' in script-src, and
// the strict policy does not: a file of its own is served by the same
// origin as the page, so 'self' is enough.
    const $ = (id) => document.getElementById(id);
    let items = [];
    // The words of the app: the dictionary when it has arrived, the English
    // text written here when it has not.
    const t = (key, fallback, vars) => (window.BoardroomI18n ? window.BoardroomI18n.t(key, fallback, vars)
      : String(fallback == null ? key : fallback).replace(/\{(\w+)\}/g, (m, k) => (vars && vars[k] !== undefined ? vars[k] : m)));
    function esc(s){return (s||'').replace(/[&<>\"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
    function ago(ts){if(!ts)return '—';const m=Math.floor((Date.now()-ts*1000)/60000);if(m<1)return t('boardroom.just_now','just now');if(m<60)return t('boardroom.ago_minutes_short','{n}m',{n:m});const h=Math.floor(m/60);if(h<24)return t('boardroom.ago_hours_short','{n}h',{n:h});const d=Math.floor(h/24);return t('boardroom.ago_days_short','{n}d',{n:d});}
    function statusIcon(s){return ({idle:'🟢',working:'🟢',waiting:'🟡',blocked:'🔴',paused:'⚪',active:'🟢'}[(s||'').toLowerCase()] || '⚪');}

    async function load() {
      try {
        const r = await fetch('/api/boardroom/directory', { credentials:'include' });
        const data = await r.json();
        items = data.items || [];
        render();
      } catch (e) {
        $('tbody').innerHTML = `<tr><td colspan="8" class="empty">${t('boardroom-directory.could_not_load','Could not load.')}</td></tr>`;
      }
    }
    function render() {
      const q = $('q').value.trim().toLowerCase();
      const list = q ? items.filter(c => (c.name+c.role+c.level+(c.project_slug||'')+(c.capabilities||'')).toLowerCase().includes(q)) : items;
      $('count').textContent = `${list.length} CEO${list.length===1?'':'s'}`;
      if (!list.length) { $('tbody').innerHTML = `<tr><td colspan="8" class="empty">${t('boardroom-directory.no_match','No CEOs match.')}</td></tr>`; return; }
      $('tbody').innerHTML = list.map(c => {
        const tier = c.default_tier || '—';
        return `
        <tr>
          <td><a href="/boardroom/ceo/${c.id}"><strong>${esc(c.name)}</strong></a><br/><span style="color:var(--cl-ink-muted);font-size:11px">${esc(c.role || c.level || '')}</span></td>
          <td>${esc(c.project_slug || '—')}</td>
          <td><span class="pill tier${tier}">${t('boardroom-directory.tier_label','Tier {n}',{n:tier})}</span></td>
          <td>${esc(c.maturity_stage || '—')}</td>
          <td>${c.tools_count || 0}</td>
          <td><span class="status">${statusIcon(c.status)} ${esc(c.status||'—')}</span><br/><span style="color:var(--cl-ink-muted);font-size:11px">${ago(c.last_active_at)}</span></td>
          <td>${c.message_count || 0}</td>
          <td>
            <a href="/boardroom/ceo/${c.id}" title="${t('boardroom-directory.open_thread_title','Open thread')}">💬</a>
            &nbsp;
            <a href="/boardroom/autonomy/${c.id}" title="${t('boardroom-directory.configure_autonomy_title','Configure autonomy')}">⚙</a>
          </td>
        </tr>`;
      }).join('');
    }
    $('q').addEventListener('input', render);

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
  
