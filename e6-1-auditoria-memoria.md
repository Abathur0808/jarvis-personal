# E6-1 — Auditoría integral de la arquitectura de memoria

**Fecha:** 8 de noviembre de 2026 · **Tipo:** auditoría/diagnóstico/propuesta · **Sin implementación**

---

## 1. Inventario de la arquitectura actual

### Componentes (`backend/memory/`)

| Módulo | Rol |
|---|---|
| `database.py` | SQLite + WAL. Tablas: `messages` (+FTS5), `kv_store`, `profiles`, `memories` (+FTS5), `agent_tasks`, `commitments` |
| `repository.py` | Mensajes (historial, FTS, kv por namespace `user:<id>`/`shared:home`) |
| `extractor.py` | Regex ES: vía explícita ("recuerda que…") e inferida (~15 patrones: nombre, ciudad, trabajo, cumpleaños, proyecto, meta, gustos, mascota, posesiones). Filtro de sensibles por regex |
| `service.py` | Orquesta extracción→almacenamiento con estados `pending/approved/rejected/conflict/superseded`, scopes private/shared, recuperación FTS, CRUD, extracción LLM opcional (`JARVIS_LLM_MEMORY`, **deshabilitada**) |
| `commitments.py` | Compromisos explícitos 1ª persona con `due` parseado, dedup por Jaccard, cierre por similitud, bloque estructurado para system prompt |
| `conversation.py` | `ConversationManager.chat/chat_stream`: persiste mensaje → extrae → historial(20) + recuerdos → system prompt → Brain → persiste respuesta |
| `fts.py` | Sanitiza queries FTS5 (tokens Unicode, une con OR) |
| `context_filter.py` | IDs de mensajes de prueba excluidos del contexto (solo `default`) |

### Flujo de un turno (voz)
`VAD → STT → chat_stream → add_message(user) → process_user_message (regex + commitments) → get_history(20) + _collect_memories → build_messages → LLM stream → add_message(assistant)`

### Estado real de la BD (`data/jarvis.db`)

- `messages`: **444** (default: 234; ~15 usuarios de test/auditoría)
- `memories`: **17** → **13 pending, 4 approved** (ninguna rejected/conflict/superseded)
- `commitments`: **0**
- `kv_store`: **1** entrada · `agent_tasks`: **70** · `profiles`: **19**

---

## 2. Fortalezas (conservar)

- **Persistencia real y multiusuario**: SQLite con aislamiento private/shared, menores restringidos, perfiles.
- **Estados de aprobación**: pending→approved/rejected/conflict/superseded con supersede al aprobar conflictos.
- **Compromisos**: diseño conservador correcto (no inventa fechas, dedup, cierre por similitud, bloque honesto "no hay registros").
- **Filtro de sensibles** y exclusión de contexto sin borrar datos.
- **FTS5** en messages y memories; sanitización de queries.
- **Extracción LLM opcional** ya implementada (apagada por env).
- **Historial con exclusiones** (informes técnicos, vacíos, provider=agent).

---

## 3. Brechas frente a la visión (diagnóstico)

### 3.1 La memoria "crece" pero no "madura"
- **13/17 recuerdos están `pending` y nunca se aprueban** → la vía inferida es letra muerta: `retrieve_for_context` solo lee `approved`. El usuario no tiene flujo de aprobación proactivo (la UI/API existe pero nadie la usa por voz).
- **Sin consolidación**: pending se acumula indefinidamente; no hay job de revisión, decaimiento ni fusión de duplicados.

### 3.2 Extracción frágil (evidencia real en BD)
Falsos positivos ya persistidos:
- `name: "y"` (usuario `ana`) — el patrón `me llamo X` capturó una palabra vacía.
- `job: "varios pasos y no modifiques archivos"` — texto de una tarea del agente filtrado como "trabajo".
- `goal: "que recuerdes cosas todo el tiempo porfavor…"` — una **petición** guardada como meta (y una `approved`).
- `likes: "más la voz de FISH y quiero que esa voz…"` — una petición de mejora clasificada como preferencia.
- `note: resultado_tarea_54e6b2c3faba` — informe técnico del agente guardado como recuerdo manual.

Causas: patrones anclados a frases completas pero sin validación semántica; no se distingue **petición del usuario** de **dato del usuario**; no hay longitud mínima de valor ni stopwords; el extractor corre sobre mensajes que en realidad son instrucciones al asistente.

### 3.3 Recuperación sin ranking real
- `retrieve_for_context` y `search_messages` hacen `MATCH` FTS5 pero ordenan por `confidence`/`timestamp`, **no por `bm25()`** → no hay relevancia real; con OR de todos los tokens (`sanitize_fts_query`) el ruido es alto.
- `_collect_memories` mezcla 4 fuentes sin dedup ni prioridad: FTS de mensajes (devuelve texto crudo de user **y assistant**), kv completo (primeros 10, **sin filtrar por query**), preferences dict, memories FTS. Puede inyectar el mismo hecho 3 veces o datos irrelevantes.
- Sin presupuesto de tokens ni límite de caracteres del bloque de recuerdos.

### 3.4 Sin modelo de conocimiento
- Solo 5 categorías planas (`preference/project/goal/fact/note`). **No hay distinción hecho/opinión/hipótesis/no confirmado** (el prompt lo pide, la BD no lo soporta).
- `project:<slug>` es una clave plana: no hay entidad Proyecto con estado, decisiones, hitos o relaciones.
- **Sin relaciones entre recuerdos** (ninguna tabla de aristas, tags ni grafo).
- Sin vigencia temporal: `updated_at` existe pero no hay decaimiento, "último valor conocido" ni supersede automático al cambiar un dato (solo `conflict` manual).

### 3.5 Memoria episódica débil
- Historial plano de 20 mensajes (`history_limit=20`), sin `thread_id` en voz → una sola conversación infinita por usuario.
- FTS de mensajes existe pero solo se usa para inyectar 3 textos crudos; **no hay resúmenes de sesiones pasadas**, ni recuperación por tema/fecha ("¿qué hablamos del proyecto X la semana pasada?").
- `timestamp_ns` se guarda pero **nunca se usa en retrieval** → sin razonamiento temporal.

### 3.6 Compromisos: implementados pero inertes
- **0 filas** tras meses de uso → los patrones `_OPEN_PATTERNS` exigen inicio de frase exacto (`^tengo que…`) y la voz real produce frases más largas/coloquiales. Además `commitments_block` solo inyecta con `commitment_intent` o solapamiento ≥0.2 — doble filtro que casi nunca se cumple.

### 3.7 Sin detección de repetición ni "ya te lo dije"
- Nada evita que JARVIS repita una explicación o un dato ya dado; no hay tracking de qué recuerdos se inyectaron ni de qué dijo en turnos recientes (más allá del historial de 20).

### 3.8 Higiene de datos
- ~15 usuarios de test/auditoría (`audit72*`, `regress20`, `fresh1`…) con mensajes y memories en la misma BD de producción; `context_filter` solo cubre IDs concretos de `default`.
- `agent_tasks` (70) vive aparte; `recall_memory` del agente solo busca por clave exacta en kv/memories — no usa FTS ni el servicio de recuerdos.
- Sin métricas de memoria (hits, precisión, cuántos recuerdos se inyectan por turno).

### 3.9 Lo que la visión pide y hoy NO existe
| Capacidad | Estado |
|---|---|
| Historial de conversaciones | ✅ messages + FTS (parcial: sin resúmenes) |
| Extracción automática | ⚠️ regex frágil, vía LLM apagada |
| Clasificar por importancia/naturaleza | ⚠️ 5 categorías, sin importancia ni tipo epistémico |
| Relacionar recuerdos | ❌ |
| Detectar repetidos | ⚠️ solo misma clave exacta |
| Actualizar al cambiar | ⚠️ conflict manual, sin supersede temporal |
| Hechos/opiniones/hipótesis | ❌ |
| Compromisos y decisiones | ⚠️ tabla existe, 0 filas, extracción inerte |
| Detalles pequeños de charlas pasadas | ⚠️ FTS crudo, sin ranking |
| Referencias indirectas ("lo que te conté…") | ❌ sin resolución de entidades/coreferencia |
| Evitar repetir lo ya explicado | ❌ |
| Reconocer "no tengo información" | ⚠️ parcial (commitments_block honesto; recuerdos no) |
| Continuidad entre sesiones/proyectos | ⚠️ BD persiste; retrieval plano por usuario |

---

## 4. Propuesta arquitectónica (por fases, sin implementar aún)

### Fase M1 — Calidad de extracción (rápida, alto impacto)
- Endurecer `extractor.py`: longitud mínima de valor, stopwords de pedidos ("que", "por favor", "quiero que"), no extraer de mensajes que son **instrucciones** (imperativo dirigido al asistente), no extraer de respuestas del agente ni de resultados de tareas.
- **Aprobación por voz**: cuando `process_user_message` genera `pending`, JARVIS puede preguntar "¿Quieres que recuerde que…?" y confirmar en el siguiente turno (máquina de estados mínima en el turno, no en memoria).
- Revisar los 13 pending actuales: aprobar/rechazar manualmente los válidos.
- Ampliar `_OPEN_PATTERNS` de commitments a frases coloquiales reales (no ancladas a `^`).

### Fase M2 — Recuperación relevante
- Usar `bm25()` de FTS5 para ranking real en `retrieve_for_context` y `search_messages`.
- Dedup por clave normalizada entre las 4 fuentes; presupuesto de tokens (p.ej. ≤600 chars) y prioridad: commitments > memories approved > episodic FTS > kv.
- `search_messages`: solo rol `user` para recuerdos episódicos (las palabras de JARVIS no son datos del usuario).
- Fallback: si FTS no devuelve nada y la consulta parece referirse a memoria ("¿te acuerdas…?"), responder honestamente "no tengo registro" en vez de inventar.

### Fase M3 — Modelo de conocimiento
- Añadir columnas (aditivas, migración SQLite): `kind` (`fact|preference|goal|commitment|decision|episode`), `epistemic` (`confirmed|inferred|hypothesis|opinion`), `valid_from/valid_to`, `supersedes_id`, `tags`.
- Entidad **Proyecto**: tabla `entities` (proyecto/persona/lugar/cosa) + `memory_links` (memory↔entity, relación). Permite "todo lo del proyecto JARVIS".
- Decay: `confidence` decrece con `updated_at` viejo salvo refuerzo; `superseded` automático cuando una nueva memoria con misma clave y `valid_from` posterior se aprueba.
- Extracción LLM (ya existe) promovida a pipeline principal con esquema JSON enriquecido (kind/epistemic/entities), manteniendo regex como fallback offline.

### Fase M4 — Memoria episódica
- Resúmenes por sesión: al cerrar un `thread_id`/inactividad, LLM resume la sesión en `episodes` (tabla nueva: user_id, rango de mensajes, resumen, temas, ts).
- Retrieval temporal: "¿qué hablamos ayer/de la semana pasada?" → episodes por fecha + messages por rango.
- Coreferencia ligera: resolver "eso", "lo de antes", "mi proyecto" contra entidades recientes del historial.

### Fase M5 — Consolidación y proactividad
- Job nocturno/arranque: fusionar duplicados, promover `pending` antiguos a `rejected` si nunca se aprueban, detectar memorias que se contradicen (`conflict` automático por similitud semántica).
- "Ya te lo dije": registrar qué bloques de memoria se inyectaron por turno; si el LLM va a repetir un dato ya dicho en los últimos N turnos, el system prompt lo desaconseja.
- Métricas: `memory_hits`, `memories_injected`, `pending_count`, precisión estimada.
- Limpieza: archivar usuarios/mensajes de test fuera de la BD de producción (o flag `is_test`).

### Decisiones abiertas para el usuario
1. ¿Aprobación de recuerdos por voz (M1) o solo manual en UI?
2. ¿Extracción LLM siempre activa (coste/latencia por turno) o solo regex + botón "recordar"?
3. ¿Embeddings semánticos (requiere modelo local o API) o quedarse con FTS5+bm25?
4. ¿Memoria compartida del hogar sigue siendo necesaria o el uso real es mono-usuario?

---

## 5. Riesgos y consideraciones

- **Coste LLM**: extracción y resúmenes por sesión añaden llamadas; con Ollama local es viable, con API externa hay que presupuestar.
- **Privacidad**: más extracción = más datos sensibles; el filtro actual es regex (endeble) — antes de M3 conviene un clasificador dedicado.
- **Complejidad**: M3/M4 son un salto de esquema; conviene migraciones aditivas y feature flags como en etapas anteriores.
- **No romper lo que funciona**: voz, turnos, Fish, commitments_block y el prompt de personalidad quedan intactos en todas las fases.

**Detenido aquí. Esperando autorización y decisiones abiertas antes de implementar.**
