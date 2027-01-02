// "Conectores" page (connectors framework). Talks only to /api/connectors/*.
//
// Security rules (enforced by tests/test_connectors_ui_static.py):
//   * Server data (connector names, scopes, payloads, audit details) is
//     untrusted: only written with textContent / createTextNode. No innerHTML,
//     outerHTML, insertAdjacentHTML, document.write, eval or string handlers.
//   * The only external link is the provider consent URL, and only if https.
// Language: the app's language — the one the person chose, which the app
// keeps in its configuration. The browser's language is only the fallback
// (same rule as provider-errors.js / the BYOK banner).
(function () {
  'use strict';

  var ES = false;
  var L = {
    es: {
      title: 'Conectores',
      subtitle: 'Conecta tus servicios. Los tokens se guardan solo en el llavero del sistema de este ordenador.',
      nav_home: 'Panel',
      keychain_off: 'No hay llavero del sistema disponible: no se puede conectar nada (los tokens nunca se guardan en un fichero).',
      privacy: 'Privacidad y permisos',
      p_keychain: 'Tokens solo en el llavero del sistema; nunca en la base de datos ni en ficheros.',
      p_scopes: 'Se piden los permisos mínimos: solo lectura salvo que actives la escritura.',
      p_confirm: 'Cualquier escritura (enviar un correo, publicar un mensaje…) espera a que la confirmes aquí.',
      p_telemetry: 'Sin telemetría: el registro de auditoría se queda en este ordenador.',
      legacy: 'Tienes {0} conexión(es) con token en la vista «Conexiones».',
      pending: 'Pendiente de confirmar', no_pending: 'No hay escrituras pendientes.',
      trust_title: 'Lo que va solo', trust_hint: 'Cuando apruebas la misma escritura 3 veces seguidas, puedes dejar que vaya sola. Un rechazo la devuelve a pedir permiso.', trust_paused: 'Nada va solo: todo pide confirmación', trust_empty: 'Aún no hay ninguna escritura aprobada 3 veces seguidas.', trust_streak: '{0} aprobaciones seguidas', trust_owner: 'tú o sin agente', trust_seat: 'agente #{0}', trust_seat_named: '{0} ({1})', asked_by: 'pedida por {0}', trust_alone: 'va sola', trust_alone_paused: 'va sola (en pausa)', trust_go_alone: 'Dejar que vaya sola', trust_ask_again: 'Pedir confirmación otra vez', trust_confirm: '¿Dejar que «{0}» vaya sola? Se hará sin preguntarte hasta que lo apagues aquí o actives «Nada va solo».',
      connectors: 'Conectores',
      catalog_title: 'Tus apps',
      catalog_search: 'Buscar apps…',
      catalog_filters_label: 'Filtrar por estado',
      catalog_categories_label: 'Filtrar por categoría',
      catalog_filter_all: 'Todas',
      catalog_filter_connected: 'Conectadas',
      catalog_filter_available: 'Disponibles',
      catalog_count: '{0} conectadas · {1} disponibles',
      catalog_connect: 'Conectar',
      catalog_connected: 'Conectado',
      catalog_settings: 'Ajustes de conexión',
      catalog_no_results: 'Ninguna app coincide con la búsqueda.',
      catalog_section_productivity: 'Productividad',
      catalog_section_work: 'Trabajo',
      catalog_section_reading: 'Lectura',
      catalog_section_other: 'Otras',
      health_connected: 'Conectadas',
      health_connected_detail: '{0} nativas · {1} con token',
      health_mcp: 'Servidores MCP instalados',
      health_mcp_detail: '{0} en el catálogo',
      health_total: 'Integraciones disponibles',
      health_total_detail: '{0} nativas · {1} con token · {2} MCP',
      sync_all: 'Sincronizar todo',
      sync_all_none: 'No hay ningún conector conectado todavía: no hay nada que sincronizar.',
      sync_all_not_syncable: 'Ninguno de los conectores conectados puede sincronizarse en la bóveda.',
      sync_all_running: 'Sincronizando {0} de {1}…',
      sync_all_done: 'Sincronizados {0} de {1} conectores.',
      sync_all_partial: 'Sincronizados {0} de {1}: fallaron {2}.',
      auto_sync_label: 'Sincronización automática',
      auto_sync_off: 'Desactivada',
      auto_sync_every_15m: 'Cada 15 minutos',
      auto_sync_hourly: 'Cada hora',
      auto_sync_daily: 'Cada día',
      auto_sync_saved: 'Sincronización automática guardada: {0}.',
      auto_sync_failed: 'No se pudo guardar la sincronización automática: {0}',
      health_alerts_title: 'Hay conectores que necesitan atención',
      health_alert_token_expired: 'El token de {0} ha caducado o ya no vale: vuelve a conectarlo.',
      health_alert_last_sync: 'Última sincronización: {0}',
      last_sync_line: 'Última sincronización: {0}',
      last_sync_docs: '{0} documentos',
      last_sync_never: 'Sin sincronizar nunca',
      sync_status_ok: 'correcta',
      sync_status_auth_error: 'token caducado o no válido',
      sync_status_error: 'falló',
      no_connectors: 'Aún no hay conectores instalados. El marco está listo; los conectores (Google, Microsoft, Slack, Notion…) llegarán en próximas versiones.',
      audit: 'Registro de auditoría (local)', refresh: 'Actualizar',
      when: 'Cuándo', connector: 'Conector', event: 'Evento', detail: 'Detalle',
      s_connected: 'conectado', s_disconnected: 'desconectado', s_error: 'error',
      perm_read: 'solo lectura', perm_write: 'lectura y escritura',
      read_scopes: 'Permisos de lectura', write_scopes: 'Permisos de escritura',
      client_id: 'Client ID de tu app OAuth (BYOK)', client_secret: 'Client secret (este proveedor lo exige)',
      save: 'Guardar', clear: 'Quitar',
      connect_read: 'Conectar (solo lectura)', connect_write: 'Conectar con escritura',
      token_connect: 'Usar un token personal',
      token_label: 'Token personal',
      token_hint: 'Con un token personal conectas una vez y no hay que reconectar: el token no caduca según el proveedor.',
      token_advantage: 'No caduca por el proveedor: conectas una vez.',
      token_saved: 'Conectado con token personal.',
      cred_expires_in: 'La credencial se renueva si la usas: te quedaría sin conexión en {0} días sin actividad.',
      cred_expires_soon: 'Te quedaría sin conexión en {0} días si no la usas: úsala o conéctala de nuevo.',
      cred_no_expiry: 'La credencial no caduca: sigue hasta que la revoques.',
      cred_token_no_expiry: 'Token personal: no caduca, sigue hasta que lo revoques.',
      disconnect: 'Desconectar', make_read: 'Pasar a solo lectura',
      open_consent: 'Abrir la página de autorización', waiting: 'Esperando la autorización en el navegador…',
      connected_ok: 'Conectado.', flow_failed: 'No se pudo conectar: {0}',
      confirm: 'Confirmar y ejecutar', reject: 'Rechazar', expires: 'caduca {0}',
      confirm_disconnect: '¿Desconectar {0}? Se borrará el token del llavero.',
      dlg_confirm: 'Confirmar', dlg_cancel: 'Cancelar', dlg_ok: 'Aceptar',
      account: 'Cuenta: {0}', error: 'Error: {0}', byok_needed: 'Necesitas tu propio client ID para conectar.',
      mcp_title: 'Servidores MCP',
      mcp_hint: 'Las herramientas son de solo lectura por defecto. Las que escriben o tienen efectos esperan tu confirmación. Lo que devuelven se trata como contenido no confiable.',
      mcp_add: 'Añadir o editar un servidor', mcp_name: 'Nombre', mcp_transport: 'Transporte',
      mcp_command: 'Comando (programa y argumentos, sin shell)', mcp_url: 'URL (https)',
      mcp_env: 'Variables no secretas (CLAVE=valor, una por línea)',
      mcp_secret_name: 'Variable secreta (al llavero)', mcp_secret_value: 'Valor', mcp_token: 'Token Bearer (al llavero)',
      mcp_none: 'No hay servidores MCP.', mcp_refresh: 'Probar conexión', mcp_remove: 'Eliminar',
      mcp_confirm_remove: '¿Eliminar el servidor MCP {0}? Se borrarán sus secretos del llavero.',
      mcp_allow_write: 'Permitir escrituras (con confirmación)', mcp_read_only: 'Volver a solo lectura',
      mcp_tools: 'Herramientas', mcp_changed: 'cambió: revísala', mcp_legacy: 'Variables guardadas por la vista antigua: vuelve a introducirlas aquí para moverlas al llavero.',
      mcp_secret_set: 'en el llavero', mcp_secret_missing: 'falta', mcp_token_set: 'token en el llavero',
      mcp_catalog_title: 'Catálogo MCP',
      mcp_catalog_hint: 'Ciento veintiséis servidores MCP seleccionados: copia el JSON de uno y pégalo en tu cliente. El buscador de arriba también filtra esta lista.',
      mcp_catalog_servers: '{0} servidores MCP',
      mcp_catalog_empty: 'Ningún servidor MCP coincide con la búsqueda.',
      mcp_catalog_copy: 'Copiar JSON MCP',
      mcp_catalog_copied: 'JSON MCP copiado: {0}',
      mcp_catalog_copy_failed: 'El portapapeles no aceptó la copia.',
      mcp_catalog_use: 'Usar este servidor',
      mcp_catalog_used: 'Formulario rellenado con {0}: pega el secreto y guarda.',
      mcp_catalog_docs: 'Documentación',
      mcp_catalog_add: 'Añadir a ConductLoop',
      mcp_catalog_added: 'Añadido',
      mcp_catalog_installed: '{0} se añadió a ConductLoop.',
      mcp_catalog_updated: '{0} ya estaba añadido a ConductLoop.',
      mcp_catalog_needs: '{0} todavía necesita: {1}',
      mcp_catalog_install_failed: 'No se pudo añadir el servidor: {0}',
      mcp_catalog_remove: 'Quitar',
      mcp_catalog_removed: '{0} se quitó de ConductLoop.',
      mcp_catalog_not_installed: '{0} no estaba en ConductLoop: no había nada que quitar.',
      mcp_catalog_uninstall_failed: 'No se pudo quitar el servidor: {0}',
      mcp_filter_all: 'Todas las categorías',
      mcp_filter_installed: 'Añadidos',
      mcp_filter_label: 'Filtrar por categoría',
      mcp_category_database: 'Bases de datos',
      mcp_category_devtools: 'Herramientas de desarrollo y código',
      mcp_category_cloud: 'Nube e infraestructura',
      mcp_category_productivity: 'Productividad y documentos',
      mcp_category_sales: 'CRM, ventas y soporte',
      mcp_category_web: 'Web, búsqueda y automatización',
      k_read: 'lectura', k_write: 'escritura', m_auto: 'automático', m_read: 'lectura', m_write: 'escritura', m_disabled: 'desactivada'
    },
    en: {
      title: 'Connectors',
      subtitle: 'Connect your services. Tokens are stored only in the system keychain of this computer.',
      nav_home: 'Dashboard',
      keychain_off: 'No system keychain available: nothing can be connected (tokens are never stored in a file).',
      privacy: 'Privacy & permissions',
      p_keychain: 'Tokens only in the system keychain; never in the database or in files.',
      p_scopes: 'Minimal permissions: read-only unless you enable write.',
      p_confirm: 'Every write (sending an email, posting a message…) waits for your confirmation here.',
      p_telemetry: 'No telemetry: the audit log stays on this computer.',
      legacy: 'You have {0} token connection(s) in the \u201cConnections\u201d view.',
      pending: 'Waiting for confirmation', no_pending: 'No pending writes.',
      trust_title: 'What goes alone', trust_hint: 'When you approve the same write 3 times in a row, you can let it go alone. A rejection puts it back to asking.', trust_paused: 'Nothing goes alone: everything asks for confirmation', trust_empty: 'No write has been approved 3 times in a row yet.', trust_streak: '{0} approvals in a row', trust_owner: 'you or no agent', trust_seat: 'agent #{0}', trust_seat_named: '{0} ({1})', asked_by: 'asked by {0}', trust_alone: 'goes alone', trust_alone_paused: 'goes alone (paused)', trust_go_alone: 'Let it go alone', trust_ask_again: 'Ask me again', trust_confirm: 'Let “{0}” go alone? It will run without asking you until you turn it off here or switch on “Nothing goes alone”.',
      connectors: 'Connectors',
      catalog_title: 'Your apps',
      catalog_search: 'Search apps…',
      catalog_filters_label: 'Filter by status',
      catalog_categories_label: 'Filter by category',
      catalog_filter_all: 'All',
      catalog_filter_connected: 'Connected',
      catalog_filter_available: 'Available',
      catalog_count: '{0} connected · {1} available',
      catalog_connect: 'Connect',
      catalog_connected: 'Connected',
      catalog_settings: 'Connection settings',
      catalog_no_results: 'No app matches the search.',
      catalog_section_productivity: 'Productivity',
      catalog_section_work: 'Work',
      catalog_section_reading: 'Reading',
      catalog_section_other: 'Other',
      health_connected: 'Connected',
      health_connected_detail: '{0} native · {1} token',
      health_mcp: 'Installed MCP servers',
      health_mcp_detail: '{0} in the catalogue',
      health_total: 'Available integrations',
      health_total_detail: '{0} native · {1} token · {2} MCP',
      sync_all: 'Sync all connected',
      sync_all_none: 'No connectors are connected yet: there is nothing to sync.',
      sync_all_not_syncable: 'None of the connected connectors can be synced into the vault.',
      sync_all_running: 'Syncing {0} of {1}…',
      sync_all_done: 'Synced {0} of {1} connectors.',
      sync_all_partial: 'Synced {0} of {1}: {2} failed.',
      auto_sync_label: 'Auto-sync',
      auto_sync_off: 'Off',
      auto_sync_every_15m: 'Every 15 minutes',
      auto_sync_hourly: 'Every hour',
      auto_sync_daily: 'Every day',
      auto_sync_saved: 'Auto-sync saved: {0}.',
      auto_sync_failed: 'The auto-sync could not be saved: {0}',
      health_alerts_title: 'Some connectors need attention',
      health_alert_token_expired: 'The token of {0} expired or is no longer valid: connect it again.',
      health_alert_last_sync: 'Last sync: {0}',
      last_sync_line: 'Last sync: {0}',
      last_sync_docs: '{0} documents',
      last_sync_never: 'Never synced',
      sync_status_ok: 'ok',
      sync_status_auth_error: 'token expired or invalid',
      sync_status_error: 'failed',
      no_connectors: 'No connectors installed yet. The framework is ready; connectors (Google, Microsoft, Slack, Notion…) ship in upcoming releases.',
      audit: 'Audit log (local)', refresh: 'Refresh',
      when: 'When', connector: 'Connector', event: 'Event', detail: 'Detail',
      s_connected: 'connected', s_disconnected: 'disconnected', s_error: 'error',
      perm_read: 'read-only', perm_write: 'read & write',
      read_scopes: 'Read permissions', write_scopes: 'Write permissions',
      client_id: 'Client ID of your OAuth app (BYOK)', client_secret: 'Client secret (required by this provider)',
      save: 'Save', clear: 'Remove',
      connect_read: 'Connect (read-only)', connect_write: 'Connect with write',
      token_connect: 'Use a personal token',
      token_label: 'Personal token',
      token_hint: 'With a personal token you connect once and do not reconnect: the token does not expire on the provider\u2019s schedule.',
      token_advantage: 'It does not expire on the provider\u2019s schedule: connect once.',
      token_saved: 'Connected with a personal token.',
      cred_expires_in: 'The credential renews while you use it: you would lose the connection after {0} days of inactivity.',
      cred_expires_soon: 'You would lose the connection after {0} days of inactivity: use it or reconnect.',
      cred_no_expiry: 'The credential does not expire: it lasts until you revoke it.',
      cred_token_no_expiry: 'Personal token: it does not expire, it lasts until you revoke it.',
      disconnect: 'Disconnect', make_read: 'Make read-only',
      open_consent: 'Open the authorization page', waiting: 'Waiting for authorization in the browser…',
      connected_ok: 'Connected.', flow_failed: 'Could not connect: {0}',
      confirm: 'Confirm and run', reject: 'Reject', expires: 'expires {0}',
      confirm_disconnect: 'Disconnect {0}? The token will be removed from the keychain.',
      dlg_confirm: 'Confirm', dlg_cancel: 'Cancel', dlg_ok: 'Accept',
      account: 'Account: {0}', error: 'Error: {0}', byok_needed: 'You need your own client ID to connect.',
      mcp_title: 'MCP servers',
      mcp_hint: 'Tools are read-only by default. Tools that write or have side effects wait for your confirmation. What they return is treated as untrusted content.',
      mcp_add: 'Add or edit a server', mcp_name: 'Name', mcp_transport: 'Transport',
      mcp_command: 'Command (program and arguments, no shell)', mcp_url: 'URL (https)',
      mcp_env: 'Non-secret variables (KEY=value, one per line)',
      mcp_secret_name: 'Secret variable (to the keychain)', mcp_secret_value: 'Value', mcp_token: 'Bearer token (to the keychain)',
      mcp_none: 'No MCP servers.', mcp_refresh: 'Test connection', mcp_remove: 'Remove',
      mcp_confirm_remove: 'Remove MCP server {0}? Its secrets will be deleted from the keychain.',
      mcp_allow_write: 'Allow writes (with confirmation)', mcp_read_only: 'Back to read-only',
      mcp_tools: 'Tools', mcp_changed: 'changed: review it', mcp_legacy: 'Variables saved by the old view: re-enter them here to move them to the keychain.',
      mcp_secret_set: 'in keychain', mcp_secret_missing: 'missing', mcp_token_set: 'token in keychain',
      mcp_catalog_title: 'MCP catalog',
      mcp_catalog_hint: 'A hundred and twenty-six curated MCP servers: copy the JSON of one and paste it into your client. The search box above filters this list too.',
      mcp_catalog_servers: '{0} MCP servers',
      mcp_catalog_empty: 'No MCP server matches the search.',
      mcp_catalog_copy: 'Copy MCP JSON',
      mcp_catalog_copied: 'MCP JSON copied: {0}',
      mcp_catalog_copy_failed: 'The clipboard refused the copy.',
      mcp_catalog_use: 'Use this server',
      mcp_catalog_used: 'Form filled with {0}: paste the secret and save.',
      mcp_catalog_docs: 'Docs',
      mcp_catalog_add: 'Add to ConductLoop',
      mcp_catalog_added: 'Added',
      mcp_catalog_installed: '{0} was added to ConductLoop.',
      mcp_catalog_updated: '{0} was already added to ConductLoop.',
      mcp_catalog_needs: '{0} still needs: {1}',
      mcp_catalog_install_failed: 'The server could not be added: {0}',
      mcp_catalog_remove: 'Remove',
      mcp_catalog_removed: '{0} was removed from ConductLoop.',
      mcp_catalog_not_installed: '{0} was not in ConductLoop: there was nothing to remove.',
      mcp_catalog_uninstall_failed: 'The server could not be removed: {0}',
      mcp_filter_all: 'All categories',
      mcp_filter_installed: 'Installed',
      mcp_filter_label: 'Filter by category',
      mcp_category_database: 'Databases',
      mcp_category_devtools: 'Developer tools & code',
      mcp_category_cloud: 'Cloud & infrastructure',
      mcp_category_productivity: 'Productivity & docs',
      mcp_category_sales: 'CRM, sales & support',
      mcp_category_web: 'Web, search & automation',
      k_read: 'read', k_write: 'write', m_auto: 'automatic', m_read: 'read', m_write: 'write', m_disabled: 'disabled'
    }
  };
  var T = L.en;

  // The app's language wins over the browser's: the person picked it, and the
  // app keeps it in its configuration. The browser's language is only the
  // fallback for a page that has no i18n loaded.
  function locale() {
    var i18n = window._i18n;
    if (i18n && typeof i18n.getLocale === 'function') {
      var chosen = i18n.getLocale();
      if (chosen) return chosen;
    }
    return (navigator && navigator.language) || '';
  }

  // The dictionary is chosen when the page paints, not when the file loads:
  // the app's language arrives from the server over the network.
  function pickLocale() {
    ES = /^es\b/i.test(locale());
    T = ES ? L.es : L.en;
  }
  // The words of the page: its dictionary (i18n/connectors.*.json) when it has
  // arrived, the copy written in this file when it has not.
  function t(key) {
    var full = key.indexOf('.') >= 0 ? key : 'connectors.' + key;
    var s = null;
    var i18n = window._i18n;
    if (i18n && typeof i18n.t === 'function') {
      var v = i18n.t(full);
      if (v && v !== full) s = v;
    }
    if (s === null) {
      var k = full.slice('connectors.'.length);
      s = Object.prototype.hasOwnProperty.call(T, k) ? T[k] : key;
    }
    for (var i = 1; i < arguments.length; i++) s = s.replace('{' + (i - 1) + '}', String(arguments[i]));
    return s;
  }
  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }
  function clear(n) { while (n.firstChild) n.removeChild(n.firstChild); }
  function fmtTime(ts) { try { return new Date(ts * 1000).toLocaleString(ES ? 'es' : 'en'); } catch (e) { return String(ts); } }

  function showError(msg) { var g = $('global-error'); g.textContent = msg ? t('error', msg) : ''; g.hidden = !msg; }

  function api(path, body) {
    var opts = { credentials: 'same-origin', headers: { 'Accept': 'application/json' } };

    if (body !== undefined) {
      opts.method = 'POST';
      opts.headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(body);
    }
    return fetch(path, opts).then(function (r) {
      if (r.status === 403) {
        // The session token in the cookie no longer matches. Reloading does
        // not help — the page needs a token too, and handing one out to any
        // browser that asks for it would give the session away. The way out
        // is to reopen the app.
        throw new Error(
          'Your session expired. Quit and reopen ConductLoop to continue.');
      }
      return r.json().catch(function () { return {}; }).then(function (j) {
        if (!r.ok || j.ok === false) throw new Error((j && (j.message || j.error)) || ('HTTP ' + r.status));
        return j;
      });
    });
  }

  function applyStatic() {
    document.documentElement.lang = ES ? 'es' : 'en';
    document.title = t('title') + ' — ConductLoop';
    var nodes = document.querySelectorAll('[data-i18n]');
    for (var i = 0; i < nodes.length; i++) nodes[i].textContent = t(nodes[i].getAttribute('data-i18n'));
    var phs = document.querySelectorAll('[data-i18n-ph]');
    for (var j = 0; j < phs.length; j++) phs[j].setAttribute('placeholder', t(phs[j].getAttribute('data-i18n-ph')));
    // The group of the pills says what it is, in the language of the app.
    var filters = $('catalog-filters');
    if (filters) filters.setAttribute('aria-label', t('catalog_filters_label'));
    var cats = $('catalog-categories');
    if (cats) cats.setAttribute('aria-label', t('catalog_categories_label'));
    // The pills of the sections of the MCP catalogue say what they are too.
    var mcpCats = $('mcp-catalog-categories');
    if (mcpCats) mcpCats.setAttribute('aria-label', t('mcp_filter_label'));
  }

  function scopeList(label, scopes) {
    var wrap = el('div');
    wrap.appendChild(el('div', 'hint', label));
    var box = el('div', 'scopes');
    (scopes || []).forEach(function (s) { box.appendChild(el('span', 'badge mono', s)); });
    wrap.appendChild(box);
    return wrap;
  }

  function button(label, cls, onClick) {
    var b = el('button', cls, label);
    b.type = 'button';
    b.addEventListener('click', onClick);
    return b;
  }

  function pollFlow(state, statusNode, done) {
    var tries = 0;
    function tick() {
      api('/api/connectors/flows/' + encodeURIComponent(state)).then(function (f) {
        if (f.status === 'connected') { statusNode.textContent = t('connected_ok'); done(); return; }
        if (f.status === 'error' || f.status === 'expired') { statusNode.textContent = t('flow_failed', f.error || f.status); done(); return; }
        if (++tries < 300) setTimeout(tick, 1500);
      }).catch(function (e) { statusNode.textContent = t('flow_failed', e.message); });
    }
    tick();
  }

  function startConnect(c, permission, statusNode) {
    showError('');
    api('/api/connectors/' + encodeURIComponent(c.id) + '/connect', { permission: permission }).then(function (r) {
      clear(statusNode);
      var url = String(r.authorize_url || '');
      if (!/^https:\/\//i.test(url)) { showError('bad authorize_url'); return; }
      var a = el('a', 'link', t('open_consent'));
      a.href = url; a.target = '_blank'; a.rel = 'noopener noreferrer';
      a.setAttribute('data-testid', 'consent-link');
      statusNode.appendChild(a);
      var w = el('div', 'hint', t('waiting'));
      statusNode.appendChild(w);
      pollFlow(r.state, w, load);
    }).catch(function (e) { showError(e.message); });
  }

  function startTokenConnect(c, statusNode) {
    // The user pastes a personal token. It is verified with the provider
    // before it is stored, and it goes to the keychain — never to the page
    // and never to the database.
    showError('');
    var box = el('div', 'row');
    var lab = el('label', 'hint', t('token_label'));
    var inp = el('input');
    inp.type = 'password';
    inp.autocomplete = 'off';
    inp.setAttribute('aria-label', t('token_label'));
    inp.setAttribute('data-testid', 'token-input');
    lab.appendChild(document.createElement('br'));
    lab.appendChild(inp);
    box.appendChild(lab);
    var adv = el('div', 'hint', t('token_advantage'));
    adv.setAttribute('data-testid', 'token-hint');
    box.appendChild(adv);
    box.appendChild(button(t('token_connect'), 'ghost small', function () {
      var token = inp.value.trim();
      if (!token) { showError(t('token_label')); return; }
      api('/api/connectors/' + encodeURIComponent(c.id) + '/connect-token', { token: token })
        .then(function () {
          // The value is dropped as soon as it is sent.
          inp.value = '';
          clear(statusNode);
          statusNode.textContent = t('token_saved');
          load();
        })
        .catch(function (e) { inp.value = ''; showError(e.message); });
    }));
    return box;
  }

  function credentialLine(c) {
    // What the credential will do, in words. The server sends the number;
    // the page only formats it, and it never pastes a raw timestamp.
    var cred = c.credential;
    if (!cred || !cred.connected) return null;
    if (cred.days_left === null || cred.days_left === undefined) {
      var noExp = cred.auth_method === 'token' ? t('cred_token_no_expiry') : t('cred_no_expiry');
      return el('div', 'hint', noExp);
    }
    var days = Math.max(0, Math.floor(Number(cred.days_left) || 0));
    var text = cred.expiring_soon ? t('cred_expires_soon', String(days)) : t('cred_expires_in', String(days));
    var node = el('div', 'hint' + (cred.expiring_soon ? ' warn' : ''), text);
    node.setAttribute('data-testid', 'credential-expiry');
    return node;
  }

  var catalogItems = [];
  // Which pill is pressed: 'all', 'connected' or 'available'.
  var catalogFilter = 'all';
  // Which section is pressed: 'all' or one of the catalogue's sections.
  var catalogCategory = 'all';
  // The sections of the catalogue, in the order they are drawn.
  var CATALOG_SECTIONS = ['productivity', 'work', 'reading', 'other'];

  // The catalogue is thirty-one apps wide now, and reading thirty-one tiles
  // is not how anyone finds the one they want. The search looks at the name,
  // the slug (the id the API answers with) and both descriptions, so
  // "stripe", "facturación" and "payments" all find the same tile.
  function catalogText(c) {
    return [(c.name || ''), (c.id || ''), (c.description || ''), (c.description_es || '')]
      .join(' ').toLowerCase();
  }

  function catalogMatchesText(c, query) {
    if (!query) return true;
    return catalogText(c).indexOf(query) >= 0;
  }

  // The pills. "Available" is everything that is not connected yet: an app
  // whose connection failed is still there, waiting to be connected.
  function catalogMatchesStatus(c, kind) {
    if (kind === 'connected') return c.status === 'connected';
    if (kind === 'available') return c.status !== 'connected';
    return true;
  }

  // The section an app belongs to. A connector with a section nobody knows
  // is in "other", the same way the tiles are grouped.
  function catalogSection(c) {
    var key = c.category || 'other';
    if (CATALOG_SECTIONS.indexOf(key) < 0) key = 'other';
    return key;
  }

  function catalogMatchesCategory(c, kind) {
    if (kind === 'all') return true;
    return catalogSection(c) === kind;
  }

  // The sections that are really there: a pill for a section nobody uses
  // would be a pill that always shows nothing.
  function catalogSections() {
    var seen = [];
    catalogItems.forEach(function (c) {
      var key = catalogSection(c);
      if (seen.indexOf(key) < 0) seen.push(key);
    });
    return CATALOG_SECTIONS.filter(function (k) { return seen.indexOf(k) >= 0; });
  }

  // The pills of the sections. They are drawn from the connectors, so they
  // change with the catalogue and with the language of the app.
  var categoryPills = null;
  function renderCategoryPills() {
    var box = $('catalog-categories');
    if (!box) return;
    var sections = catalogSections();
    var signature = sections.join(',') + '|' + catalogCategory + '|' + (ES ? 'es' : 'en');
    if (signature === categoryPills) return;
    categoryPills = signature;
    clear(box);
    box.setAttribute('aria-label', t('catalog_categories_label'));
    ['all'].concat(sections).forEach(function (kind) {
      var label = kind === 'all' ? t('catalog_filter_all') : t('catalog_section_' + kind);
      var pill = el('button', 'pill' + (kind === catalogCategory ? ' active' : ''), label);
      pill.type = 'button';
      pill.setAttribute('data-category', kind);
      pill.setAttribute('aria-pressed', kind === catalogCategory ? 'true' : 'false');
      pill.addEventListener('click', function () { setCatalogCategory(kind); });
      box.appendChild(pill);
    });
  }

  function setCatalogCategory(kind) {
    catalogCategory = kind;
    renderCategoryPills();
    renderCatalog(catalogItems);
  }

  // The chip that says how the catalogue stands: how many are connected and
  // how many are still waiting. It counts every connector, not the ones the
  // search happens to be showing.
  function catalogCounts() {
    var node = $('catalog-count');
    if (!node) return;
    var connected = 0;
    catalogItems.forEach(function (c) { if (c.status === 'connected') connected++; });
    node.textContent = t('catalog_count', String(connected), String(catalogItems.length - connected));
  }

  function setCatalogFilter(kind) {
    catalogFilter = kind;
    var pills = document.querySelectorAll('#catalog-filters .pill');
    for (var i = 0; i < pills.length; i++) {
      var on = pills[i].getAttribute('data-filter') === kind;
      pills[i].classList.toggle('active', on);
      pills[i].setAttribute('aria-pressed', on ? 'true' : 'false');
    }
    renderCatalog(catalogItems);
  }

  function rememberSettings(det) {
    // The catalogue is what the page opens with, so the settings start
    // folded. But a reload — a sync finishing, a write confirmed — must not
    // fold them again under the user's hands. Whatever was open stays open.
    var key = 'cl-settings-open';
    var wasOpen = false;
    try { wasOpen = sessionStorage.getItem(key) === '1'; } catch (e) { wasOpen = false; }
    if (wasOpen) det.open = true;
    det.addEventListener('toggle', function () {
      try { sessionStorage.setItem(key, det.open ? '1' : '0'); } catch (e) { /* private mode */ }
    });
  }

  function openSettings(connectorId) {
    // The settings live below the catalogue, collapsed. Opening one from a
    // tile means opening the disclosure too, or the scroll goes nowhere.
    var det = $('settings-details');
    if (det) det.open = true;
    if (!/^[a-z0-9_-]+$/i.test(String(connectorId))) return;
    var card = document.querySelector('[data-connector="' + connectorId + '"]');
    if (card && card.scrollIntoView) card.scrollIntoView({ block: 'center' });
  }

  function renderCatalog(list) {
    // The catalogue answers "what does this app do", which the settings
    // never did. Every tile carries the app's own line, its mark and the
    // way in.
    var box = $('catalog-list');
    if (!box) return;
    clear(box);
    catalogItems = list || [];
    renderCategoryPills();
    var query = String(($('catalog-search') && $('catalog-search').value) || '').trim().toLowerCase();
    var items = catalogItems.filter(function (c) {
      if (!catalogMatchesStatus(c, catalogFilter)) return false;
      if (!catalogMatchesCategory(c, catalogCategory)) return false;
      return catalogMatchesText(c, query);
    });
    catalogCounts();
    if (!items.length) {
      box.appendChild(el('p', 'hint', t('catalog_no_results')));
      return;
    }

    var order = CATALOG_SECTIONS;
    var groups = {};
    items.forEach(function (c) {
      var key = c.category || 'other';
      if (order.indexOf(key) < 0) key = 'other';
      if (!groups[key]) groups[key] = [];
      groups[key].push(c);
    });

    order.forEach(function (key) {
      var group = groups[key];
      if (!group || !group.length) return;
      var section = el('section', 'catalog-group');
      section.appendChild(el('h3', 'catalog-group-title', t('catalog_section_' + key)));
      var grid = el('div', 'catalog-grid');
      group.forEach(function (c) {
        var tile = el('div', 'app-card');
        // "data-app" and not "data-connector": the settings card below uses
        // data-connector, and one id with two meanings makes every selector
        // on this page ambiguous.
        tile.setAttribute('data-app', c.id);

        var mark = el('div', 'app-mark', (String(c.name || '?').charAt(0)).toUpperCase());
        if (c.brand) mark.style.setProperty('--brand', c.brand);
        tile.appendChild(mark);

        var info = el('div', 'app-info');
        var name = el('div', 'app-name');
        name.appendChild(el('span', null, c.name));
        if (c.status === 'connected') {
          var badge = el('span', 'badge connected', t('catalog_connected'));
          badge.setAttribute('data-testid', 'catalog-status');
          name.appendChild(badge);
        }
        info.appendChild(name);
        info.appendChild(el('div', 'app-desc',
          ES ? (c.description_es || c.description) : (c.description || c.description_es)));
        tile.appendChild(info);

        var action = el('div', 'app-action');
        if (c.status === 'connected') {
          action.appendChild(button(t('catalog_settings'), 'ghost small', function () {
            openSettings(c.id);
          }));
        } else {
          var plus = button('+', 'app-add', function () {
            var status = el('div', 'app-status');
            tile.appendChild(status);
            if (c.auth === 'token') {
              // A token connector has its own flow (its own endpoint, its own
              // details). Reuse it: a form that posts to the wrong route
              // looks like it works and does not.
              if (!window.CLToken || !window.CLToken.connectForm) {
                status.textContent = t('flow_failed', c.id);
                return;
              }
              var H = { el: el, button: button, api: api, t: t, load: load,
                        showError: showError, clear: clear, scopeList: scopeList, ES: ES };
              window.CLToken.connectForm(c, H).then(function (form) {
                status.appendChild(form);
              }).catch(function (e) {
                status.textContent = (e && e.message) ? e.message : String(e);
              });
              return;
            }
            if (!c.client_id_set) {
              openSettings(c.id);
              status.textContent = t('byok_needed');
              return;
            }
            startConnect(c, 'read', status);
          });
          plus.setAttribute('data-testid', 'catalog-connect');
          plus.setAttribute('aria-label', t('catalog_connect') + ': ' + c.name);
          action.appendChild(plus);
        }
        tile.appendChild(action);
        grid.appendChild(tile);
      });
      section.appendChild(grid);
      box.appendChild(section);
    });
  }

  function renderConnector(c) {
    if (c.auth === 'token' && window.CLToken) return window.CLToken.render(c, { el: el, button: button, api: api, t: t, load: load, showError: showError, clear: clear, scopeList: scopeList, ES: ES, syncHealth: syncHealth, lastSyncText: lastSyncText });
    var card = el('div', 'conn');
    card.setAttribute('data-connector', c.id);
    var head = el('div', 'row between');
    var title = el('div', 'row');
    title.appendChild(el('h3', null, c.name));
    var st = el('span', 'badge ' + (c.status === 'connected' ? 'connected' : (c.status === 'error' ? 'error' : '')), t('s_' + c.status));
    st.setAttribute('data-testid', 'status');
    title.appendChild(st);
    if (c.status === 'connected') {
      var p = el('span', 'badge' + (c.permission === 'write' ? ' write' : ''), t('perm_' + c.permission));
      p.setAttribute('data-testid', 'permission');
      title.appendChild(p);
    }
    head.appendChild(title);
    card.appendChild(head);
    if (c.account_label) card.appendChild(el('div', 'hint', t('account', c.account_label)));
    if (c.last_error) card.appendChild(el('div', 'hint', t('error', c.last_error)));
    // The last sync of this connector, when it has one (task #276): how it
    // ended and how many documents it brought.
    var syncRow = Object.prototype.hasOwnProperty.call(syncHealth, c.id) ? syncHealth[c.id] : null;
    if (syncRow) {
      var syncLine = el('div', 'hint sync-line', lastSyncText(syncRow));
      syncLine.setAttribute('data-testid', 'last-sync');
      card.appendChild(syncLine);
    }
    var credLine = credentialLine(c);
    if (credLine) card.appendChild(credLine);
    card.appendChild(scopeList(t('read_scopes'), c.read_scopes));
    if (c.write_scopes && c.write_scopes.length) card.appendChild(scopeList(t('write_scopes'), c.write_scopes));

    if (c.auth === 'oauth_pkce') {
      var form = el('div', 'row');
      var lab = el('label', 'hint', t('client_id'));
      var inp = el('input'); inp.type = 'text'; inp.value = c.client_id || ''; inp.autocomplete = 'off';
      inp.setAttribute('aria-label', t('client_id'));
      lab.appendChild(document.createElement('br')); lab.appendChild(inp);
      form.appendChild(lab);
      var sec = null;
      if (c.client_secret_required) {
        var lab2 = el('label', 'hint', t('client_secret'));
        sec = el('input'); sec.type = 'password'; sec.autocomplete = 'off';
        sec.setAttribute('aria-label', t('client_secret'));
        lab2.appendChild(document.createElement('br')); lab2.appendChild(sec);
        form.appendChild(lab2);
      }
      form.appendChild(button(t('save'), 'ghost small', function () {
        var body = { client_id: inp.value.trim() };
        if (sec && sec.value) body.client_secret = sec.value;
        api('/api/connectors/' + encodeURIComponent(c.id) + '/client', body).then(load).catch(function (e) { showError(e.message); });
      }));
      card.appendChild(form);
      if (!c.client_id_set) card.appendChild(el('div', 'hint', t('byok_needed')));
    }

    var actions = el('div', 'row');
    var statusNode = el('div', 'hint');
    statusNode.setAttribute('data-testid', 'flow');
    if (c.status !== 'connected') {
      var b1 = button(t('connect_read'), 'small', function () { startConnect(c, 'read', statusNode); });
      b1.disabled = !c.client_id_set;
      actions.appendChild(b1);
      if (c.write_scopes && c.write_scopes.length) {
        var b2 = button(t('connect_write'), 'ghost small', function () { startConnect(c, 'write', statusNode); });
        b2.disabled = !c.client_id_set;
        actions.appendChild(b2);
      }
      if (c.token_auth) {
        // The personal token is offered next to the OAuth flow. It is NOT
        // disabled by the missing client ID: a personal token needs no OAuth
        // app, and requiring one would defeat the point.
        var bt = button(t('token_connect'), 'ghost small', function () {
          var tokenBox = startTokenConnect(c, statusNode);
          clear(statusNode);
          statusNode.appendChild(tokenBox);
        });
        bt.setAttribute('data-testid', 'token-connect');
        actions.appendChild(bt);
      }
    } else {
      if (c.permission === 'write') {
        actions.appendChild(button(t('make_read'), 'ghost small', function () {
          api('/api/connectors/' + encodeURIComponent(c.id) + '/permission', { permission: 'read' }).then(load).catch(function (e) { showError(e.message); });
        }));
      } else if (c.write_scopes && c.write_scopes.length) {
        actions.appendChild(button(t('connect_write'), 'ghost small', function () { startConnect(c, 'write', statusNode); }));
      }
      actions.appendChild(button(t('disconnect'), 'danger small', async function () {
        if (!await confirmAction(t('confirm_disconnect', c.name), { confirm: t('dlg_confirm'), cancel: t('dlg_cancel') })) return;
        api('/api/connectors/' + encodeURIComponent(c.id) + '/disconnect', {}).then(load).catch(function (e) { showError(e.message); });
      }));
    }
    card.appendChild(actions);
    card.appendChild(statusNode);
    return card;
  }

  function renderPending(list) {
    var ul = $('pending-list'); clear(ul);
    $('pending-count').textContent = String(list.length);
    $('pending-empty').hidden = list.length > 0;
    list.forEach(function (a) {
      var li = el('li');
      li.setAttribute('data-action-id', String(a.id));
      li.appendChild(el('div', null, a.summary));
      li.appendChild(el('div', 'hint mono', a.connector_id + ' · ' + a.action + ' · ' + t('asked_by', trustWho(a)) + ' · ' + t('expires', fmtTime(a.expires_at))));
      li.appendChild(el('pre', 'payload mono', JSON.stringify(a.payload, null, 2)));
      li.appendChild(el('div', 'hint mono', 'sha256 ' + String(a.payload_hash).slice(0, 16) + '…'));
      var row = el('div', 'row');
      row.appendChild(button(t('confirm'), 'ok small', function () {
        api('/api/connectors/actions/' + a.id + '/confirm', { payload_hash: a.payload_hash }).then(load).catch(function (e) { showError(e.message); load(); });
      }));
      row.appendChild(button(t('reject'), 'ghost small', function () {
        api('/api/connectors/actions/' + a.id + '/reject', {}).then(load).catch(function (e) { showError(e.message); });
      }));
      li.appendChild(row);
      ul.appendChild(li);
    });
  }

  // What goes alone (plan step 6): the writes approved three times in a row,
  // the ones the person let go alone, and the switch for all of it.
  function trustWho(r) {
    if (!r.requested_by) return t('trust_owner');
    if (r.seat_name) return r.seat_role ? t('trust_seat_named', r.seat_name, r.seat_role) : r.seat_name;
    return t('trust_seat', r.requested_by);
  }
  function renderTrust(data) {
    var ul = $('trust-list'); clear(ul);
    var box = $('trust-paused');
    box.checked = !!data.paused;
    box.onchange = function () {
      api('/api/connectors/trust/pause', { paused: box.checked }).then(load).catch(function (e) { showError(e.message); load(); });
    };
    var items = (data.items || []).filter(function (r) { return r.eligible || r.auto; });
    $('trust-empty').hidden = items.length > 0;
    items.forEach(function (r) {
      var li = el('li');
      li.setAttribute('data-trust', r.connector_id + '/' + r.action + '/' + r.requested_by);
      li.appendChild(el('div', null, r.connector_id + ' · ' + r.action + ' · ' + trustWho(r)));
      li.appendChild(el('div', 'hint', t('trust_streak', r.streak) +
        (r.auto ? ' · ' + t(data.paused ? 'trust_alone_paused' : 'trust_alone') : '')));
      var key = { requested_by: r.requested_by || null, connector_id: r.connector_id, action: r.action };
      var row = el('div', 'row');
      if (r.auto) {
        row.appendChild(button(t('trust_ask_again'), 'ghost small', function () {
          api('/api/connectors/trust', Object.assign({ auto: false }, key)).then(load).catch(function (e) { showError(e.message); });
        }));
      } else {
        row.appendChild(button(t('trust_go_alone'), 'ok small', async function () {
          if (!await confirmAction(t('trust_confirm', r.connector_id + ' · ' + r.action),
                                   { confirm: t('dlg_confirm'), cancel: t('dlg_cancel') })) return;
          api('/api/connectors/trust', Object.assign({ auto: true }, key)).then(load).catch(function (e) { showError(e.message); });
        }));
      }
      li.appendChild(row);
      ul.appendChild(li);
    });
  }

  function renderAudit(events) {
    var tb = $('audit-body'); clear(tb);
    events.forEach(function (ev) {
      var tr = el('tr');
      tr.appendChild(el('td', null, fmtTime(ev.ts)));
      tr.appendChild(el('td', 'mono', ev.connector_id));
      tr.appendChild(el('td', 'mono', ev.event));
      tr.appendChild(el('td', 'mono', JSON.stringify(ev.detail)));
      tb.appendChild(tr);
    });
  }


  // ── MCP servers ────────────────────────────────────────────────────────
  function mcpUrl(name, tail) { return '/api/connectors/mcp/servers/' + encodeURIComponent(name) + (tail || ''); }

  function renderMcpServer(sv) {
    var card = el('div', 'conn');
    card.setAttribute('data-mcp', sv.name);
    var head = el('div', 'row');
    head.appendChild(el('h3', null, sv.name));
    var st = el('span', 'badge ' + (sv.status === 'connected' ? 'connected' : (sv.status === 'error' ? 'error' : '')), t('s_' + (sv.status || 'error')));
    st.setAttribute('data-testid', 'mcp-status');
    head.appendChild(st);
    var perm = el('span', 'badge' + (sv.permission === 'write' ? ' write' : ''), t('perm_' + (sv.permission || 'read')));
    perm.setAttribute('data-testid', 'mcp-permission');
    head.appendChild(perm);
    card.appendChild(head);
    card.appendChild(el('div', 'hint mono', sv.transport === 'http' ? sv.url : (sv.command || []).join(' ')));
    if (sv.server_label) card.appendChild(el('div', 'hint', sv.server_label));
    if (sv.last_error) card.appendChild(el('div', 'hint', t('error', sv.last_error)));
    if (sv.legacy_env) card.appendChild(el('div', 'hint', t('mcp_legacy')));
    var secrets = el('div', 'scopes');
    (sv.secret_vars || []).forEach(function (v) {
      secrets.appendChild(el('span', 'badge mono' + (v.set ? '' : ' error'), v.name + ' · ' + t(v.set ? 'mcp_secret_set' : 'mcp_secret_missing')));
    });
    if (sv.token_set) secrets.appendChild(el('span', 'badge mono', t('mcp_token_set')));
    card.appendChild(secrets);

    if (sv.tools && sv.tools.length) {
      var tbl = el('table', 'table');
      var tb = el('tbody');
      sv.tools.forEach(function (tool) {
        var tr = el('tr');
        tr.setAttribute('data-tool', tool.name);
        var c1 = el('td', 'mono', tool.name);
        if (tool.changed) { c1.appendChild(document.createTextNode(' ')); c1.appendChild(el('span', 'badge warn', t('mcp_changed'))); }
        tr.appendChild(c1);
        tr.appendChild(el('td', null, tool.description));
        var kb = el('td'); kb.appendChild(el('span', 'badge' + (tool.kind === 'write' ? ' write' : ''), tool.kind ? t('k_' + tool.kind) : t('m_disabled')));
        tr.appendChild(kb);
        var sel = el('select');
        sel.setAttribute('aria-label', tool.name);
        ['auto', 'read', 'write', 'disabled'].forEach(function (m) {
          var o = el('option', null, t('m_' + m)); o.value = m; if (m === tool.mode) o.selected = true; sel.appendChild(o);
        });
        sel.addEventListener('change', function () {
          api(mcpUrl(sv.name, '/tools/' + encodeURIComponent(tool.name) + '/mode'), { mode: sel.value }).then(load).catch(function (e) { showError(e.message); });
        });
        var c4 = el('td'); c4.appendChild(sel); tr.appendChild(c4);
        tb.appendChild(tr);
      });
      tbl.appendChild(tb);
      card.appendChild(el('div', 'hint', t('mcp_tools')));
      card.appendChild(tbl);
    }
    var row = el('div', 'row');
    row.appendChild(button(t('mcp_refresh'), 'small', function () {
      api(mcpUrl(sv.name, '/refresh'), {}).then(load).catch(function (e) { showError(e.message); load(); });
    }));
    row.appendChild(button(sv.permission === 'write' ? t('mcp_read_only') : t('mcp_allow_write'), 'ghost small', function () {
      api(mcpUrl(sv.name, '/permission'), { permission: sv.permission === 'write' ? 'read' : 'write' }).then(load).catch(function (e) { showError(e.message); });
    }));
    row.appendChild(button(t('mcp_remove'), 'danger small', async function () {
      if (!await confirmAction(t('mcp_confirm_remove', sv.name), { confirm: t('dlg_confirm'), cancel: t('dlg_cancel') })) return;
      api(mcpUrl(sv.name, '/remove'), {}).then(load).catch(function (e) { showError(e.message); });
    }));
    card.appendChild(row);
    return card;
  }

  function renderMcp(data) {
    var list = $('mcp-list'); clear(list);
    if (!data.servers.length) list.appendChild(el('p', 'hint', t('mcp_none')));
    data.servers.forEach(function (sv) { list.appendChild(renderMcpServer(sv)); });
  }

  function parseEnv(text) {
    var out = {};
    String(text || '').split('\n').forEach(function (line) {
      var i = line.indexOf('=');
      if (i > 0) out[line.slice(0, i).trim()] = line.slice(i + 1);
    });
    return out;
  }

  function syncTransport() {
    var http = $('mcp-transport').value === 'http';
    $('mcp-command-row').hidden = http; $('mcp-env-row').hidden = http; $('mcp-secret-row').hidden = http;
    $('mcp-url-row').hidden = !http; $('mcp-token-row').hidden = !http;
  }

  function saveMcp() {
    showError('');
    var body = { name: $('mcp-name').value.trim(), transport: $('mcp-transport').value };
    if (body.transport === 'http') {
      body.url = $('mcp-url').value.trim();
      if ($('mcp-token').value) body.token = $('mcp-token').value;
    } else {
      body.command = $('mcp-command').value;
      body.env = parseEnv($('mcp-env').value);
      var sn = $('mcp-secret-name').value.trim();
      if (sn && $('mcp-secret-value').value) { body.secret_env = {}; body.secret_env[sn] = $('mcp-secret-value').value; }
    }
    api('/api/connectors/mcp/servers', body).then(function () {
      $('mcp-secret-value').value = ''; $('mcp-token').value = '';
      load();
    }).catch(function (e) { showError(e.message); });
  }

  // ── the curated catalogue of MCP servers ────────────────────────────────
  // A hundred and twenty-six servers that people actually install, in six sections. The
  // list comes from the server (it is written in the code of the app), and
  // the page only draws it: the name, what it is for, the command that
  // starts it and the way in — one click to copy the JSON of the server.
  var mcpCatalogItems = [];
  // The section the pills have narrowed the catalogue down to. "all" is
  // the one before any pill is pressed, and "installed" is the one that
  // shows only the servers the person added to ConductLoop.
  var mcpCatalogCategory = 'all';

  function mcpCatalogText(s) {
    return [(s.name || ''), (s.id || ''), (s.category || ''), (s.command || ''),
            (s.description_en || ''), (s.description_es || '')]
      .join(' ').toLowerCase();
  }

  // The search box of the page is the one of the apps, and it filters this
  // list too: one box, one word, both catalogues.
  function mcpCatalogQuery() {
    return String(($('catalog-search') && $('catalog-search').value) || '').trim().toLowerCase();
  }

  function mcpCatalogMatches(s, query) {
    if (mcpCatalogCategory === 'installed') {
      // The pill of the installed ones: only the servers that are really
      // in the local configuration of ConductLoop.
      if (!s.installed) return false;
    } else if (mcpCatalogCategory !== 'all' && String(s.category || '') !== mcpCatalogCategory) return false;
    if (!query) return true;
    return mcpCatalogText(s).indexOf(query) >= 0;
  }

  // The name of a pill: the sections have their own word, and the two
  // pills that are not sections ("all" and "installed") have theirs.
  function mcpCatalogPillLabel(kind) {
    if (kind === 'all') return t('mcp_filter_all');
    if (kind === 'installed') return t('mcp_filter_installed');
    return t('mcp_category_' + kind);
  }

  // The pills of the sections: one click and the list shows one section
  // (the same way the catalogue of the apps does it). Beside them there
  // is the pill of the installed ones: the servers the person added to
  // ConductLoop are the ones they look for again.
  function renderMcpCategoryPills() {
    var box = $('mcp-catalog-categories');
    if (!box) return;
    clear(box);
    var seen = [];
    var installed = 0;
    mcpCatalogItems.forEach(function (s) {
      var cat = String(s.category || 'all');
      if (seen.indexOf(cat) < 0) seen.push(cat);
      if (s.installed) installed += 1;
    });
    // The pill of the installed ones is only there when there is
    // something to show, and the section it was showing is gone with
    // the last server it had.
    if (mcpCatalogCategory === 'installed' && !installed) mcpCatalogCategory = 'all';
    var kinds = ['all'];
    if (installed) kinds.push('installed');
    kinds = kinds.concat(seen);
    kinds.forEach(function (kind) {
      var label = mcpCatalogPillLabel(kind);
      var pill = el('button', 'pill' + (kind === mcpCatalogCategory ? ' active' : ''), label);
      pill.type = 'button';
      pill.setAttribute('data-category', kind);
      pill.setAttribute('aria-pressed', kind === mcpCatalogCategory ? 'true' : 'false');
      pill.setAttribute('data-testid', 'mcp-catalog-filter-' + kind);
      pill.addEventListener('click', function () { setMcpCatalogCategory(kind); });
      box.appendChild(pill);
    });
  }

  function setMcpCatalogCategory(kind) {
    mcpCatalogCategory = kind;
    renderMcpCategoryPills();
    renderMcpCatalog(mcpCatalogItems);
  }

  // What starts the server: the command of the hosted ones is their
  // address, because that is how they are reached.
  function mcpCommandLine(s) {
    if (s.transport === 'http' && s.url) return String(s.url);
    return [s.command || ''].concat(s.args || []).join(' ');
  }

  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(text);
    }
    // A WebView without the async clipboard still copies: a hidden field
    // and the old command.
    var area = document.createElement('textarea');
    area.value = text;
    area.className = 'copy-buffer';
    area.setAttribute('readonly', 'readonly');
    document.body.appendChild(area);
    area.select();
    var ok = false;
    try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
    if (area.parentNode) area.parentNode.removeChild(area);
    if (ok) return Promise.resolve();
    return Promise.reject(new Error('no clipboard'));
  }

  // The message the person sees: the copy worked, or it did not.
  function toast(message, kind) {
    if (typeof window.notify === 'function') { window.notify(message, kind); return; }
    var root = document.getElementById('toast-root');
    if (!root) {
      root = document.createElement('div');
      root.id = 'toast-root';
      document.body.appendChild(root);
    }
    var node = el('div', 'toast' + (kind ? ' ' + kind : ''), message);
    root.appendChild(node);
    setTimeout(function () { if (node.parentNode) node.parentNode.removeChild(node); }, 4000);
  }

  function copyMcpJson(s) {
    var text = String(s.mcp_json || '');
    if (!text) { toast(t('mcp_catalog_copy_failed'), 'error'); return; }
    copyText(text).then(function () {
      toast(t('mcp_catalog_copied', s.name));
    }).catch(function () {
      toast(t('mcp_catalog_copy_failed'), 'error');
    });
  }

  // The other way in: the form of the app, filled with the server. The
  // secret is not filled (there is none here): the person types it, and it
  // goes to the keychain.
  function useMcpServer(s) {
    var det = $('mcp-add');
    if (det) det.open = true;
    var name = $('mcp-name');
    if (name) name.value = String(s.id || '');
    var transport = $('mcp-transport');
    if (transport) transport.value = s.transport === 'http' ? 'http' : 'stdio';
    syncTransport();
    var cmd = $('mcp-command');
    if (cmd) cmd.value = [s.command || ''].concat(s.args || []).join(' ');
    var url = $('mcp-url');
    if (url) url.value = String(s.url || '');
    var env = $('mcp-env');
    if (env) {
      var lines = [];
      Object.keys(s.env || {}).forEach(function (k) { lines.push(k + '=' + s.env[k]); });
      env.value = lines.join('\n');
    }
    var secretNames = Object.keys(s.secret_env || {});
    var secret = $('mcp-secret-name');
    if (secret) secret.value = secretNames.length ? secretNames[0] : '';
    var card = $('mcp-card');
    if (card && card.scrollIntoView) card.scrollIntoView({ block: 'center' });
    toast(t('mcp_catalog_used', s.name));
  }

  function renderMcpCatalog(list) {
    var box = $('mcp-catalog-list');
    if (!box) return;
    clear(box);
    mcpCatalogItems = list || [];
    renderMcpCategoryPills();
    var query = mcpCatalogQuery();
    var items = mcpCatalogItems.filter(function (s) { return mcpCatalogMatches(s, query); });
    var count = $('mcp-catalog-count');
    if (count) count.textContent = t('mcp_catalog_servers', String(items.length));
    if (!items.length) {
      box.appendChild(el('p', 'hint', t('mcp_catalog_empty')));
      return;
    }
    // The sections, in the order of the catalogue: the tiles of a section
    // stay together, and the pills pick one of them.
    var groups = [];
    items.forEach(function (s) {
      var cat = String(s.category || '');
      var found = null;
      for (var i = 0; i < groups.length; i++) {
        if (groups[i].cat === cat) { found = groups[i]; break; }
      }
      if (!found) { found = { cat: cat, items: [] }; groups.push(found); }
      found.items.push(s);
    });
    groups.forEach(function (group) {
      var section = el('section', 'catalog-group');
      section.setAttribute('data-mcp-group', group.cat);
      section.appendChild(el('h3', 'catalog-group-title', t('mcp_category_' + group.cat)));
      var grid = el('div', 'catalog-grid');
      group.items.forEach(function (s) { grid.appendChild(mcpCatalogTile(s)); });
      section.appendChild(grid);
      box.appendChild(section);
    });
  }

  // One tile of the catalogue: the mark, the name, what the server is for,
  // the command that starts it and the ways in.
  function mcpCatalogTile(s) {
    var tile = el('div', 'app-card');
    tile.setAttribute('data-mcp-catalog', String(s.id || ''));

    var mark = el('div', 'app-mark', (String(s.name || '?').charAt(0)).toUpperCase());
    tile.appendChild(mark);

    var info = el('div', 'app-info');
    var name = el('div', 'app-name');
    name.appendChild(el('span', null, s.name));
    name.appendChild(el('span', 'badge', t('mcp_category_' + s.category)));
    // The server that is already in the local configuration says so: a
    // tile that still offers to add it makes the person think it failed.
    if (s.installed) {
      var added = el('span', 'badge connected', t('mcp_catalog_added'));
      added.setAttribute('data-testid', 'mcp-catalog-added');
      name.appendChild(added);
    }
    info.appendChild(name);
    info.appendChild(el('div', 'app-desc',
      ES ? (s.description_es || s.description_en) : (s.description_en || s.description_es)));
    info.appendChild(el('div', 'hint mono', mcpCommandLine(s)));
    var docs = String(s.docs_url || '');
    if (/^https:\/\//i.test(docs)) {
      var link = el('a', 'link', t('mcp_catalog_docs'));
      link.href = docs;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      link.setAttribute('data-testid', 'mcp-catalog-docs');
      info.appendChild(link);
    }
    tile.appendChild(info);

    var action = el('div', 'app-action');
    var row = el('div', 'row');
    if (s.installed) {
      // The server is already in the local configuration: the button of
      // the tile is the one that takes it away.
      var remove = button(t('mcp_catalog_remove'), 'danger small', function () { uninstallMcpServer(s, remove); });
      remove.setAttribute('data-testid', 'mcp-catalog-remove');
      row.appendChild(remove);
    } else {
      var add = button(t('mcp_catalog_add'), 'small', function () { installMcpServer(s, add); });
      add.setAttribute('data-testid', 'mcp-catalog-add');
      row.appendChild(add);
    }
    var copy = button(t('mcp_catalog_copy'), 'ghost small', function () { copyMcpJson(s); });
    copy.setAttribute('data-testid', 'mcp-catalog-copy');
    row.appendChild(copy);
    var use = button(t('mcp_catalog_use'), 'ghost small', function () { useMcpServer(s); });
    use.setAttribute('data-testid', 'mcp-catalog-use');
    row.appendChild(use);
    action.appendChild(row);
    tile.appendChild(action);
    return tile;
  }

  // One click and the server is in the local MCP configuration: the same
  // store the form of the page writes, so the card of the server shows it
  // right away. The secrets are not written: the page says which ones are
  // still missing and the person types them (they go to the keychain).
  function installMcpServer(s, btn) {
    showError('');
    if (btn) btn.disabled = true;
    api('/api/connectors/mcp-catalog/install', { id: String(s.id || '') }).then(function (r) {
      toast(r.already_installed ? t('mcp_catalog_updated', s.name)
                                : t('mcp_catalog_installed', s.name));
      var needs = r.needs_secrets || [];
      if (needs.length) toast(t('mcp_catalog_needs', s.name, needs.join(', ')));
      load();
    }).catch(function (e) {
      toast(t('mcp_catalog_install_failed', e.message), 'error');
      if (btn) btn.disabled = false;
    });
  }

  // The other half of the one click: the server that was added with one
  // click is taken away with one click too. Its secrets leave the
  // keychain with it and the page says what happened.
  function uninstallMcpServer(s, btn) {
    showError('');
    if (btn) btn.disabled = true;
    api('/api/connectors/mcp-catalog/uninstall', { id: String(s.id || '') }).then(function (r) {
      toast(r.was_installed ? t('mcp_catalog_removed', s.name)
                            : t('mcp_catalog_not_installed', s.name));
      load();
    }).catch(function (e) {
      toast(t('mcp_catalog_uninstall_failed', e.message), 'error');
      if (btn) btn.disabled = false;
    });
  }

  // ── The health of the connections ────────────────────────────────────────
  // What the page opens with: how many connectors are connected, how many
  // MCP servers are installed, how many integrations there are in all — and
  // one button that syncs every connected connector, one after the other.
  var health = { connectors: [], servers: [], catalog: [], syncable: {}, alerts: [] };

  // The numbers of the strip. The connectors are the ones the API returns;
  // the MCP servers are the ones in the local configuration; the catalogue is
  // the curated list of servers that can be installed with one click.
  function healthCounts() {
    var native = 0, token = 0, connected = 0, connectedNative = 0, connectedToken = 0;
    health.connectors.forEach(function (c) {
      var isToken = c.auth === 'token';
      if (isToken) token++; else native++;
      if (c.status === 'connected') {
        connected++;
        if (isToken) connectedToken++; else connectedNative++;
      }
    });
    var catalogueIds = {};
    health.catalog.forEach(function (s) { catalogueIds[String(s.id || '')] = true; });
    // A server that is installed but is not in the catalogue is still an
    // integration the person added by hand: it counts too.
    var extra = 0;
    health.servers.forEach(function (sv) {
      if (!Object.prototype.hasOwnProperty.call(catalogueIds, String(sv.name || ''))) extra++;
    });
    var mcpAvailable = health.catalog.length + extra;
    return {
      native: native, token: token,
      connected: connected, connectedNative: connectedNative, connectedToken: connectedToken,
      mcpInstalled: health.servers.length,
      mcpCatalog: health.catalog.length,
      mcpAvailable: mcpAvailable,
      total: native + token + mcpAvailable
    };
  }

  function renderHealth() {
    var n = healthCounts();
    var set = function (id, value) { var node = $(id); if (node) node.textContent = String(value); };
    set('health-connected-count', n.connected);
    set('health-mcp-count', n.mcpInstalled);
    set('health-total-count', n.total);
    var cd = $('health-connected-detail');
    if (cd) cd.textContent = t('health_connected_detail', String(n.connectedNative), String(n.connectedToken));
    var md = $('health-mcp-detail');
    if (md) md.textContent = t('health_mcp_detail', String(n.mcpCatalog));
    var td = $('health-total-detail');
    if (td) td.textContent = t('health_total_detail', String(n.native), String(n.token), String(n.mcpAvailable));
  }

  // ── The health of the syncs (task #276) ─────────────────────────────────
  // The last sync of every connector that has one, and the connectors whose
  // token no longer works. The banner says the second thing (it is the one
  // the person has to act on); the card of a connector says the first one.
  var syncHealth = {};

  function syncStatusWord(status) {
    if (status === 'auth_error') return t('sync_status_auth_error');
    if (status === 'error') return t('sync_status_error');
    return t('sync_status_ok');
  }

  // The line of a card: how the last sync ended, how many documents it
  // brought and when it was.
  function lastSyncText(row) {
    if (!row) return t('last_sync_never');
    var parts = [syncStatusWord(row.status)];
    if (row.status === 'ok') parts.push(t('last_sync_docs', String(row.docs_count || 0)));
    if (row.synced_at) parts.push(fmtTime(row.synced_at));
    return t('last_sync_line', parts.join(' · '));
  }

  // The banner: the connectors whose token expired or was revoked. It is
  // hidden when there is none, so the page does not shout at a person
  // whose connectors are all fine.
  function renderHealthAlerts() {
    var box = $('health-alerts');
    if (!box) return;
    clear(box);
    var alerts = health.alerts || [];
    if (!alerts.length) { box.hidden = true; return; }
    box.hidden = false;
    box.appendChild(el('div', 'alert-title', t('health_alerts_title')));
    alerts.forEach(function (a) {
      var slug = String(a.slug || '');
      var line = el('div', 'alert-line');
      line.appendChild(el('strong', null, slug));
      line.appendChild(document.createTextNode(' — ' + t('health_alert_token_expired', slug)));
      if (a.synced_at) {
        line.appendChild(el('span', 'alert-when', ' (' + t('health_alert_last_sync', fmtTime(a.synced_at)) + ')'));
      }
      box.appendChild(line);
    });
  }

  // One click and every connected connector is synced, one after the other:
  // a sync at the same time would fight over the same vault, so they go one
  // by one, and the strip says how far it has got.
  var syncing = false;
  function syncAll() {
    if (syncing) return;
    var btn = $('sync-all');
    var status = $('sync-all-status');
    // Only the connectors that are connected and that can ingest into the
    // vault: the API says which ones those are.
    var connected = health.connectors.filter(function (c) { return c.status === 'connected'; });
    var targets = connected.filter(function (c) {
      return Object.prototype.hasOwnProperty.call(health.syncable, c.id);
    });
    if (!targets.length) {
      // Nothing to sync: say so instead of pretending to work.
      var none = connected.length ? t('sync_all_not_syncable') : t('sync_all_none');
      if (status) status.textContent = none;
      toast(none);
      return;
    }
    syncing = true;
    if (btn) btn.disabled = true;
    var done = 0, failed = [];
    var index = 0;
    function next() {
      if (index >= targets.length) { finish(); return; }
      var c = targets[index];
      if (status) status.textContent = t('sync_all_running', String(index + 1), String(targets.length));
      api('/api/connectors-sync/' + encodeURIComponent(c.id), {}).then(function () {
        done++;
      }).catch(function (e) {
        failed.push(c.name || c.id);
      }).then(function () { index++; next(); });
    }
    function finish() {
      syncing = false;
      if (btn) btn.disabled = false;
      var message;
      if (failed.length) {
        message = t('sync_all_partial', String(done), String(targets.length), failed.join(', '));
        if (status) status.textContent = message;
        toast(message, 'error');
      } else {
        message = t('sync_all_done', String(done), String(targets.length));
        if (status) status.textContent = message;
        toast(message);
      }
    }
    next();
  }

  // ── The auto-sync of the connectors (task #291) ─────────────────────────
  // How often the connected connectors sync themselves, without the person
  // pressing anything. The schedule lives in the local database: the page
  // reads it, writes it, and says what it did in a toast.
  var autoSyncCadence = 'off';

  function scheduleApi(path, body) {
    var opts = { credentials: 'same-origin', headers: { 'Accept': 'application/json' } };
    if (body !== undefined) {
      opts.method = 'PATCH';
      opts.headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(body);
    }
    return fetch(path, opts).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) {
        if (!r.ok || j.ok === false) throw new Error((j && (j.message || j.error)) || ('HTTP ' + r.status));
        return j;
      });
    });
  }

  function renderAutoSync(config) {
    var sel = $('auto-sync-cadence');
    // A schedule that could not be read says nothing: the select keeps
    // what it had (and a fresh page shows the first cadence, which is
    // the one of a fresh installation: off).
    if (!config || !config.cadence) return;
    var cadence = String(config.cadence);
    autoSyncCadence = cadence;
    if (sel) sel.value = cadence;
  }

  function saveAutoSync(cadence) {
    var sel = $('auto-sync-cadence');
    var label = '';
    if (sel && sel.selectedIndex >= 0 && sel.options[sel.selectedIndex]) {
      label = sel.options[sel.selectedIndex].textContent || '';
    }
    scheduleApi('/api/connectors/schedule', { cadence: cadence }).then(function (r) {
      renderAutoSync(r);
      toast(t('auto_sync_saved', label));
    }).catch(function (e) {
      // The old value goes back: the page must not say what did not happen.
      if (sel) sel.value = autoSyncCadence;
      toast(t('auto_sync_failed', e.message), 'error');
    });
  }

  function load() {
    return Promise.all([
      api('/api/connectors'), api('/api/connectors/actions?status=pending'), api('/api/connectors/audit?limit=50'),
      api('/api/connectors/mcp'),
      // The catalogue of MCP servers is a list of a hundred and twenty-six: if it cannot
      // be read, the page shows the rest and keeps working.
      api('/api/connectors/mcp-catalog').catch(function () { return { catalog: [] }; }),
      // The connectors that can ingest into the vault: the "sync all" button
      // only syncs those, and a list that cannot be read is an empty one.
      api('/api/connectors-sync').catch(function () { return { connectors: [] }; }),
      // The health of the syncs (task #276): the last sync of every
      // connector and the tokens that no longer work. A health that cannot
      // be read is an empty one: the page shows no banner and keeps working.
      api('/api/connectors/health').catch(function () { return { summary: {}, connectors: [], alerts: [] }; }),
      // The schedule of the automatic sync (task #291): the select of the
      // strip shows the cadence the person chose. A schedule that cannot be
      // read is a schedule that is off.
      api('/api/connectors/schedule').catch(function () { return {}; }),
      // What goes alone (plan step 6): a list that cannot be read is an empty
      // one, and the switch for all of it shows off.
      api('/api/connectors/trust').catch(function () { return { items: [], paused: false }; })
    ]).then(function (res) {
      renderMcp(res[3]);
      renderMcpCatalog(res[4].catalog || []);
      var data = res[0];
      $('keychain-warning').hidden = !!data.keychain;
      var lh = $('legacy-hint');
      lh.hidden = !data.legacy_token_connections;
      lh.textContent = t('legacy', data.legacy_token_connections || 0);
      // The health of the syncs comes before the cards: the card of a
      // connector says how its last sync ended.
      health.alerts = res[6].alerts || [];
      syncHealth = {};
      (res[6].connectors || []).forEach(function (row) { syncHealth[row.slug] = row; });
      var list = $('connectors-list'); clear(list);
      $('connectors-empty').hidden = data.connectors.length > 0;
      data.connectors.forEach(function (c) { list.appendChild(renderConnector(c)); });
      renderCatalog(data.connectors);
      renderPending(res[1].actions || []);
      renderTrust(res[8] || { items: [], paused: false });
      renderAudit(res[2].events || []);
      // The strip of the health of the connections: what is connected, what is
      // installed, how much there is in all.
      health.connectors = data.connectors || [];
      health.servers = res[3].servers || [];
      health.catalog = res[4].catalog || [];
      health.syncable = {};
      (res[5].connectors || []).forEach(function (id) { health.syncable[id] = true; });
      renderAutoSync(res[7]);
      renderHealth();
      renderHealthAlerts();
      focusConnector(deepLinkConnector());
    }).catch(function (e) { showError(e.message); });
  }

  // The deep link of the ⌘K palette (task #278): the page is opened with
  // ?connector=<id>, and the tile of that app is brought to the eye
  // instead of leaving the person at the top of a long catalogue.
  function deepLinkConnector() {
    try {
      var params = new URLSearchParams(window.location.search || '');
      var id = String(params.get('connector') || '').trim();
      return /^[a-z0-9_-]+$/i.test(id) ? id : '';
    } catch (e) {
      return '';
    }
  }

  function focusConnector(id) {
    if (!id) return;
    var box = $('catalog-search');
    if (box) box.value = id;
    renderCatalog(catalogItems);
    var tile = document.querySelector('[data-app="' + id + '"]');
    if (tile && tile.scrollIntoView) tile.scrollIntoView({ block: 'center' });
  }

  // The words arrive over the network: the page paints when they are here,
  // and it paints again when the person changes the language.
  var paintedLocale = null;
  function paint() {
    var loc = locale();
    var changed = loc !== paintedLocale;
    paintedLocale = loc;
    pickLocale();
    applyStatic();
    // The strip says its numbers in the language of the app.
    renderHealth();
    // The banner of the expired tokens says it in the language of the app.
    renderHealthAlerts();
    if (changed) load();
  }

  document.addEventListener('DOMContentLoaded', function () {
    $('audit-refresh').addEventListener('click', load);
    // The strip's button: one click and every connected connector is synced.
    var syncAllBtn = $('sync-all');
    if (syncAllBtn) syncAllBtn.addEventListener('click', syncAll);
    // The auto-sync (task #291): the cadence of the automatic sync of the
    // connected connectors. One change, one answer from the server, one
    // toast that says what was saved.
    var autoSyncSel = $('auto-sync-cadence');
    if (autoSyncSel) autoSyncSel.addEventListener('change', function () {
      saveAutoSync(this.value);
    });
    $('catalog-search').addEventListener('input', function () {
      // One search box for the two catalogues: the apps and the MCP servers.
      renderCatalog(catalogItems);
      renderMcpCatalog(mcpCatalogItems);
    });
    // The pills: one click, and the catalogue shows only what was asked for.
    var pills = document.querySelectorAll('#catalog-filters .pill');
    for (var p = 0; p < pills.length; p++) {
      (function (pill) {
        pill.addEventListener('click', function () {
          setCatalogFilter(pill.getAttribute('data-filter') || 'all');
        });
      })(pills[p]);
    }
    var det = $('settings-details');
    if (det) rememberSettings(det);
    $('mcp-transport').addEventListener('change', syncTransport);
    $('mcp-save').addEventListener('click', saveMcp);
    syncTransport();
    if (window._i18n && window._i18n.ready) {
      window._i18n.ready().then(paint);
      if (window._i18n.onLocaleChange) {
        window._i18n.onLocaleChange(function () {
          // i18n.js repaints the page right after this: wait for it.
          Promise.resolve().then(paint);
        });
      }
    } else {
      paint();
    }
    // The picker of the app tells the page that it changed the language.
    window.addEventListener('localechange', paint);
  });
})();
