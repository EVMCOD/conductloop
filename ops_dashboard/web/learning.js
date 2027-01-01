// "Aprendizaje" page (learning PR L3). Talks only to /api/learning/*.
//
// Security rules (enforced by tests/test_learning_ui_static.py):
//   * Server data (answer excerpts, comments, provider/model names, codes) is
//     untrusted: only written with textContent / createTextNode. No innerHTML,
//     outerHTML, insertAdjacentHTML, document.write, eval or string handlers.
// Language: the app's language — the one the person chose, which the app
// keeps in its configuration. The browser's language is only the fallback
// (same rule as provider-errors.js / the BYOK banner).
(function () {
  'use strict';

  var ES = false;
  var L = {
    es: {
      tab_metrics: '¿Aprendo bien?', m_title: '¿Estoy aprendiendo bien?', m_7: '7 días', m_30: '30 días', m_90: '90 días',
      m_hint: 'Calculado solo con los datos de este ordenador. Con un único usuario son tendencias, no estadística: por debajo de 20 respuestas no se saca ninguna conclusión.',
      m_down: '👎 por 100 respuestas', m_with: 'con lecciones', m_without: 'sin lecciones', m_details: 'Detalle', m_settings: 'Ajustes',
      m_ab: 'Prueba A/B local: % de respuestas sin lecciones (0 = apagada)',
      m_curator: 'Curador diario: proponer archivar skills sin uso en 60 días (nunca borra)',
      m_ranker: 'Reordenador de citas',
      m_ranker_hint: 'Aprende de qué cita abres después de cada respuesta y reordena las fuentes de la siguiente. Solo se activa si bate al buscador en una parte de los datos que no usó para entrenar.',
      rk_events: 'clics en citas', rk_state: 'estado', rk_auc: 'AUC', rk_train: 'Entrenar ahora',
      rk_active: 'activo', rk_ready: 'listo para entrenar', rk_collecting: 'recopilando datos',
      rk_need: 'Le faltan datos: necesita {0} respuestas con un clic (llevas {1} clics).',
      rk_trained: 'Entrenado con {0} respuestas ({1} positivos), versión {2}.',
      rk_beat: 'Bate al buscador en la prueba: AUC {0} frente a {1}.',
      rk_nobeat: 'No bate al buscador (AUC {0} frente a {1}): sigue sin activarse.',
      rk_failed: 'No se ha podido entrenar: {0}',
      rk_done: 'Entrenado. AUC {0}.',
      m_n: '{0} (n={1})', m_low: 'poca señal todavía (menos de {0} respuestas)',
      s_downvote_trend_better: 'Los 👎 bajan: {0} → {1} por 100 respuestas.', s_downvote_trend_worse: 'Los 👎 suben: {0} → {1} por 100 respuestas.',
      s_downvote_trend_flat: 'Los 👎 se mantienen ({0} → {1} por 100).', s_downvote_trend_low_signal: 'Tendencia de 👎: poca señal todavía.',
      s_lessons_effect_helps: 'Las respuestas con lecciones reciben menos 👎 ({0} frente a {1} por 100).',
      s_lessons_effect_hurts: 'Las respuestas con lecciones reciben más 👎 ({0} frente a {1} por 100): revisa las lecciones.',
      s_lessons_effect_no_difference: 'Con y sin lecciones, los 👎 son parecidos ({0} frente a {1}).',
      s_lessons_effect_low_signal: 'Efecto de las lecciones: poca señal todavía.',
      s_ab_effect_helps: 'A/B: el grupo con lecciones va mejor ({0} frente a {1} 👎 por 100).',
      s_ab_effect_hurts: 'A/B: el grupo sin lecciones va mejor ({0} frente a {1} 👎 por 100).',
      s_ab_effect_no_difference: 'A/B: sin diferencia clara ({0} frente a {1}).', s_ab_effect_low_signal: 'A/B: poca señal todavía.',
      s_lessons_to_review: '{0} lecciones activas acumulan 👎: revísalas en "Lo que he aprendido".',
      s_unused_skills: '{0} skills sin uso en 60 días: puedes proponer archivarlas.',
      d_lessons: 'Lecciones: {0} activas · {1} archivadas ({2} %) · {3} propuestas', d_lesson: 'L{0}: {1} usos · {2} respuestas · {3} 👎',
      d_skills: 'Skills: {0} indexadas · {1} activaciones · {2} sin uso', d_props: 'Propuestas de skills: {0} aprobadas · {1} rechazadas ({2} % aprobadas) · ~{3} €',
      d_skill_delta: 'Diferencia con/sin skill: necesita evals en vivo (todavía no disponibles).',
      d_sessions: 'Sesiones: {0} % de tareas aceptadas a la primera (n={1})', d_sessions_ba: 'Antes de las lecciones: {0} % (n={1}) · después: {2} % (n={3})',
      d_sessions_na: 'Sesiones: no disponibles en esta versión.', d_evals: 'Evals offline (referencia): {0} ({1}/{2})', d_evals_na: 'Evals offline: no incluidas.',
      d_ab: 'A/B: con lecciones {0} · sin lecciones {1}', saved: 'Guardado.',
      tab_lessons: 'Lo que he aprendido', tab_skills: 'Skills', tab_feedback: 'Valoraciones', tab_failures: 'Fallos', tab_evals: 'Evals',
      nav_brain: 'Brain', evals: 'Evals', read_only: 'solo lectura',
      evals_hint: 'Casos de evaluación offline (respuestas grabadas, sin red ni claves). Esta página solo los muestra: no ejecuta nada ni llama a ningún modelo.',
      evals_none: 'Esta instalación no incluye los casos de evaluación (solo vienen con el código fuente). No hay nada que mostrar.',
      evals_no_harness: 'Casos encontrados en {0}. El arnés para ejecutarlos todavía no está en esta versión; aquí solo se leen los ficheros.',
      evals_harness: 'Casos en {0}. Para ejecutarlos (offline, sin claves) usa la terminal:',
      evals_score: 'puntuación de referencia', evals_passed: 'casos que pasan', evals_suites: 'suites',
      evals_cases: '{0} casos · {1} obligatorios', evals_baseline: 'referencia: {0}/{1} ({2})',
      evals_required: 'obligatorio', evals_pass: 'pasa', evals_fail: 'falla', evals_runs: 'Ejecuciones locales',
      evals_no_runs: 'Sin ejecuciones locales (las evals en vivo llegarán en otra versión).',
      sp_title: 'Skills propuestas', sp_curator: 'Buscar skills sin uso (60 días)',
      sp_hint: 'El agente solo propone. Nada se escribe en tu vault hasta que apruebas, y solo se proponen skills cuando pulsas un botón. Las skills sin uso nunca se borran: como mucho se propone archivarlas.',
      sp_note: 'Nota del vault', sp_folder: 'Carpeta local', sp_ref_ph: 'nota del vault (Carpeta/Nota.md) o carpeta local',
      sp_mode_h: 'Borrador sin IA', sp_mode_o: 'Con Ollama', sp_create: 'Crear skill desde…', sp_none: 'No hay propuestas pendientes.',
      sp_counts: '{0} pendientes', sp_a_create: 'nueva', sp_a_patch: 'mejora', sp_a_archive: 'archivar', sp_a_delete: 'borrar (a la papelera)',
      st_pending: 'pendiente', st_approved: 'aprobada', st_superseded: 'sustituida', st_failed: 'fallida',
      sp_blocked: 'Bloqueada por el linter: edítala antes de aprobar.', sp_stale: 'La skill cambió desde la propuesta: al aprobar fallará; vuelve a proponerla.',
      sp_save: 'Guardar cambios', sp_reject_why: 'Motivo del rechazo (opcional):', sp_none_made: 'No hay skills sin uso desde hace {0} días.',
      sp_made: 'Propuestas creadas: {0}. Revísalas en "Skills propuestas".', sp_from_conv: 'Crear skill (mismo modelo)', sp_from_conv_o: 'Crear skill (Ollama)',
      sp_improve: 'Mejorar skill', sp_improve_o: 'Mejorar (Ollama)', sp_pick: '— skill —', sp_archive: 'Proponer archivar', sp_delete: 'Proponer borrar',
      sp_send_warn: 'Se enviará el contexto a {0} para redactar la propuesta (tope {1} €). ¿Seguir?', sp_same_model: 'ese mismo proveedor (el de la respuesta)',
      sp_dup: 'Ya existía una propuesta igual (pendiente o rechazada).', sp_written: 'Escrita en {0}',
      lessons: 'Lo que he aprendido', lessons_enabled: 'Usar lecciones en las respuestas',
      lessons_hint: 'Reglas que tú apruebas. Nada se activa solo: cada propuesta espera tu aprobación y solo se crean cuando pulsas un botón.',
      lessons_mirror: 'Copia de solo lectura en el vault', caps: 'máx. {0} lecciones · ~{1} tokens',
      counts: '{0} propuestas · {1} activas', budget: 'Presupuesto por propuesta con IA (EUR)', save: 'Guardar',
      filter_all: 'Todas', filter_active: 'Activas', filter_pending: 'Pendientes',
      filter_label: 'Filtrar lecciones y observaciones',
      filter_hint: 'El filtro estrecha las lecciones de abajo y las observaciones de la izquierda.',
      search_ph: 'Busca por texto, regla o categoría', search_label: 'Buscar lecciones y observaciones',
      no_lessons_match: 'Ninguna lección coincide con el filtro.',
      no_observations_match: 'Ninguna observación coincide con el filtro.',
      price_provider: 'proveedor', price_model: 'modelo', price_in: '€ entrada / 1M', price_out: '€ salida / 1M',
      price_save: 'Guardar precio', prices_lbl: 'Precios: {0}', no_prices: 'Sin precios: las propuestas con IA de pago se bloquean (Ollama es gratis).',
      lesson_new_ph: 'Nueva lección…', scope_ph: 'global · project:clave · repo:/ruta', lesson_add: 'Añadir',
      no_lessons: 'Aún no hay lecciones.', approve: 'Aprobar', reject: 'Rechazar', archive: 'Archivar', edit: 'Editar',
      save_version: 'Guardar como nueva versión', uses: '{0} usos', review_lbl: '👎 en {0} respuestas que usaron esta lección: revísala',
      st_proposed: 'propuesta', st_active: 'activa', st_rejected: 'rechazada', st_archived: 'archivada',
      src_feedback: '👎', src_correction: 'corrección', src_manual: 'manual', src_session_review: 'revisión de sesión',
      propose_h: 'Proponer lección (sin IA)', propose_llm: 'Proponer con el mismo modelo', propose_ollama: 'Proponer con Ollama',
      find_corrections: 'Buscar correcciones', proposed_ok: 'Propuesta creada; revísala en "Lo que he aprendido".',
      no_corrections: 'No he encontrado correcciones en esa conversación.', cost: '~{0} €',
      skills: 'Skills', reindex: 'Reindexar', no_skills: 'No hay skills indexadas.',
      skills_hint: 'Skills en formato agentskills.io. Viven en tu vault (carpeta skills); nunca se descargan de Internet y sus scripts nunca se ejecutan.',
      skills_external: 'Leer también ~/.agents/skills y ~/.claude/skills (solo lectura)',
      skills_vault: 'Carpeta: {0}', enabled_lbl: 'activa', invalid: 'no válida', activations: '{0} usos',
      export_skill: 'Exportar a ~/.agents/skills', exported_skill: 'Exportada a {0}',
      import_skill: 'Importar desde una carpeta', import_skill_ph: '/ruta/a/la/carpeta-skill',
      import_skill_hint: 'Carpeta local con SKILL.md (formato agentskills.io). Se valida y se copia a tu vault. Los scripts nunca se ejecutan.',
      imported_skill: 'Importada a {0}',
      import_url: 'Revisar desde una URL', import_url_ph: 'dirección de GitHub o un .zip / .tar.gz',
      import_url_hint: 'Solo direcciones https públicas: una carpeta de GitHub (tree o blob) o un .zip / .tar.gz. Se descarga a un área temporal, se valida, y no entra en tu vault hasta que apruebas. Los scripts nunca se ejecutan.',
      url_review: 'Revisar esta skill', url_approve: 'Aprobar e importar', url_discard: 'Descartar',
      url_scripts: 'Esta carpeta incluye scripts; se copiarán como ficheros y nunca se ejecutarán.',
      url_imported: 'Importada a {0}', url_discarded: 'Descartada.',
      url_files: '{0} ficheros', url_from: 'Origen: {0}',
      reindexed: 'Reindexadas: {0}',
      trusted_repos: 'Repos de confianza',
      trusted_hint: 'Marcar un repo como de confianza le da al agente que trabaja en él dos cosas: las skills de <repo>/.agents/skills y el acceso a tus apps conectadas (Gmail, GitHub, Slack…). Puede leerlas; para escribir necesita tu confirmación. Desactivado por defecto.',
      trust_ph: '/ruta/al/repo', trust_add: 'Confiar', untrust: 'Quitar', no_trusted: 'Ningún repo marcado.',
      s_vault: 'vault', s_agents_dir: '~/.agents', s_claude_dir: '~/.claude', s_project: 'proyecto',
      title: 'Aprendizaje',
      subtitle: 'Lo que le has dicho a ConductLoop sobre sus respuestas. Todo se guarda solo en este ordenador.',
      nav_home: 'Panel', nav_ai: 'Conectar IA', summary: 'Resumen', failures_short: 'fallos',
      recent_lessons: 'Últimas lecciones aprendidas',
      recent_lessons_empty: 'Ninguna sesión se ha bloqueado todavía.',
      approve_lesson: 'Aprobar como lección',
      discard: 'Descartar',
      privacy: 'Privacidad',
      privacy_feedback: 'Las valoraciones 👍/👎 se guardan siempre en local cuando las pulsas. Nunca se envían a ningún sitio.',
      failure_toggle: 'Registrar fallos en este ordenador',
      failure_hint: 'Desactivado por defecto. Solo guarda códigos de error (proveedor, modelo, tipo), nunca preguntas, respuestas ni notas. Se borran a los 30 días; al desactivarlo se borra todo.',
      export: 'Exportar a un fichero local', export_comments: 'incluir comentarios',
      exported: 'Exportado (no se ha enviado a ningún sitio): {0}',
      feedback: 'Valoraciones', all: 'Todas', delete: 'Borrar',
      no_feedback: 'Aún no hay valoraciones. Usa 👍/👎 bajo las respuestas del Brain.',
      failures: 'Registro de fallos', clear: 'Borrar todo', when: 'Cuándo', kind: 'Tipo', code: 'Código',
      provider: 'Proveedor', model: 'Modelo', no_failures: 'Sin fallos registrados.',
      failures_off: 'El registro de fallos está desactivado.',
      confirm_clear: '¿Borrar todo el registro de fallos?', error: 'Error: {0}',
      err_network: 'No se pudo contactar con el servidor local.',
      err_http: 'El servidor respondió con un error (HTTP {0}).',
      err_request: 'No se pudo completar la petición: {0}',
      err_unknown: 'Algo ha salido mal.',
      dlg_confirm: 'Confirmar', dlg_cancel: 'Cancelar', dlg_ok: 'Aceptar',
      r_wrong: 'incorrecta', r_missing_citation: 'falta cita', r_bad_citation: 'cita errónea',
      r_outdated: 'desactualizada', r_style: 'estilo', r_unsafe: 'insegura', r_other: 'otro',
      k_provider_error: 'proveedor', k_timeout: 'tiempo agotado', k_broken_citation: 'cita rota',
      k_tool_error: 'herramienta', k_budget: 'presupuesto', k_eval_regression: 'regresión de eval',
      impact_hint: 'Impacto: de las tareas que llevaron cada regla, cuántas salieron bien. Una tarea que alguien tuvo que rescatar no cuenta como un éxito de la regla. Con menos de 10 tareas es una tendencia, no una estadística.',
      impact_summary: 'Impacto de las reglas: {0} tareas · {1} ayudaron · {2} neutrales ({3} %)',
      impact_summary_rescued: 'Impacto de las reglas: {0} tareas · {1} ayudaron · {2} neutrales · {3} rescatadas ({4} %)',
      impact_none: 'Todavía ninguna tarea ha llevado una regla: no hay impacto que medir.',
      impact_badge: '{0} ayudaron · {1} neutrales · {2} tareas',
      impact_badge_rescued: '{0} ayudaron · {1} neutrales · {2} rescatadas · {3} tareas',
      impact_rate: '{0} % de las tareas salieron bien sin rescate',
      impact_low: 'poca señal todavía',
      impact_retired: '{0} reglas retiradas',
      rule_retired: 'retirada',
      rule_retired_why: 'retirada el {0}: {1} tareas · {2} % · {3} rescatadas',
      rule_undo: 'Deshacer',
      verdict_helps: 'ayuda',
      verdict_does_not_help: 'no ayuda',
      verdict_not_enough_tasks: 'poca señal',
      verdict_not_measured: 'sin medir',
      verdict_filter_label: 'Filtrar reglas por veredicto',
      verdict_all: 'Todas',
      verdict_helpful: 'Ayudan',
      verdict_hurting: 'Estorban',
      verdict_disabled: 'Desactivadas',
      verdict_filter_hint: 'El filtro dice qué reglas están trabajando: las que ayudan, las que estorban y las que has apagado.',
      rule_disable: 'Desactivar',
      rule_enable: 'Activar',
      st_disabled: 'desactivada',
      rule_disabled_msg: 'Regla desactivada: ya no entra en el prompt.',
      rule_enabled_msg: 'Regla activada: vuelve al prompt.',
      trend_title: 'La tendencia del bucle',
      evals_history: 'La historia de las evals',
      evals_history_status: '{0} ejecuciones guardadas · {1} semanas',
      evals_history_none: 'Todavía no se ha guardado ninguna corrida de las evals.',
      history_title: 'La vida de las reglas',
      history_hint: 'El veredicto de cada regla, semana a semana: una regla que ayudaba y ha dejado de ayudar se ve aquí, y el número único del informe no lo enseña. Debajo, los fallos del periodo agrupados: lo que se repite es lo que nunca se convirtió en regla.',
      history_none: 'Ninguna regla ha sido medida todavía.',
      history_status: '{0} semanas medidas',
      history_no_verdict: 'sin veredicto',
      history_times: '{0} veces',
      history_became: 'se convirtió en regla',
      history_dismissed: 'descartada',
      history_no_failures: 'No ha fallado nada en este periodo.',
      failures_title: 'Los fallos del periodo',
      trend_hint: 'Los números del bucle, semana a semana: cuántas tareas salieron por su cuenta, cuántas hubo que llevar a mano y lo que costó la semana. Una semana con más rescatas es una semana peor.',
      trend_week: 'Semana', trend_own: 'Salieron por su cuenta', trend_rescued: 'Rescatas a mano',
      trend_closed: 'Tareas cerradas', trend_cost: 'Coste', trend_direction: 'Tendencia',
      trend_none: 'El bucle todavía no ha escrito ninguna noche: empieza a medirse a partir de hoy.',
      trend_status: '{0} noches escritas, del {1} al {2}.',
      trend_one_week: 'Una sola semana no es una tendencia: hace falta otra.',
      trend_better: 'Mejor', trend_worse: 'Peor', trend_flat: 'Igual',
      trend_nothing: 'Nada', trend_unknown: 'Sin comparación',
      trend_reason_nothing: 'esa semana no pasó nada',
      trend_reason_nocomparison: 'no hay una semana anterior con la que comparar',
      trend_reason_more_rescues: 'más rescatas que la semana anterior ({0} frente a {1})',
      trend_reason_fewer_rescues: 'menos rescatas que la semana anterior ({0} frente a {1})',
      trend_reason_higher_share: 'más tareas salieron por su cuenta ({0} % frente a {1} %)',
      trend_reason_lower_share: 'menos tareas salieron por su cuenta ({0} % frente a {1} %)',
      trend_reason_same: 'igual que la semana anterior',
      trend_missing: 'Estas noches no se pudieron escribir, así que no tienen números: {0}.',
      trend_week_label: 'del {0} al {1}',
      trend_nights: '{0} noches'
    },
    en: {
      tab_metrics: 'Am I learning?', m_title: 'Am I learning well?', m_7: '7 days', m_30: '30 days', m_90: '90 days',
      m_hint: 'Computed only from the data on this computer. With a single user these are trends, not statistics: below 20 answers no conclusion is drawn.',
      m_down: '👎 per 100 answers', m_with: 'with lessons', m_without: 'without lessons', m_details: 'Details', m_settings: 'Settings',
      m_ab: 'Local A/B test: % of answers without lessons (0 = off)',
      m_curator: 'Daily curator: propose archiving skills unused for 60 days (never deletes)',
      m_ranker: 'Citation re-ranker',
      m_ranker_hint: 'It learns which citation you open after each answer and reorders the sources of the next one. It only activates if it beats the search on a part of the data it did not train on.',
      rk_events: 'citation clicks', rk_state: 'status', rk_auc: 'AUC', rk_train: 'Train now',
      rk_active: 'active', rk_ready: 'ready to train', rk_collecting: 'collecting data',
      rk_need: 'It needs more data: {0} answers with a click (you have {1} clicks).',
      rk_trained: 'Trained on {0} answers ({1} positives), version {2}.',
      rk_beat: 'It beats the search on the test: AUC {0} vs {1}.',
      rk_nobeat: 'It does not beat the search (AUC {0} vs {1}): still inactive.',
      rk_failed: 'Could not train: {0}',
      rk_done: 'Trained. AUC {0}.',
      m_n: '{0} (n={1})', m_low: 'too little signal yet (fewer than {0} answers)',
      s_downvote_trend_better: '👎 are going down: {0} → {1} per 100 answers.', s_downvote_trend_worse: '👎 are going up: {0} → {1} per 100 answers.',
      s_downvote_trend_flat: '👎 are stable ({0} → {1} per 100).', s_downvote_trend_low_signal: '👎 trend: too little signal yet.',
      s_lessons_effect_helps: 'Answers with lessons get fewer 👎 ({0} vs {1} per 100).',
      s_lessons_effect_hurts: 'Answers with lessons get more 👎 ({0} vs {1} per 100): review your lessons.',
      s_lessons_effect_no_difference: 'With and without lessons, 👎 are similar ({0} vs {1}).',
      s_lessons_effect_low_signal: 'Effect of lessons: too little signal yet.',
      s_ab_effect_helps: 'A/B: the lessons group does better ({0} vs {1} 👎 per 100).',
      s_ab_effect_hurts: 'A/B: the no-lessons group does better ({0} vs {1} 👎 per 100).',
      s_ab_effect_no_difference: 'A/B: no clear difference ({0} vs {1}).', s_ab_effect_low_signal: 'A/B: too little signal yet.',
      s_lessons_to_review: '{0} active lessons collect 👎: review them in "What I have learned".',
      s_unused_skills: '{0} skills unused for 60 days: you can propose archiving them.',
      d_lessons: 'Lessons: {0} active · {1} archived ({2} %) · {3} proposed', d_lesson: 'L{0}: {1} uses · {2} answers · {3} 👎',
      d_skills: 'Skills: {0} indexed · {1} activations · {2} unused', d_props: 'Skill proposals: {0} approved · {1} rejected ({2} % approved) · ~{3} €',
      d_skill_delta: 'With/without skill difference: needs live evals (not available yet).',
      d_sessions: 'Sessions: {0} % of tasks accepted on the first try (n={1})', d_sessions_ba: 'Before lessons: {0} % (n={1}) · after: {2} % (n={3})',
      d_sessions_na: 'Sessions: not available in this version.', d_evals: 'Offline evals (baseline): {0} ({1}/{2})', d_evals_na: 'Offline evals: not included.',
      d_ab: 'A/B: with lessons {0} · without lessons {1}', saved: 'Saved.',
      tab_lessons: 'What I have learned', tab_skills: 'Skills', tab_feedback: 'Ratings', tab_failures: 'Failures', tab_evals: 'Evals',
      nav_brain: 'Brain', evals: 'Evals', read_only: 'read only',
      evals_hint: 'Offline evaluation cases (recorded answers, no network, no keys). This page only shows them: it runs nothing and calls no model.',
      evals_none: 'This installation does not include the evaluation cases (they only ship with the source code). Nothing to show.',
      evals_no_harness: 'Cases found in {0}. The harness that runs them is not in this version yet; this page only reads the files.',
      evals_harness: 'Cases in {0}. To run them (offline, no keys) use the terminal:',
      evals_score: 'baseline score', evals_passed: 'cases passing', evals_suites: 'suites',
      evals_cases: '{0} cases · {1} required', evals_baseline: 'baseline: {0}/{1} ({2})',
      evals_required: 'required', evals_pass: 'passes', evals_fail: 'fails', evals_runs: 'Local runs',
      evals_no_runs: 'No local runs (live evals arrive in a later version).',
      sp_title: 'Proposed skills', sp_curator: 'Find unused skills (60 days)',
      sp_hint: 'The agent only proposes. Nothing is written to your vault until you approve, and skills are only proposed when you click a button. Unused skills are never deleted: at most, archiving is proposed.',
      sp_note: 'Vault note', sp_folder: 'Local folder', sp_ref_ph: 'vault note (Folder/Note.md) or local folder',
      sp_mode_h: 'Draft without AI', sp_mode_o: 'With Ollama', sp_create: 'Create skill from…', sp_none: 'No pending proposals.',
      sp_counts: '{0} pending', sp_a_create: 'new', sp_a_patch: 'improvement', sp_a_archive: 'archive', sp_a_delete: 'delete (to trash)',
      st_pending: 'pending', st_approved: 'approved', st_superseded: 'superseded', st_failed: 'failed',
      sp_blocked: 'Blocked by the linter: edit it before approving.', sp_stale: 'The skill changed since this proposal: approving will fail; propose it again.',
      sp_save: 'Save changes', sp_reject_why: 'Reason for rejecting (optional):', sp_none_made: 'No skills unused for {0} days.',
      sp_made: 'Proposals created: {0}. Review them in "Proposed skills".', sp_from_conv: 'Create skill (same model)', sp_from_conv_o: 'Create skill (Ollama)',
      sp_improve: 'Improve skill', sp_improve_o: 'Improve (Ollama)', sp_pick: '— skill —', sp_archive: 'Propose archiving', sp_delete: 'Propose deleting',
      sp_send_warn: 'The context will be sent to {0} to write the proposal (cap {1} €). Continue?', sp_same_model: 'the same provider as the answer',
      sp_dup: 'An identical proposal already existed (pending or rejected).', sp_written: 'Written to {0}',
      lessons: 'What I have learned', lessons_enabled: 'Use lessons in answers',
      lessons_hint: 'Rules you approve. Nothing activates itself: every proposal waits for your approval and is only created when you click a button.',
      lessons_mirror: 'Read-only copy in the vault', caps: 'max {0} lessons · ~{1} tokens',
      counts: '{0} proposed · {1} active', budget: 'Budget per AI proposal (EUR)', save: 'Save',
      filter_all: 'All', filter_active: 'Active', filter_pending: 'Pending',
      filter_label: 'Filter lessons and observations',
      filter_hint: 'The filter narrows the lessons below and the observations on the left.',
      search_ph: 'Search by text, rule or category', search_label: 'Search lessons and observations',
      no_lessons_match: 'No lesson matches this filter.',
      no_observations_match: 'No observation matches this filter.',
      price_provider: 'provider', price_model: 'model', price_in: '€ in / 1M', price_out: '€ out / 1M',
      price_save: 'Save price', prices_lbl: 'Prices: {0}', no_prices: 'No prices: paid AI proposals are blocked (Ollama is free).',
      lesson_new_ph: 'New lesson…', scope_ph: 'global · project:key · repo:/path', lesson_add: 'Add',
      no_lessons: 'No lessons yet.', approve: 'Approve', reject: 'Reject', archive: 'Archive', edit: 'Edit',
      save_version: 'Save as new version', uses: '{0} uses', review_lbl: '👎 on {0} answers that used this lesson: review it',
      st_proposed: 'proposed', st_active: 'active', st_rejected: 'rejected', st_archived: 'archived',
      src_feedback: '👎', src_correction: 'correction', src_manual: 'manual', src_session_review: 'session review',
      propose_h: 'Propose lesson (no AI)', propose_llm: 'Propose with the same model', propose_ollama: 'Propose with Ollama',
      find_corrections: 'Find corrections', proposed_ok: 'Proposal created; review it under "What I have learned".',
      no_corrections: 'No corrections found in that conversation.', cost: '~{0} €',
      skills: 'Skills', reindex: 'Reindex', no_skills: 'No skills indexed.',
      skills_hint: 'agentskills.io-format skills. They live in your vault (skills folder); never downloaded from the Internet and their scripts are never run.',
      skills_external: 'Also read ~/.agents/skills and ~/.claude/skills (read only)',
      skills_vault: 'Folder: {0}', enabled_lbl: 'enabled', invalid: 'invalid', activations: '{0} uses',
      export_skill: 'Export to ~/.agents/skills', exported_skill: 'Exported to {0}',
      import_skill: 'Import from a folder', import_skill_ph: '/path/to/the/skill-folder',
      import_skill_hint: 'A local folder with SKILL.md (agentskills.io format). It is validated and copied into your vault. Scripts are never run.',
      imported_skill: 'Imported to {0}',
      import_url: 'Review from a URL', import_url_ph: 'a GitHub address or a .zip / .tar.gz',
      import_url_hint: 'Public https addresses only: a GitHub tree or blob folder, or a .zip / .tar.gz. It is downloaded into a staging area, validated, and does not enter your vault until you approve. Scripts are never run.',
      url_review: 'Review this skill', url_approve: 'Approve and import', url_discard: 'Discard',
      url_scripts: 'This folder includes scripts; they will be copied as files and never run.',
      url_imported: 'Imported to {0}', url_discarded: 'Discarded.',
      url_files: '{0} files', url_from: 'From {0}',
      reindexed: 'Reindexed: {0}',
      trusted_repos: 'Trusted repos',
      trusted_hint: 'Marking a repo as trusted gives the agent working in it two things: the skills in <repo>/.agents/skills, and access to your connected apps (Gmail, GitHub, Slack…). It can read them; to write it needs your confirmation. Off by default.',
      trust_ph: '/path/to/repo', trust_add: 'Trust', untrust: 'Remove', no_trusted: 'No repo marked.',
      s_vault: 'vault', s_agents_dir: '~/.agents', s_claude_dir: '~/.claude', s_project: 'project',
      title: 'Learning',
      subtitle: 'What you told ConductLoop about its answers. Everything stays on this computer.',
      nav_home: 'Dashboard', nav_ai: 'Connect AI', summary: 'Summary', failures_short: 'failures',
      recent_lessons: 'Latest lessons learned',
      recent_lessons_empty: 'No session has been blocked yet.',
      approve_lesson: 'Approve as a lesson',
      discard: 'Discard',
      privacy: 'Privacy',
      privacy_feedback: '👍/👎 ratings are always stored locally when you click them. They are never sent anywhere.',
      failure_toggle: 'Log failures on this computer',
      failure_hint: 'Off by default. Stores error codes only (provider, model, kind), never questions, answers or notes. Deleted after 30 days; turning it off deletes everything.',
      export: 'Export to a local file', export_comments: 'include comments',
      exported: 'Exported (nothing was sent anywhere): {0}',
      feedback: 'Ratings', all: 'All', delete: 'Delete',
      no_feedback: 'No ratings yet. Use 👍/👎 under Brain answers.',
      failures: 'Failure log', clear: 'Clear all', when: 'When', kind: 'Kind', code: 'Code',
      provider: 'Provider', model: 'Model', no_failures: 'No failures logged.',
      failures_off: 'The failure log is off.',
      confirm_clear: 'Delete the whole failure log?', error: 'Error: {0}',
      err_network: 'Could not reach the local server.',
      err_http: 'The server answered with an error (HTTP {0}).',
      err_request: 'The request could not be completed: {0}',
      err_unknown: 'Something went wrong.',
      dlg_confirm: 'Confirm', dlg_cancel: 'Cancel', dlg_ok: 'Accept',
      r_wrong: 'wrong', r_missing_citation: 'missing citation', r_bad_citation: 'bad citation',
      r_outdated: 'outdated', r_style: 'style', r_unsafe: 'unsafe', r_other: 'other',
      k_provider_error: 'provider', k_timeout: 'timeout', k_broken_citation: 'broken citation',
      k_tool_error: 'tool', k_budget: 'budget', k_eval_regression: 'eval regression',
      impact_hint: 'Impact: of the tasks that carried each rule, how many went through. A task that somebody had to rescue is not a success of the rule. Under 10 tasks it is a trend, not statistics.',
      impact_summary: 'Impact of the rules: {0} tasks · {1} helped · {2} neutral ({3} %)',
      impact_summary_rescued: 'Impact of the rules: {0} tasks · {1} helped · {2} neutral · {3} rescued ({4} %)',
      impact_none: 'No task has carried a rule yet: there is no impact to measure.',
      impact_badge: '{0} helped · {1} neutral · {2} tasks',
      impact_badge_rescued: '{0} helped · {1} neutral · {2} rescued · {3} tasks',
      impact_rate: '{0} % of the tasks went through without a rescue',
      impact_low: 'too little signal yet',
      impact_retired: '{0} rules retired',
      rule_retired: 'retired',
      rule_retired_why: 'retired on {0}: {1} tasks · {2} % · {3} rescued',
      rule_undo: 'Undo',
      verdict_helps: 'helps',
      verdict_does_not_help: 'does not help',
      verdict_not_enough_tasks: 'too little signal',
      verdict_not_measured: 'not measured',
      verdict_filter_label: 'Filter rules by verdict',
      verdict_all: 'All',
      verdict_helpful: 'Helpful',
      verdict_hurting: 'Hurting',
      verdict_disabled: 'Disabled',
      verdict_filter_hint: 'The filter says which rules are working: the ones that help, the ones that get in the way and the ones you turned off.',
      rule_disable: 'Disable',
      rule_enable: 'Enable',
      st_disabled: 'disabled',
      rule_disabled_msg: 'Rule disabled: it no longer goes into the prompt.',
      rule_enabled_msg: 'Rule enabled: it goes into the prompt again.',
      trend_title: 'The trend of the loop',
      evals_history: 'The history of the evals',
      evals_history_status: '{0} runs kept · {1} weeks',
      evals_history_none: 'No run of the evals has been kept yet.',
      history_title: 'The life of the rules',
      history_hint: 'The verdict of every rule, week by week: a rule that helped and stopped helping shows here, and the single number of the report does not show it. Below, the failures of the period grouped: what repeats is what never became a rule.',
      history_none: 'No rule has been measured yet.',
      history_status: '{0} weeks measured',
      history_no_verdict: 'no verdict',
      history_times: '{0} times',
      history_became: 'became a rule',
      history_dismissed: 'dismissed',
      history_no_failures: 'Nothing failed in this period.',
      failures_title: 'The failures of the period',
      trend_hint: 'The numbers of the loop, week by week: how many tasks came through on their own, how many had to be carried by hand and what the week cost. A week with more rescues is a worse week.',
      trend_week: 'Week', trend_own: 'Came through on their own', trend_rescued: 'Rescued by hand',
      trend_closed: 'Tasks closed', trend_cost: 'Cost', trend_direction: 'Trend',
      trend_none: 'The loop has not written down a night yet: it starts measuring from today.',
      trend_status: '{0} nights written down, from {1} to {2}.',
      trend_one_week: 'One week alone is not a trend: it needs another one.',
      trend_better: 'Better', trend_worse: 'Worse', trend_flat: 'The same',
      trend_nothing: 'Nothing', trend_unknown: 'Nothing to compare with',
      trend_reason_nothing: 'nothing happened that week',
      trend_reason_nocomparison: 'there is no week before it to compare with',
      trend_reason_more_rescues: 'more rescues than the week before ({0} vs {1})',
      trend_reason_fewer_rescues: 'fewer rescues than the week before ({0} vs {1})',
      trend_reason_higher_share: 'more tasks came through on their own ({0} % vs {1} %)',
      trend_reason_lower_share: 'fewer tasks came through on their own ({0} % vs {1} %)',
      trend_reason_same: 'the same as the week before',
      trend_missing: 'These nights could not be written, so they have no numbers: {0}.',
      trend_week_label: 'from {0} to {1}',
      trend_nights: '{0} nights'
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
  // The words of the page: its dictionary (i18n/learning.*.json) when it has
  // arrived, the copy written in this file when it has not.
  function t(key) {
    var full = key.indexOf('.') >= 0 ? key : 'learning.' + key;
    var s = null;
    var i18n = window._i18n;
    if (i18n && typeof i18n.t === 'function') {
      var v = i18n.t(full);
      if (v && v !== full) s = v;
    }
    if (s === null) {
      var k = full.slice('learning.'.length);
      s = Object.prototype.hasOwnProperty.call(T, k) ? T[k] : key;
    }
    for (var i = 1; i < arguments.length; i++) s = s.replace('{' + (i - 1) + '}', String(arguments[i]));
    return s;
  }
  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = String(text);
    return e;
  }
  function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }
  function fmtTime(sec) {
    try { return new Date(sec * 1000).toLocaleString(ES ? 'es-ES' : 'en-US'); } catch (e) { return String(sec); }
  }
  function showError(err) {
    var g = $('global-error');
    // The message is always a sentence the person can read: the error of
    // the request (already written in their language) or, if something else
    // went wrong, a generic one. Never "undefined".
    var msg = (err && err.message) ? err.message : String(err || '');
    g.textContent = t('error', msg || t('err_unknown'));
    g.hidden = false;
  }

  // The one door to the server: the status is checked before the body is
  // used, and the body is parsed inside a try, so an answer that is not
  // JSON (the error page of a proxy) is an error and not a crash.
  async function api(method, path, body) {
    var opts = { method: method, headers: {} };
    if (body !== undefined) { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body); }
    var r;
    // No network: the answer never arrives. The page says so.
    try { r = await fetch(path, opts); } catch (e) { throw new Error(t('err_network')); }
    var data = null;
    try { data = await r.json(); } catch (e) { data = null; }
    if (!r.ok) throw new Error(t('err_http', r.status));
    if (!data) throw new Error(t('err_http', r.status));
    if (data.ok === false) {
      var detail = String(data.message || data.error || '');
      throw new Error(detail ? t('err_request', detail) : t('err_http', r.status));
    }
    return data;
  }

  function applyI18n() {
    document.documentElement.lang = ES ? 'es' : 'en';
    document.title = t('title') + ' — ConductLoop';
    var nodes = document.querySelectorAll('[data-i18n]');
    for (var i = 0; i < nodes.length; i++) nodes[i].textContent = t(nodes[i].getAttribute('data-i18n'));
    var ph = document.querySelectorAll('[data-i18n-ph]');
    for (var j = 0; j < ph.length; j++) ph[j].setAttribute('placeholder', t(ph[j].getAttribute('data-i18n-ph')));
    // The label of a group (the filter bar) is also a word of the page.
    var labels = document.querySelectorAll('[data-i18n-label]');
    for (var k = 0; k < labels.length; k++) labels[k].setAttribute('aria-label', t(labels[k].getAttribute('data-i18n-label')));
  }

  // ---- The quick filter of the page (task #65) ----
  // The lessons and the observations are already loaded: the pills and the
  // search only narrow what is on the page. Nothing is asked to the server.
  //
  // The pills, in the order they are shown (and the only filters the page
  // knows: a pill with any other name does nothing):
  //   all      — every lesson and every observation.
  //   active   — the rules that are already in force (and the ones to review).
  //   pending  — what waits for the person: the proposals and the new
  //              observations of the sessions.
  var FILTERS = ['all', 'active', 'pending'];
  // What the server sent the last time, so the filter can narrow it again
  // without asking again.
  var VIEW = { lessons: [], review: [], observations: [] };
  // What the person chose: the pill and what was typed.
  var FILTER = { pill: 'all', query: '' };

  // ---- The verdict of the rules (task #185) ----
  // Which rules are helping and which ones are getting in the way. The
  // measurement is already on the page (the report of the impact), so the
  // pills narrow the rules that are loaded: nothing is asked to the server.
  //
  // The pills, in the order they are shown (and the only ones the page
  // knows: a pill with any other name does nothing):
  //   all      — every rule.
  //   helpful  — the rules the measurement says carry the tasks.
  //   hurting  — the rules the measurement says do not carry them (the noise).
  //   disabled — the rules the person turned off with one click.
  var VERDICTS = ['all', 'helpful', 'hurting', 'disabled'];
  // The verdict the person chose.
  var VERDICT = { pill: 'all' };

  // The category of a rule: what the measurement says about it and whether
  // it is in force. A rule that is off is not helping and not hurting: it
  // is off. A rule the measurement retired is the noise it was.
  function ruleCategory(l) {
    if (l.status === 'disabled') return 'disabled';
    var it = IMPACT.byKey['lesson:' + l.id];
    var verdict = it ? it.verdict : '';
    if (verdict === 'does_not_help') return 'hurting';
    if (verdict === 'helps') return 'helpful';
    return 'other';
  }

  // Does the rule belong to the verdict the person chose?
  function ruleVerdictMatches(l) {
    if (VERDICT.pill === 'all') return true;
    return ruleCategory(l) === VERDICT.pill;
  }

  // The lessons the page shows: the ones of the chosen pill that also match
  // what was typed. The server sends them ordered (proposed first, then
  // active, then the rest), and the page keeps that order.
  function visibleLessons() {
    var list = VIEW.lessons.slice();
    if (FILTER.pill === 'active') {
      list = list.filter(function (l) { return l.status === 'active'; });
    } else if (FILTER.pill === 'pending') {
      list = list.filter(function (l) { return l.status === 'proposed'; });
    }
    var q = (FILTER.query || '').trim().toLowerCase();
    if (q) list = list.filter(function (l) { return lessonMatches(l, q); });
    return list;
  }

  // The observations of the sessions: they are the pending ones (the server
  // does not offer again the ones that became a lesson or were thrown away).
  // The "active" pill is about the rules that are already in force, so it
  // leaves them out.
  function visibleObservations() {
    if (FILTER.pill === 'active') return [];
    var list = VIEW.observations.slice();
    var q = (FILTER.query || '').trim().toLowerCase();
    if (q) list = list.filter(function (it) { return observationMatches(it, q); });
    return list;
  }

  // The lessons that collected a 👎: they are active ones, so the "active"
  // pill keeps them and the "pending" one leaves them out.
  function visibleReview() {
    if (FILTER.pill === 'pending') return [];
    var list = VIEW.review.slice();
    var q = (FILTER.query || '').trim().toLowerCase();
    if (q) list = list.filter(function (r) { return lessonMatches(r, q); });
    return list;
  }

  // What the search looks at in a lesson: its text (the rule), its scope,
  // where it came from (the category, in the words of the page and in the
  // ones of the server) and its number. The text is compared in lower case,
  // so "Northwind" finds "northwind".
  function lessonMatches(l, q) {
    var cat = l.source_kind ? t('src_' + l.source_kind) : '';
    var hay = [l.text, l.scope, l.source_kind, cat, l.source_ref, l.provider, l.model, l.id].join(' ').toLowerCase();
    return hay.indexOf(q) >= 0;
  }

  // The observations have their own fields: the detail, the signature (the
  // rule the session kept repeating) and the kind (the category).
  function observationMatches(it, q) {
    var hay = [it.detail, it.signature, it.kind, it.repo, it.count].join(' ').toLowerCase();
    return hay.indexOf(q) >= 0;
  }

  async function loadSummary() {
    var d = await api('GET', '/api/learning/summary');
    $('stat-up').textContent = String(d.feedback.up);
    $('stat-down').textContent = String(d.feedback.down);
    var nFail = 0;
    (d.failure_log.top || []).forEach(function (r) { nFail += r.n; });
    $('stat-fail').textContent = String(nFail);
    var ul = $('reasons');
    clear(ul);
    Object.keys(d.feedback.down_reasons || {}).forEach(function (k) {
      var li = el('li');
      li.appendChild(el('span', null, '👎 ' + t('r_' + k)));
      li.appendChild(el('span', null, d.feedback.down_reasons[k]));
      ul.appendChild(li);
    });
    $('failure-toggle').checked = !!d.failure_log.enabled;
    VIEW.observations = ((d.recent_lessons && d.recent_lessons.items) || []);
    renderObservations();
  }

  // What the code sessions learned from their own failures (task #16). The
  // patterns that keep coming back are the ones worth looking at.
  //
  // The two ends of the loop (task #18): approve an observation and it
  // becomes a lesson the next session of that repository starts with;
  // discard it and it is gone. Nothing happens on its own.
  function renderObservations() {
    var ul = $('recent-lessons');
    if (!ul) return;
    clear(ul);
    var items = visibleObservations();
    // Two different "there is nothing here": no observation at all, or one
    // that the filter left out.
    $('recent-lessons-empty').hidden = VIEW.observations.length > 0;
    var none = $('recent-lessons-no-match');
    if (none) none.hidden = !(VIEW.observations.length && !items.length);
    items.forEach(function (it) {
      var li = el('li');
      var what = el('div', 'row');
      what.appendChild(el('span', null, it.detail || it.signature));
      what.appendChild(el('span', null, it.recurring ? '×' + it.count : String(it.count)));
      var actions = el('div', 'row');
      actions.appendChild(btn(t('approve_lesson'), 'ghost small', function () {
        act('/api/learning/observations/approve', { id: it.id });
      }));
      actions.appendChild(btn(t('discard'), 'ghost small', function () {
        act('/api/learning/observations/dismiss', { id: it.id });
      }));
      li.appendChild(what);
      li.appendChild(actions);
      ul.appendChild(li);
    });
  }

  async function loadFeedback() {
    var rating = $('rating-filter').value;
    var d = await api('GET', '/api/learning/feedback?limit=100' + (rating !== '0' ? '&rating=' + encodeURIComponent(rating) : ''));
    var ul = $('feedback-list');
    clear(ul);
    $('feedback-empty').hidden = d.feedback.length > 0;
    d.feedback.forEach(function (f) {
      var li = el('li');
      li.setAttribute('data-id', String(f.id));
      var meta = el('div', 'meta');
      meta.appendChild(el('span', null, f.rating === 1 ? '👍' : '👎'));
      if (f.reason_code) meta.appendChild(el('span', 'pill', t('r_' + f.reason_code)));
      if (f.provider) meta.appendChild(el('span', 'pill', f.provider + (f.model ? ' · ' + f.model : '')));
      meta.appendChild(el('span', null, fmtTime(f.updated_at)));
      var del = el('button', 'ghost small', t('delete'));
      del.type = 'button';
      del.addEventListener('click', function () {
        api('POST', '/api/learning/feedback/delete', { id: f.id }).then(refresh).catch(function (e) { showError(e); });
      });
      meta.appendChild(del);
      li.appendChild(meta);
      if (f.answer_excerpt) li.appendChild(el('div', 'excerpt', f.answer_excerpt));
      if (f.rating === -1) li.appendChild(proposeRow(f));
      if (f.conversation_id || f.rating === -1) li.appendChild(skillProposeRow(f));
      if (f.comment) li.appendChild(el('div', 'comment', f.comment));
      ul.appendChild(li);
    });
  }

  function btn(label, cls, onClick) {
    var b = el('button', cls || 'ghost small', label); b.type = 'button';
    b.addEventListener('click', onClick);
    return b;
  }
  function act(path, body) {
    return api('POST', path, body).then(refresh).catch(function (e) { showError(e); });
  }

  // The one click that turns a rule on or off (task #185). The rule keeps
  // its history, it stops (or starts again) going into the prompt, and the
  // server writes down what happened to it.
  function toggleRule(id, enabled) {
    return api('POST', '/api/learning/rules/toggle', { id: id, enabled: enabled })
      .then(function () {
        refresh();
        notify(enabled ? t('rule_enabled_msg') : t('rule_disabled_msg'));
      })
      .catch(function (e) { showError(e); });
  }

  function proposeRow(f) {
    var row = el('div', 'row');
    function go(mode) {
      api('POST', '/api/learning/lessons/propose', { feedback_id: f.id, mode: mode })
        .then(function () { refresh(); notify(t('proposed_ok')); })
        .catch(function (e) { showError(e); });
    }
    row.appendChild(btn(t('propose_h'), null, function () { go('heuristic'); }));
    row.appendChild(btn(t('propose_llm'), null, function () { go('llm'); }));
    row.appendChild(btn(t('propose_ollama'), null, function () { go('ollama'); }));
    if (f.conversation_id) {
      row.appendChild(btn(t('find_corrections'), null, function () {
        api('POST', '/api/learning/lessons/propose-corrections', { conversation_id: f.conversation_id })
          .then(function (d) { refresh(); notify(d.lessons.length ? t('proposed_ok') : t('no_corrections')); })
          .catch(function (e) { showError(e); });
      }));
    }
    return row;
  }

  // ---- The impact of the rules (task #20) ----
  // A rule that was injected is not a rule that works: the only way to know
  // is to look at the tasks that carried it. The server counts them; the page
  // only puts the numbers next to the lesson they belong to.
  var IMPACT = { byKey: {} };

  async function loadImpact() {
    var d = null;
    try {
      d = await api('GET', '/api/learning/impact');
    } catch (e) {
      // The impact is an extra (an older server does not have it): the
      // panel says that there is nothing to measure and the page goes on.
      d = null;
    }
    IMPACT.byKey = {};
    ((d && d.items) || []).forEach(function (it) {
      IMPACT.byKey[it.kind + ':' + it.id] = it;
    });
    var box = $('impact-summary');
    if (!box) return;
    if (!d || !d.total) { box.textContent = t('impact_none'); }
    // The tasks that somebody had to rescue are said apart (task #167): they
    // are not a success of the rules and the reader has to see them.
    else if (d.rescued) {
      box.textContent = t('impact_summary_rescued', d.total, d.helpful, d.neutral,
                          d.rescued, num(d.rate));
    } else {
      box.textContent = t('impact_summary', d.total, d.helpful, d.neutral, num(d.rate));
    }
    renderRetired(d);
  }

  // The rules that were retired (task #174): which one, when, and why — the
  // tasks it was in, its rate and the ones that had to be rescued by hand.
  function renderRetired(d) {
    var box = $('impact-retired');
    if (!box) return;
    var list = (d && d.retired) || [];
    clear(box);
    box.hidden = !list.length;
    if (!list.length) return;
    box.appendChild(el('strong', null, t('impact_retired', list.length)));
    list.forEach(function (r) {
      box.appendChild(el('span', null, 'L' + r.id + ' · ' +
                         t('rule_retired_why', fmtTime(r.retired_at), r.total,
                           num(r.rate), r.rescued)));
    });
  }

  // The badge of a lesson: how many of the tasks that carried it came
  // through. Below the sample size of the server it stays neutral: one task
  // is a coincidence, not a rule that works.
  function impactBadge(l) {
    var it = IMPACT.byKey['lesson:' + l.id];
    if (!it || !it.total) return null;
    var cls = 'pill impact';
    if (it.enough) cls += it.rate >= 50 ? ' ok' : ' bad';
    var text = it.rescued
      ? t('impact_badge_rescued', it.helpful, it.neutral, it.rescued, it.total)
      : t('impact_badge', it.helpful, it.neutral, it.total);
    var s = el('span', cls, text);
    s.setAttribute('title', it.enough ? t('impact_rate', num(it.rate)) : t('impact_low'));
    return s;
  }

  // The verdict of a rule (task #174): what the measurement says about it.
  // A rule that was never measured has no verdict, and the page says so:
  // no verdict is not a bad verdict.
  function verdictPill(it) {
    if (!it || !it.verdict) return null;
    var cls = 'pill verdict';
    if (it.verdict === 'helps') cls += ' ok';
    if (it.verdict === 'does_not_help') cls += ' bad';
    var s = el('span', cls, t('verdict_' + it.verdict));
    s.setAttribute('title', it.total
      ? t('impact_rate', num(it.rate)) + ' · n=' + it.total
      : t('impact_low'));
    return s;
  }

  function lessonItem(l) {
    var li = el('li');
    var meta = el('div', 'meta');
    meta.appendChild(el('strong', null, 'L' + l.id));
    meta.appendChild(el('span', 'pill st-' + l.status, t('st_' + l.status)));
    meta.appendChild(el('span', 'pill', l.scope));
    meta.appendChild(el('span', null, t('src_' + l.source_kind) + (l.source_ref ? ' · ' + l.source_ref : '')));
    if (l.provider) meta.appendChild(el('span', 'pill', l.provider + (l.model ? ' · ' + l.model : '') + (l.cost_cents_est ? ' · ' + t('cost', (l.cost_cents_est / 100).toFixed(4)) : '')));
    if (l.use_count) meta.appendChild(el('span', null, t('uses', l.use_count)));
    // An active rule says how it went: the tasks that carried it and how many
    // of them came through — and what the measurement says about it (task
    // #174).
    if (l.status === 'active') {
      var badge = impactBadge(l);
      if (badge) meta.appendChild(badge);
      var verdict = verdictPill(IMPACT.byKey['lesson:' + l.id]);
      if (verdict) meta.appendChild(verdict);
    } else if (l.status === 'disabled') {
      // A rule that is off keeps the verdict it had: the person wants to
      // know whether the rule they turned off was the noise (task #185).
      var offVerdict = verdictPill(IMPACT.byKey['lesson:' + l.id]);
      if (offVerdict) meta.appendChild(offVerdict);
    }
    li.appendChild(meta);
    if (l.status === 'proposed' || l.status === 'active' || l.status === 'disabled') {
      var ta = el('textarea', 'lesson'); ta.value = l.text; ta.maxLength = 600; ta.rows = 2;
      var sc = el('input'); sc.type = 'text'; sc.value = l.scope;
      li.appendChild(ta);
      var row = el('div', 'row');
      row.appendChild(sc);
      if (l.status === 'proposed') {
        row.appendChild(btn(t('approve'), 'small', function () { act('/api/learning/lessons/approve', { id: l.id, text: ta.value, scope: sc.value }); }));
        row.appendChild(btn(t('reject'), 'danger small', function () { act('/api/learning/lessons/reject', { id: l.id }); }));
      } else if (l.status === 'active') {
        row.appendChild(btn(t('save_version'), null, function () { act('/api/learning/lessons/edit', { id: l.id, text: ta.value, scope: sc.value }); }));
        row.appendChild(btn(t('archive'), null, function () { act('/api/learning/lessons/archive', { id: l.id }); }));
        // One click to turn the rule off: it stops going into the prompt and
        // keeps its history (task #185).
        row.appendChild(btn(t('rule_disable'), 'ghost small', function () { toggleRule(l.id, false); }));
      } else {
        // A rule that is off: the person can fix its text and turn it back
        // on with one click (task #185).
        row.appendChild(btn(t('save'), null, function () { act('/api/learning/lessons/edit', { id: l.id, text: ta.value, scope: sc.value }); }));
        row.appendChild(btn(t('rule_enable'), 'small', function () { toggleRule(l.id, true); }));
      }
      row.appendChild(btn(t('delete'), 'danger small', function () { act('/api/learning/lessons/delete', { id: l.id }); }));
      li.appendChild(row);
    } else {
      li.appendChild(el('div', 'excerpt', l.text));
      var r2 = el('div', 'row');
      // A rule that the measurement retired (task #174): the panel says
      // which one, when, and why — and the person can undo it.
      var it = IMPACT.byKey['lesson:' + l.id];
      if (it && it.retired) {
        r2.appendChild(el('span', 'pill bad', t('rule_retired')));
        r2.appendChild(el('span', 'hint', t('rule_retired_why', fmtTime(it.retired_at),
                                             it.total, num(it.rate), it.rescued)));
        r2.appendChild(btn(t('rule_undo'), 'ghost small', function () {
          act('/api/learning/lessons/restore', { id: l.id });
        }));
      }
      r2.appendChild(btn(t('delete'), 'danger small', function () { act('/api/learning/lessons/delete', { id: l.id }); }));
      li.appendChild(r2);
    }
    return li;
  }

  // The two lists of the tab: the lessons and the ones that collected a 👎.
  // They are the ones the pills and the search narrow.
  function renderLessons() {
    var ul = $('lessons-list');
    if (!ul) return;
    clear(ul);
    // The rules of the list: the ones the quick filter leaves and the ones
    // the verdict of the measurement leaves (task #185).
    var list = visibleLessons().filter(ruleVerdictMatches);
    // Two different "there is nothing here": no lesson at all, or one that the
    // filter left out.
    $('lessons-empty').hidden = VIEW.lessons.length > 0;
    var none = $('lessons-no-match');
    if (none) none.hidden = !(VIEW.lessons.length && !list.length);
    list.forEach(function (l) { ul.appendChild(lessonItem(l)); });
    var rv = $('review-list');
    clear(rv);
    visibleReview().forEach(function (r) {
      var li = el('li');
      li.appendChild(el('span', null, 'L' + r.id + ' · ' + t('review_lbl', r.downvotes)));
      rv.appendChild(li);
    });
  }

  // The pills and the search narrow the two lists of the page: the lessons of
  // the tab and the observations of the summary card.
  function renderFiltered() {
    renderFilters();
    renderVerdictFilters();
    renderLessons();
    renderObservations();
  }

  // The chosen pill says so, for the screen readers too.
  function renderFilters() {
    var pills = document.querySelectorAll('#learning-filters .filter');
    for (var i = 0; i < pills.length; i++) {
      var on = pills[i].getAttribute('data-filter') === FILTER.pill;
      pills[i].setAttribute('aria-pressed', on ? 'true' : 'false');
    }
  }

  // The same for the verdict of the rules (task #185).
  function renderVerdictFilters() {
    var pills = document.querySelectorAll('#rule-verdicts .filter');
    for (var i = 0; i < pills.length; i++) {
      var on = pills[i].getAttribute('data-verdict') === VERDICT.pill;
      pills[i].setAttribute('aria-pressed', on ? 'true' : 'false');
    }
  }

  async function loadLessons() {
    var d = await api('GET', '/api/learning/lessons');
    var s = d.settings;
    $('lessons-enabled').checked = !!s.enabled;
    $('lessons-mirror').checked = !!s.vault_mirror;
    $('lessons-mirror-path').textContent = d.mirror_path;
    $('lessons-caps').textContent = t('caps', s.max_inject, s.max_tokens);
    $('lessons-counts').textContent = t('counts', d.summary.proposed, d.summary.active);
    if (document.activeElement !== $('lessons-budget')) $('lessons-budget').value = String(s.proposal_budget_eur);
    var pk = Object.keys(s.prices || {});
    $('prices').textContent = pk.length ? t('prices_lbl', pk.map(function (k) {
      return k + ' (' + s.prices[k].eur_in_per_mtok + ' / ' + s.prices[k].eur_out_per_mtok + ')';
    }).join(', ')) : t('no_prices');
    VIEW.lessons = d.lessons || [];
    VIEW.review = d.review || [];
    renderLessons();
  }

  async function loadFailures() {
    var d = await api('GET', '/api/learning/failures?limit=200');
    var body = $('failures-body');
    clear(body);
    d.failures.forEach(function (f) {
      var tr = el('tr');
      tr.appendChild(el('td', null, fmtTime(f.created_at)));
      tr.appendChild(el('td', null, t('k_' + f.kind)));
      tr.appendChild(el('td', 'mono', f.code));
      tr.appendChild(el('td', null, f.provider || '—'));
      tr.appendChild(el('td', null, f.model || '—'));
      body.appendChild(tr);
    });
    var empty = $('failures-empty');
    empty.hidden = d.failures.length > 0;
    empty.textContent = d.enabled ? t('no_failures') : t('failures_off');
    $('clear-failures').disabled = d.failures.length === 0;
  }

  function skillMsg(text) { var m = $('skills-msg'); m.textContent = text; m.hidden = false; }

  function renderSkills(d) {
    $('skills-external').checked = !!d.external_dirs_enabled;
    $('skills-vault').textContent = t('skills_vault', d.dirs.vault);
    var ul = $('skills-list');
    clear(ul);
    $('skills-empty').hidden = d.skills.length > 0;
    SP.skills = d.skills.filter(function (sk) { return sk.source_kind === 'vault' && sk.loadable; }).map(function (sk) { return sk.key; });
    d.skills.forEach(function (sk) {
      var li = el('li');
      var meta = el('div', 'meta');
      var lbl = el('label', 'check inline');
      var cb = el('input'); cb.type = 'checkbox'; cb.checked = sk.enabled && sk.loadable; cb.disabled = !sk.loadable;
      cb.addEventListener('change', function () {
        api('POST', '/api/learning/skills/enable', { key: sk.key, enabled: cb.checked }).catch(function (e) { showError(e); });
      });
      lbl.appendChild(cb);
      lbl.appendChild(el('strong', null, sk.key));
      meta.appendChild(lbl);
      meta.appendChild(el('span', 'pill', t('s_' + sk.source_kind)));
      if (!sk.loadable) meta.appendChild(el('span', 'pill err', t('invalid')));
      if (sk.activations) meta.appendChild(el('span', null, t('activations', sk.activations)));
      if (sk.source_kind === 'vault' && sk.loadable) {
        var ex = el('button', 'ghost small', t('export_skill')); ex.type = 'button';
        ex.addEventListener('click', function () {
          api('POST', '/api/learning/skills/export', { key: sk.key })
            .then(function (r) { skillMsg(t('exported_skill', r.path)); })
            .catch(function (e) { showError(e); });
        });
        meta.appendChild(ex);
      }
      if (sk.source_kind === 'vault' && /^[a-z0-9]+(-[a-z0-9]+)*$/.test(sk.key)) {
        meta.appendChild(btn(t('sp_archive'), null, function () { spGo('/api/learning/skills/proposals/archive', { skill_name: sk.key }); }));
        if (SP.agent.indexOf(sk.key) >= 0) {
          meta.appendChild(btn(t('sp_delete'), 'danger small', function () { spGo('/api/learning/skills/proposals/delete', { skill_name: sk.key }); }));
        }
      }
      li.appendChild(meta);
      if (sk.description) li.appendChild(el('div', 'excerpt', sk.description));
      if (sk.diagnostics && sk.diagnostics.length) {
        var dl = el('ul', 'diag');
        sk.diagnostics.forEach(function (g) { dl.appendChild(el('li', g.level === 'error' ? 'error' : 'warning', g.code + ': ' + g.message)); });
        li.appendChild(dl);
      }
      ul.appendChild(li);
    });
    var tl = $('trusted-list');
    clear(tl);
    if (!d.trusted_repos.length) tl.appendChild(el('li', null, t('no_trusted')));
    d.trusted_repos.forEach(function (r) {
      var li = el('li');
      li.appendChild(el('span', 'mono', r.repo_path));
      var rm = el('button', 'ghost small', t('untrust')); rm.type = 'button';
      rm.addEventListener('click', function () {
        api('POST', '/api/learning/skills/trust', { repo_path: r.repo_path, trusted: false }).then(loadSkills).catch(function (e) { showError(e); });
      });
      li.appendChild(rm);
      tl.appendChild(li);
    });
  }

  async function loadSkills() { renderSkills(await api('GET', '/api/learning/skills')); }

  // ---- L8: "¿Estoy aprendiendo bien?" ----
  function num(v) { return v === null || v === undefined ? '—' : String(v); }
  function rateTxt(r, min) { return r.enough ? t('m_n', num(r.per_100), r.answers) : t('m_low', min); }

  async function loadMetrics() {
    var d = await api('GET', '/api/learning/metrics?days=' + encodeURIComponent($('m-days').value));
    var dv = d.downvotes;
    $('m-down').textContent = num(dv.all.per_100);
    $('m-with').textContent = num(dv.with_lessons.per_100);
    $('m-without').textContent = num(dv.without_lessons.per_100);
    var sg = $('m-signals');
    clear(sg);
    d.signals.forEach(function (s) {
      var key = 's_' + s.code + (typeof s.value === 'string' ? '_' + s.value : '');
      var txt = s.code === 'downvote_trend' ? t(key, num(s.before), num(s.now))
        : (s.code === 'lessons_effect' || s.code === 'ab_effect') ? t(key, num(s['with']), num(s.without))
        : t(key, s.value);
      sg.appendChild(el('li', null, txt));
    });
    var ul = $('m-details');
    clear(ul);
    function add(text) { ul.appendChild(el('li', null, text)); }
    add(t('m_down') + ': ' + rateTxt(dv.all, d.min_sample));
    if (d.settings.ab_holdout_pct > 0 || dv.ab.holdout.answers) add(t('d_ab', rateTxt(dv.ab.lessons, d.min_sample), rateTxt(dv.ab.holdout, d.min_sample)));
    if (d.lessons.available) {
      var c = d.lessons.counts;
      add(t('d_lessons', c.active, c.archived, num(d.lessons.archived_pct), c.proposed));
      d.lessons.top.slice(0, 5).forEach(function (l) { add(t('d_lesson', l.id, l.uses, l.answers, l.down) + ' — ' + l.text); });
    }
    var sk = d.skills;
    add(t('d_skills', num(sk.indexed), num(sk.activations), num(sk.unused)));
    if (sk.proposals) add(t('d_props', sk.proposals.approved || 0, sk.proposals.rejected || 0, num(sk.approval_pct), num(sk.cost_eur)));
    add(t('d_skill_delta'));
    var ss = d.sessions;
    if (ss.available) {
      add(t('d_sessions', num(ss.all.first_try_pct), ss.all.done));
      if (ss.before_lessons) add(t('d_sessions_ba', num(ss.before_lessons.first_try_pct), ss.before_lessons.done, num(ss.after_lessons.first_try_pct), ss.after_lessons.done));
    } else add(t('d_sessions_na'));
    if (d.evals.available && d.evals.overall) add(t('d_evals', d.evals.overall.score.toFixed(2), d.evals.overall.passed, d.evals.overall.total));
    else add(t('d_evals_na'));
    if (document.activeElement !== $('m-ab')) $('m-ab').value = String(d.settings.ab_holdout_pct);
    $('m-curator').checked = !!d.settings.curator_enabled;
  }

  // ---- The trend of the loop (task #178) ----
  // The numbers of the loop kept night by night, read week by week: the
  // share of the tasks that came through on their own, the ones a hand had
  // to carry and what the week cost.
  //
  // It is honest: a week with nothing is a week with nothing (it has no
  // rate, and it is in the trend anyway), and a week with more rescues than
  // the one before is a worse week.
  function euros(cents) {
    var v = Number(cents || 0) / 100;
    return '€' + v.toFixed(2);
  }
  function trendReason(w) {
    var r = w.reason;
    if (r === 'more_rescues') return t('trend_reason_more_rescues', num(w.rescued), num(w.rescued_previous));
    if (r === 'fewer_rescues') return t('trend_reason_fewer_rescues', num(w.rescued), num(w.rescued_previous));
    if (r === 'higher_share') return t('trend_reason_higher_share', num(w.share), num(w.share_previous));
    if (r === 'lower_share') return t('trend_reason_lower_share', num(w.share), num(w.share_previous));
    if (r === 'nothing') return t('trend_reason_nothing');
    if (r === 'same') return t('trend_reason_same');
    return t('trend_reason_nocomparison');
  }
  function trendPill(w) {
    if (w.direction === 'better') return el('span', 'pill pass', t('trend_better'));
    if (w.direction === 'worse') return el('span', 'pill fail', t('trend_worse'));
    if (w.direction === 'flat') return el('span', 'pill', t('trend_flat'));
    if (w.direction === 'nothing') return el('span', 'pill', t('trend_nothing'));
    return el('span', 'pill', t('trend_unknown'));
  }
  // The memory of the loop read over time (task #308): the life of the rules
  // that were measured (week by week) and the failures of the period.
  async function loadHistory() {
    var d = await api('GET', '/api/learning/history');
    var rules = (d.rules && d.rules.rules) || [];
    var labels = (d.rules && d.rules.labels) || [];
    var list = $('history-rules');
    clear(list);
    $('history-empty').hidden = rules.length > 0;
    $('history-status').textContent = rules.length
      ? t('history_status', labels.length) : '';
    rules.forEach(function (r) {
      var li = el('li', 'history-rule');
      li.appendChild(el('span', 'history-label', r.text || r.signature || ('#' + r.ref_id)));
      li.appendChild(el('span', 'pill', r.rate === null || r.rate === undefined
        ? t('history_no_verdict') : r.rate + ' %'));
      if (r.status) li.appendChild(el('span', 'pill', r.status));
      var row = el('span', 'history-row');
      r.buckets.forEach(function (b) {
        var cell = el('span', 'history-cell');
        var good = b.helpful, bad = b.neutral;
        if (!b.total) { cell.className = 'history-cell empty'; row.appendChild(cell); return; }
        // The size of the bar is a class, not a style the script writes: the
        // policy of the page is that the script only says what it means.
        var ratio = b.total / maxTotal(r);
        cell.className = 'history-cell ' + (bad && !good ? 'bad' : (bad ? 'mixed' : 'good'))
          + ' ' + (ratio > 0.66 ? 's3' : (ratio > 0.33 ? 's2' : 's1'));
        cell.title = b.label + ': ' + b.helpful + '/' + b.total;
        row.appendChild(cell);
      });
      li.appendChild(row);
      list.appendChild(li);
    });
    var fails = (d.failures && d.failures.kinds) || [];
    var flist = $('history-failures');
    clear(flist);
    $('history-failures-empty').hidden = fails.length > 0;
    fails.forEach(function (f) {
      var li = el('li', 'history-failure');
      li.appendChild(el('span', 'history-label', f.kind));
      li.appendChild(el('span', 'pill', t('history_times', f.times)));
      if (f.became_a_rule) li.appendChild(el('span', 'pill', t('history_became')));
      if (f.dismissed) li.appendChild(el('span', 'pill', t('history_dismissed')));
      li.appendChild(el('span', 'hint', f.signature));
      flist.appendChild(li);
    });
    return d;
  }
  function maxTotal(r) {
    var m = 1;
    (r.buckets || []).forEach(function (b) { if (b.total > m) m = b.total; });
    return m;
  }
  async function loadTrend() {
    var d = await api('GET', '/api/learning/trend');
    var body = $('trend-body');
    clear(body);
    var weeks = d.weeks || [];
    $('trend-empty').hidden = weeks.length > 0;
    var st = $('trend-status');
    if (!weeks.length) {
      st.textContent = '';
      return d;
    }
    st.textContent = t('trend_status', d.nights_count, d.first_night || '—', d.last_night || '—');
    weeks.forEach(function (w) {
      var tr = el('tr');
      var tdWeek = el('td');
      tdWeek.appendChild(el('span', null, t('trend_week_label', w.start, w.end)));
      if (w.nights_count) tdWeek.appendChild(el('div', 'hint', t('trend_nights', w.nights_count)));
      tr.appendChild(tdWeek);
      // The share of the tasks that came through on their own. A week with
      // nothing to measure has no share: it is not a rate of zero.
      var share = (w.share === null || w.share === undefined) ? '—' : num(w.share) + ' %';
      tr.appendChild(el('td', null, share));
      tr.appendChild(el('td', null, num(w.rescued)));
      tr.appendChild(el('td', null, num(w.closed)));
      tr.appendChild(el('td', null, euros(w.cost_cents)));
      var tdDir = el('td');
      tdDir.appendChild(trendPill(w));
      tdDir.appendChild(el('div', 'hint', trendReason(w)));
      tr.appendChild(tdDir);
      body.appendChild(tr);
    });
    // The nights that could not be written are said out loud: a night that
    // is missing is not a night with nothing.
    var note = $('trend-note');
    clear(note);
    var missing = [];
    weeks.forEach(function (w) {
      (w.missing_nights || []).forEach(function (n) { missing.push(n); });
    });
    if (missing.length) note.appendChild(el('span', null, t('trend_missing', missing.join(', '))));
    if (weeks.length < 2) note.appendChild(el('div', 'hint', t('trend_one_week')));
    note.hidden = !note.firstChild;
    return d;
  }

  // ---- Citation re-ranker ----
  // It only knows as much as the clicks it has seen, so the panel says plainly
  // whether it is still collecting, ready, or already reordering.
  async function loadRanker() {
    var d;
    try {
      d = await api('GET', '/api/learning/ranker');
    } catch (e) {
      // The panel says what happened instead of showing a dash that looks
      // like a number that does not exist.
      $('rk-state').textContent = '—';
      $('rk-msg').textContent = t('err_request', (e && e.message) ? e.message : t('err_unknown'));
      return null;
    }
    $('rk-events').textContent = num(d.events);
    var ul = $('rk-details');
    clear(ul);
    function add(text) { ul.appendChild(el('li', null, text)); }
    if (d.trained) {
      $('rk-state').textContent = t('rk_active');
      $('rk-auc').textContent = (d.auc === null || d.auc === undefined) ? '—' : Number(d.auc).toFixed(3);
      add(t('rk_trained', num(d.samples), num(d.positives), num(d.version)));
    } else {
      $('rk-auc').textContent = '—';
      $('rk-state').textContent = d.events >= d.min_positives ? t('rk_ready') : t('rk_collecting');
      add(t('rk_need', num(d.min_positives), num(d.events)));
    }
    return d;
  }

  // ---- L7: tabs + read-only Evals ----
  var TABS = ['lessons', 'skills', 'feedback', 'failures', 'evals', 'metrics'];
  function showTab(name) {
    if (TABS.indexOf(name) < 0) name = 'lessons';
    var panels = document.querySelectorAll('[data-panel]');
    for (var i = 0; i < panels.length; i++) panels[i].hidden = panels[i].getAttribute('data-panel') !== name;
    var tabs = document.querySelectorAll('#tabs [data-tab]');
    for (var j = 0; j < tabs.length; j++) {
      var on = tabs[j].getAttribute('data-tab') === name;
      tabs[j].setAttribute('aria-selected', on ? 'true' : 'false');
      tabs[j].tabIndex = on ? 0 : -1;
    }
    if (window.history && window.history.replaceState) window.history.replaceState(null, '', '#' + name);
  }
  function wireTabs() {
    var bar = $('tabs');
    bar.addEventListener('click', function (ev) {
      var b = ev.target.closest('[data-tab]');
      if (b) showTab(b.getAttribute('data-tab'));
    });
    bar.addEventListener('keydown', function (ev) {
      if (ev.key !== 'ArrowRight' && ev.key !== 'ArrowLeft') return;
      var sel = document.querySelector('#tabs [aria-selected="true"]');
      var cur = TABS.indexOf(sel ? sel.getAttribute('data-tab') : 'lessons');
      var next = TABS[(cur + (ev.key === 'ArrowRight' ? 1 : TABS.length - 1)) % TABS.length];
      showTab(next);
      $('tab-' + next).focus();
    });
    showTab((window.location.hash || '').replace('#', ''));
  }

  // The history of the evals (task #310): the score of the product, run
  // by run, and the week it belongs to.
  async function loadEvalsHistory() {
    var d = await api('GET', '/api/learning/evals-history');
    var list = $('evals-history');
    clear(list);
    var runs = d.runs || [];
    var trend = d.trend || {};
    var buckets = trend.buckets || [];
    $('evals-history-status').textContent = runs.length
      ? t('evals_history_status', runs.length, buckets.length) : t('evals_history_none');
    runs.slice(0, 20).forEach(function (r) {
      var li = el('li');
      var meta = el('div', 'meta');
      meta.appendChild(el('span', null, fmtTime(r.at)));
      meta.appendChild(el('span', 'pill' + (r.ok ? '' : ' est'), r.score.toFixed(2)));
      meta.appendChild(el('span', null, r.passed + '/' + r.total));
      li.appendChild(meta);
      if ((r.failed || []).length) li.appendChild(el('div', 'hint', r.failed.join(', ')));
      list.appendChild(li);
    });
    return d;
  }
  async function loadEvals() {
    var d = await api('GET', '/api/learning/evals');
    var st = $('evals-status');
    $('evals-cmd').hidden = true;
    $('evals-overall').hidden = true;
    $('evals-policy').hidden = true;
    clear($('evals-suites'));
    if (!d.available) {
      st.textContent = t('evals_none');
    } else if (!d.harness_installed) {
      st.textContent = t('evals_no_harness', d.dir);
    } else {
      st.textContent = t('evals_harness', d.dir);
      $('evals-cmd').textContent = d.run_command;
      $('evals-cmd').hidden = false;
    }
    if (d.overall) {
      $('evals-score').textContent = d.overall.score.toFixed(2);
      $('evals-passed').textContent = d.overall.passed + '/' + d.overall.total;
      $('evals-overall').hidden = false;
    }
    $('evals-suites-n').textContent = String(d.suites.length);
    if (d.policy) { $('evals-policy').textContent = d.policy; $('evals-policy').hidden = false; }
    d.suites.forEach(function (s) {
      var li = el('li');
      var meta = el('div', 'meta');
      meta.appendChild(el('strong', null, s.suite));
      if (s.target) meta.appendChild(el('span', 'pill mono', s.target));
      meta.appendChild(el('span', null, t('evals_cases', s.cases.length, s.required)));
      if (s.baseline) meta.appendChild(el('span', 'pill', t('evals_baseline', s.baseline.passed, s.baseline.total, s.baseline.score.toFixed(2))));
      li.appendChild(meta);
      var ul = el('ul', 'diag');
      s.cases.forEach(function (c) {
        var it = el('li');
        it.appendChild(el('span', 'mono', c.key + ' '));
        if (c.required) it.appendChild(el('span', 'pill req', t('evals_required')));
        if (c.baseline_passed !== null) it.appendChild(el('span', 'pill ' + (c.baseline_passed ? 'pass' : 'fail'), t(c.baseline_passed ? 'evals_pass' : 'evals_fail')));
        it.appendChild(el('span', null, ' ' + c.prompt + (c.checks.length ? ' · ' + c.checks.join(', ') : '')));
        ul.appendChild(it);
      });
      li.appendChild(ul);
      $('evals-suites').appendChild(li);
    });
    var runs = $('evals-runs');
    clear(runs);
    if (!d.local_runs.length) runs.appendChild(el('li', null, t('evals_no_runs')));
    d.local_runs.forEach(function (r) {
      var li = el('li');
      li.appendChild(el('span', null, (r.suite || '') + ' · ' + (r.mode || '') + (r.provider ? ' · ' + r.provider : '')));
      li.appendChild(el('span', null, (r.passed || 0) + '/' + ((r.passed || 0) + (r.failed || 0)) + (r.started_at ? ' · ' + fmtTime(r.started_at) : '')));
      runs.appendChild(li);
    });
  }

  // ---- L6: skill proposals ----
  var SP = { budget: 0.05, skills: [], agent: [] };

  function spConfirm(mode) {
    return confirmAction(t('sp_send_warn', mode === 'ollama' ? 'Ollama' : t('sp_same_model'), SP.budget),
                         { confirm: t('dlg_confirm'), cancel: t('dlg_cancel') });
  }
  async function spGo(path, body, mode) {
    if (mode && mode !== 'heuristic' && !(await spConfirm(mode))) return;
    return api('POST', path, body)
      .then(function (d) { refresh(); notify(d.proposal && d.proposal.duplicate ? t('sp_dup') : t('sp_made', 1)); })
      .catch(function (e) { showError(e); });
  }

  function skillProposeRow(f) {
    var row = el('div', 'row');
    if (f.conversation_id) {
      row.appendChild(btn(t('sp_from_conv'), null, function () { spGo('/api/learning/skills/proposals/from-conversation', { conversation_id: f.conversation_id, mode: 'llm' }, 'llm'); }));
      row.appendChild(btn(t('sp_from_conv_o'), null, function () { spGo('/api/learning/skills/proposals/from-conversation', { conversation_id: f.conversation_id, mode: 'ollama' }, 'ollama'); }));
    }
    if (f.rating === -1 && SP.skills.length) {
      var sel = el('select');
      sel.appendChild(el('option', null, t('sp_pick'))).value = '';
      SP.skills.forEach(function (k) { var o = el('option', null, k); o.value = k; sel.appendChild(o); });
      row.appendChild(sel);
      row.appendChild(btn(t('sp_improve'), null, function () { if (sel.value) spGo('/api/learning/skills/proposals/patch', { skill_name: sel.value, feedback_id: f.id, mode: 'llm' }, 'llm'); }));
      row.appendChild(btn(t('sp_improve_o'), null, function () { if (sel.value) spGo('/api/learning/skills/proposals/patch', { skill_name: sel.value, feedback_id: f.id, mode: 'ollama' }, 'ollama'); }));
    }
    return row;
  }

  function proposalItem(p) {
    var li = el('li');
    var meta = el('div', 'meta');
    meta.appendChild(el('strong', null, 'S' + p.id + ' · ' + p.skill_name));
    meta.appendChild(el('span', 'pill', t('sp_a_' + p.action)));
    meta.appendChild(el('span', 'pill st-' + p.status, t('st_' + p.status)));
    meta.appendChild(el('span', null, p.source_kind + (p.source_ref ? ' · ' + p.source_ref : '')));
    if (p.provider) meta.appendChild(el('span', 'pill', p.provider + (p.model ? ' · ' + p.model : '') + (p.cost_cents_est ? ' · ' + t('cost', (p.cost_cents_est / 100).toFixed(4)) : '')));
    li.appendChild(meta);
    if (p.review_note) li.appendChild(el('div', 'comment', p.review_note));
    if (p.lint && p.lint.length) {
      var dl = el('ul', 'diag');
      p.lint.forEach(function (g) { dl.appendChild(el('li', g.level, g.code + ': ' + g.message)); });
      li.appendChild(dl);
    }
    if (p.blocked) li.appendChild(el('div', 'comment', t('sp_blocked')));
    if (p.stale) li.appendChild(el('div', 'comment', t('sp_stale')));
    var ta = null;
    if (p.diff) li.appendChild(el('pre', 'skill', p.diff));
    if (p.content && p.status === 'pending') {
      ta = el('textarea', 'skill'); ta.value = p.content; ta.spellcheck = false;
      li.appendChild(ta);
    } else if (p.content) {
      li.appendChild(el('pre', 'skill', p.content));
    }
    if (p.status === 'pending') {
      var row = el('div', 'row');
      if (ta) row.appendChild(btn(t('sp_save'), null, function () { act('/api/learning/skills/proposals/edit', { id: p.id, content: ta.value }); }));
      row.appendChild(btn(t('approve'), 'small', function () {
        api('POST', '/api/learning/skills/proposals/approve', ta ? { id: p.id, content: ta.value } : { id: p.id })
          .then(function (d) { refresh(); if (d.proposal.review_note) notify(t('sp_written', d.proposal.review_note)); })
          .catch(function (e) { refresh(); showError(e); });
      }));
      row.appendChild(btn(t('reject'), 'danger small', async function () {
        var why = await promptAction(t('sp_reject_why'), { defaultValue: '', ok: t('dlg_ok'), cancel: t('dlg_cancel') });
        if (why === null) return;
        act('/api/learning/skills/proposals/reject', { id: p.id, note: why });
      }));
      li.appendChild(row);
    }
    return li;
  }

  async function loadProposals() {
    var d = await api('GET', '/api/learning/skills/proposals');
    SP.budget = d.budget_eur;
    SP.agent = d.agent_skills || [];
    $('sp-counts').textContent = t('sp_counts', d.summary.pending);
    var ul = $('sp-list');
    clear(ul);
    var shown = d.proposals.filter(function (p) { return p.status === 'pending' || p.status === 'failed'; }).slice(0, 30);
    $('sp-empty').hidden = shown.length > 0;
    shown.forEach(function (p) { ul.appendChild(proposalItem(p)); });
  }


  // The banner shows the first failure of a round: the panels that come
  // after it keep their own state and the person reads one clear sentence.
  function reportOnce(e) {
    var g = $('global-error');
    if (g && !g.hidden) return;
    showError(e);
  }

  function refresh() {
    $('global-error').hidden = true;
    // Each panel loads on its own: one that fails does not stop the others,
    // and the banner says what went wrong.
    return loadProposals().catch(function (e) { reportOnce(e); })
      .then(loadSkills).catch(function (e) { reportOnce(e); })
      .then(function () {
        // The impact comes first: the lessons are drawn with their numbers.
        return Promise.all([
          loadSummary().catch(function (e) { reportOnce(e); }),
          loadFeedback().catch(function (e) { reportOnce(e); }),
          loadFailures().catch(function (e) { reportOnce(e); }),
          loadEvals().catch(function (e) { reportOnce(e); }),
          loadEvalsHistory().catch(function (e) { reportOnce(e); }),
          loadMetrics().catch(function (e) { reportOnce(e); }),
          loadTrend().catch(function (e) { reportOnce(e); }),
          loadHistory().catch(function (e) { reportOnce(e); }),
          loadRanker().catch(function (e) { reportOnce(e); }),
          loadImpact().catch(function (e) { reportOnce(e); })
        ]);
      })
      .then(loadLessons).catch(function (e) { reportOnce(e); });
  }

  function wire() {
    // The pills: they narrow the lessons and the observations that are
    // already on the page. Nothing is asked to the server.
    $('learning-filters').addEventListener('click', function (ev) {
      var btn = (ev.target && ev.target.closest) ? ev.target.closest('.filter') : null;
      if (!btn || !$('learning-filters').contains(btn)) return;
      if (FILTERS.indexOf(btn.getAttribute('data-filter')) < 0) return;   // a pill we do not know
      FILTER.pill = btn.getAttribute('data-filter');
      renderFiltered();
    });
    // The pills of the verdict of the rules (task #185): they narrow the
    // rules that are already on the page (the measurement is loaded with
    // them). Nothing is asked to the server.
    $('rule-verdicts').addEventListener('click', function (ev) {
      var btn = (ev.target && ev.target.closest) ? ev.target.closest('.filter') : null;
      if (!btn || !$('rule-verdicts').contains(btn)) return;
      if (VERDICTS.indexOf(btn.getAttribute('data-verdict')) < 0) return;   // a pill we do not know
      VERDICT.pill = btn.getAttribute('data-verdict');
      renderFiltered();
    });
    // The quick search, next to the pills: it narrows the same lists as the
    // person types (the text of the rule, its scope, the category), and it
    // combines with the chosen pill — both have to match.
    $('learning-search').addEventListener('input', function () {
      FILTER.query = $('learning-search').value;
      renderFiltered();
    });
    // Escape empties the field, for the people who type instead of clicking
    // the little cross the browser draws on it.
    $('learning-search').addEventListener('keydown', function (ev) {
      if (ev.key !== 'Escape') return;
      $('learning-search').value = '';
      FILTER.query = '';
      renderFiltered();
    });
    $('rating-filter').addEventListener('change', function () { loadFeedback().catch(function (e) { showError(e); }); });
    $('failure-toggle').addEventListener('change', function (ev) {
      api('POST', '/api/learning/settings', { failure_log_enabled: !!ev.target.checked })
        .then(refresh).catch(function (e) { showError(e); });
    });
    $('clear-failures').addEventListener('click', async function () {
      if (!await confirmAction(t('confirm_clear'), { confirm: t('dlg_confirm'), cancel: t('dlg_cancel') })) return;
      api('POST', '/api/learning/failures/clear', {}).then(refresh).catch(function (e) { showError(e); });
    });
    $('lessons-enabled').addEventListener('change', function (ev) {
      act('/api/learning/lessons/settings', { enabled: !!ev.target.checked });
    });
    $('lessons-mirror').addEventListener('change', function (ev) {
      act('/api/learning/lessons/settings', { vault_mirror: !!ev.target.checked });
    });
    $('lessons-budget-save').addEventListener('click', function () {
      act('/api/learning/lessons/settings', { proposal_budget_eur: parseFloat($('lessons-budget').value) });
    });
    $('price-save').addEventListener('click', function () {
      act('/api/learning/lessons/price', { provider: $('price-provider').value.trim(), model: $('price-model').value.trim(),
        eur_in_per_mtok: parseFloat($('price-in').value), eur_out_per_mtok: parseFloat($('price-out').value) });
    });
    $('lesson-add').addEventListener('click', function () {
      var txt = $('lesson-new').value.trim();
      if (!txt) return;
      api('POST', '/api/learning/lessons/create', { text: txt, scope: $('lesson-new-scope').value.trim() || 'global' })
        .then(function () { $('lesson-new').value = ''; return refresh(); })
        .catch(function (e) { showError(e); });
    });
    $('skills-external').addEventListener('change', function (ev) {
      api('POST', '/api/learning/skills/settings', { external_dirs: !!ev.target.checked })
        .then(function (d) { renderSkills(d); skillMsg(t('reindexed', d.counters.indexed)); })
        .catch(function (e) { showError(e); });
    });
    $('skills-reindex').addEventListener('click', function () {
      api('POST', '/api/learning/skills/reindex', {})
        .then(function (d) { renderSkills(d); skillMsg(t('reindexed', d.counters.indexed)); })
        .catch(function (e) { showError(e); });
    });
    $('skills-import').addEventListener('click', function () {
      var folder = $('skills-import-path').value.trim();
      if (!folder) return;
      api('POST', '/api/learning/skills/import', { path: folder })
        .then(function (d) {
          $('skills-import-path').value = '';
          renderSkills(d);
          skillMsg(t('imported_skill', d.path));
        })
        .catch(function (e) { showError(e); });
    });
    var urlReview = { id: '', hash: '' };
    function hideUrlReview() {
      urlReview = { id: '', hash: '' };
      $('skills-url-review').hidden = true;
      $('skills-url-review-body').hidden = true;
      $('skills-url-review-warn').hidden = true;
    }
    function showUrlReview(d) {
      urlReview = { id: d.id, hash: d.hash };
      $('skills-url-review-src').textContent = t('url_from', d.source_url || '');
      $('skills-url-review-name').textContent = d.name || '';
      $('skills-url-review-desc').textContent = d.description || '';
      var body = $('skills-url-review-body');
      body.textContent = d.body || '';
      body.hidden = !d.body;
      var ul = $('skills-url-review-files');
      ul.textContent = '';
      (d.files || []).forEach(function (f) {
        var li = el('li', 'mono', (f.path || '') + ' · ' + (f.size || 0) + ' B · ' + (f.sha256 || '').slice(0, 12));
        ul.appendChild(li);
      });
      var warn = $('skills-url-review-warn');
      var scripts = (d.warnings || []).some(function (w) { return w.code === 'scripts_present'; });
      warn.textContent = scripts ? t('url_scripts') : '';
      warn.hidden = !scripts;
      $('skills-url-review').hidden = false;
    }
    $('skills-import-url-btn').addEventListener('click', function () {
      var url = $('skills-import-url').value.trim();
      if (!url) return;
      api('POST', '/api/learning/skills/import-url', { url: url })
        .then(function (d) { showUrlReview(d); })
        .catch(function (e) { showError(e); });
    });
    $('skills-url-approve').addEventListener('click', function () {
      if (!urlReview.id || !urlReview.hash) return;
      api('POST', '/api/learning/skills/import-url/approve', { id: urlReview.id, hash: urlReview.hash })
        .then(function (d) {
          hideUrlReview();
          $('skills-import-url').value = '';
          renderSkills(d);
          skillMsg(t('url_imported', d.path));
        })
        .catch(function (e) { showError(e); });
    });
    $('skills-url-discard').addEventListener('click', function () {
      if (!urlReview.id) return;
      api('POST', '/api/learning/skills/import-url/discard', { id: urlReview.id })
        .then(function () { hideUrlReview(); skillMsg(t('url_discarded')); })
        .catch(function (e) { showError(e); });
    });
    $('m-days').addEventListener('change', function () { loadMetrics().catch(function (e) { showError(e); }); });
    $('rk-train').addEventListener('click', async function () {
      var btn = $('rk-train');
      btn.disabled = true;
      $('rk-msg').textContent = '';
      try {
        var d = await api('POST', '/api/learning/ranker/train', {});
        var r = d.report || {};
        if (!r.trained) $('rk-msg').textContent = t('rk_failed', r.reason || '');
        else if (r.activated) $('rk-msg').textContent = t('rk_beat', num(r.auc), num(r.baseline_auc));
        else $('rk-msg').textContent = t('rk_nobeat', num(r.auc), num(r.baseline_auc));
        await loadRanker();
      } catch (e) {
        $('rk-msg').textContent = t('rk_failed', (e && e.message) ? e.message : t('err_unknown'));
      } finally {
        btn.disabled = false;   // the button never stays stuck
      }
    });
    $('m-ab-save').addEventListener('click', function () {
      var v = parseInt($('m-ab').value, 10);
      api('POST', '/api/learning/metrics/settings', { ab_holdout_pct: isNaN(v) ? 0 : v })
        .then(function () { return loadMetrics(); }).catch(function (e) { showError(e); });
    });
    $('m-curator').addEventListener('change', function (ev) {
      api('POST', '/api/learning/metrics/settings', { curator_enabled: !!ev.target.checked })
        .then(function () { return loadMetrics(); }).catch(function (e) { showError(e); });
    });
    $('sp-curator').addEventListener('click', function () {
      api('POST', '/api/learning/skills/proposals/curator', {})
        .then(function (d) { refresh(); notify(d.proposals.length ? t('sp_made', d.proposals.length) : t('sp_none_made', 60)); })
        .catch(function (e) { showError(e); });
    });
    $('sp-create').addEventListener('click', function () {
      var ref = $('sp-ref').value.trim();
      if (!ref) return;
      var mode = $('sp-mode').value;
      spGo('/api/learning/skills/proposals/from-source', { kind: $('sp-kind').value, ref: ref, mode: mode }, mode)
        .then(function () { $('sp-ref').value = ''; });
    });
    $('trust-add').addEventListener('click', function () {
      var p = $('trust-path').value.trim();
      if (!p) return;
      api('POST', '/api/learning/skills/trust', { repo_path: p, trusted: true })
        .then(function () { $('trust-path').value = ''; return loadSkills(); })
        .catch(function (e) { showError(e); });
    });
    $('export-btn').addEventListener('click', function () {
      api('POST', '/api/learning/export', { include_comments: !!$('export-comments').checked })
        .then(function (d) { var p = $('export-path'); p.textContent = t('exported', d.path); p.hidden = false; })
        .catch(function (e) { showError(e); });
    });
    // The pills of the page start on "all": the state and the page agree.
    renderFilters();
    renderVerdictFilters();
  }

  // The words arrive over the network: the page paints when they are here,
  // and it paints again when the person changes the language.
  var paintedLocale = null;
  function paint() {
    var loc = locale();
    var changed = loc !== paintedLocale;
    paintedLocale = loc;
    pickLocale();
    applyI18n();
    if (changed) refresh();
  }

  document.addEventListener('DOMContentLoaded', function () {
    wireTabs();
    wire();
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
