# E5 Etapa 5A–5D — Informe: Auditoría de latencia y benchmark de proveedores

**Fecha:** 8 de noviembre de 2026
**Alcance:** auditoría, medición y propuesta. **No se implementó ninguna optimización ni se alteró la configuración de producción.**

---

## 1. Resumen ejecutivo

- **El cuello de botella principal NO es el LLM: es Fish Audio.** La síntesis WebSocket tarda **3.9–8.5 s** en entregar el primer audio de un fragmento (medido real, 3 fragmentos). El LLM (Ollama llama3.2) aporta TTFT de ~0.65–3 s en condiciones sanas.
- **Ollama es extremadamente sensible a la contención de GPU.** Durante el benchmark, un `llama-server` externo (LM Studio/llama.cpp, ~2 GB VRAM) más otros procesos llevaron la GPU al 98%: TTFT llegó a **24–49 s** y tokens/s cayó a ~9 (vs 60–90 sano). Con GPU libre, los números son los de la sección 4.
- **FCC + Gemini no pudo medirse: el servidor no está disponible** (`127.0.0.1:8082` rechaza conexiones, sin proceso escuchando). Benchmark de ese proveedor **detenido** según lo instruido; no se alteró su configuración.
- **El objetivo del 50% es alcanzable pero NO solo con Gemini.** Gemini recortaría ~0.5–1 s del TTFT; el ahorro grande está en Fish (parámetro `latency`, fragmento inicial más corto) y en endpointing/segmentador. Escenario conservador combinado: **~40–55%** de reducción del tiempo al primer audio, condicionado a validar Fish.

## 2. Arquitectura real del flujo (voz)

```
Mic → AudioManager (bloques 32 ms) → VAD (endpointing ~700 ms silencio)
  → segmento → FasterWhisper STT CUDA (~300–450 ms) → transcript
  → wake check (STANDBY) → LISTENING → _run_query_stream
      ├─ [hilo pump] ConversationManager.chat_stream:
      │    add_message + process_user_message (regex, ~ms)
      │    → get_history + _collect_memories + commitments_block (~ms)
      │    → build_messages → BrainManager.generate_stream (Ollama stream)
      │    → semantic_fragments (min 40 chars / cláusula ≥60)
      │    → eventos: mark memory_user_done → prompt_ready
      │               → llm_first_token → fragment → done
      └─ [hilo voz] _produce_ws: FishAudioWebSocketTTS.synthesize_stream
           (sesión WS abierta al inicio del turno, ~1 s handshake solapado)
           → text+flush por fragmento → chunks audio → FIFO → AudioManager.play
```

Marcas E4 existentes: `memory_user_done`, `prompt_ready`, `llm_first_token`, `llm_done`, `fragment_to_tts`, `first_audio_synthesized`, `playback_started`, `fish_ws_session`.

## 3. Tabla de latencias por etapa (medido)

| Etapa | Fuente | Valor |
|---|---|---|
| Fin de habla → segmento (endpointing) | VAD `silence_ms=700` | ~700 ms |
| STT (Whisper small CUDA fp16) | E3 informe + `last_stage_ms.stt` | ~300–450 ms |
| Memoria usuario + prompt (`memory_user_done`→`prompt_ready`) | benchmark `chat_stream` | **~1–5 ms** |
| LLM TTFT (Ollama, GPU sana) | benchmark limpio | **650–3 000 ms** (p50 ~1.1–2.3 s según escenario) |
| Primer fragmento semántico (tras TTFT) | benchmark | +150–600 ms |
| Fish WS: connect | `fish_ws_connect_ms` | ~0.9–1.0 s (solapado con TTFT) |
| **Fish WS: primer audio desde inicio de sesión** | medición real 3 fragmentos | **3 860 / 4 372 / 8 528 ms** |
| LLM total (respuesta completa) | benchmark | 1.1 s (brief) – 12.7 s (medium) sano; hasta 159 s bajo contención |
| Tokens/s Ollama | benchmark | 58–92 sano; ~9 bajo contención |

**Estimación e2e "fin de habla → primer audio audible" (GPU sana): ~4–7 s. Bajo contención GPU: 15–60 s+.**

Desglose del tiempo (condiciones sanas, respuesta media):
- Local (VAD+STT+memoria): ~1.1 s (18%)
- Red/LLM (TTFT+primer fragmento): ~2–3.5 s (35–50%)
- Red/TTS (Fish primer audio, solapado parcialmente): ~2–4 s (35–50%)
- Reproducción: tiempo real del audio (no latencia)

## 4. Resultados Ollama (llama3.2:latest, keep_alive 30m)

Benchmark real: `ConversationManager.chat_stream` + `MemoryRepository`/`MemoryService` reales sobre **copia temporal** de `data/jarvis.db` (contexto realista, sin contaminar producción). 5 escenarios × 5 runs (ronda 1) + 4 escenarios × 3 runs (ronda 2, GPU más libre). JSON completo: `data/e5_stage5a_bench_ollama.json`, `data/e5_stage5a_bench_ollama_clean.json`.

### Ronda limpia (GPU sin contención severa)

| Escenario | n | TTFT p50 (min–max) | Primer fragmento p50 | LLM total p50 | tok/s p50 | Total p50 |
|---|---|---|---|---|---|---|
| brief | 3 | 655 ms (652–3190) | 814 ms | 1 149 ms | 87 | 1 190 ms |
| technical | 3 | 1 145 ms | 1 490 ms | 7 678 ms | 75 | 7 680 ms |
| medium | 3 | 2 309 ms | 2 770 ms | 10 462 ms | 68 | 10 464 ms |
| multiturn | 6 | 4 664 ms | 5 918 ms | 7 392 ms | 22 | 7 399 ms |

### Ronda con contención (llama-server externo activo, GPU 98%)

| Escenario | n | TTFT p50 | tok/s p50 | LLM total p50 |
|---|---|---|---|---|
| brief | 5 | 623 ms | 83 | 1 097 ms |
| technical | 5 | 1 933 ms | 72 | 8 946 ms |
| medium | 5 | 4 119 ms | 62 | 11 565 ms |
| long | 5 | **35 439 ms** | **8.7** | **143 994 ms** |
| multiturn | 10 | **23 204 ms** | **9.2** | **25 986 ms** |

**Lectura**: la varianza es el problema. Mismo hardware, mismo modelo: TTFT de 0.6 s a 49 s según contención. El prompt crece con el historial (history_limit=20) pero la degradación principal fue contención externa, no tamaño de prompt.

## 5. FCC + Gemini

**No medible.** `http://127.0.0.1:8082` → conexión rechazada; sin proceso FCC ni listener en 8080–8083. `/v1/models` no respondió. Según lo instruido, el benchmark de este proveedor se detuvo sin insistir y sin tocar su configuración.

Lo que sí está preparado en el código: `OpenAICompatProvider` (`backend/brain/providers/openai_compat.py`) ya soporta cualquier endpoint compatible con OpenAI — FCC en `127.0.0.1:8082/v1` encajaría sin código nuevo (solo config). Gemini AI Studio directo también es compatible con esa clase.

**Para reintentar**: arrancar FCC, verificar `GET /v1/models`, y ejecutar el mismo script de benchmark apuntando `BrainConfig(provider="openai_compat", openai_base_url="http://127.0.0.1:8082/v1", openai_model=<descubierto>)`.

## 6. Comparación directa Ollama vs FCC+Gemini

No disponible (FCC caído). Referencia cualitativa: Gemini API típica TTFT ~300–800 ms y 100–200 tok/s → ahorraría ~0.5–2 s de TTFT y reduciría la generación total de respuestas largas ~3–5×. **Pero no mueve la aguja principal: Fish sigue tardando 3–8 s en el primer audio.**

## 7. Cuellos de botella identificados (ordenados por impacto en "primer audio")

1. **Fish Audio síntesis (~3–8 s por fragmento)** — `fish_ws.py`. Ni LLM ni STT son comparables. Posibles palancas: parámetro `latency` del request (hoy `"normal"`), `chunk_length=120`, fragmento inicial más corto, o evaluar si `flush` por fragmento penaliza.
2. **Contención de GPU** — procesos externos (`llama-server` ~2 GB, GPU 98%) degradan Ollama 5–10×. No es código JARVIS pero es la mayor fuente de varianza.
3. **Ollama TTFT (~0.65–3 s sano)** — prompt grande (system + identidad + compromisos + recuerdos + 20 mensajes historial). Crece con el historial.
4. **Segmentador `min_chars=40`** — el primer fragmento espera ≥40 chars + puntuación fuerte (o ≥60 + cláusula): +150–600 ms tras TTFT.
5. **Endpointing 700 ms** — espera de silencio fija antes de cerrar el segmento.
6. **STT ~300–450 ms** — ya optimizado en E3; residual.

Operaciones **no** críticas (descartadas como cuello): memoria/commitments/prompt (~ms), extracción regex (~ms), persistencia SQLite (~ms).

## 8. Propuestas priorizadas (5C + 5D)

| # | Propuesta | Archivo/función | Ahorro estimado (primer audio) | Riesgo | Cómo medir |
|---|---|---|---|---|---|
| P1 | **Experimentar `latency`/`chunk_length` de Fish WS** (`"balanced"`/bajo si existe, chunk_length menor) | `fish_ws.py` request | **1–3 s** (sin validar) | Cambia calidad/ritmo de voz; requiere prueba A/B con la misma `reference_id` | `fish_ws_first_audio_ms` en `cycle_log`, 10 turnos antes/después |
| P2 | **Fragmento inicial más corto**: `min_chars` 40→~20 solo para el PRIMER fragmento del turno | `segmenter.py` / `chat_stream` | ~0.2–0.5 s | Más llamadas TTS si abusa; limitar a 1er fragmento | `fragment_to_tts` ts + `first_audio_synthesized` |
| P3 | **Gemini vía FCC (experimental, manual)** | config `openai_compat` | ~0.5–2 s TTFT + generación larga 3–5× más rápida | FCC inestable; coste API; no toca Fish | mismo benchmark con ambos proveedores |
| P4 | **Endpointing adaptativo más agresivo** (700→500 ms base, solo si no corta habla) | `vad/detector.py`, `VoiceConfig.vad_silence_ms` | ~0.2 s | Cortar pausas naturales | tasa de segmentos truncados en uso real |
| P5 | **Recortar prompt para voz** (history_limit voz < texto, p.ej. 10) | `api/main.py` `_conversation` | ~0.1–0.5 s TTFT | Pierde contexto lejano en voz | TTFT con/sin, batería multiturno |
| P6 | **Paralelizar memoria+prompt con warmup LLM** — ya es ~ms; **no justifica** | — | ~0 | — | — |
| P7 | **Gestión de contención GPU** (cerrar llama-server externo, o `num_gpu`/affinity Ollama) | fuera del código | elimina colas de 10–45 s | — | `llm_ttft_ms` p95 |

## 9. Estimación de reducción total (5D)

**No sumar porcentajes de mejoras independientes.** Escenarios sobre el tiempo al primer audio (~5 s sano estimado: 1.1 local + 2.5 LLM + 3.5 Fish solapado ≈ ~5–6 s):

- **Conservador (P1 parcial + P2 + P4):** Fish −1.5 s, segmento −0.3 s, endpoint −0.2 s → **~−2 s ≈ 35–40%**. Supone que `latency` de Fish mejora sin degradar voz.
- **Con Gemini estable (P1+P2+P3+P4):** + TTFT −0.7 s y generación más rápida → **~−2.7 s ≈ 45–55%**.
- **Sin P1 (Fish no mejora):** aunque Gemini sea perfecto, el primer audio sigue dominado por Fish → **<20%**. **El 50% depende críticamente de P1.**

**Conclusión honesta**: con los datos actuales no se puede prometer 50% hasta validar P1 (Fish). Si Fish no cede, el techo con Gemini+segmentador+endpointing es ~20–30%.

## 10. Riesgos y dependencias

- **FCC**: servicio externo no controlado; si se cae, el fallback a Ollama debe seguir intacto (BrainManager ya encadena proveedores).
- **Fish `latency`**: puede alterar la calidad/latencia percibida de la voz; la `reference_id` y config deben permanecer intactas — solo el parámetro de request es candidato.
- **Contención GPU**: ajena al código; documentar como factor ambiental.
- **Gemini**: requiere API key/cuota; no introducir como dependencia obligatoria.

## 11. Pruebas realizadas

- Benchmark `chat_stream` real (Ollama + memoria real en copia de BD): 5 escenarios × 5 runs + 4 × 3 runs. JSON en `data/e5_stage5a_bench_ollama*.json`.
- Fish WS real: 3 fragmentos, `first_audio` 3.86/4.37/8.53 s, connect ~0.95–1.04 s.
- FCC: comprobación de disponibilidad/auth/modelos/streaming → **no disponible**, benchmark detenido.
- Regresión de código: **ningún archivo de producción modificado** (solo scripts temporales en `%TEMP%` y JSON de resultados en `data/`).

## 12. Archivos inspeccionados

`backend/voice/manager.py`, `backend/voice/wake/ack.py`, `backend/voice/tts/fish_ws.py`, `backend/voice/tts/fish.py`, `backend/voice/stt/whisper.py`, `backend/voice/vad/detector.py`, `backend/brain/manager.py`, `backend/brain/providers/ollama.py`, `backend/brain/providers/openai_compat.py`, `backend/brain/segmenter.py`, `backend/brain/context.py`, `backend/memory/conversation.py`, `backend/memory/service.py`, `backend/memory/repository.py`, `backend/api/main.py`, `backend/core/config.py`, informes E1–E4/E5 previos.

## 13. Confirmación

**No se alteró la configuración de producción**: Fish Audio intacto (proveedor, modelo, reference_id, WS, FIFO, fallback), STT/VAD/E3 intactos, wake word y E5-5E intactos, prompt/memoria intactos, modelo Ollama por defecto intacto, sin dependencias nuevas, sin API keys expuestas, sin cambios fuera del proyecto. Únicos artefactos: este informe y dos JSON de resultados en `data/`.

**Próximo paso recomendado**: (1) arrancar FCC y reintentar 5B; (2) experimento controlado P1 (Fish `latency`/`chunk_length`) — es la palanca con mayor impacto potencial.
