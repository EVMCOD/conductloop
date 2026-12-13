// runs.js — the script of runs.html, in a file of its own.
//
// It used to be an inline <script> block. An inline block only runs
// if the policy of the page allows 'unsafe-inline' in script-src, and
// the strict policy does not: a file of its own is served by the same
// origin as the page, so 'self' is enough.
    // The language is the person's choice: the words of this page live in
    // its own dictionary and the page paints them when they arrive.
    const tr = (key, vars) => (window._i18n && window._i18n.t ? window._i18n.t(key, vars) : key);

    const fmt = ts => ts ? new Date(ts*1000).toLocaleString() : '';
    const esc = s => (s==null?'':String(s)).replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));

    async function loadAgents(){
      const el=document.getElementById('agents');
      try{
        const members=await (await fetch('/api/members')).json();
        const agents=members.filter(m=>m.type==='ai_agent');
        el.innerHTML = agents.length ? agents.map(a=>
          '<div class="agent"><div><strong>'+esc(a.name)+'</strong> <span class="pill">'+esc(a.model||'—')+'</span></div>'+
          '<button data-run="'+a.id+'">'+tr('runs.run_now')+'</button></div>').join('')
          : '<span class="hint">'+tr('runs.no_agents')+' <a href="/agents">'+tr('runs.create_one')+'</a></span>';
        el.querySelectorAll('[data-run]').forEach(b=>b.onclick=()=>run(b.dataset.run,b));
      }catch(e){ el.innerHTML='<span class="hint">'+tr('runs.could_not_load')+'</span>'; }
    }

    async function run(id,btn){
      btn.disabled=true; const label=btn.textContent; btn.textContent=tr('runs.running');
      try{
        const r=await fetch('/api/agents/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:Number(id)})});
        const d=await r.json();
        if(ProviderErrors.providerOf(d)){ notifyError(ProviderErrors.friendly(d)); await loadFeed(); return; }
        if(!d.ok) throw new Error(d.error||'failed');
        await loadFeed();
      }catch(e){ notifyError(tr('runs.run_failed', {msg: e.message})); }
      finally{ btn.disabled=false; btn.textContent=label; }
    }

    async function loadFeed(){
      const el=document.getElementById('feed');
      try{
        const d=await (await fetch('/api/agents/activity?hours=168')).json();
        const rows=d.rows||[];
        el.innerHTML = rows.length ? rows.map(r=>{
          const act=esc(r.action||'');
          const who=esc(r.agent_name||r.name||tr('runs.agent', {id: r.agent_id||''}));
          const body=esc(ProviderErrors.friendly(r.content||r.response||r.error||(ProviderErrors.providerOf(r.summary)?r.summary:'')).slice(0,400));
          const dur=r.duration_ms?(' · '+r.duration_ms+'ms'):'';
          return '<div class="run"><div class="meta"><span class="act a-'+act+'">'+act+'</span>'+
                 '<span>'+who+'</span><span>'+fmt(r.created_at)+dur+'</span></div>'+
                 (body?'<div class="body">'+body+'</div>':'')+'</div>';
        }).join('') : '<span class="hint">'+tr('runs.no_runs')+'</span>';
      }catch(e){ el.innerHTML='<span class="hint">'+tr('runs.could_not_load')+'</span>'; }
    }

    // The refresh button reloads the activity. It used to be an inline
    // handler (onclick="loadFeed()"), which does not run under a strict CSP.
    const refreshBtn = document.getElementById('refresh-btn');
    if (refreshBtn) refreshBtn.addEventListener('click', () => { loadFeed(); });

    async function loadApprovals(){
      const card=document.getElementById('approvals-card'), el=document.getElementById('approvals');
      try{
        const d=await (await fetch('/api/approvals')).json();
        const rows=Array.isArray(d)?d:(d.rows||[]);
        if(!rows.length){ card.style.display='none'; return; }
        card.style.display='block';
        el.innerHTML=rows.map(r=>{
          const who=esc(r.agent_name||tr('runs.agent', {id: r.agent_id||''}));
          const act=esc(r.approval_action||(r.details&&r.details.approval_action)||'write');
          const pay=r.approval_payload||(r.details&&r.details.approval_payload)||{};
          const title=esc((pay.title||pay.path||r.summary||'').toString().slice(0,80));
          return '<div class="run"><div class="meta"><span class="act a-wake">'+act+'</span><span>'+who+'</span><span>'+fmt(r.created_at)+'</span></div>'+
            (title?'<div class="body">'+title+'</div>':'')+
            '<div style="margin-top:6px;display:flex;gap:8px">'+
            '<button data-ok="'+r.id+'">'+tr('runs.approve')+'</button>'+
            '<button data-no="'+r.id+'" style="background:transparent;border:1px solid var(--cl-border);color:var(--cl-ink)">'+tr('runs.reject')+'</button></div></div>';
        }).join('');
        el.querySelectorAll('[data-ok]').forEach(b=>b.onclick=()=>decide(b.dataset.ok,'approve',b));
        el.querySelectorAll('[data-no]').forEach(b=>b.onclick=()=>decide(b.dataset.no,'reject',b));
      }catch(e){ card.style.display='none'; }
    }
    async function decide(id,action,btn){
      btn.disabled=true;
      try{
        const r=await fetch('/api/approvals/'+Number(id)+'/'+action,{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});
        if(!r.ok) throw new Error('HTTP '+r.status);
        await loadApprovals(); await loadFeed();
      }catch(e){ notifyError(tr('runs.failed', {msg: e.message})); btn.disabled=false; }
    }

    // The words arrive over the network: the page paints when they are here,
    // and paints again when the person changes the language.
    function start(){
      loadAgents(); loadFeed(); loadApprovals();
      if(window._i18n && window._i18n.onLocaleChange){
        window._i18n.onLocaleChange(function(){ loadAgents(); loadFeed(); loadApprovals(); });
      }
    }
    // The words arrive over the network: the page paints when they are here.
    // i18n.js is deferred, so it has run by the time the document is ready.
    function whenWords(){
      var w = window._i18n;
      if(w && w.ready) return w.ready().then(start, start);
      return start();
    }
    if(document.readyState === 'loading') document.addEventListener('DOMContentLoaded', whenWords);
    else whenWords();
  
