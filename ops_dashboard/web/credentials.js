// credentials.js — the script of credentials.html, in a file of its own.
//
// It used to be an inline <script> block. An inline block only runs
// if the policy of the page allows 'unsafe-inline' in script-src, and
// the strict policy does not: a file of its own is served by the same
// origin as the page, so 'self' is enough.
    let state = null;

    // The language is the person's choice: the words of this page live in
    // its own dictionary and the page paints them when they arrive.
    function tr(key, vars){
      if(window._i18n && window._i18n.t) return window._i18n.t(key, vars);
      return key;
    }

    function el(tag, cls, text){
      const n = document.createElement(tag);
      if(cls) n.className = cls;
      if(text !== undefined && text !== null) n.textContent = text;
      return n;
    }

    function whereBadge(where){
      if(where === 'keychain') return el('span', 'badge on', tr('credentials.badge_keychain'));
      if(where === 'encrypted') return el('span', 'badge on', tr('credentials.badge_encrypted'));
      if(where === 'plaintext') return el('span', 'badge warn', tr('credentials.badge_plaintext'));
      return el('span', 'badge off', tr('credentials.badge_not_set'));
    }

    function renderVault(){
      const card = document.getElementById('vault-card');
      const body = document.getElementById('vault-body');
      body.textContent = '';
      const v = state || {};

      if(v.keychain){
        document.getElementById('vault-title').textContent = tr('credentials.vault_title_keychain');
        document.getElementById('vault-sub').textContent = tr('credentials.vault_sub_keychain');
      } else {
        document.getElementById('vault-title').textContent = tr('credentials.vault_title_no_keychain');
        document.getElementById('vault-sub').textContent = tr('credentials.vault_sub_no_keychain');
        const wrap = el('div', 'form');
        const input = document.createElement('input');
        input.type = 'password';
        input.placeholder = tr('credentials.passphrase_ph');
        input.autocomplete = 'new-password';
        const btn = el('button', null, v.passphrase ? tr('credentials.unlock') : tr('credentials.create_vault'));
        btn.onclick = async () => {
          btn.disabled = true;
          try{
            const r = await fetch('/api/credentials/unlock', {
              method:'POST', headers:{'Content-Type':'application/json'},
              body: JSON.stringify({passphrase: input.value})
            });
            const d = await r.json();
            if(!d.ok) throw new Error(d.message || d.error || tr('credentials.failed'));
            state = d; render();
            document.getElementById('msg').textContent = tr('credentials.vault_open');
          }catch(e){ document.getElementById('msg').textContent = '✗ ' + e.message; }
          finally{ btn.disabled = false; }
        };
        wrap.appendChild(input); wrap.appendChild(btn);
        body.appendChild(wrap);
      }
      card.appendChild(el('div', 'hint', tr('credentials.stored_count', {n: v.stored, m: v.total})));
    }

    function renderWarning(){
      const box = document.getElementById('warn');
      box.textContent = '';
      const plain = (state && state.plaintext) || [];
      if(!plain.length) return;
      const card = el('div', 'card');
      card.appendChild(el('h2', null, tr('credentials.plain_title')));
      card.appendChild(el('p', 'sub2', tr('credentials.plain_body') + plain.join(', ')));
      const btn = el('button', null, tr('credentials.move_to_vault'));
      btn.onclick = async () => {
        btn.disabled = true;
        try{
          const r = await fetch('/api/credentials/migrate', {method:'POST'});
          const d = await r.json();
          if(!d.ok) throw new Error(d.message || d.error || tr('credentials.failed'));
          state = d; render();
          document.getElementById('msg').textContent = tr('credentials.moved') +
            ((d.moved || []).join(', ') || tr('credentials.nothing_to_move'));
        }catch(e){ document.getElementById('msg').textContent = '✗ ' + e.message; }
        finally{ btn.disabled = false; }
      };
      card.appendChild(btn);
      box.appendChild(card);
    }

    function renderGroup(name, title, rows){
      if(!rows.length) return;
      const card = el('div', 'card');
      card.appendChild(el('h2', null, title));
      rows.forEach(function(row){
        const line = el('div', 'row');
        const left = el('div');
        left.appendChild(el('div', 'name', row.label));
        left.appendChild(el('div', 'hint', row.name));
        line.appendChild(left);
        line.appendChild(whereBadge(row.where));
        card.appendChild(line);

        if(row.editable){
          const form = el('div', 'form');
          const input = document.createElement('input');
          input.type = 'password';
          input.placeholder = row.where === 'nowhere'
            ? tr('credentials.paste_key_ph') : tr('credentials.paste_new_key_ph');
          input.autocomplete = 'off';
          const save = el('button', 'tiny', tr('credentials.save'));
          save.onclick = async () => {
            if(!input.value){ document.getElementById('msg').textContent = tr('credentials.paste_key_first'); return; }
            save.disabled = true;
            try{
              const r = await fetch('/api/credentials/' + encodeURIComponent(row.name), {
                method:'POST', headers:{'Content-Type':'application/json'},
                body: JSON.stringify({value: input.value})
              });
              const d = await r.json();
              if(!d.ok) throw new Error(d.message || d.error || tr('credentials.failed'));
              state = d; render();
              const where = d.where === 'keychain'
                ? tr('credentials.stored_in_keychain') : tr('credentials.stored_in_vault');
              document.getElementById('msg').textContent = tr('credentials.stored_ok', {where: where});
            }catch(e){ document.getElementById('msg').textContent = '✗ ' + e.message; }
            finally{ save.disabled = false; }
          };
          form.appendChild(input); form.appendChild(save);
          if(row.where !== 'nowhere'){
            const rm = el('button', 'tiny ghost', tr('credentials.remove'));
            rm.onclick = async () => {
              rm.disabled = true;
              try{
                const r = await fetch('/api/credentials/' + encodeURIComponent(row.name), {method:'DELETE'});
                const d = await r.json();
                if(!d.ok) throw new Error(d.message || d.error || tr('credentials.failed'));
                state = d; render();
                document.getElementById('msg').textContent = tr('credentials.removed_ok');
              }catch(e){ document.getElementById('msg').textContent = '✗ ' + e.message; }
              finally{ rm.disabled = false; }
            };
            form.appendChild(rm);
          }
          card.appendChild(form);
        }
      });
      document.getElementById('groups').appendChild(card);
    }

    function render(){
      document.getElementById('groups').textContent = '';
      renderVault();
      renderWarning();
      const groups = (state && state.groups) || {};
      const rows = (state && state.rows) || [];
      Object.keys(groups).forEach(function(g){
        renderGroup(g, groups[g], rows.filter(function(r){ return r.group === g; }));
      });
    }

    async function load(){
      try{
        const d = await (await fetch('/api/credentials')).json();
        if(!d.ok) throw new Error(d.message || d.error || tr('credentials.failed'));
        state = d; render();
      }catch(e){
        document.getElementById('vault-sub').textContent = tr('credentials.could_not_load', {msg: e.message});
      }
    }

    // The words arrive over the network: the page paints when they are here,
    // and paints again when the person changes the language.
    function start(){
      load();
      if(window._i18n && window._i18n.onLocaleChange){
        window._i18n.onLocaleChange(function(){ render(); });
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
  
