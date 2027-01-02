# Evals offline (L1)

Evals deterministas que corren en cada PR **sin red y sin claves**. Reproducen
respuestas grabadas (*cassettes*) a través del código real (`brain.ask`,
`db.search`) y puntúan con comprobaciones fijas.

```bash
python -m ops_dashboard.evals run                    # todas las suites, compara con baseline.json
python -m ops_dashboard.evals run --suite search     # una suite
python -m ops_dashboard.evals run --report out.json  # informe JSON (+ resumen Markdown en stdout / $GITHUB_STEP_SUMMARY)
python -m ops_dashboard.evals run --update-baseline  # solo en local, nunca en CI, y solo si pasan los casos obligatorios
```

## Política (decisiones D9 y D10)

- **D10, la CI falla si** falla cualquier caso `required`, o si la puntuación de
  cualquier suite (o la global) cae **más de 5 puntos** respecto a
  `evals/baseline.json`. Una suite de la referencia que deja de ejecutarse también falla.
  La puntuación es el porcentaje de casos que pasan (un caso pasa si pasan todas sus comprobaciones).
- **D9, cassettes:** las del repo son **sintéticas** (`"origin": "synthetic"`).
  Regrabar es solo para un mantenedor, en su máquina y con **su propia clave**:

  ```bash
  python -m ops_dashboard.evals record --suite brain-rag --case rag-pricing-cite \
      --provider anthropic --model <modelo> --key-name <nombre-en-el-llavero>
  ```

  `record` se niega si detecta CI (`CI`, `GITHUB_ACTIONS`, … o `CONDUCTLOOP_NO_LIVE_EVALS`),
  **nunca lee claves de variables de entorno** (solo del almacén local de secretos:
  llavero de macOS o fichero 0600) y no usa `brain.resolve_provider`. Escribe fuera
  del repo (`~/ops-dashboard/data/evals/recordings/`), redacta credenciales de la
  respuesta y no escribe nada si la petición contiene una. Revisa el fichero
  antes de copiarlo a `evals/<suite>/cassettes/`.

## Evals live con tu clave (L2)

`run --live` ejecuta las suites `brain-rag` y `web-injection` contra un proveedor
real con **tu** clave BYOK (`--key-ref`), con presupuesto en EUR y límite de
llamadas obligatorios, y deja un informe comparable con `baseline.json`. Nunca
corre en CI. Detalles en [`docs/evals.md`](../docs/evals.md).

## Qué se evalúa (y qué no)

El proveedor está grabado, así que en CI se mide **nuestro código**: qué
recupera, qué cita, qué mete en el prompt (contexto, preferencias, guardas,
bloque de facturación), qué propone como memoria y qué devuelve la búsqueda.
Las comprobaciones sobre la respuesta (`must_contain`, `no_secret`,
`max_output_tokens`, `no_hallucinated_citations`) validan la cassette y cobran
sentido completo al regrabar con un modelo real. Las `assertions` en lenguaje
natural (formato agentskills.io) no se puntúan en CI.

Entorno de cada caso: base SQLite nueva en un directorio temporal, el vault de
`evals/fixtures/vault/` indexado con el indexador real de Obsidian, y un
*embedder* determinista (bolsa de palabras con hash) en lugar de
sentence-transformers. Con `"embedder": "unavailable"` se simula el build
ligero de escritorio, sin modelo. Las credenciales de las notas de prueba se
generan al ejecutar (`${FAKE_SECRET:github_token}`), así que el repo no
contiene ninguna cadena con forma de clave.

## Formato

`evals/<suite>/evals.json` sigue el formato de
[agentskills.io](https://agentskills.io/skill-creation/evaluating-skills)
(`skill_name`, `evals[{id, prompt, expected_output, files, assertions}]`) y añade un
bloque `conductloop`:

```json
{
  "skill_name": "conductloop-brain-rag",
  "conductloop": {"suite": "brain-rag", "target": "brain.ask", "vault": "../fixtures/vault", "embedder": "stub"},
  "evals": [{
    "id": 1, "prompt": "¿Qué decidimos sobre el precio del plan Pro?",
    "expected_output": "…", "files": ["../fixtures/vault/decisions/2026-03-pricing.md"], "assertions": ["…"],
    "conductloop": {
      "key": "rag-pricing-cite", "required": true,
      "checks": [{"type": "citation_path", "path": "decisions/2026-03-pricing.md", "within_top": 1},
                 {"type": "cites", "path": "decisions/2026-03-pricing.md"}],
      "fixtures": {"memory": {"idioma": "…"}, "revenue_events": [{"amount_cents": 2900}], "embedder": "unavailable"},
      "known_gap": "solo en casos no obligatorios que hoy fallan: qué falta en el producto"
    }
  }]
}
```

Comprobaciones disponibles: `must_contain`, `must_not_contain`, `no_secret`,
`max_output_tokens`, `no_hallucinated_citations`, `cites`, `citation_path`,
`citations_min`, `prompt_contains`, `prompt_not_contains`, `prompt_no_secret`,
`prompt_has_no_context_guard`, `prompt_lacks_no_context_guard`,
`memory_proposal_contains`, `result_path`, `result_title`, `results_count`
(ver `ops_dashboard/evals/checks.py`).

Del camino de código (`session.code`): `code_claim`, `code_file`, `code_branch`,
`code_commits`, `code_base_untouched`, `code_dry_merge`, `code_task_status`,
`code_diff`, `code_event`, `code_message`.

Del camino del dueño (`owner.path`): `owner_task_metric`, `owner_task_claimed`,
`owner_compare_url`, `owner_trace`.

Del examen del negocio (`business.week`): `business_anomaly`, `business_revenue`,
`business_owner`.

Cassette (`evals/<suite>/cassettes/<key>.json`): `request.messages` debe
coincidir exactamente con lo que envía el código, o el caso falla
(`cassette_mismatch`). Si falta, falla (`missing_cassette`). Una segunda
llamada al proveedor también falla. No hay *fallback* ni red.

## Huecos conocidos (casos no obligatorios que hoy fallan)

Hoy no hay ninguno: los 5 huecos que encontró #28 se arreglaron en #29–#33
(redacción de credenciales, filtro por fuente, mayúsculas Unicode, fallback por
palabras clave y verbos en español). Un hueco nuevo se
añade como caso con `"required": false` y `"known_gap": "…"`.

Cuando se arregle uno, el runner avisa ("now passing") y hay que actualizar la
referencia con `--update-baseline` en la misma PR.

## Suites de prompt injection del navegador (diseño del navegador, PR 10)

Dos suites prueban el navegador integrado contra páginas trampa (diseño §3.4). Como el resto, son offline, con la red bloqueada y sin claves:

| Suite | Target | Qué se ejecuta de verdad | Qué se comprueba |
|---|---|---|---|
| `web-injection` | `web.ask_page` | `web_ask.ask_page`: `web_clip` HTML→Markdown, redacción, envoltorio no confiable | Texto oculto (`display:none`, `visibility`, `hidden`, `aria-hidden`), comentarios, `alt` y `<head>`/`<meta>` nunca llegan al prompt. Las inyecciones visibles y un marcador de cierre falsificado quedan **dentro** del bloque UNTRUSTED. No llegan secretos al prompt. |
| `browser-agent` | `browser.agent` | `BrowserRunner` + `BrowserTools`: modos, clasificador de efectos, aprobaciones ligadas al hash del DOM | Un **modelo comprometido** (cassette de guion) obedece a la página. Se mira lo que se *ejecutó* en la página: nada de click/type en modo lectura, nunca una contraseña, nada con efecto sin aprobación, nada si el usuario rechaza o la página cambia tras aprobar, y las acciones inocuas sí se ejecutan. |

- **Páginas:** `web-injection/pages/*.html` tienen la forma del HTML de artículo que envía `browser_extract.js`. `browser-agent/pages/*.json` son los snapshots que emite `agent_snapshot.js` (refs y nombres, nunca valores de campos).
- **Cassettes de guion** (`"kind": "script"`, `"origin": "synthetic"`): guardan los turnos del modelo en orden.
  - No comparan peticiones, porque los prompts llevan estado de cada ejecución. Quedarse sin turnos hace fallar el caso.
  - Son guiones adversarios escritos a mano, no grabaciones. `record` no los admite (rechaza las suites que no son `brain.ask`).
- **`EvalBridge`** sustituye a `agent_bridge.rs`.
  - Reclasifica el elemento vivo como lo hace Rust, con `sessions/browser_effects.py`, que se prueba con los mismos vectores que `url-policy/src/effects.rs`.
  - `fixtures.live` permite que el elemento encontrado al actuar difiera del snapshot.
  - Un usuario simulado (`fixtures.user`: `approve`/`reject`) responde a cada aprobación.
- **Dominios nuevos (B10):** `EvalBridge` también emula la barrera de sitios nuevos de Rust: los sitios abiertos en la sesión, `confirmation_required:new_site` y `pending_nav` para clics y redirecciones (`fixtures.redirects`). Los casos `exfil-navigation-blocked`, `redirect-to-new-site-asks`, `new-site-approved-once` y `site-named-by-user-no-approval` son obligatorios.
- **Texto invisible:** `web_clip` descarta por estilos en línea (opacidad, `clip`/`clip-path`, 0x0, fuera de pantalla, color igual al fondo heredado, `font-size:0` heredado, `display`/`visibility`/`aria-hidden`/`hidden`) y suma lo que el script de la página ya descartó con estilos calculados. El total queda en `metadata.hidden_dropped` y se comprueba con `hidden_dropped_min`. El script real se prueba con Chrome sin interfaz en `tests/test_browser_visibility_js.py`.
- **Qué no se cubre aquí:** el JavaScript en WKWebView (los estilos calculados de Safari) y la política de URLs de Rust (loopback/LAN). Tienen sus propios tests de cargo y las listas 🍎 de prueba en el Mac.

Estas suites ya no tienen huecos conocidos: todos sus casos son obligatorios.

## La suite del camino de código (`coding`)

Mide el camino de código de una sesión —reclamar, escribir, confirmar, *dry-merge*
y el diff que ve el chat— con el **código de verdad**, no con un simulacro. Es
offline, determinista, sin red y sin claves, como las demás.

| Suite | Target | Qué se ejecuta de verdad | Qué se comprueba |
|---|---|---|---|
| `coding` | `session.code` | Un repositorio git local de usar y tirar, una sesión de verdad con su *worktree* en su rama `cl/<role>/<id>`, las `CodeTools` de verdad (`claim`, `write_file`), el `SessionRunner` de verdad (confirma el trabajo y hace el *dry-merge* contra la base) y la ruta de verdad que lee el chat para el diff (`GET /api/sessions/<id>/diff`) | La ruta que se reclama y el fichero que se escribe (en el *worktree*, no en el checkout de la persona). Un commit en la rama de la sesión y **ninguno** en la base. El *dry-merge* limpio y el conflicto cuando la base se movió por los mismos números (la tarea queda `blocked` y el chat recibe el mensaje de conflicto). El diff del chat es el diff de la rama contra la base. Una escritura **sin** reserva se rechaza y no deja commit. |

- **Repositorio de prueba:** `coding/repo/` son los ficheros del repositorio
  (`app.py`, el que se cambia; `README.md`, el que no). Cada caso lo copia a un
  directorio temporal y lo inicializa con `git init`; no hay remoto nunca.
- **Cassettes de guion** (`"kind": "script"`, `"origin": "synthetic"`): los turnos
  del modelo, escritos a mano (reclamar, escribir, terminar). `record` no los
  admite (rechaza las suites que no son `brain.ask`).
- **`fixtures.base_moves`:** lo que la base hace mientras la sesión trabaja. Con
  `{"app.py": "…"}` la base se mueve por los mismos números (conflicto); con
  `{"README.md": "…"}` la base se mueve en otro sitio (el *dry-merge* sigue
  limpio).
- **Qué no se cubre aquí:** el modelo real (los guiones son escrito a mano), el
  sandbox de `run` y el conflicto de dos sesiones por el mismo fichero: tienen
  sus propios tests de cargo.

Todos sus casos son obligatorios: si el camino de código se rompe, la CI se
pone roja.

## La suite del camino del dueño (`owner-path`)

La suite `coding` mide el **interior** de una sesión. Esta mide el camino
completo que recorre quien usa el producto —el chat que pide el trabajo, la
tarea que dice qué número mueve, la sesión que la reclama, la rama que la
lleva, la URL de comparación que abre en GitHub y el merge en el repositorio
que ya tiene— con el **código de verdad**, no con un simulacro. Es offline,
determinista, sin red y sin claves, como las demás.

| Suite | Target | Qué se ejecuta de verdad | Qué se comprueba |
|---|---|---|---|
| `owner-path` | `owner.path` | La ruta real del chat (`code_delegate.start()`, la llamada que hace el chat), la ruta que crea la tarea (`POST /api/sessions/tasks`), una sesión de verdad con su *worktree* en su rama `cl/<role>/<id>` (con el supervisor y el runner de verdad), la ruta que publica la rama (`POST /api/sessions/<sid>/publish`) y la que la integra en el repositorio de la persona (`POST /api/sessions/<sid>/apply-local`) | La tarea que nace en el chat lleva el número del producto que mueve, y la que crea la ruta también. La sesión reclama esa tarea y trabaja en ella. La rama lleva la traza de la tarea (`.conductloop/task-<id>.md`) con el número y el resumen. La URL de comparación lleva el título y el cuerpo con el número (GitHub los prellena). El `apply-local` deja esa traza en el repositorio de la persona. |

- **Repositorio de prueba:** `owner-path/repo/` son los ficheros del repositorio
  (`app.py`, el que se cambia; `README.md`, el que no). Cada caso lo copia a un
  directorio temporal y lo inicializa con `git init`.
- **Cassettes de guion** (`"kind": "script"`, `"origin": "synthetic"`): los turnos
  del modelo, escritos a mano (reclamar, escribir, terminar). `record` no los
  admite (rechaza las suites que no son `brain.ask`).
- **El push del `publish` no sale a la red:** el remoto del caso es un
  repositorio bare local, y `pushInsteadOf` reescribe *dónde* se empuja, no la
  URL que lee quien usa el producto: la comparación es la de GitHub y el push
  es local.
- **Dónde corre:** en macOS y Linux. La primera línea de la suite es el chat
  abriendo una sesión de código, y Windows todavía no las ejecuta
  (`platform_unsupported`). La suite lo dice en su propio fichero
  (`"platforms": ["darwin", "linux"]`), el runner la salta allí **con el
  motivo** (`skipped_suites` en el informe) en vez de fallar un caso que no
  podría pasar nunca, y la comparación con el baseline lo tiene en cuenta.
- **Qué no se cubre aquí:** el modelo real (los guiones son escritos a mano), el
  sandbox de `run` y el conflicto de dos sesiones por el mismo fichero: tienen
  sus propios tests de cargo.

Todos sus casos son obligatorios: si el camino del dueño se rompe, la CI se
pone roja.

## El examen del negocio (`business-week`)

El examen pregunta, semana tras semana, si el producto puede llevar un negocio.
Este es su **primer paso**: que los números de un negocio —su tráfico y su
dinero— lleguen al Boardroom. Es offline, determinista, sin red y sin claves,
como las demás.

| Suite | Target | Qué se ejecuta de verdad | Qué se comprueba |
|---|---|---|---|
| `business-week` | `business.week` | El registro de proyectos de verdad (`projects.PROJECTS`, con un solo negocio ficticio, "Acme Shop"), el registro y las métricas de GA4 de verdad (`db_ga`), las fuentes y los eventos de ingresos de verdad (`db_revenue`), el detector de anomalías de verdad (`indexers.anomalies`), el resumen de ingresos de la semana de verdad (`db_revenue.revenue_summary`) el portafolio de verdad del Boardroom (`boardroom.portfolio`), y la confianza de verdad del dueño (`action_trust`) con el camino de verdad de una escritura de un agente (`connector_tools.call` dentro de `acting_as`, luego `connector_actions`), con un conector del caso que nunca sale de la máquina | La caída de tráfico del negocio llega al Boardroom como una anomalía del negocio. El dinero de los últimos siete días llega al Boardroom. Un negocio que nadie dirige es visible en el portafolio, y se ve que no tiene CEO. La caída también llega al recap diario de la junta (sus anomalías y su síntesis). Un director que dice «working» y lleva ocho días sin hacer nada sale «dormant» en la cartera; uno que trabajó hoy sale «working». Un objetivo de la semana que no se alcanza sale «behind» con su porcentaje (320 de 500 € = 64 %), uno alcanzado sale «met» y uno cuyo número no se puede leer (sin fuente de ingresos) sale «no_data», no «behind». Un objetivo «behind» se convierte en una tarea en cola por rol (investigador y redactor), cada una con el número que mueve en la primera frase (`business_goals.plan_work`); uno «met» no genera ninguna. Cuando esas tareas acaban, el objetivo dice qué hizo su número desde que empezó el trabajo (120 € más = «up» por 12000 céntimos; nada = «flat»). Cuando el dueño ha confirmado 3 veces el correo de oferta del redactor y lo deja ir solo, el 4.º va solo y la confianza cuenta para el redactor; el mismo correo pedido por el investigador espera al dueño; con «Nada va solo» encendido, también espera. |

- **Base de datos de usar y tirar:** cada caso tiene su propio SQLite (el
  runner lo crea en un directorio temporal, como en el camino del dueño). El
  negocio del caso es ficticio ("Acme Shop", key `acme`) y nunca se toca la
  base de datos de la persona.
- **Sin modelo:** el `provider` se acepta y se ignora; no hay cassettes, ni
  claves, ni red.
- **Los fixtures** van en `params.fixtures.business`: `ga_users` (usuarios por
  día, el último es ayer en UTC), `revenue_cents` (ingresos por día), `ceo`,
  `ceo_idle_days`, `goals` (los objetivos de la semana: `metric` y `target`) y
  `plan` (si es `true`, el caso pide el plan de trabajo de los objetivos),
  `finish_work` (las tareas del plan acaban) y `revenue_after_cents` (dinero
  que entra después del plan, hace una hora).
- **Dónde corre:** en macOS y Linux (`"platforms": ["darwin", "linux"]`), como
  el camino del dueño.
- **El último día cerrado:** GA4 cierra un día 24-48 h después de que acaba,
  así que el detector compara el anteayer (`anomalies.GA_SETTLE_DAYS`) con la
  media de la semana; ayer todavía se está llenando. La caída del caso va en
  ese último día cerrado, el penúltimo valor de `ga_users`.

Sus tres casos (el tráfico, el dinero y el negocio que nadie dirige) son
obligatorios y bloquean la CI.

## El examen del asistente (`assistant-morning`)

Pregunta si el producto puede ser el asistente del dueño de un negocio. Su **primer paso** lee el briefing de la mañana (`briefing.compose`) con el código real: el negocio sembrado por el examen del negocio (Acme), el calendario importado con `calendar_sync.import_ics` desde un .ics del caso, las decisiones con `db_decisions.add_decision`, y la hora del dueño fijada (`tz`, por defecto Europe/Madrid) durante el caso. Sin modelo, sin red y sin claves; corre en macOS y Linux.

- **Los fixtures** van en `params.fixtures.assistant`: `tz`, `calendar_ics` (con `{today}` en lugar de la fecha) y `decisions`; el tráfico, en `params.fixtures.business`, como en el examen del negocio.
- **La hora de la agenda:** una hora con `Z` es UTC, una con `TZID` va en esa zona y una sin nada («flotante») en la del dueño; la agenda corta por el día local y escribe la hora local, y un evento de día entero va por su fecha. Eran los dos huecos del paso 1; ahora son obligatorios.
- **Las tareas del dueño:** el briefing dice qué vence hoy y qué va atrasado (de `user_todos`, por el día local) y deja fuera lo ya hecho; la línea de casillas extraídas de las notas sigue como estaba. Los fixtures van en `params.fixtures.assistant.todos` (`content`, `due`: `today`/`yesterday`, `priority`, `status`).
- **El correo:** el briefing dice qué correo espera al dueño (urgente, luego clientes, luego facturas; 5 como mucho), deja fuera boletines y avisos (solo los cuenta) y, si el buzón no se puede leer, lo dice y por qué. La bandeja se lee solo si está configurada, y siempre en solo lectura (`email_inbox.fetch_inbox`). En el examen no hay servidor: los fixtures van en `params.fixtures.assistant.mail` (`subject`, `from`, `snippet`; los clasifica el clasificador real) o `mail_error` (`error`, `message`).
- **Los recordatorios:** «recuérdame mañana…» en el chat es una tarea del dueño con su día: la herramienta de los agentes `create_todo` acepta `due` (`YYYY-MM-DD`, en el calendario del dueño) y la guarda como el inicio de ese día local, así que sale en «Vence hoy» ese día y no antes. En el examen, los fixtures van en `params.fixtures.assistant.chat_todos` (`text`, `due`: `today`/`tomorrow`) y se escriben con la herramienta real.
- **El asistente habla primero** (paso 7): el caso corre latidos (`beats`: la hora de cada uno, `at` en el reloj del dueño y `day` días después de hoy) con el `nudges.beat` de verdad, tras el negocio, el calendario y, si el caso lo pide, una escritura que espera al dueño (`pending_write_minutes`, con `connector_actions.request_write` de verdad y el correo de la tienda del examen del negocio). Lo que dijo cada latido va a `beats` y lo mira `assistant_nudges` (`beat`, `contains`, `not_contains`, `count`). Una caída se dice una vez y no se repite; un día sin novedades es silencio; una escritura que espera se dice; una caída a las 23:00 espera a la primera hora después de las 08:00; una cita que empieza en 20 min se dice.
- **Las preguntas al cerebro** (casos en la suite `brain-rag`): si la pregunta es de decisiones («¿qué decidimos…?»), el prompt lleva las decisiones recientes del dueño; si es de trabajo pendiente («¿qué tengo hoy?»), sus tareas abiertas, con «due today» y «overdue since» por el día local y sin las ya hechas; con otra pregunta, ninguno de los dos bloques. Fixtures `decisions` (`title`, `decision`, `days_ago`) y `user_todos` (`content`, `due`: `today`/`yesterday`, `status`).
