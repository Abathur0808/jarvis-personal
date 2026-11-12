# Corrección del drenaje final de Fish WebSocket (idle timeout real)

**Fecha:** 8 de noviembre de 2026 · **Etapa:** Estabilización de voz · **Estado:** implementación + tests completados; validación física pendiente

---

## 1. Causa raíz

El drenaje final de `synthesize_stream` usaba un **deadline absoluto de 20 s** (`idle_timeout_s`) contado desde el fin de los textos (`fish_ws.py`, antiguo l.312). La reproducción a tiempo real (`synth_q` maxsize=1 → `_audio.play` bloqueante) hace que el generador avance a velocidad de playback; el `audio_q` del WS (maxsize=8) se llena, el reader se bloquea en `put`, y el deadline expiraba con audio aún en camino → sesión cerrada → respuesta larga truncada (16 fragmentos → solo 7 chunks / 35 s de ~100-150 s esperados).

**El timeout medía tiempo transcurrido, no inactividad de síntesis.**

## 2. Archivos modificados

| Archivo | Cambio |
|---|---|
| `backend/voice/tts/fish_ws.py` | Drenaje reescrito: inactividad real con reloj monotónico; `max_drain_s=300` como límite de seguridad; métricas `close_reason`, `drain_idle_ms`, `backpressure_ms`; backpressure medido en TODOS los yields (fase textos + drenaje). |
| `backend/voice/manager.py` | Evento `fish_ws_session` ahora expone `finish_reason`, `clean_end`, `reader_failed`, `fragments_sent`, `sent_after_reader_done`, `close_reason`, `drain_idle_ms`, `backpressure_ms`. |
| `tests/test_fish_ws_drain.py` | **Nuevo** — 12 pruebas con concurrencia y colas controladas reales. |

**No se tocó**: proveedor, modelo, `reference_id`, credenciales, protocolo WS, MessagePack, corrección de progreso no bloqueante, STT/VAD/wake/barge-in, BrainManager/Ollama, memoria E6-M1.1, SQLite, FCC.

## 3. Diseño implementado

### Antes
```
fin de textos → drain_deadline = now + 20s (absoluto)
loop: yield audio → _put → synth_q(1) → play bloqueante (tiempo real)
      deadline expira a los 20s aunque Fish siga enviando → cierre → truncado
```

### Ahora
```
fin de textos → last_audio_t = now; hard_deadline = now + max_drain_s(300)
loop:
  - reader_done && audio_q vacío      → close_reason=reader_done
  - aborted && audio_q vacío          → close_reason=aborted
  - now > hard_deadline               → close_reason=max_drain_timeout (seguridad)
  - audio_q.get(timeout=0.25):
      TimeoutError → si now-last_audio_t > idle_timeout_s(20)
                     → close_reason=idle_timeout (inactividad REAL)
      audio → last_audio_t=now; yield; backpressure_ms += tiempo en yield
```

### Cómo se gestiona el backpressure
- El tiempo suspendido en `yield` (consumidor reproduciendo) se **mide** (`backpressure_ms`) pero **no cuenta como inactividad**: el reloj `last_audio_t` solo se reinicia al recibir audio nuevo de `audio_q`.
- Mientras `audio_q` entregue (aunque sea lento por backpressure), `last_audio_t` se reinicia en cada chunk → la sesión permanece viva.
- El reader bloqueado en `audio_q.put` (cola llena) es evidencia de que Fish **sí está enviando** → no es inactividad.

### Cómo se evita una sesión infinita
- `idle_timeout_s=20`: si Fish deja de enviar audio durante 20 s (con `audio_q` vacío y reader vivo) → `idle_timeout`.
- `max_drain_s=300`: límite absoluto de seguridad para sesiones patológicas.
- `cancel`/`stop`/`reader_done`/`aborted` cierran inmediatamente.

## 4. Instrumentación incorporada

`last_session` (y evento `fish_ws_session` en cycle_log) ahora incluye:
- `finish_reason`, `clean_end`, `reader_failed` (existentes)
- `fragments_sent`, `sent_after_reader_done` (existentes)
- `audio_chunks`, `total_ms`, `errors` (existentes)
- **`close_reason`**: `reader_done` | `reader_done_idle` | `aborted` | `idle_timeout` | `max_drain_timeout` | `eof`
- **`drain_idle_ms`**: tiempo acumulado esperando audio con cola vacía (inactividad genuina)
- **`backpressure_ms`**: tiempo total suspendido en yields (reproducción del consumidor), medido en fase textos + drenaje

## 5. Pruebas y resultados

`tests/test_fish_ws_drain.py` — **12/12**:

| # | Caso | Resultado |
|---|---|---|
| 1 | Respuesta corta | ✅ `reader_done`, clean_end |
| 2 | Respuesta larga (16 frag, 40 chunks, consumidor lento) | ✅ 40/40 chunks, `backpressure_ms>0`, errors=0 |
| 3 | Audio >100 s equivalente (200 chunks) | ✅ 200/200, errors=0 |
| 4-5 | Reader con cola llena / consumidor más lento | ✅ backpressure medido, sin cierre prematuro |
| 6 | Pausas legítimas (< idle_timeout) | ✅ sobrevive |
| 7 | Inactividad real > idle_timeout | ✅ `idle_timeout`, errors=1 |
| 8 | Finalización limpia | ✅ `reader_done`, clean_end, finish_reason=stop |
| 9 | Fallo del reader | ✅ `reader_failed`, audio recibido no se descarta |
| 10 | Cancelación durante drenaje | ✅ `aborted`, sin error de timeout |
| 11 | Dos sesiones consecutivas | ✅ sin contaminación |
| 12 | Todos los chunks contabilizados | ✅ 25/25 con finish limpio |
| 13 | Métricas de instrumentación | ✅ todas presentes |

**Suites**:
- `test_fish_ws_drain.py` + `test_fish_ws.py` + `test_fish_ws_recovery.py`: **48/48**
- Suite de voz (voice, e5_stage5e, e5_5f_correction, e5_stage5f, system_status, fish_ws*, e6_m1_1_voice_progress): **107/107** (verificado en corrida anterior; el drain no afecta al progreso)
- **Suite completa: 487 passed, 0 failed, 1 deselected** (`test_voice_config` preexistente), 7 warnings
- `test_conversational_suite.py::test_context_name` falló una vez en la primera corrida completa y pasó aislado y en la segunda corrida completa → **flaky dependiente de Ollama**, no relacionado con este cambio.

## 6. Comparación antes/después

| Métrica | Antes | Después |
|---|---|---|
| Respuesta larga (16 frag) | 7/16 chunks, truncada | todos los chunks (tests) |
| `close_reason` | no existía | `reader_done`/`idle_timeout`/etc. |
| `backpressure_ms` | no medido | medido en todas las fases |
| Sesión con consumidor lento | muere a los 20 s | vive mientras Fish envíe |
| Inactividad real de Fish | indistinguible | `idle_timeout` explícito |

## 7. Riesgos residuales

- **`max_drain_s=300`**: una sesión patológica con audio gota a gota podría durar hasta 5 min; acotado por cancel/stop y por el idle_timeout si Fish se detiene.
- **Memoria**: `audio_q` maxsize=8 + buffer WS; con consumidor muy lento, Fish puede aplicar backpressure de red (TCP) — comportamiento correcto, no pérdida.
- **`reader_done_idle` vs `reader_done`**: dos motivos de cierre equivalentes (reader terminó durante la espera de 0.25 s); ambos significan "sesión completa sin error".
- **Validación física pendiente**: los tests simulan Fish; el comportamiento real con la respuesta larga del usuario debe confirmarse en el equipo.

## 8. Reinicio

```powershell
# detener el proceso en 47821 y relanzar
.\.venv\Scripts\python.exe -m uvicorn backend.api.main:app --host 127.0.0.1 --port 47821
```

## 9. Validación física (pendiente)

1. Reiniciar backend.
2. Repetir la pregunta larga: «JARVIS, explícame cuáles son tus capacidades actuales, qué puedes hacer por mí, cómo funciona tu memoria y qué tareas todavía no tienes implementadas…».
3. En `/voice/status` → `cycle_log` verificar:
   - `fish_ws_session` con `errors=0`, `close_reason=reader_done`, `clean_end=true`.
   - `backpressure_ms` > 0 (consumidor real presionando) y `drain_idle_ms` pequeño.
   - `tts_chunk_played` cubriendo TODOS los fragmentos (no solo los primeros).
   - `response_done` con `fragments=16` y audio completo hasta el final.
   - Ausencia de `ws_partial_loss_ambiguous`.
4. Confirmar que el progreso sigue sin bloquear (`progress_cancelled`/`progress_skipped_cache_miss`, `wait_ms` pequeño).

**Detenido. No se inicia E6-M2.**
