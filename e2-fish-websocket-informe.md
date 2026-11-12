# Informe E2 — Fish Audio WebSocket / Real-Time Voice Engine

**Estado**: implementado, probado (18 tests nuevos) y benchmark real ejecutado contra `api.fish.audio`.

## 1. Arquitectura anterior → nueva

**Antes (E1)**: Ollama stream → segmentador → `FishAudioTTS.synthesize()` **HTTP por fragmento** → FIFO → playback.
Cada fragmento = una petición HTTPS completa (TLS + auth + síntesis). El primer audio esperaba TTFT + primer segmento + una síntesis HTTP entera.

**Ahora (E2)**: Ollama stream → segmentador → **una sesión WebSocket por turno** (`wss://api.fish.audio/v1/tts/live`) → `text`+`flush` por fragmento → chunks `audio` MessagePack → decodificación PCM/WAV → misma cola FIFO → playback.

```
Ollama (stream:true)
  → segmentador semántico (fragmentos 40–180 chars)
  → FishAudioWebSocketTTS.synthesize_stream()
       start → [text+flush]*N → stop → finish
  → audio_q (backpressure) → synth_q (FIFO) → AudioManager.play
```

La conexión WS se abre **en cuanto empieza el turno** (estado THINKING), en paralelo con el TTFT del LLM: los ~900 ms de handshake se solapan con la generación del primer fragmento.

## 2. Archivos

| Archivo | Cambio |
|---|---|
| `backend/voice/tts/fish_ws.py` | **Nuevo** — `FishAudioWebSocketTTS` (sesión WS, msgpack, PCM/WAV, timeouts, cancelación, métricas) |
| `backend/voice/manager.py` | `fish_ws` param, `_produce_ws()` con fallback HTTP pre-audio, métricas `fish_ws_*` |
| `backend/api/main.py` | Instancia `FishAudioWebSocketTTS` (misma `reference_id`/modelo que HTTP) y la inyecta |
| `pyproject.toml` | `msgpack>=1.0,<2.0` |
| `tests/test_fish_ws.py` | **Nuevo** — 18 tests |

## 3. Dependencias

- `msgpack 1.2.4` — serialización del protocolo WS (autorizada, solo `.venv`, fijada en `pyproject.toml`).
- `websockets 17.4` — ya presente (transitiva de `uvicorn[standard]`); se usa sin añadir dependencia nueva.
- Python 3.11.9 — compatible.

## 4. Protocolo implementado (verificado contra docs.fish.audio)

- **Endpoint**: `wss://api.fish.audio/v1/tts/live`
- **Headers**: `Authorization: Bearer $FISH_API_KEY`, `model: s2.1-pro-free`
- **Cliente→servidor** (MessagePack binario):
  - `{"event":"start","request":{text:"", reference_id, format:"pcm", sample_rate:44100, normalize:true, latency:"normal", chunk_length:120}}`
  - `{"event":"text","text":<fragmento>}` + `{"event":"flush"}` por cada fragmento semántico
  - `{"event":"stop"}` al terminar
- **Servidor→cliente**: `{"event":"audio","audio":<bytes>}`, `{"event":"finish","reason":"stop"|"error"}`, `{"event":"log"}`
- **Audio**: PCM s16 LE mono 44.1 kHz; si llegara WAV (RIFF) se decodifica con `soundfile`. Resample a 44.1 kHz si difiere.
- **Flush por fragmento**: los fragmentos ya son unidades semánticas completas (el segmentador nunca corta palabras/números); `flush` fuerza la síntesis inmediata de cada uno → primer audio tras el primer fragmento, sin esperar al LLM completo.

## 5. Pruebas

`tests/test_fish_ws.py` — **18/18** ✅ (FakeWS con MessagePack real + FakeFishWS a nivel sesión):

- Conexión, URL, auth header, modelo ✅
- Roundtrip msgpack, campos del `start` ✅
- Envío progresivo text+flush, orden FIFO de audio ✅
- Decodificación PCM y WAV ✅
- Cancelación durante generación y durante reproducción ✅
- Desconexión inesperada, timeout primer audio, error de auth, `finish: error` (antes/después de audio) ✅
- Integración VoiceManager: usa WS con provider fish, **no** con edge; fallback HTTP antes del primer audio; error a mitad sin duplicar ✅

Regresión: `test_llm_streaming` + voz/cerebro/memoria/API — **60 passed, 1 failed** (ambiental preexistente `wake_word`).

## 6. Benchmarks reales (Fish Audio, voz JARVIS, 2026-11-07)

### HTTP por respuesta completa (referencia)

| Texto | Tiempo total |
|---|---|
| Corta (~60 chars) | 2742 ms |
| Media (~180 chars) | 5227 ms |
| Larga (~700 chars) | **14717 ms** |

### WebSocket streaming (fragmentos del segmentador)

| Texto | Primer audio | Total | Chunks audio | Connect WS |
|---|---|---|---|---|
| Corta | 2732 ms | 3625 ms | 1 | 930 ms |
| Media | 4707 ms | 7357 ms | 2 | 906 ms |
| Larga | **3495 ms** | 15492 ms | 7 | 978 ms |

**Lectura**:
- Respuesta **larga**: el primer audio llega a **3.5 s** vs 14.7 s por HTTP → **−76%**. El resto del audio llega mientras suena (7 chunks progresivos).
- Respuesta corta: paridad (~2.7 s); el handshake WS (~0.9 s) se solapa con el TTFT del LLM, así que en el pipeline real no se suma.
- El total WS es ligeramente mayor que HTTP (handshake + flushes), pero eso es irrelevante: lo que importa es el **primer audio** y el solape LLM↔TTS.

## 7. Errores encontrados y soluciones

- **Drenaje colgado tras fallo**: si el stream fallaba antes del primer audio, el reader WS quedaba esperando y el drenaje bloqueaba `idle_timeout_s` (20 s). → Abort del drenaje cuando `stream_failed` o cancelación.
- **`finish: error` tras audio**: no debe lanzar excepción (el consumidor ya tiene audio) → solo métrica `errors`; antes del primer audio sí lanza `TTSError` → fallback.
- **Fallback sin pérdida ni duplicación**: si el WS falla antes del primer audio, se re-sintetizan por HTTP **todos** los fragmentos ya enviados + los restantes (no se perdió ninguno porque no hubo audio); si falla después, no se repite nada.

## 8. Compatibilidad

- **E1**: intacta — `chat_stream`/`generate_stream`/segmentador sin cambios; el WS consume los mismos eventos `fragment`.
- **M6-1**: intacta — misma cola FIFO `synth_q`→playback; el WS alimenta `synth_q` igual que el productor HTTP.
- **M6-2**: intacta — `_speak_cancel` (barge-in/stop) se propaga al `synthesize_stream` (cierra WS, cancela reader) y a `_put`.
- **Fallbacks**: Fish WS → (pre-audio) Fish HTTP → Edge → Piper; Fish WS → (post-audio) termina sin repetir. `private_mode` desactiva WS (externo) → Piper.
- **Voz**: mismo `reference_id` (`21adf3cda02a4aa88dc593353cc9d715`) y modelo `s2.1-pro-free`. Sin cambios de identidad.

## 9. Instrumentación E4 añadida

`metrics`: `fish_ws_connect_ms`, `fish_ws_first_audio_ms`, `fish_ws_audio_chunks`, `fish_ws_total_ms`, `fish_ws_errors` + evento `fish_ws_session` en `cycle_log`. Se distingue: connect ≠ primer audio recibido ≠ `playback_started` (reproducido) ≠ `response_done`.

## 10. Reinicio y validación física

```powershell
# Reiniciar JARVIS (el WS se crea al arrancar la voz)
# Verificar estado:
GET /api/voice/status   # metrics.fish_ws_* tras un turno
GET /api/voice/cycle    # eventos fish_ws_session, first_audio_synthesized, playback_started
```

Validación física sugerida: 3 consultas (corta/media/larga) con micrófono; comparar `e2e_first_audio_ms` antes/después y `fish_ws_first_audio_ms` vs `llm_ttft_ms`.

## 11. Limitaciones conocidas

- **Una sesión WS por turno** (~0.9 s de handshake, solapado con TTFT). Reutilización entre turnos no aplica: el protocolo es start/stop por sesión.
- **`flush` por fragmento**: óptimo para latencia; si Fish penalizara flushes frecuentes, revisar `chunk_length`/`latency`.
- **PCM asumido**: si el servidor devolviera otro formato, el sniff RIFF cubre WAV; formatos exóticos (opus/mp3) no están implementados (no los pide el `request`).
- **Benchmark sin STT**: los números son TTS puro; el e2e real incluye STT (~3.5 s CPU) — E3 pendiente.
- **No probado con barging real** en hardware (cubierto por tests simulados).

**Me detengo aquí. No avancé a E3 ni a M6-3. Esperando tu autorización.**
