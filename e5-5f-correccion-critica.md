# Corrección crítica post-E5-5F — Fish obligatorio, aislamiento de turnos, frases de progreso

**Fecha:** 8 de noviembre de 2026
**Prioridad:** ALTA. Sin avance de etapa.

---

## 1. Causas encontradas

### Problema 3 — Piper en lugar de Fish (causa raíz exacta)

`data/voice_config.json` tiene **`private_mode: true`** persistido. Eso activaba dos sabotajes simultáneos:

1. `_synthesize_with_rate()` (`manager.py`): con `private_mode`, forzaba el motor **Piper** (`_tts_engines["piper"]`) para TODO lo que pasara por esa función → frases de ack/progreso y el camino HTTP de respuestas.
2. `_run_query_stream()`: `use_ws` exigía `not private_mode` → **desactivaba la sesión WebSocket de Fish** → las respuestas normales caían a `_produce_http` → `_synthesize_with_rate` → **Piper**.

Evidencia en `data/wake_progress/meta.json` (antes de la corrección): `voice_key` con motor `fish-audio+fallback:edge-tts+fallback:piper`, `private=True`, y **`sample_rate: 22050`** (= Piper; Fish es 44100). Las 6 frases de progreso estaban sintetizadas con voz Piper.

Además, el motor `"fish"` registrado era `fish_chain = FallbackTTS(fish, edge_chain)` → Fish→Edge→Piper: aunque Fish fallara, se sustituía la voz (prohibido por las reglas).

### Problema 1 — Frases de progreso / habla anticipada

- Las frases existían y la caché funcionaba, pero **sonaban a Piper** (causa 3) y el trigger casi nunca se disparaba porque con síntesis Piper local el primer audio llegaba antes de `progress_delay_ms` (3 s). Con Fish real (3–8 s de síntesis) el trigger vuelve a ser útil.
- Warmup correcto, pero con la voz equivocada (misma causa 3).

### Problema 2 — Contenido de conversación anterior / turnos

Tres fugas reales encontradas:

1. **`_resume_after_speech()` drenaba `_segment_queue`**: una pregunta del usuario capturada justo cuando terminaba la respuesta anterior se **descartaba** → JARVIS "seguía con lo anterior" porque nunca oyó la nueva pregunta.
2. **Productores zombie entre turnos**: `_speak_cancel` es compartido y se limpia al iniciar cada turno; un productor WS/HTTP del turno anterior que sobreviviera al `join(timeout=5)` podía seguir sintetizando/encolando en el turno nuevo.
3. **`_speak_streaming` (camino bloqueante)** tenía el mismo patrón de cancelación sin cierre explícito.

Nota de diseño (no bug): durante SPEAKING/THINKING los segmentos se descartan salvo `allow_barge_in` (off por defecto porque la propia voz de JARVIS disparaba barge-in sin cancelación de eco). Interrumpir a mitad de respuesta requiere ese opt-in; no se cambió (VAD/STT/wake intactos).

## 2. Archivos modificados

| Archivo | Cambio |
|---|---|
| `backend/api/main.py` | `tts_engines["fish_strict"] = fish` (FishAudioTTS sin fallback) |
| `backend/voice/manager.py` | `_pick_tts` prefiere `fish_strict`; `_synthesize_with_rate` ignora `private_mode` y **no hace fallback** cuando `tts_provider=="fish"`; `use_ws` ya no exige `not private_mode`; `_resume_after_speech` **no drena** la cola; `state_box["closed"]` cierra productores del turno; mismo cierre en `_speak_streaming` |
| `tests/test_e5_5f_correction.py` | **Nuevo** — 10 tests |

**Fish Audio intacto**: `fish.py`/`fish_ws.py` sin tocar (modelo, reference_id, WS, MessagePack, FIFO, parámetros, fallback interno). STT/VAD/wake/personalidad/memoria intactos. Sin dependencias nuevas.

## 3. Correcciones aplicadas

- **Fish obligatorio**: con `tts_provider=="fish"`, `_pick_tts()` devuelve `fish_strict` (FishAudioTTS puro). `private_mode` ya no lo desvía a Piper. Si Fish falla → `TTSError` registrado, **sin** sustituir por Edge/Piper. `use_ws` vuelve a permitir la sesión WS de Fish.
- **Aislamiento**: la cola de segmentos ya no se drena al terminar el turno; los productores de cada turno se cierran con `state_box["closed"]`/`closed` aunque `_speak_cancel` se reutilice.
- **Cachés**: la `voice_key` cambió (`fish-audio` estricto) → `data/wake_progress` y `data/wake_ack` se **regeneran solas** con Fish en el próximo arranque (verificado: warmup_progress 13 s, 6/6 frases, `sample_rate 44100`).

## 4. Pruebas ejecutadas

### Automatizadas (nuevas, 10/10)
- `_synthesize_with_rate` con `private_mode=True` + provider fish → **Fish (44100)**, Piper/Edge intactos.
- Fish caído → `TTSError`, **cero** llamadas a Piper/Edge.
- `private_mode` sigue aplicando a provider edge (→Piper): comportamiento previo preservado.
- `_resume_after_speech` **no** vacía `_segment_queue`.
- Dos turnos seguidos: audio del turno 2 sin restos del turno 1.
- `_play_progress` sintetiza con Fish, no Piper.
- Caché vieja (voice_key Piper) **no** se reutiliza: resincroniza con Fish.

### Regresión
- Voz/streaming/Fish/5E/5F: **59/59** ✅
- Suite completa: **375 passed, 2 failed** — `test_voice_config` (preexistente, `wake_word:"yarvis"`) y `test_context_name` (flaky del LLM, pasa aislado). Sin regresiones nuevas.

### Verificación real (Fish + private_mode=true)
```
pick_tts: fish-audio
voice_key: fish|21adf3...|fish-audio|private=True
sintesis: sr=44100 samples=51200   (Fish=44100, Piper=22050)
warmup_progress: 13015 ms, frases: 6
meta voice_key: fish|21adf3...|fish-audio|private=True
sample_rates en caché: {44100}
```

## 5. Resultados por etapa

- **A (proveedor)**: causa = `private_mode:true` + `use_ws` condicionado + `fish_chain` con fallback. Corregido: Fish estricto obligatorio; sin Fish → error registrado, sin voz alternativa.
- **B (turnos)**: causa = drenaje de cola + productores zombie. Corregido y testeado.
- **C (progreso)**: caché regenerada con Fish (44100); trigger vuelve a ser útil con la latencia real de Fish.
- **D (validación)**: pruebas automatizadas + verificación real de síntesis/caché. **Pendiente**: validación física de voz (micrófono/altavoces) por el usuario — requiere reiniciar el backend para que cargue el nuevo código y regenerar `wake_ack` (también pasará a Fish).

## 6. Problemas todavía pendientes

1. **Reinicio del backend requerido**: el proceso en ejecución tiene el código antiguo (y posiblemente Piper en memoria). Tras reiniciar, `wake_ack` se regenerará con Fish (~19 s una vez) y `wake_progress` ya está en Fish.
2. **Interrupción a mitad de respuesta**: sigue requiriendo `allow_barge_in` (off por defecto: sin cancelación de eco, la propia voz de JARVIS dispararía barge-in). No se activó por decisión de diseño; documentado.
3. **`private_mode=true` persiste**: ya no afecta a la voz (Fish obligatorio), pero sigue activo para otros componentes. Si el usuario quiere coherencia total, puede desactivarlo en la UI — no se tocó el ajuste persistido.
4. **Prueba física pendiente**: los 7 escenarios de la ETAPA D con micrófono real los debe ejecutar el usuario tras el reinicio.

**Detenido aquí. Esperando revisión antes de continuar.**
