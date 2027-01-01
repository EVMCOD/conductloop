// boardroom-portfolio.js — the script of boardroom-portfolio.html, in a file of its own.
//
// It used to be an inline <script> block. An inline block only runs
// if the policy of the page allows 'unsafe-inline' in script-src, and
// the strict policy does not: a file of its own is served by the same
// origin as the page, so 'self' is enough.
    // The words of the app: the dictionary when it has arrived, the English
    // text written here when it has not.
    const t = (key, fallback, vars) => (window.BoardroomI18n ? window.BoardroomI18n.t(key, fallback, vars)
      : String(fallback == null ? key : fallback).replace(/\{(\w+)\}/g, (m, k) => (vars && vars[k] !== undefined ? vars[k] : m)));
    function esc(s){return (s||'').replace(/[&<>\"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
    function ago(ts){const m=Math.floor((Date.now()-ts*1000)/60000);if(m<1)return t('boardroom.just_now','just now');if(m<60)return t('boardroom.ago_minutes_short','{n}m',{n:m});const h=Math.floor(m/60);if(h<24)return t('boardroom.ago_hours_short','{n}h',{n:h});const d=Math.floor(h/24);return t('boardroom.ago_days_short','{n}d',{n:d});}
    function statusIcon(s){return ({idle:'🟢',working:'🟢',waiting:'🟡',blocked:'🔴',paused:'⚪',active:'🟢',dormant:'💤'}[(s||'').toLowerCase()] || '⚪');}
    // The goals of the week of a business, one line each (plan step 5):
    // "🎯 Revenue, last 7 days: 320 of 500 · 64% · behind". Money is in cents.
    function goalNumber(metric, n){return metric === 'revenue_7d' ? String(Math.round(n/100)) : String(n);}
    function goals(list){
      if (!list || !list.length) return '';
      const colour = {met:'var(--ok, #2e7d32)', behind:'var(--warn, #c77700)', no_data:'var(--muted)'};
      return list.map(g => {
        const label = t('boardroom-portfolio.metric_' + g.metric, g.label || g.metric);
        const line = g.current == null
          ? esc(label)
          : esc(t('boardroom-portfolio.goal_line', '{label}: {current} of {target}',
                  {label: label, current: goalNumber(g.metric, g.current), target: goalNumber(g.metric, g.target)}))
            + (g.share == null ? '' : ' · ' + g.share + '%');
        const word = t('boardroom-portfolio.goal_' + g.status, g.status);
        return `<div class="goal" data-goal-status="${esc(g.status)}" style="font-size:12px;margin-top:3px">🎯 ${line} · <span style="color:${colour[g.status] || 'var(--muted)'}">${esc(word)}</span></div>`;
      }).join('');
    }
    async function load() {
      try {
        const r = await fetch('/api/boardroom/portfolio', { credentials:'include' });
        const data = await r.json();
        render(data);
      } catch (e) {
        document.getElementById('tbody').innerHTML = `<tr><td colspan="5" class="empty">${t('boardroom-portfolio.could_not_load','Could not load.')}</td></tr>`;
      }
    }
    function render(data) {
      const k = data.kpis || {};
      document.getElementById('kpi-total').textContent = k.projects_total ?? '—';
      document.getElementById('kpi-ceo').textContent = k.projects_with_ceo ?? '—';
      document.getElementById('kpi-decisions').textContent = k.projects_with_decisions ?? '—';
      const items = data.projects || [];
      if (!items.length) {
        document.getElementById('tbody').innerHTML = `<tr><td colspan="5" class="empty">${t('boardroom-portfolio.no_projects','No projects discovered.')}</td></tr>`;
        return;
      }
      document.getElementById('tbody').innerHTML = items.map(p => {
        const ceo = p.ceo || {};
        const lastD = p.last_decision || {};
        return `
        <tr>
          <td><strong>${esc(p.name)}</strong><br/><span style="color:var(--muted);font-size:11px">${esc(p.key)}</span>${goals(p.goals)}</td>
          <td>${ceo.id ? `<a href="/boardroom/ceo/${ceo.id}">${esc(ceo.name)}</a>` : '<span style="color:var(--muted)">' + t('boardroom-portfolio.unassigned','— unassigned —') + '</span>'}</td>
          <td>${ceo.status ? `<span class="status">${statusIcon(ceo.status)} ${esc(ceo.status)}</span>` : '—'}</td>
          <td>${lastD.id ? `<span style="color:var(--muted);font-size:12px">[${esc(lastD.kind||'?')}] ${esc(lastD.title||'')}<br/>${t('boardroom.ago_suffix','{ts} ago',{ts:ago(lastD.created_at)})}</span>` : '<span style="color:var(--muted)">—</span>'}</td>
          <td style="color:var(--muted);font-size:12px">${p.age_days == null ? '—' : t('boardroom-portfolio.age_days','{n}d',{n:p.age_days})}</td>
        </tr>`;
      }).join('');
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
  
