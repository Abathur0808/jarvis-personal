# Corrección definitiva: bloqueo de progreso en reproducción Fish WS

**Fecha:** 8 de noviembre de 2026 · **Etapa:** Estabilización de voz post E6-M1.1 · **Estado:** implementación + tests completados; validación física pendiente

---

## 1. Causa raíz corregida

El progreso de turno (`_play_progress`) se ejecutaba **sincrónicamente en el hilo consumidor** de `synth_q` y podía bloquearlo ~31.7 s (caché miss con síntesis HTTP en vivo, o espera de `_progress_lock` retenido por un warmup). Eso llenaba `synth_q` (maxsize=1) → `_put` bloqueaba → `synthesize_stream` se estancaba → `audio_q` del WS (maxsize=8) se llenaba → reader bloqueado → `idle_timeout_s=20` → sesión WS cerrada con solo 2 chunks (8.6 s de audio) → `ws_partial_loss_ambiguous(4)` → la propuesta de memoria nunca sonó.

**El `errors:1` del WS era nuestro backpressure, no un fallo de Fish.**

## 2. Archivos y funciones modificados

| Archivo | Cambio |
|---|---|
| `backend/voice/manager.py` | `VoiceConfig.progress_delay_ms`: 3000 → **8000** ms (> TTFA Fish WS ~5 s). Nuevo `_play_progress_cached(category, should_abort)`: solo caché, sin síntesis en vivo, con revalidación antes de sonar. El bucle consumidor ahora dispara el progreso en un **hilo daemon** (`jarvis-progress`) en lugar de llamarlo sincrónicamente. |
| `tests/test_e6_m1_1_voice_progress.py` | **Nuevo** — 13 pruebas con concurrencia y bloqueos controlados reales. |

**`_play_progress` original se conserva intacto** (API directa usada por warmup/tests); la ruta de reproducción usa exclusivamente `_play_progress_cached`.

## 3. Nueva arquitectura

```
ANTES (bloqueante):
consumidor ──get(timeout 0.2)──> Empty ──> _play_progress() [sync, hasta 31.7 s]
     │                                                        │
     └── synth_q (maxsize=1) se llena ──> _put bloquea ──> synthesize_stream
              └── audio_q WS (maxsize=8) lleno ──> reader bloquea ──> drain timeout

AHORA (no bloqueante):
consumidor ──get(timeout 0.2)──> Empty ──> Thread(daemon)._play_progress_cached()
     │                                   ├─ solo caché (miss → skip, 0 síntesis)
     │                                   ├─ should_abort() antes de sonar
     │                                   └─ _audio.play directo (sin synth_q)
     └── synth_q fluye siempre ──> synthesize_stream ──> audio_q ──> reader ──> finish limpio
```

### Garantías implementadas

- **A. Sin síntesis en vivo**: caché miss → `progress_skipped_cache_miss`, cero llamadas TTS.
- **B. Ejecución independiente**: hilo daemon; el consumidor nunca espera al progreso ni adquiere `_progress_lock` (el hilo daemon sí puede esperarlo durante un warmup, sin afectar al consumidor).
- **C. Revalidación**: `should_abort()` = `first_play_t is not None or state_box["closed"] or _speak_cancel.is_set()` → `progress_cancelled`. `state_box` es por turno → un progreso de un turno anterior siempre aborta (closed=True).
- **D. Temporización**: `progress_delay_ms = 8000` (configurable, ya lo era).
- **E. Concurrencia**: un solo progreso por turno (`progress_done`); hilo daemon no se acumula; `_audio.play` sigue serializado por `_play_lock`; el progreso nunca inserta en `synth_q` ni toca el reader WS.

## 4. Pruebas agregadas y resultados

`tests/test_e6_m1_1_voice_progress.py` — **13/13**:

| # | Caso obligatorio | Test | Resultado |
|---|---|---|---|
| 1 | Caché miss sin síntesis HTTP | `test_progress_cache_miss_skipped_no_live_synth` + `test_cached_progress_never_synthesizes` | ✅ |
| 2 | `_progress_lock` ocupado no bloquea | `test_progress_lock_held_consumer_not_blocked` | ✅ |
| 3 | Warmup concurrente | `test_warmup_concurrent_main_audio_continues` | ✅ |
| 4 | Audio antes del delay → cancelado | `test_progress_cancelled_when_main_audio_started` + `test_play_progress_cached_aborts_when_audio_started` | ✅ |
| 5 | Audio después del delay no bloquea | `test_progress_does_not_block_main_audio` (BlockingAudio real) | ✅ |
| 6 | Turno cancelado sin progreso atrasado | `test_cancelled_turn_no_late_progress` | ✅ |
| 7 | Turno nuevo sin progreso viejo | `test_new_turn_no_stale_progress` | ✅ |
| 8 | Colas llenas no afectadas | `test_progress_never_touches_queues` | ✅ |
| 9 | Error en daemon aislado | `test_progress_daemon_error_isolated` (SelectiveFailAudio) | ✅ |
| 10 | Regresión: 4 fragmentos completos | `test_regression_all_fragments_complete_with_progress` | ✅ |
| + | Unidades directas | `test_cached_progress_plays_when_cache_hit` | ✅ |

## 5. Suite completa

- **475 passed, 0 failed, 1 deselected** (`test_voice_config`, preexistente), 7 warnings (deprecations preexistentes).
- Suite de voz (voice, e5_stage5e, e5_5f_correction, e5_stage5f, system_status, fish_ws, fish_ws_recovery, e6_m1_1_voice_progress): **107/107**.

## 6. Comparación de métricas

| Métrica | Antes | Después (esperado) |
|---|---|---|
| `wait_ms` de progreso | hasta 31 728 ms (bloqueo consumidor) | ~0 ms en consumidor; el hilo daemon no afecta `first_play_t` |
| Consumidor espera por progreso | sí (sincrónico) | **nunca** |
| `fish_ws_session.errors` en turnos lentos | 1 (drain timeout por backpressure) | 0 (sesión completa con `finish`) |
| `ws_partial_loss_ambiguous` por esta causa | 4 fragmentos | 0 |
| Chunks reproducidos vs enviados | 2/4 | todos |
| `progress_skipped_cache_miss` / `progress_cancelled` | no existían | nuevos eventos de telemetría |

## 7. Fish permanece intacto

No se modificó: proveedor, modelo, `reference_id`, API key, WebSocket, MessagePack, FIFO principal, STT, VAD, wake word, barge-in, BrainManager/Ollama, extractor, MemoryService, SQLite, E6-M1.1, FCC. Sin Piper/Edge. Sin reintentos ciegos. Sin timeouts aumentados. Recuperación WS/HTTP intacta.

## 8. Reinicio

```powershell
# detener el proceso en 47821 y relanzar
.\.venv\Scripts\python.exe -m uvicorn backend.api.main:app --host 127.0.0.1 --port 47821
```

## 9. Validación física (pendiente — la realiza el usuario)

1. Reiniciar backend.
2. Decir: «JARVIS, mi estación favorita del año es el otoño.» (inferida → propuesta pending).
3. En `/voice/status` → `cycle_log` verificar:
   - `progress_triggered` y, si aplica, `progress_played` con `wait_ms` pequeño o `progress_skipped_cache_miss`/`progress_cancelled`.
   - `fish_ws_session` con `errors=0`, chunks acordes al texto, `clean_end`.
   - `fragment_to_tts` n=último (propuesta) y `tts_chunk_played` que la cubre.
   - **Ausencia** de `ws_partial_loss_ambiguous` por esta causa.
4. Responder «claro» → pending; «sí, recuérdalo» → approved + evento `approved`.
5. Repetir 3-5 turnos lentos seguidos para confirmar que la degradación no es recurrente.

## 10. Estado de validación

- **Implementación**: completada.
- **Pruebas automatizadas**: aprobadas (13/13 nuevas, 475/475 suite).
- **Validación física**: **pendiente** (requiere voz real del usuario).

**Detenido. No se inicia E6-M2.**
