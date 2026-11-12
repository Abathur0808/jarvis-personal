# MARK 7 — Motor full-duplex (AEC3 + interrupciones + generaciones)

## Objetivo

Reemplazar el motor de voz full-duplex (NLMS + heurísticas de barge-in) por
una arquitectura más robusta basada en **WebRTC AEC3**, un **único
controlador de interrupciones** y **invalidación por generaciones**, sin
tocar Fish TTS, Whisper, BrainManager, memoria ni la personalidad.

## Arquitectura nueva

```
Micrófono (sounddevice InputStream, 16 kHz, continuo)
      │
      ▼
AudioManager._on_audio  ──►  VoiceManager._on_audio_block
      │                              │
      │                              ├─ raw_block (pre-ganancia)
      │                              │
      │                              ▼
      │                    FullDuplexEngine.process_block
      │                              │
      │              ┌───────────────┼───────────────┐
      │              ▼               ▼               ▼
      │        AEC3Engine        InterruptionController   AudioGeneration
      │        (WebRTC AEC3)     (voz sostenida)          (invalidación)
      │              │               │
      │              ▼               ▼
      │        audio limpio    ¿interrumpir?
      │              │               │
      │              ▼               ▼
      │        VAD (energía)   _on_fd_interruption
      │              │               │
      │              ▼               ▼
      │        segmento → Whisper   stop_playback + LISTENING
      │
Altavoz (sounddevice OutputStream)
      │
      └─ callback real ──► AudioManager._ref_append ──► FarEndBuffer (16 kHz)
```

### Responsabilidades separadas

1. **Captura de micrófono**: `AudioManager` (sounddevice), continua.
2. **Referencia far**: `AudioManager._ref_append` alimenta `FarEndBuffer`
   desde el callback REAL de salida (audio emitido, no encolado).
3. **Sincronización**: `FarEndBuffer` con línea de retardo `aec3_delay_ms`.
4. **AEC3**: `AEC3Engine` (pywebrtc_audio.AudioProcessor) con framing de
   10 ms, NS, HPF.
5. **VAD**: `VoiceActivityDetector` (energía) sobre la señal limpia.
6. **Interrupciones**: `InterruptionController` (único).
7. **Turnos**: `VoiceStateManager` (STANDBY/LISTENING/THINKING/SPEAKING).
8. **Whisper / BrainManager / Fish**: sin cambios.

## Sincronización AEC3

- Fish TTS entrega audio a 44.1 kHz; `AudioManager.play` remuestrea a la
  frecuencia nativa del dispositivo y genera la referencia far a 16 kHz en
  el callback de salida.
- `FarEndBuffer` acumula las muestras far a 16 kHz y las entrega con un
  retardo `aec3_delay_ms` (por defecto 40 ms) para alinear near/far.
- `AEC3Engine` bufferiza near/far en frames de 10 ms (160 muestras) antes de
  llamar a `AudioProcessor.process`, garantizando la alineación correcta
  independientemente del tamaño de bloque del micrófono (512).
- La ganancia digital ×8 se aplica **después** del AEC3 (para el VAD/STT),
  no antes, para no saturar ni desalinear near/far.

## Controlador de interrupciones

`InterruptionController.process_block` se llama por bloque durante SPEAKING:

- **Voz activa** = `speech_prob >= 0.5` (WebRTC espectral) **y**
  `clean_rms >= 0.008` (señal post-AEC3).
- **Confirmación**: la voz debe sostenerse `confirm_ms` (180 ms) para
  disparar el barge-in.
- **Reset**: si la voz cesa, el contador se reinicia.
- **Doble habla**: `near_rms > 1.8 × far_rms` refuerza la confirmación.
- No usa la palabra «JARVIS» ni ventanas de calentamiento arbitrarias.

Al confirmar, `_on_fd_interruption`:
- invalida la generación (`AudioGeneration.cancel`),
- detiene la reproducción (`stop_playback`),
- pone `_speak_cancel`,
- transita a LISTENING.

## Invalidación por generaciones

`AudioGeneration` asigna un ID incremental por respuesta hablada
(`begin_speaking`). Cada chunk del streaming comprueba
`generations.is_current(gen)` antes de reproducirse; si el usuario
interrumpió, la generación queda cancelada y ningún fragmento tardío de la
respuesta anterior se reproduce. Esto complementa `_speak_cancel` y
`stop_playback` (estilo Amadeus playback epochs).

## Activación

- `VoiceConfig.full_duplex_engine = True` (persistido en
  `data/voice_config.json`, expuesto en `/voice/config`).
- Requiere **reinicio** del backend para crear el motor.
- Si está en `False`, se usa el camino legado NLMS (sin cambios).
- Con el motor activo, el barge-in legado NLMS/VAD se desactiva (un único
  controlador de interrupciones).

## Telemetría

- `GET /voice/diag?seconds=N` devuelve el ring buffer por bloque +
  `full_duplex.telemetry()` (AEC3 process_count, errores, speech_probability,
  gain_db, far_available, generation, controller stats).
- Eventos de ciclo: `fd_interrupt`, `fd_generation_invalidated`.

## Archivos

- **Nuevo**: `backend/voice/full_duplex.py` (AEC3Engine, FarEndBuffer,
  AudioGeneration, InterruptionController, FullDuplexEngine).
- **Modificado**: `backend/voice/audio.py` (listener de referencia far),
  `backend/voice/manager.py` (integración + config + telemetría),
  `backend/api/main.py` (`/voice/diag` + `/voice/config`).
- **Tests**: `tests/test_full_duplex.py`.

## Pruebas

- `tests/test_full_duplex.py`: 37 tests (continuidad, reloj far, DSP
  sintético, interrupción, generaciones, integración VoiceManager).
- Suite de voz/turnos: 254 passed.
- Suite completa: 688 passed, 0 failed.

## MARK 7.1 — Corrección de defectos críticos de la auditoría

La auditoría MARK 7 marcó el motor como NO LISTO por dos defectos
críticos. MARK 7.1 los corrige y amplía las pruebas.

### Defecto 1 — Continuidad del buffer AEC3 (CRÍTICO)

`AEC3Engine.process` sobrescribía `_out_buf` en cada llamada en lugar de
acumularlo, perdiendo muestras procesadas y devolviendo ceros artificiales
cuando el bloque de entrada no era múltiplo de 160.

**Corrección**: `_out_buf` es ahora un FIFO que se acumula y se consume
exactamente `near.size` muestras por llamada. Un "colchón" de
`PRIME_FRAMES=4` frames de silencio procesados en `reset()` absorbe el
redondeo del framing (512 no es múltiplo de 160). Resultado: salida de
exactamente el mismo tamaño que la entrada, sin pérdidas, duplicados ni
ceros internos. Se añadió `underflow_count` para detectar cualquier
underflow residual.

### Defecto 2 — Reloj de referencia far (CRÍTICO)

`FarEndBuffer` era un búfer circular por eventos de escritura: durante
silencios/pausas TTS no recibía pushes y `get_block` devolvía el último
bloque antiguo repetido, desalineando la referencia far respecto al near.

**Corrección**: `FarEndBuffer` ahora indexa por **tiempo de reloj**
(`time.monotonic()`). Cada trozo far se almacena con su timestamp de
emisión (callback de salida). `get_block(n, end_ts)` devuelve las `n`
muestras far de la ventana temporal `[end_ts - delay - n/sr, end_ts -
delay]`; los huecos sin reproducción devuelven **ceros** en la posición
temporal correcta. El mic y el altavoz comparten `time.monotonic()` del
mismo proceso, por lo que los timestamps son comparables. `AudioManager`
ahora pasa el timestamp al listener de referencia.

### Otros cambios MARK 7.1

- `InterruptionController`: `playing` ahora se usa para la doble habla
  (solo tiene sentido con far != 0); eliminado `max_confirm_ms` (código
  muerto inalcanzable).
- Invalidación Fish: `_speak_streaming` y `_run_query_stream` capturan la
  generación y la verifican antes de cada reproducción y en `_put`, de
  modo que una generación cancelada nunca emite audio ni encola
  fragmentos tardíos.
- Config: `/voice/config` POST informa explícitamente que
  `full_duplex_engine` requiere reinicio y expone `full_duplex_active`
  (estado real) en GET y POST.
- Telemetría: sin acceso a privados; añadidos `aec_underflow_count`,
  `out_buf_samples`, `near_buf_samples`, `far_chunks`.
- Test preexistente `test_voice_config`: causa raíz = `VoiceManager`
  persistía la config en `data/voice_config.json` hardcodeado en lugar del
  `data_dir` configurado, contaminando los tests con la config real del
  usuario (`wake_word='yarvis'`). Se añadió `config_path` a
  `VoiceManager` y se pasa `settings.data_dir / "voice_config.json"` desde
  `main.py`. No se alteró el test.

### Resultados numéricos de continuidad (stub identidad)

| block_size | muestras in | muestras out | max_err (tras colchón) | underflow |
|---|---|---|---|---|
| 160  | 1120   | 1120   | 0.0 | 0 |
| 320  | 2240   | 2240   | 0.0 | 0 |
| 480  | 3360   | 3360   | 0.0 | 0 |
| 512  | 3584   | 3584   | 0.0 | 0 |
| 640  | 4480   | 4480   | 0.0 | 0 |
| 1024 | 7168   | 7168   | 0.0 | 0 |
| 2048 | 14336  | 14336  | 0.0 | 0 |

La salida es idéntica a la entrada tras el colchón de 640 muestras
(40 ms de silencio procesado). Sin pérdidas, duplicados ni ceros internos.

### Pruebas DSP (SINTÉTICAS — no demuestran calidad acústica real)

Señales armónicas con vibrato (no voz real). Escenario: `far` = voz de
JARVIS, `near` = eco retardado/atenuado de `far` + voz de usuario.

- Eco solamente: residual atenuado (< 70% del near) tras convergencia.
- Doble habla: voz del usuario conservada (RMS > 1e-3).
- Far en silencio + near con voz: la voz pasa.
- Reset de sesión: el motor sigue funcionando sin error.

### Limitaciones que aún requieren hardware real

- Ajuste de `aec3_delay_ms` según la latencia real del dispositivo.
- Umbrales del controlador con voz real.
- Prueba física de interrupciones naturales.
- Las pruebas DSP son sintéticas; no sustituyen una medición en sala.

## MARK 7.2 — Sincronización near y validación DSP

### FASE 1 — Reloj near basado en timestamps

**Problema (auditoría MARK 7.1)**: `AEC3Engine` fijaba `_t0` en la primera
llamada y calculaba el tiempo near por conteo de muestras
(`_t0 + _framed_abs/sr`). Si el callback de entrada descartaba un bloque
(`audio.py` retornaba sin llamar al callback cuando `status` era no-cero),
near avanzaba más lento que el reloj de pared y `end_ts` se atrasaba,
desalineando near/far.

**Solución**:
- `audio.py::_on_audio` ya NO descarta bloques con `status`. Entrega
  `(bloque, timestamp, status)` al callback, donde `timestamp` es
  `time.monotonic()` al inicio del callback (≈ fin de la captura del
  bloque). `time_info.input_buffer_ada` no se usa porque es reloj de
  dispositivo, no monotónico de pared.
- `manager._on_audio_block` acepta `timestamp`/`status` (opcionales, para
  no romper tests existentes) y calcula `block_end_ts` y
  `discontinuity` (overflow/xrun vía `_input_discontinuity`).
- `FullDuplexEngine.process_block` y `AEC3Engine.process` aceptan
  `block_end_ts` y `discontinuity`.
- `AEC3Engine` mantiene `_near_segs`: segmentos `[n_restantes, front_ts]`
  que mapean cada muestra near a su `time.monotonic()`. `_pop_frame()`
  interpola el `end_ts` de cada frame de 160 desde los segmentos, sin
  reloj open-loop.

**Detección de discontinuidades**: en régimen estable el primer sample del
bloque nuevo está a `1/sr` del último sample del bloque previo. Si
`dt > 1/sr + gap_tolerance_s` (hueco) o `dt < 1/sr - gap_tolerance_s`
(solape) o `discontinuity=True` (overflow), se realinea: se descarta el
resto parcial `< FRAME` muestras (<10 ms) que precede a la discontinuidad
y se empieza un segmento nuevo. **NO se reinicia AEC3** (se preserva la
convergencia del filtro adaptativo). La pérdida es acotada (<10 ms en el
borde de la discontinuidad) y justificada: no se pueden formar frames que
crucen un hueco temporal sin asociar far de otro instante.

**Métricas**: `gap_count` y `discontinuity_count` en telemetría.

**Pruebas** (`tests/test_full_duplex.py`, 9 tests deterministas):
captura continua, 1 bloque perdido, varios bloques perdidos, overflow
informado, pausa de captura, recuperación tras discontinuidad,
correspondencia temporal near/far a través del hueco, y no-avance del
reloj en muestras perdidas.

### FASE 2 — Pruebas DSP cuantitativas (SINTÉTICAS)

Señales: armónicos + vibrato + ruido blanco deterministas (`_voice_like`).
**NO representan acústica real.** Umbrales con margen sobre lo medido.

| Escenario | Métrica | Medido | Umbral | Resultado |
|---|---|---|---|---|
| Eco solamente (3 retardos/niveles) | ERLE dB | ~38 dB | > 20 dB | OK |
| Eco sin referencia far | ERLE dB | ~12 dB | < 20 dB | OK (línea base) |
| Voz usuario sola (sin NS/HPF) | ratio RMS out/in | ~0.99 | > 0.8 | OK |
| Doble habla (sin NS) | energía DT/user-only | ~0.275 | > 0.15 | OK |
| Doble habla (sin NS) | correlación con lag | ~0.55 | > 0.4 | OK |
| Desync far +0.5 s | ERLE correcto vs shift | 38.8 -> 21.6 dB | drop > 5 dB | OK |
| Pausa far + reset | voz pasa tras reset | RMS > 1e-3 | > 1e-3 | OK |
| Variación de nivel | ERLE 2ª mitad | > 15 dB | > 15 dB | OK |

**Limitaciones documentadas**:
- La señal sintética es clasificada como ruido por WebRTC NS (atenuación
  ~12 dB en voz sola con NS activado). Por eso los tests de voz/doble
  habla desactivan NS/HPF para aislar el cancelador de eco.
- AEC3 atenúa la señal near durante doble habla (supresor de eco): la
  energía de la voz del usuario se reduce a ~27% (sin NS). Es comportamiento
  conocido del supresor, no un defecto del buffer.
- El eco sintético es puramente retardado/atenuado (sin reverberación ni
  doble camino); el ERLE real en sala será menor.
- La correlación de doble habla requiere compensación de lag (el AEC3
  introduce retardo de filtrado).

### FASE 3 — Calibración de latencia (`aec3_delay_ms`)

`aec3_delay_ms` debe cubrir: latencia del buffer de salida + retardo
acústico altavoz→micrófono. Es un valor fijo no medido; se calibra con
hardware real.

**Procedimiento reproducible**:

1. **Emitir referencia**: reproducir por el altavoz configurado una señal
   de prueba conocida, p. ej. un barrido logarítmico o un impulso
   repetido (clic) cada 100 ms durante ~2 s. Usar el propio
   `AudioManager.play()` para que la referencia far se alimente por el
   callback de salida real.
2. **Capturar por micrófono**: con el motor full-duplex activo (o un
   `AudioManager.start_capture` simple), grabar la señal del micrófono
   durante la reproducción. Guardar el buffer near (16 kHz) y el buffer
   far (referencia de salida) alineados por `time.monotonic()`.
3. **Estimación por correlación cruzada**: para cada par (far, near),
   calcular la correlación cruzada y localizar el lag de máximo. El lag
   (en muestras) convertido a ms da la latencia total altavoz→mic.
   ```
   lag_samples = argmax correlate(near, far)
   latency_ms = lag_samples * 1000 / 16000
   ```
4. **Separar latencia de dispositivo y acústica** (en lo posible):
   - Latencia de dispositivo de salida ≈ buffer del OutputStream +
     latencia WASAPI/Realtek (típicamente 10-40 ms). Se puede estimar
     reproduciendo el clic y midiendo el tiempo entre el callback de
     salida (`_ref_append`) y la primera muestra audible (difícil sin
     instrumentación; aproximar con el tamaño del buffer de salida).
   - Retardo acústico = distancia altavoz→mic / 343 m/s. Para 1 m ≈ 2.9 ms.
   - `aec3_delay_ms` ≈ latencia_dispositivo_salida + retardo_acústico.
5. **Convertir a configuración**: ajustar `aec3_delay_ms` en
   `/voice/config` (POST) o `data/voice_config.json`. **No modificar
   automáticamente** sin autorización del usuario.
6. **Repetir**: la medición es repetible; promediar 3-5 mediciones para
   reducir varianza. Verificar que el ERLE sintético/real mejora con el
   valor calibrado.

**Nota**: si la calibración necesita hardware real, este procedimiento
queda documentado y NO se simula un resultado. No se ejecuta en CI.

### FASE 4 — Regresiones

- `tests/test_full_duplex.py`: **54 passed** (37 previos + 17 nuevos).
- Suite de voz/turnos/loop-guard/tts-streaming: **320 passed**.
- Suite completa: **704 passed, 1 failed**.

El único fallo es `test_conversational_suite.py::test_context_name`, un
flake de aislamiento **preexistente y no relacionado** con voz: usa el
proveedor de cerebro `echo` (chat), pasa en aislamiento y falla solo al
ejecutarse junto a sus tests hermanos en el mismo archivo (estado
compartido del fixture `client`). No toca `full_duplex.py`, `audio.py` ni
`manager.py`. No se alteró el test.

Verificado que siguen funcionando: cancelación por generación Fish
(`test_vm_fd_generation_invalidated_blocks_late_fragment`), reproducción
sin fragmentos antiguos, wake word, push-to-talk, entrada de micrófono
continua durante SPEAKING y transiciones de estado (suite de voz/turnos).

## MARK 7.4 — Preparación de calibración física controlada

Herramientas de diagnóstico reproducibles. **NO modifican parámetros de
producción** (`aec3_delay_ms`, umbrales de interrupción, NS, HPF, Fish,
Whisper, wake word, PTT intactos).

### Módulos nuevos

- `backend/voice/temporal_diag.py` — `TemporalTelemetry`: telemetría
  acotada y no bloqueante de callbacks (intervalos, jitter con
  percentiles, overflow/underflow/priming de PortAudio, bloques/frames,
  tiempo de procesamiento, tiempos PortAudio en crudo sin mezclar con
  monotonic).
- `backend/voice/clock_sync.py` — `ClockMapper`: mapeo lineal aislado
  PortAudio↔monotonic por mínimos cuadrados. Reporta offset, deriva
  (ppm), residual RMS/máx y flag `ready`. **NO integrado en producción**;
  solo para diagnóstico. Requiere validación de estabilidad en hardware.
- `backend/voice/xcorrelate.py` — `estimate_delay` / `estimate_delay_multi`:
  estimación de retardo por correlación cruzada FFT, con confianza y
  detección de ambigüedad. Puro numpy, determinista.

### Scripts nuevos

- `scripts/calibrate_aec3.py` — calibración de latencia altavoz→mic.
- `scripts/measure_voice_preservation.py` — validación de conservación de
  voz (escenarios A-D).

### Comandos

```powershell
# Listar dispositivos (sin reproducir nada)
.\.venv\Scripts\python.exe scripts/calibrate_aec3.py

# Medir retardo (reproduce sonido; pide confirmación)
.\.venv\Scripts\python.exe scripts/calibrate_aec3.py --go --repeats 5

# Medir y guardar audio crudo (privacidad: off por defecto)
.\.venv\Scripts\python.exe scripts/calibrate_aec3.py --go --repeats 5 --save-audio

# Validación de voz, escenario C (doble habla, usuario habla)
.\.venv\Scripts\python.exe scripts/measure_voice_preservation.py --go --scenario C --save-audio

# Todos los escenarios
.\.venv\Scripts\python.exe scripts/measure_voice_preservation.py --go --scenario all
```

### Qué se puede medir con el hardware actual

- Retardo total observado altavoz→mic (correlación cruzada del barrido).
- Jitter real del callback de entrada/salida (intervalos + percentiles).
- Overflow/underflow/priming reportados por PortAudio.
- RMS antes/después de AEC3+NS+HPF por escenario (offline sobre grabaciones).
- Atenuación en dB y correlación por escenario.
- Traza de latencia de interrupción (timestamps monotonic en
  `/voice/diag` → `latency_trace`).

### Qué requiere intervención física

- Separar latencia de salida vs retardo acústico vs latencia de entrada
  de forma fiable (el `ClockMapper` es best-effort; se necesita
  validación con hardware, p. ej. micrófono de referencia o distancia
  conocida + velocidad del sonido).
- Validar que `aec3_delay_ms` calibrado mejora el ERLE real en sala.
- Medir la latencia real hasta el silencio acústico del altavoz tras
  `stop_playback` (la traza da timestamps monotonic; el silencio real
  requiere observación física).
- Confirmar que NS no suprime voz real a 1-2 m.

### Latencia de interrupción (instrumentada, sin cambiar umbrales)

`VoiceManager._latency_trace` registra timestamps monotonic en:
`fd_voice_candidate` → `fd_interrupt_confirmed` →
`fd_generation_invalidated` → `fd_stop_playback_requested` →
`fd_stop_playback_done`. Expuesto en `diag_snapshot()["latency_trace"]`
(`/voice/diag`). Los deltas son medidos; la latencia hasta silencio
acústico real requiere hardware.

### Tests automatizados (sin hardware)

- `tests/test_xcorrelate.py` (12): retardos conocidos ±, ruido, DC,
  longitudes distintas, ambigüedad periódica, agregación multi.
- `tests/test_clock_sync.py` (6): ajuste lineal, deriva, residual,
  no-ready, reset, round-trip.
- `tests/test_temporal_diag.py` (7): intervalos/jitter, acotación,
  flags overflow, tiempos PortAudio crudos, proc_time, nunca lanza, reset.
- `tests/test_calibration_tools.py` (12): generación de señales,
  agregación, export JSON, métricas de voz, seguridad sin `--go`,
  dispositivo inválido, latency_trace.

### Regresiones MARK 7.4

- Suite completa: **740 passed, 0 failed** (incluye los 37 tests nuevos).
- `test_full_duplex.py`: 54 passed (sin cambios).
- Suite de voz/turnos/cancelación/streaming: 355 passed.

### Confirmación

**No se modificaron** `aec3_delay_ms`, `confirm_ms`,
`speech_prob_threshold`, `clean_rms_threshold`, NS, HPF, Fish, Whisper,
wake word, Push-to-Talk, ni el motor full-duplex. Los scripts no
auto-ejecutan pruebas físicas y no guardan audio sin `--save-audio`.

---

## MARK 7.5 — Gestión de dispositivos y calibración por combinación

### Objetivo

Separar la selección de **micrófono** y **salida** de forma independiente,
hacer que la salida siga el dispositivo predeterminado de Windows en
caliente, y mantener una calibración AEC3 independiente por cada
combinación mic+salida.

### Componentes nuevos

- `backend/voice/device_manager.py`
  - `classify_mic(name)`: clasifica micrófonos por tokens robustos
    (`aver` | `intel` | `other`). No asume unicidad del nombre.
  - `DeviceManager`: listado, resolución por `stable_id`, selección de
    micrófono (`auto` prefiere AVerMedia → Intel → cualquier entrada;
    `aver`/`intel` fuerzan esa clase con fallback; `manual`/`system`).
  - `DeviceWatcher`: detecta cambios del predeterminado de Windows y de la
    lista de dispositivos. Usa notificaciones nativas `pycaw`
    (`IMMNotificationClient`) cuando están disponibles; si no, sondeo de
    `sounddevice.default.device` cada 1 s.
- `backend/voice/calibration_store.py`
  - `CalibrationProfile` + `CalibrationStore`: perfiles AEC3 persistidos en
    `data/aec3_calibrations.json` (esquema versionado). Identificados por
    `combination_id` = hash de (mic stable_id, out stable_id, sample_rate,
    hostapi_in, hostapi_out). Nunca por índice numérico de PortAudio.
- `backend/voice/full_duplex.py`
  - `FarEndBuffer.set_delay_ms`, `AEC3Engine.set_delay_ms`,
    `FullDuplexEngine.set_aec_delay_ms` y `reset_far`: cambio de retardo en
    caliente preservando la convergencia del filtro AEC3.
- `backend/voice/audio.py`
  - `AudioManager.clear_reference()`: invalida el búfer de referencia far
    al cambiar de salida.

### Integración en `VoiceManager`

- `VoiceConfig` añade `mic_preference` (`auto`|`aver`|`intel`) y
  `output_follow_windows` (bool). Ambos persistidos.
- `_apply_devices()` resuelve mic y salida de forma independiente y aplica
  `set_devices`. `_apply_calibration_profile()` busca el perfil de la
  combinación activa y aplica `aec3_delay_ms` al motor full-duplex (o marca
  `pending` si no existe). Nunca reutiliza silenciosamente la calibración
  de otra combinación.
- `_handle_output_change()`: al cambiar el predeterminado de Windows,
  detiene la reproducción en curso, invalida la referencia far, reconfigura
  el stream de salida, actualiza la calibración y registra el evento. Solo
  actúa si `output_follow_windows` y el modo no es `manual`.
- `_handle_input_change()`: re-resuelve el micrófono y reinicia la captura
  si está en modo `auto`/`system` (no `manual`/`aver`/`intel` explícito).
- `device_status()` y `calibration_status()` exponen el estado para UI y
  diagnóstico.

### API

- `GET /voice/devices/status`: estado completo (mic activo, salida
  predeterminada de Windows, salida usada, calibración, watcher).
- `GET /voice/calibration`: estado de calibración de la combinación activa.
- `GET /voice/calibration/profiles`: lista de perfiles guardados.
- `POST /voice/config` acepta `mic_preference` y `output_follow_windows`.

### UI

- Vista CONTROL: selector "MICRÓFONO PREFERIDO" (Automático / AVerMedia /
  Intel) y tarjeta "CALIBRACIÓN AEC3" con estado, retardo y confianza.
- Vista DISPOSITIVOS: lista enriquecida con tipo de micrófono, dispositivo
  activo, predeterminado de Windows y estado de calibración.

### Calibración (`scripts/calibrate_aec3.py`)

- Selección por `--mic` (stable_id | `aver` | `intel` | `auto` | índice) y
  `--output` (stable_id | `system` | índice). Compatibilidad con los índices
  legacy `--device-in`/`--device-out`.
- `--save-profile`: guarda el resultado como perfil de calibración para la
  combinación mic+salida. Solo si no hubo aborto por cambio de salida, la
  confianza >= `--min-confidence` (default 0.5) y el retardo es válido.
- Detecta cambios del predeterminado de salida durante la medición y aborta
  de forma segura (no guarda perfil).
- No modifica `aec3_delay_ms` de producción automáticamente.

### Dependencia nueva

- `pycaw` (solo Windows): notificaciones nativas de cambio de dispositivo de
  audio (`IMMNotificationClient`). Justificada porque el sondeo de
  `sounddevice.default.device` no es fiable en todos los escenarios y la
  tarea exige notificaciones nativas cuando sea viable. En otras
  plataformas se usa sondeo como respaldo.

### Tests

- `tests/test_device_manager.py`: clasificación, selección de micrófono,
  resolución, watcher (sondeo y fallback sin pycaw).
- `tests/test_calibration_store.py`: combinación_id, persistencia,
  invalidación, aislamiento por combinación, archivo corrupto.
- `tests/test_device_switching.py`: selección de micrófono, salida que
  sigue Windows, transición segura de salida, calibración por combinación,
  invalidación de referencia far, modo manual ignorado, sin salida
  utilizable.

### Confirmación MARK 7.5

**No se modificaron** los umbrales de producción (`confirm_ms`,
`speech_prob_threshold`, `clean_rms_threshold`, NS, HPF, AGC), Fish,
Whisper, wake word, Push-to-Talk, ni la lógica de interrupciones del motor
full-duplex. El cambio de `aec3_delay_ms` solo ocurre cuando existe un
perfil de calibración válido para la combinación activa; en caso contrario
se mantiene el valor provisional y se marca `pending`.
