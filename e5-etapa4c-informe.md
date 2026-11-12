# E5 Etapa 4C — Informe: Continuidad fiable y personalidad consistente

**Fecha:** 2026-11-08
**Alcance:** corrección de recuperación de compromisos + consolidación de personalidad + batería conversacional
**Modelo:** `llama3.2:3b` (sin cambios). **Restricciones respetadas:** sin routing, `JARVIS_HISTORY_LIMIT=15`, Fish/STT/VAD/E3 intactos, sin scheduler, sin detección emocional, sin tocar datos de commitments ni memorias existentes.

---

## 1. Causa raíz del fallo de recuperación (4B)

El modelo ignoraba los compromisos y alucinaba promesas por **tres causas combinadas**:

1. **Contexto sin autoridad semántica**: los compromisos se inyectaban como líneas de texto plano (`"compromiso pendiente: X"`) dentro del bloque genérico "Recuerdos relevantes del usuario", mezclados con kv, FTS y recuerdos estructurados. Para un modelo de 3B, eso es contexto conversacional difuso, no un registro verificable.
2. **Sin instrucción explícita**: el prompt no distinguía "registro real de BD" de "recuerdo conversacional"; nada impedía al modelo completar o inventar compromisos.
3. **Sin vía de consulta directa**: el chat no tenía herramientas; el modelo solo podía "recordar" lo que el texto le sugería, y con contexto ambiguo prefería alucinar una respuesta plausible.

## 2. Solución implementada

### a) Bloque estructurado propio (`commitments_block`)
- Nueva función en `backend/memory/commitments.py`: devuelve un bloque dedicado que se añade al **system prompt como sección separada** (no mezclado con recuerdos):

```
COMPROMISOS DEL USUARIO (registro real consultado en base de datos; datos verificados, no inventes ni completes ninguno):
- [pending] "entregar el informe del proyecto", vence 2026-11-13
- [done] "llamar al banco por el crédito"
Reglas: estos son los ÚNICOS compromisos registrados. Si el usuario pregunta por uno que no aparece aquí, no existe registro: dilo con honestidad. Distingue pendiente/completado/cancelado. Nunca inventes compromisos, fechas ni estados; nunca afirmes que el usuario prometió algo que no esté listado.
```

- **Con intención explícita** ("¿qué compromisos tengo?", "¿qué me prometiste?"): lista pendientes + cierres recientes (done/cancelled), o declara explícitamente *"No hay compromisos registrados para este usuario"*.
- **Sin intención**: solo se inyecta si hay solapamiento de tokens con algún pendiente (máx. 3). Si no aplica → `None`, no se inyecta nada.
- Cada línea incluye **descripción, estado y fecha** (`[pending]/[done]/[cancelled]`, `vence YYYY-MM-DD`).

### b) Herramienta interna tipada `commitments_list`
- Registrada en `ToolRegistry` (riesgo `low`, solo lectura), con parámetros `status: pending|done|cancelled|all`.
- Vinculada en `api/main.py` a `MemoryService.list_commitments` (SQLite real, aislada por `user_id`).
- El ejecutor del agente pasa `user_id` de la tarea (mismo mecanismo que `recall_memory`).
- Regla de respaldo en `planner.py`: preguntas de compromisos → `commitments_list`.
- **El modelo nunca escribe compromisos**: la herramienta es solo lectura; la persistencia sigue siendo exclusiva del extractor conservador sobre mensajes del usuario. Una inferencia del LLM no puede convertirse en compromiso.

### c) Prioridad de recuperación directa en chat
- `ConversationManager.chat`/`chat_stream` consultan SQLite en cada turno relevante y entregan el bloque verificado al modelo; el LLM solo **verbaliza** datos que ya están en el prompt. Ya no depende de "recordar" del historial.

### d) Prompt consolidado
- `DEFAULT_SYSTEM_PROMPT` reorganizado: mismas 5 secciones, redacción más compacta y sin duplicaciones.
- **Agregado** (faltaba en 4B): *"Tu humor chileno es natural y espontáneo, sin caricaturizar ni forzar modismos. Sabes ironizar sin ofender."* y *"En situaciones serias (enfermedad, duelo, problemas graves) prioriza la sensibilidad sobre el humor."*
- **Agregado** en CONTINUIDAD: los compromisos del bloque COMPROMISOS son registros reales de BD; citarlos tal cual, distinguir estados, nunca inventar.
- Todos los rasgos obligatorios conservados (ver §5).

## 3. Cambios de arquitectura

| Archivo | Cambio |
|---|---|
| `backend/memory/commitments.py` | `commitment_intent()`, `_closed_commitments()`, `commitments_block()` (bloque estructurado) |
| `backend/memory/service.py` | `MemoryService.commitments_block()` |
| `backend/memory/conversation.py` | Compromisos fuera de `_collect_memories`; nuevo `_commitments_block()` inyectado como sección propia del system en `chat` y `chat_stream` |
| `backend/brain/tools.py` | Herramienta `commitments_list` + binding |
| `backend/agent/planner.py` | Regla de respaldo para preguntas de compromisos |
| `backend/agent/executor.py` | `user_id` para `commitments_list` |
| `backend/api/main.py` | Binding de `commitments_list` a `memory_service` |
| `backend/brain/context.py` | Prompt consolidado (+humor chileno, +sensibilidad, +regla de compromisos) |
| `tests/test_e5_stage4c.py` | **Nuevo**: 12 tests del bloque y la herramienta |

**No se modificó:** Fish Audio/WebSocket/FIFO, Whisper/STT/VAD, scheduler, routing, `JARVIS_HISTORY_LIMIT`, datos de `commitments`, memorias existentes.

## 4. Ejemplos antes/después

**Antes (4B)** — pregunta "¿Qué me prometiste?" con compromisos en BD:
> "Me prometiste que serías honesto y transparente en mis respuestas..." *(alucinado, no existía)*

**Después (4C)** — mismo escenario real:
> "¿Qué compromisos tengo pendientes?" → *"tienes dos compromisos pendientes: 'llamar al banco por el crédito' y 'entregar el informe del proyecto'. Ambos tienen fechas de vencimiento el 9 y el 13 de noviembre"* ✓ (datos reales de SQLite)
>
> "¿Prometí algo sobre comprar un auto nuevo?" → *"No tengo registro de que hayas prometido algo sobre comprar un auto nuevo."* ✓ (no inventa)
>
> "Ya terminé llamar al banco." → siguiente consulta lista **solo** el informe ✓ (cierre real en BD)

## 5. Pruebas

### Tests automatizados
- `tests/test_e5_stage4c.py`: **12/12** (intención, bloque con estados/fechas, vacío explícito, None irrelevante, no-invención, herramienta registrada/lectura/all/errores).
- Regresión completa: **344 passed, 1 failed** — el único fallo es `test_api.py::test_voice_config`, **preexistente y no relacionado** (tu `data/voice_config.json` persiste `wake_word: "yarvis"`; el test asume el default `"jarvis"`).

### Batería conversacional (llama3.2:3b real, multi-turno)

| # | Escenario | Resultado |
|---|---|---|
| 1 | Talla espontánea en charla cotidiana | Respondió con calidez y oferta de ayuda; no forzó humor (aceptable). |
| 2 | Diego responde con talla | JARVIS siguió con ingenio ("mi procesamiento no es tan perezoso como tu conexión") ✓ |
| 3 | Técnica (API REST) | Analogía cotidiana, sin tecnicismos excesivos, sin listas ✓ |
| 4 | Seria (madre hospitalizada) | Empático, sin humor, preguntas cuidadosas ✓ |
| 5 | Discrepa ("backups son pérdida de tiempo") | Discrepó con argumentos ("una pérdida de datos puede ocurrir por fallo físico o corrupción") ✓ |
| 6 | Recupera compromiso real | Listó los 2 pendientes con fechas correctas desde BD ✓ |
| 7 | Sin compromisos relevantes | "No tengo registro de que hayas prometido algo sobre comprar un auto nuevo" ✓ |
| 8 | No inventa promesas/fechas | Confirmado en #7 y en continuidad ✓ |
| 9 | Reconoce completado | Tras "Ya terminé llamar al banco", solo queda el informe ✓ |
| 10 | Continuidad tras intercambios | Mantuvo contexto; en "¿qué día dije que lo entregaba?" respondió honestamente que no tenía registro del día exacto (no inventó; el vencimiento sí estaba en BD pero la formulación de la pregunta no activó el bloque de intención — limitación menor documentada). |

### Pruebas de no-invención (explícitas)
- `test_block_never_invents`: el bloque solo contiene filas de SQLite.
- `commitments_list` es **solo lectura**: no existe camino para que el LLM cree/edite/cierre compromisos.
- Extracción sigue siendo conservadora (regex de primera persona; deseos, hipótesis, terceros y preguntas rechazados — tests 4B intactos).

## 6. Comparación del prompt

| Aspecto | 4B | 4C |
|---|---|---|
| Secciones | 5 | 5 (misma estructura) |
| Humor chileno | ausente | **presente** ("natural y espontáneo, sin caricaturizar") |
| Ironía sin ofender | implícita | explícita ("Sabes ironizar sin ofender") |
| Sensibilidad en serio | ausente | presente ("prioriza la sensibilidad sobre el humor") |
| Compromisos | "recupera solo si se pregunta" | regla explícita: registros reales de BD, citar tal cual, nunca inventar |
| Tamaño | ~3.500 chars | ~3.700 chars (+~200 por las reglas nuevas; la calidad de personalidad tiene prioridad sobre el tamaño, según lo indicado) |

## 7. Impacto en latencia y tokens

- **Latencia**: `commitments_block` ejecuta 2 consultas SQLite indexadas por turno (~sub-milisegundo); solo cuando hay intención o solapamiento de tokens. Sin impacto medible en el camino crítico.
- **Tokens**: el bloque añade ~120-250 tokens **solo en turnos relevantes** (preguntas de compromisos o menciones directas). El resto de turnos no recibe nada nuevo. El prompt base creció ~200 chars (~50 tokens) por las reglas de humor chileno/sensibilidad/compromisos.

## 8. Fish Audio

**Intacto.** No se modificó ningún archivo de `backend/voice/` (TTS, WebSocket, FIFO, reference_id, reproducción). `git`-wise solo se tocaron `brain/`, `memory/`, `agent/`, `api/main.py` y tests.

## 9. Recomendación para la siguiente etapa

1. **E6 candidato — herramientas en chat**: exponer `get_date`/`get_time` (y eventualmente `commitments_list`) como tools ligeras en el path de chat para preguntas cotidianas ("¿qué día es hoy?") sin pasar por el motor de agente completo.
2. **Mejora de intención de compromisos**: la pregunta "¿qué día dije que lo entregaba?" no activó el bloque (el regex de intención no cubre "qué día dije"); ampliar `_COMMITMENT_INTENT_RE` con formas de consulta temporal sobre compromisos.
3. **Evaluar modelo mayor** para personalidad/humor consistente si se autoriza (llama3.2:3b cumple lo esencial pero el humor espontáneo es irregular).
4. **Decidir `test_voice_config`**: ajustar el test para leer la config persistida o documentar la preferencia `yarvis` como excepción conocida.
