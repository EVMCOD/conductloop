// pair.js — the script of pair.html, in a file of its own.
//
// It used to be an inline <script> block. An inline block only runs
// if the policy of the page allows 'unsafe-inline' in script-src, and
// the strict policy does not: a file of its own is served by the same
// origin as the page, so 'self' is enough.
    // The language is the person's choice: the words of this page live in
    // its own dictionary and the page paints them when they arrive.
    const tr = (key, vars) => (window._i18n && window._i18n.t ? window._i18n.t(key, vars) : key);
    // The buttons of the dialog speak the language of the person: the shared
    // dictionary holds them in every language.
    const _confirmLabels = () => ({
      confirm: window._i18n && window._i18n.t ? window._i18n.t('common.confirm') : 'Confirm',
      cancel: window._i18n && window._i18n.t ? window._i18n.t('common.cancel') : 'Cancel',
    });

    const fmt = (ts) => ts ? new Date(ts*1000).toLocaleString() : '—';

    // The last pairing that was minted. The page keeps it so that the link
    // can be copied and the QR saved without minting a new token (a new
    // token would revoke the one the phone is about to read).
    let last = null;

    // The address of the QR of a payload: the server draws it.
    const qrUrl = (payload) => '/api/pair/qr.svg?data=' + encodeURIComponent(payload);

    // The clipboard of the window: the async one when there is one, the old
    // command when there is not (a window without a clipboard of its own).
    function copyText(text) {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        return navigator.clipboard.writeText(text);
      }
      return new Promise(function (resolve, reject) {
        const field = document.createElement('textarea');
        field.value = text;
        field.setAttribute('readonly', 'readonly');
        field.className = 'offscreen';
        document.body.appendChild(field);
        field.select();
        let copied = false;
        try { copied = document.execCommand('copy'); } catch (e) { copied = false; }
        field.remove();
        if (copied) resolve(); else reject(new Error('copy failed'));
      });
    }

    // The link of the pairing, on the clipboard of the person: exactly what
    // the QR carries (the address of this computer, the one-time token and
    // the other addresses), so that what they paste is what the app would
    // have read from the code.
    async function copyLink() {
      if (!last) return;
      try {
        await copyText(last.payload);
        notify(tr('pair.copied'));
      } catch (e) {
        notifyError(tr('pair.copy_failed'));
      }
    }

    // The QR as a file: one click and the person can save it, send it to
    // the phone by mail or by message, or print it.
    async function downloadQr() {
      if (!last) return;
      const btn = document.getElementById('download-qr');
      btn.disabled = true;
      try {
        const r = await fetch(qrUrl(last.payload));
        if (!r.ok) throw new Error('HTTP ' + r.status);
        const blob = await r.blob();
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = 'conductloop-pair-' + String(last.name || 'device').replace(/[^\w.-]+/g, '-') + '.svg';
        a.className = 'offscreen';
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(function () { URL.revokeObjectURL(url); }, 2000);
        notify(tr('pair.downloaded'));
      } catch (e) {
        notifyError(tr('pair.download_failed', {msg: e.message}));
      } finally {
        btn.disabled = false;
      }
    }

    async function generate() {
      const btn = document.getElementById('gen');
      btn.disabled = true; btn.textContent = tr('pair.generating');
      try {
        const name = document.getElementById('dev-name').value || 'device';
        const r = await fetch('/api/pair/start', {
          method: 'POST', headers: {'Content-Type':'application/json'},
          body: JSON.stringify({ name })
        });
        const d = await r.json();
        if (!d.ok) throw new Error(d.error || 'failed');
        document.getElementById('qr-img').src = qrUrl(d.qr_payload);
        document.getElementById('qr-img').alt = tr('pair.qr_alt');
        document.getElementById('tok').textContent = d.token;
        // The cockpit of the phone (task #292): the link that opens it on
        // the device that just paired, with its token in the fragment.
        const mobileLink = document.getElementById('mobile-link');
        if (mobileLink) mobileLink.href = d.mobile || '/mobile';
        last = { payload: d.qr_payload, token: d.token, hosts: d.hosts || [], name: d.name || name };
        const hosts = document.getElementById('hosts');
        hosts.innerHTML = (d.hosts && d.hosts.length)
          ? d.hosts.map(h => '<div>'+h+'</div>').join('')
          : '<div class="muted">'+tr('pair.no_lan')+'</div>';
        document.getElementById('result').hidden = false;
        loadDevices();
      } catch (e) {
        notifyError(tr('pair.could_not_generate', {msg: e.message}));
      } finally {
        btn.disabled = false; btn.textContent = tr('pair.generate_qr');
      }
    }

    async function loadDevices() {
      const tb = document.getElementById('devices');
      try {
        const r = await fetch('/api/pair/devices');
        const list = await r.json();
        if (!Array.isArray(list) || !list.length) {
          tb.innerHTML = '<tr><td colspan="4" class="muted">'+tr('pair.no_devices')+'</td></tr>';
          return;
        }
        tb.innerHTML = list.map(d => {
          const status = d.revoked ? '<span class="muted">'+tr('pair.revoked')+'</span>'
            : '<button class="ghost" data-revoke="'+d.id+'">'+tr('pair.revoke')+'</button>';
          return '<tr><td>'+(d.name||'device')+'</td><td>'+fmt(d.created_at)+'</td><td>'+fmt(d.last_seen_at)+'</td><td>'+status+'</td></tr>';
        }).join('');
        tb.querySelectorAll('[data-revoke]').forEach(b => b.onclick = () => revoke(b.dataset.revoke));
      } catch (e) {
        tb.innerHTML = '<tr><td colspan="4" class="muted">'+tr('pair.could_not_load')+'</td></tr>';
      }
    }

    async function revoke(id) {
      if (!await confirmAction(tr('pair.revoke_confirm'), _confirmLabels())) return;
      await fetch('/api/pair/revoke', {
        method: 'POST', headers: {'Content-Type':'application/json'},
        body: JSON.stringify({ id: Number(id) })
      });
      loadDevices();
    }

    document.getElementById('gen').onclick = generate;
    document.getElementById('refresh').onclick = loadDevices;
    // The two one-click doors of the QR: the link on the clipboard and the
    // QR as a file.
    document.getElementById('copy-link').onclick = copyLink;
    document.getElementById('download-qr').onclick = downloadQr;

    // Network access: whether a phone can reach this computer (see
    // ops_dashboard/network_access.py). The socket is bound once, so a change
    // applies from the next start; the page says which state is live.
    let net = null;
    function paintNet() {
      const st = document.getElementById('net-status');
      const btn = document.getElementById('net-toggle');
      if (!net) { st.textContent = tr('pair.net_unknown'); btn.hidden = true; return; }
      let text = net.lan_now ? tr('pair.net_on') : tr('pair.net_off');
      if (net.lan_next !== net.lan_now) text += ' ' + (net.lan_next ? tr('pair.net_restart_on') : tr('pair.net_restart_off'));
      if (net.managed_by_env) text += ' ' + tr('pair.net_env');
      st.textContent = text;
      btn.hidden = !!net.managed_by_env;
      btn.textContent = net.lan_next ? tr('pair.net_turn_off') : tr('pair.net_turn_on');
      document.getElementById('net-warn').hidden = !!net.lan_now;
    }
    async function loadNet() {
      try {
        const r = await fetch('/api/pair/network');
        net = r.ok ? await r.json() : null;
      } catch (e) { net = null; }
      paintNet();
    }
    document.getElementById('net-toggle').onclick = async () => {
      if (!net) return;
      const btn = document.getElementById('net-toggle');
      btn.disabled = true;
      try {
        const r = await fetch('/api/pair/network', {
          method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({lan: !net.lan_next}),
        });
        if (!r.ok) throw new Error('HTTP ' + r.status);
        net = await r.json();
      } catch (e) {
        notifyError(tr('pair.net_could_not_save', {msg: e.message}));
      } finally {
        btn.disabled = false; paintNet();
      }
    };


    // The words arrive over the network: the page paints when they are here,
    // and paints again when the person changes the language.
    function start(){
      document.getElementById('qr-img').alt = tr('pair.qr_alt');
      loadDevices();
      loadNet();
      if(window._i18n && window._i18n.onLocaleChange){
        window._i18n.onLocaleChange(function(){ loadDevices(); paintNet(); });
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
  
