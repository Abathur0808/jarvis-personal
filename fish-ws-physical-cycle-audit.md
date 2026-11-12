# Auditoría: respuesta incompleta tras corrección de progreso

**Fecha:** 8 de noviembre de 2026 · **Modalidad:** solo lectura · **Sin implementación**

---

## 1. Identificador del último ciclo

Ciclo `vc*` con `voice_cycle_completed` en `ts=1794177401.25` (49.4 s total), pregunta: «JARVIS, explícame cuáles son tus capacidades actuales, qué puedes hacer por mí, cómo funciona tu memoria y qué tareas todavía no tienes implementadas…».

## 2. Cronología completa

| t (s) | Evento | Detalle |
|---|---|---|
| 351.82 | `cycle_started`, `stt_started` | pregunta larga |
| 355.21 | `stt_completed` (3.4 s), `chat_started`, `tts_started` | STT lento por pregunta larga |
| 356.62 | `mark_llm_first_token`, `fragment_to_tts` n=1 (86 chars) | LLM empieza |
| 358.27 | `progress_triggered` | progreso dispara (delay efectivo ~3 s: la config persistida aún tiene 3000 ms) |
| 360.34 | `first_audio_synthesized` + `playback_started` | **primer audio a los 8.5 s** |
| 360.34→363.80 | `fragment_to_tts` n=2…16 | **16 fragmentos, ~2500 chars** |
| 363.80 | `mark_llm_done` | **LLM terminó TODO el texto** |
| 385.20 | `progress_cancelled` (idx=5) | el progreso abortó correctamente al empezar el audio real ✅ (el fix funciona) |
| ~390.3 | `fish_ws_session` errors=1, total=34.87 s | sesión WS cerrada por **timeout de drenaje** |
| 390.47 | `ws_partial_loss_ambiguous` fragments=**16** | los 16 fragmentos enviados antes de la muerte del reader → ambiguos → sin recuperación ciega |
| 365.65→401.25 | `tts_chunk_played` idx=1…7 | **7 chunks reproducidos** |
| 401.25 | `tts_completed`, `response_done` fragments=16 | fin del turno |

## 3. Texto generado vs enviado a TTS

- **Generado**: 16 fragmentos, `mark_llm_done` presente → el LLM completó la respuesta (~2500 chars).
- **Enviado a Fish**: `fragment_to_tts` n=1…16 → **los 16 fragmentos llegaron a `synthesize_stream`**.
- **Recibido de Fish**: 7 chunks de audio = **1 543 974 samples @44.1 kHz ≈ 35.0 s** de audio.
- **Reproducido**: los 7 chunks completos (365.65→401.25).

**Discrepancia**: ~2500 chars de texto ≈ 100-150 s de habla esperada; Fish entregó solo ~35 s → **la síntesis quedó truncada**.

## 4. Estado de finalización de Fish

- `fish_ws_session`: `errors=1`, `total_ms=34872.9` → el error es **«timeout drenaje final»** (`fish_ws.py` l.321-324).
- `ws_partial_loss_ambiguous(16)`: los 16 fragmentos fueron enviados antes de que el reader terminara → estado ambiguo → no se recupera a ciegas (correcto).
- No hay evidencia de `finish` limpio ni de `reader_failed` en el cycle_log (esas métricas están en `last_session`, no en el log de ciclo).

## 5. Punto exacto donde se detuvo el flujo

**Escenario C: Fish recibió todos los fragmentos, pero no completó la síntesis porque dejamos de escucharla.**

Cadena:

1. Textos terminan a las 363.80 → se envía `stop` → `drain_deadline = 363.80 + idle_timeout_s(20) ≈ 383.8` (`fish_ws.py` l.312).
2. El drain loop (`fish_ws.py` l.316-333) hace `yield audio` → `_put` → `synth_q` (maxsize=1) → el consumidor reproduce a **tiempo real** (~5-7 s por chunk).
3. La reproducción es más lenta que la síntesis de Fish → `audio_q` (maxsize=8) se llena → el **reader se bloquea** en `audio_q.put` (l.192-195) → el audio de Fish se acumula en el buffer del WS.
4. El drain loop solo avanza cuando el consumidor libera `synth_q` → avanza **a velocidad de reproducción**, no de síntesis.
5. A las ~390.3 el deadline (383.8) expira entre yields → `session_error="timeout drenaje final"` → `errors=1` → `synthesize_stream` retorna → centinela → sesión cerrada.
6. Todo el audio que Fish había sintetizado después de ese punto (o que estaba en el buffer del WS) **nunca se leyó** → los fragmentos restantes quedaron sin audio.

**El deadline de drenaje está mal planteado**: mide 20 s desde el fin de los textos, pero con backpressure de reproducción el drenaje avanza a velocidad de playback. Para respuestas largas (16 fragmentos, ~100+ s de habla), 20 s de deadline ≈ solo los primeros ~35 s de audio.

## 6. Comparación con ciclo exitoso

| | Ciclo fallido (16 frag) | Ciclos cortos (4 frag, 22:08) |
|---|---|---|
| Texto | ~2500 chars | ~340 chars |
| Habla esperada | ~100-150 s | ~25 s |
| `idle_timeout_s` drain | 20 s | 20 s |
| Audio entregado | 35 s (7 chunks) | 8.6 s (2 chunks) — también truncado |
| `errors` | 1 | 1 |

**Incluso el ciclo "exitoso" de 22:08 estaba truncado** (8.6 s para ~25 s esperados). El patrón es el mismo: el drain timeout mata la sesión antes de que termine la síntesis de Fish cuando la respuesta es larga.

## 7. Causa raíz demostrada

**Escenario C confirmado**: el texto se generó completo (A y B descartados), Fish recibió todos los fragmentos, pero la sesión WS se cerró por `idle_timeout_s=20` medido desde el fin de textos, mientras el drain loop avanzaba a velocidad de reproducción (backpressure de `synth_q`/`audio_q`). La síntesis de Fish no terminó de ser leída.

**No es el bug del progreso**: el progreso se canceló correctamente a las 385.20 (`progress_cancelled`) sin bloquear el consumidor. El fix de progreso funciona; este es un problema **distinto y preexistente**: la vida de la sesión WS es incompatible con respuestas largas + reproducción a tiempo real.

## 8. Instrumentación que falta

`last_session` (en `fish_ws.py`) tiene `finish_reason`, `clean_end`, `reader_failed`, `fragments_sent`, `sent_after_reader_done` pero **no se expone en `/voice/status` cycle_log** → no podemos confirmar desde el log si Fish envió `finish` ni cuántos chunks recibió el reader antes del timeout. Sería útil loguear `last_session` completo en `fish_ws_session`.

## 9. Recomendación técnica única

**Cambiar la semántica del deadline de drenaje: de "20 s desde el fin de textos" a "20 s sin recibir audio nuevo del reader".**

En `fish_ws.py` l.312-324: en lugar de un `drain_deadline` absoluto, reiniciar el contador cada vez que se recibe audio de `audio_q` (o mientras `reader_done` no esté activo y `audio_q` no esté vacío). Así, mientras Fish siga sintetizando (aunque sea lento por backpressure), la sesión permanece viva; el timeout solo dispara si Fish deja de enviar audio durante 20 s.

Riesgo: sesiones más largas si Fish gotea audio indefinidamente — acotado por `cancel`/`stop` y por el hecho de que Fish termina tras `stop`. Alternativa complementaria (no excluyente): desacoplar la lectura WS de la reproducción (buffer intermedio grande) para que el reader nunca se bloquee — pero eso aumenta latencia de memoria y no es necesario si el deadline se corrige.

## 10. Nueva validación física

1. Reiniciar backend tras el cambio.
2. Repetir la misma pregunta larga («explícame tus capacidades…»).
3. Verificar en `cycle_log`:
   - `fish_ws_session` con `errors=0` y duración ≈ tiempo de síntesis real de Fish.
   - `tts_chunk_played` cubriendo todos los fragmentos (no solo los primeros).
   - `response_done` con `fragments=16` y audio completo.
   - Ausencia de `ws_partial_loss_ambiguous`.
4. Comparar `wait_ms` de progreso (debe ser ~0 en consumidor) y `progress_cancelled`/`progress_skipped_cache_miss`.

**Detenido. Sin implementación. Esperando autorización.**
