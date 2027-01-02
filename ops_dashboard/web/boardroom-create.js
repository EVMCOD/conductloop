// boardroom-create.js — the script of boardroom-create.html, in a file of its own.
//
// It used to be an inline <script> block. An inline block only runs
// if the policy of the page allows 'unsafe-inline' in script-src, and
// the strict policy does not: a file of its own is served by the same
// origin as the page, so 'self' is enough.
    // The words of the app: the dictionary when it has arrived, the English
    // text written here when it has not.
    const t = (key, fallback, vars) => (window.BoardroomI18n ? window.BoardroomI18n.t(key, fallback, vars)
      : String(fallback == null ? key : fallback).replace(/\{(\w+)\}/g, (m, k) => (vars && vars[k] !== undefined ? vars[k] : m)));
    const $ = (id) => document.getElementById(id);
    const state = { tier: 2, maturity: 'traction', tools: new Set(), toolsCatalog: [] };

    document.querySelectorAll('[data-step]').forEach(el => {});
    function gotoStep(n) {
      ['1','2','3'].forEach(k => {
        const s = document.querySelector(`[data-step="${k}"]`);
        s.classList.remove('active','done');
        if (parseInt(k) === n) s.classList.add('active');
        if (parseInt(k) < n) s.classList.add('done');
      });
      $('step1').style.display = n === 1 ? '' : 'none';
      $('step2').style.display = n === 2 ? '' : 'none';
      $('step3').style.display = n === 3 ? '' : 'none';
    }

    // The business of the CEO (first run, 24.3): the person picks one of the
    // portfolio or types a new name; the key is never typed. A new name is
    // added to the portfolio when the CEO is created.
    const businesses = { byName: new Map(), keys: new Set() };
    function keyFor(name) {
      return name.normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase()
        .replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 48).replace(/-+$/g, '');
    }
    // The key of the business written in the field, or '' when it is a new one.
    function knownKey(text) {
      const v = text.trim();
      if (businesses.keys.has(v)) return v;
      return businesses.byName.get(v.toLowerCase()) || '';
    }
    async function loadBusinesses() {
      try {
        const d = await (await fetch('/api/boardroom/portfolio', { credentials: 'include' })).json();
        const list = $('businesses');
        list.innerHTML = '';
        (d.projects || []).forEach(p => {
          businesses.byName.set(String(p.name || p.key).toLowerCase(), p.key);
          businesses.keys.add(p.key);
          const opt = document.createElement('option');
          opt.value = p.name || p.key;
          list.appendChild(opt);
        });
        // Coming from "Assign a CEO" in the portfolio: the business is chosen.
        const wanted = new URLSearchParams(location.search).get('project');
        if (wanted && !$('slug').value) {
          const found = (d.projects || []).find(p => p.key === wanted);
          $('slug').value = found ? (found.name || found.key) : wanted;
        }
      } catch (e) { /* the field still takes a new name */ }
    }
    loadBusinesses();

    $('next1').onclick = async () => {
      const name = $('name').value.trim();
      const business = $('slug').value.trim();
      const slug = knownKey(business) || keyFor(business);
      const persona = $('persona').value.trim();
      if (!name || !slug || !persona) {
        notifyError(t('boardroom-create.required_error', 'All three fields are required.'));
        return;
      }
      // Step 2 tools load (fetch suggest)
      const sug = await (await fetch(`/api/boardroom/tools/suggest?slug=${encodeURIComponent(slug)}`, { credentials: 'include' })).json();
      const cat = await (await fetch('/api/boardroom/tools', { credentials: 'include' })).json();
      state.toolsCatalog = cat.tools || [];
      // auto-check suggested
      state.tools = new Set(sug.tools || []);
      renderTools();
      gotoStep(2);
    };
    $('back2').onclick = () => gotoStep(1);
    $('next2').onclick = () => gotoStep(3);
    $('back3').onclick = () => gotoStep(2);
    // The cancel button goes back to the boardroom. It used to be an inline
    // handler (onclick="window.location='/boardroom'"), which does not run
    // under a strict CSP.
    $('cancel').onclick = () => { window.location.href = '/boardroom'; };

    function renderTools() {
      const el = $('toolsList');
      el.innerHTML = '';
      // Group by category
      const byCat = {};
      state.toolsCatalog.forEach(t => { (byCat[t.category] ||= []).push(t); });
      // ensure order
      const cats = ['base','community','analytics','marketing','support','engineering','finance','holdco'];
      const seen = new Set();
      cats.forEach(c => {
        const list = byCat[c]; if (!list || !list.length) return;
        const wrap = document.createElement('div');
        wrap.style.gridColumn = '1 / -1';
        wrap.innerHTML = `<div style="color:var(--cl-accent-ink);font-size:11px;text-transform:uppercase;letter-spacing:.05em;margin:8px 0 4px">${c}</div>`;
        el.appendChild(wrap);
        list.forEach(t => {
          if (seen.has(t.name)) return; seen.add(t.name);
          const div = document.createElement('label');
          div.className = 'tool' + (state.tools.has(t.name) ? ' on' : '');
          div.innerHTML = `<input type="checkbox" ${state.tools.has(t.name)?'checked':''}/>
            <div><strong>${t.name}</strong><span class="desc">${t.description}</span></div>`;
          div.querySelector('input').onchange = (e) => {
            if (e.target.checked) state.tools.add(t.name); else state.tools.delete(t.name);
            div.classList.toggle('on', e.target.checked);
          };
          el.appendChild(div);
        });
      });
    }

    document.querySelectorAll('[data-tier]').forEach(opt => {
      opt.onclick = () => {
        document.querySelectorAll('[data-tier]').forEach(o => o.classList.remove('active'));
        opt.classList.add('active');
        state.tier = parseInt(opt.dataset.tier, 10);
      };
    });
    document.querySelectorAll('[data-mat]').forEach(opt => {
      opt.onclick = () => {
        document.querySelectorAll('[data-mat]').forEach(o => o.classList.remove('active'));
        opt.classList.add('active');
        state.maturity = opt.dataset.mat;
      };
    });

    $('create').onclick = async () => {
      $('create').disabled = true;
      try {
        // A business that is not in the portfolio yet is added first, so the
        // CEO and its business show up together.
        const business = $('slug').value.trim();
        let key = knownKey(business);
        if (!key) {
          const a = await fetch('/api/boardroom/businesses', {
            method: 'POST', credentials: 'include',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name: business }),
          });
          const added = await a.json().catch(() => ({}));
          if (!a.ok || !added.ok) throw new Error(added.error || String(a.status));
          key = added.business.key;
          businesses.keys.add(key);
          businesses.byName.set(business.toLowerCase(), key);
        }
        const body = {
          name: $('name').value.trim(),
          project_slug: key,
          persona_summary: $('persona').value.trim(),
          tier: state.tier,
          maturity: state.maturity,
          tools: Array.from(state.tools),
        };
        const r = await fetch('/api/boardroom/create', {
          method: 'POST',
          credentials: 'include',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        });
        const d = await r.json();
        if (!d.ok) throw new Error(d.error || 'create failed');
        $('success').style.display = '';
        $('successDetail').textContent = t('boardroom-create.success_detail', 'CEO #{id} "{name}" is live.', {id: d.ceo.id, name: d.ceo.name});
        $('successLink').href = `/boardroom/ceo/${d.ceo.id}`;
        document.querySelectorAll('.card').forEach(c => c.style.display = 'none');
        document.querySelector('.steps').style.display = 'none';
      } catch (e) {
        notifyError(t('boardroom-create.create_error', 'Could not create CEO: {msg}', {msg: e.message}));
        $('create').disabled = false;
      }
    };
  
