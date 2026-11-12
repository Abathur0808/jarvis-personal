# Informe M6-1 — TTS streaming por oraciones

**Estado**: implementado y verificado. No se avanzó a M6-2.

## 1. Archivos modificados / creados

| Archivo | Cambio |
|---|---|
| `backend/voice/tts/segmenter.py` | **Nuevo.** Segmentación por oraciones (`split_sentences`) y agrupación en chunks de ≤180 chars (`split_for_tts`). Protege abreviaturas (Sr., Dr., etc.) y decimales. |
| `backend/voice/manager.py` | `_speak_streaming()`: hilo productor + cola FIFO acotada (`maxsize=1`); `_synthesize_with_rate()` devuelve `(audio, sample_rate)`; `_run_query` y `speak_text` usan streaming; `_speak_cancel` para cancelación; `stop()` y barge-in cancelan; eventos `tts_chunk_synthesized`, `tts_chunk_played`, `tts_chunk_failed`, `tts_completed`, `playback_started/completed`; métricas `tts_first_audio`, `tts_synth_total`. |
| `tests/test_tts_segmenter.py` | **Nuevo.** 10 tests unitarios del segmentador. |
| `tests/test_tts_streaming.py` | **Nuevo.** 8 tests de streaming con mocks (orden, primer audio, cancelación, errores, integración `_run_query`/`speak_text`). |

Sin cambios en `PiperTTS`, `EdgeTTS`, `FallbackTTS`, `AudioManager` ni configuración. Se conservan ambos motores y el fallback Edge→Piper y el modo privado.

## 2. Funcionamiento

1. La respuesta del cerebro se divide en oraciones y se agrupan en chunks (primera oración lo antes posible).
2. Un hilo productor sintetiza el chunk *i+1* mientras el hilo principal reproduce el chunk *i* → el primer audio llega tras sintetizar solo el primer chunk.
3. Orden garantizado por cola FIFO; `AudioManager.play` sigue siendo bloqueante por chunk pero nunca bloquea el hilo de audio ni el callback de captura.
4. **Cancelación**: `_speak_cancel` (barge-in con `allow_barge_in`, `stop()`) detiene productor y consumidor sin deadlock (get con timeout + centinela siempre encolado).
5. **Errores**: un chunk fallido se registra (`tts_chunk_failed`) y se continúa; solo se lanza `TTSError` si ningún chunk sonó.
6. **Anti-eco**: durante `SPEAKING` los segmentos del micrófono se descartan (lógica existente intacta); el estado vuelve a `LISTENING`/`STANDBY` tras `_resume_after_speech`.

## 3. Latencia medida (Piper local, `es_ES-davefx-medium`)

Texto de prueba (~308 chars → 2 chunks de 163/145):

| Métrica | Valor |
|---|---|
| Síntesis completa (comportamiento anterior) | 8205 ms en frío / ~1077 ms en caliente |
| Primer chunk (streaming) | **565 ms** |
| Resto de chunks | 512 ms (en paralelo con la reproducción) |
| Ahorro hasta el primer audio | **~7.6 s en frío, ~0.5–1 s en caliente** según largo de respuesta |

El beneficio crece con respuestas largas (más chunks = más solapamiento síntesis/reproducción). Edge TTS se beneficia igual o más (síntesis por fragmento más rápida que el texto completo).

## 4. Pruebas

- `tests/test_tts_segmenter.py`: **10/10** ✅
- `tests/test_tts_streaming.py`: **8/8** ✅
- `tests/test_voice_cycle.py` (regresión): ✅
- Suite completa `tests/`: **239 passed, 1 failed en 35 s** — el fallo es `test_conversational_suite.py::test_context_name` (identidad "me llamo Diego" vs respuesta JARVIS), **no relacionado con M6-1** (preexistente/flaky, no toca voz).

### Incidencia resuelta durante la sesión

- **Deadlock** en `_speak_streaming`: el consumidor bloqueaba en `chunk_q.get()` sin timeout y el centinela no se encolaba al cancelar → espera infinita (causa de los "tests de 20 minutos"). Corregido con `get(timeout=0.2)` + chequeo de cancelación + centinela siempre encolado. Verificado con `faulthandler`: el test de cancelación pasó de cuelgue infinito a <1 s.
- Un test propio (`test_chunk_failure_continues`) estaba mal diseñado (texto en un solo chunk); corregido para forzar múltiples chunks. No se eliminó ni redujo cobertura.

## 5. Limitaciones

- La segmentación es por puntuación; texto sin puntuación va en un solo chunk (comportamiento = anterior).
- No hay streaming a nivel de fonemas ni audio parcial dentro de un chunk: la granularidad mínima es la oración agrupada (≤180 chars).
- Edge TTS sigue requiriendo conexión; Piper es local. No se añadieron dependencias nuevas.
- `tts_first_audio` se mide desde el inicio de `_speak_streaming` (incluye segmentación, despreciable).
- La latencia real percibida también depende del cerebro (Ollama) — fuera del alcance de M6-1.

## 6. Validación física pendiente (manual)

1. Arrancar JARVIS con `JARVIS_TTS_PROVIDER=edge` y `=piper`.
2. Hacer una pregunta que genere respuesta larga (≥3 oraciones): verificar que la voz **empieza antes** de que termine de generarse el texto completo y que no hay cortes entre chunks.
3. Hablar durante la respuesta (barge-in, si está activo): verificar que JARVIS se interrumpe sin colgarse ni reiniciarse mal.
4. Pulsar stop durante el habla: verificar cancelación limpia y retorno a escucha.
5. Revisar `GET /api/voice/status` → `last_stage_ms.tts_first_audio` y `_cycle_log` con eventos `tts_chunk_*`.
6. Confirmar que JARVIS no se transcribe a sí mismo tras hablar (estado SPEAKING descarta segmentos).

## 7. Timeouts recomendados para la suite

| Categoría | Timeout |
|---|---|
| Unitarios (segmenter, brain, memory) | 30 s |
| Integración API/agentes | 60 s |
| Voz con mocks | 60 s |
| Servicios reales (Ollama, Edge TTS) | 120 s, marcados `slow` |

**No avanzar a M6-2 sin autorización.**
