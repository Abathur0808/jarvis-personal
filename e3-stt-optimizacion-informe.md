# Informe E3 — Optimización avanzada del STT y captura de voz

**Estado**: implementado y verificado. STT CPU→CUDA con fallback automático, endpointing adaptativo, métricas E4 ampliadas. **Fish Audio intacto** (voz, WS, proveedor, FIFO sin cambios).

## 1. Diagnóstico inicial

Cadena auditada: `AudioManager` (sounddevice, bloques de 512 samples = 32 ms @16 kHz) → `VoiceActivityDetector` (RMS + histéresis) → `VoiceManager._handle_segment` → `FasterWhisperSTT.transcribe` → cerebro → TTS.

**Cuello de botella demostrado**: la transcripción STT.

- Configuración anterior: `small` + **CPU int8** + beam 5.
- Medido con audio real (frases sintetizadas con edge-tts, 16 kHz): **3.3–4.0 s por segmento** — más lento que todo lo demás junto (endpointing 0.7 s + Ollama TTFT ~1 s + Fish WS primer audio ~3.5 s en respuesta larga).
- GPU: RTX 2070 Max-Q presente, driver 610.91, `ctranslate2 4.8.5` veía 1 dispositivo CUDA, pero **faltaban las DLL de CUDA 12** (`cublas64_12.dll`, `cudnn64_9.dll`) → CUDA no era usable tal cual.

## 2. Configuración CUDA finalmente utilizada

| Parámetro | Valor |
|---|---|
| Modelo | `small` (se mantiene; `base` pierde fiabilidad con «Jarvis» y acentos) |
| Dispositivo | `cuda` (vía `device="auto"`) |
| Compute type | `float16` |
| Beam size | 5 (sin cambios; greedy ahorra ~60 ms pero no justifica el riesgo) |
| VRAM usada | ~825 MiB total de GPU (incluye otros procesos); el modelo small/fp16 ≈ 500–600 MiB |
| Fallback | Si CUDA falla en runtime → CPU int8 automático |

Dependencias añadidas **solo en `.venv`**: `nvidia-cublas-cu12 12.9.2.10`, `nvidia-cudnn-cu12 9.2.8.1.4` (+ `nvidia-cuda-nvrtc-cu12` transitiva). Fijadas en `pyproject.toml` con marker `platform_system == 'Windows'`.

## 3. Benchmarks STT (audio sintético edge-tts, mejor de 3 ejecuciones)

| Configuración | Corta | Media | Larga | Pausa natural |
|---|---|---|---|---|
| **small CPU int8 (antes)** | 3337 ms | 3487 ms | 3994 ms | 3945 ms |
| small CUDA float16 | **233 ms** | **346 ms** | **455 ms** | **288 ms** |
| small CUDA int8 | 278 ms | 413 ms | 583 ms | 312 ms |
| base CPU int8 | 1050 ms | 1210 ms | 1532 ms | 1149 ms |
| base CUDA float16 | 142 ms | 185 ms | 282 ms | 158 ms |
| small CUDA fp16 greedy | 188 ms | 281 ms | 369 ms | 208 ms |

**Mejora: ~10–14× más rápido** (p. ej. larga: 3994 → 455 ms). Calidad de transcripción equivalente o mejor (small/fp16 acierta «fotosíntesis», «JARVIS»; base falla acentos).

**Nota estadística**: son 4 frases × mejor-de-3 — orientativo, no P50/P90/P95 representativos. La validación con micrófono real queda pendiente (sección 11). No se presentan como estadística poblacional.

Verificación real en el proyecto: `FasterWhisperSTT(device="auto")` → `cuda/float16`, carga 2.1 s, primera transcripción 894 ms (warmup CUDA), régimen ~300–450 ms.

## 4. Endpointing adaptativo (VAD)

`VadConfig` ampliado sin romper la API:

- `silence_ms` (700 ms en `VoiceConfig`, sin cambios para habla corta).
- `silence_ms_long` = **600 ms** cuando el habla acumulada supera `long_speech_ms` = 3000 ms → en respuestas largas el fin de turno se detecta ~100 ms antes sin cortar pausas de habla corta.
- `max_segment_ms` = **20000 ms** → fuerza `speech_end` para nunca enviar segmentos ilimitados al STT (peor caso de latencia/memoria acotado).
- Histéresis y ruido de fondo intactos; eco M6-2 intacto (la ventana anti-eco se aplica antes del VAD en `_on_audio_block`, sin cambios).

Decisión: **no** se instaló `webrtcvad` ni `noisereduce` — el VAD RMS actual con histéresis + gain AGC ya discrimina voz/ruido en las pruebas; no hay evidencia de necesidad.

## 5. Reconocimiento incremental — decisión: NO implementado

Evaluado: faster-whisper no tiene modo streaming nativo; la alternativa (transcribir un "soft-end" a ~500 ms de silencio en segundo plano y confirmar al "hard-end") duplicaría inferencias y añadiría riesgo de respuestas duplicadas/contaminación de memoria. **Con STT a ~0.3 s ya no es el cuello de botella**: el tiempo restante es endpointing (0.6–0.7 s, inherente a no cortar pausas) + Ollama TTFT + Fish WS. El beneficio marginal no justifica la complejidad. Se conserva reconocimiento por turno con identidad única (M6-2 intacto).

## 6. Métricas E4 añadidas

- `metrics["stt_device"]`, `metrics["stt_model"]` — dispositivo/modelo resueltos.
- `last_stage_ms["stt"]` — ms de la última transcripción.
- Se conservan: `e2e_first_audio_ms`, `ttfa_ms`, `llm_ttft_ms`, `llm_tokens_per_s`, `fish_ws_*`, `stt_ms_total`.

## 7. Archivos modificados

| Archivo | Cambio |
|---|---|
| `backend/voice/stt/whisper.py` | `device="auto"`, `_ensure_cuda_dlls()`, `cuda_available()`, fallback CUDA→CPU, `status()` con device/compute_type resueltos |
| `backend/voice/vad/detector.py` | `silence_ms_long`, `long_speech_ms`, `max_segment_ms`, endpointing adaptativo, contador incremental de buffer |
| `backend/voice/manager.py` | `stt_device="auto"`, métricas `stt_device`/`stt_model`/`last_stage_ms["stt"]`, `stt_device` en `_PERSIST_KEYS` |
| `backend/api/main.py` | `JARVIS_STT_DEVICE` (default `auto`), `stt_device` en `VoiceConfigRequest` |
| `pyproject.toml` | `nvidia-cublas-cu12`, `nvidia-cudnn-cu12` (marker Windows) |
| `tests/test_stt_cuda.py` | **Nuevo** — 9 tests |

## 8. Pruebas y regresión

- `tests/test_stt_cuda.py`: **9/9** ✅ — VAD corto/largo/pausa/max_segment/ruido + resolución auto/cpu/cuda.
- Suite completa: **297 passed, 2 failed**:
  - `test_api.py::test_voice_config` — fallo ambiental preexistente (`wake_word`), ya documentado en E1/E2.
  - `test_conversational_suite.py::test_context_name` — el LLM (Ollama) respondió "Me llamo JARVIS" en vez de "Diego"; es variabilidad del modelo, **no** toca STT/VAD (E3 no modifica cerebro/memoria).
- E1/E2/M6-1/M6-2: sin cambios; tests de streaming/voz/ciclo siguen en verde.

## 9. Impacto en E1 y E2

Ninguno negativo: la cadena Mic→VAD→STT→memoria→Ollama stream→segmentador→**Fish WS**→FIFO→playback se conserva íntegra. STT más rápido adelanta el TTFT efectivo: el `e2e_first_audio_ms` mejora ~3–3.7 s por turno (lo que antes tardaba Whisper CPU ahora son ~0.3 s).

## 10. Confirmación Fish Audio

- Proveedor principal `fish`, `FishAudioWebSocketTTS` con `reference_id=21adf3cda02a4aa88dc593353cc9d715`, modelo `s2.1-pro-free`, `FISH_API_KEY` solo desde env.
- Reproducción incremental FIFO intacta. Piper/Edge siguen como fallback, sin promoción automática.
- **Ningún cambio de voz, identidad ni configuración de Fish.**

## 11. Limitaciones

- Benchmarks con audio **sintético** (edge-tts), no micrófono real: la voz real puede ser más ruidosa/bajita; el VAD ya compensa con `input_gain=8`. Validación física pendiente.
- Muestras insuficientes para P50/P90/P95 estadísticos (4 frases × 3 runs).
- `stt_device` persistido pero **cambiarlo en caliente no recarga el modelo** (efectivo tras reinicio).
- CUDA depende de los paquetes `nvidia-*-cu12` en `.venv`; si se recrea el venv hay que reinstalarlos (están en `pyproject.toml`).
- `small` en GPU comparte VRAM con otros procesos; si la GPU está saturada, el fallback CPU sigue disponible.

## 12. Reinicio y validación física

```powershell
# Reiniciar JARVIS (el STT se carga al iniciar la voz)
# Verificar:
GET /api/voice/status    # stt.device debe ser "cuda", compute_type "float16"
GET /api/voice/metrics   # stt_device, stt_model, last_stage_ms.stt
GET /api/voice/cycle     # stt_completed -> llm_ttft -> fish_ws_session -> playback_started
```

Validación física sugerida: 5–10 consultas reales (corta/media/larga + pausa natural + ruido) y comparar `e2e_first_audio_ms` antes/después; confirmar que pausas naturales no cortan y que el eco de Fish no dispara turnos.

**Me detengo aquí. No avancé a E5, M6-3 ni Fase 8. Esperando tu autorización.**
