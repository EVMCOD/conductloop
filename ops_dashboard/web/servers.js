// servers.js — the script of servers.html, in a file of its own.
//
// It used to be an inline <script> block. An inline block only runs
// if the policy of the page allows 'unsafe-inline' in script-src, and
// the strict policy does not: a file of its own is served by the same
// origin as the page, so 'self' is enough.
    // The language is the person's choice: the words of this page live in
    // its own dictionary and the page paints them when they arrive.
    const tr = (key, vars) => (window._i18n && window._i18n.t ? window._i18n.t(key, vars) : key);

    let answers = {};

    function el(tag, cls, text){
      const n = document.createElement(tag);
      if(cls) n.className = cls;
      if(text !== undefined && text !== null) n.textContent = text;
      return n;
    }

    function badgeFor(cap, server){
      const answer = answers[cap] && answers[cap][server.name];
      if(answer){
        const b = el('span', 'badge ' + (answer.ok ? 'on' : 'warn'), answer.ok ? tr('servers.answering') : tr('servers.not_answering'));
        b.title = answer.message || '';
        return b;
      }
      // Nothing has asked this server yet: say what is known, and no more.
      if(server.needs_key && !server.key) return el('span', 'badge off', tr('servers.no_key'));
      if(!server.needs_key) return el('span', 'badge off', tr('servers.no_key_needed'));
      return el('span', 'badge on', tr('servers.set_up'));
    }

    function renderCaps(caps){
      const box = document.getElementById('caps');
      box.textContent = '';
      caps.forEach(function(cap){
        const card = el('div', 'card');

        const head = el('div', 'cap');
        head.appendChild(el('strong', null, cap.label));
        const state = cap.state === 'ready' ? tr('servers.cap_ready')
          : (cap.state === 'cooling' ? tr('servers.cooling_down') : tr('servers.not_set_up'));
        head.appendChild(el('span', 'badge ' + (cap.state === 'ready' ? 'on' : 'off'), state));
        card.appendChild(head);
        card.appendChild(el('div', 'what', cap.what));

        const active = cap.active;
        if(active){
          const box2 = el('div', 'active');
          const left = el('div');
          const who = el('div', 'who');
          who.appendChild(document.createTextNode(active.label || active.name));
          if(active.local) who.appendChild(el('span', 'tag local', tr('servers.on_this_computer')));
          if(active.key && active.needs_key) who.appendChild(el('span', 'tag', tr('servers.key_tag', {key: active.key})));
          left.appendChild(who);
          const where = active.where || active.model || '';
          if(where) left.appendChild(el('div', 'where', where));
          if(active.model && active.where) left.appendChild(el('div', 'where', active.model));
          box2.appendChild(left);
          const b = badgeFor(cap.key, active);
          if(b) box2.appendChild(b);
          card.appendChild(box2);
        } else {
          card.appendChild(el('div', 'hint', tr('servers.nothing_set_up')));
        }

        if(cap.fallback){
          card.appendChild(el('div', 'hint',
            tr('servers.default_no_key', {name: cap.fallback.label || cap.fallback.name})));
        }

        const others = (cap.servers || []).filter(function(s){ return !active || s.name !== active.name; });
        if(others.length){
          card.appendChild(el('div', 'what', tr('servers.others_can_serve')));
          others.forEach(function(s){
            const row = el('div', 'row');
            const left = el('div');
            const name = el('div', 'name');
            name.appendChild(document.createTextNode(s.label || s.name));
            if(s.local) name.appendChild(el('span', 'tag local', tr('servers.local')));
            if(s.key && s.needs_key) name.appendChild(el('span', 'tag', tr('servers.key_tag', {key: s.key})));
            left.appendChild(name);
            if(s.where) left.appendChild(el('div', 'where', s.where));
            row.appendChild(left);
            const b = badgeFor(cap.key, s);
            if(b) row.appendChild(b);
            card.appendChild(row);
          });
        }

        if(cap.key === 'embeddings' && typeof cap.total === 'number'){
          card.appendChild(el('div', 'hint', tr('servers.notes_with_vectors', {n: cap.indexed, m: cap.total})));
        }
        if(cap.note) card.appendChild(el('div', 'hint', cap.note));
        box.appendChild(card);
      });
    }

    async function load(){
      const box = document.getElementById('caps');
      try{
        const d = await (await fetch('/api/servers')).json();
        if(!d.ok) throw new Error(d.error || 'failed');
        renderCaps(d.capabilities || []);
      }catch(e){
        box.textContent = '';
        box.appendChild(el('div', 'card', tr('servers.could_not_load', {msg: e.message})));
      }
    }

    document.getElementById('check').onclick = async () => {
      const btn = document.getElementById('check');
      const state = document.getElementById('state');
      btn.disabled = true; state.textContent = tr('servers.asking');
      try{
        const d = await (await fetch('/api/servers/check', {method:'POST'})).json();
        if(!d.ok) throw new Error(d.error || 'failed');
        answers = d.answers || {};
        state.textContent = tr('servers.asked_every');
        await load();
      }catch(e){ state.textContent = '✗ ' + e.message; }
      finally{ btn.disabled = false; }
    };

    document.getElementById('reload').onclick = load;

    // The words arrive over the network: the page paints when they are here,
    // and paints again when the person changes the language.
    function start(){
      load();
      if(window._i18n && window._i18n.onLocaleChange){
        window._i18n.onLocaleChange(function(){ load(); });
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
  
