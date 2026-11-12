# Investigación: degradación recurrente Fish WS

**Fecha:** 8 de noviembre de 2026 · **Modalidad:** solo lectura · **Sin implementación**

---

## 1. Secuencia cronológica del fallo (turno vc1, 22:08:38 UTC, cycle_log real)

| t (s) | Evento | Detalle |
|---|---|---|
| 717.55 | `speech_ended` / `cycle_started` | fin de habla del usuario |
| 718.17 | `stt_completed`, `chat_started`, `tts_started` | STT 618 ms |
| 719.48 | `fragment_to_tts` n=1 (96 chars) | 1er fragmento LLM |
| **721.2** | *(implícito)* `_play_progress` invocado | `progress_delay_ms=3000` + `synth_q` vacío → progreso dispara |
| 723.26 | `first_audio_synthesized` + `fragment_to_tts` n=2,3,4 | WS entrega 1er audio (5.07 s tras inicio de sesión); LLM termina |
| 723.26→752.96 | **silencio de 29.7 s** | consumidor bloqueado en `_play_progress` |
| 752.96 | `progress_played` phrase="Por supuesto, señor. Permítame un instante." **wait_ms=31728** | la frase de progreso tardó **31.7 s** en estar lista |
| 756.21 | `playback_started` | por fin suena el 1er chunk de la respuesta |
| 756.57 | `ws_partial_loss_ambiguous` fragments=4 + `fish_ws_session` errors=1, chunks=2, total=38.0 s | sesión WS cerrada por timeout de drenaje |
| 762.12 | `tts_chunk_played` idx=1 (229376 samples = 5.2 s @44.1 kHz) | chunk 1 |
| 766.27 | `tts_chunk_played` idx=2 (148615 = 3.4 s), `tts_completed` | chunk 2; fin |

**Audio total reproducido: 8.6 s para ~340 caracteres de texto** (respuesta + propuesta). La síntesis completa debería ser ~25-30 s → **Fish entregó solo una fracción del audio**.

## 2. Causa raíz demostrada

**No es una degradación de Fish Audio: es un bloqueo del hilo consumidor por la frase de progreso, que retroalimenta (backpressure) toda la cadena TTS y mata la sesión WS por timeout de drenaje.**

Cadena causal (cada eslabón verificado en código):

1. `progress_delay_ms = 3000` (`manager.py` l.78) < primer audio WS (~5 s) → el progreso **dispara en casi todo turno WS** porque `synth_q` está vacío los primeros ~5 s.
2. `_play_progress` se ejecuta **sincrónicamente en el hilo consumidor** (`manager.py` l.1233, dentro del bucle `synth_q.get`).
3. La frase no estaba lista: `wait_ms=31728` → o bien **caché miss → síntesis HTTP en vivo de 31.7 s**, o bien **espera del `_progress_lock`** retenido por un warmup re-sintetizando las 14 frases en vivo (el warmup retiene el lock durante todo `_synth_phrase_set`, l.395; un cambio de `tts_provider`/`tts_voice`/`private_mode` limpia cachés y relanza warmup, l.1618-1630). En ambos casos el consumidor queda bloqueado ~32 s.
4. Mientras el consumidor está bloqueado, `synth_q` (`maxsize=1`, l.928) se llena con el primer chunk → `_put` (`manager.py` l.937-944) **bloquea** → `synthesize_stream` se estanca.
5. El `audio_q` interno del WS (`maxsize=8`, `fish_ws.py` l.141) se llena → el **reader se bloquea** en `audio_q.put` (l.192-195) → la sesión WS no puede avanzar ni recibir `finish`.
6. Tras `idle_timeout_s=20 s` desde el fin de textos (~723.3 → ~743.3), el drenaje expira → `errors:1` («timeout drenaje final») → `synthesize_stream` retorna con **solo 2 chunks** (8.6 s de audio) entregados.
7. `_plan_ws_recovery`: los 4 fragmentos fueron enviados antes de la muerte del lector → **ambiguos** → no se repite a ciegas (correcto según req. 9) → `ws_partial_loss_ambiguous(4)`.
8. Al liberarse el consumidor (756.2), reproduce los 2 chunks que sí llegaron (5.2 s + 3.4 s) y el turno termina. **La propuesta de memoria (fragmento n=4) nunca tuvo audio.**

**Por qué es recurrente**: cualquier turno WS con `progress_delay_ms` (3 s) < TTFA de Fish (~5 s) dispara progreso; si la frase no está cacheada (o el lock está tomado por un warmup), el consumidor se bloquea y el patrón se repite. La sesión de las 21:06 falló igual (`errors:1`, 34 s, 2 chunks).

## 3. Diferencia entre sesiones exitosas y fallidas

| Sesión | Resultado | Condición |
|---|---|---|
| Fallidas (21:06, 22:08) | errors=1, chunks=2, ~34-38 s, `ws_partial_loss_ambiguous` | progreso bloqueó consumidor → backpressure → drain timeout |
| Exitosas (tests, turnos sin progreso) | clean_end, chunks completos | consumidor libre; audio fluye al ritmo de reproducción |

El discriminante no es Fish ni el tamaño del texto: es **si el consumidor estuvo bloqueado durante la sesión WS**.

## 4. Archivos y funciones responsables

- `backend/voice/manager.py`
  - l.78: `progress_delay_ms = 3000.0` (menor que TTFA WS).
  - l.1233: `_play_progress(...)` **sincrónico en el hilo consumidor**.
  - l.402-444: `_play_progress` — síntesis en vivo si caché miss (l.421-428) y `_audio.play` bloqueante (l.442).
  - l.395-398: `_warmup_progress` retiene `_progress_lock` durante toda la síntesis del set.
  - l.928: `synth_q = queue.Queue(maxsize=1)` — backpressure de 1 elemento.
  - l.937-944: `_put` bloqueante.
- `backend/voice/tts/fish_ws.py`
  - l.141: `audio_q = asyncio.Queue(maxsize=8)`.
  - l.192-195: reader bloquea en `audio_q.put` bajo backpressure.
  - l.310-333: drenaje con `idle_timeout_s=20` → `errors:1` al expirar.
- `backend/voice/audio.py` l.252-271: `play()` **bloquea hasta terminar** (serializado por `_play_lock`).

## 5. Riesgo de cada posible corrección

| Corrección | Riesgo |
|---|---|
| Aumentar `progress_delay_ms` a ~8-10 s | Bajo; reduce falsos disparos pero no elimina el bloqueo si dispara. |
| Mover `_play_progress` a un hilo aparte | Medio: la frase puede solaparse con el audio de respuesta (`_play_lock` serializa, pero el orden no es determinista); mitigable con flag «progreso solo si sigue sin haber playback». |
| **Nunca sintetizar progreso en vivo en el camino de reproducción** (caché miss → omitir intervención) | **Mínimo**: el progreso es cosmético; omitirlo no afecta la respuesta. Elimina el bloqueo de 31.7 s. |
| Aumentar `synth_q`/`audio_q` | No resuelve: el consumidor sigue bloqueado; solo retrasa el timeout. |
| Aumentar `idle_timeout_s` del WS | Alto: sesiones más largas, más latencia, no ataca la causa. |
| Recuperación HTTP del último fragmento en pérdida ambigua | Medio: riesgo de duplicación parcial (el audio pudo llegar). |

## 6. Propuesta técnica única

**Hacer que la intervención de progreso nunca bloquee el hilo consumidor ni sintetice en vivo:**

1. En `_play_progress`: si `self._progress_cache.get(idx)` es `None` → **omitir la intervención** (registrar `progress_skipped_cache_miss`) en lugar de sintetizar en vivo. Las frases ya se precachean en warmup; un miss es excepcional.
2. Ejecutar `_play_progress` en un **hilo daemon** desde el bucle consumidor (fire-and-forget), de modo que aunque haya que reproducirla, el consumidor siga drenando `synth_q`. `_audio.play` ya está serializado por `_play_lock`, así que no hay mezcla de audio; la frase puede sonar justo antes del primer chunk (aceptable) o ser reemplazada si llega audio real (el hilo debe re-chequear `first_play_t` antes de sonar).
3. (Complemento de una línea, mismo cambio) Subir `progress_delay_ms` por defecto a ~8000 ms para que no dispare cuando Fish WS está a punto de entregar (TTFA ~5 s).

Con esto, el consumidor nunca se bloquea >0.2 s por progreso → `synth_q` fluye → `synthesize_stream` no se estanca → el reader WS no se bloquea → la sesión completa su drenaje con `finish` limpio → no hay `ws_partial_loss_ambiguous` por esta causa.

## 7. Pruebas automatizadas necesarias

1. **Progreso con caché miss**: `_play_progress` con `_progress_cache={}` → retorna sin sintetizar ni bloquear (evento `progress_skipped_cache_miss`); consumidor sigue reproduciendo chunks.
2. **Progreso lento no bloquea**: simular `_synthesize_with_rate` de 30 s → el bucle consumidor reproduce los chunks de `synth_q` sin esperar al progreso.
3. **WS bajo backpressure**: `synthesize_stream` con `audio_q` lleno y consumidor lento → la sesión no muere por drain timeout mientras el consumidor progresa (o al menos el timeout no se dispara por bloqueo del consumidor).
4. **Regresión**: suite de voz completa (`test_voice.py`, `test_e5_stage5e`, `test_e5_5f_correction`, `test_e5_stage5f`, `test_fish_ws.py`, `test_fish_ws_recovery.py`) + suite completa.
5. **Determinismo**: dos turnos consecutivos con progreso → el segundo no repite la misma frase (round-robin existente).

## 8. Procedimiento de validación física

1. Reiniciar backend.
2. Decir: «JARVIS, mi estación favorita del año es el otoño.» (frase **inferida**, sin «quiero que recuerdes» → genera propuesta pending).
3. Verificar en `/voice/status` → `cycle_log`:
   - `progress_played` con `wait_ms` pequeño (<500 ms) o `progress_skipped_cache_miss`.
   - `fish_ws_session` con `errors=0`, `clean_end`, chunks acordes al texto.
   - `fragment_to_tts` n=último = propuesta; `tts_chunk_played` la cubre.
4. Responder «claro» → pending; «sí, recuérdalo» → approved + evento.
5. Repetir 3-5 turnos seguidos para confirmar que la degradación no es recurrente.

**Detenido. Sin implementación. Esperando autorización.**
