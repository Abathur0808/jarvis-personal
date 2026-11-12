# E5 — Auditoría de latencia e inteligencia del cerebro

**Tipo**: diagnóstico y medición. **No se implementó ningún cambio.**
Fecha: 2026-11-07. Hardware: i7 10ª gen, 16 GB RAM, RTX 2070 Max-Q 8 GB, Windows 11, Python 3.11.9.

## 1. Arquitectura actual y recorrido de una solicitud

```
Voz: segmento VAD → STT (faster-whisper small/CUDA ~0.3s)
  → VoiceManager._run_query_stream
  → ConversationManager.chat_stream(user_id, text)
       1. memory.add_message(user)          ~0.3 ms
       2. memory_service.process_user_message (regex, síncrono) ~ms
       3. get_history(20) + _collect_memories (SQLite FTS/kv)  <1 ms
       4. build_messages + identity_block   ~0 ms (string concat)
       5. brain.generate_stream → OllamaProvider.generate_stream
            POST /api/chat stream:true, num_predict=1024
       6. semantic_fragments → fragmentos → Fish WS → FIFO → playback
       7. add_message(assistant) + extract_with_llm (post-turno, no bloquea voz)
```

Punto de entrada no-voz: `POST /api/chat` → mismo `chat()`/`chat_stream`.

## 2. Mediciones reales y metodología

Metodología: script directo contra `http://localhost:11434/api/chat` con `stream:true`, payload idéntico al que construye `build_messages` (system = identity_block + DEFAULT_SYSTEM_PROMPT + recuerdos; historial sintético realista de 10 pares). 3 ejecuciones por escenario, se reportan las 3 (no solo la mejor). VRAM vía `/api/ps`. Memoria medida sobre la BD real `data/jarvis.db` (solo lectura, 50 iteraciones).

### Ollama (modelo actual: `llama3.2:latest`, 3B, 100% GPU, ctx 8192)

| Escenario | TTFT (ms) | tokens/s | prompt_tokens | eval_tokens |
|---|---|---|---|---|
| Contexto completo / saludo | 1857*, 641, 741 | 79.5, 81.9, 82.8 | 1167 | 14 |
| Contexto completo / pregunta | 617, 620, 590 | 62.3, 76.6, 79.1 | 1172 | 27 |
| Contexto completo / razonamiento | 582, 608, 619 | 74.0, 75.3, 75.7 | 1191 | 73 |
| Contexto completo / larga | 696, 548, 647 | 73.5, 74.4, 73.5 | 1176 | 206 |
| Smalltalk (historial 2, sin recuerdos) | 678, 552, 572 | 64.3, 73.9, 76.0 | 845 | 17 |
| Mínimo (sin historial ni recuerdos) | 561, 567, 569 | 64.9, 76.1, 80.4 | 776 | 19 |

\* primera llamada tras arranque en frío (incluye carga del modelo en GPU).

- **TTFT en caliente: ~550–750 ms** (mediana ~600 ms).
- **Velocidad de generación: ~75 tokens/s** (rango 62–83).
- **VRAM del modelo: 3.1 GB** (100% GPU según `ollama ps`).
- **Prompt típico: ~1170 tokens** con contexto completo; ~776 mínimo. El system prompt solo pesa ~700 tokens (identity 697 chars + DEFAULT_SYSTEM_PROMPT 2158 chars + recuerdos).

### Contexto y memoria (medido, BD real)

| Operación | p50 | p95 |
|---|---|---|
| `get_history` (20 msgs) | 0.26 ms | 0.35 ms |
| `search_messages` (FTS) | 0.03 ms | 0.05 ms |
| `list_memories` + `recall` | <0.02 ms | 0.07 ms |

**Conclusión: la etapa contexto/memoria/prompt cuesta <1 ms. No es cuello de botella.**

### Presupuesto de latencia por turno de voz (estado actual, estimado con mediciones reales)

| Etapa | Tiempo |
|---|---|
| Endpointing VAD | 600–700 ms (silencio requerido) |
| STT faster-whisper small/CUDA | ~300–450 ms |
| Contexto+memoria+prompt | <1 ms |
| **Ollama TTFT** | **~600 ms** |
| Fish WS connect (solapado con TTFT) | ~900 ms, oculto |
| Fish WS primer audio tras 1er fragmento | ~2.5–3.5 s desde inicio del turno LLM |
| **e2e primer audio (desde fin de habla)** | **~4.5–6 s** (STT+endpointing+TTFT+segmentación+Fish) |

## 3. Cuellos de botella identificados (con evidencia)

1. **Ollama TTFT ~600 ms** — es el mayor componente "computacional" tras el endpointing. Causas: evaluación del prompt (~1170 tokens) + scheduling HTTP + primer token. No hay bloqueo ni llamada redundante en el código: el camino es directo.
2. **Cold start del modelo** — `ollama ps` muestra `UNTIL 3 minutes`: sin `keep_alive`, tras ~3 min de inactividad el modelo se descarga y la siguiente consulta paga recarga completa (~2–5 s, observado 1857 ms TTFT en frío). **Impacto real en uso esporádico por voz.**
3. **Endpointing 600–700 ms** — inherente a no cortar pausas; ya optimizado en E3 (adaptativo). No reducible sin riesgo.
4. **Prompt tokens (~1170)** — el system prompt es verboso (~700 tokens fijos). Recortarlo ahorraría ~50–150 ms de TTFT estimados, a costa de personalidad/guardarraíles. Impacto modesto.
5. **NO hay** llamadas redundantes, esperas innecesarias ni procesamiento duplicado en el camino caliente. `extract_with_llm` de memoria corre post-turno sin bloquear la voz. El fallback de proveedores solo actúa ante error.

## 4. ¿Es adecuado el modelo actual para el hardware?

`llama3.2:3b` en GPU al 100% con ~75 tps y TTFT ~600 ms es **adecuado**: la GPU no está saturada (3.1/8 GB VRAM), queda margen para un modelo mayor. El límite práctico es la calidad en razonamiento y español, no la velocidad.

## 5. Comparación de alternativas

*(Estimaciones marcadas como tales; ninguna descargada ni probada — solo modelos disponibles en Ollama library compatibles con 8 GB VRAM.)*

| Opción | VRAM est. | tps est. | TTFT est. | Calidad | Veredicto |
|---|---|---|---|---|---|
| **A. Mantener llama3.2:3b + keep_alive + prompt trim** | 3.1 GB | ~75 | ~500–600 ms | actual | **Recomendada (etapa 1)** |
| B. `llama3.2:1b` | ~1.3 GB | ~120–150 (est.) | ~350–450 ms (est.) | menor, peor razonamiento/español | Solo si TTFT crítico; riesgo de calidad |
| C. `llama3.1:8b` / `qwen2.5:7b-instruct` | ~4.9–5.5 GB | ~35–50 (est.) | ~700–900 ms (est.) | mejor razonamiento | Posible etapa 2 si se prioriza calidad; cabe en VRAM |
| D. Enrutamiento por complejidad (3b simple / 8b complejo) | 3.1+5 GB (no simultáneos si keep_alive selectivo) | variable | +clasificador ~50–150 ms | mejor en ambos ejes | Etapa 3, más complejo; requiere clasificador fiable |
| E. Reducir `num_ctx` 8192→4096 | menor KV cache | similar | ~igual o mejor | sin cambio práctico (prompts <2k tokens) | Micro-optimizacion opcional |

## 6. Recomendación técnica priorizada

1. **`keep_alive` en las llamadas a Ollama** (mayor impacto, riesgo mínimo): enviar `"keep_alive": "30m"` (o `-1`) en `/api/chat` para que el modelo no se descargue a los 3 min. Elimina el cold start de ~2–5 s en consultas esporádicas. Alternativa: `OLLAMA_KEEP_ALIVE` env en el servidor Ollama.
2. **Recorte moderado del system prompt**: las instrucciones de identidad/nombres están duplicadas entre `identity_block` y `DEFAULT_SYSTEM_PROMPT` (ambas explican la distinción usuario/JARVIS). Consolidar ~200–400 tokens sin perder guardarraíles → −50–150 ms TTFT estimados.
3. **`history_limit` 20→12–15**: el historial aporta ~400 tokens; recortar a 12 ahorra ~100–150 tokens de prompt (~30–60 ms). Evaluar impacto en memoria conversacional antes de aplicar.
4. **Evaluar `llama3.1:8b` o `qwen2.5:7b`** solo si la calidad de respuesta es prioritaria sobre ~200–300 ms extra de TTFT; cabe en los 8 GB de VRAM.
5. **NO recomendado ahora**: cambiar a 1b (pierde calidad), enrutamiento multi-modelo (complejidad sin beneficio claro a este volumen de uso), ni tocar Fish Audio/E1/E2/E3.

## 7. Riesgos y posibles regresiones

- `keep_alive=-1` mantiene ~3.1 GB VRAM ocupados permanentemente → puede molestar a otros usos de la GPU (juegos, otras apps). Mitigar con `"30m"` en vez de infinito.
- Recortar el system prompt puede degradar guardarraíles de identidad (tests `test_conversational_suite` cubren esto — usar como red de seguridad).
- Reducir historial puede empeorar seguimiento de contexto largo (hay tests de contexto).
- Modelo 8b: +VRAM compite con faster-whisper CUDA (~600 MB) y Fish WS no usa GPU; holgado, pero verificar en uso real.

## 8. Plan de implementación por etapas (propuesta, NO ejecutada)

- **Etapa 1** (bajo riesgo): `keep_alive` en `OllamaProvider.generate`/`generate_stream` + consolidación del system prompt. Tests: suite conversacional + medición TTFT antes/después.
- **Etapa 2** (opcional): `history_limit` configurable por env, default 15. Test de contexto.
- **Etapa 3** (evaluación): benchmark comparativo llama3.2:3b vs llama3.1:8b/qwen2.5:7b con las mismas 10 consultas; decidir por calidad+latencia.
- **Etapa 4** (solo si etapa 3 lo justifica): enrutamiento simple por longitud/complejidad del mensaje.

## 9. Pruebas de aceptación propuestas

- TTFT p50 en caliente ≤ 500 ms tras etapa 1 (medido con el mismo método: 3+ consultas reales).
- Cold start eliminado: consulta tras 10 min de inactividad con TTFT < 1 s (keep_alive).
- Suite `test_conversational_suite` + `test_memory_context` en verde (identidad, contexto, memoria).
- `e2e_first_audio_ms` mediana mejora ≥ 15% en turno de voz real.
- VRAM total < 6 GB en régimen (3b + whisper CUDA).

## 10. Distinción de evidencias

- **Medido real**: TTFT, tokens/s, prompt_tokens, VRAM, tiempos de memoria SQLite, arquitectura del código.
- **Estimado**: presupuesto e2e por turno (suma de componentes medidos), impacto de recortes de prompt/historial.
- **Sintético**: el historial de benchmark es representativo pero no es la BD real del usuario; los tokens/s de modelos no instalados son estimaciones de librería, no mediciones.

**No implementé ninguna modificación. Recomiendo autorizar la Etapa 1 (keep_alive + consolidación de prompt) como primer paso de E5.**
