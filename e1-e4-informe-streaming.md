# Informe — E4 (instrumentación) + E1 (LLM streaming) implementados

**Estado**: implementado y verificado. Sin dependencias nuevas, sin tocar M6-1/M6-2, sin avanzar a M6-3. `msgpack` **no instalado** (reservado para E2).

## 1. Qué se implementó

### E4 — Instrumentación por turno
- Cada turno ya tenía `turnN`/`vcN`; ahora se registran marcas monotónicas por etapa:
  `speech_ended` → `stt_completed` → `memory_user_done` → `prompt_ready` → `llm_first_token` → `fragment_to_tts` → `first_audio_synthesized` → `playback_started` → `response_done`.
- Cada evento del `cycle_log` incluye `since_speech_ms` (ms desde el fin de habla).
- Nuevas métricas en `status().metrics`: `e2e_first_audio_ms`, `ttfa_ms`, `llm_ttft_ms`, `llm_tokens_per_s`.
- Sin API keys, sin audio, sin contenido sensible (solo longitudes y tiempos).

### E1 — Streaming real LLM → TTS
- `OllamaProvider.generate_stream`: `stream:true`, parsea NDJSON, expone `last_stats` (eval_count, tokens/s).
- `BrainManager.generate_stream`: async generator con **fallback solo antes del primer token** (una vez emitido contenido no cambia de proveedor → sin duplicados/contradicciones).
- `backend/brain/segmenter.py` (nuevo): segmentador semántico incremental — corta en fin de oración, cláusula solo si ≥60 chars, nunca a mitad de número/palabra, flush forzado >180 chars.
- `ConversationManager.chat_stream`: mismo flujo que `chat()` (memoria, historial, prompt, persistencia) pero emite eventos `mark`/`fragment`/`done`; la extracción LLM de memoria (si está activa) corre tras el último fragmento.
- `VoiceManager._run_query_stream`: hilo bomba (async→cola) + productor TTS + reproductor FIFO (misma disciplina M6-1). Cancelación `_speak_cancel` propagada a ambos lados. Si el stream falla antes del primer fragmento → estado ERROR → idle (sin duplicar el mensaje de usuario).
- `main.py`: `chat_stream_fn=_voice_chat_stream` inyectado; el camino bloqueante (`chat_fn`) se conserva como fallback cuando `tts_enabled=False` o no hay stream fn.

## 2. Archivos modificados / creados

| Archivo | Cambio |
|---|---|
| `backend/brain/providers/ollama.py` | `generate_stream` + `import json` |
| `backend/brain/manager.py` | `generate_stream` con fallback + `last_provider`/`last_provider_stats` |
| `backend/brain/segmenter.py` | **Nuevo** — segmentador semántico |
| `backend/memory/conversation.py` | `chat_stream` con marcas E4 |
| `backend/voice/manager.py` | `chat_stream_fn`, `_run_query_stream`, `_since_speech_ms`, métricas E4, `_speech_end_ts` |
| `backend/api/main.py` | `_voice_chat_stream` + wiring |
| `tests/test_llm_streaming.py` | **Nuevo** — 13 tests |

## 3. Pruebas

- **Nuevas**: `test_llm_streaming.py` — **13/13** ✅ (segmentador ×5, brain stream ×4, chat_stream ×1, voice stream ×3).
- **Regresión**: voz/cerebro/memoria/API — **58 passed, 1 failed** (ambiental preexistente: `wake_word`="yarvis").

## 4. Verificación real contra Ollama (sin micrófono)

`chat_stream` con `BrainManager` real (Ollama llama3.2, GPU) + `MemoryRepository` real:

| Consulta | memory+prompt | TTFT LLM | Primer fragmento | Fragmentos | Total LLM |
|---|---|---|---|---|---|
| "Hola, ¿cómo estás?" | ~1 ms | 1687 ms (frío) | **1801 ms** | 2 | 1937 ms |
| "Explícame la fotosíntesis" | ~2 ms | 769 ms | **1317 ms** | 2 | 1867 ms |
| "Tres consejos para dormir" | ~1 ms | 795 ms | **1012 ms** | 8 | 3927 ms |

**Clave**: en la respuesta larga (8 fragmentos, 3.9 s de LLM) el primer fragmento llega a ~1 s → **el TTS puede empezar a hablar mientras el LLM sigue generando**. Tokens/s medidos: 70–75.

## 5. Línea base antes → después (estimado fin-de-habla → primer audio)

| Escenario | Antes (bloqueante) | Después (streaming, estimado) |
|---|---|---|
| Respuesta corta | ~6.5–9 s | **~3–4 s** (STT 3.5 + TTFT 0.8 + segmento ~0.3 + Fish 1.5–3) |
| Respuesta media | ~8–12 s | **~3.5–5 s** |
| Respuesta larga | ~15–60 s | **~3.5–5 s al primer audio** (el resto sigue en paralelo) |

El primer audio ya no espera la respuesta completa: solo STT + TTFT + primer segmento seguro + síntesis del primer fragmento.

## 6. Pendiente (no autorizado aún)

- **E2 — Fish WebSocket** (`wss://api.fish.audio/v1/tts/live`): reducir TTFA de ~1.5–3.2 s a <1 s y eliminar una petición HTTP por fragmento. Requiere `msgpack` (autorizado para instalar en `.venv` cuando digas) **o** encoder propio.
- **E3 — STT**: CUDA en Faster-Whisper o `base` en CPU (~3.5 s → <1–1.5 s). Es el siguiente cuello de botella tras E1.
- **E4 físico**: las marcas están listas; falta validación con micrófono/altavoces reales (P50/P90/P95 por turno).

**No avancé a M6-3 ni a E2/E3. Esperando tu autorización.**
