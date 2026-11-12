# E5 Etapa 1 — Optimización segura: informe

Fecha: 2026-11-07. Basado en `e5-auditoria-cerebro.md`. Solo los dos cambios autorizados.

## 1. Archivos modificados

| Archivo | Cambio |
|---|---|
| `backend/core/config.py` | `BrainConfig.ollama_keep_alive="30m"` + env `JARVIS_OLLAMA_KEEP_ALIVE` |
| `backend/brain/providers/ollama.py` | `keep_alive` en `__init__` y en ambos payloads (`generate` y `generate_stream`) |
| `backend/brain/manager.py` | `BrainManager` pasa `config.ollama_keep_alive` al provider |
| `backend/brain/context.py` | `identity_block` consolidado (solo hechos dinámicos) + rasgos de personalidad en `DEFAULT_SYSTEM_PROMPT` |
| `tests/test_e5_stage1.py` | **Nuevo** — 10 tests |

## 2. Cambios concretos

### keep_alive
- `OllamaProvider(..., keep_alive="30m")` envía `"keep_alive": "30m"` en `/api/chat` tanto con `stream:false` (generate) como `stream:true` (generate_stream). Punto central único; sin duplicar configuración (una sola fuente: `BrainConfig`).
- Verificado en vivo: `GET /api/ps` muestra `expires_at` ~30 min en el futuro tras una consulta (antes: ~3 min).

### Prompt consolidado
- **Antes**: `identity_block` (~697 chars) duplicaba reglas ya presentes en `DEFAULT_SYSTEM_PROMPT` (nombre JARVIS, distinción usuario/asistente, honestidad, memoria).
- **Ahora**: `DEFAULT_SYSTEM_PROMPT` es la **única fuente de verdad** de reglas de identidad/persona (intocable por tests); `identity_block` solo aporta **hechos dinámicos**: creador Diego, proyecto, `brain_desc` real, capacidades implementadas.
- Se añadieron los rasgos exigidos que faltaban: **humor británico sutil, proactiva, permisos/autorizaciones** (una frase, ~200 chars).
- Tamaño system total: ~2855 → ~2750 chars (−~100 chars netos tras añadir rasgos; la ganancia real es de claridad, no de tamaño — el TTFT lo domina la evaluación del prompt completo).

## 3. Pruebas

- `tests/test_e5_stage1.py`: **10/10** ✅ — keep_alive en generate/stream/default/config, identity_block sin reglas duplicadas, DEFAULT_SYSTEM_PROMPT conserva todas las reglas exigidas + rasgos nuevos, prompt consolidado <3200 chars, build_messages intacto.
- Regresión dirigida: `test_identity`, `test_ollama_empty`, `test_conversational_suite`, `test_memory_context`, `test_llm_streaming`, `test_fish_ws` → **68 passed, 1 failed**.
  - `test_conversational_suite.py::test_context_name` falló una vez ("Me llamo JARVIS" en vez de "Diego") y **pasó al reintentar** — flaky del LLM ya documentado en E3, no regresión (las reglas de nombre están intactas en DEFAULT_SYSTEM_PROMPT).

## 4. Latencias (medición real, mismo método que la auditoría)

| Métrica | Antes (auditoría) | Después Etapa 1 |
|---|---|---|
| TTFT caliente (stream) | ~550–750 ms | **~592–736 ms** (4 runs: 1024*, 603, 736, 592) |
| tokens/s | ~75 | ~75 (74.5–77.3) |
| Cold start tras inactividad | ~2–5 s (modelo descargado a los ~3 min) | **eliminado** (keep_alive 30m; expires_at verificado) |
| VRAM | 3.1 GB | 3.1 GB (sin cambio) |

\* run0 incluye warmup de caché de prompt tras el cambio de system.

**Conclusión**: TTFT en caliente sin regresión; la mejora real es la **eliminación del cold start** en consultas esporádicas (el escenario típico de uso por voz).

## 5. Fish Audio — confirmación de integridad

- **Cero cambios** en `backend/voice/tts/fish_ws.py`, `fish.py`, `fallback.py`, `manager.py` (sección TTS), `main.py` (wiring Fish).
- `reference_id`, modelo `s2.1-pro-free`, `FISH_API_KEY`, WS, FIFO y reproducción intactos. Tests `test_fish_ws.py` en verde.

## 6. Problemas detectados y limitaciones

- `test_context_name` es inherentemente flaky (depende del muestreo del LLM); no introducido por E5.
- keep_alive `30m` mantiene 3.1 GB VRAM ocupados hasta 30 min tras la última consulta — aceptable en este equipo (8 GB), configurable vía `JARVIS_OLLAMA_KEEP_ALIVE`.
- La consolidación del prompt no reduce TTFT de forma medible (el prompt sigue ~700 tokens de sistema); su valor es mantenibilidad y rasgos de personalidad explícitos.
- No se tocó `history_limit`, modelo, STT, VAD ni E3, según lo autorizado.

## 7. Resultado final y recomendación para Etapa 2

Etapa 1 completada y verificada. El cold start —el mayor costo evitable identificado en la auditoría— queda eliminado.

**Recomendación Etapa 2** (según auditoría):
1. `history_limit` 20→12–15 configurable por env (−30–60 ms TTFT estimados) con validación del test de contexto.
2. Benchmark comparativo llama3.2:3b vs llama3.1:8b/qwen2.5:7b antes de decidir modelo.
3. Mantener enrutamiento multi-modelo como última opción.

**No avancé a Etapa 2 ni a ninguna otra fase. Esperando autorización.**
