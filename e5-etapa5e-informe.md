# E5 Etapa 5E — Informe: Respuesta inmediata al nombre de activación

**Fecha:** 2026-11-08
**Alcance:** reconocimiento audible inmediato al decir «JARVIS»/«yarvis», sin LLM ni red en el momento de la activación.
**Restricciones respetadas:** Fish Audio intacto (proveedor, modelo, reference_id, config, WebSocket, FIFO, reproducción), sin cambios en STT/VAD/E3, sin scheduler, wake word persistida (`yarvis`) sin tocar.

---

## 1. Implementación

### Arquitectura
```
Wake word detectada (STT transcript en STANDBY)
  └─ remainder vacío (activación sola)
       └─ _play_wake_ack()  [hilo worker, ~0 ms]
            ├─ round-robin de 10 frases (sin repetir la última)
            ├─ audio desde caché en memoria (numpy float32)
            ├─ _echo_until = ahora + duración + echo_tail  (anti-eco)
            └─ AudioManager.play()  → altavoces
       └─ state = LISTENING  (espera la solicitud)
```

- **Sin LLM, sin red, sin contexto, sin memoria** en el camino de la activación: solo lookup en dict + `sounddevice.play`.
- **Estado durante el ack**: `PROCESSING` (el segmento STANDBY ya lo fijó). El micrófono sigue abierto pero los segmentos se descartan por estado → **la propia voz del ack nunca se transcribe** (cero riesgo de auto-activación). Además se arma `_echo_until` como segunda barrera para la cola de reverberación.
- **Tras el ack**: `LISTENING` con el `listen_timeout_s` existente (15 s) — si el usuario no habla, el turno expira solo.
- **Sin turnos duplicados**: la activación sola no encola segmentos ni llama al cerebro (verificado en tests).

### Caché de audio (`backend/voice/wake/ack.py`)
- **10 frases** de reconocimiento (ejemplos del brief + variantes: "Aquí estoy, señor.", "A sus órdenes, señor.", "Dígame, ¿qué necesita?", "Lo escucho, señor.", "Presente, señor.", "¿Sí, señor?", "Aquí estoy. Lo escucho.", "A su servicio.", "Le escucho.", "En qué puedo ayudarle, señor.").
- **Rotación round-robin** sin repetir la última frase.
- **Persistencia en disco**: `data/wake_ack/ack_N.npy` + `meta.json` (~2 MB total). La clave de voz (`provider|voice|engine|private`) invalida la caché si cambia la configuración → se regenera automáticamente (hook en `update_config` para `tts_provider`/`tts_voice`/`private_mode`).
- **Warmup en segundo plano** al `start()`: carga disco si la voz coincide; si no, sintetiza las 10 frases con `_synthesize_with_rate` (misma cadena Fish→Edge→Piper y modo privado que la voz normal). **Misma voz siempre**: se sintetiza con el motor configurado, nunca con una voz distinta.
- **Caché fría** (warmup aún corriendo o TTS no listo): síntesis bajo demanda una vez por frase; si el TTS falla, se registra `wake_ack_failed` y la activación sigue a `LISTENING` sin sonido (degradación elegante).

### Latencia medida (real, Fish Audio + altavoces)
| Métrica | Valor |
|---|---|
| Warmup inicial (10 frases, HTTP Fish) | **19.4 s** (una sola vez, en background) |
| Carga desde disco (arranques siguientes) | **116 ms** (sin red) |
| Detección → inicio de reproducción (10 activaciones) | **0.0 – 0.1 ms** (p50 = 0.0 ms) |
| Objetivo | < 300 ms ✓ (superado por ~3 órdenes de magnitud) |

El cuello de botella ya no existe en runtime: el audio está en RAM. La latencia real percibida la domina el STT (detección de la wake word), no el ack.

## 2. Cambios de arquitectura

| Archivo | Cambio |
|---|---|
| `backend/voice/wake/ack.py` | **Nuevo**: frases, caché disco/memoria, clave de voz |
| `backend/voice/manager.py` | `_warmup_ack`, `_play_wake_ack`, hook en `_handle_segment` (STANDBY), re-warmup en `update_config`, métricas `wake_ack_played`, `last_stage_ms["ack_detect_to_play"/"ack_play"]`, eventos `wake_ack_played`/`wake_ack_failed` |
| `tests/test_e5_stage5e.py` | **Nuevo**: 12 tests |

**No se modificó:** Fish Audio (HTTP/WS/FIFO/reference_id), STT, VAD, `voice_config.json`, scheduler, ni ninguna otra etapa.

## 3. Pruebas

### Tests automatizados (12/12)
- Activación sola → ack reproducido + `LISTENING` + **cero** llamadas al cerebro.
- "Jarvis, qué hora es" → consulta directa, **sin** ack.
- Rotación: 4 activaciones → 4 frases distintas.
- Caché caliente → 0 síntesis; caché fría → 1 síntesis por frase.
- Ventana anti-eco activa tras el ack.
- Latencia `ack_detect_to_play` < 300 ms.
- Sin turnos duplicados ni segmentos encolados.
- Roundtrip disco, carga offline sin síntesis, regeneración al cambiar voz, clave de voz.

### Verificación real
- Warmup con Fish Audio real: 10/10 frases sintetizadas y persistidas.
- 10 activaciones con reproducción real por altavoces: latencias 0.0–0.1 ms.
- Segunda carga desde disco: 116 ms, 0 llamadas de red.

### Regresión completa
**355 passed, 2 failed**:
- `test_api.py::test_voice_config` — preexistente (`wake_word: "yarvis"` persistido por el usuario).
- `test_conversational_suite.py::test_context_name` — **flaky**: falla solo en la suite completa, pasa aislado y por archivo (14.9 s). No relacionado con voz; probablemente timing/orden. Documentado.

## 4. Comportamiento anti-eco y turnos

- Durante el ack el estado es `PROCESSING` → `_on_audio_block` descarta todo segmento (la voz de JARVIS no entra al STT).
- `_echo_until` cubre duración del ack + `echo_tail_ms` (400 ms) como segunda barrera.
- Una sola activación = un solo ack + un solo `LISTENING`; no hay re-entrada porque las frases no contienen la wake word.
- Barge-in y `allow_barge_in` existentes no se alteran.

## 5. Limitaciones

1. **Warmup inicial ~19 s** la primera vez (10 llamadas HTTP a Fish). En background, no bloquea el arranque; las frases se sintetizan bajo demanda si el usuario activa antes.
2. **Habla durante el ack (~1 s)** no se captura (estado PROCESSING) — igual que durante cualquier respuesta TTS; el usuario normalmente espera el "Aquí estoy" antes de hablar.
3. **Sin internet en el primer arranque**: si Fish no responde, no hay acks hasta que haya caché (degradación silenciosa, documentada).
4. **10 frases fijas**: si se quiere más variedad, ampliar `ACK_PHRASES` (cada frase nueva cuesta ~2 s de warmup una vez).
5. La detección de la wake word sigue dependiendo del STT (Whisper); el ack es instantáneo *después* de la detección, no la acelera.

## 6. Confirmaciones

- **Fish Audio intacto**: proveedor `fish`, modelo, `reference_id` (`21adf3...`), WebSocket, FIFO y reproducción sin tocar. El ack usa el mismo `FishAudioTTS.synthesize` (HTTP) solo en warmup; en runtime no hay red.
- **Wake word persistida**: `data/voice_config.json` sigue con `"wake_word": "yarvis"` — no se modificó. Las variantes `jarvis`/`yarvis`/`llarvis` ya las acepta `WhisperWakeDetector`.
- **Sin internet tras warmup**: la caché `.npy` en disco permite acks sin red (verificado: carga 116 ms, 0 síntesis).
