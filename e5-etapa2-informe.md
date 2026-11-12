# E5 Etapa 2 — History limit + benchmark de modelos: informe

Fecha: 2026-11-07. Continúa `e5-etapa1-informe.md`.

## A. History limit

### Implementación
- `backend/core/config.py`: `Settings.history_limit` ahora lee `JARVIS_HISTORY_LIMIT` (default **15**; rollback `=20`).
- Flujo ya existente, sin cambios: `Settings.history_limit` → `ConversationManager(history_limit=...)` → `get_history(limit=...)` → **solo el contexto del prompt**. La BD (`data/jarvis.db`) y el historial persistido no se tocan; el orden cronológico lo garantiza `get_history` (mensajes más recientes).
- No se eliminaron registros ni se alteró memoria/herramientas.

### Medición (real, llama3.2:3b, mismo prompt de sistema consolidado)

| Config | msgs historial | TTFT (3 runs, ms) | tokens/s |
|---|---|---|---|
| limit 20 | 20 | 1097*, 583, 692 | 79.1, 79.1, 75.6 |
| limit 15 | 15 | 678, 729, 638 | 77.5, 75.7, 70.4 |

\* incluye warmup de caché. **Diferencia de TTFT dentro del ruido** (~60–80 tokens de prompt ahorrados ≈ 20–40 ms estimados, no medible con 3 runs). El cambio es seguro y reduce marginalmente el prompt; el beneficio principal es acotar el contexto en conversaciones largas.

### Regresión de contexto
- Suite completa: **307 passed, 1 failed** (`test_api.py::test_voice_config`, ambiental preexistente de `wake_word`).
- `test_context_name`, `test_context_followup`, `test_memory_context`, `test_conversational_intent` en verde → continuidad conversacional y memoria preservadas con límite 15.

## B. Benchmark de modelos

### Estado real
`ollama list` muestra **un solo modelo instalado**: `llama3.2:latest` (2.0 GB, 3B). `llama3.1:8b` y `qwen2.5:7b` **no están instalados**.

Por restricción explícita ("no descargar modelos sin autorización"), **no se pudo ejecutar el benchmark comparativo**. No se modificó el modelo de producción.

### Datos disponibles (medidos, llama3.2:3b)
- TTFT caliente: ~590–740 ms; tokens/s: ~75; VRAM: 3.1 GB; RAM del proceso Ollama: dentro de los 16 GB del equipo sin presión.
- keep_alive=30m activo (Etapa 1): sin cold start en la ventana de benchmark.

### Estimaciones NO medidas (solo referencia, no benchmarks)
| Modelo | VRAM est. | tps est. | Comentario |
|---|---|---|---|
| llama3.1:8b | ~5 GB | ~35–50 | Mejor razonamiento; cabe en 8 GB junto a Whisper CUDA (~0.6 GB) |
| qwen2.5:7b-instruct | ~4.7 GB | ~40–55 | Fuerte en español/instrucciones; alternativa seria |

**Recomendación**: si se autoriza descargar, priorizar `qwen2.5:7b-instruct` o `llama3.1:8b` y repetir este benchmark con los mismos prompts. Hasta entonces, `llama3.2:3b` sigue siendo la opción correcta para el hardware.

## C. Restricciones respetadas
- Fish Audio/WS/FIFO/reproducción: **sin cambios** (tests `test_fish_ws` en verde).
- Whisper/STT/VAD/E3: sin cambios.
- Sin enrutamiento, sin cambio de personalidad ni memoria, sin descargas.

## D. Archivos modificados
- `backend/core/config.py` — `JARVIS_HISTORY_LIMIT` (único cambio de código).

## E. Limitaciones y siguiente paso
- Benchmark multi-modelo pendiente de autorización de descarga.
- TTFT no mejoró de forma medible con limit 15 (el prompt de sistema domina); el beneficio es acotación de contexto.
- **Siguiente paso recomendado (E5 Etapa 3, si se autoriza)**: descargar `qwen2.5:7b-instruct` y `llama3.1:8b`, benchmark real TTFT/tps/calidad con los mismos prompts, y decidir modelo por datos. Alternativa sin descargas: aceptar llama3.2:3b y cerrar E5.

**No avancé a Etapa 3 ni cambié el modelo de producción. Esperando autorización.**
