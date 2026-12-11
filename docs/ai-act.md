# Clasificación según el AI Act

Reglamento (UE) 2024/1689, CELEX 32024R1689. Fecha: 2026-12-01 · Revisión: 2026-12-03.

## Sistema evaluado

- **Descripción:** herramienta local que recoge, filtra y puntúa ofertas de LinkedIn para una persona. La puntuación es determinista: no usa modelos ni azar, y valora ofertas contra el perfil. La memoria semántica (Mem0) usa `text-embedding-3-small` con la API remota configurada o `nomic-embed-text:latest` con Ollama local. `OPENCODE_CHAT_MODEL` queda como variable de configuración (por defecto `opencode-go/hy4-flash`); Mem0 se llama sin inferencia y el guardado no llama a un modelo de chat.
- **Rol de la persona responsable:** responsable del despliegue, la persona que configura y ejecuta el proyecto en su Mac. Proveedor: ninguno; el sistema no se comercializa ni se pone en servicio para terceros. `docs/CONSTITUTION.md` declara el rol en el tratamiento de datos (responsable).

## Categoría propuesta

- **Categoría:** riesgo mínimo.
- **Motivo:** La finalidad confirmada es recoger, filtrar y puntuar ofertas según el perfil de la persona usuaria; no hay prácticas prohibidas, producto del anexo I, uso del anexo III ni obligaciones de transparencia del art. 50 en el sistema actual.
- **Artículos y anexos:** art. 5, art. 6.1 y 6.2, anexos I y III, art. 50; ausencia de coincidencia según el paso 6 de la guía.

## Recorrido de la clasificación

| Paso | Pregunta | Respuesta | Artículo |
| --- | --- | --- | --- |
| 1 | Prácticas prohibidas | No: no hay manipulación, biometría, emociones ni puntuación ciudadana. | art. 5 |
| 2 | Producto del anexo I | No: no es componente de seguridad de un producto armonizado. | art. 6.1, anexo I |
| 3 | Ámbito del anexo III | No: la finalidad es recoger, filtrar y puntuar ofertas según el perfil. La puntuación valora ofertas, no selecciona ni evalúa personas. | art. 6.2, anexo III |
| 4 | Excepciones | No aplica: el paso 3 no dio alto riesgo. | art. 6.3 y 6.4 |
| 5 | Transparencia | No aplica: no interactúa con personas ni genera contenido sintético. | art. 50 |

Al añadir la puntuación se repitieron los pasos 3 y 5; la clasificación no cambia. Si la puntuación pasa a valorar personas, o un modelo empieza a decidir sobre ofertas, hay que repetir los pasos 3 y 5, porque la finalidad cambia.

## Obligaciones asociadas

Sin obligaciones específicas del Reglamento más allá de la alfabetización en IA y los códigos de conducta voluntarios. No se afirma que estén resueltas.

## Siguiente revisión

Al cambiar el modelo de chat o el encargado de la API de OpenCode, al añadir un modelo que puntúe o recomiende ofertas, o ante cualquier decisión sobre ofertas o personas.

Documento orientativo: no certifica cumplimiento ni es asesoramiento jurídico.

Fuente: `pyproject.toml`, `README.md`, `docs/CONSTITUTION.md`, `src/job_helper/domain/fit_score.py`, `src/job_helper/infrastructure/ai/semantic_memory.py`, `src/job_helper/bootstrap/daily_shortlist.py`; entrevista (2026-12-01).
