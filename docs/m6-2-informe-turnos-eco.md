# Informe — M6-2: Gestión de turnos y prevención de eco

**Estado**: implementado y probado. Sin dependencias nuevas, sin tocar M6-1, sin avanzar a M6-3. Piper y Edge TTS intactos como alternativas; Fish Audio sigue siendo el proveedor principal con fallback.

## 1. Archivos modificados / creados

| Archivo | Cambio |
|---|---|
| `backend/voice/manager.py` | Turnos explícitos (`_turn_seq`/`_turn_id`, eventos `cycle_started` con `turn=`, `turn_ended`), ventana de eco configurable (`echo_tail_ms`, `_echo_until`), guardia anti-eco por `speech_start`, barge-in con confirmación de habla sostenida (`barge_in_min_ms`), timeout de escucha por turno (`listen_timeout_s`), nuevos campos en `VoiceConfig` y `_PERSIST_KEYS`. |
| `backend/api/main.py` | `VoiceConfigRequest` y `GET /voice/config` exponen `listen_timeout_s`, `echo_tail_ms`, `barge_in_min_ms`. |
| `tests/test_turn_management.py` | **Nuevo.** 10 tests: eco, barge-in (off/on/corto/sin-start), timeout (whisper/conversation), eventos de turno. |

**No se tocaron**: M6-1 (segmentación, streaming, cancelación), STT, cerebro, memoria, Piper, Edge, Fish, ni dependencias.

## 2. Diseño implementado

### Turnos
- Cada consulta genera `turnN` (vía `_cycle_begin`) y el ciclo emite `turn_ended` al reanudar la escucha.
- Timeout de captura: `LISTENING` > `listen_timeout_s` (15 s) sin voz → evento `listen_timeout` y retorno a `_idle_state()` (STANDBY en whisper; LISTENING en conversation_mode → **no cierra la conversación**, solo rearma el turno).

### Eco
- `_resume_after_speech` abre `_echo_until = ahora + echo_tail_ms` (400 ms por defecto) y duerme ese margen.
- En `_on_audio_block`, un `speech_end` cuyo `speech_start` cayó dentro de la ventana de eco se **descarta** con evento `echo_segment_discarded`.
- Los segmentos capturados durante `SPEAKING`/`THINKING`/`PROCESSING` se siguen descartando (semi-dúplex, como antes).

### Barge-in (opt-in, OFF por defecto)
- `allow_barge_in=False` (defecto y tu config persistida): hablar durante `SPEAKING` **no interrumpe** — JARVIS nunca se corta a sí mismo.
- Con `allow_barge_in=True`: `speech_start` durante `SPEAKING` marca candidato; solo si el `speech_end` posterior tiene duración ≥ `barge_in_min_ms` (300 ms) se cancela `_speak_cancel`, se detiene la reproducción y el segmento se encola como consulta. Habla corta (ruido/cola de eco) se ignora.

## 3. Configuración

Nuevos campos (persistidos en `data/voice_config.json`, ajustables por `POST /voice/config`):

| Campo | Defecto | Descripción |
|---|---|---|
| `listen_timeout_s` | 15.0 | Límite de captura por turno |
| `echo_tail_ms` | 400 | Ventana anti-eco post-TTS |
| `barge_in_min_ms` | 300 | Habla mínima para confirmar barge-in |
| `allow_barge_in` | false | Interruptor manual de barge-in (ya existía) |

## 4. Pruebas

- **Nuevas**: `tests/test_turn_management.py` — 10/10 ✅
- **Regresión voz/TTS**: `test_voice_cycle` + `test_tts_streaming` + `test_tts_fish` + `test_tts_segmenter` — 42/42 ✅
- **Suite completa**: **258 passed, 1 failed en 49.6 s** — el único fallo es `test_api.py::test_voice_config` (`wake_word` persistido = "yarvis", preferencia tuya; ambiental, preexistente, no relacionado con M6-2).

## 5. Limitaciones conocidas

- **Sin AEC**: el barge-in opt-in puede confundir la propia voz de JARVIS con habla del usuario si el altavoz se escucha fuerte en el mic. Mitigado: off por defecto + duración mínima. Si lo activas y falla, la alternativa es subir `barge_in_min_ms` o bajar `input_gain`.
- **Eco por hardware**: la ventana de 400 ms es heurística; en salas reverberantes puede requerir subir `echo_tail_ms`.
- **Validación física pendiente**: los tests usan VAD simulado; el comportamiento real con tu mic/altavoces (Fish Audio 44.1 kHz → altavoz → mic) debe validarse en conversación real.

## 6. Confirmaciones

- ✅ Piper y Edge TTS intactos como alternativas (cadena Fish → Edge → Piper sin cambios).
- ✅ Fish Audio compatible (sin cambios en `fish.py`; M6-2 es agnóstico al motor TTS).
- ✅ Cero dependencias nuevas.
- ✅ M6-1 intacto (23/23 tests de streaming/segmentador/ciclo siguen pasando).
- ✅ `allow_barge_in` OFF por defecto.
- ✅ Timeout 15 s como límite de captura, no cierre de conversación.
- ✅ No avancé a M6-3.

**Pendiente de tu validación física**: conversación real con Fish Audio para confirmar que no hay auto-escucha ni cortes. **Esperando tu autorización para M6-3.**
