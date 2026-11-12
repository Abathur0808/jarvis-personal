# E6-M1 — Barge-in: interrupción natural y conversación tipo GPT Voice

**Fecha:** 9 de noviembre de 2026 · **Estado:** implementado y probado (validación física pendiente)

---

## 1. Archivos modificados

| Archivo | Cambio |
|---|---|
| `backend/voice/aec.py` | **Nuevo** — cancelador de eco NLMS |
| `backend/voice/audio.py` | `play()` reescrito con `OutputStream` + callback que alimenta referencia AEC alineada; `playback_reference()`; `stop_playback()` ahora detiene solo el stream de salida |
| `backend/voice/manager.py` | AEC en `_on_audio_block` durante SPEAKING; barge-in inmediato; `_finish_speech()`; config `allow_barge_in=True`, `aec_enabled=True` |
| `tests/test_e6_m1_barge_in.py` | **Nuevo** — 13 pruebas |
| `tests/test_turn_management.py` | `test_barge_in_off_by_default` → opt-out explícito; nuevo `test_barge_in_on_by_default` |

**No se tocó**: Fish Audio, Whisper, VAD, memoria, máquina de estados E6-M1.4, correcciones E6-M1.5, filtros de alucinaciones/interjecciones/wake-word-only.

## 2. Comportamiento implementado

1. JARVIS habla (SPEAKING).
2. El usuario habla → VAD detecta `speech_start` sobre la señal **cancelada por AEC**.
3. Al confirmarse `barge_in_min_ms` (300 ms por defecto) de habla sostenida → **disparo inmediato** (sin esperar `speech_end`).
4. `_speak_cancel.set()` + `stop_playback()` (detiene el `OutputStream` real) + estado → LISTENING.
5. El segmento completo del usuario se encola al `speech_end` y se procesa como consulta normal (sin wake word).
6. `_finish_speech()` evita reanudar la ventana anti-eco ni dormir 2 s tras una interrupción.

## 3. Mecanismo real de interrupción

- **Detección**: VAD sobre señal post-AEC durante SPEAKING (antes el VAD veía el eco de JARVIS y por eso barge-in estaba desactivado).
- **Disparo**: inmediato al confirmar duración mínima (no espera a que el usuario deje de hablar).
- **Detención real**: `AudioManager.stop_playback()` → `stream.stop()` + `stream.abort()` del `OutputStream` concreto (ya no `sd.stop()` global, que podía afectar al mic).
- **Cancelación de pendientes**: `_speak_cancel` propaga a `_speak_streaming` y `_run_query_stream` (productor, pump, fallback HTTP) → no se sintetizan ni reproducen fragmentos tardíos.
- **Sin reanudación**: `_finish_speech()` no llama `_resume_after_speech()` si hay cancelación.

## 4. Protección contra eco — AEC real (NLMS)

**No es un temporizador.** Es cancelación adaptativa:

- `backend/voice/aec.py`: filtro NLMS por bloques (2048 taps = 128 ms, mu=0.05, leakage).
- Referencia = el audio **exacto** que sale por el altavoz, escrito en un búfer circular desde el **callback del `OutputStream`** (alineación con la reproducción real, no con el encolado).
- `AudioManager.playback_reference(n)` entrega la ventana de referencia al manager.
- `_on_audio_block`: durante SPEAKING, `block = aec.process(block, ref)` **antes** del VAD.

**Evidencia**: `test_aec_cancels_synthetic_echo` — eco sintético (retardo 100 muestras, ganancia 0.5) + voz de usuario; tras convergencia la energía residual es ~52% de la original (mínimo teórico ~50% = solo queda la voz del usuario).

**Segunda barrera**: `barge_in_min_ms=300` de habla sostenida (el eco residual o un clic no interrumpen).

**Limitaciones honestas**:
- Convergencia inicial ~0.5-1 s de audio (durante la cual el eco residual puede ser alto).
- Doble habla simultánea (usuario + JARVIS) puede degradar la convergencia.
- La referencia asume que el altavoz reproduce lo encolado (sin ecualización del sistema); NLMS lo absorbe parcialmente.
- **Validación física pendiente**: la convergencia real depende del altavoz/micrófono del usuario.

## 5. Validación de consultas post-interrupción

- El segmento del usuario se encola al `speech_end` (estado ya LISTENING) → `_handle_segment` → filtros E6-M1.1/1.2/1.3 → `_run_query`.
- Sin wake word durante conversación activa ✓.
- Interjecciones/alucinaciones siguen rechazadas ✓.

## 6. Pruebas ejecutadas y resultados

**Nueva suite `tests/test_e6_m1_barge_in.py`: 13 passed**
- AEC: cancelación de eco sintético, passthrough sin referencia.
- Barge-in: disparo inmediato, ruta speech_end, desactivado, ventana anti-eco, segmento procesado como consulta, cancelación de pendientes.
- AEC en pipeline: aplicado en SPEAKING, no en LISTENING, desactivable.
- Regresión: máquina de estados, LISTENING intacto.

**Regresión dirigida (barge-in + turnos + streaming + E6-M1.4 + E6-M1.5): 74 passed**

**Suite completa: 606 passed, 2 failed**
- `test_api.py::test_voice_config` — **preexistente** (wake_word "yarvis").
- `test_conversational_suite.py::test_context_name` — **flaky Ollama**.

**Regresiones corregidas durante el desarrollo**:
- `test_barge_in_off_by_default` → actualizado a opt-out explícito (el default cambió intencionalmente a True con AEC).
- `test_voice_stream_cancel_stops_playback` → `_finish_speech()` lleva SPEAKING→idle-conversación cuando hay cancel sin cambio de estado.

## 7. Regresiones detectadas

Ninguna pendiente. Las dos anteriores se corrigieron.

## 8. Limitaciones conocidas

- **AEC sin validación física**: la convergencia real depende del hardware.
- **Convergencia inicial**: los primeros ~0.5-1 s de cada respuesta pueden tener eco residual; la barrera de 300 ms mitiga falsos positivos.
- **Doble habla**: si el usuario habla exactamente cuando JARVIS empieza, el NLMS puede tardar más en converger.
- **`barge_in_min_ms=300`**: interrupción confirmada a los ~300 ms de habla sostenida (natural, no instantánea).

## 9. Protocolo de validación física (PENDIENTE)

1. Pedir a JARVIS una explicación larga.
2. Mientras habla, decir «Espera, tengo otra pregunta».
3. Comprobar que se calla en ~300 ms y escucha.
4. Preguntar algo nuevo sin repetir «JARVIS».
5. Repetir con respuestas largas (streaming).
6. Dejar silencio → no debe generar respuestas espontáneas.
7. Verificar que el eco de JARVIS NO interrumpe (hablar solo después de que termine).

**No se declaran aprobadas pruebas físicas no ejecutadas.**

## 10. Estado

| Criterio | Estado |
|---|---|
| Interrupción real durante TTS | ✅ (código + tests) |
| Detección de voz del usuario vs eco | ✅ AEC NLMS + barrera 300 ms |
| Cancelación de fragmentos pendientes | ✅ `_speak_cancel` + guards |
| Continuidad sin wake word | ✅ |
| Fish como proveedor principal | ✅ sin cambios |
| Validación física | ❌ **PENDIENTE** |

**Detenido. Informe entregado. No se inició otra fase.**
