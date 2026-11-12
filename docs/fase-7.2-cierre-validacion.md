# Fase 7.2 — Cierre funcional y validación integral

**Fecha:** 2026-11-06
**Alcance:** auditoría, validación, corrección de defectos demostrados y documentación.
**No se avanzó a MARK 6 ni a Fase 8.**

---

## 1. Estado inicial comprobado

- Backup `data/jarvis.db.bak-20261106` **conservado** (verificado).
- Correcciones del informe conversacional (identidad, historial, echo,
  respuestas vacías, refresh de CHAT) **presentes** en el código.
- Backend real en `http://127.0.0.1:47821` con Ollama `llama3.2:latest`.

## 2. Arquitectura realmente encontrada

| Componente | Módulo | Estado |
|---|---|---|
| Memoria | `backend/memory/` (SQLite+FTS5, kv, MemoryService) | Funcional |
| Conversación | `backend/memory/conversation.py` + `brain/context.py` | Funcional (corregido) |
| Identidad | `identity_block()` + `BrainManager.describe()` | Funcional |
| Perfiles/permisos | `backend/users/profiles.py` + `_agent_permission` | Funcional |
| Planner | `backend/agent/planner.py` (LLM + reglas, validación) | Funcional (corregido) |
| Executor | `backend/agent/executor.py` (Task/Step, auth, cancel, persist) | Funcional (corregido) |
| Persistencia tareas | `store_fn`/`load_fn` + `restore()` | Funcional |
| Autorizaciones | `_request_auth`/`_wait_auth`/approve/reject | Funcional |
| Voz | `backend/voice/` (AudioManager, VAD, Whisper, Piper/Edge) | Implementado; físico pendiente |
| SSE | `/voice/stream`, `/agent/stream` | Funcional |
| Selector | `_TASK_RE` + `_CONTINUITY_RE` en `/chat` | Funcional |

## 3. Pruebas ejecutadas y resultados

### B1 — Memoria persistente (backend real)
- Guardar/recuperar recuerdo kv: **PASS**
- Aislamiento entre usuarios: **PASS**
- Chat recupera recuerdo (usuario nuevo): **PASS** («Recuerdo que la clave clave_fresh_1 tiene un valor fresco de prueba»)
- Nota: con un usuario de prueba con historial contaminado por sus propios turnos fallidos, el modelo imita sus respuestas anteriores («no recuerdo»). No es defecto de código; es contaminación de historial de prueba.

### B2 — Autorizaciones HIGH (backend real, usuario admin)
- `delete_file` (risk=high) → `authorization_requested` con descripción real: **PASS**
- Rechazo → paso BLOCKED, tarea FAILED: **PASS**
- Reutilización del auth → 404 (un solo uso): **PASS**
- Caducidad: `auth_timeout_s=120` implementado y testeado en suite: **PASS**
- CRITICAL: `delete_file` es la única high; no hay herramienta critical implementada (bloqueo por diseño en executor). **LIMITACIÓN**: no existe herramienta HIGH real implementada; el flujo se validó con `delete_file` (handler devuelve error honesto, sin destructividad).

### B3 — Deduplicación
- Misma solicitud concurrente → misma tarea (`a2ee6e5e18da`): **PASS**
- Nueva solicitud tras terminar → no bloqueada: **PASS**

### B4 — Continuidad
- «¿Qué quedó pendiente?» → respuesta honesta (sin tarea previa en usuario nuevo): **PASS**
- `_resolve_continuity` anexa última tarea al objetivo: implementado.
- **Defecto corregido**: tarea con pasos BLOCKED se reportaba COMPLETED → ahora FAILED (ver §6).

### B5 — Selector CHAT/AGENT/AUTO
- CHAT «Hola, ¿cómo estás?» → conversacional, sin tarea: **PASS**
- CHAT «¿Por qué el cielo es azul?» → respuesta general: **PASS**
- AGENT «revisa el estado del sistema» → tarea con `system_status`: **PASS**
- AUTO «borra el archivo…» → planificado como tarea (delete_file bloqueado por permisos): **PASS**

### B6 — SSE e interfaz
- Eventos `task_created/plan_generated/step_*/task_finished` emitidos y persistidos: **PASS** (suite `test_agent_notifications.py`)
- Cancelación real: tarea → `cancelled`, no `completed`: **PASS** (validado en vivo)
- Resultados finales persistidos en `messages` con provider="agent": implementado.

### B7 — Reinicio y persistencia
- `restore()` marca tareas interrumpidas como FAILED (no completadas): **PASS** (suite)
- Autorizaciones pendientes NO se restauran (en memoria, expiran): **LIMITACIÓN DOCUMENTADA** — tras reinicio, una tarea BLOCKED por autorización queda FAILED; no se re-pide autorización. Aceptable para 7.2.

### Etapa C — Cerebro conversacional (Ollama real)
| Pregunta | Resultado |
|---|---|
| Hola, ¿cómo estás? | Natural, breve |
| ¿Quién te creó? | «Me creó Diego en este proyecto.» |
| ¿Cómo me llamo? | «Te llamas Diego.» |
| ¿Qué modelo utilizas? | «Ollama (llama3.2:latest)» — preciso |
| ¿Qué puedes hacer por mí? | Capacidades reales, sin inventar |
| ¿Por qué el cielo es azul? | Explicación correcta |
| ¿Qué recuerdas de mí? | Honesto («no tengo mucha información») |
| ¿Conversar vs ejecutar tarea? | Distinción correcta |
| Dime la hora | «No tengo acceso a la hora actual» — honesto (en modo CHAT; en AGENT usa `get_time`) |

Suite: **216/216 tests** + suite conversacional semántica (7 casos Ollama real).

## 4. Etapa D — Voz

### D1 Auditoría técnica
Pipeline verificado en código: mic → AudioManager → VAD energía → Whisper
(faster-whisper small, CPU int8) → `_handle_segment` → `_run_query` →
ConversationManager → TTS (Piper/Edge) → AudioManager.play con remuestreo.
Instrumentación `cycle_log` con latencias por etapa presente.

### D2 Pruebas automatizadas (archivo WAV real, sin micrófono)
- Whisper load: 4,6–6,0 s (una vez)
- Piper synth: 53–296 ms
- **Whisper transcribió correctamente** audio sintetizado por Piper:
  - «Hola, ¿cómo estás?» → oyó «¡Hola! ¿Cómo estás?» → respuesta natural
  - «¿Quién te creó?» → oyó exacto → «Me creó Diego.»
- Latencias medidas: STT ~3,1–3,2 s | chat ~0,9–1,3 s | TTS 53–296 ms

### D3 Prueba física guiada — **PENDIENTE DE DIEGO**
Protocolo (ejecutar con `desktop.app` abierto):
1. Verificar en CONFIGURACIÓN → AUDIO: micrófono y parlantes correctos.
2. Pulsar «Probar micrófono» y hablar; verificar barra de nivel.
3. Pulsar «Probar altavoz»; verificar frase audible.
4. Activar escucha (wake word «Jarvis» o push-to-talk).
5. Decir: «Hola, ¿cómo estás?» → comprobar en CHAT la transcripción y la respuesta.
6. Decir: «¿Quién te creó?» → comprobar que responde sobre Diego, no saludo genérico.
7. Repetir 3 conversaciones consecutivas; verificar que CHAT se actualiza tras cada respuesta hablada.
8. Revisar `GET /voice/status` → `cycle_log` para latencias reales por etapa.

**Estado de voz: VALIDACIÓN PARCIAL** (pipeline completo probado con audio
sintetizado; micrófono físico y voz real de Diego pendientes).

## 5. Etapa E — Latencias (línea base reproducible)

| Etapa | Medición |
|---|---|
| Whisper load (una vez) | 4,6–6,0 s |
| Piper synth | 53–296 ms |
| Edge TTS synth | 1,8–4,2 s (medido antes) |
| STT transcribe (frase corta) | ~3,1–3,2 s |
| Chat/Ollama | ~0,9–1,5 s |
| Playback | = duración del audio |

Cuello de botella: STT (~3 s) y Edge TTS (~2–4 s). Piper es ~10× más rápido
que Edge. Streaming TTS por oraciones = mejora futura (MARK 6), no implementada.

## 6. Defectos encontrados y corregidos

| # | Defecto | Causa raíz | Corrección | Archivo |
|---|---|---|---|---|
| 1 | Tarea con pasos BLOCKED se reportaba COMPLETED | `_execute` solo contaba FAILED | BLOCKED también ⇒ FAILED con error descriptivo | `backend/agent/executor.py` |
| 2 | `recall_memory` espurio del LLM tumbaba tareas («revisa el estado del sistema» → failed) | Planificador aceptaba recall_memory sin clave o sin intención de memoria | Filtrar recall_memory salvo que el objetivo pida memoria y tenga clave; descartar pasos inválidos | `backend/agent/planner.py` |
| 3 | Pasos duplicados del LLM (5× system_status) | Sin deduplicación de plan | Dedup por (tool, params) | `backend/agent/planner.py` |

Regresión: suite completa **216/216** tras las correcciones.

## 7. Limitaciones conocidas

- No hay herramienta HIGH real implementada (solo `delete_file` stub);
  el flujo de autorización se validó sin destructividad.
- Autorizaciones pendientes no sobreviven al reinicio (documentado).
- Planner LLM puede generar planes ruidosos (mitigado, no eliminado).
- «Dime la hora» en modo CHAT no tiene herramienta (honesto); en AGENT sí.
- Voz física sin validar (ver §4 D3).

## 8. Tabla final de criterios

| Área | Estado | Evidencia | Pendiente |
|---|---|---|---|
| Memoria | VALIDADO | B1 en vivo + suite | — |
| Permisos | VALIDADO | deny por perfil (standard vs admin) | — |
| Autorizaciones | VALIDADO CON LIMITACIONES | flujo completo con delete_file stub; sin herramienta HIGH real | implementar herramienta HIGH real |
| Deduplicación | VALIDADO | B3 en vivo | — |
| Continuidad | VALIDADO CON LIMITACIONES | `_resolve_continuity` + respuesta honesta | probar con tarea real previa |
| CHAT/AGENT/AUTO | VALIDADO | B5 en vivo | — |
| Persistencia | VALIDADO | restore() + suite | — |
| Cancelación | VALIDADO | cancel real en vivo | — |
| SSE/UI | VALIDADO CON LIMITACIONES | eventos + suite; validación visual de Diego pendiente | comprobar en desktop.app |
| Cerebro | VALIDADO | Etapa C, 9/9 preguntas | — |
| Whisper físico | PENDIENTE DE VALIDACIÓN FÍSICA | pipeline probado con WAV | micrófono real de Diego |
| CHAT por voz | PENDIENTE DE VALIDACIÓN FÍSICA | — | prueba D3 |
| TTS físico | VALIDADO CON LIMITACIONES | Piper audible en pruebas previas; Edge pendiente de confirmación | confirmar altavoz en D3 |

## 9. Recomendación del siguiente paso

1. **Diego ejecuta el protocolo D3** (voz física) y reporta resultados.
2. Con voz validada, cerrar formalmente Fase 7.2.
3. Después, MARK 6 según `docs/mark6-investigacion.md` (prioridad:
   TTS streaming estilo backtalk + cierre de deuda del planner).

**Fase 7.2 NO se declara cerrada** hasta la validación física de voz.
