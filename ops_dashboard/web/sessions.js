// Multi-agent sessions page (PR 8). Talks only to the /api/sessions API (#23).
//
// Security rules for this file (enforced by tests/test_sessions_ui_static.py):
//   * Everything coming from the server (paths, model output, messages, diffs,
//     events, errors) is untrusted: it is only ever written with textContent /
//     createTextNode / setAttribute on inert attributes. No innerHTML,
//     outerHTML, insertAdjacentHTML, document.write, eval or string handlers.
//   * Only key_ref (a keychain item name) is ever shown or sent, never a key.
// Language: same rule as provider-errors.js / the BYOK banner (#15/#16):
// the app's language — the one the person chose, which the app keeps in its
// configuration. The browser's language is only the fallback.
(function () {
  'use strict';

  var ES = false;
  var L = {
    en: {
      title: 'Agent sessions',
      subtitle: 'Parallel coding sessions on their own worktrees. Nothing is merged or pushed automatically.',
      nav_home: 'Dashboard', nav_ai: 'Connect AI', nav_runs: 'Runs',
      repos: 'Marked repositories', repo_path_ph: '/path/to/repo', mark: 'Mark', unmark: 'Unmark',
      no_repos: 'No repository marked yet.', enabled: 'enabled', disabled: 'disabled',
      prices: 'Prices per model (EUR / 1M tokens)', provider: 'Provider', model: 'Model',
      price_in: 'In', price_out: 'Out', price_in_ph: 'EUR in / 1M', price_out_ph: 'EUR out / 1M',
      save: 'Save', no_prices: 'No prices yet. Sessions without a price pause before spending.',
      new_session: 'New session', role: 'Role', key_ref: 'Key reference (key_ref)',
      key_ref_hint: 'Empty: the key the chat uses. Otherwise the name of another key saved in the keychain (e.g. byok.openai.work), never the key itself.',
      advanced: 'Advanced: role, model, key, budget',
      uses: 'Uses {0} · {1} with the key the chat uses.',
      uses_flat: 'Uses {0} · {1} with the key the chat uses. Flat-rate plan: no price per token needed; the limit is the number of iterations.',
      uses_none: 'No AI is set up yet: add a key in Connect AI first.',
      repo: 'Repository', base: 'Base branch',
      budget_eur: 'Budget (EUR) — 0 = No limit (Token Plan)',
      budget_hint: '0 = no limit (token plan): the session only stops when it runs out of iterations.',
      max_iter: 'Max iterations',
      create: 'Create', inbox: 'Messages to you', load_more: 'Load more', sessions: 'Sessions',
      no_sessions: 'No sessions yet. Mark a repository and create one.',
      running_count: '{0} running (max {1})',
      stat_active: 'Active', stat_waiting: 'Waiting', stat_closed: 'Closed', stat_total: 'Total',
      filter_all: 'All', filter_active: 'Active', filter_waiting: 'Waiting', filter_closed: 'Closed',
      filter_label: 'Filter sessions', no_sessions_filtered: 'No sessions match this filter.',
      search_ph: 'Search by name, branch, model or id', search_label: 'Search sessions',
      no_sessions_search: 'No session matches your search.',
      close_idle: 'Close idle sessions',
      close_idle_confirm: 'Close every session that is waiting for you and has nothing running? Their worktrees are kept.',
      reconcile_queue: 'Reconcile the queue',
      reconcile_confirm: 'Compare the tasks that wait for a review with the repository? The ones whose work is already applied are closed, and the ones whose work is gone are blocked.',
      reconciled_n: '{0} already applied, {1} still waiting for a person, {2} gone.',
      closed_n: '{0} sessions closed.',
      start: 'Start', stop: 'Stop', close: 'Close', resume: 'Resume', open: 'Open',
      spent: 'Spent', of: 'of', token_plan: 'Token Plan (no limit)',
      incl_est: 'includes estimates', real_usage: 'real usage',
      iterations: 'Iterations', heartbeat: 'Heartbeat', never: 'never', ago: '{0} ago',
      resume_title: 'Resume session', new_budget: 'New budget (EUR) — 0 = No limit (Token Plan)',
      confirm_stalled: 'I checked the worktree: resume this stalled session',
      cancel: 'Cancel', tasks: 'Task queue', no_tasks: 'No tasks for this session.',
      task_title: 'Task title', task_prompt: 'What should the session do?',
      task_paths: 'Paths it will touch (comma separated globs, optional)', add_task: 'Add task',
      review: 'Review', review_btn: 'Review',
      accept_no_merge: 'Accepting does NOT merge anything: it only closes the task and frees the session. The branch stays for you to integrate.',
      review_note: 'Note (optional)', accept: 'Accept (no merge)', reject: 'Reject',
      diff: 'Diff vs base', load_diff: 'Load diff', no_changes: 'No changes vs base.',
      truncated: 'Diff truncated: it is longer than the limit.', uncommitted: 'Uncommitted in the worktree: {0}',
      claims: 'Path claims', no_claims: 'No active claims.', release: 'Release', release_all: 'Release all',
      messages: 'Messages', no_messages: 'No messages.', message_ph: 'Message to the session', send: 'Send',
      steer_title: 'Steer / course-correct', steer: 'Steer',
      steer_ph: 'Course-correct this session (e.g. "focus on the API, not the UI")',
      steer_label: 'Course-correct this session',
      steer_sent: 'Correction queued.', steer_sent_toast: 'Session #{0} is being steered.',
      steer_empty: 'Write the correction first.',
      events: 'Events', no_events: 'No events.', you: 'you', session_n: 'session #{0}', task_n: 'task #{0}',
      price_time: '{0}',
      price_free: 'no cost',
      price_turns: '{0} turns · {1} tools',
      preview_task: 'Preview',
      preview: 'Preview',
      preview_cap: 'cap {0} · left {1}',
      preview_preset: 'policy: {0}',
      preview_exists: '{0} bytes',
      preview_missing: 'not in the repository',
      preview_blocked: 'forbidden by the policy',
      preview_conflict: 'another session holds it',
      trace: 'Trace',
      trace_none: 'The session has no turns yet.',
      trace_turns: '{0} turns',
      trace_tools: '{0} tools',
      trace_time: '{0}',
      trace_tokens: '{0} tokens',
      trace_partial: '(the first {0} events of the session)',
      confirm: 'Confirm', ok: 'OK',
      confirm_close: 'Close session #{0}? The worktree is kept; an unfinished task goes back to the queue.',
      confirm_stalled_dialog: 'Session #{0} stalled (no heartbeat). Resume it only if you checked its worktree. Resume now?',
      confirm_accept: 'Accept task #{0}? This does NOT merge: the branch and its diff stay as they are.',
      confirm_reject: 'Reject task #{0}? It is marked failed and the session is freed.',
      confirm_cancel_task: 'Cancel task #{0}?',
      confirm_release_all: 'Release every claim of session #{0}?',
      accepted: 'Task #{0} accepted. Nothing was merged.', rejected: 'Task #{0} rejected.',
      reason_paused: 'Paused: {0}', reason_stalled: 'Stalled: confirm explicitly to resume.',
      reason_waiting: 'Waiting for you: {0}',
      need_stalled_confirm: 'Tick the confirmation to resume a stalled session.',
      err_network: 'Could not reach the local server.',
      err_bad_response: 'Unexpected response from the server (HTTP {0}).',
      err_validation: 'Invalid value: {0}', err_not_found: 'Not found.',
      err_forbidden_origin: 'Request refused: it did not come from this app.',
      err_limit: 'Limit reached: {0}', err_path_conflict: 'Path conflict: {0}',
      err_invalid_state: 'Not possible right now: {0}',
      err_platform: 'Not available on this system: {0}',
      code_off_platform: 'Code sessions are turned off on this system (Windows): there is no OS sandbox for running commands yet, and ConductLoop never runs them without one.',
      code_off_sandbox: 'Running commands is turned off: the OS sandbox (bubblewrap on Linux) is missing or does not work. Agents can still read and edit files, but cannot run tests.',
      err_price_missing: 'Set a price for this model first (Prices panel), then resume.',
      err_budget_exhausted: 'Budget exhausted: raise the budget to resume.',
      err_iteration_limit: 'Iteration limit reached: raise max iterations to resume.',
      err_confirm_required: 'This session stalled: confirm explicitly to resume it.',
      err_cli_alive: 'The CLI of this session is still running: wait for it to finish.',
      err_worktree: 'Worktree error: {0}', err_not_a_repo: 'Not a git repository root: {0}',
      err_auth: 'Authentication required.', err_generic: 'Error: {0}',
      st_created: 'created', st_provisioning: 'provisioning', st_idle: 'idle', st_running: 'running',
      st_waiting_human: 'waiting for you', st_paused: 'paused', st_stalled: 'stalled',
      st_closing: 'closing', st_closed: 'closed', st_failed: 'failed',
      ts_queued: 'queued', ts_claimed: 'claimed', ts_running: 'running', ts_needs_review: 'needs review',
      ts_done: 'done', ts_blocked: 'blocked', ts_failed: 'failed', ts_cancelled: 'cancelled',
      handover: 'Handover', handover_why: 'Why it stopped', handover_files: 'Files it touched',
      handover_no_files: 'It changed no file.', handover_commits: 'Commits left on the branch',
      handover_no_commits: 'It committed nothing.', handover_branch: 'Branch: {0}',
      handover_task: 'Task #{0}', handover_resume: 'Resume with context',
      handover_resumed: 'Task #{0} is back in the queue with its context.',
      kind_turn_cap: 'Turn cap', kind_provider_quota: 'Provider quota',
      kind_cli_restart: 'CLI restart', kind_other: 'Stopped',
      view_diff: 'View diff', diff_title: 'Diff of the session', diff_refresh: 'Refresh',
      diff_close: 'Close', diff_files: 'Changed files', diff_no_files: 'No file changed.',
      diff_no_worktree: 'This session has no worktree: there is nothing to show.',
      diff_loading: 'Reading the diff…', diff_meta: 'Branch {0} against {1}',
      patch_download: 'Download .patch',
      checkpoints: 'Checkpoints',
      checkpoint_save: 'Save checkpoint',
      checkpoint_saved: 'Checkpoint saved.',
      checkpoint_label: 'Label (optional)',
      checkpoint_name: 'Name of the checkpoint',
      checkpoint_default: 'Checkpoint #{0}',
      checkpoint_files: '{0} files',
      checkpoint_rewind: 'Rewind',
      confirm_rewind: 'Rewind to checkpoint #{0}? The work of the moment is kept as a backup.',
      checkpoint_restored: 'Rewound. The work of the moment was kept as a backup.',
      no_checkpoints: 'No checkpoint yet.',
      err_session_running: 'This session is working: stop it before rewinding.',
      err_head_changed: 'The worktree moved to another commit: the checkpoint was not restored.',
      err_no_worktree: 'This session has no worktree.',
      err_not_a_worktree: 'This is not a worktree of the app.',
      err_session_closed: 'This session is closed.',
      err_restore_failed: 'The checkpoint could not be restored.',
      err_not_saved: 'The checkpoint could not be saved.',
      err_local_only: 'This is only read on this machine.'
    },
    es: {
      title: 'Sesiones de agentes',
      subtitle: 'Sesiones de código en paralelo, cada una en su worktree. Nada se fusiona ni se sube automáticamente.',
      nav_home: 'Panel', nav_ai: 'Conectar IA', nav_runs: 'Ejecuciones',
      repos: 'Repositorios marcados', repo_path_ph: '/ruta/al/repo', mark: 'Marcar', unmark: 'Desmarcar',
      no_repos: 'Aún no hay repositorios marcados.', enabled: 'activo', disabled: 'desactivado',
      prices: 'Precios por modelo (EUR / 1M tokens)', provider: 'Proveedor', model: 'Modelo',
      price_in: 'Entrada', price_out: 'Salida', price_in_ph: 'EUR entrada / 1M', price_out_ph: 'EUR salida / 1M',
      save: 'Guardar', no_prices: 'Sin precios. Las sesiones sin precio se pausan antes de gastar.',
      new_session: 'Nueva sesión', role: 'Rol', key_ref: 'Referencia de clave (key_ref)',
      key_ref_hint: 'Vacío: la clave que usa el chat. Si no, el nombre de otra clave guardada en el llavero (p. ej. byok.openai.trabajo), nunca la clave.',
      advanced: 'Avanzado: rol, modelo, clave, presupuesto',
      uses: 'Usa {0} · {1} con la clave que usa el chat.',
      uses_flat: 'Usa {0} · {1} con la clave que usa el chat. Tarifa plana: no hace falta precio por token; el límite son las iteraciones.',
      uses_none: 'Todavía no hay ninguna IA configurada: añade antes una clave en Conectar IA.',
      repo: 'Repositorio', base: 'Rama base',
      budget_eur: 'Presupuesto (EUR) — 0 = Sin límite (Token Plan)',
      budget_hint: '0 = sin límite (token plan): la sesión solo para cuando se acaban las iteraciones.',
      max_iter: 'Iteraciones máx.',
      create: 'Crear', inbox: 'Mensajes para ti', load_more: 'Cargar más', sessions: 'Sesiones',
      no_sessions: 'Aún no hay sesiones. Marca un repositorio, pon un precio y crea una.',
      running_count: '{0} en marcha (máx. {1})',
      stat_active: 'Activas', stat_waiting: 'En espera', stat_closed: 'Cerradas', stat_total: 'Total',
      filter_all: 'Todas', filter_active: 'Activas', filter_waiting: 'En espera', filter_closed: 'Cerradas',
      filter_label: 'Filtrar sesiones', no_sessions_filtered: 'Ninguna sesión coincide con este filtro.',
      search_ph: 'Busca por nombre, rama, modelo o id', search_label: 'Buscar sesiones',
      no_sessions_search: 'Ninguna sesión coincide con tu búsqueda.',
      close_idle: 'Cerrar sesiones inactivas',
      close_idle_confirm: '¿Cerrar todas las sesiones que te esperan y no tienen nada en marcha? Sus worktrees se conservan.',
      reconcile_queue: 'Reconciliar la cola',
      reconcile_confirm: '¿Comparar las tareas que esperan revisión con el repositorio? Las que ya están aplicadas se cierran, y las que perdieron su trabajo se bloquean.',
      reconciled_n: '{0} ya aplicadas, {1} siguen esperando a una persona, {2} perdidas.',
      closed_n: 'Se han cerrado {0} sesiones.',
      start: 'Arrancar', stop: 'Parar', close: 'Cerrar', resume: 'Reanudar', open: 'Abrir',
      spent: 'Gastado', of: 'de', token_plan: 'Token Plan (sin límite)',
      incl_est: 'incluye estimaciones', real_usage: 'uso real',
      iterations: 'Iteraciones', heartbeat: 'Latido', never: 'nunca', ago: 'hace {0}',
      resume_title: 'Reanudar sesión', new_budget: 'Nuevo presupuesto (EUR) — 0 = Sin límite (Token Plan)',
      confirm_stalled: 'He revisado el worktree: reanudar esta sesión atascada',
      cancel: 'Cancelar', tasks: 'Cola de tareas', no_tasks: 'Esta sesión no tiene tareas.',
      task_title: 'Título de la tarea', task_prompt: '¿Qué debe hacer la sesión?',
      task_paths: 'Rutas que tocará (globs separados por comas, opcional)', add_task: 'Añadir tarea',
      review: 'Revisión', review_btn: 'Revisar',
      accept_no_merge: 'Aceptar NO fusiona nada: solo cierra la tarea y libera la sesión. La rama queda para que la integres tú.',
      review_note: 'Nota (opcional)', accept: 'Aceptar (sin fusionar)', reject: 'Rechazar',
      diff: 'Diff contra la base', load_diff: 'Cargar diff', no_changes: 'Sin cambios respecto a la base.',
      truncated: 'Diff truncado: es más largo que el límite.', uncommitted: 'Sin commitear en el worktree: {0}',
      claims: 'Reservas de rutas', no_claims: 'Sin reservas activas.', release: 'Liberar', release_all: 'Liberar todas',
      messages: 'Mensajes', no_messages: 'Sin mensajes.', message_ph: 'Mensaje para la sesión', send: 'Enviar',
      steer_title: 'Dirigir / corregir el rumbo', steer: 'Dirigir',
      steer_ph: 'Corrige el rumbo de esta sesión (p. ej. «centrarse en la API, no en la interfaz»)',
      steer_label: 'Corregir el rumbo de esta sesión',
      steer_sent: 'Corrección en cola.', steer_sent_toast: 'Se está dirigiendo la sesión #{0}.',
      steer_empty: 'Escribe primero la corrección.',
      events: 'Eventos', no_events: 'Sin eventos.', you: 'tú', session_n: 'sesión #{0}', task_n: 'tarea #{0}',
      price_time: '{0}',
      price_free: 'sin coste',
      price_turns: '{0} turnos · {1} herramientas',
      preview_task: 'Vista previa',
      preview: 'Vista previa',
      preview_cap: 'tope {0} · queda {1}',
      preview_preset: 'política: {0}',
      preview_exists: '{0} bytes',
      preview_missing: 'no está en el repositorio',
      preview_blocked: 'prohibido por la política',
      preview_conflict: 'otra sesión lo tiene',
      trace: 'Traza',
      trace_none: 'La sesión todavía no tiene turnos.',
      trace_turns: '{0} turnos',
      trace_tools: '{0} herramientas',
      trace_time: '{0}',
      trace_tokens: '{0} tokens',
      trace_partial: '(los primeros {0} eventos de la sesión)',
      confirm: 'Confirmar', ok: 'Aceptar',
      confirm_close: '¿Cerrar la sesión #{0}? El worktree se conserva; una tarea sin terminar vuelve a la cola.',
      confirm_stalled_dialog: 'La sesión #{0} se atascó (sin latido). Reanúdala solo si has revisado su worktree. ¿Reanudar ahora?',
      confirm_accept: '¿Aceptar la tarea #{0}? Esto NO fusiona: la rama y su diff quedan como están.',
      confirm_reject: '¿Rechazar la tarea #{0}? Se marca como fallida y la sesión queda libre.',
      confirm_cancel_task: '¿Cancelar la tarea #{0}?',
      confirm_release_all: '¿Liberar todas las reservas de la sesión #{0}?',
      accepted: 'Tarea #{0} aceptada. No se ha fusionado nada.', rejected: 'Tarea #{0} rechazada.',
      reason_paused: 'En pausa: {0}', reason_stalled: 'Atascada: confirma explícitamente para reanudar.',
      reason_waiting: 'Esperando por ti: {0}',
      need_stalled_confirm: 'Marca la confirmación para reanudar una sesión atascada.',
      err_network: 'No se pudo contactar con el servidor local.',
      err_bad_response: 'Respuesta inesperada del servidor (HTTP {0}).',
      err_validation: 'Valor no válido: {0}', err_not_found: 'No encontrado.',
      err_forbidden_origin: 'Petición rechazada: no viene de esta aplicación.',
      err_limit: 'Límite alcanzado: {0}', err_path_conflict: 'Conflicto de rutas: {0}',
      err_invalid_state: 'No es posible ahora mismo: {0}',
      err_platform: 'No disponible en este sistema: {0}',
      code_off_platform: 'Las sesiones de código están desactivadas en este sistema (Windows): todavía no hay sandbox del sistema para ejecutar comandos, y ConductLoop nunca los ejecuta sin uno.',
      code_off_sandbox: 'La ejecución de comandos está desactivada: falta el sandbox del sistema (bubblewrap en Linux) o no funciona. Los agentes pueden leer y editar archivos, pero no ejecutar tests.',
      err_price_missing: 'Pon primero un precio para este modelo (panel Precios) y reanuda.',
      err_budget_exhausted: 'Presupuesto agotado: súbelo para reanudar.',
      err_iteration_limit: 'Límite de iteraciones alcanzado: súbelo para reanudar.',
      err_confirm_required: 'Esta sesión se atascó: confirma explícitamente para reanudarla.',
      err_cli_alive: 'El CLI de esta sesión sigue en marcha: espera a que termine.',
      err_worktree: 'Error del worktree: {0}', err_not_a_repo: 'No es la raíz de un repositorio git: {0}',
      err_auth: 'Hace falta iniciar sesión.', err_generic: 'Error: {0}',
      st_created: 'creada', st_provisioning: 'preparando', st_idle: 'inactiva', st_running: 'en marcha',
      st_waiting_human: 'esperando por ti', st_paused: 'en pausa', st_stalled: 'atascada',
      st_closing: 'cerrando', st_closed: 'cerrada', st_failed: 'fallida',
      ts_queued: 'en cola', ts_claimed: 'reclamada', ts_running: 'en curso', ts_needs_review: 'pendiente de revisión',
      ts_done: 'hecha', ts_blocked: 'bloqueada', ts_failed: 'fallida', ts_cancelled: 'cancelada',
      handover: 'Traspaso', handover_why: 'Por qué se paró', handover_files: 'Ficheros que tocó',
      handover_no_files: 'No cambió ningún fichero.', handover_commits: 'Commits que dejó en la rama',
      handover_no_commits: 'No dejó ningún commit.', handover_branch: 'Rama: {0}',
      handover_task: 'Tarea #{0}', handover_resume: 'Reanudar con contexto',
      handover_resumed: 'La tarea #{0} vuelve a la cola con su contexto.',
      kind_turn_cap: 'Límite de turnos', kind_provider_quota: 'Cuota del proveedor',
      kind_cli_restart: 'Reinicio del CLI', kind_other: 'Parada',
      view_diff: 'Ver diff', diff_title: 'Diff de la sesión', diff_refresh: 'Actualizar',
      diff_close: 'Cerrar', diff_files: 'Ficheros modificados', diff_no_files: 'Ningún fichero modificado.',
      diff_no_worktree: 'Esta sesión no tiene worktree: no hay nada que mostrar.',
      diff_loading: 'Leyendo el diff…', diff_meta: 'Rama {0} contra {1}',
      patch_download: 'Descargar .patch',
      checkpoints: 'Puntos de control',
      checkpoint_save: 'Guardar punto de control',
      checkpoint_saved: 'Punto de control guardado.',
      checkpoint_label: 'Etiqueta (opcional)',
      checkpoint_name: 'Nombre del punto de control',
      checkpoint_default: 'Punto de control #{0}',
      checkpoint_files: '{0} ficheros',
      checkpoint_rewind: 'Retroceder',
      confirm_rewind: '¿Retroceder al punto de control #{0}? El trabajo de ahora se guarda como copia.',
      checkpoint_restored: 'Retrocedido. El trabajo de ahora se guardó como copia.',
      no_checkpoints: 'Todavía no hay puntos de control.',
      err_session_running: 'Esta sesión está trabajando: párala antes de retroceder.',
      err_head_changed: 'El worktree se movió a otro commit: el punto de control no se restauró.',
      err_no_worktree: 'Esta sesión no tiene worktree.',
      err_not_a_worktree: 'Esto no es un worktree de la app.',
      err_session_closed: 'Esta sesión está cerrada.',
      err_restore_failed: 'No se pudo restaurar el punto de control.',
      err_not_saved: 'No se pudo guardar el punto de control.',
      err_local_only: 'Esto solo se lee en esta máquina.'
    }
  };
  var LANG = 'en';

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
    LANG = ES ? 'es' : 'en';
  }

  // The words of the page: its dictionary (i18n/sessions.*.json) when it has
  // arrived, the copy written in this file when it has not.
  function t(key) {
    var full = key.indexOf('.') >= 0 ? key : 'sessions.' + key;
    var s = null;
    var i18n = window._i18n;
    if (i18n && typeof i18n.t === 'function') {
      var v = i18n.t(full);
      if (v && v !== full) s = v;
    }
    if (s === null) {
      var k = full.slice('sessions.'.length);
      s = L[LANG][k];
      if (s == null) s = L.en[k];
      if (s == null) s = key;
    }
    for (var i = 1; i < arguments.length; i++) s = s.split('{' + (i - 1) + '}').join(String(arguments[i]));
    return s;
  }

  var SESSION_STATUSES = ['created', 'provisioning', 'idle', 'running', 'waiting_human', 'paused',
    'stalled', 'closing', 'closed', 'failed'];
  var TASK_STATUSES = ['queued', 'claimed', 'running', 'needs_review', 'done', 'blocked', 'failed', 'cancelled'];
  var PROVIDERS = ['anthropic', 'openai', 'minimax', 'gateway', 'ollama', 'mock'];
  var RESUMABLE = ['paused', 'waiting_human', 'stalled'];
  // The sessions whose course the person can correct right now (task #269):
  // the ones that are working and the ones that are waiting for the person.
  // A session that is over has nothing to steer.
  var STEERABLE = ['running', 'idle', 'waiting_human'];
  // The sessions that are over: they hold no slot and the person does not
  // have to look at them again (the same two the page calls terminal).
  var CLOSED_STATUSES = ['closed', 'failed'];
  // The pills above the list, in the order they are shown (and the only
  // filters the page knows: a pill with any other name does nothing).
  var FILTERS = ['all', 'active', 'waiting', 'closed'];
  var PAGE = 50;

  // ── DOM helpers: text only ────────────────────────────────────────────────
  function $(id) { return document.getElementById(id); }
  function h(tag, props) {
    var el = document.createElement(tag);
    if (props) {
      Object.keys(props).forEach(function (k) {
        var v = props[k];
        if (v == null || v === false) return;
        if (k === 'class') el.className = v;
        else if (k === 'text') el.textContent = String(v);
        else if (k === 'on') Object.keys(v).forEach(function (ev) { el.addEventListener(ev, v[ev]); });
        else if (k === 'dataset') Object.keys(v).forEach(function (d) { el.dataset[d] = String(v[d]); });
        else if (k === 'disabled' || k === 'checked' || k === 'hidden') el[k] = !!v;
        else el.setAttribute(k, String(v));
      });
    }
    for (var i = 2; i < arguments.length; i++) add(el, arguments[i]);
    return el;
  }
  function add(el, c) {
    if (c == null || c === false) return;
    if (Array.isArray(c)) { c.forEach(function (x) { add(el, x); }); return; }
    el.appendChild(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  function clear(el) { while (el.firstChild) el.removeChild(el.firstChild); }
  function show(el, on) { el.hidden = !on; }
  function safeClass(value, allowed, prefix) {
    return allowed.indexOf(value) >= 0 ? prefix + value : prefix + 'unknown';
  }
  function eur(cents) {
    var n = Number(cents) / 100;
    return (isFinite(n) ? n : 0).toLocaleString(ES ? 'es-ES' : 'en-US',
      { style: 'currency', currency: 'EUR', minimumFractionDigits: 2, maximumFractionDigits: n > 0 && n < 0.1 ? 4 : 2 });
  }
  function when(ts) {
    if (!ts) return '';
    return new Date(ts * 1000).toLocaleString(ES ? 'es-ES' : 'en-US');
  }
  function ago(ts) {
    if (!ts) return t('never');
    var s = Math.max(0, Math.round(Date.now() / 1000 - ts));
    var txt = s < 60 ? s + ' s' : s < 3600 ? Math.round(s / 60) + ' min' : Math.round(s / 3600) + ' h';
    return t('ago', txt);
  }
  function statusLabel(st) { return SESSION_STATUSES.indexOf(st) >= 0 ? t('st_' + st) : String(st); }
  function taskLabel(st) { return TASK_STATUSES.indexOf(st) >= 0 ? t('ts_' + st) : String(st); }

  // ── API ──────────────────────────────────────────────────────────────────
  function csrfToken() {
    var m = /(?:^|;\s*)ops_csrf=([^;]+)/.exec(document.cookie || '');
    return m ? decodeURIComponent(m[1]) : '';
  }
  function ApiFailure(status, data) { this.status = status; this.data = data || {}; }
  // Any failure becomes an ApiFailure: the page always has a sentence to
  // show for it (a bug of the page itself is a bad answer, not a crash).
  function asFailure(e) {
    if (e instanceof ApiFailure) return e;
    return new ApiFailure(0, { error: 'bad_response' });
  }
  async function api(method, path, body) {
    var opt = { method: method, credentials: 'same-origin', headers: {} };
    if (body !== undefined) { opt.headers['Content-Type'] = 'application/json'; opt.body = JSON.stringify(body); }
    if (method !== 'GET') { var c = csrfToken(); if (c) opt.headers['X-CSRF-Token'] = c; }
    var r;
    // No network: the answer never arrives. The page says so.
    try { r = await fetch(path, opt); } catch (e) { throw new ApiFailure(0, { error: 'network' }); }
    // The body of an error is not always JSON (a proxy answers with a page
    // of its own): the parse is inside a try, so it never crashes the page.
    var data = null;
    try { data = await r.json(); } catch (e) { data = null; }
    if (!r.ok) throw new ApiFailure(r.status, data || { error: 'bad_response' });
    if (!data) throw new ApiFailure(r.status, { error: 'bad_response' });
    if (data.ok === false) throw new ApiFailure(r.status, data);
    return data;
  }

  // ── errors (same look as provider-errors.js) ───────────────────────────────
  function errorText(err) {
    var d = (err && err.data) || {};
    var msg = typeof d.message === 'string' ? d.message : '';
    switch (d.error || d.code) {
      case 'network': return t('err_network');
      case 'bad_response': return t('err_bad_response', err.status);
      case 'validation_error': case 'invalid_json': return t('err_validation', msg || d.field || '');
      case 'not_found': return t('err_not_found');
      case 'forbidden_origin': return t('err_forbidden_origin');
      case 'limit_reached': return t('err_limit', msg);
      case 'path_conflict': return t('err_path_conflict', msg);
      case 'invalid_state': return t('err_invalid_state', msg);
      case 'platform_unsupported': return t('err_platform', msg);
      case 'price_missing': return t('err_price_missing');
      case 'budget_exhausted': return t('err_budget_exhausted');
      case 'iteration_limit': return t('err_iteration_limit');
      case 'confirm_required': return t('err_confirm_required');
      case 'cli_alive': return t('err_cli_alive');
      case 'worktree_error': return t('err_worktree', msg);
      case 'not_a_repo': return t('err_not_a_repo', msg);
      case 'session_running': return t('err_session_running');
      case 'head_changed': return t('err_head_changed');
      case 'no_worktree': return t('err_no_worktree');
      case 'not_a_worktree': return t('err_not_a_worktree');
      case 'session_closed': return t('err_session_closed');
      case 'restore_failed': return t('err_restore_failed');
      case 'not_saved': return t('err_not_saved');
      case 'local_only': return t('err_local_only');
    }
    if (err && err.status === 401) return t('err_auth');
    var PE = window.ProviderErrors;
    return t('err_generic', (PE ? PE.friendly(d) : msg) || d.error || ('HTTP ' + (err && err.status)));
  }
  // The colour of a message lives in the stylesheet (sessions.css): the
  // script only says which kind of message it is. The strict policy of
  // the server (style-src 'self') allows no inline style.
  function markMessage(target, kind) {
    target.classList.remove('is-warn', 'is-ok');
    if (kind) target.classList.add(kind);
  }
  function showError(target, err, opts) {
    var PE = window.ProviderErrors;
    target.hidden = false;
    if (PE && PE.providerOf(err && err.data)) { PE.show(target, err.data, opts); return; }
    target.textContent = '⚠ ' + errorText(err);
    markMessage(target, 'is-warn');
    target.setAttribute('role', 'alert');
    target.dataset.errorCode = String(((err && err.data) || {}).error || '');
  }
  function showInfo(target, text) {
    target.hidden = false;
    target.textContent = text;
    markMessage(target, 'is-ok');
    target.removeAttribute('role');
    delete target.dataset.errorCode;
  }
  function clearError(target) {
    target.hidden = true;
    target.textContent = '';
    markMessage(target, '');
    delete target.dataset.errorCode;
  }
  function guarded(target, fn, opts) {
    return async function (ev) {
      if (ev && ev.preventDefault) ev.preventDefault();
      clearError(target);
      try { await fn(ev); } catch (e) {
        console.error(e);
        showError(target, asFailure(e), opts);
      }
    };
  }

  // ── confirmation dialog (the shared one, web/confirm.js) ─────────────────────
  // One primitive for the whole product: the same <dialog> every other page
  // opens, so the question is asked the same way in the browser and in the
  // desktop app (a native confirm() there is a Promise, not a boolean, and
  // the truthiness guard lets the destructive action through unasked).
  // The ids are the ones this page's test pins: #confirm-dialog, #confirm-yes.
  function confirmBox(text) {
    return confirmAction(text, { confirm: t('confirm'), cancel: t('cancel') });
  }

  // ── state ────────────────────────────────────────────────────────────────
  var S = {
    sessions: [], selected: null, detail: null, reviewTask: null, maxRunning: 0,
    filter: 'all', query: '',
    events: { items: [], after: 0, full: false, sid: null },
    messages: { items: [], after: 0, full: false, sid: null },
    inbox: { items: [], after: 0, full: false },
    taskPages: 1, tasksFull: false
  };

  // ── repos ────────────────────────────────────────────────────────────────
  var repos = [];
  async function loadRepos() {
    var d = await api('GET', '/api/sessions/repos');
    repos = d.items || [];
    var ul = $('repos'); clear(ul);
    if (!repos.length) ul.appendChild(h('li', { class: 'hint', text: t('no_repos') }));
    repos.forEach(function (r) {
      ul.appendChild(h('li', { class: 'repo' },
        h('code', { class: 'path', text: r.repo_path, title: r.repo_path }),
        h('span', { class: 'pill', text: r.enabled ? t('enabled') : t('disabled') }),
        r.enabled ? h('button', { type: 'button', class: 'ghost small', text: t('unmark'),
          on: { click: guarded($('repo-error'), async function () {
            await api('POST', '/api/sessions/repos/unmark', { path: r.repo_path });
            await loadRepos();
          }) } }) : null));
    });
    var sel = $('s-repo'); var prev = sel.value; clear(sel);
    repos.filter(function (r) { return r.enabled; }).forEach(function (r) {
      sel.appendChild(h('option', { value: r.repo_path, text: r.repo_path }));
    });
    if (prev) sel.value = prev;
  }

  // ── prices ───────────────────────────────────────────────────────────────
  // What a new session uses when nobody says otherwise: the chat's provider,
  // model and key. The form starts filled in with it, and says so.
  async function loadDefaults() {
    var d = await api('GET', '/api/sessions/defaults');
    var uses = $('s-uses');
    if (!d || !d.provider) {
      uses.textContent = t('uses_none');
      $('s-advanced').open = true;
      return;
    }
    $('s-provider').value = d.provider;
    $('s-model').value = d.model || '';
    // The budget of the form stays at 0 (the default of the field): no limit,
    // token plan. The session then only stops when it runs out of iterations.
    uses.textContent = t(d.flat_rate ? 'uses_flat' : 'uses', d.provider, d.model || '?');
  }

  async function loadPrices() {
    var d = await api('GET', '/api/sessions/prices');
    var tb = $('prices'); clear(tb);
    var items = d.items || [];
    if (!items.length) tb.appendChild(h('tr', null, h('td', { colspan: 4, class: 'hint', text: t('no_prices') })));
    items.forEach(function (p) {
      tb.appendChild(h('tr', null, h('td', { text: p.provider }), h('td', null, h('code', { text: p.model })),
        h('td', { text: eur(p.in_cents_per_mtok) }), h('td', { text: eur(p.out_cents_per_mtok) })));
    });
  }

  // ── sessions list ────────────────────────────────────────────────────────
  async function loadSessions() {
    var d = await api('GET', '/api/sessions');
    S.sessions = d.items || [];
    S.maxRunning = d.max_running || 0;
    renderSessions();
  }
  function sessionActions(s) {
    var err = $('action-error');        // not cleared by the polling loop
    var out = [];
    var terminal = s.status === 'closed' || s.status === 'failed';
    out.push(h('button', { type: 'button', class: 'ghost small', text: t('open'), dataset: { act: 'open' },
      on: { click: function () { select(s.id); } } }));
    if (!terminal && !s.running && RESUMABLE.indexOf(s.status) < 0) {
      out.push(h('button', { type: 'button', class: 'small', text: t('start'), dataset: { act: 'start' },
        on: { click: guarded(err, async function () { await api('POST', '/api/sessions/' + s.id + '/start'); await refresh(); }) } }));
    }
    if (s.running) {
      out.push(h('button', { type: 'button', class: 'small ghost', text: t('stop'), dataset: { act: 'stop' },
        on: { click: guarded(err, async function () { await api('POST', '/api/sessions/' + s.id + '/stop'); await refresh(); }) } }));
    }
    if (RESUMABLE.indexOf(s.status) >= 0) {
      out.push(h('button', { type: 'button', class: 'small', text: t('resume'), dataset: { act: 'resume' },
        on: { click: function () { select(s.id, true); } } }));
    }
    if (!terminal) {
      out.push(h('button', { type: 'button', class: 'small danger', text: t('close'), dataset: { act: 'close' },
        on: { click: guarded(err, async function () {
          if (!(await confirmBox(t('confirm_close', s.id)))) return;
          await api('POST', '/api/sessions/' + s.id + '/close'); await refresh();
        }) } }));
    }
    // The diff of the session (task #281): the button is only on the cards
    // of the sessions that have a repository and a branch, because there is
    // nothing to show without them.
    if (s.repo_path && s.branch) {
      out.push(h('button', { type: 'button', class: 'ghost small', text: t('view_diff'), dataset: { act: 'diff' },
        on: { click: function (ev) { openDiffModal(s.id, ev.currentTarget); } } }));
    }
    return out;
  }
  // ── steering: the course correction of the owner (task #269) ────────────
  // The draft of every row, the note of every row and the moment of the
  // last correction: the page refreshes itself every few seconds and the
  // cards are built again, so what the person is writing (and what the
  // card said about it) has to survive the repaint.
  var steerDrafts = {};
  var steerNotes = {};
  var steerFlashes = {};
  var STEER_FLASH_MS = 2500;

  function steeredNow(sid) {
    var at = steerFlashes[sid];
    return !!at && (Date.now() - at) < STEER_FLASH_MS;
  }
  // The note and the button live in the card of the session: the person
  // corrects the course of a session that is working without opening it,
  // without stopping it and without waiting for it to be over.
  function steerRow(s) {
    if (STEERABLE.indexOf(s.status) < 0) return null;
    var input = h('input', { class: 'steer-input', type: 'text', maxlength: '2000',
      autocomplete: 'off', placeholder: t('steer_ph'), 'aria-label': t('steer_label') });
    var note = h('span', { class: 'steer-note hint' });
    var btn = h('button', { type: 'button', class: 'small', text: t('steer'), dataset: { act: 'steer' } });
    input.value = steerDrafts[s.id] || '';
    note.textContent = steerNotes[s.id] || '';
    input.addEventListener('input', function () { steerDrafts[s.id] = input.value; });
    btn.addEventListener('click', function () { sendSteer(s, input, note, btn); });
    // Enter sends it too: the note is short and the person is in a hurry.
    input.addEventListener('keydown', function (ev) {
      if (ev.key !== 'Enter') return;
      ev.preventDefault();
      sendSteer(s, input, note, btn);
    });
    return h('div', { class: 'steer' },
      h('span', { class: 'steer-label', text: t('steer_title') }),
      input, btn, note);
  }
  // The 1-click: the correction is queued for the session, the session keeps
  // working, and the person sees at once that it went (the toast) and that
  // the card remembers it (the note under the field).
  async function sendSteer(s, input, note, btn) {
    var text = (input.value || '').trim();
    if (!text) {
      steerNotes[s.id] = t('steer_empty');
      note.textContent = steerNotes[s.id];
      toast(t('steer_empty'), 'error');
      if (input.focus) input.focus();
      return;
    }
    btn.disabled = true;
    try {
      await api('POST', '/api/sessions/' + s.id + '/steer', { message: text });
      steerDrafts[s.id] = '';
      steerNotes[s.id] = t('steer_sent');
      input.value = '';
      note.textContent = steerNotes[s.id];
      toast(t('steer_sent_toast', s.id));
      steerFlashes[s.id] = Date.now();
      setTimeout(function () { delete steerFlashes[s.id]; }, STEER_FLASH_MS);
    } catch (e) {
      var f = asFailure(e);
      steerNotes[s.id] = errorText(f);
      note.textContent = steerNotes[s.id];
      toast(errorText(f), 'error');
    } finally {
      btn.disabled = false;
    }
  }
  // The message the person sees at once (toast.js, the primitive of the
  // app). The page does not carry one of its own.
  function toast(message, kind) {
    if (typeof window.notify === 'function') { window.notify(message, kind); return; }
    var root = document.getElementById('toast-root');
    if (!root) {
      root = document.createElement('div');
      root.id = 'toast-root';
      document.body.appendChild(root);
    }
    var node = h('div', { class: 'toast' + (kind ? ' ' + kind : ''), text: message });
    root.appendChild(node);
    setTimeout(function () { if (node.parentNode) node.parentNode.removeChild(node); }, 4000);
  }
  function budgetBar(s) {
    var spent = Number(s.cost_cents_est) || 0, total = Number(s.budget_cost_cents) || 0;
    // A budget of 0 is no limit at all (token plan): there is no bar to fill.
    var unlimited = total <= 0;
    var pct = unlimited ? 0 : Math.max(0, Math.min(100, spent / total * 100));
    var fill = h('div', { class: 'fill' + (unlimited ? '' : pct >= 100 ? ' over' : pct >= 80 ? ' warn' : '') });
    fill.style.width = pct.toFixed(1) + '%';
    return h('div', { class: 'budget' },
      h('div', { class: 'budget-text' },
        h('span', { class: 'spent', text: unlimited
          ? t('spent') + ' ' + eur(spent) + ' · ' + t('token_plan')
          : t('spent') + ' ' + eur(spent) + ' ' + t('of') + ' ' + eur(total) }),
        h('span', { class: 'pill ' + (s.usage_includes_estimates ? 'est' : 'real'),
          text: s.usage_includes_estimates ? t('incl_est') : t('real_usage') })),
      unlimited ? null : h('div', { class: 'bar' }, fill));
  }
  // ── the compact bar above the list: counters and quick filters ───────────
  // Which group a session is in: 'waiting' (it waits for the person: it is
  // paused, stalled or asking a question), 'closed' (it is over) or 'active'
  // (the rest: created, provisioning, idle, running, closing). The three
  // groups cover every status, so the counters always add up to the total.
  function groupOf(s) {
    if (CLOSED_STATUSES.indexOf(s.status) >= 0) return 'closed';
    if (RESUMABLE.indexOf(s.status) >= 0) return 'waiting';
    return 'active';
  }
  function countGroups() {
    var out = { active: 0, waiting: 0, closed: 0, total: S.sessions.length };
    S.sessions.forEach(function (s) { out[groupOf(s)] += 1; });
    return out;
  }
  // The counters describe every session there is (not only the ones the
  // pills and the search leave visible): they are the summary of the page,
  // the list below is what was asked for.
  function renderSummary() {
    var c = countGroups();
    $('stat-active').textContent = String(c.active);
    $('stat-waiting').textContent = String(c.waiting);
    $('stat-closed').textContent = String(c.closed);
    $('stat-total').textContent = String(c.total);
  }
  // The chosen pill says so (aria-pressed), so the filter is not only a
  // colour: it is also what a screen reader reads out.
  function renderFilters() {
    Array.prototype.forEach.call(document.querySelectorAll('#session-filters .filter'), function (btn) {
      var on = btn.dataset.filter === S.filter;
      btn.setAttribute('aria-pressed', on ? 'true' : 'false');
      btn.classList.toggle('on', on);
    });
  }
  // The list the pills and the search filter: the same sessions, the newest
  // first, only the ones of the chosen group that also match what was typed.
  // Nothing is asked to the server: the data is already loaded.
  function visibleSessions() {
    var list = S.sessions.slice().reverse();
    if (S.filter !== 'all') {
      list = list.filter(function (s) { return groupOf(s) === S.filter; });
    }
    var q = (S.query || '').trim().toLowerCase();
    if (q) list = list.filter(function (s) { return matchesQuery(s, q); });
    return list;
  }
  // What the search looks at: the four things that tell one session from
  // another — its name, its branch, its model and its number. The text is
  // compared in lower case, so "Northwind" finds "northwind".
  function matchesQuery(s, q) {
    var hay = [s.name, s.branch, s.model, s.id].join(' ').toLowerCase();
    return hay.indexOf(q) >= 0;
  }
  function renderSessions() {
    var box = $('sessions');
    // The person is writing a correction: the cards are not built again, or
    // the field would lose its text and its focus every few seconds.
    var active = document.activeElement;
    if (active && active.classList && active.classList.contains('steer-input')
        && box.contains(active)) {
      return;
    }
    clear(box);
    var running = S.sessions.filter(function (s) { return s.running; }).length;
    $('running-count').textContent = t('running_count', running, S.maxRunning);
    renderSummary();
    renderFilters();
    var list = visibleSessions();
    if (!list.length) {
      box.appendChild(h('p', { class: 'hint', text: !S.sessions.length ? t('no_sessions')
        : (S.query || '').trim() ? t('no_sessions_search') : t('no_sessions_filtered') }));
      return;
    }
    list.forEach(function (s) {
      box.appendChild(h('article', { class: 'session' + (S.selected === s.id ? ' selected' : '')
        + (steeredNow(s.id) ? ' steered' : ''),
        dataset: { sid: s.id, status: s.status } },
        h('div', { class: 'row between' },
          h('div', null, h('strong', { class: 's-name', text: s.name }), ' ',
            h('span', { class: 'hint', text: '#' + s.id + ' · ' + s.role })),
          h('span', { class: 'badge ' + safeClass(s.status, SESSION_STATUSES, 'st-'), text: statusLabel(s.status) })),
        h('div', { class: 'meta' },
          h('span', { text: s.provider + ' / ' + s.model }),
          s.key_ref ? h('code', { class: 'keyref', text: s.key_ref }) : null,
          h('span', { text: t('iterations') + ': ' + s.iterations + ' / ' + s.max_iterations }),
          h('span', { text: t('heartbeat') + ': ' + ago(s.heartbeat_at), title: when(s.heartbeat_at) })),
        budgetBar(s),
        s.last_error && s.status !== 'closed' ? h('div', { class: 'last-error', text: s.last_error }) : null,
        handoverCard(s.handover, s, { target: $('action-error') }),
        h('div', { class: 'row actions' }, sessionActions(s)),
        steerRow(s)));
    });
  }

  // ── the card of the work a session left ready to be taken (task #183) ────
  // The person has to see, in one card, why the session stopped, what it
  // wrote and what is waiting on the branch — and to be able to continue
  // it with one click: the task goes back to the queue and the session
  // starts again carrying the context of the run that stopped (task #180).
  function hasHandover(hand) {
    if (!hand) return false;
    return !!(hand.reason || hand.summary || (hand.files || []).length
      || (hand.commits || []).length);
  }
  function handoverCard(hand, session, opts) {
    if (!hasHandover(hand)) return null;
    opts = opts || {};
    var target = opts.target || $('detail-error');
    var files = hand.files || [], commits = hand.commits || [];
    // The reason it stopped, in one word: the cap of the turns, the quota
    // of the provider or a CLI that could not be resumed.
    var kind = (hand.kind && hand.kind !== 'none') ? hand.kind : 'other';
    var card = h('div', { class: 'handover', dataset: { kind: kind } });
    card.appendChild(h('div', { class: 'row between' },
      h('strong', { text: t('handover') }),
      h('span', { class: 'row' },
        hand.task_id ? h('span', { class: 'hint', text: t('handover_task', hand.task_id) }) : null,
        h('span', { class: 'pill', text: t('kind_' + kind) }))));
    if (hand.reason) {
      card.appendChild(h('div', { class: 'handover-reason' },
        h('span', { class: 'hint', text: t('handover_why') + ': ' }),
        h('span', { text: hand.reason })));
    }
    if (hand.summary) {
      card.appendChild(h('div', { class: 'summary', text: hand.summary }));
    }
    var touched = h('div', { class: 'handover-block' },
      h('span', { class: 'hint', text: t('handover_files') }));
    if (files.length) {
      var ul = h('ul', { class: 'list handover-files' });
      files.forEach(function (f) { ul.appendChild(h('li', null, h('code', { text: f }))); });
      touched.appendChild(ul);
    } else {
      touched.appendChild(h('span', { class: 'hint', text: t('handover_no_files') }));
    }
    card.appendChild(touched);
    var left = h('div', { class: 'handover-block' },
      h('span', { class: 'hint', text: t('handover_commits') }));
    if (commits.length) {
      if (hand.branch) {
        left.appendChild(h('div', { class: 'hint', text: t('handover_branch', hand.branch) }));
      }
      var cul = h('ul', { class: 'list handover-commits' });
      commits.forEach(function (c) {
        var sha = (c && c.sha) ? String(c.sha) : String(c || '');
        cul.appendChild(h('li', null, h('code', { text: sha.slice(0, 8) }),
          c && c.branch ? h('span', { class: 'hint', text: c.branch }) : null));
      });
      left.appendChild(cul);
    } else {
      left.appendChild(h('span', { class: 'hint', text: t('handover_no_commits') }));
    }
    card.appendChild(left);
    if (session && hand.task_id && !session.running
      && ['paused', 'waiting_human', 'stalled', 'idle'].indexOf(session.status) >= 0) {
      card.appendChild(h('div', { class: 'row actions' },
        h('button', { type: 'button', class: 'small', text: t('handover_resume'),
          dataset: { act: 'handover-resume' },
          on: { click: guarded(target, async function () {
            await resumeWithContext(session, hand, target);
          }) } })));
    }
    return card;
  }
  // The 1-click: the task that carries the work goes back to the queue and
  // the session starts again. The runner reads the handover as the context
  // of the new run, so the work is continued and not done again from zero.
  async function resumeWithContext(session, hand, target) {
    var body = {};
    if (session.status === 'stalled') {
      // A session that stalled waits for a person: it says so before.
      if (!(await confirmBox(t('confirm_stalled_dialog', session.id)))) return;
      body.confirm_stalled = true;
    }
    try {
      await api('POST', '/api/sessions/' + session.id + '/handover/resume', body);
    } catch (e) {
      var f = asFailure(e);
      // The cap of the turns is what stops it: the work is already in the
      // queue, and the person raises the cap in the form of the session.
      if (f.status === 409 && (f.data || {}).error === 'iteration_limit') {
        await select(session.id, true);
        showError(target, f);
        return;
      }
      throw f;
    }
    showInfo(target, t('handover_resumed', hand.task_id));
    await refresh(true);
  }

  // ── detail ───────────────────────────────────────────────────────────────
  function resetFeeds(sid) {
    S.events = { items: [], after: 0, full: false, sid: sid };
    S.messages = { items: [], after: 0, full: false, sid: sid };
    S.taskPages = 1; S.reviewTask = null;
    clear($('events')); clear($('messages')); clear($('diff')); clear($('diff-stat'));
    show($('diff'), false); show($('diff-stat'), false); $('diff-meta').textContent = '';
    show($('review'), false);
    clear($('handover')); show($('handover'), false);
  }
  async function select(sid, openResume) {
    if (S.selected !== sid) { S.selected = sid; resetFeeds(sid); }
    show($('detail'), true);
    clearError($('detail-error'));
    renderSessions();
    try {
      await loadDetail();
      if (openResume) openResumeForm();
      $('detail').scrollIntoView({ block: 'start' });
    } catch (e) {
      // The detail did not load: the panel says why instead of staying
      // empty and looking like a session with nothing in it.
      console.error(e);
      showError($('detail-error'), asFailure(e));
    }
  }
  async function loadDetail() {
    if (S.selected == null) return;
    var sid = S.selected;
    var d = await api('GET', '/api/sessions/' + sid);
    if (S.selected !== sid) return;
    S.detail = d;
    var s = d.session;
    $('detail-title').textContent = '#' + s.id + ' · ' + s.name + ' — ' + statusLabel(s.status);
    $('detail-branch').textContent = (s.branch || '') + (s.base_ref ? '  ←  ' + s.base_ref : '');
    if (RESUMABLE.indexOf(s.status) < 0) show($('resume-form'), false);
    else if (!$('resume-form').hidden) fillResumeReason(s);
    var active = s.status !== 'closed' && s.status !== 'failed';
    show($('task-form'), active); show($('message-form'), active);
    renderHandover(d.handover, s);
    renderClaims(d.claims || []);
    await Promise.all([loadTasks(), loadFeed('events'), loadFeed('messages'), loadTrace()]);
  }
  // The card of the handover, in the panel of the session (task #183).
  function renderHandover(hand, session) {
    var box = $('handover');
    if (!box) return;
    clear(box);
    var card = handoverCard(hand, session, { target: $('detail-error') });
    if (!card) { show(box, false); return; }
    box.appendChild(card);
    show(box, true);
  }
  // The trace of the session (task #306): what it did, how long it took and
  // what it cost. The times are derived — the time between two things, not
  // the duration of a turn — and the card says so.
  async function loadTrace() {
    var sid = S.selected;
    if (sid == null) return;
    var d = await api('GET', '/api/sessions/' + sid + '/spans');
    if (S.selected !== sid) return;
    renderTrace(d.trace || {});
  }
  function duration(seconds) {
    var s = Math.max(0, Math.round(Number(seconds) || 0));
    if (s < 60) return s + ' s';
    var m = Math.floor(s / 60), r = s % 60;
    if (m < 60) return m + ' min' + (r ? ' ' + r + ' s' : '');
    return Math.floor(m / 60) + ' h ' + (m % 60) + ' min';
  }
  function renderTrace(trace) {
    var box = $('trace'), head = $('trace-totals');
    clear(box);
    var n = trace.totals || {};
    if (!n.spans) { head.textContent = t('trace_none'); show(box, false); return; }
    var pills = [h('span', { class: 'pill', text: t('trace_turns', n.turns) }),
                 h('span', { class: 'pill', text: t('trace_tools', n.tools) }),
                 h('span', { class: 'pill', text: t('trace_time', duration(n.seconds)) })];
    var tokens = (Number(n.tokens_in) || 0) + (Number(n.tokens_out) || 0);
    if (tokens) pills.push(h('span', { class: 'pill', text: t('trace_tokens', tokens) }));
    if (n.cost_cents) pills.push(h('span', { class: 'pill', text: eur(n.cost_cents) }));
    clear(head);
    pills.forEach(function (p) { head.appendChild(p); });
    if (trace.truncated) head.appendChild(h('span', { class: 'hint', text: t('trace_partial', trace.events) }));
    (trace.slowest || []).forEach(function (sp) {
      var li = h('li', { class: 'trace-row' });
      li.appendChild(h('span', { class: 'trace-label', text: sp.label }));
      li.appendChild(h('span', { class: 'pill', text: duration(sp.seconds) }));
      var bar = h('span', { class: 'trace-bar' });
      var fill = h('i', {});
      fill.style.width = Math.max(2, Number(sp.share) || 0) + '%';
      bar.appendChild(fill);
      li.appendChild(bar);
      box.appendChild(li);
    });
    show(box, true);
  }
  // The preview of a task (task #307): what it would touch and what it
  // would cost, before it is queued. It is the honest half of the question:
  // the files it names, the claims in flight and the policy that applies.
  async function previewTask() {
    var body = { title: $('t-title').value.trim(), prompt: $('t-prompt').value.trim(),
                 paths: $('t-paths').value.split(',').map(function (x) { return x.trim(); })
                          .filter(Boolean) };
    if (S.selected != null) body.session_id = S.selected;
    var d = await api('POST', '/api/sessions/preview', body);
    renderPreview(d.preview || {});
  }
  function renderPreview(pv) {
    var box = $('preview'), head = $('preview-totals'), list = $('preview-paths');
    clear(list);
    var cost = pv.cost || {}, policy = pv.policy || {};
    clear(head);
    if (cost.cap_cents) head.appendChild(h('span', { class: 'pill',
      text: t('preview_cap', eur(cost.cap_cents), eur(cost.left_cents || 0)) }));
    if (policy.preset) head.appendChild(h('span', { class: 'pill', text: t('preview_preset', policy.preset) }));
    (pv.notes || []).forEach(function (n) { head.appendChild(h('span', { class: 'hint', text: n })); });
    (pv.paths || []).forEach(function (p) {
      var li = h('li', { class: 'preview-row' });
      li.appendChild(h('span', { class: 'preview-path', text: p.path }));
      li.appendChild(h('span', { class: 'pill' + (p.exists ? '' : ' est'),
        text: p.exists ? t('preview_exists', p.size) : t('preview_missing') }));
      if (p.blocked) li.appendChild(h('span', { class: 'pill est', text: t('preview_blocked') }));
      if (p.conflict) li.appendChild(h('span', { class: 'pill est', text: t('preview_conflict') }));
      if (p.why) li.appendChild(h('span', { class: 'hint', text: p.why }));
      list.appendChild(li);
      (p.matches || []).forEach(function (m) {
        var sub = h('li', { class: 'preview-match' });
        sub.appendChild(h('span', { class: 'hint', text: '#' + m.line }));
        sub.appendChild(h('span', { class: 'preview-text', text: m.text }));
        list.appendChild(sub);
      });
    });
    show(box, true);
  }
  function fillResumeReason(s) {
    var why = s.status === 'stalled' ? t('reason_stalled')
      : s.status === 'paused' ? t('reason_paused', s.last_error || '') : t('reason_waiting', s.last_error || '');
    $('resume-reason').textContent = why;
    show($('r-stalled-wrap'), s.status === 'stalled');
    $('r-stalled').checked = false;
  }
  function openResumeForm() {
    var s = S.detail && S.detail.session;
    if (!s || RESUMABLE.indexOf(s.status) < 0) return;
    fillResumeReason(s);
    var budget = Number(s.budget_cost_cents) || 0;
    $('r-budget').value = budget > 0 ? (budget / 100).toFixed(2) : '0';   // 0 = no limit
    $('r-iters').value = s.max_iterations;
    show($('resume-form'), true);
  }
  async function submitResume() {
    var s = S.detail.session;
    var body = {};
    var b = Math.round(parseFloat($('r-budget').value) * 100);
    if (isFinite(b) && b !== Number(s.budget_cost_cents)) body.budget_cost_cents = b;
    var it = parseInt($('r-iters').value, 10);
    if (isFinite(it) && it !== Number(s.max_iterations)) body.max_iterations = it;
    if (s.status === 'stalled') {
      if (!$('r-stalled').checked) { showError($('detail-error'), new ApiFailure(400, { error: 'confirm_required' })); return; }
      if (!(await confirmBox(t('confirm_stalled_dialog', s.id)))) return;
      body.confirm_stalled = true;
    }
    await api('POST', '/api/sessions/' + s.id + '/resume', body);
    show($('resume-form'), false);
    await refresh();
  }

  // tasks
  async function loadTasks() {
    var sid = S.selected, items = [], after = 0, full = false;
    for (var p = 0; p < S.taskPages; p++) {
      var d = await api('GET', '/api/sessions/tasks?session_id=' + sid + '&limit=' + PAGE + '&after_id=' + after);
      items = items.concat(d.items || []);
      full = (d.items || []).length >= PAGE;
      after = d.next_after_id;
      if (!full) break;
    }
    if (S.selected !== sid) return;
    S.tasksFull = full;
    renderTasks(items);
  }
  function renderTasks(items) {
    var ul = $('tasks'); clear(ul);
    show($('tasks-more'), S.tasksFull);
    if (!items.length) ul.appendChild(h('li', { class: 'hint', text: t('no_tasks') }));
    var err = $('detail-error');
    items.forEach(function (tk) {
      var cancellable = ['done', 'cancelled', 'failed'].indexOf(tk.status) < 0;
      ul.appendChild(h('li', { class: 'task', dataset: { tid: tk.id, status: tk.status } },
        h('div', { class: 'row between' },
          h('div', null, h('strong', { text: '#' + tk.id + ' ' + tk.title })),
          h('span', { class: 'badge ' + safeClass(tk.status, TASK_STATUSES, 'ts-'), text: taskLabel(tk.status) })),
        tk.result_summary ? h('div', { class: 'summary', text: tk.result_summary }) : null,
        (tk.paths_hint || []).length ? h('div', { class: 'hint', text: (tk.paths_hint || []).join(', ') }) : null,
        // The price of the task (task #309): what it cost in cents and in
        // minutes. Two tasks that cost the same money are not the same task
        // when one of them took forty minutes.
        tk.price && tk.price.events ? h('div', { class: 'row task-price' },
          h('span', { class: 'pill', text: tk.price.seconds ? t('price_time', duration(tk.price.seconds)) : '' }),
          h('span', { class: 'pill', text: tk.price.cents ? eur(tk.price.cents) : t('price_free') }),
          h('span', { class: 'hint', text: t('price_turns', tk.price.turns, tk.price.tools) })) : null,
        h('div', { class: 'row actions' },
          tk.status === 'needs_review' ? h('button', { type: 'button', class: 'small', text: t('review_btn'), dataset: { act: 'review' },
            on: { click: guarded(err, async function () { await openReview(tk); }) } }) : null,
          cancellable ? h('button', { type: 'button', class: 'small ghost', text: t('cancel'), dataset: { act: 'cancel' },
            on: { click: guarded(err, async function () {
              if (!(await confirmBox(t('confirm_cancel_task', tk.id)))) return;
              await api('POST', '/api/sessions/tasks/' + tk.id + '/cancel'); await refresh();
            }) } }) : null)));
    });
  }
  async function openReview(tk) {
    S.reviewTask = tk.id;
    $('review-note').value = '';
    show($('review'), true);
    $('review').dataset.tid = tk.id;
    await loadDiff();
    $('review').scrollIntoView({ block: 'nearest' });
  }
  async function review(decision) {
    var tid = S.reviewTask;
    if (!tid) return;
    if (!(await confirmBox(t(decision === 'accept' ? 'confirm_accept' : 'confirm_reject', tid)))) return;
    var note = $('review-note').value.trim();
    var d = await api('POST', '/api/sessions/tasks/' + tid + '/review', note ? { decision: decision, note: note } : { decision: decision });
    S.reviewTask = null;
    show($('review'), false);
    showInfo($('detail-error'), t(decision === 'accept' ? 'accepted' : 'rejected', tid) + (d.merged === false ? ' (merged: false)' : ''));
    await refresh(true);
  }

  // diff (untrusted text, rendered line by line as text)
  async function loadDiff() {
    var sid = S.selected;
    var d = await api('GET', '/api/sessions/' + sid + '/diff');
    if (S.selected !== sid) return;
    var stat = $('diff-stat'), pre = $('diff');
    clear(stat); clear(pre);
    stat.textContent = d.stat || '';
    show(stat, !!d.stat);
    var lines = (d.diff || '').split('\n');
    if (lines.length > 6000) lines = lines.slice(0, 6000);
    lines.forEach(function (ln) {
      pre.appendChild(h('span', { class: 'ln ' + diffLineClass(ln), text: ln + '\n' }));
    });
    show(pre, !!d.diff);
    var meta = [];
    if (!d.diff) meta.push(t('no_changes'));
    if (d.truncated) meta.push(t('truncated'));
    if ((d.uncommitted || []).length) meta.push(t('uncommitted', d.uncommitted.join(', ')));
    $('diff-meta').textContent = (d.base_ref || '') + '...' + (d.branch || '') + (meta.length ? ' — ' + meta.join(' ') : '');
  }

  // ── the diff of a session, in a sheet over the page (task #281) ──────────
  // The card of a session has a button that opens its diff: the files the
  // session changed and the lines it added and removed, read from the
  // worktree of the session while it works. The sheet is a dialog for the
  // screen reader, it starts closed, and the keyboard can close it.
  var diffSessionId = null;
  var diffReturnFocus = null;

  function diffModal() { return document.getElementById('diff-modal'); }

  // The controls of the sheet that can take the focus: the keyboard walks
  // through them and never leaves the sheet while it is open.
  function diffFocusables() {
    var modal = diffModal();
    if (!modal) return [];
    var nodes = modal.querySelectorAll('a[href], button, input, select, textarea, [tabindex]:not([tabindex="-1"])');
    var out = [];
    for (var i = 0; i < nodes.length; i++) {
      if (nodes[i].disabled) continue;
      if (nodes[i].closest('[hidden]')) continue;
      out.push(nodes[i]);
    }
    return out;
  }

  // The kind of a line of a diff: the script says which one it is, the
  // colour lives in the stylesheet (the policy of the page allows no
  // inline style).
  function diffLineClass(ln) {
    if (/^(\+\+\+|---|diff |index )/.test(ln)) return 'meta';
    if (ln[0] === '+') return 'add';
    if (ln[0] === '-') return 'del';
    if (ln.slice(0, 2) === '@@') return 'hunk';
    return 'ctx';
  }

  // Open the diff of a session: the button that opened the sheet is
  // remembered, so the keyboard goes back to it when the sheet closes.
  async function openDiffModal(sid, trigger) {
    diffSessionId = String(sid);
    diffReturnFocus = trigger || null;
    var modal = diffModal();
    if (modal) modal.hidden = false;
    var refresh = document.getElementById('diff-modal-refresh');
    if (refresh) refresh.focus();
    await loadDiffModal();
    await loadCheckpoints(sid);
  }

  // Close the sheet: the diff of nothing.
  function closeDiffModal() {
    diffSessionId = null;
    checkpointSessionId = null;
    var modal = diffModal();
    if (modal) modal.hidden = true;
    var back = diffReturnFocus;
    diffReturnFocus = null;
    if (back && typeof back.focus === 'function' && back.isConnected !== false) back.focus();
  }

  // Read the diff of the session and paint it. A failure is said in the
  // sheet itself: the person is looking at the sheet, not at the page.
  async function loadDiffModal() {
    var sid = diffSessionId;
    if (!sid) return;
    var meta = document.getElementById('diff-modal-meta');
    var files = document.getElementById('diff-modal-files');
    var body = document.getElementById('diff-modal-body');
    clear(files); clear(body);
    if (meta) { meta.textContent = t('diff_loading'); markMessage(meta, ''); }
    try {
      var d = await api('GET', '/api/sessions/' + encodeURIComponent(sid) + '/diff');
      if (diffSessionId !== sid) return;
      paintDiffModal(d);
    } catch (e) {
      if (diffSessionId !== sid) return;
      console.error(e);
      showError(meta, asFailure(e));
    }
  }

  // The sheet, painted: the files the session changed and the lines it
  // added and removed.
  function paintDiffModal(d) {
    var meta = document.getElementById('diff-modal-meta');
    var files = document.getElementById('diff-modal-files');
    var body = document.getElementById('diff-modal-body');
    clear(files); clear(body);
    if (!d.has_worktree) {
      if (meta) { meta.textContent = t('diff_no_worktree'); markMessage(meta, ''); }
      show(body, false);
      return;
    }
    var notes = [];
    if (d.truncated) notes.push(t('truncated'));
    if (meta) {
      meta.textContent = t('diff_meta', d.branch || '?', d.base_ref || '?') + (notes.length ? ' — ' + notes.join(' ') : '');
      markMessage(meta, '');
    }
    var list = d.files || [];
    var stats = d.file_stats || [];
    if (!list.length) {
      files.appendChild(h('li', { class: 'hint', text: t('diff_no_files') }));
    } else {
      list.forEach(function (path, i) {
        var st = stats[i];
        files.appendChild(h('li', {},
          h('code', { class: 'path', text: path }),
          st ? h('span', { class: 'pill', text: '+' + st.additions + ' / -' + st.deletions }) : null));
      });
    }
    var lines = (d.diff || '').split('\n');
    if (lines.length > 6000) lines = lines.slice(0, 6000);
    lines.forEach(function (ln) {
      body.appendChild(h('span', { class: 'ln ' + diffLineClass(ln), text: ln + '\n' }));
    });
    show(body, !!d.diff);
  }

  // ── the .patch and the checkpoints of a session (task #298) ───────────────
  // The work of the session as a file: a standard unified diff (the one
  // `git apply` reads). A page cannot write a file by itself: the browser
  // asks the server for the diff and saves it.
  async function downloadPatch(sid) {
    var id = sid || diffSessionId;
    if (!id) return;
    var r;
    try {
      r = await fetch('/api/sessions/' + encodeURIComponent(id) + '/patch?raw=1', { credentials: 'same-origin' });
    } catch (e) {
      throw new ApiFailure(0, { error: 'network' });
    }
    if (!r.ok) {
      var data = null;
      try { data = await r.json(); } catch (e) { data = null; }
      throw new ApiFailure(r.status, data || { error: 'bad_response' });
    }
    var blob = await r.blob();
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.setAttribute('href', url);
    a.setAttribute('download', 'cl-session-' + id + '.patch');
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(function () { URL.revokeObjectURL(url); }, 0);
  }

  // The checkpoints of the session: the moments that can be restored.
  var checkpointSessionId = null;

  async function loadCheckpoints(sid) {
    var id = sid || diffSessionId;
    var ul = $('diff-modal-checkpoints');
    if (!id || !ul) return;
    checkpointSessionId = String(id);
    try {
      var d = await api('GET', '/api/sessions/' + encodeURIComponent(id) + '/checkpoints');
      if (checkpointSessionId !== String(id)) return;
      paintCheckpoints(d.items || []);
    } catch (e) {
      if (checkpointSessionId !== String(id)) return;
      console.error(e);
      paintCheckpoints([]);
      showError($('diff-modal-error'), asFailure(e));
    }
  }

  function paintCheckpoints(items) {
    var ul = $('diff-modal-checkpoints');
    if (!ul) return;
    clear(ul);
    if (!items.length) {
      ul.appendChild(h('li', { class: 'hint', text: t('no_checkpoints') }));
      return;
    }
    items.forEach(function (cp) {
      var err = $('diff-modal-error');
      ul.appendChild(h('li', { class: 'checkpoint' },
        h('span', { class: 'checkpoint-label', text: cp.label || t('checkpoint_default', cp.id) }),
        h('span', { class: 'hint', text: t('checkpoint_files', cp.files_count || 0) + ' · ' + when(cp.created_at) }),
        h('button', { type: 'button', class: 'small ghost', text: t('checkpoint_rewind'),
          on: { click: guarded(err, function () { return rewindCheckpoint(cp.id); }) } })));
    });
  }

  // Save the work of the session as it is now: a checkpoint that can be
  // restored later. Nothing is written to the worktree.
  async function saveCheckpoint() {
    var sid = diffSessionId;
    if (!sid) return;
    var input = $('diff-modal-checkpoint-label');
    var label = input ? String(input.value || '').trim() : '';
    var d = await api('POST', '/api/sessions/' + encodeURIComponent(sid) + '/checkpoints', { label: label });
    if (input) input.value = '';
    showInfo($('diff-modal-error'), t('checkpoint_saved'));
    await loadCheckpoints(sid);
    return d;
  }

  // Go back to a checkpoint: the work of the moment is kept as a backup
  // before anything is written, so nothing is ever lost.
  async function rewindCheckpoint(cid) {
    var sid = checkpointSessionId || diffSessionId;
    if (!sid) return;
    if (!(await confirmBox(t('confirm_rewind', cid)))) return;
    var d = await api('POST', '/api/sessions/' + encodeURIComponent(sid) + '/checkpoints/' + encodeURIComponent(cid) + '/restore');
    showInfo($('diff-modal-error'), t('checkpoint_restored'));
    await loadCheckpoints(sid);
    await loadDiffModal();
    return d;
  }

  // claims
  function renderClaims(claims) {
    var ul = $('claims'); clear(ul);
    show($('claims-release-all'), claims.length > 0);
    if (!claims.length) ul.appendChild(h('li', { class: 'hint', text: t('no_claims') }));
    var err = $('detail-error');
    claims.forEach(function (c) {
      ul.appendChild(h('li', { class: 'claim', dataset: { cid: c.id } },
        h('code', { text: c.pattern }), h('span', { class: 'pill', text: c.mode }),
        c.task_id ? h('span', { class: 'hint', text: t('task_n', c.task_id) }) : null,
        h('button', { type: 'button', class: 'small ghost', text: t('release'),
          on: { click: guarded(err, async function () {
            await api('POST', '/api/sessions/claims/release', { session_id: S.selected, claim_ids: [c.id] });
            await loadDetail();
          }) } })));
    });
  }

  // paginated feeds (messages / events / inbox)
  function feedPath(kind, st) {
    if (kind === 'inbox') return '/api/sessions/inbox?limit=' + PAGE + '&after_id=' + st.after;
    return '/api/sessions/' + st.sid + '/' + kind + '?limit=' + PAGE + '&after_id=' + st.after;
  }
  async function loadFeed(kind, more) {
    var st = kind === 'inbox' ? S.inbox : S[kind];
    if (kind !== 'inbox' && st.sid !== S.selected) return;
    if (st.full && !more) return;            // older page pending: wait for "Load more"
    var d = await api('GET', feedPath(kind, st));
    if (kind !== 'inbox' && st.sid !== S.selected) return;
    var items = d.items || [];
    st.full = items.length >= PAGE;
    st.after = d.next_after_id || st.after;
    var ul = $(kind);
    if (!st.items.length && !items.length && !ul.firstChild) {
      ul.appendChild(h('li', { class: 'hint empty', text: t(kind === 'inbox' ? 'no_messages' : 'no_' + kind) }));
    }
    if (items.length) { var e = ul.querySelector('.empty'); if (e) e.remove(); }
    items.forEach(function (it) {
      st.items.push(it);
      ul.appendChild(kind === 'events' ? eventItem(it) : messageItem(it));
    });
    show($(kind + '-more'), st.full);
  }
  function who(id) { return id == null ? t('you') : t('session_n', id); }
  function messageItem(m) {
    return h('li', { class: 'msg kind-' + (['info', 'request', 'handoff', 'conflict', 'system', 'steer'].indexOf(m.kind) >= 0 ? m.kind : 'other'),
      dataset: { mid: m.id } },
      h('div', { class: 'meta' }, h('span', { text: who(m.from_session) + ' → ' + who(m.to_session) }),
        h('span', { class: 'pill', text: m.kind }), m.task_id ? h('span', { text: t('task_n', m.task_id) }) : null,
        h('span', { class: 'hint', text: when(m.created_at) })),
      h('div', { class: 'body', text: m.body }));
  }
  function eventItem(ev) {
    var payload = ev.payload == null ? '' : typeof ev.payload === 'string' ? ev.payload : JSON.stringify(ev.payload);
    if (payload.length > 2000) payload = payload.slice(0, 2000) + '…';
    var cost = Number(ev.cost_cents_est) || 0;
    return h('li', { class: 'ev', dataset: { eid: ev.id } },
      h('div', { class: 'meta' }, h('code', { text: ev.kind }),
        ev.task_id ? h('span', { text: t('task_n', ev.task_id) }) : null,
        (ev.tokens_in || ev.tokens_out) ? h('span', { text: ev.tokens_in + '↑ ' + ev.tokens_out + '↓' }) : null,
        cost ? h('span', { text: eur(cost) }) : null,
        h('span', { class: 'hint', text: when(ev.created_at) })),
      payload ? h('div', { class: 'body mono', text: payload }) : null);
  }

  // ── refresh loop ─────────────────────────────────────────────────────────
  var busy = false;
  async function refresh(force) {
    if (busy && !force) return;
    busy = true;
    try {
      await loadSessions();
      await loadFeed('inbox');
      if (S.selected != null) await loadDetail();
      clearError($('global-error'));
    } catch (e) {
      // The loop failed: the banner says what happened (and the loop keeps
      // going, so the page recovers when the server comes back).
      console.error(e);
      showError($('global-error'), asFailure(e));
    } finally { busy = false; }
  }

  // ── wiring ───────────────────────────────────────────────────────────────
  function translatePage() {
    document.documentElement.lang = LANG;
    document.title = t('title') + ' — ConductLoop';
    Array.prototype.forEach.call(document.querySelectorAll('[data-i18n]'), function (el) { el.textContent = t(el.dataset.i18n); });
    Array.prototype.forEach.call(document.querySelectorAll('[data-i18n-ph]'), function (el) { el.placeholder = t(el.dataset.i18nPh); });
    ['price-provider', 's-provider'].forEach(function (id) {
      var sel = $(id); clear(sel);
      PROVIDERS.forEach(function (p) { sel.appendChild(h('option', { value: p, text: p })); });
    });
  }

  function wire() {
    $('repo-form').addEventListener('submit', guarded($('repo-error'), async function () {
      await api('POST', '/api/sessions/repos', { path: $('repo-path').value.trim() });
      $('repo-path').value = '';
      await loadRepos();
    }));
    $('price-form').addEventListener('submit', guarded($('price-error'), async function () {
      await api('POST', '/api/sessions/prices', {
        provider: $('price-provider').value, model: $('price-model').value.trim(),
        in_cents_per_mtok: Math.round(parseFloat($('price-in').value) * 10000) / 100,
        out_cents_per_mtok: Math.round(parseFloat($('price-out').value) * 10000) / 100 });
      await loadPrices();
    }));
    $('session-form').addEventListener('submit', guarded($('session-error'), async function () {
      // Only the repository and the branch have to be given: an empty field
      // is left out and the server uses what the chat uses.
      var body = { repo_path: $('s-repo').value, base_ref: $('s-base').value.trim() };
      var role = $('s-role').value.trim(); if (role) body.role = role;
      if ($('s-provider').value) body.provider = $('s-provider').value;
      var model = $('s-model').value.trim(); if (model) body.model = model;
      var eur = parseFloat($('s-budget').value); if (isFinite(eur) && eur >= 0) body.budget_cost_cents = Math.round(eur * 100);
      var kr = $('s-keyref').value.trim(); if (kr) body.key_ref = kr;
      var it = parseInt($('s-iters').value, 10); if (isFinite(it)) body.max_iterations = it;
      var d = await api('POST', '/api/sessions', body);
      await refresh(true);
      await select(d.session.id);
    }, { selector: 's-provider' }));
    // The pills filter the list that is already loaded: no request, no scroll
    // between dozens of closed sessions to find the one that waits.
    $('session-filters').addEventListener('click', function (ev) {
      var btn = (ev.target && ev.target.closest) ? ev.target.closest('.filter') : null;
      if (!btn || !$('session-filters').contains(btn)) return;
      if (FILTERS.indexOf(btn.dataset.filter) < 0) return;   // a pill we do not know
      S.filter = btn.dataset.filter;
      renderSessions();
    });
    // The quick search, next to the pills: it narrows the same list as the
    // person types (name, branch, model or id), and it combines with the
    // chosen pill — both have to match. Nothing is asked to the server.
    $('session-search').addEventListener('input', function () {
      S.query = $('session-search').value;
      renderSessions();
    });
    // Escape empties the field, for the people who type instead of clicking
    // the little cross the browser draws on it. While the sheet of the diff
    // is open, the key belongs to the sheet.
    $('session-search').addEventListener('keydown', function (ev) {
      if (ev.key !== 'Escape') return;
      var sheet = diffModal();
      if (sheet && !sheet.hidden) return;
      $('session-search').value = '';
      S.query = '';
      renderSessions();
    });
    // The sheet of the diff (task #281): it opens on the button of the
    // card, it refreshes on its own button, and it closes with the cross,
    // with the button, with a click on the dark space around it and with
    // the Escape key.
    $('diff-modal-close').addEventListener('click', closeDiffModal);
    $('diff-modal-cancel').addEventListener('click', closeDiffModal);
    $('diff-modal-refresh').addEventListener('click', function () { loadDiffModal(); });
    // The .patch and the checkpoints of the session (task #298): the diff
    // of the work as a file, the checkpoint of the moment, and the way
    // back to one of them.
    $('diff-modal-patch').addEventListener('click', guarded($('diff-modal-error'), function () {
      return downloadPatch(diffSessionId);
    }));
    $('diff-modal-checkpoint-save').addEventListener('click', guarded($('diff-modal-error'), function () {
      return saveCheckpoint();
    }));
    var diffSheet = diffModal();
    if (diffSheet) diffSheet.addEventListener('click', function (ev) {
      if (ev.target === diffSheet) closeDiffModal();
    });
    // Escape closes the sheet: the way out for the people who type.
    document.addEventListener('keydown', function (ev) {
      if (ev.key !== 'Escape') return;
      var modal = diffModal();
      if (!modal || modal.hidden) return;
      ev.preventDefault();
      closeDiffModal();
    });
    // Tab walks inside the sheet and never leaves it while it is open: the
    // keyboard stays on the diff that is being read.
    document.addEventListener('keydown', function (ev) {
      if (ev.key !== 'Tab') return;
      var modal = diffModal();
      if (!modal || modal.hidden) return;
      var items = diffFocusables();
      if (!items.length) return;
      var active = document.activeElement;
      var first = items[0];
      var last = items[items.length - 1];
      if (ev.shiftKey && (active === first || !modal.contains(active))) {
        ev.preventDefault(); last.focus();
      } else if (!ev.shiftKey && (active === last || !modal.contains(active))) {
        ev.preventDefault(); first.focus();
      }
    });
    // One click instead of one click per session: close every session that is
    // waiting for a human and has nothing running. The server refuses it
    // from anywhere but this machine (and asks the browser for the CSRF
    // token), so the button is a shortcut, not a new door.
    $('close-idle').addEventListener('click', guarded($('action-error'), async function () {
      if (!(await confirmBox(t('close_idle_confirm')))) return;
      var d = await api('POST', '/api/sessions/close-idle');
      showInfo($('action-error'), t('closed_n', d.closed));
      await refresh(true);
    }));
    // The truth of the queue (task #305): the tasks that wait for a review
    // are compared with the repository. The ones whose work is already
    // applied are closed, the ones whose work is gone are blocked, and the
    // ones that are really waiting keep waiting. The server refuses it from
    // anywhere but this machine (and asks the browser for the CSRF token),
    // so the button is a shortcut, not a new door.
    $('reconcile-queue').addEventListener('click', guarded($('action-error'), async function () {
      if (!(await confirmBox(t('reconcile_confirm')))) return;
      var d = await api('POST', '/api/sessions/reconcile', {});
      var n = (d.applied || []).length, r = (d.reviewable || []).length, g = (d.lost || []).length;
      showInfo($('action-error'), t('reconciled_n', n, r, g));
      await refresh(true);
    }));
    $('resume-form').addEventListener('submit', guarded($('detail-error'), submitResume, { selector: 's-provider' }));
    $('resume-cancel').addEventListener('click', function () { show($('resume-form'), false); });
    $('task-form').addEventListener('submit', guarded($('detail-error'), async function () {
      var paths = $('t-paths').value.split(',').map(function (x) { return x.trim(); }).filter(Boolean);
      var body = { session_id: S.selected, title: $('t-title').value.trim(), prompt: $('t-prompt').value };
      if (paths.length) body.paths_hint = paths;
      await api('POST', '/api/sessions/tasks', body);
      $('t-title').value = ''; $('t-prompt').value = ''; $('t-paths').value = '';
      await refresh(true);
    }));
    $('task-preview').addEventListener('click', guarded($('detail-error'), previewTask));
    $('tasks-more').addEventListener('click', guarded($('detail-error'), async function () { S.taskPages += 1; await loadTasks(); }));
    $('review-accept').addEventListener('click', guarded($('detail-error'), function () { return review('accept'); }));
    $('review-reject').addEventListener('click', guarded($('detail-error'), function () { return review('reject'); }));
    $('diff-load').addEventListener('click', guarded($('detail-error'), loadDiff));
    $('claims-release-all').addEventListener('click', guarded($('detail-error'), async function () {
      if (!(await confirmBox(t('confirm_release_all', S.selected)))) return;
      await api('POST', '/api/sessions/claims/release', { session_id: S.selected });
      await loadDetail();
    }));
    $('message-form').addEventListener('submit', guarded($('detail-error'), async function () {
      await api('POST', '/api/sessions/' + S.selected + '/messages', { body: $('m-body').value });
      $('m-body').value = '';
      await loadFeed('messages');
    }));
    ['events', 'messages', 'inbox'].forEach(function (k) {
      $(k + '-more').addEventListener('click', guarded(k === 'inbox' ? $('global-error') : $('detail-error'),
        function () { return loadFeed(k, true); }));
    });
  }

  // What this OS cannot do (GET /api/platform): say so up front instead of failing later.
  async function loadPlatform() {
    var p = await api('GET', '/api/platform');
    var c = p.code_execution || {};
    var note = $('platform-note');
    if (c.available !== false) { clearError(note); return; }
    note.hidden = false;
    note.textContent = t(c.reason === 'platform_unsupported' ? 'code_off_platform' : 'code_off_sandbox');
    if (c.reason === 'platform_unsupported') {
      var btn = $('session-form').querySelector('button[type="submit"]');
      if (btn) btn.disabled = true;
    }
  }

  // The words arrive over the network: the page paints when they are here,
  // and it paints again when the person changes the language.
  var paintedLocale = null;
  function paint() {
    var loc = locale();
    var changed = loc !== paintedLocale;
    paintedLocale = loc;
    pickLocale();
    translatePage();
    if (changed) refresh(true);
  }

  async function init() {
    if (window._i18n && window._i18n.ready) await window._i18n.ready();
    pickLocale();
    paintedLocale = locale();
    translatePage();
    wire();
    // The platform: if the server does not answer, the page says so (the
    // form still works, but the person must know that the codes may fail).
    try { await loadPlatform(); }
    catch (e) { console.error(e); showError($('platform-note'), asFailure(e)); }
    // Each panel loads on its own: one that fails does not stop the others,
    // and each says what went wrong in its own corner of the page.
    await Promise.all([
      loadRepos().catch(function (e) { console.error(e); showError($('repo-error'), asFailure(e)); }),
      loadPrices().catch(function (e) { console.error(e); showError($('price-error'), asFailure(e)); }),
      loadDefaults().catch(function (e) { console.error(e); showError($('session-error'), asFailure(e)); })
    ]);
    await refresh(true);
    var m = /[?&]session=(\d+)/.exec(location.search);
    // select() reports its own errors: nothing is swallowed here.
    if (m) await select(parseInt(m[1], 10));
    setInterval(refresh, 3000);
    document.body.dataset.ready = '1';
    if (window._i18n && window._i18n.onLocaleChange) {
      window._i18n.onLocaleChange(function () {
        // i18n.js repaints the page right after this: wait for it.
        Promise.resolve().then(paint);
      });
    }
    // The picker of the app tells the page that it changed the language.
    window.addEventListener('localechange', paint);
  }
  window.SessionsUI = { t: t, get lang() { return LANG; }, refresh: refresh, select: select };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
