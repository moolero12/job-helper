# Threat model

La redacción de candidaturas recibe texto externo de las ofertas y de las notas de cultura. El adaptador pasa esos textos como datos al modelo, carece de herramientas de ejecución y rechaza redirecciones HTTP. Guarda la respuesta como Markdown en `output/`, ignorado por Git. La persona revisa posibles afirmaciones sin respaldo antes de usarla.

Fecha: 2026-12-01 · Revisión: 2026-12-04.

## Activos

| Activo | Dónde está | Por qué importa |
| --- | --- | --- |
| Cookie de sesión li_at | Perfil .job-helper/ (ignorado) | Da acceso a la cuenta de LinkedIn |
| Token de GitHub y claves Langfuse | .env (ignorado) | Permite abrir issues/PR y consultar trazas |
| Perfil y criterios reales | profile.md y criteria.yaml (ignorados) | Contienen los datos de búsqueda de la persona |
| Clave de la API de OpenCode | .env (ignorado) | Permite usar la API de OpenCode, con coste por uso |
| Servicios locales | Langfuse y Qdrant de la memoria en 127.0.0.1 | Procesan trazas y los vectores de la memoria |
| Perfil, descripciones de ofertas y memoria | data/mem0-qdrant, data/mem0_history.db, data/mem0 y data/offer-state.sqlite (ignorados) | Copias del texto original del perfil y de las ofertas evaluadas; las ofertas se bloquean a los 30 días y se suprimen con borrado manual 5 años después del bloqueo; `offer-state.sqlite` guarda solo el ID, el estado y la fecha de marcado, sin descripciones |
| Registro local de incidentes y ejecuciones | data/run-block y data/runs.jsonl (ignorados) | El fichero de bloqueo y el log de ejecuciones nombran la señal de riesgo y su fecha para que la persona revise; no contienen cookies ni secretos |

El almacenamiento de Qdrant (`data/mem0-qdrant`) lo fija `.mem0/docker-compose.yml`; solo la carpeta de Mem0 deriva de `data_dir` (RF-03).

Decisión: no hay copias de seguridad de los ficheros reales (`.env`, `.job-helper/`, `data/`, `output/`, `profile.md`, `criteria.yaml` y `.langfuse/`). Solo existen en el Mac de la persona y están ignorados por git. La pérdida de esos ficheros es aceptable por decisión de la persona responsable, porque el repositorio conserva las plantillas versionadas `profile.example.md` y `criteria.example.yaml` para recrear la configuración. Este documento no añade copias ni mecanismos de restauración.

## Actores

| Actor | Acceso | Motivación |
| --- | --- | --- |
| Persona usuaria | Local, dueña del equipo | Usar la herramienta para su búsqueda de empleo |
| Scripts del proyecto | Perfil de Chrome y ficheros locales | Recoger y filtrar ofertas |
| Langfuse y Qdrant de la memoria, locales | Solo 127.0.0.1 | Registrar trazas y guardar los vectores de la memoria |
| API de OpenCode | Servicio externo; recibe el texto del perfil y, por oferta, su título y su descripción | Embeddings de la memoria; es encargada del tratamiento (DP-10) |
| LinkedIn | Servicio externo de origen de ofertas | Fuente pública de ofertas |

No hay otros usuarios ni perfiles de acceso: el sistema es de una sola persona, en local y sin servicio remoto (`docs/CONSTITUTION.md`, «Alcance»).

## Amenazas y mitigaciones

| Id | Amenaza | Activo | Mitigación |
| --- | --- | --- | --- |
| T-01 | Inyección de instrucciones por el texto de las ofertas | Llamadas de Mem0 para los embeddings y descripciones de ofertas | Mem0 se llama con `infer=False`: el texto de la oferta no pasa por un modelo de lenguaje al guardar; la puntuación no usa modelos, el código no lee respuestas de modelo y ninguna acción depende de ellas |
| T-02 | Fuga de datos al endpoint de embeddings | Perfil, criterios y ofertas evaluadas | Con Ollama en `127.0.0.1:11434`, los embeddings se generan en local; con una API remota, solo recibe el texto del perfil, el título y la descripción de cada oferta, nunca `hiring_contact`; el ID, la empresa, la URL y el total son metadatos locales; telemetría de Mem0 desactivada; el contrato de encargo se verifica antes de usar datos reales |
| T-03 | Envenenamiento de datos | Ofertas recogidas | Recolección acotada: `LinkedInJobSearch` escribe solo en la caja de búsqueda y en la caja de ubicación del filtro, hace clic solo para elegir ubicación y fecha, no hace clic en resultados y no inicia sesión; la ubicación se valida contra el mapa de ids verificados; los filtros son deterministas; la extracción de tarjetas es una función pura del dominio; sin entrenamiento propio |
| T-04 | Robo de cookie o sesión | Perfil Chrome | Perfil dedicado ignorado por git; sin automatización de login; puerto solo en 127.0.0.1 |
| T-05 | Secretos en logs o errores | .env, Langfuse y clave de la API de OpenCode | Mensajes sin cookie ni claves; la clave de la API va con `repr=False` y los errores de la memoria no incluyen clave, perfil, descripción ni IDs de ofertas; .env y data/ ignorados; el log de ejecuciones tiene claves cerradas y URL sin consulta ni fragmento, y marcador y origen de la señal sin URLs de frames; `data/run-block` y `data/runs.jsonl` usan O_NOFOLLOW donde existe; telemetría enmascarada |
| T-06 | Puerto local alcanzable desde la red | CDP, Langfuse y Qdrant de la memoria | Enlace solo a 127.0.0.1 (CDP en el puerto 9222 por defecto, Langfuse y `127.0.0.1:6334`); el puerto de CDP se guarda en `data/chrome-port`, ignorado por git, y está abierto mientras Chrome corre con el script |
| T-07 | Seguir navegando tras una señal de riesgo (CAPTCHA, actividad inusual o sesión cerrada) | Cookie de sesión y cuenta de LinkedIn | Freno fail-closed: `detect_risk` clasifica la URL, el título y los frames visibles de la página, sin leer su HTML; descarta los frames de telemetría conocidos antes de comprobar su visibilidad; un frame restante cuenta como visible si no se puede comprobar (RNF-02); no guarda URLs de frames; la recolección llama a `RunBrake.observe` en cada página al cargar, tras desplazar o leer y antes de extraer; RunBrake para la ejecución y escribe data/run-block, y las ejecuciones nuevas se rechazan hasta el borrado manual del fichero; Chrome queda abierto en la página de riesgo hasta que la persona lo cierra |
| T-08 | Copias de descripciones de ofertas más allá del plazo de bloqueo | Qdrant y historial de Mem0 | Bloqueo a los 30 días y supresión 5 años después del bloqueo, con la función de borrado manual que describe el README; sin borrado automático en esta versión |
| T-09 | Envío de textos a un destinatario no declarado por la telemetría de Mem0 | Perfil y ofertas evaluadas | `MEM0_TELEMETRY` vale `False` antes de crear el cliente, sin depender del entorno de la persona |

La recolección no persiste el contenido de las ofertas: lee las tarjetas de búsqueda, abre el detalle de las aptas con `open_offer` y devuelve una tupla en memoria. Tras cinco aperturas puede publicar una lista provisional en la memoria del kernel; si aparece una señal de riesgo, el hilo se detiene y el paso 4 deja de ofrecer esa lista al consultarlo otra vez. Una lista ya mostrada puede seguir visible hasta que la persona ejecute de nuevo el paso 4. El equipo de contratación no se escribe en disco ni entra en el log. La única huella en disco de una apertura es la URL saneada que el freno registra como visita en `data/runs.jsonl`. La shortlist sí guarda la descripción de las ofertas evaluadas en Qdrant y en el historial de Mem0, con bloqueo a los 30 días y supresión 5 años después (T-08); el `hiring_contact` no entra en esos almacenes.

T-02 sigue abierta hasta verificar el contrato de encargo con la API de OpenCode, pendiente antes de usar datos reales. T-01 se revisa si Mem0 pasa a inferir, si la puntuación pasa a usar un modelo o si el código empieza a leer su respuesta: el riesgo cambia y hay que reevaluarlo.

## Riesgo residual

La detección de riesgo ya no mira el HTML de la página: una verificación que no aparezca en la URL, en el título ni en un frame visible con marcador de desafío no frena la ejecución. Escribir en la caja de búsqueda y en la caja de ubicación del filtro, y hacer clic en los filtros, puede contar como automatización que las condiciones de uso de LinkedIn no permiten; la persona usuaria conoce ese riesgo y lo acepta.

Queda el riesgo de que la sesión de LinkedIn expire o de que cambie el DOM de las páginas de búsqueda y de detalle: la extracción no depende de clases CSS de LinkedIn (reconoce el enlace `/jobs/view/<id>` y el texto visible; el detalle, los encabezados «Descripción» y «Conoce al equipo de contratación»), pero un cambio de DOM puede dejar la recolección sin tarjetas o el detalle sin textos; una página sin resultados no es un error y la persona debe revisar las primeras ejecuciones. Si LinkedIn cambia sus URL o títulos, los marcadores de riesgo pueden quedar desfasados; el freno es fail-closed y la persona revisa el fichero de bloqueo y el log. Las amenazas de la memoria y de la API de OpenCode (T-01, T-02) quedan abiertas hasta verificar el encargo.

La persona que configura y usa el proyecto acepta el riesgo residual. Es la usuaria y la interesada principal del tratamiento; los reclutadores mencionados en las ofertas son terceros interesados con un impacto mínimo según el criterio de `docs/dpia.md` (secciones 2 a 4).

Documento orientativo: no certifica cumplimiento ni es asesoramiento jurídico.

Fuente: `src/job_helper/infrastructure/browser/chrome_session.py`, `open_chrome.py`, `session_policy.py`, `risk_signal.py`, `run_brake.py`, `run_block.py`, `run_log.py`, `search_url.py`, `job_card.py`, `offer_detail.py`, `linkedin_jobs.py`, `src/job_helper/infrastructure/ai/semantic_memory.py`, `offer_state.py`, `src/job_helper/application/build_daily_shortlist.py`, `src/job_helper/bootstrap/list_daily_shortlist.py`, `offer_state_store.py`; `.env.example`; `.langfuse/docker-compose.yml`; `.mem0/docker-compose.yml`; `README.md`; `.gitignore`; entrevista (2026-12-01).
