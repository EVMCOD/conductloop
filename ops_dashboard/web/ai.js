// ai.js — the script of ai.html, in a file of its own.
//
// It used to be an inline <script> block. An inline block only runs
// if the policy of the page allows 'unsafe-inline' in script-src, and
// the strict policy does not: a file of its own is served by the same
// origin as the page, so 'self' is enough.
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
    let providers = null;
    let usage = null;
    function renderStatus(list){
      const el = document.getElementById('status');
      el.textContent = '';
      list.forEach(function(p){
        // Built with the DOM, not with innerHTML: the model name can come
        // from a server this machine talks to, and that is not text to trust.
        const row = document.createElement('div');
        row.className = 'row';
        const left = document.createElement('div');
        const name = document.createElement('strong');
        name.textContent = p.name;
        left.appendChild(name);
        if(p.model){
          const m = document.createElement('span');
          m.className = 'hint';
          m.textContent = ' ' + p.model;
          left.appendChild(m);
        }
        if(p.base_url){
          const b = document.createElement('span');
          b.className = 'hint';
          b.textContent = ' · ' + p.base_url + (p.local ? t('ai.local') : '');
          left.appendChild(b);
        }
        if(p.plan){
          const pl = document.createElement('span');
          pl.className = 'hint';
          pl.textContent = ' · ' + (p.plan==='coding' ? t('ai.badge_coding') : t('ai.badge_payg'));
          left.appendChild(pl);
        }
        row.appendChild(left);
        const badge = document.createElement('span');
        badge.className = 'badge ' + (p.available ? 'on' : 'off');
        badge.textContent = p.available ? t('ai.connected') : t('ai.not_set');
        row.appendChild(badge);
        el.appendChild(row);
      });
    }
    function renderUsage(u){
      const el=document.getElementById('usage');
      if(!u.calls){ el.innerHTML='<span class="hint">'+t('ai.no_calls')+'</span>'; return; }
      const by=(u.by_provider||[]).map(b=>b.provider+': '+b.tt.toLocaleString()+' tok').join(' · ');
      el.innerHTML='<div style="font-size:14px"><strong>'+u.total_tokens.toLocaleString()+'</strong> '+t('ai.tokens')+' · '+u.calls+' '+t('ai.calls')+'</div>'+
        (by?'<div class="hint" style="margin-top:4px">'+by+'</div>':'');
    }
    async function loadStatus(){
      const el = document.getElementById('status');
      try{
        const r = await fetch('/api/brain/providers');
        const list = await r.json();
        providers = list;
        renderStatus(list);
      }catch(e){ el.textContent = t('ai.could_not_load'); }
    }
    function syncFields(){
      const p = document.getElementById('provider').value;
      document.getElementById('keywrap').style.display = (p==='ollama')?'none':'block';
      document.getElementById('baseurlwrap').style.display = (p==='gateway'||p==='openai')?'block':'none';
      document.getElementById('planwrap').style.display = (p==='minimax')?'block':'none';
      const bu = document.getElementById('base_url');
      if(p==='gateway' && !bu.value) bu.placeholder='https://ai-gateway.vercel.sh/v1';
      if(p==='openai' && !bu.value) bu.placeholder=t('ai.base_url_ph_openai');
      document.getElementById('keyhint').style.display = (p==='openai')?'block':'none';
    }
    document.getElementById('provider').onchange = syncFields;
    document.getElementById('save').onclick = async () => {
      const btn = document.getElementById('save'); btn.disabled = true; btn.textContent=t('ai.saving');
      try{
        const body = {
          provider: document.getElementById('provider').value,
          api_key: document.getElementById('api_key').value || null,
          model: document.getElementById('model').value || null,
          base_url: document.getElementById('provider').value==='minimax'
            ? document.getElementById('mm_plan').value
            : (document.getElementById('base_url').value || null),
          make_default: document.getElementById('make_default').checked,
        };
        const r = await fetch('/api/brain/providers/key', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
        const d = await r.json();
        if(!d.ok) throw new Error(d.error||'failed');
        document.getElementById('api_key').value='';
        await loadStatus();
        document.getElementById('savemsg').textContent = t('ai.saved');
      }catch(e){ document.getElementById('savemsg').textContent = t('ai.failed', {msg:e.message}); }
      finally{ btn.disabled=false; btn.textContent=t('ai.save_key'); }
    };
    async function loadUsage(){
      const el=document.getElementById('usage');
      try{
        const u=await (await fetch('/api/usage?days=30')).json();
        usage = u;
        renderUsage(u);
      }catch(e){ el.innerHTML='<span class="hint">—</span>'; }
    }
    whenWords(() => {
      // When the person switches the language, the words around the page
      // change too.
      if (window._i18n && window._i18n.onLocaleChange) window._i18n.onLocaleChange(() => {
        syncFields();
        if (providers) renderStatus(providers);
        if (usage) renderUsage(usage);
      });
      syncFields(); loadStatus(); loadUsage();
    });
  
