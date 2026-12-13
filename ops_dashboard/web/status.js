// status.js — the script of status.html, in a file of its own.
//
// It used to be an inline <script> block. An inline block only runs
// if the policy of the page allows 'unsafe-inline' in script-src, and
// the strict policy does not: a file of its own is served by the same
// origin as the page, so 'self' is enough.
    // The language is the person's choice: the words of this page live in
    // its own dictionary and the page paints them when they arrive.
    const tr = (key, vars) => (window._i18n && window._i18n.t ? window._i18n.t(key, vars) : key);

    const dot = document.getElementById('overall-dot');
    const title = document.getElementById('overall-title');
    const okCount = document.getElementById('ok-count');
    const warnCount = document.getElementById('warn-count');
    const failCount = document.getElementById('fail-count');
    const services = document.getElementById('services');
    const lastUpdate = document.getElementById('last-update');
    let lastData = null;

    function renderStatus(data) {
      lastData = data;
      let ok = 0, warn = 0, fail = 0;
      const rows = [];
      (data.rows || []).forEach(function(s) {
        const healthy = s.ok === 1 || s.ok === true;
        const status = s.status_code || 0;
        const isOk = healthy && status >= 200 && status < 400;
        if (isOk) ok++; else if (status >= 500 || status === 0) fail++; else warn++;
        const checkedAt = s.checked_at ? new Date(s.checked_at * 1000).toLocaleString() : tr('status.never');
        const statusClass = isOk ? 'ok' : 'fail';
        const statusText = isOk ? tr('status.operational') : (status === 0 ? tr('status.down') : tr('status.degraded'));
        rows.push('<div class="service">'
          + '<div class="status-dot ' + statusClass + '"></div>'
          + '<div class="service-info">'
          + '<div class="service-name">' + escapeHtml(s.name) + '</div>'
          + '<div class="service-url"><a href="' + escapeHtml(s.url) + '" target="_blank" rel="noopener">' + escapeHtml(s.url) + '</a></div>'
          + '<div class="service-meta">HTTP ' + (status || '—') + ' · ' + (s.latency_ms != null ? s.latency_ms + 'ms · ' : '') + tr('status.checked_at', {time: checkedAt}) + '</div>'
          + '</div>'
          + '<div style="font-size:11px;color:var(--muted);text-align:right"><div>' + statusText + '</div></div>'
          + '</div>');
      });
      okCount.textContent = ok; warnCount.textContent = warn; failCount.textContent = fail;
      services.innerHTML = rows.length ? rows.join('') : '<div class="empty">' + tr('status.no_services') + '</div>';
      if (fail > 0) {
        dot.style.background = 'var(--red)';
        dot.style.boxShadow = '0 0 12px var(--red)';
        title.textContent = fail === 1
          ? tr('status.service_down_one', {n: fail}) : tr('status.services_down', {n: fail});
      } else if (warn > 0) {
        dot.style.background = 'var(--amber)';
        dot.style.boxShadow = '0 0 12px var(--amber)';
        title.textContent = warn === 1
          ? tr('status.service_degraded_one', {n: warn}) : tr('status.services_degraded', {n: warn});
      } else {
        dot.style.background = 'var(--green)';
        dot.style.boxShadow = '0 0 12px var(--green)';
        title.textContent = tr('status.overall_ok');
      }
      if (data.checked_at) {
        lastUpdate.textContent = tr('status.last_updated', {time: new Date(data.checked_at * 1000).toLocaleString()});
      } else {
        lastUpdate.textContent = tr('status.latest_poll');
      }
    }

    function escapeHtml(s) {
      if (s == null) return '';
      return String(s).replace(/[&<>"']/g, function(c) {
        return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];
      });
    }

    async function poll() {
      try {
        const r = await fetch('/api/status.json');
        const data = await r.json();
        renderStatus(data);
      } catch (e) {
        services.innerHTML = '<div class="empty">' + tr('status.could_not_load') + '</div>';
      }
    }

    // The words arrive over the network: the page paints when they are here,
    // and paints again when the person changes the language.
    function start() {
      document.title = tr('status.title');
      const desc = document.querySelector('meta[name="description"]');
      if (desc) desc.setAttribute('content', tr('status.description'));
      poll();
      if (window._i18n && window._i18n.onLocaleChange) {
        window._i18n.onLocaleChange(function () {
          document.title = tr('status.title');
          const desc = document.querySelector('meta[name="description"]');
          if (desc) desc.setAttribute('content', tr('status.description'));
          if (lastData) renderStatus(lastData);
        });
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
    setInterval(poll, 60000);  // refresh every 60s
  
