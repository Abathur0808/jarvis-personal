# E6-M1.2 — Play gating y aislamiento semántico de memoria

**Fecha:** 8 de noviembre de 2026 · **Base:** `e6-m1-1-play-memory-incident-audit.md` · **Estado:** implementado y probado

---

## 1. Archivos modificados

| Archivo | Cambio |
|---|---|
| `backend/voice/manager.py` | `push_to_talk()` con gating real (reset VAD + flush cola + `_ptt_armed`); `_on_audio_block()` acepta solo speech_start post-armado; `_is_wake_word_only()` + rechazo en `_handle_segment()` |
| `backend/memory/conversation.py` | `_is_degenerate_input()`; `_collect_memories()` con etiquetas `[PENDIENTE DE CONFIRMACIÓN]` y `[CONTEXTO DE CONVERSACIÓN ANTERIOR — NO VERIFICADO]`; pendientes vía FTS pertinente |
| `backend/memory/service.py` | Nuevo `retrieve_pending_for_context()` (FTS, status='pending') |
| `backend/brain/context.py` | System prompt: sección «AISLAMIENTO DE MEMORIA» (no inferir atributos, no intercambiar categorías, reconocer insuficiencia) |
| `tests/test_e6_m1_2_play_memory.py` | **Nuevo** — 20 pruebas |
| `tests/test_e5_stage1.py` | Umbral de tamaño del prompt 5000→5600 (crecimiento intencional documentado) |

**No se tocó**: Fish S2.1 Pro, WebSocket/MessagePack/`reference_id`, `fish_ws.py`, drenaje, progreso no bloqueante, `echo_tail_ms=2000`, filtro de alucinaciones STT, SQLite/datos, FCC.

## 2. Incidente A — Play gating

### Causa
`push_to_talk()` solo fijaba `state=LISTENING`; el micrófono ya capturaba en LISTENING (manual+conversation) y el VAD segmentaba audio ambiental. Un segmento no-voz fue transcrito como «JARVIS.» y procesado como consulta.

### Solución: nuevas transiciones de Play

```
IDLE (LISTENING, mic siempre capturando)
   │  push_to_talk()
   ▼
PTT_ARMED ── _vad.reset() ── flush _segment_queue ── _ptt_armed=True
   │  (solo se acepta speech_start POSTERIOR al clic)
   │  speech_start → _ptt_saw_start=True
   │  speech_end sin saw_start → ptt_segment_discarded (sigue armado)
   │  speech_end con saw_start → desarmar → speech_ended → cola → STT
   ▼
LISTENING normal (ciclo de voz)
```

- **Timestamp del clic**: registrado vía evento de ciclo `push_to_talk` (con `discarded_segments`).
- **Reset VAD**: `_vad.reset()` descarta estado de habla en curso.
- **Flush cola**: segmentos pre-clic eliminados (`get_nowait` loop).
- **Carreras**: `_ptt_lock` protege `_ptt_armed`/`_ptt_saw_start` entre callback de audio y worker; el armado se desarma atómicamente al aceptar el segmento.
- **Dos pulsaciones rápidas**: cada una re-arma y re-flush; sin duplicación.

### Evidencia de descarte
- `test_ptt_discards_pre_click_segment`: segmento encolado pre-clic → `discarded_segments=1`, cola vacía, `reset_calls=1`.
- `test_ptt_discards_speech_end_without_start`: `ptt_segment_discarded`, cola vacía, sigue armado.
- `test_ptt_two_quick_presses_no_duplicates`: 2 eventos `push_to_talk`, 0 `chat_started`.

## 3. Incidente B — Wake word sin consulta + aislamiento de memoria

### Wake word sin consulta (validación semántica separada)
- `_is_wake_word_only()`: normaliza (NFKD, sin acentos/puntuación) y compara contra `{jarvis, yarvis, config.wake_word}`.
- «JARVIS.» / «YARVIS.» → `wake_word_only_rejected`, sin ciclo. **No** es alucinación STT (evento distinto).
- «JARVIS, ¿qué puedes hacer?» / «Oye Jarvis, recuérdame algo» → consulta válida.

### Aislamiento de memoria (estructural, no solo prompt)
- **Entrada degenerada** (`_is_degenerate_input`): «JARVIS.» (solo wake word) → `memories=[]` → el LLM **no recibe recuerdos** para una entrada sin consulta.
- **Fragmentos históricos**: `search_messages` ahora se etiqueta `[CONTEXTO DE CONVERSACIÓN ANTERIOR — NO VERIFICADO]` (antes se inyectaban como «recuerdos» sin etiqueta).
- **Pendientes**: `retrieve_pending_for_context()` (FTS pertinente, status='pending') → etiquetados `[PENDIENTE DE CONFIRMACIÓN — NO ES UN HECHO ESTABLECIDO]`; nunca como hechos, y solo si son pertinentes a la consulta (antes se inyectaban TODOS los pendientes siempre).
- **Aprobados**: `retrieve_for_context()` sin cambios (status='approved').
- **System prompt**: sección «AISLAMIENTO DE MEMORIA» — no inferir atributos de fragmentos ambiguos, no intercambiar categorías (estación ≠ comida), reconocer insuficiencia.

### Contexto enviado al LLM — antes vs después

**Antes** (consulta «¿Cuál es mi plato favorito?» con favorito:comida pending + favorito:estacion approved):
```
Recuerdos relevantes del usuario (úsalos solo si aportan):
- <fragmento FTS crudo: "JARVIS, entonces puedes recordar cuál es mi plata favorito.">
- <fragmento FTS crudo: "quiero que recuerden mi estación favorita... el otoño">
- favorite:estacion: el otoño        (si FTS matchea)
- favorite:comida: la sopa de lasaña (TODOS los pendientes, sin etiqueta)
```
→ El LLM veía «plata favorito» + «otoño» + «sopa de lasaña» sin distinción → confabuló «tu plato favorito es el otoño».

**Después** (misma consulta):
```
Recuerdos relevantes del usuario (úsalos solo si aportan):
- [CONTEXTO DE CONVERSACIÓN ANTERIOR — NO VERIFICADO] <fragmento FTS>
- favorite:estacion: el otoño        (solo si FTS matchea la consulta)
- [PENDIENTE DE CONFIRMACIÓN — NO ES UN HECHO ESTABLECIDO] favorite:comida: la sopa de lasaña  (solo si pertinente)
```
→ El LLM distingue hechos aprobados de pendientes y de texto histórico no verificado; el system prompt le prohíbe intercambiar categorías e inferir atributos de fragmentos ambiguos.

**Entrada degenerada «JARVIS.»**: `memories=[]` → la sección «Recuerdos relevantes» **no se inyecta** → el LLM solo ve el historial y debe pedir aclaración.

## 4. Pruebas y resultados

**Nueva suite `tests/test_e6_m1_2_play_memory.py`: 20 passed**
- Play: pre-clic descartado, post-clic aceptado, speech_end sin start descartado, 2 pulsaciones sin duplicados, ruido ambiental sin consulta.
- Wake word: «JARVIS.»/«YARVIS.»/«jarvis»/«Jarvis!» rechazados; «JARVIS, ¿qué puedes hacer?», «Oye Jarvis, recuérdame algo», «JARVIS, ¿qué hora es?» aceptados; wake-word-only ≠ alucinación STT.
- Memoria: plato favorito (pendiente nunca como hecho), estación favorita (otoño disponible), «JARVIS.» sin recuperación, preferencias diferencian confirmado/pendiente, pendiente nunca sin etiqueta en la misma línea.
- Regresión: conversación continua (2 turnos), STT legítimo aceptado.

**Regresión dirigida (voz + memoria + conversación): 253 passed**
- Incluye `test_e6_m1_1_listening` (26), `test_e6_m1_1_voice_progress` (14), `test_fish_ws_drain` (12), `test_fish_ws_recovery` (13), `test_e5_stage5e/f`, `test_e6_m1`, `test_memory*`, `test_voice*`, `test_turn_management`, `test_conversational_suite`.

**Suite general: 531 passed, 2 failed**
- `test_api.py::test_voice_config` — **preexistente** (wake_word "yarvis" del usuario vs "jarvis" esperado).
- `test_conversational_suite.py::test_context_name` — **flaky Ollama** (pasó aislado; depende del LLM real).
- `test_e5_stage1.py::test_consolidated_prompt_smaller` — umbral actualizado 5000→5600 (crecimiento intencional del prompt por la sección de aislamiento).

**Fish y progreso intactos**: drain (12) + recovery (13) + progress (14) pasan.

## 5. Riesgos residuales

- **Recall FTS español/inglés**: las claves de memoria están en inglés («favorite:estacion») y las consultas en español pueden no matchear tokens → el recuerdo aprobado puede no recuperarse para algunas preguntas. Limitación preexistente de `retrieve_for_context`, no introducida por E6-M1.2. Mitigación futura: claves/valores en el idioma del usuario o stemming.
- **Pendientes pertinentes**: ahora se filtran por FTS; un pendiente relevante pero con tokens distintos no se inyectará (mejor que inyectar todos siempre).
- **PTT armado indefinido**: si el usuario pulsa Play y nunca habla, `_ptt_armed` queda True hasta el próximo speech_start+speech_end válido; un ruido posterior podría aceptarse. Comportamiento aceptable (es voz post-clic).
- **Wake-word-only con puntuación variada**: «JARVIS...» normaliza a «jarvis» → rechazado ✓; «JARVIS JARVIS» → no es wake-word-only (2 tokens) → pasaría como consulta degenerada pero `_is_degenerate_input` en conversation.py la filtraría de memorias.

## 6. Procedimiento de reinicio

1. Detener el backend (Ctrl+C).
2. Reiniciar: `python -m backend.main`.
3. No hay cambios de configuración persistida.

## 7. Validación física

1. **Play gating**: pulsar Play → NO debe transcribirse nada hasta hablar. Hablar una pregunta → debe procesarse. Verificar en `/voice/status` → `cycle_log` el evento `push_to_talk` con `discarded_segments`.
2. **Wake word sola**: decir solo «JARVIS.» → no debe iniciar respuesta; debe quedar en escucha.
3. **Memoria**: preguntar «¿Cuál es mi plato favorito?» → JARVIS debe decir que no tiene ese dato confirmado (la sopa de lasaña está pending) y **nunca** decir que es el otoño. Preguntar «¿Cuál es mi estación favorita?» → debe responder el otoño.
4. **Entrada degenerada**: provocar un «JARVIS.» por ruido → respuesta breve de aclaración, sin afirmar recuerdos.
5. **Regresión**: conversación continua 2-3 turnos, barge-in (si está activado), wake word manual.

**Detenido. No se inició E6-M2.**
