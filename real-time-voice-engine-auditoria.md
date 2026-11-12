# Auditoría — Real-Time Voice Engine (JARVIS PERSONAL)

**Alcance**: auditoría y propuesta técnica. **No se modificó código de producción** (solo scripts de benchmark en `%TEMP%`). Sin dependencias nuevas, sin cambios estructurales, sin avanzar a M6-3.

**Hardware**: Windows 11, i7 10ª gen, 16 GB RAM, RTX 2070 Max-Q 8 GB.

---

## 1. Diagnóstico medido

### 1.1 Benchmarks ejecutados (reales, en este equipo)

**Ollama `llama3.2:latest`** (GPU CUDA confirmada: 2213 MiB VRAM durante generación):

| Consulta | TTFT (stream) | Total stream | Total no-stream | Tokens/s aprox. |
|---|---|---|---|---|
| Cortas (n=16) | P50 616 ms · P90 659 ms | P50 872 ms · P90 1194 ms | P50 838 ms | ~80 |
| Medias (n=9) | P50 648 ms · P90 720 ms | P50 1760 ms · P90 2100 ms | P50 1717 ms | ~66 |
| Largas (n=6) | P50 689 ms · P90 854 ms | **P50 8864 ms · P90 24463 ms · max 60099 ms** | P50 9487 ms · max 29458 ms | ~20 |

**Fish Audio** (síntesis HTTP por frase, modelo `s2.1-pro-free`):

| Longitud | Media | P50 | P90 | Rango |
|---|---|---|---|---|
| Corta (15 chars) | 1521 ms | 1559 ms | 1628 ms | 1376–1628 ms |
| Media (69 chars) | 3220 ms | 3221 ms | 3265 ms | 3173–3265 ms |
| Larga (197 chars) | 7335 ms | 7051 ms | 8282 ms | 6671–8282 ms |

**Whisper STT** (`small`, CPU int8, audio real generado con Edge TTS):

| Frase | Latencia |
|---|---|
| Corta (~3 s audio) | 3740 ms |
| Media (~4 s audio) | 3266 ms |
| Larga (~5 s audio) | 3782 ms |

Carga del modelo STT (una vez): ~5.7 s (fuera del turno).

### 1.2 Latencias del pipeline actual (fin de habla → primer audio)

| Etapa | Latencia medida/estimada | Fuente |
|---|---|---|
| 1. Fin de voz (endpointing VAD) | **~700 ms** fijos (`vad_silence_ms`) | config + VAD |
| 2. Captura/preparación | despreciable (segmento ya en RAM) | código |
| 3. Whisper STT | **~3300–3800 ms** | benchmark |
| 4. Memoria (historial + FTS) | ~10–50 ms (SQLite local) | inspección |
| 5. Prompt + identidad | despreciable | inspección |
| 6. Ollama TTFT | ~650 ms (pero **no se usa**: `stream:false`) | benchmark |
| 7. Ollama generación **completa** | 0.9 s cortas · 1.8 s medias · **9–60 s largas** | benchmark |
| 8. Primer texto al TTS | = fin del paso 7 (se espera la respuesta entera) | `ollama.py:70` |
| 9–10. Fish: conexión + primer audio | ~1500–3200 ms por frase (HTTP completo por chunk) | benchmark |
| 11. Inicio de reproducción | inmediato tras primer chunk (M6-1 solapa) | código |
| 12. Total hasta completar | LLM total + suma de síntesis por chunk | — |

**Estimación fin-de-habla → primer audio (consulta típica):**
`0.7 + 3.5 + 0.05 + LLM_total + ~2.0` ≈ **6.5–9 s** para respuestas cortas/medias; **15 s+** cuando el LLM genera respuestas largas (P50 largo ≈ 8.9 s solo de LLM, antes de que Fish empiece).

**Esto explica los ~15 s observados**: no es un fallo, es la suma de STT en CPU + LLM bloqueante + Fish por frases.

---

## 2. Cuellos de botella ordenados por impacto

1. **LLM bloqueante (`stream: false`)** — `backend/brain/providers/ollama.py:70`. JARVIS espera la respuesta **completa** antes de hablar. En respuestas largas son 9–60 s de silencio total. **Impacto: crítico.**
2. **STT en CPU (~3.5 s)** — `FasterWhisperSTT(device="cpu", compute_type="int8")`. La RTX 2070 está ociosa para STT (solo Ollama la usa). **Impacto: alto.**
3. **Fish Audio por HTTP por frase** — una petición completa por chunk de ≤180 chars; TTFA 1.5–3.2 s y chunks largos hasta 7.3 s. Sin streaming incremental ni reutilización de conexión. **Impacto: alto.**
4. **Endpointing fijo de 700 ms** — `vad_silence_ms`. Aporta latencia fija a cada turno; optimizable con endpointing adaptativo. **Impacto: medio.**
5. **Segmentación TTS por tamaño (≤180 chars)** — un chunk de 197 chars tarda 7.3 s en sintetizarse; aunque se solapa con la reproducción, el primer chunk grande retrasa el arranque. **Impacto: medio.**
6. Memoria/prompt — despreciables (~50 ms). **Sin acción.**

---

## 3. Arquitectura actual vs propuesta

### Actual (turno bloqueante por etapas)

```
VAD(700ms) → segmento → Whisper CPU(3.5s) → memoria+prompt →
Ollama stream:false (respuesta COMPLETA) → split_for_tts(≤180ch) →
por cada chunk: HTTP POST Fish (respuesta completa) → play (solapa sig. síntesis)
```

### Propuesta (pipeline concurrente con streaming real)

```
VAD adaptativo → segmento → Whisper (GPU o small-int8 optimizado) →
memoria+prompt → Ollama stream:true (TTFT ~0.65s) →
segmentador semántico incremental (oración/cláusula segura) →
Fish WebSocket persistente (texto incremental → audio incremental) →
reproducción progresiva con buffer adaptativo
```

Cada turno mantiene ciclo de vida único y cancelable (M6-2 intacto): un `turn_id` coordina cancelación desde barge-in/timeout hasta el último chunk de audio.

---

## 4. Comparación de tecnologías y alternativas

### 4.1 Fish Audio — streaming real (Fase 2)

**Confirmado en documentación oficial** (`docs.fish.audio`):

- Endpoint: `wss://api.fish.audio/v1/tts/live` (WebSocket persistente, bidireccional).
- Serialización: **MessagePack** (eventos `start`/`text`/`flush`/`stop` → `audio`/`finish`).
- Cabecera `model`: admite `s2.1-pro-free` (tier actual) y `s2.1-pro` (pago).
- Parámetro `latency`: `normal`/`balanced` (explorar `low`/`balanced` con validación de calidad).
- `flush` fuerza síntesis inmediata del buffer → control de TTFA.
- Autenticación: `Authorization: Bearer` (misma `FISH_API_KEY`, sin exponerla).
- Reconexión: el protocolo cierra tras `finish`; se implementa reconexión con backoff y fallback a HTTP.

**Alternativa sin dependencias nuevas**: el endpoint HTTP `POST /v1/tts` admite streaming chunked (httpx ya instalado) — reduce TTFA sin WebSocket, pero sigue siendo una petición por frase. **Recomendación**: WebSocket con MessagePack; `websockets` ya está instalado, pero **`msgpack`/`ormsgpack` NO lo están** → se requiere autorización para instalar `msgpack` (ligero, puro Python) **o** implementar un encoder MessagePack mínimo propio para los 4 eventos (sin dependencias, ~80 líneas, testeable). Decisión pendiente del usuario.

### 4.2 LLM streaming (Fase 3)

- Ollama `/api/chat` con `stream: true` ya probado: **TTFT ~650 ms** estable.
- Cambio requerido: `OllamaProvider.generate` → generador async de tokens; `BrainManager` → `generate_stream`; `ConversationManager.chat` → devolver stream en lugar de string completo.
- **Segmentador semántico incremental**: acumular tokens y emitir un fragmento cuando hay un límite natural seguro (`.`, `?`, `!`, `;`, `:` + espacio, o coma con cláusula completa ≥N chars). Reglas: no cortar en números/nombres propios a mitad (heurística: no emitir si el fragmento termina en dígito o token sin espacio final), mantener prosodia (no resetear el WS por frase: enviar `text` incremental al mismo socket).
- **Speak-while-thinking**: el primer fragmento seguro (~1 oración) llega ~0.7–1.5 s tras TTFT → primer audio potencial ~2–3 s total.
- Riesgo de contradicción: mitigado porque el LLM genera una sola respuesta; el segmentador solo decide **cuándo** hablar, no **qué**.

### 4.3 STT (Fase 4)

- **Opción A (recomendada)**: `device="cuda"`, `compute_type="float16"`/`int8_float16` en Faster-Whisper → esperado <1 s por segmento en RTX 2070. Requiere `ctranslate2` con CUDA (verificar compatibilidad; faster-whisper ya instalado, el backend CUDA puede requerir DLLs de cuBLAS/cuDNN — **verificar antes de prometer**).
- **Opción B (sin GPU)**: `model_size="base"` o `tiny` en CPU → ~1–1.5 s, con leve pérdida de precisión en español. Configurable sin código nuevo (parámetro existente).
- **Endpointing adaptativo**: `vad_silence_ms` 700 → 500–600 ms con confirmación de que no corta frases (testeable con tus audios reales). Mantener anti-eco M6-2 intacto.
- Sin `webrtcvad`/`noisereduce` (no instalados, no necesarios por ahora).

### 4.4 Modelos LLM (Fase 5 — solo evaluación, sin cambio automático)

| Modelo | Params | VRAM Q4 aprox. | Velocidad esperada en RTX 2070 | Comentario |
|---|---|---|---|---|
| `llama3.2:latest` (actual) | 3B | ~2 GB | ~20–80 tok/s medido | Base sólida, ya en GPU |
| `llama3.2:1b` | 1B | ~1.3 GB | 2–3× más rápido | Candidato **fast-path** para chat simple |
| `qwen2.5:3b` | 3B | ~2 GB | similar | Mejor multilingüe/español en benchmarks públicos |
| `phi3.5-mini` / `gemma2:2b` | 3.8B/2B | ~2.5/1.5 GB | similar–mejor | Alternativas a evaluar |
| `llama3.1:8b` Q4 | 8B | ~4.7 GB | cabe en 8 GB | Candidato **reasoning-path** para tareas complejas |

**Arquitectura propuesta de enrutamiento** (Fase 5, sin implementar aún): clasificador ligero por longitud/complejidad del transcript → `fast` (1B–3B) para conversación, `reasoning` (7–8B) para análisis/tareas. El `BrainManager` ya tiene cadena de proveedores; se añadiría selección por perfil, no reemplazo.

---

## 5. Plan de implementación por etapas (propuesta, NO ejecutado)

| Etapa | Contenido | Dependencias nuevas | Riesgo |
|---|---|---|---|
| **E1** | LLM streaming: `OllamaProvider.generate_stream` + `BrainManager` + `ConversationManager` devuelven stream; TTS consume fragmentos semánticos | Ninguna | Medio (toca cerebro; tests existentes deben pasar) |
| **E2** | Fish Audio streaming: WebSocket `wss://api.fish.audio/v1/tts/live` con `s2.1-pro-free`, `latency:"balanced"`, `flush` por fragmento; fallback HTTP actual | `msgpack` **o** encoder propio | Medio (protocolo nuevo; fallback explícito) |
| **E3** | STT: evaluar CUDA en Faster-Whisper; si no, `base` en CPU; endpointing 700→550 ms configurable | Posible `nvidia-cublas`/`cudnn` (verificar) | Bajo |
| **E4** | Métricas por turno: TTFT LLM, TTFA Fish, end-of-speech, end-to-end first-audio, P50/P90/P95 en `cycle_log`/`last_stage_ms` | Ninguna | Bajo |
| **E5** | Evaluación de modelos (descargas manuales del usuario) + enrutamiento fast/reasoning | Modelos Ollama (~2–5 GB c/u) | Bajo (opt-in) |

Orden sugerido: **E4 (instrumentación) → E1 (LLM streaming) → E2 (Fish WS) → E3 (STT) → E5 (modelos)**. E1+E2 son los de mayor impacto conjunto.

---

## 6. Riesgos y compatibilidad

- **MessagePack**: si no se autoriza `msgpack`, el encoder propio debe cubrir solo `str`/`bin`/`map`/`array`/`int` — factible y testeable, pero es código nuevo que mantener.
- **CUDA en Faster-Whisper**: requiere cuBLAS/cuDNN compatibles; si falla, Opción B (base CPU) sigue dando ~2× mejora.
- **Calidad de voz con `latency:"balanced"/"low"`**: validar físicamente que no degrade la voz de referencia antes de fijarlo.
- **Streaming LLM + personalidad**: el system prompt y la identidad no cambian; el segmentador no altera el texto, solo el momento de hablar.
- **M6-1/M6-2**: se conservan (segmentación, FIFO, cancelación, turnos, eco, barge-in opt-in). El streaming se integra como nueva fuente de fragmentos, no como reemplazo.
- **Sin duplicación de audio**: un solo turno, un solo socket WS, un solo productor→consumidor (misma disciplina FIFO actual).

---

## 7. Benchmarks iniciales (resumen)

| Métrica | Valor actual |
|---|---|
| End-of-speech latency | ~700 ms (fijo) |
| STT | ~3.3–3.8 s (CPU small int8) |
| Ollama TTFT | ~650 ms (disponible, no usado) |
| Ollama total | 0.9 s / 1.8 s / 9–60 s (corta/media/larga) |
| Fish TTFA por frase | ~1.5 s / ~3.2 s / ~7.3 s (corta/media/larga) |
| **Fin-de-habla → primer audio (estimado)** | **~6.5–9 s típico · 15 s+ en respuestas largas** |

Muestras: Ollama n=31 consultas (16+9+6), Fish n=9 síntesis, STT n=3 frases reales. **No son 20 turnos conversacionales completos** (requerirían micrófono/altavoces físicos); son benchmarks por componente, comparables y repetibles.

---

## 8. Objetivos cuantificables (a medir tras E1+E2+E3)

| Métrica | Actual (estimado) | Objetivo |
|---|---|---|
| Fin-de-habla → primer audio (mediana) | ~7 s | **1–2 s** |
| P90 consultas sencillas | ~9–15 s | **< 3 s** |
| Ollama TTFT usado en pipeline | no aplica (stream:false) | ~0.65 s |
| Fish TTFA primer fragmento | ~1.5–3.2 s | **< 1 s** (WS + flush) |
| STT | ~3.5 s | **< 1 s** (CUDA) o ~1.5 s (base CPU) |
| Pausas artificiales en streaming | sí (por frase HTTP) | perceptiblemente continuas |
| Duplicación/eco | no (M6-2) | se mantiene |

**Estado**: auditoría entregada. **No se inició ninguna reescritura ni cambio estructural. Esperando tu autorización para E1 (y decisión sobre `msgpack` vs encoder propio para E2).**
