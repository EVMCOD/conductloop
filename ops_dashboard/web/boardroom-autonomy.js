// boardroom-autonomy.js — the script of boardroom-autonomy.html, in a file of its own.
//
// It used to be an inline <script> block. An inline block only runs
// if the policy of the page allows 'unsafe-inline' in script-src, and
// the strict policy does not: a file of its own is served by the same
// origin as the page, so 'self' is enough.
    // The words of the app: the dictionary when it has arrived, the English
    // text written here when it has not.
    const t = (key, fallback, vars) => (window.BoardroomI18n ? window.BoardroomI18n.t(key, fallback, vars)
      : String(fallback == null ? key : fallback).replace(/\{(\w+)\}/g, (m, k) => (vars && vars[k] !== undefined ? vars[k] : m)));
    const ceoId = parseInt(location.pathname.split('/').pop(), 10) || 0;
    const $ = (id) => document.getElementById(id);
    let ceo = null;
    let allTools = [];
    const state = { tier: 2, maturity: 'traction', require_chairman: 0, per_action: {} };

    async function load() {
      try {
        const [a, c] = await Promise.all([
          fetch(`/api/boardroom/autonomy/${ceoId}`, {credentials:'include'}).then(r=>r.json()),
          fetch('/api/boardroom/tools', {credentials:'include'}).then(r=>r.json()),
        ]);
        ceo = a; allTools = c.tools || [];
        $('sub').textContent = `${ceo.name} · ${ceo.level || 'ceo'} · ${ceo.project_slug || t('boardroom-autonomy.no_project', 'no project')}`;
        $('backLink').href = `/boardroom/ceo/${ceo.id}`;
        const a2 = ceo.autonomy || {};
        state.tier = a2.default_tier || 2;
        state.maturity = a2.maturity_stage || 'traction';
        state.require_chairman = a2.require_chairman || 0;
        state.per_action = a2.per_action_obj || {};
        document.getElementById('require').checked = state.require_chairman === 1;
        render();
      } catch (e) {
        $('sub').textContent = t('boardroom-autonomy.could_not_load', 'Could not load.');
      }
    }
    function render() {
      document.querySelectorAll('[data-tier]').forEach(o => o.classList.toggle('active', parseInt(o.dataset.tier,10)===state.tier));
      document.querySelectorAll('[data-mat]').forEach(o => o.classList.toggle('active', o.dataset.mat===state.maturity));
      // Tools catalog → render rows
      const toolsByName = {}; allTools.forEach(t => toolsByName[t.name] = t);
      const allNames = Array.from(new Set([...allTools.map(t=>t.name), ...Object.keys(state.per_action)]));
      const byCat = {};
      allNames.forEach(n => {
        const cat = (toolsByName[n] || {}).category || 'custom';
        (byCat[cat] ||= []).push(n);
      });
      const cats = ['base','community','analytics','marketing','support','engineering','finance','holdco','custom'];
      const seen = new Set();
      const el = $('tools'); el.innerHTML = '';
      cats.forEach(cat => {
        const names = byCat[cat]; if (!names || !names.length) return;
        const sec = document.createElement('div');
        sec.innerHTML = `<div style="color:var(--cl-accent-ink);font-size:11px;text-transform:uppercase;letter-spacing:.05em;margin:10px 0 4px">${cat}</div>`;
        el.appendChild(sec);
        names.forEach(n => {
          if (seen.has(n)) return; seen.add(n);
          // The tool, not the translator: a local called `t` would hide
          // the translation function of the page.
          const tool = toolsByName[n] || {name:n, description:'custom'};
          const tier = state.per_action[n] || 0;  // 0 means OFF
          const row = document.createElement('div');
          row.className = 'tool' + (tier ? ' on' : '');
          row.innerHTML = `
            <div>
              <div class="name">${esc(tool.name)}</div>
              <div style="color:var(--cl-ink-muted);font-size:11px">${esc(tool.description || '')}</div>
            </div>
            <div class="tier-select">
              <span class="t-btn ${tier===0?'on':''}" data-tool="${esc(tool.name)}" data-tier="0">${t('boardroom-autonomy.off', 'OFF')}</span>
              <span class="t-btn ${tier===1?'on':''}" data-tool="${esc(tool.name)}" data-tier="1">T1</span>
              <span class="t-btn ${tier===2?'on':''}" data-tool="${esc(tool.name)}" data-tier="2">T2</span>
              <span class="t-btn ${tier===3?'on':''}" data-tool="${esc(tool.name)}" data-tier="3">T3</span>
              <span class="t-btn ${tier===4?'on':''}" data-tool="${esc(tool.name)}" data-tier="4">T4</span>
            </div>`;
          el.appendChild(row);
          row.querySelectorAll('[data-tool]').forEach(b => {
            b.onclick = () => {
              const tn = b.dataset.tool;
              const tt = parseInt(b.dataset.tier,10);
              if (tt === 0) delete state.per_action[tn];
              else state.per_action[tn] = tt;
              render();
            };
          });
        });
      });
    }
    function esc(s){return (s||'').replace(/[&<>\"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
    document.querySelectorAll('[data-tier]').forEach(o => o.onclick = () => { state.tier = parseInt(o.dataset.tier,10); render(); });
    document.querySelectorAll('[data-mat]').forEach(o => o.onclick = () => { state.maturity = o.dataset.mat; render(); });
    document.getElementById('require').onchange = (e) => { state.require_chairman = e.target.checked ? 1 : 0; };
    document.getElementById('cancel').onclick = () => load();
    document.getElementById('reset').onclick = () => { state.tier = 2; state.maturity = 'traction'; state.per_action = {}; state.require_chairman = 0; document.getElementById('require').checked = false; render(); };
    function showToast(msg, isErr) {
      const t = $('toast');
      t.textContent = msg;
      t.className = 'toast' + (isErr ? ' err' : '') + ' show';
      setTimeout(() => { t.className = 'toast'; }, 2500);
    }
    document.getElementById('save').onclick = async () => {
      document.getElementById('save').disabled = true;
      try {
        const r = await fetch(`/api/boardroom/autonomy/${ceoId}`, {
          method: 'PUT', credentials: 'include',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            default_tier: state.tier,
            maturity_stage: state.maturity,
            per_action: state.per_action,
            require_chairman: state.require_chairman,
          }),
        });
        const d = await r.json();
        if (d.ok) {
          showToast(t('boardroom-autonomy.saved', 'Saved · audit log updated'));
        } else {
          showToast(t('boardroom-autonomy.save_failed', 'Save failed: {msg}', {msg: d.error || 'unknown'}), true);
        }
      } catch (e) {
        showToast(t('boardroom-autonomy.save_error', 'Save error: {msg}', {msg: e.message}), true);
      } finally {
        document.getElementById('save').disabled = false;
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
  
