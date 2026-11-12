# Auditoría read-only — E6-M1.4: bucle de escucha y respuesta repetitiva

**Fecha:** 9 de noviembre de 2026 · **Modalidad:** solo lectura · **Sin modificaciones**

---

## 1. Configuración efectiva observada

`state=disabled` (al momento de la auditoría), `wake_mode=whisper`, `conversation_mode=true`, `wake_word=yarvis`, `echo_tail_ms=2000`, `listen_timeout_s=15`.

## 2. Secuencia cronológica (cycle_log, ring buffer de 50 eventos)

```
1794184940.52  cvc1 voice_cycle_completed (total 60.9 s)   ← fin de un turno anterior
1794184940.52  cvc1 echo_window_open  ms=2000
1794184942.52  cvc1 turn_ended
1794184944.16  cvc1 echo_segment_discarded listening       ← eco descartado (guarda anti-eco OK)
1794184944.36  cvc1 speech_detected listening
1794184951.04  cvc1 speech_ended listening (segmento 6.7 s)
1794184951.04  cvc2 cycle_started → stt_started
1794184951.59  cvc2 stt_completed  text="El asistente se llama JARVIS."
1794184951.59  cvc2 transcript_received → chat_started → tts_started
              ... LLM (ollama) + Fish ...
1794184961.37  cvc2 voice_cycle_completed (total 10.3 s)
1794184961.37  cvc2 echo_window_open  ms=2000
1794184963.37  cvc2 turn_ended
1794184963.37  cvc2 listen_timeout   listening  dt=0.1     ← ⚠️ TIMEOUT INMEDIATO
1794184963.37  cvc2 echo_segment_discarded standby
1794184965.36  cvc2 speech_detected  standby    dt=1993.7  ← habla en STANDBY
1794184966.40  cvc2 speech_ended     standby
1794184966.91  cvc2 chat_started     thinking   dt=507.8   ← ⚠️ SIN stt_completed ni wake_detections
              ... LLM + Fish ...
1794184979.14  cvc2 voice_cycle_completed (total 28.1 s)
1794184979.14  cvc2 echo_window_open  ms=2000
1794184981.14  cvc2 turn_ended                                        (fin del buffer)
```

## 3. Transcripciones exactas

- **cvc2 (LISTENING)**: «El asistente se llama JARVIS.» — transcripción real del usuario (DB msg 889, 21:42:09).
- **Segmento en STANDBY (1794184965-966)**: **NO REGISTRADO**. La rama STANDBY de `_handle_segment` llama a `_transcribe()` y `wake.check()` pero **no emite eventos `stt_completed` ni `wake_detections` al cycle_log**. El transcript de ese segmento no existe en ningún registro accesible (`stt_log` vacío en `/voice/status`).

## 4. Origen de la frase «Ya lo había recordado...»

**LLM (Ollama), no TTS repetido.** Evidencia:
- DB: mensajes 868, 870, 876, 880, 882, 884, 888 — todos `provider=ollama`, todos variantes de «Ya lo había recordado...» / «Sí, ya lo había recordado...».
- cycle_log: cada ciclo tiene `response_done provider=ollama` con `total_ms` distinto (10.3 s, 28.1 s) → llamadas LLM nuevas cada vez, no replay de audio.
- El LLM genera respuestas similares porque el historial está saturado de ese patrón (msgs 880/882/884) y los inputs STT son ambiguos/similares.

## 5. Causa raíz demostrada

### Causa A — `listen_timeout` inmediato tras `turn_ended` (bug de estado)

`_listening_since` no se reinicia al entrar en LISTENING desde `turn_ended`:

1. El worker está **bloqueado** dentro de `_handle_segment → _run_query_stream` durante todo el ciclo (STT + LLM + TTS). El chequeo de `listen_timeout` (`manager.py:730-740`) solo corre **entre segmentos**, no durante el ciclo.
2. `_listening_since` se estableció cuando el estado era LISTENING **antes** del ciclo (p. ej. 1794184942, fin de cvc1).
3. Durante PROCESSING/THINKING/SPEAKING el worker no ejecuta el `else: _listening_since = None` (está ocupado en `_run_query_stream`).
4. Tras `turn_ended` → `_conversation_idle_state()` = LISTENING, el worker retoma el chequeo: `now - _listening_since` = 21 s > 15 s → **`listen_timeout` inmediato (dt=0.1)** → STANDBY.

**Resultado: la ventana de conversación (follow-ups) es CERO.** Cada turno termina → LISTENING → timeout instantáneo → STANDBY. El usuario nunca tiene ventana para repreguntar sin wake word.

### Causa B — STANDBY transcribe y evalúa wake word en CADA segmento de voz

Con `wake_mode=whisper`, la rama STANDBY (`manager.py:765-783`) transcribe **todo** segmento VAD y ejecuta `WhisperWakeDetector.check()`. Si el transcript contiene una variante («jarvis», «yarvis», «javier»...) y el resto no está vacío → `_run_query` directo.

El segmento de 1794184965 pasó `wake.check()` y tenía resto no vacío (llegó a `chat_started`). **No se puede determinar si fue voz del usuario o eco de Fish** porque el transcript no se registra (ver §3).

### Causa C — Eco de Fish más allá de la ventana anti-eco

La guarda anti-eco (`echo_tail_ms=2000`) solo cubre 2 s post-TTS. En STANDBY, si el altavoz reverbera o el usuario está lejos del mic, el audio de Fish puede:
- Re-entrar al VAD tras los 2 s → `speech_detected standby`.
- Ser transcrito por Whisper → si contiene «JARVIS»/«yarvis» (p. ej. el ack de wake word o respuestas que mencionan el nombre) → `wake.check()` pasa → resto enviado al LLM → nueva respuesta → nuevo TTS → **bucle**.

El `echo_segment_discarded standby` de 1794184963 muestra que la guarda anti-eco SÍ descarta algunos segmentos en STANDBY, pero no todos (el de 1794184965 pasó).

### Causa D — LLM confabulación por historial saturado

El historial (msgs 868-889) está lleno de «Ya lo había recordado...» y «El asistente se llama JARVIS». Ante inputs ambiguos, el LLM repite el patrón. No es un bug del LLM; es consecuencia de A+B+C.

## 6. Estado del micrófono en cada transición

- **STANDBY**: micrófono CAPTURANDO (VAD activo, segmentos a `_segment_queue`). Confirmado por `speech_detected standby`.
- **LISTENING**: capturando.
- **PROCESSING/THINKING/SPEAKING**: capturando (VAD sigue activo; los segmentos se encolan y la guarda anti-eco los filtra).
- **No hay pausa de captura en ningún estado** — el micrófono nunca se cierra.

## 7. Evento que reinicia el ciclo

`speech_ended` en STANDBY → `_handle_segment` → STANDBY branch → `_transcribe` → `wake.check()` pasa → resto no vacío → `_run_query` → `chat_started`. **No hay evento `wake_detections` ni `stt_completed` en el cycle_log para este segmento** (la rama STANDBY no los emite).

## 8. Hipótesis pendientes (evidencia faltante)

| Hipótesis | Estado | Dato faltante |
|---|---|---|
| Eco de Fish re-activa wake word en STANDBY | **Sospechosa fuerte** | Transcript del segmento STANDBY (no registrado) |
| Usuario dice «JARVIS» repetidamente sin consulta clara | Posible | Transcript del segmento STANDBY |
| Whisper transcribe ruido como «yarvis/jarvis» | Posible | Transcript del segmento STANDBY |
| `listen_timeout` inmediato es bug | **Demostrado** | `_listening_since` no se resetea (código + dt=0.1) |

**Dato crítico faltante**: el transcript de los segmentos procesados en la rama STANDBY. Sin él no se puede distinguir eco de Fish vs voz del usuario vs alucinación STT.

## 9. Archivos y funciones involucrados

| Archivo | Función | Rol |
|---|---|---|
| `backend/voice/manager.py` | `_worker_loop` (l.724-742) | `listen_timeout` con `_listening_since` stale |
| `backend/voice/manager.py` | `_handle_segment` rama STANDBY (l.765-783) | transcribe + wake.check sin logging |
| `backend/voice/manager.py` | `_resume_after_speech` (l.966-982) | `turn_ended` → `_conversation_idle_state()` |
| `backend/voice/manager.py` | `_conversation_idle_state` (l.929-936) | LISTENING si conversation_mode |
| `backend/voice/wake/detector.py` | `WhisperWakeDetector.check/strip_wake_word` | detección de wake word |
| `backend/voice/manager.py` | `_on_audio_block` (l.648-718) | VAD + guarda anti-eco |

## 10. Corrección mínima recomendada (NO implementada)

1. **Reset de `_listening_since` al entrar en LISTENING desde `turn_ended`**: en `_resume_after_speech`, antes de `state.set(_conversation_idle_state())`, poner `self._listening_since = None`. Así la ventana de conversación dura `listen_timeout_s` reales.
2. **Logging en rama STANDBY**: emitir `stt_completed` y `wake_check` (con transcript y resultado) en `_handle_segment` rama STANDBY, igual que en LISTENING. Sin esto, el bucle es indiagnosticable.
3. **Guarda anti-eco extendida a STANDBY**: si `speech_start` ocurre dentro de `echo_tail_ms` post-TTS, descartar también en STANDBY (ya existe `_echo_until`; verificar que aplica en STANDBY — el `echo_segment_discarded standby` sugiere que sí, pero el segmento de 1794184965 pasó, posiblemente porque su `speech_start` fue >2 s post-TTS o el eco fue tardío).
4. **Considerar**: en STANDBY, exigir que el transcript tras `strip_wake_word` tenga longitud mínima (≥2 palabras o signo de pregunta) antes de `_run_query`, para evitar que «JARVIS.» + ruido dispare consultas.

## 11. Pruebas necesarias para validar la reparación

- `listen_timeout` NO dispara inmediatamente tras `turn_ended` (ventana de conversación real de 15 s).
- Segmento en STANDBY con transcript «JARVIS.» solo → ack + LISTENING, sin LLM.
- Segmento en STANDBY con transcript «JARVIS, ¿qué hora es?» → LISTENING + consulta.
- Segmento en STANDBY con transcript sin wake word → descartado, sin LLM.
- Eco de Fish en STANDBY (simulado) → descartado por guarda anti-eco.
- Transcript de STANDBY visible en cycle_log.

---

**DETENIDO. Auditoría completada. Sin modificaciones. Esperando autorización.**
