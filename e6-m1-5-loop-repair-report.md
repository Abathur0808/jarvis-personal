# E6-M1.5 — Reparación del bucle de escucha, timeout y autoactivación

**Fecha:** 9 de noviembre de 2026 · **Base:** `e6-m1-4-loop-root-cause-audit.md` · **Estado:** implementado y probado (validación física pendiente)

---

## 1. Causa A corregida — timeout inmediato tras TTS

**Bug**: `_listening_since` conservaba una marca antigua (anterior al ciclo) porque el worker estaba bloqueado en `_run_query_stream` durante STT+LLM+TTS y nunca ejecutó el `else: _listening_since = None`. Al terminar TTS → LISTENING, el chequeo de `listen_timeout` encontraba `now - _listening_since > 15 s` → timeout instantáneo (dt=0.1) → STANDBY. **La ventana de conversación era cero.**

**Corrección** (`backend/voice/manager.py`):
- `_resume_after_speech()`: `self._listening_since = None` antes de `state.set(_conversation_idle_state())`.
- `push_to_talk()`: `self._listening_since = None` antes de `state.set(LISTENING)`.
- Cierre sin TTS (`_run_query`, rama `else`): `self._listening_since = None`.
- Rama STANDBY (wake word): `self._listening_since = None` en las 4 salidas que entran en LISTENING o `_conversation_idle_state()`.

**Evidencia**: `test_resume_after_speech_resets_listening_since` y `test_no_immediate_listen_timeout_after_turn` — `_listening_since` es `None` tras `turn_ended`; el worker lo inicializará a `now` en la siguiente iteración → ventana completa de `listen_timeout_s`.

## 2. Instrumentación añadida (rama STANDBY)

Cada segmento en STANDBY ahora emite eventos verificables en `cycle_log`:

| Evento | Cuándo |
|---|---|
| `standby_stt_completed` | Siempre, con el transcript exacto (truncado a 120 chars) |
| `wake_word_rejected` | Transcript vacío (`reason="transcripción vacía"`) o sin wake word (`reason="sin wake word"`) |
| `wake_word_detected` | `wake.check()` pasó, con el transcript |
| `wake_query_empty_rejected` | Wake word sola («JARVIS.») → ack + LISTENING, sin LLM |
| `wake_query_rejected` | Resto inválido/alucinación/interjección, con `reason` y texto |
| `wake_query_accepted` | Resto válido → `_run_query` |

**Evidencia**: `test_standby_logs_stt_completed`, `test_standby_wake_word_detected_event`, `test_standby_no_wake_word_rejected`, `test_standby_empty_transcript_rejected`.

## 3. Protección contra autoactivación y eco de Fish

**Hallazgo clave**: la rama STANDBY enviaba `remainder` (texto tras `strip_wake_word`) **directamente a `_run_query` sin ningún filtro**. «JARVIS, eh» o «JARVIS, [ruido]» → LLM. Esto explica parte del bucle.

**Corrección**: el resto tras la wake word ahora pasa por los **mismos filtros** que una consulta en LISTENING:
1. `_valid_transcript` (longitud mínima, no vacío).
2. `_is_stt_hallucination` (frases alucinadas conocidas).
3. `_is_interjection_only` (E6-M1.3: eh/ah/mmm/uy/aja/claro/vale como turno completo).

Si falla cualquiera → `wake_query_rejected` + `_conversation_idle_state()` (LISTENING si conversation_mode, si no STANDBY) → **sin LLM, sin TTS, sin propuestas de memoria**.

**Guarda anti-eco**: la existente (`_echo_until`, `echo_tail_ms=2000`) ya descarta segmentos con `speech_start` dentro de la ventana post-TTS en **todos** los estados (evidencia: `echo_segment_discarded standby` en el cycle_log del incidente). **Limitación documentada**: no hay cancelación acústica (AEC); reverberación tardía >2 s puede aún pasar. No se aumentó el temporizador para no ignorar al usuario. Si el bucle persiste físicamente, la siguiente iteración debería considerar AEC real o wake word dedicado.

## 4. Validación de la consulta después de Wake Word

| Entrada STT en STANDBY | Resultado |
|---|---|
| «JARVIS.» | `wake_query_empty_rejected` → ack + LISTENING, sin LLM |
| «JARVIS, ¿qué hora es?» | `wake_query_accepted` → `_run_query("¿qué hora es?")` |
| «JARVIS, eh» / «JARVIS, mmm» | `wake_query_rejected` (interjección) → sin LLM |
| «JARVIS, x» (resto inválido) | `wake_query_rejected` (transcripción inválida) → sin LLM |
| «JARVIS, [alucinación]» | `wake_query_rejected` (alucinación STT) → sin LLM |
| «hola qué tal» (sin wake word) | `wake_word_rejected` → STANDBY, sin LLM |
| «» (vacío) | `wake_word_rejected` → STANDBY, sin LLM |

**Evidencia**: 8 tests dedicados (`test_standby_wake_word_*`, `test_standby_wake_word_interjection_rejected` parametrizado, `test_standby_wake_word_invalid_remainder_rejected`, `test_no_llm_on_empty_or_invalid`).

## 5. Protección del LLM contra consultas fantasma

- `_run_query` / `_run_query_stream` solo se invocan desde: (a) rama LISTENING tras pasar `_valid_transcript` + `_is_stt_hallucination` + `_is_wake_word_only` + `_is_interjection_only`; (b) rama STANDBY tras `wake.check()` + `strip_wake_word` + los mismos filtros (nuevo en E6-M1.5).
- Ningún camino envía texto vacío, inválido, interjección o alucinación al LLM.
- La recuperación de historial (`ConversationManager.chat`) solo ocurre dentro de `_run_query`, es decir, solo con consulta válida.

## 6. Archivos modificados

| Archivo | Cambio |
|---|---|
| `backend/voice/manager.py` | `_listening_since = None` en `_resume_after_speech`, `push_to_talk`, cierre sin TTS, rama STANDBY; instrumentación STANDBY (6 eventos); validación del resto post-wake-word con filtros existentes |
| `tests/test_e6_m1_5_loop_repair.py` | **Nuevo** — 20 pruebas |

**No se tocó**: Fish Audio, WhisperWakeDetector, VAD, memoria, `_maybe_voice_proposal`, filtros E6-M1.1/1.2/1.3, máquina de estados E6-M1.4, configuración del usuario.

## 7. Pruebas ejecutadas y resultados

**Nueva suite `tests/test_e6_m1_5_loop_repair.py`: 20 passed**
- Timeout: reset de `_listening_since`, sin timeout inmediato, PTT reset, timeout real → STANDBY.
- Instrumentación: `standby_stt_completed`, `wake_word_detected`, `wake_word_rejected`, transcript vacío.
- Wake word: palabra sola sin LLM, consulta aceptada, interjecciones rechazadas (5 variantes), alucinación, resto inválido.
- LLM: ningún camino fantasma inicia ciclo; consulta válida funciona.
- Regresión E6-M1.4: `_idle_state`/`_conversation_idle_state`/`turn_ended` intactos.

**Regresión dirigida (voz + memoria + conversación + Fish + streaming): 343 passed, 0 failed**

**Suite completa: 593 passed, 1 failed**
- `tests/test_api.py::test_voice_config` — **preexistente** (wake_word "yarvis" del usuario; no relacionado con E6-M1.5).

## 8. Fallos preexistentes

- `test_api.py::test_voice_config` — preexistente, sin cambios.
- `test_conversational_suite.py::test_context_name` — flaky Ollama (pasó en esta ejecución completa).

## 9. Riesgos restantes

- **Eco tardío >2 s**: sin AEC, una reverberación muy tardía del altavoz podría aún activar wake word en STANDBY. Mitigado parcialmente por la validación del resto (debe ser consulta válida). Si persiste físicamente, evaluar AEC o wake word dedicado.
- **Whisper en STANDBY transcribe cada segmento**: costo STT por segmento ambiental (diseño existente).
- **LLM confabulación por historial saturado**: el historial contiene muchas respuestas «Ya lo había recordado...». Con las correcciones, el LLM solo se invoca con consultas válidas, pero si el usuario hace consultas ambiguas, el LLM puede seguir repitiendo patrones. No es un bug del sistema de voz.

## 10. Protocolo de validación física (PENDIENTE)

**Requisito**: `wake_mode=whisper` (ya configurado por el usuario).

- **A. STANDBY**: sin tocar Play, decir «JARVIS» + pregunta en la misma intervención → respuesta correcta.
- **B. Activación por nombre solamente**: decir «JARVIS» → esperar ack → formular pregunta → respuesta (no antes).
- **C. Continuidad**: 3 preguntas consecutivas → contexto mantenido, no vuelve a STANDBY inmediatamente.
- **D. Timeout**: dejar de hablar → esperar `listen_timeout_s` (15 s) → STANDBY.
- **E. Autoescucha**: dejar que Fish termine → silencio → no inicia respuestas espontáneas.
- **F. Nueva activación**: tras STANDBY, decir «JARVIS» → funciona automáticamente.
- **G. Push-to-Talk**: Play desde STANDBY → LISTENING → hablar → respuesta.

**No se declaran aprobadas pruebas físicas no ejecutadas.**

## 11. Estado de cierre E6-M1

| Criterio | Estado |
|---|---|
| No hay timeout inmediato después de TTS | ✅ (código + tests) |
| Ventana conversacional completa | ✅ (`_listening_since` reseteado) |
| Wake Word funciona sin Play | ✅ (código + tests; físico pendiente) |
| Audio de Fish no provoca ciclo nuevo | ⚠️ mitigado (guarda anti-eco + validación); AEC no implementado |
| No inventa preguntas desde historial | ✅ (LLM solo con consulta válida) |
| No repite respuestas sin intervención | ✅ (filtros + validación post-wake) |
| Push-to-Talk funciona | ✅ (código + tests; físico pendiente) |
| Validación física | ❌ **PENDIENTE** |

**E6-M1: PARCIALMENTE IMPLEMENTADO — validación física pendiente. No terminado.**

---

**Detenido. Informe entregado. No se inició E6-M2. Esperando revisión.**
