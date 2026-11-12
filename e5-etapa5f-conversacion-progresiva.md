# E5 Etapa 5F — Conversación progresiva, respuesta anticipada y continuidad natural

**Fecha:** 8 de noviembre de 2026
**Alcance:** hacer que JARVIS empiece a hablar antes y siga hablando mientras genera, sin tocar Fish Audio ni la configuración de producción.

---

## 1. Auditoría previa (qué ya existía y qué faltaba)

| Componente | Estado encontrado |
|---|---|
| `chat_stream` / `generate_stream` | Ya emitía fragmentos semánticos en streaming con marcas E4. **Sin cambios necesarios.** |
| `semantic_fragments` | Primer fragmento exigía **≥40 chars + puntuación fuerte** (o ≥60 + cláusula) → +150–600 ms de espera innecesaria. **Corregido.** |
| `_run_query_stream` | Pipeline concurrente LLM→TTS→FIFO→playback ya existía (E1/E2). **Sin duplicar.** |
| `FishAudioWebSocketTTS` | Sesión por turno, text+flush por fragmento, chunks progresivos. **Intacto.** |
| Intervenciones de progreso | **No existían.** Turnos con TTFT largo = silencio total de 3–45 s. **Implementado.** |
| Métrica de silencio entre fragmentos | No existía. **Añadido `gap_ms`.** |
| Barge-in vs voz propia | `allow_barge_in` ignoraba `_echo_until`: un audio propio en SPEAKING podía auto-disparar barge-in. **Corregido.** |

## 2. Arquitectura: antes → después

**Antes**: fin de habla → STT → memoria/prompt → TTFT → *espera 40+ chars con puntuación* → fragmento → Fish WS → audio. Si el LLM tardaba, silencio total.

**Después**:
1. **Primer fragmento anticipado**: el segmentador emite el primer fragmento del turno con umbrales relajados (frontera fuerte ≥16 chars, cláusula ≥32) — siempre en límite natural, nunca a mitad de palabra/número. Fragmentos siguientes: umbrales originales (40/60).
2. **Intervención de progreso honesta**: si tras `progress_delay_ms` (3 s, configurable) el LLM **aún no emitió el primer fragmento**, JARVIS reproduce una frase breve cacheada ("Un momento, por favor.", "Dame un segundo.", etc., rotativa, misma voz Fish). Solo una vez por turno; nunca si ya hay fragmento (el contenido real está llegando); nunca finge herramientas ni conclusiones.
3. **Métrica `gap_ms`**: cada `tts_chunk_played` registra el silencio real entre reproducciones consecutivas.
4. **Anti-eco en barge-in**: `speech_start` durante `_echo_until` ya no puede iniciar barge-in (protege la frase de progreso y cualquier audio propio en SPEAKING).

## 3. Cambios realizados

| Archivo | Cambio |
|---|---|
| `backend/brain/segmenter.py` | `first_min_chars=16`, `first_clause_min=32`, `_drain(once=True)`; async y sync |
| `backend/voice/wake/ack.py` | `PROGRESS_PHRASES` (6 frases); `save_ack_cache(phrases=...)` |
| `backend/voice/manager.py` | `_synth_phrase_set` (warmup compartido), `_warmup_progress`, `_play_progress`, trigger en consumer loop, `gap_ms`, guardia `_echo_until` en barge-in, `progress_enabled`/`progress_delay_ms` en `VoiceConfig`+persist, métrica `progress_played`, re-warm al cambiar voz |
| `tests/test_e5_stage5f.py` | **Nuevo** — 12 tests |

**Fish Audio intacto**: proveedor, modelo, `reference_id`, WS, MessagePack, FIFO, parámetros de request (`latency`, `chunk_length`, `flush`), fallback y voz — **cero cambios**. Las frases de progreso se sintetizan con el mismo `FishAudioTTS`/`_synthesize_with_rate` (misma voz) y se cachean en `data/wake_progress/` con la misma clave de voz.

## 4. Métricas: antes → después

### Medición real (Ollama llama3.2 + copia de BD real)

| Métrica | Antes (E5-5A) | Después (5F) |
|---|---|---|
| Primer fragmento (brief) | p50 ~814 ms | **~740–1 090 ms** |
| Primer fragmento (técnica) | p50 ~1 490 ms | **~910–1 050 ms** |
| Primer fragmento (media) | p50 ~2 770 ms | **~1 030–1 120 ms** |
| Silencio en turnos lentos (TTFT >3 s) | total (0 audio hasta respuesta) | frase de progreso a los ~3 s |
| Warmup frases progreso | — | 14 s una vez (6 frases, Fish real, cacheadas) |

La mejora del primer fragmento es modesta porque el TTFT del LLM domina; el cambio elimina la espera *adicional* del segmentador cuando la primera frase es corta. La ganancia grande es perceptual: **nunca más de ~3 s de silencio absoluto** en turnos lentos.

### Pruebas automatizadas (12/12 nuevas + 94/94 regresión voz + 368 suite)

- Segmentador: emisión temprana en frontera fuerte, cláusula relajada, **nunca** corta en dígito/guion, umbrales normales tras el primero, async=sync.
- Progreso: se reproduce solo con LLM lento, no con LLM rápido, desactivable, rotación sin repetición, ventana anti-eco, síntesis bajo demanda en caché fría.
- Regresión FIFO: orden de fragmentos 1-2-3, `gap_ms` presente en cada `tts_chunk_played`.
- Suite completa: **368 passed, 1 failed** (`test_voice_config` preexistente por `wake_word: "yarvis"` persistido).

## 5. Pruebas físicas de voz

**Pendiente de validación por el usuario** (requiere micrófono/altavoces reales):
1. Decir "JARVIS" + pregunta lenta (p.ej. explicación larga con GPU cargada) → debe oírse "Un momento, por favor." ~3 s tras el fin de habla, luego la respuesta completa sin cortes ni repeticiones.
2. Pregunta rápida → respuesta directa, **sin** frase de progreso.
3. Respuesta larga → habla continua mientras genera; verificar `gap_ms` en `/api/voice/cycle` (silencios entre fragmentos).
4. Interrupción (barge-in) durante frase de progreso → no debe auto-dispararse por la propia voz.

## 6. Limitaciones pendientes

1. **La frase de progreso no se solapa con el primer fragmento**: si el fragmento llega a los 3.1 s, el usuario oye "Un momento" (~1 s) y luego la respuesta — solape cero, pequeño hueco residual. Aceptable y honesto.
2. **Umbral fijo de 3 s**: en GPU sana el TTFT+fragmento suele ser <2 s → el progreso rara vez suena (correcto); bajo contención suena siempre (correcto). Configurable vía `progress_delay_ms`/`progress_enabled` (persistidos).
3. **6 frases de progreso**: variedad limitada; ampliar `PROGRESS_PHRASES` cuesta ~2 s de warmup por frase.
4. **Fish sigue siendo el cuello de botella del primer audio** (~3–8 s, ver E5-5A): esta etapa mejora la *experiencia* (nada de silencio total, habla más temprana), no la latencia de Fish — prohibido tocarla en 5F.
5. **`gap_ms` es diagnóstico**: si los gaps entre fragmentos resultan grandes en producción, el siguiente paso es ajustar el segmentador (fragmentos más pequeños) — no implementado aún.

## 7. Confirmaciones

- Fish Audio **intacto** (cero cambios en `fish.py`/`fish_ws.py` ni parámetros).
- Wake word, STT, VAD, E3, E5-5E **intactos**.
- Personalidad/prompt/memoria **intactos** (las frases de progreso son neutras y honestas, no imitan herramientas).
- Turnos: `turn_id`, `_speak_cancel`, cancelación y anti-eco preservados; la frase de progreso no genera turnos ni segmentos extra.
- Sin dependencias nuevas, sin API keys expuestas, sin cambios fuera del proyecto.
