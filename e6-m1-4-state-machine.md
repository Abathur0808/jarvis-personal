# E6-M1.4 — Máquina de estados de escucha

**Fecha:** 9 de noviembre de 2026 · **Base:** `e6-m1-consolidacion-voz.md` · **Estado:** implementado y probado (validación física pendiente)

---

## 1. Arquitectura anterior y nueva

### Anterior
`_idle_state()` devolvía **LISTENING permanente** cuando `conversation_mode=true` (STANDBY solo si `wake_mode=whisper` Y `conversation_mode=false`). Consecuencias:
- `WhisperWakeDetector.check()` nunca se ejecutaba (rama STANDBY inalcanzable).
- Push-to-Talk redundante (ya se escuchaba).
- Ciclos espontáneos por audio ambiental.

### Nueva
Dos estados idle distintos:

| Función | Devuelve | Uso |
|---|---|---|
| `_idle_state()` | STANDBY si `wake_mode=whisper`, si no LISTENING | idle-espera (listen_timeout, errores) |
| `_conversation_idle_state()` | LISTENING si `conversation_mode`, si no `_idle_state()` | fin de turno y rechazos en conversación |

## 2. Máquina de estados implementada

```
                    ┌─────────────────────────────────────┐
                    │           STANDBY (whisper)          │
                    │  WhisperWakeDetector.check() activo  │
                    └──────┬──────────────┬───────────────┘
              «JARVIS»+consulta   «JARVIS» solo    Play (push_to_talk)
                           │              │               │
                           ▼              ▼               ▼
                    ┌─────────────────────────────────────┐
                    │            LISTENING                 │
                    │  VAD segmenta · _ptt_armed si Play  │
                    └──────┬──────────────┬───────────────┘
              consulta válida    rechazo (interjección/   │
              (no wake-word-     alucinación/inválida/    │
               only)              wake-word-only)          │
                           │              │               │
                           ▼              ▼               │
                    ┌────────────┐  ┌─────────────────┐   │
                    │ PROCESSING │  │ LISTENING (conv)│◄──┘
                    │   → THINKING → SPEAKING (TTS)       │
                    └────────────┘  └────────┬──────────┘
                                   turn_ended │ listen_timeout
                                              ▼
                                    LISTENING (conv) → STANDBY (whisper)
```

### Transiciones implementadas

| Evento | Estado siguiente | Código |
|---|---|---|
| Inicio `wake_mode=whisper` | STANDBY | `start()` (ya existía) |
| Detección «JARVIS» en STANDBY | LISTENING (+ack si no hay consulta) | `_handle_segment` rama STANDBY (ya existía, ahora alcanzable) |
| Play (`push_to_talk`) | LISTENING + `_ptt_armed` | `push_to_talk()` (E6-M1.2) |
| Consulta válida | PROCESSING → THINKING → SPEAKING | `_run_query`/`_run_query_stream` |
| Fin TTS + `conversation_mode=true` | LISTENING (ventana follow-ups) | `_resume_after_speech` → `_conversation_idle_state()` |
| Fin TTS + `conversation_mode=false` | STANDBY (whisper) / LISTENING (manual) | `_resume_after_speech` → `_conversation_idle_state()` |
| `listen_timeout` en whisper | STANDBY | `_worker_loop` → `_idle_state()` |
| Rechazo en LISTENING (interjección/alucinación/inválida/wake-word-only) | LISTENING si `conversation_mode` (no expulsa de la conversación) | `_conversation_idle_state()` |
| Error de micrófono | ERROR → `_idle_state()` | paths de error (sin cambios) |

## 3. Archivos modificados

| Archivo | Cambio |
|---|---|
| `backend/voice/manager.py` | `_idle_state()` (STANDBY en whisper); nuevo `_conversation_idle_state()`; `turn_ended` y 5 rechazos/finales usan `_conversation_idle_state()` |
| `tests/test_e6_m1_4_state_machine.py` | **Nuevo** — 17 pruebas |

**No se tocó**: `WhisperWakeDetector` (ya correcto), `push_to_talk()` gating, frontend, Fish, memoria, filtros E6-M1.1/1.2/1.3.

## 4. Evidencia de ejecución de `WhisperWakeDetector.check()`

- `test_standby_executes_wake_detector`: STANDBY + transcript «JARVIS, ¿qué hora es?» → `wake_detections >= 1` + `chat_started` ✓
- `test_wake_word_variants_detected`: «YARVIS, hola», «LLARVIS, hola», «JAVIER, hola» → `wake_detections >= 1` cada una ✓
- `test_no_wake_word_no_activation`: «hola qué tal» en STANDBY → `wake_detections == 0`, sigue STANDBY, sin `chat_started` ✓
- `test_wake_word_alone_no_llm`: «JARVIS.» en STANDBY → sin `chat_started`, LISTENING o ack reproducido ✓
- `test_wake_word_after_timeout_reactivates`: STANDBY → wake → LISTENING; nuevo STANDBY → wake → `wake_detections >= 2` ✓

## 5. Evidencia de funcionamiento del botón Play

- `test_ptt_from_standby_activates_listening`: STANDBY → `push_to_talk()` → LISTENING + `_ptt_armed=True` + evento `push_to_talk` ✓
- `test_ptt_during_listening_rearms_no_duplicates`: 2 pulsaciones → 2 eventos, 0 ciclos duplicados ✓
- `test_ptt_next_segment_processed`: Play → `_handle_segment` → `chat_started` ✓
- Cadena frontend verificada previamente: `btn-ptt` → `POST /voice/push-to-talk` → `push_to_talk()`.

## 6. Resultados de pruebas

**Nueva suite `tests/test_e6_m1_4_state_machine.py`: 17 passed**
- Wake word: idle STANDBY/LISTENING, detector ejecutado, variantes, sin activación por ruido, palabra sola sin LLM, manual sin detector Whisper, reactivación tras timeout.
- PTT: desde STANDBY, durante LISTENING, siguiente segmento procesado.
- Continuidad: turn_ended → LISTENING (conv) / STANDBY (whisper sin conv), listen_timeout → STANDBY, interjección → LISTENING, manual+conv sin cambios.

**Regresión dirigida (voz + memoria + conversación + Fish + streaming): 323 passed, 0 failed**

**Suite completa: 572 passed, 2 failed**
- `test_api.py::test_voice_config` — **preexistente** (wake_word "yarvis" del usuario).
- `test_conversational_suite.py::test_context_name` — **flaky Ollama** (pasó al reintentar; depende del LLM real).

## 7. Regresiones

Ninguna detectada. Fish (drain 12 + recovery 13 + progress 14), memoria, interjecciones, wake-word-only, alucinaciones STT, `echo_tail_ms=2000`, aislamiento de memoria — todos intactos.

## 8. Protocolo de pruebas físicas (PENDIENTE — no ejecutadas)

**Requisito previo**: para la Prueba A, configurar `wake_mode=whisper` (vía UI o `POST /voice/config {"wake_mode":"whisper"}`). La config persistida actual es `manual`.

**Prueba A — Wake Word**:
1. Reiniciar backend, activar voz, confirmar STANDBY (sin pulsar botones).
2. Decir «JARVIS» → debe sonar ack y abrir LISTENING.
3. Formular consulta → transcripción → respuesta audible de Fish.
4. Repetir 3 veces.

**Prueba B — Push-to-Talk**:
1. Dejar en STANDBY (whisper) o LISTENING (manual).
2. Pulsar Play → confirmar LISTENING visual.
3. Hablar → detectar → transcribir → respuesta audible.
4. Repetir 3 veces.

**Prueba C — Robustez**:
1. Conversación con varias preguntas (follow-ups sin wake word).
2. Dejar de hablar → esperar `listen_timeout` (15 s) → confirmar STANDBY.
3. Decir «JARVIS» → nueva activación.
4. Verificar ausencia de ciclos espontáneos por ruido/interjecciones.

## 9. Riesgos pendientes

- **`wake_mode=whisper` + STANDBY transcribe cada segmento con Whisper** (diseño existente): costo STT por segmento ambiental. Mitigación futura: wake word dedicado (openWakeWord/Porcupine) si el costo es problema.
- **`test_context_name`**: flaky Ollama.
- **`test_api.py::test_voice_config`**: preexistente.
- **Recall FTS español/inglés**: limitación preexistente.

## 10. Estado de criterios de cierre E6-M1

| Criterio | Estado |
|---|---|
| Filtro de interjecciones preservado y validado | ✅ |
| Wake Word funcional (código + tests) | ✅ implementado; **validación física pendiente** |
| Push-to-Talk funcional (código + tests) | ✅ implementado; **validación física pendiente** |
| Continuidad conversacional correcta | ✅ (turn_ended → LISTENING, timeout → STANDBY) |
| Regreso a STANDBY | ✅ (`listen_timeout` → `_idle_state()` = STANDBY en whisper) |
| Ausencia de ciclos espontáneos | ✅ (filtros + STANDBY sin LLM por ruido) |
| Regresiones críticas | ✅ ninguna (572 passed, 2 fallos preexistentes/flaky) |
| Validación física satisfactoria | ❌ **PENDIENTE** (requiere micrófono/voz del usuario) |

**E6-M1: PARCIALMENTE IMPLEMENTADO — validación física pendiente. No terminado.**

---

**Detenido. Informe entregado para revisión. No se inició E6-M2.**
