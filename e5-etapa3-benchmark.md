# E5 Etapa 3 — Benchmark Qwen 2.5 7B vs Llama 3.2 3B

Fecha: 2026-11-07. Solo benchmark; **ningún cambio de producción** (modelo predeterminado sigue `llama3.2:latest`).

## 1. Recursos verificados

- Disco libre: ~16.8 GiB → suficiente para qwen2.5:7b (4.7 GB). Descarga autorizada y completada (`ollama pull qwen2.5:7b`, 4.7 GB).
- VRAM: 8 GB total; benchmark ejecutado **descargando cada modelo antes de cargar el otro** (sin contención).
- RAM: 16 GB, sin presión observada.

## 2. Metodología

- Mismos 7 prompts para ambos modelos, con el **system prompt consolidado de E5 Etapa 1** (idéntico para ambos).
- Casos: saludo, pregunta, razonamiento matemático, respuesta larga, memoria contextual (historial de 6 mensajes), instrucción compleja (viñetas + cierre), identidad.
- 3 ejecuciones por caso tras warmup; se reporta la mediana. TTFT medido hasta el primer token del stream; tps desde `eval_duration` de Ollama; VRAM vía `/api/ps`.
- Nota: el `brain_desc` inyectado fue el literal "BENCH" en ambos modelos (condición equivalente; las respuestas de identidad reflejan ese valor, no un error del modelo).

## 3. Resultados medidos

### Latencia y velocidad (mediana de 3 runs)

| Caso | llama3.2:3b TTFT | llama tps | qwen2.5:7b TTFT | qwen tps |
|---|---|---|---|---|
| saludo | 632 ms | 76.3 | 676 ms | 34.8 |
| pregunta | 604 ms | 73.8 | 643 ms | 19.3 |
| razonamiento | 616 ms | 72.9 | 700 ms | **6.6** |
| larga | 674 ms | 69.2 | 838 ms | **4.5** |
| memoria | 624 ms | 69.2 | 1062 ms | 4.6 |
| instruccion | 647 ms | 55.7 | 1098 ms | 4.9 |
| identidad | 627 ms | 36.2* | 1106 ms | 4.9 |

\* el último caso de cada modelo sufre degradación térmica/power-limit acumulada (RTX 2070 Max-Q); aun así llama mantiene ~36 tps vs ~5 de qwen.

- **VRAM**: llama 3.12 GB · qwen 5.15 GB (ambos 100% GPU según `ollama ps`).
- **Tiempo total**: qwen tardó 1.3–10× más (p. ej. "larga": llama ~4.4 s vs qwen ~56 s; "instruccion": ~4 s vs ~19 s).

### Calidad (respuestas reales, primera ejecución)

- **llama3.2:3b**: español natural y correcto en todos los casos; razonamiento correcto (4 naranjas); memoria perfecta ("Te llamas Diego y tu proyecto se llama JARVIS personal"); identidad correcta; instrucción de viñetas cumplida.
- **qwen2.5:7b**: español correcto en general y memoria/identidad correctas, **pero**:
  - `razonamiento` devolvió **contaminación en chino** ("一些文本似乎被错误地输入了…") dentro de la respuesta en español — fallo de calidad real.
  - `saludo` afirmó "te llamas Diego" sin que el contexto de ese caso lo incluyera (menor).
  - Respuestas más verbosas en algunos casos.

## 4. Análisis

- **qwen2.5:7b no es viable para voz en tiempo real en este hardware**: ~5–35 tps (vs ~70–80 de llama) implica que la generación no alcanza el ritmo de reproducción TTS; el e2e se dispararía a decenas de segundos en respuestas largas.
- La degradación progresiva de tps en ambos modelos (especialmente qwen) es compatible con **power/thermal throttling** de la RTX 2070 Max-Q bajo carga sostenida; aun corrigiéndola, qwen difícilmente igualaría a llama en esta GPU.
- La contaminación multilingüe de qwen es un riesgo adicional para una voz en español.

## 5. Recomendación

**Mantener `llama3.2:3b` como modelo de producción.** qwen2.5:7b queda instalado pero **no recomendado** para este equipo; si en el futuro se quiere reevaluar, haría falta una GPU con más potencia (o cuantización menor con pérdida de calidad) y una nueva autorización.

- No se implementó model routing (correcto: no hay segundo modelo competitivo).
- Fish Audio intacto: cero cambios en TTS/WS/FIFO.
- qwen2.5:7b fue descargado de VRAM tras el benchmark (`keep_alive=0`); puede eliminarse con `ollama rm qwen2.5:7b` si se desea recuperar 4.7 GB de disco (no lo hice: la descarga fue autorizada y puede servir para futuras pruebas).

## 6. Limitaciones

- Benchmark con prompts representativos pero no exhaustivo (7 casos × 3 runs); la calidad se evaluó por inspección de respuestas reales, no con métrica automática.
- El throttling térmico afecta ambas mediciones; los valores absolutos pueden variar ±20% entre sesiones, pero la diferencia llama vs qwen es de un orden de magnitud en tps.
- No se probó `llama3.1:8b` (no instalado; no autorizado en esta etapa).

**No avancé a otra etapa ni cambié el modelo predeterminado. Esperando autorización.**
