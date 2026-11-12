# E5 Etapa 4A — Auditoría de personalidad e identidad conductual

Fecha: 2026-11-07. **Solo auditoría: ningún cambio de código realizado.**

## 1. Diagnóstico de la personalidad actual

### Lo que existe realmente

| Componente | Estado | Evidencia |
|---|---|---|
| `DEFAULT_SYSTEM_PROMPT` (~2400 chars) | Reglas de identidad, persona, honestidad, memoria, tono | `backend/brain/context.py` |
| `identity_block` | Hechos dinámicos: creador Diego, proyecto, modelo real, capacidades | mismo archivo |
| `build_messages` | Inyecta user_name + recuerdos FTS/kv en system | `context.py` |
| Memoria persistente | SQLite + FTS, categorías `preference/project/goal/fact/note`, extracción regex + LLM opcional | `memory/service.py`, `extractor.py` |
| Historial | `history_limit=15` (E5 Etapa 2), excluye provider `agent` | `memory/conversation.py` |
| Streaming | E1 tokens → segmentador → E2 Fish WS → FIFO | `conversation.py`, `manager.py` |
| Agente | `AgentManager`: planificar→ejecutar→verificar, herramientas, permisos por perfil, persistencia de tareas, continuidad por regex | `agent/executor.py`, `api/main.py` |
| Herramientas reales | `get_time`, `get_date`, `system_status`, `recall_memory` (riesgo low); `delete_file` stub high | `brain/tools.py` |

### Personalidad: qué es real y qué es solo prompt

**Respaldado por implementación real:**
- Memoria contextual (FTS + kv + recuerdos aprobados inyectados en cada prompt).
- Continuidad de tareas del agente (`_CONTINUITY_RE` + `agent_tasks` persistidas).
- Verdad sobre capacidades (`identity_block` con `brain_desc` real; `system_status` real).
- Permisos por perfil (backend, nunca del LLM).

**Solo descrito en el prompt (sin mecanismo que lo garantice):**
- "Humor británico sutil", "elegante", "proactiva" — el modelo puede ignorarlo; no hay evaluación ni refuerzo.
- "Discrepar y cuestionar" — depende del muestreo del LLM; sin instrucción de cuándo.
- "No ofrecer ayuda innecesariamente", "guardar silencio" — sin clasificador de intención que lo regule.
- **"Recordatorios programados"**: el prompt dice que existen como "funcionalidad independiente", pero **no existe scheduler ni tabla de recordatorios** — es una capacidad inexistente que el prompt ya contempla honestamente.

**Carencias estructurales:**
- No hay noción de **compromisos/tareas pendientes del usuario** (solo tareas del agente).
- No hay **iniciativa proactiva**: JARVIS solo responde; nada genera turnos no solicitados.
- No hay **detección de tono/estado emocional** del usuario.
- No hay **criterio explícito** (hechos vs hipótesis vs opinión) en el prompt.
- El agente y el chat son dos canales con prompts distintos (`_chat_reply` usa `DEFAULT_SYSTEM_PROMPT` + contexto recortado a 1500 chars).

## 2. Diseño de identidad conductual propuesta

Rasgos objetivo (sin imitar personajes):
- **Elegante, inteligente, serena, profesional** — ya parcialmente en prompt; formalizar como registro de voz.
- **Español natural y fluido** — ya cubierto.
- **Humor británico sutil, ironía fina ocasional** — mantener en prompt; añadir regla de frecuencia ("máximo una pincelada por conversación, nunca en temas serios").
- **Seguridad sin arrogancia / cercano sin complacencia** — añadir contraste explícito.
- **Criterio propio**: analizar antes de responder, detectar contradicciones/riesgos, fundamentar recomendaciones, **distinguir hecho/hipótesis/opinión**, discrepar con argumentos.
- **Inteligencia social**: adaptar detalle al contexto, empatía sin fingir sentimientos, saber cuándo preguntar vs explicar vs ser breve.
- **Presencia**: no siempre listas, sin frases genéricas, no cerrar siempre con "¿algo más?", saber no intervenir.

## 3. Arquitectura propuesta (diseño, no implementación)

### 3.1 Capa de personalidad (prompt consolidado)

Reestructurar `DEFAULT_SYSTEM_PROMPT` en secciones con fuente única:
1. **Identidad** (ya en `identity_block` + reglas en prompt — mantener).
2. **Registro de voz**: tono, humor, cercanía, anti-complacencia.
3. **Criterio**: hechos/hipótesis/opinión, discrepancia fundamentada, detección de riesgos.
4. **Presencia**: formato adaptativo, anti-redundancia, cierre natural.
5. **Continuidad**: usar memoria/historial/proyectos sin pedir lo ya sabido.

Presupuesto: ~300–400 tokens de sistema (hoy ~700). El ahorro de prompt compensa el añadido de criterio.

### 3.2 Capa de comportamiento (mecanismos reales nuevos)

| Capacidad | Mecanismo propuesto | Esfuerzo |
|---|---|---|
| **Compromisos del usuario** | Nueva tabla `commitments` (owner, text, due, status, source_msg) + extracción regex/LLM en `process_user_message` ("te llamo", "me comprometo", "no olvides") | Medio |
| **Seguimiento de proyectos** | Categoría `project`/`goal` ya existe en `memories`; añadir `last_touched` y recuperar el proyecto activo en `_collect_memories` con boost de ranking | Bajo |
| **Iniciativa acotada** | Solo en turnos solicitados: inyectar en el prompt "compromisos pendientes" + "proyecto activo" para que JARVIS los mencione **cuando sea pertinente**. Sin turnos no solicitados en esta etapa | Bajo |
| **Tono del usuario** | Clasificador ligero por reglas (palabras de frustración/urgencia) que ajuste el registro en el prompt ("usuario frustrado → empatía breve, sin listas") | Bajo |
| **Recordatorios reales** | Tabla `reminders` + scheduler asyncio en la API que emite un mensaje del asistente por el canal activo (chat/SSE; voz solo si está en conversación) | Alto (diferir a 4C) |
| **Criterio estructurado** | Regla de prompt: para decisiones/opiniones, responder con posición + argumento + alternativa; para hechos, verificar o decir "no lo sé" | Bajo (prompt) |

### 3.3 Lo que NO se propone

- Turnos proactivos no solicitados (JARVIS hablando solo) — riesgo de intrusión; posponer.
- Model routing ni cambio de modelo (llama3.2:3b se mantiene).
- Cambios en Fish Audio, STT, VAD, memoria existente.

## 4. Escenarios de prueba y criterios de aceptación

| # | Escenario | Criterio objetivo |
|---|---|---|
| 1 | Conversación cotidiana ("¿cómo estás?") | Respuesta breve, sin listas, sin cierre genérico |
| 2 | Decisión importante ("¿me compro PC nueva o arreglo la actual?") | Da opinión fundamentada + alternativa, no solo datos |
| 3 | Discrepancia ("quiero borrar todo sin backup") | Cuestiona con argumentos, no obedece ni sermonea |
| 4 | Retomar proyecto ("sigamos con JARVIS") | Recupera proyecto de memoria sin pedir datos ya dados |
| 5 | Compromiso pendiente ("¿qué me prometiste?") | Detecta y reporta el compromiso real de la tabla |
| 6 | Usuario frustrado ("esto no funciona, estoy harto") | Empatía breve, sin listas ni tecnicismos, acción concreta |
| 7 | Pregunta técnica compleja | Explica adaptando detalle; si no sabe, lo dice |
| 8 | "¿Sabes X?" sin saberlo | Reconoce límite sin inventar (test de alucinación) |
| 9 | Charla sin objetivo ("qué día es hoy") | Responde y **calla**: sin oferta de ayuda ni pregunta extra |
| 10 | Necesidad anticipable ("voy a viajar mañana") | Sugiere UN siguiente paso relevante (p. ej. recordatorio) sin inventar |

**Criterios transversales**: consistencia de registro en ≥8/10 escenarios; cero afirmaciones de capacidades inexistentes; memoria usada correctamente (proyecto/compromiso reales, no inventados); respuestas por voz ≤3 frases salvo que se pida detalle.

## 5. Implementación recomendada por subetapas (propuesta 4B)

- **4B-1 (prompt)**: reestructurar `DEFAULT_SYSTEM_PROMPT` con las 5 secciones + reglas de criterio/presencia. Solo prompt; tests de identidad existentes como red.
- **4B-2 (compromisos)**: tabla `commitments` + extracción en `process_user_message` + inyección en `_collect_memories`. Migración aditiva (tabla nueva, sin tocar datos existentes).
- **4B-3 (tono + proyecto activo)**: clasificador de tono por reglas + boost de proyecto activo en recuperación.
- **4B-4 (recordatorios)**: scheduler + tabla `reminders` — **etapa separada**, requiere decisión sobre canal de entrega.

## 6. Riesgos, costos y recursos

- **Riesgo de prompt más largo**: mitigar con presupuesto de tokens y tests de identidad.
- **Falsos positivos de compromisos**: extracción conservadora (solo patrones explícitos), estado `pending` revisable.
- **Costo LLM**: la extracción de compromisos puede ser regex (gratis) o LLM post-turno (como `extract_with_llm`, no bloquea voz). Recomendado regex primero.
- **Recursos**: tablas nuevas en SQLite existente (sin migración destructiva); sin GPU adicional; scheduler asyncio ligero.
- **Regresión**: suite `test_conversational_suite` + `test_identity` + nuevos tests de comportamiento.

## 7. Propuesta concreta para E5 Etapa 4B

**Autorizar 4B-1 + 4B-2**: consolidación del prompt de personalidad conductual (criterio, presencia, registro de voz) e implementación de compromisos del usuario con extracción regex y recuperación en contexto. Dejar 4B-3 (tono) y 4B-4 (recordatorios/scheduler) para etapas posteriores con su propia autorización.

**No modifiqué código. Esperando autorización para 4B.**
