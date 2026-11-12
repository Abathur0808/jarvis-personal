# E6-M1.1 ESCUCHA — Estabilización de escucha post-TTS y prevención de autoescucha

**Fecha:** 8 de noviembre de 2026 · **Estado:** implementado y probado

---

## 1. Causa raíz (de `post-tts-self-listening-audit.md`)

- `conversation_mode=true` mantiene el micrófono en LISTENING tras `turn_ended`.
- `echo_tail_ms=400` no absorbía el bleed del TTS.
- El bleed activaba VAD → Whisper alucinaba «Transcripción en español.» → ciclo espontáneo → bucle.

## 2. Archivos modificados

| Archivo | Cambio |
|---|---|
| `backend/voice/manager.py` | `echo_tail_ms` 400→2000; filtro de alucinaciones STT (`_STT_HALLUCINATION_PHRASES`, `_normalize_for_match`, `_is_stt_hallucination`); rechazo en `_handle_segment` con evento `transcript_hallucination_rejected` |
| `data/voice_config.json` | `echo_tail_ms` 400→2000; `progress_delay_ms` 3000→8000 (la config persistida sobrescribía los defaults) |
| `tests/test_e6_m1_1_listening.py` | **Nuevo** — 26 pruebas |

**No se tocó**: `fish_ws.py`, protocolo WS/MessagePack, `reference_id`, BrainManager/Ollama, memoria E6-M1.1, SQLite, FCC, máquina de estados (solo se añadió un filtro en el flujo LISTENING existente).

## 3. Protección B — Filtro de alucinaciones STT

- **Lista configurable** `_STT_HALLUCINATION_PHRASES` (tupla ampliable): «transcripción en español», «subtítulos», «gracias por ver», «thanks for watching» (+ variantes sin tilde).
- **Normalización** `_normalize_for_match`: NFKD sin acentos, minúsculas, puntuación→espacio, espacios colapsados.
- **Comparación de frase COMPLETA** (igualdad tras normalizar) — nunca parcial ni difusa.
- **Rechazo** en `_handle_segment` (rama LISTENING) tras `_valid_transcript`: evento `transcript_hallucination_rejected` con `text` (truncado 120) y `matched`; `cycle_end(ok=False, error="alucinación STT")`; vuelve a `_idle_state()` (LISTENING en conversation_mode). **No inicia ciclo** (`chat_started` nunca se emite).
- **Privacidad**: mismo nivel que los logs STT existentes (texto truncado).

## 4. Protección A — Período acústico post-TTS

- `echo_tail_ms`: **400 → 2000 ms** (default en `VoiceConfig` + config persistida).
- **Mecanismo real** (sin cambios de arquitectura): `_end_turn` establece `_echo_until = monotonic() + echo_tail_ms/1000` y hace `sleep(echo_tail_ms)` antes de `turn_ended`/`state.set(_idle_state())`. Durante esos 2 s, `_on_audio_block` descarta segmentos cuyo `speech_start` cae dentro de la ventana (`echo_segment_discarded`). Al volver a LISTENING, la ventana ya expiró → escucha recuperada automáticamente.
- **No se confunde `tts_completed` con fin físico**: la ventana se abre tras la reproducción completa (en `_end_turn`, después de `playback_completed`), no tras la generación de texto.
- **No se pierden las primeras palabras**: el usuario que hable durante los 2 s de protección tiene su segmento descartado (comportamiento anti-eco existente); tras la ventana, escucha normal. Trade-off documentado.

## 5. Máquina de estados

**Sin cambios estructurales.** El flujo `SPEAKING → (playback_completed) → echo_window_open → sleep(2s) → turn_ended → LISTENING` ya existía; solo se amplió la duración de la ventana y se añadió el filtro de alucinaciones en la rama LISTENING. No hay ciclos simultáneos/duplicados (el worker procesa un segmento a la vez; el filtro retorna antes de `_run_query`).

## 6. Configuración

| Clave | Antes | Después |
|---|---|---|
| `echo_tail_ms` | 400 | **2000** |
| `progress_delay_ms` | 3000 (persistida) | **8000** (alineado con la corrección de progreso) |

## 7. Pruebas y resultados

**Nueva suite `tests/test_e6_m1_1_listening.py`: 26 passed**
- Alucinación exacta «Transcripción en español.» → rechazada (8 variantes de mayúsculas/puntuación/espacios).
- Oraciones legítimas que CONTIENEN la expresión → aceptadas (6 casos).
- Frases normales en español → aceptadas.
- Ventana anti-eco 2000 ms registrada (`echo_window_open ms=2000`).
- Audio residual dentro de la ventana → condición de descarte verificada.
- Recuperación a LISTENING tras el turno.
- Conversación continua con 3 turnos consecutivos.
- Wake word manual (`wake_mode=manual`).
- Barge-in deshabilitado: segmentos durante SPEAKING descartados.
- Ausencia de ciclos espontáneos/duplicados tras TTS.
- Regresión STT (transcripción legítima aceptada, vacía rechazada).

**Regresión (voz + STT/VAD + Fish + progreso): 172 passed**
- `test_e6_m1_1_listening` + `test_e6_m1_1_voice_progress` + `test_fish_ws_drain` + `test_fish_ws_recovery` + `test_e5_stage5e` + `test_e5_stage5f` + `test_e6_m1_1` + `test_voice` + `test_voice_cycle` + `test_stt_cuda` + `test_stt_status` + `test_tts_streaming`.

**Suite general: 506 passed, 1 failed, 0 skipped**
- `test_api.py::test_voice_config` falla por `wake_word`: el test espera `"jarvis"` pero la config persistida del usuario tiene `"yarvis"`. **Preexistente y ajeno a estos cambios** (no se tocó `wake_word`).

**Fish y progreso intactos**: `test_fish_ws_drain` (12) y `test_fish_ws_recovery` (13) pasan; `test_e6_m1_1_voice_progress` (14) pasa.

## 8. Riesgos residuales

- **Bleed > 2 s**: si la reverb de la sala dura más de 2 s, aún puede activar VAD → mitigado por el filtro de alucinaciones (Whisper sigue alucinando la misma frase). Si aparecen alucinaciones NUEVAS, ampliar `_STT_HALLUCINATION_PHRASES`.
- **Usuario habla durante los 2 s de protección**: su segmento se descarta (anti-eco). Trade-off aceptado; 2 s es moderado.
- **Frase legítima idéntica a una alucinación**: improbable («transcripción en español» como pregunta real se descartaría).
- **`test_api.py::test_voice_config`**: fallo preexistente por `wake_word="yarvis"` del usuario; no es regresión.

## 9. Procedimiento de reinicio

1. Detener el backend (Ctrl+C en la terminal donde corre `python -m backend.main`).
2. La config persistida ya está actualizada (`echo_tail_ms=2000`, `progress_delay_ms=8000`); `VoiceConfig` también tiene los nuevos defaults.
3. Reiniciar: `python -m backend.main` (o el comando habitual de arranque).
4. Verificar en `/voice/status`: `echo_tail_ms` efectivo 2000 (vía config cargada).

## 10. Validación física

1. Preguntar algo que genere una respuesta larga (p. ej. «explícame tus capacidades»).
2. **Esperado**: JARVIS termina de hablar → silencio → escucha. **NO** debe empezar a hablar solo ni aparecer ciclos «Transcripción en español.» en la DB.
3. Inmediatamente después de que termine, hacer una pregunta legítima → debe responder (la ventana de 2 s ya expiró).
4. Repetir 2-3 turnos consecutivos → conversación continua sin ciclos espontáneos.
5. Verificar en `data/jarvis.db` (tabla `messages`) que no aparecen mensajes `user` con «Transcripción en español.» tras las respuestas.
6. Verificar en `/voice/status` → `cycle_log` el evento `transcript_hallucination_rejected` si el bleed llega a STT (debe rechazarse sin `chat_started`).

**Detenido. No se inició E6-M2.**
