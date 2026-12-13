// boardroom-vault.js — the script of boardroom-vault.html, in a file of its own.
//
// It used to be an inline <script> block. An inline block only runs
// if the policy of the page allows 'unsafe-inline' in script-src, and
// the strict policy does not: a file of its own is served by the same
// origin as the page, so 'self' is enough.
    const $ = (id) => document.getElementById(id);
    // The words of the app: the dictionary when it has arrived, the English
    // text written here when it has not.
    const t = (key, fallback, vars) => (window.BoardroomI18n ? window.BoardroomI18n.t(key, fallback, vars)
      : String(fallback == null ? key : fallback).replace(/\{(\w+)\}/g, (m, k) => (vars && vars[k] !== undefined ? vars[k] : m)));
    let currentKind = '';
    let allData = null;
    const KIND_KEYS = {
      ceo_created: 'kind_ceo_created',
      autonomy_changed: 'kind_autonomy_changed',
      tier_advanced: 'kind_tier_advanced',
      note: 'kind_note',
    };
    function kindLabel(kind) {
      const key = KIND_KEYS[kind];
      return key ? t('boardroom-vault.' + key, kind) : kind;
    }
    function esc(s){return (s||'').replace(/[&<>\"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
    function ago(ts){const m=Math.floor((Date.now()-ts*1000)/60000);if(m<1)return t('boardroom.just_now','just now');if(m<60)return t('boardroom.ago_minutes_short','{n}m',{n:m});const h=Math.floor(m/60);if(h<24)return t('boardroom.ago_hours_short','{n}h',{n:h});const d=Math.floor(h/24);return t('boardroom.ago_days_short','{n}d',{n:d});}

    async function load() {
      try {
        const r = await fetch(`/api/boardroom/vault${currentKind?'?kind='+encodeURIComponent(currentKind):''}`, { credentials:'include' });
        allData = await r.json();
        renderFacets();
        renderList();
      } catch (e) {
        $('list').innerHTML = `<div class="empty">${t('boardroom-vault.could_not_load','Could not load.')}</div>`;
      }
    }
    function renderFacets() {
      const total = allData.items.length; // not strictly total but matched set
      // Compute total from kinds if no filter, else show "X matching <kind>"
      const allKinds = allData.kinds || [];
      $('total').textContent = '(' + (currentKind ? allData.items.length : allKinds.reduce((s,k)=>s+k.n,0)) + ')';
      const facets = $('facets');
      facets.innerHTML = allKinds.map(k => `
        <div class="facet ${k.kind===currentKind?'active':''}" data-kind="${esc(k.kind)}">
          ${esc(kindLabel(k.kind))}
          <span class="n">${k.n}</span>
        </div>`).join('');
      facets.querySelectorAll('.facet').forEach(f => {
        f.onclick = () => { currentKind = f.dataset.kind || ''; load(); };
      });
      document.querySelector('.facet[data-kind=""]').onclick = () => { currentKind = ''; load(); };
    }
    function renderList() {
      const el = $('list');
      const items = allData.items || [];
      if (!items.length) { el.innerHTML = `<div class="empty">${t('boardroom-vault.no_decisions','No decisions recorded yet.')}</div>`; return; }
      el.innerHTML = items.map(d => {
        const body = d.body_obj ? `<pre>${esc(JSON.stringify(d.body_obj, null, 2))}</pre>` : '';
        const ceo = d.ceo_name ? `· ${esc(d.ceo_name)} (${esc(d.ceo_project||'')})` : '';
        return `
        <div class="item" data-id="${d.id}">
          <div class="head">
            <span class="kind ${esc(d.kind)}">${esc(kindLabel(d.kind))}</span>
            <span class="title">${esc(d.title)}</span>
          </div>
          <div class="meta">
            <span>${esc(d.user_name || '—')} ${ceo}</span>
            <span>${t('boardroom.ago_suffix','{ts} ago',{ts:ago(d.created_at)})}</span>
          </div>
          <div class="body">${body}</div>
        </div>`;
      }).join('');
      el.querySelectorAll('.item .head, .item .meta').forEach(h => {
        h.onclick = () => { h.closest('.item').classList.toggle('open'); };
      });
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
  
