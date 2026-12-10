# Evaluación de impacto en la protección de datos (DPIA)

La generación de candidaturas añade un tratamiento pendiente de revisión por la persona responsable. Al elegir una oferta y ejecutar la generación, se envía al chat configurado el CV original o adaptado, el título, la empresa, la descripción y, si se aportan para la carta, las notas de cultura. Con Ollama local no hay envío remoto; con OpenCode remoto se mantiene la verificación del encargo pendiente antes de usar datos reales. Los borradores se guardan en local dentro de `output/candidaturas/` hasta su borrado manual.

Las referencias siguientes al envío a OpenCode describen la configuración remota. Con Ollama local en `127.0.0.1:11434`, los embeddings del perfil y de las ofertas se generan en el equipo.

Reglamento (UE) 2016/679, art. 35. Fecha: 2026-12-01 · Revisión: 2026-12-03.

## Datos del proyecto

- **Rol en el tratamiento:** responsable.
- **Interesados:** la persona que configura y usa el proyecto y las personas de terceros que aparecen en las ofertas leídas: reclutadores y equipos de contratación. Las ofertas públicas que los mencionan se tratan como datos personales de terceros (consulta legal respondida el 2026-12-02). No se tratan datos de menores de 14 años.
- **Categorías especiales:** no.
- **Encargados:** la API de OpenCode, para los embeddings de la memoria semántica (RGPD 28). Subencargados: OpenAI para los embeddings, y los que la API declare.
- **Estado de la DPIA:** hecha el 2026-12-02 y revisada el 2026-12-03; la revalidación del 2026-12-04 está pendiente de revisión por la persona responsable. El historial de revisiones está al final de este documento.

## 1. Descripción del tratamiento y sus fines

La finalidad es recoger, filtrar y puntuar ofertas de LinkedIn para una persona, en su propio Mac. La puntuación es determinista y valora ofertas contra el perfil; no toma decisiones sobre personas ni las perfila. El perfil se guarda en un fichero local ignorado por git. El tratamiento incluye el detalle de oferta: `extract_offer_detail` saca el texto visible de la descripción y de la sección «Conoce al equipo de contratación», que trae nombres y cargos de reclutadores —datos personales de terceros, de fuente pública y con carácter profesional—.

El tratamiento incluye también la shortlist diaria y una memoria semántica. El flujo de datos es este:

- A la API de OpenCode, que actúa como encargada para los embeddings, van el texto del perfil, el título y la descripción de cada oferta evaluada. El chat no recibe ese texto al guardar (`infer=False`). El contacto de contratación no se envía. El encargo de la API de OpenCode sigue pendiente de verificar.
- El ID de LinkedIn, la empresa, la URL y el total de encaje de cada oferta no se envían a la API: se guardan como metadatos locales en Mem0, en Qdrant (`data/mem0-qdrant`) y en el historial de Mem0 (`data/mem0_history.db`). La configuración de Mem0 queda en `data/mem0`. Qdrant escucha solo en `127.0.0.1`. El almacenamiento de Qdrant lo fija `.mem0/docker-compose.yml` (`../data/mem0-qdrant`); solo la carpeta de Mem0 deriva de `data_dir`.
- La telemetría de Mem0 está desactivada: `MEM0_TELEMETRY` vale `False` antes de crear el cliente, sin depender del entorno de la persona.
- `data/offer-state.sqlite` guarda solo el ID de LinkedIn, el estado de cada oferta (`visto`, `rechazado` o `aplicado`) y la fecha de marcado en UTC.

Plazos de conservación:

- El texto original de cada oferta evaluada, en Qdrant y en el historial de Mem0, lleva `saved_at` (fecha de guardado en UTC, metadato local con la finalidad de aplicar el bloqueo y la supresión). A los 30 días la oferta queda bloqueada: sin tratamiento ordinario ni acceso desde el flujo normal, solo a efectos de conservación. El bloqueo dura 5 años; el plazo es una decisión de la persona como criterio general de prescripción de acciones personales (CL-01). Cumplido el plazo, la función de borrado manual suprime el vector y las filas del historial de la oferta, según el README. No hay borrado automático.
- El texto del perfil en la memoria se reemplaza en cada ejecución.
- `hiring_contact` vive solo en memoria durante la ejecución: no se escribe en disco, no entra en la memoria, en el estado, en los errores ni en el log.
- Las URLs de las ofertas abiertas quedan solo como visitas saneadas registradas por el freno en `data/runs.jsonl`, que también recoge cada ejecución de la shortlist.
- La recolección escribe en LinkedIn la consulta y la ubicación que salen de `criteria.yaml`: los roles y la modalidad en la caja de búsqueda, y la ubicación en su filtro. Son los mismos datos que antes iban en la URL. No se recoge ningún campo nuevo, y la fecha se aplica con clics en el filtro de fecha.
- Si una versión futura persiste `hiring_contact`, la conservación y el aviso del art. 14.5.b se reevalúan antes de ese cambio.
- `profile.md` y `criteria.yaml` se conservan en la máquina de la persona hasta que los edita o borra a mano, sin borrado automático.
- El log de ejecuciones (`data/runs.jsonl`), el fichero de bloqueo (`data/run-block`) y el estado con su fecha de marcado (`data/offer-state.sqlite`) se conservan en `data/`, ignorado por git, hasta que la persona los borra a mano.
- Las trazas de Langfuse se conservan 30 días.

## 2. Necesidad y proporcionalidad

Base jurídica decidida: interés legítimo (RGPD 6.1.f). La exención de actividad estrictamente personal (RGPD 2.2.c) no ampara el tratamiento: el criterio del TJUE en C-212/13 y C-101/01 no la extiende a la búsqueda de empleo cuando hay datos de terceros. Los nombres del equipo de contratación son datos de terceros. El test de tres partes del considerando 47 se documenta aquí:

- **Interés:** real y lícito — la búsqueda de empleo de la propia persona, finalidad personal declarada en `docs/CONSTITUTION.md`.
- **Necesidad:** saber quién contrata antes de decidir si se visita un perfil aporta a esa búsqueda y no hay medio menos invasivo dentro de la herramienta para obtener el mismo dato de la oferta.
- **Equilibrio:** el impacto sobre los reclutadores es mínimo: dato profesional de una oferta pública, tratamiento local en la máquina de la persona, sin difusión, sin perfilado ni decisiones sobre esas personas. El contacto de contratación solo vive en memoria y no se persiste. El título y la descripción de la oferta, que pueden mencionar al equipo, se envían a la API de OpenCode como encargada; el ID, la empresa, la URL y el total se guardan como metadatos locales. Todo ello se bloquea a los 30 días y se suprime con borrado manual 5 años después del bloqueo, en Qdrant y en el historial local. La información al interesado se presta por el cauce del RGPD 14.5.b: informar individualmente a cada reclutador es un esfuerzo desproporcionado; el aviso publicado en el README, sección «Aviso a equipos de contratación», sustituye la notificación individual y mantiene el equilibrio. La exención decae si `hiring_contact` llega a persistirse.

Los datos se guardan en local y los ficheros reales están fuera de git; los puertos de depuración, de Langfuse y de Qdrant de la memoria escuchan solo en 127.0.0.1.

Proporcionalidad de la API de OpenCode: se envía el texto del perfil, el título y la descripción, que son lo necesario para los embeddings. El contacto de contratación no se envía, y las señales de confianza y el tamaño de empresa no se envían: solo sirven para la puntuación local. La verificación del contrato de encargo sigue pendiente: antes de usar datos reales, la persona confirma el contenido del RGPD 28.3, los subencargados (OpenAI para los embeddings y los que la API declare) y la ubicación o garantías de transferencia (RGPD 44–46). La implementación y las pruebas con datos ficticios no esperan a esa verificación.

## 3. Riesgos para los derechos de los interesados

| Riesgo | Probabilidad | Gravedad | Ítem y artículo |
| --- | --- | --- | --- |
| Recoger más campos de los necesarios del perfil | baja | media | DP-01, RGPD 5 |
| Exponer la cookie de sesión o secretos en registros | baja | alta | DP-11, RGPD 32 |
| Conservar el perfil y los criterios locales sin borrado automático | media | media | DP-01, RGPD 5 |
| Añadir puntuación o ranking sin revisar impacto | media | media | DP-14, RGPD 35 |
| Recoger nombres de terceros del equipo de contratación sin informarles individualmente | media | baja | DP-06, DP-01, RGPD 14, RGPD 5 |
| Enviar datos personales a un encargado (API de OpenCode) sin contrato de encargo verificado | media | media | DP-10, RGPD 28 |
| Conservar descripciones de ofertas en Qdrant y en el historial de Mem0 más de 30 días | media | baja | DP-01, RGPD 5.1.e |
| Enviar telemetría de Mem0 a un destinatario no declarado | baja | media | DP-10, RGPD 28.3 |
| Revelar cuándo la persona actuó sobre una oferta: `marked_at` guarda la fecha de `rechazado` y `aplicado`, que sí son acciones de la persona; la de `visto` la escribe la shortlist al evaluar la oferta | media | baja | DP-01, RGPD 5 |

La puntuación valora ofertas contra el perfil; no valora personas, así que DP-08 no aplica.

Los interesados son la persona que configura y usa el proyecto y los reclutadores mencionados en las ofertas. Probabilidad y gravedad son una valoración orientativa: para la persona, sobre su propia situación; para los reclutadores, un impacto bajo porque el dato es profesional, público en su fuente, tratado en local, sin difusión, sin perfilado y solo en memoria.

## 4. Medidas previstas

| Riesgo | Medida | Estado |
| --- | --- | --- |
| Campos de más | Solo los campos que pide la rúbrica; plantillas ficticias versionadas; el log de ejecuciones recoge solo las claves de su contrato y la URL sin consulta ni fragmento | revisar |
| Cookie o secretos en registros | .env, .job-helper/ y data/ ignorados; errores sin valores de cookie; el log de ejecuciones solo recoge la señal con su marcador y su origen, fechas, límites, URLs saneadas, avisos y el resultado final; el fichero de bloqueo solo recoge señal y fecha | implementado en chrome_session.py, run_brake.py, run_block.py y run_log.py |
| Conservación sin borrado automático | Plazos documentados en la sección 1: bloqueo a los 30 días y supresión 5 años después del bloqueo para las descripciones en Qdrant y en el historial de Mem0, con borrado manual según el README; la persona borra los demás ficheros locales a mano cuando deja de buscar | documentado; borrado manual |
| Puntuación sin revisar | Puntuación determinista (`score_offer`), sin modelo ni azar y sin valoración de personas. Repetir la DPIA al añadir un modelo que puntúe | implementado en fit_score.py; revisado con la shortlist |
| Envío a la API de OpenCode | Se envían solo el texto del perfil, el título y la descripción; el ID, la empresa, la URL y el total son metadatos locales; el encargo se verifica antes de usar datos reales | implementado en semantic_memory.py y build_daily_shortlist.py; verificación pendiente |
| Historial y vectores fuera de control | Qdrant en `127.0.0.1:6334` con datos en `data/mem0-qdrant`; historial en `data/mem0_history.db`; configuración de Mem0 en `data/mem0` por `MEM0_DIR`; `data/` ignorada por git | implementado en semantic_memory.py y .mem0/docker-compose.yml |
| Datos de terceros del equipo de contratación | Del detalle solo se extraen descripción, contacto, señales y tamaño (`extract_offer_detail`), sin imágenes ni otras secciones; `hiring_contact` vive solo en memoria, sin persistencia, y no entra en la memoria, el estado, los errores ni el log; fixtures de tests con datos ficticios; aviso publicado en el README (RGPD 14.5.b) | implementado en offer_detail.py y linkedin_jobs.py; documentado en el README y en la sección 2 |
| Fecha de marcado que revela el comportamiento de la persona | El registro guarda solo el estado y la fecha en UTC, sin campos adicionales. La fecha de `visto` la escribe la shortlist al evaluar la oferta, y la de `rechazado` y `aplicado` la escribe el adaptador al llamar a los atajos. Todas siguen el plazo del estado, se borran a mano con `data/offer-state.sqlite`, ninguna lectura del código las usa ni las envía a la API, y `data/` está ignorada por git | implementado en offer_state.py; borrado manual |

Las medidas las revisa la persona responsable, que es la única interesada principal. Los reclutadores son terceros interesados con un impacto mínimo según la sección 3. La verificación del contrato de encargo sigue pendiente antes de usar datos reales.

## Registro local de trazas

- **Monitoreo local de trazas:** Langfuse v4.90.0 activado con setup-langfuse; hooks y plugin de OpenCode registrados.
- **Dónde se guardan:** contenedores locales bajo .langfuse/ (Langfuse, Langfuse worker, ClickHouse 25.12, Postgres 17.12, Redis 7.4.12 y MinIO), enlazados solo a 127.0.0.1.
- **Retención documentada:** 30 días; `reset --drop-data` borra los datos locales de inmediato, tras confirmación de la persona; no quedan datos tras el reset.
- **Ámbito y acceso:** solo la persona en su máquina; las trazas no salen del equipo; sin telemetría anónima del producto.
- **Revisión y borrado anticipado:** la persona que configura el proyecto revisa las trazas; el borrado anticipado se hace con `setup-langfuse reset --drop-data`.

## Revisión

La persona que configura el proyecto revisa esta evaluación antes de cambiar el encargado de la API, añadir un modelo que puntúe ofertas, persistir `hiring_contact` o añadir cualquier otro tratamiento de datos personales.

Documento orientativo: no certifica cumplimiento ni es asesoramiento jurídico.

## Historial de revisiones

- **2026-12-01:** evaluación inicial, con la entrevista con la persona responsable. Base jurídica, finalidad, medidas y plazos de las secciones 1 a 4 de la versión inicial.
- **2026-12-02:** revisión de la primera versión. La persona responsable cerró los huecos y dio por revisadas las medidas. La única interesada era ella.
- **2026-12-02:** revalidación al entrar los reclutadores como terceros. Se añadieron la categoría de interesados, el test de tres partes de la sección 2, el riesgo y la medida de las secciones 3 y 4, y el aviso del art. 14.5.b en el README. La premisa inicial, «responsable e interesado coinciden y no hay derechos de terceros en juego», quedó corregida: los nombres del equipo de contratación son datos de terceros. Consulta legal respondida con las fuentes CELEX 32016R0679, 62013CJ0212, 62016CJ0434 y 62001CJ0101.
- **2026-12-03:** revalidación al entrar la shortlist diaria, la API de OpenCode y la memoria semántica. Las secciones 1 a 4 se revisaron. Consultas legales respondidas sobre el encargo y la conservación del texto de ofertas en la memoria; la verificación del contrato de encargo sigue pendiente.
- **2026-12-03:** revalidación al añadir los estados `rechazado` y `aplicado` con su fecha de marcado. El plazo no cambia con los estados nuevos.
- **2026-12-04:** revalidación al cambiar la recolección. La búsqueda escribe la consulta y la ubicación en LinkedIn y hace clic en los filtros, en lugar de construir URLs. Los datos que salen de la máquina, su destino y las medidas no cambian; la base jurídica, los plazos y la conclusión no cambian. Pendiente de revisión por la persona responsable.

Fuentes: `docs/CONSTITUTION.md`, sección «Datos personales»; `README.md`; `.env.example`; `.gitignore`; `.langfuse/docker-compose.yml`; `.mem0/docker-compose.yml`; `src/job_helper/domain/deduplication.py`, `src/job_helper/domain/offer_detail.py`, `src/job_helper/domain/search_url.py`, `src/job_helper/domain/risk_signal.py`, `src/job_helper/application/run_brake.py`, `src/job_helper/application/build_daily_shortlist.py`, `src/job_helper/application/offer_state_store.py`, `src/job_helper/infrastructure/storage/run_block.py`, `src/job_helper/infrastructure/storage/run_log.py`, `src/job_helper/infrastructure/browser/linkedin_jobs.py`, `src/job_helper/infrastructure/browser/open_chrome.py`, `src/job_helper/infrastructure/ai/semantic_memory.py`, `src/job_helper/infrastructure/ai/offer_state.py`, `src/job_helper/bootstrap/daily_shortlist.py`, `src/job_helper/bootstrap/list_daily_shortlist.py`; entrevista (2026-12-01); consultas legales respondidas (2026-12-02 y 2026-12-03).
