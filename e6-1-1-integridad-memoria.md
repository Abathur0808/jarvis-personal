# E6-1.1 — Verificación de integridad de memoria

**Fecha:** 8 de noviembre de 2026 · **Alcance:** solo verificación. Sin cambios en producción ni en datos. **M1 NO iniciada.**

---

## 1. Bases de datos identificadas

| Ruta | Tamaño | Rol |
|---|---|---|
| `data/jarvis.db` (+ `-wal` 4.2 MB, `-shm`) | 405 KB | **PRODUCCIÓN** — única BD del backend |
| `data/jarvis.db.bak-20261106` | 336 KB | Copia manual antigua |
| `data/backups/jarvis_backup_20261105_141952.db` | 176 KB | Backup del 05-11 |
| `data/backups/jarvis_e6_integrity_20261108_150108.db` | 426 KB | **Backup de esta auditoría (verificado)** |
| `data/webview/EBWebView/.../cache.db` | — | Caché de WebView2, **no es del backend** |

**Resolución de ruta**: `backend/core/config.py` → `JARVIS_DATA_DIR` (env, **no definida**: no existe `.env`, solo `.env.example`) → default `PROJECT_ROOT/data` → `backend/api/main.py:166` `Database(settings.data_dir / "jarvis.db")`. Los tests usan `tmp_path` (BDs desechables, no producción). **E5-4B, E5-4C y E6-1 apuntan a la misma base**: una sola `Database` en `app.state.db` compartida por `MemoryRepository`, `MemoryService` y `commitments`.

**Esquema**: verificado en vivo — `messages`+FTS5, `kv_store`, `profiles`, `memories`+FTS5, `agent_tasks`, `commitments` (sin FTS). Índices y triggers presentes. Sin migraciones versionadas: el esquema se crea idempotente en cada arranque (`executescript(SCHEMA)`); **no hay sistema de migraciones** — riesgo para M3 (columnas nuevas requerirán `ALTER TABLE` manual o extensión del SCHEMA con `PRAGMA table_info` checks).

## 2. Estado de los 17 recuerdos (verificado uno a uno)

| id | owner | cat | key | valor (recorte) | conf | status | source | msg |
|---|---|---|---|---|---|---|---|---|
| 1 | default | fact | name | Diego | .85 | **pending** | inferred | 423 «Me llamo Diego.» |
| 2 | default | goal | goal:que_recuerdes… | «que recuerdes cosas todo el tiempo porfavor…» | .7 | approved | inferred | 81 |
| 3 | memtest | preference | likes:el_cafe | el cafe | .7 | pending | inferred | 87 |
| 4 | fresh1 | fact | name | Diego | .85 | pending | inferred | 125 |
| 5 | fresh2 | fact | name | Diego | .85 | pending | inferred | 133 |
| 6 | **ana** | fact | name | **"y"** | .85 | pending | inferred | 147 |
| 7 | **ana** | fact | job | **"varios pasos y no modifiques archivos"** | .75 | pending | inferred | 204 |
| 8 | default | note | prueba_memoria_jarvis | guardado correcto… | 1.0 | approved | manual | — |
| 9 | **ana** | note | resultado_tarea_54e6b2c3faba | informe get_time/system_status | 1.0 | approved | manual | — |
| 10 | default | note | prueba_manual_jarvis | resultado correcto… | 1.0 | approved | manual | — |
| 11 | audit2 | fact | name | Diego | .85 | pending | inferred | 377 |
| 12 | default | goal | goal:que_me_explique… | petición de asistente autónomo | .7 | pending | inferred | 622 |
| 13 | default | goal | goal:que_logremos | «que logremos» | .7 | pending | inferred | 644 |
| 14 | default | goal | goal:que_esa_voz… | «que esa voz de FISH sea más rápida» | .7 | pending | inferred | 656 |
| 15 | default | preference | likes:mas_la_voz… | petición de mejora FISH | .7 | pending | inferred | 656 |
| 16 | default | goal | goal:ver_cual_es_la_raiz… | «Voy a arreglar tu memoria…» | .7 | pending | inferred | 725 |
| 17 | default | goal | goal:empezar_a_darte… | «Quiero que empieces a recordar…» | .7 | pending | inferred | 733 |

### Diagnóstico de los 13 `pending`
- **Por qué nunca se aprueban**: no existe flujo de aprobación. La vía inferida crea `pending`; `retrieve_for_context` solo lee `approved`; la UI/API de aprobación existe (`POST /memory/{user}/memories/{id}/approve`) pero **nada la invoca** (ni voz ni frontend). Resultado: la extracción inferida produce recuerdos invisibles permanentemente.
- **Contenido**: solo id 1 (`name:Diego`) y 3 (`likes:el_cafe`) son datos personales reales. El resto son **peticiones/instrucciones al asistente** mal clasificadas como `goal`/`preference` (ids 12-17), o datos de usuarios de test (4,5,11).
- **`approved` también contaminados**: id 2 es una petición («dime cómo lo puedo lograr»), ids 8-10 son notas de prueba, id 9 es un informe de tarea del agente guardado bajo `ana`.

### Falsos positivos confirmados (reproducidos)
- **id 6 `name:"y"`**: mensaje 147 = «¿Cómo me llamo y quién eres tú?» — `extract_candidates` **no descarta preguntas** (a diferencia de `commitments` que sí lo hace) y el patrón `me llamo\s+(\w+)` capturó la conjunción «y».
- **id 7 `job`**: mensaje 204 = instrucción al agente («realiza un análisis… Divide el trabajo en varios pasos y no modifiques archivos») — el patrón `trabajo en\s+(.+)` capturó el complemento de la instrucción.
- **ids 14/15**: el mismo mensaje 656 generó DOS recuerdos (`goal` + `preference`) de una sola petición sobre la voz FISH.

## 3. Diagnóstico de compromisos E5-4C

- Tabla `commitments` existe con el esquema esperado (id, owner_id, description, due, status, source_message_id, timestamps) + índice `(owner_id, status)`. **0 filas.**
- **Prueba de lectura reproducida** (sin insertar): `extract_commitments()` sobre los **124 mensajes `role=user` de `default`** → **0 candidatos**. Causa: `_OPEN_PATTERNS` están anclados a `^` con frases exactas («tengo que», «mañana voy a», «me comprometí»); el habla real por voz produce frases más largas, con prefijos («JARVIS, …») o estructuras distintas. Doble filtro adicional en `commitments_block` (intent o solapamiento ≥0.2) lo hace aún más restrictivo.
- La extracción se ejecuta en cada turno (`process_user_message` → `process_commitments`) y la recuperación filtra por `owner_id` correctamente. **E5-4C funciona; simplemente nunca dispara con lenguaje real.** No se tocó.

## 4. Aislamiento de usuarios

- **Asignación de `user_id`**: voz usa `VoiceConfig.user_id` (persistido en `data/voice_config.json`, valor `default`); HTTP usa `req.user_id` del body; el agente inyecta `task.user_id` en `recall_memory`/`commitments_list`.
- **Consultas revisadas**: `get_history`, `search_messages`, `list_memories` (kv), `retrieve_for_context`, `list_memories`/`get_memory`/`approve`/`reject`/`delete` (service), `pending_commitments`/`commitments_block` — **todas filtran por `user_id`/`owner_id`/`scope`**. La separación private/shared es correcta en el servicio.
- **RIESGO REAL — API sin autenticación**: los endpoints `/memory/{user_id}/...`, `/memory/{user_id}/items`, `/memory/{user_id}/memories/{id}/approve`, `/chat/history?user_id=` aceptan **cualquier `user_id` declarado por el cliente sin verificación**. Cualquiera puede leer los recuerdos privados de `ana` o aprobar/rechazar los compartidos. En uso local mono-usuario es aceptable, pero es una exposición si el puerto se abre en red. Recomendación: documentar como riesgo aceptado o añadir token local en M1.
- **Usuarios de test**: 18 perfiles no-`default` (`audit72*`, `regress20`, `fresh1/2`, `memtest`, `intruso`, `test_*`…) con mensajes y recuerdos en la BD de producción. No es una fuga (están aislados), es **contaminación de datos** que infla FTS y complica métricas. `context_filter.py` solo excluye IDs concretos del usuario `default`.
- **Contaminación cruzada detectada**: id 9 (`ana`, informe de tarea del agente) se guardó vía `POST /agent/tasks/{id}/save_memory` — el endpoint no verifica que el `user_id` del path coincida con el del task (menor, pero anotado).

## 5. Protección

- **Backup creado y verificado**: `data/backups/jarvis_e6_integrity_20261108_150108.db` (426 KB) vía `sqlite3.backup()` — conteos idénticos a producción: messages **450**, memories **17**, commitments **0**, kv_store **1**, agent_tasks **70**, profiles **19**. (messages creció de 444→450 durante la auditoría: sistema en vivo, esperado.)
- **No se modificó nada**: solo lecturas y el backup. Ningún registro corregido/borrado.

## 6. Riesgos encontrados

1. **API sin auth** (lectura/escritura de memoria por `user_id` arbitrario) — riesgo si se expone en red.
2. **Sin sistema de migraciones** — M3 (columnas nuevas) requiere `ALTER TABLE` aditivo manual; el SCHEMA idempotente no versiona.
3. **Extracción actual produce basura aprobada** (ids 2, 8-10, 12-17) que se inyecta al prompt — JARVIS «recuerda» peticiones como si fueran metas del usuario.
4. **WAL de 4.2 MB** sin checkpoint reciente — normal en SQLite, vigilar crecimiento.
5. **`context_filter` por IDs hardcodeados** no escala; los mensajes de test de otros usuarios no están excluidos de sus propios contextos (irrelevante si son usuarios desechables).

## 7. Recomendaciones para M1 (pendientes de autorización)

- Migración aditiva: nuevas columnas `kind`, `importance`, `epistemic`, `valid_from`, `last_confirmed` en `memories` (con backup previo, ya disponible).
- Extracción: descartar preguntas (`?`/`¿`), instrucciones imperativas al asistente, y valores de 1 carácter o stopwords; dedup por mensaje (un mensaje → máx. N candidatos priorizados).
- Aprobación por voz: máquina de estados en el turno (pending proposal → «¿desea que lo recuerde?» → confirmación explícita «sí, recuérdalo» / «no»), sin tocar pipeline de voz.
- Compromisos: ampliar patrones a lenguaje coloquial real (no anclados a `^`), mantener conservadurismo.
- Limpieza de datos de test: **propuesta, no ejecutar** — archivar usuarios `audit*`/`test_*`/`fresh*`/`regress*`/`memtest`/`intruso`/`otro_usuario` fuera de la BD activa o marcarlos `is_test`.
- Revisar manualmente los 17 recuerdos existentes antes de cualquier promoción de estados.

## 8. Pruebas ejecutadas (resultados reales)

- Inventario de ficheros `.db` en todo el proyecto → 1 BD de producción + 2 backups + 1 caché WebView.
- Resolución de `data_dir` por env/config → `data/jarvis.db` confirmado.
- Dump completo de `memories` (17 filas) con mensajes fuente → tabla §2.
- `extract_commitments` sobre 124 mensajes reales de `default` → **0 candidatos** (reproduce el 0 de la tabla).
- `extract_candidates` sobre los mismos → 6 mensajes con candidato.
- Revisión manual de todas las queries de memoria → filtros `user_id`/`owner_id`/`scope` presentes; excepción: API REST sin autenticación.
- Backup consistente + verificación de conteos → OK.

**DETENIDO. M1 no iniciada. Esperando autorización explícita.**
