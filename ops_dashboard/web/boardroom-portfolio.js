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
    // The goals of the week of a business, one line each (plan step 5):
    // "🎯 Revenue, last 7 days: 320 of 500 · 64% · behind". Money is in cents.
    function goalNumber(metric, n){return metric === 'revenue_7d' ? String(Math.round(n/100)) : String(n);}
    // A goal that is behind and has no open work gets a button that turns it
    // into one queued task per role (plan step 5, 10.2); nothing is run.
    function goals(list, key){
      if (!list || !list.length) return '';
      return list.map(g => {
        const label = t('boardroom-portfolio.metric_' + g.metric, g.label || g.metric);
        const line = g.current == null
          ? esc(label)
          : esc(t('boardroom-portfolio.goal_line', '{label}: {current} of {target}',
                  {label: label, current: goalNumber(g.metric, g.current), target: goalNumber(g.metric, g.target)}))
            + (g.share == null ? '' : ' · ' + g.share + '%');
        const word = t('boardroom-portfolio.goal_' + g.status, g.status);
        const known = ['met', 'behind', 'no_data'].includes(g.status) ? g.status : 'no_data';
        const open = (g.tasks || []).length;
        const work = open
          ? ` · <span class="goal-tasks">${esc(open === 1
              ? t('boardroom-portfolio.goal_tasks_one', '1 open task')
              : t('boardroom-portfolio.goal_tasks', '{n} open tasks', {n: open}))}</span>`
          : (g.status === 'behind'
            ? ` <button type="button" class="goal-plan" data-plan="${esc(key)}">${esc(t('boardroom-portfolio.goal_plan', 'Plan the work'))}</button>`
            : '');
        return `<div class="goal" data-goal-status="${esc(g.status)}">${line} · <span class="goal-${known}">${esc(word)}</span>${result(g)}${work}</div>`;
      }).join('');
    }
    // What the number did since the work of the goal started (10.3):
    // "since the work: +120", coloured by whether it went up, down or nowhere.
    function result(g){
      const r = g.result;
      if (!r) return '';
      const moved = ['up', 'down', 'flat'].includes(r.moved) ? r.moved : 'unknown';
      const text = r.delta == null
        ? t('boardroom-portfolio.goal_result_unknown', 'since the work: unknown')
        : t('boardroom-portfolio.goal_result', 'since the work: {delta}',
            {delta: (r.delta > 0 ? '+' : '') + goalNumber(g.metric, r.delta)});
      return ` · <span class="goal-moved-${moved}">${esc(text)}</span>`;
    }
    async function load() {
      try {
        const r = await fetch('/api/boardroom/portfolio', { credentials:'include' });
        const data = await r.json();
        render(data);
      } catch (e) {
        document.getElementById('tbody').innerHTML = `<tr><td colspan="4" class="empty">${t('boardroom-portfolio.could_not_load','Could not load.')}</td></tr>`;
      }
    }
    function render(data) {
      const k = data.kpis || {};
      document.getElementById('kpi-total').textContent = k.projects_total ?? '—';
      document.getElementById('kpi-ceo').textContent = k.projects_with_ceo ?? '—';
      document.getElementById('kpi-behind').textContent = k.projects_behind_goal ?? '—';
      const items = data.projects || [];
      if (!items.length) {
        // No business yet: say what to do, and open the form to do it.
        document.getElementById('tbody').innerHTML = `<tr><td colspan="4" class="empty">${esc(t('boardroom-portfolio.no_business','No business yet. Add the first one, then give it a CEO to run it.'))}</td></tr>`;
        openAdd(false);
        return;
      }
      // How each business is doing comes first (design critique, 2-jan): the
      // businesses with goals lead, in the order the server gave; an empty
      // cell is left blank instead of a dash; a business with no CEO gets
      // one quiet link to make one.
      const ranked = items.map((p, i) => [p, i])
        .sort((a, b) => ((b[0].goals || []).length ? 1 : 0) - ((a[0].goals || []).length ? 1 : 0) || a[1] - b[1])
        .map(x => x[0]);
      document.getElementById('tbody').innerHTML = ranked.map(p => {
        const ceo = p.ceo || {};
        const lastD = p.last_decision || {};
        return `
        <tr>
          <td><strong>${esc(p.name)}</strong><br/><span class="key">${esc(p.site || p.key)}</span></td>
          <td class="goals">${goals(p.goals, p.key)}</td>
          <td>${lastD.id ? `<span class="last">${esc(lastD.title||'')}<br/>${esc(t('boardroom.ago_suffix','{ts} ago',{ts:ago(lastD.created_at)}))}</span>` : ''}</td>
          <td>${ceo.id
            ? `<a href="/boardroom/ceo/${ceo.id}">${esc(ceo.name)}</a>${ceo.status ? ` <span class="status">· ${esc(ceo.status)}</span>` : ''}`
            : `<a class="assign" href="/boardroom/create?project=${encodeURIComponent(p.key)}">${esc(t('boardroom-portfolio.assign','Assign a CEO'))}</a>`}</td>
        </tr>`;
      }).join('');
    }

    async function plan(ev) {
      const btn = ev.target.closest('.goal-plan');
      if (!btn) return;
      btn.disabled = true;
      try {
        const r = await fetch('/api/boardroom/goals/plan', {
          method: 'POST', credentials: 'include',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({project: btn.dataset.plan}),
        });
        if (!r.ok) throw new Error(String(r.status));
        await load();
      } catch (e) {
        btn.disabled = false;
        btn.textContent = t('boardroom-portfolio.goal_plan_failed', 'Could not plan the work');
      }
    }

    // Adding a business (first run, 24.3): a name, and a site if it has one.
    // The key is made from the name by the server; nobody types a key.
    function openAdd(focus) {
      document.getElementById('add-form').hidden = false;
      document.getElementById('add-open').hidden = true;
      if (focus) document.getElementById('add-name').focus();
    }
    function closeAdd() {
      document.getElementById('add-form').hidden = true;
      document.getElementById('add-open').hidden = false;
      document.getElementById('add-error').textContent = '';
    }
    async function add(ev) {
      ev.preventDefault();
      const name = document.getElementById('add-name').value.trim();
      const site = document.getElementById('add-site').value.trim();
      const error = document.getElementById('add-error');
      if (!name) {
        error.textContent = t('boardroom-portfolio.add_name_required', 'Type the name of the business.');
        return;
      }
      const submit = document.getElementById('add-submit');
      submit.disabled = true;
      error.textContent = '';
      try {
        const r = await fetch('/api/boardroom/businesses', {
          method: 'POST', credentials: 'include',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({name: name, site: site}),
        });
        const d = await r.json().catch(() => ({}));
        if (!r.ok || !d.ok) throw new Error(d.error || String(r.status));
        document.getElementById('add-name').value = '';
        document.getElementById('add-site').value = '';
        closeAdd();
        await load();
      } catch (e) {
        error.textContent = t('boardroom-portfolio.add_failed', 'Could not add the business: {msg}', {msg: e.message});
      } finally {
        submit.disabled = false;
      }
    }

    // The words arrive over the network: paint when they are here, and paint
    // again if the person changes the language.
    function start() {
      document.getElementById('tbody').addEventListener('click', plan);
      document.getElementById('add-open').addEventListener('click', () => openAdd(true));
      document.getElementById('add-cancel').addEventListener('click', closeAdd);
      document.getElementById('add-form').addEventListener('submit', add);
      if (window.BoardroomI18n) {
        BoardroomI18n.ready(load);
        BoardroomI18n.onChange(load);
      } else {
        load();
      }
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
    else start();
  
