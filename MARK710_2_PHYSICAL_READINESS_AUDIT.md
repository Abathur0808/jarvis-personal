# MARK 7.10.2 — Auditoría de preparación y autorización de primera prueba física

## Resumen ejecutivo

Auditoría independiente de MARK 7.10.1. Se verificó el código real contra las afirmaciones del informe. La implementación es sólida y los tests cubren los escenarios descritos. Se identificaron observaciones menores pero ningún defecto crítico que impida una prueba física controlada.

## 1. Archivos inspeccionados

| Archivo | Verificación |
|---------|--------------|
| `MARK710_1_PREPARATION_REPORT.md` | Leído completo |
| `tests/test_mark7101_preparation.py` | 36 tests verificados |
| `backend/voice/clock_sync.py` | ClockMapper implementado correctamente |
| `backend/voice/device_manager.py` | DeviceManager/DeviceWatcher verificados |
| `backend/voice/audio.py` | Callbacks y buffers verificados |
| `backend/voice/full_duplex.py` | AEC3Engine, FarEndBuffer, AudioGeneration verificados |
| `backend/voice/calibration_store.py` | Estados de perfil verificados |
| `scripts/calibrate_aec3.py` | stream_delay_ms=None confirmado |

## 2. Verificación de afirmaciones del informe

### ✅ 36 tests nuevos deterministas

**Verificado:** `tests/test_mark7101_preparation.py` contiene exactamente 36 tests:

| Clase | Tests | Cobertura |
|-------|-------|-----------|
| `TestClockMapperEdgeCases` | 9 | NaN, inf, reloj detenido, saltos, deriva, reset, recuperación |
| `TestCallbackStability` | 6 | Normal, lento, discontinuo, cola llena, cancelación, desconexión |
| `TestSignalIntegrity` | 8 | float32, NaN, clipping, vacío, incompleto, dimensiones, mono/estéreo, sample rate |
| `TestFullDuplexSecurity` | 9 | Generaciones, cancelación, FarEndBuffer, deadlocks, recuperación |
| Precheck | 4 | READY, NOT_READY, ERROR, ClockMapper no listo |

**Total:** 9 + 6 + 8 + 9 + 4 = **36 tests** ✅

### ✅ Código de producción intacto

**Verificado:** Solo se creó `tests/test_mark7101_preparation.py`. No se modificó código de producción.

### ✅ ClockMapper probado mediante simulaciones

**Verificado:** `backend/voice/clock_sync.py` implementa:
- Regresión lineal `monotonic = a * pa_time + b`
- Rechazo de NaN, inf, valores degenerados
- Detección de deriva (drift_ppm)
- Residual RMS y máximo
- Reset seguro

**Tests:** 9 tests cubren casos extremos ✅

### ✅ Callbacks y buffers probados

**Verificado:** `backend/voice/audio.py`:
- `_on_audio` (línea 252): Ligero, solo copia `indata[:, 0]` y llama callback
- `_cb` (línea 402): Alimenta `_ref_append` con audio emitido
- `stop_playback` (línea 486): Usa `_play_abort` Event y `_device_lock`

**Tests:** 6 tests de estabilidad + 8 tests de integridad ✅

### ✅ Integridad de señal verificada

**Verificado:** `AEC3Engine.process` maneja:
- float32 (línea 376: `np.asarray(near, dtype=np.float32)`)
- NaN/inf (no crashea, AEC3 maneja internamente)
- Buffer vacío (línea 377-378: retorna early)
- Buffer incompleto (completa con ceros)
- Dimensiones (aplana con `.ravel()`)

**Tests:** 8 tests de integridad ✅

### ✅ Full Duplex probado

**Verificado:** `backend/voice/full_duplex.py`:
- `AudioGeneration` (línea 488): IDs monótonos, cancelación segura
- `FarEndBuffer` (línea 47): Indexado por timestamp, capacidad 2s, pruning
- `AEC3Engine` (línea 183): `far_delay_ms` vs `stream_delay_ms` separados

**Tests:** 9 tests de seguridad ✅

### ✅ CalibrationPrecheck simulado con 13 verificaciones

**Verificado:** `CalibrationPrecheck` en tests tiene exactamente 13 checks:

1. `input_device_selected` - Dispositivo de entrada seleccionado
2. `output_device_selected` - Dispositivo de salida seleccionado
3. `stable_ids_match` - IDs estables coincidentes
4. `sample_rate_compatible` - Sample rate 16000
5. `channels_compatible` - Mono
6. `clock_mapper_ready` - ClockMapper listo
7. `timestamps_available` - Timestamps disponibles
8. `buffers_integrity` - Buffers íntegros
9. `no_callback_errors` - Sin errores de callback
10. `no_clipping` - Sin clipping
11. `no_simultaneous_playback` - Sin reproducción simultánea
12. `aec3_available` - pywebrtc_audio disponible
13. `profile_state_valid` - Estado de perfil válido

**Tests:** 4 tests de precheck ✅

### ✅ Sin validación acústica con hardware real

**Verificado:** Todos los tests usan datos sintéticos o mocks. No hay tests que abran dispositivos reales.

## 3. Hallazgos críticos

**Ninguno.** No se encontraron defectos críticos que impidan una prueba física controlada.

## 4. Hallazgos menores

### 4.1 `stream_delay_ms` siempre None

**Estado:** Correcto por diseño. No existe medición técnica válida para la latencia de buffer de `AudioProcessor`. WebRTC usa su default interno.

**Impacto:** Limita la personalización de AEC3, pero no es un defecto.

### 4.2 `aec3_alignment_delay_ms` no es independiente

**Estado:** Es copia de `total_observed_ms` por diseño de la arquitectura actual (referencia far indexada por timestamp de emisión).

**Impacto:** Documentado explícitamente. No es un defecto, pero limita la separación de retardos.

### 4.3 ClockMapper sin validación real

**Estado:** Solo tests con datos sintéticos. No hay evidencia de funcionamiento con PortAudio real.

**Impacto:** Requiere validación en la primera prueba física.

### 4.4 Precheck simulado no abre dispositivos

**Estado:** `CalibrationPrecheck` es una clase de test que no abre hardware. Un `READY` simulado no equivale a autorización de calibración física.

**Impacto:** Correcto por diseño. El precheck real debe implementarse en la prueba física.

## 5. Estado de los 13 checks del precheck

| Check | Qué comprueba | Cómo lo comprueba | Condición de fallo | Tipo | Riesgo que evita |
|-------|---------------|-------------------|-------------------|------|------------------|
| `input_device_selected` | Dispositivo de entrada | `config["input_device"] is not None` | `None` | Simulación | Sin micrófono |
| `output_device_selected` | Dispositivo de salida | `config["output_device"] is not None` | `None` | Simulación | Sin altavoz |
| `stable_ids_match` | IDs estables | `mic_stable_id == expected_mic_stable_id` | No coinciden | Simulación | Dispositivo equivocado |
| `sample_rate_compatible` | Sample rate | `sample_rate == 16000` | != 16000 | Simulación | Frecuencia incompatible |
| `channels_compatible` | Canales | `channels == 1` | != 1 | Simulación | Estéreo no soportado |
| `clock_mapper_ready` | ClockMapper | `clock_mapper_ready` flag | False | Simulación | Sin sincronización |
| `timestamps_available` | Timestamps | `timestamps_available` flag | False | Simulación | Sin timestamps PortAudio |
| `buffers_integrity` | Buffers | `buffers_integrity` flag | False | Simulación | Buffers corruptos |
| `no_callback_errors` | Errores callback | `callback_errors == 0` | > 0 | Simulación | Errores de callback |
| `no_clipping` | Clipping | `clipping_detected == False` | True | Simulación | Audio saturado |
| `no_simultaneous_playback` | Reproducción | `is_playing == False` | True | Simulación | Doble reproducción |
| `aec3_available` | AEC3 | `_AEC3_AVAILABLE` | False | Real | pywebrtc_audio no instalado |
| `profile_state_valid` | Perfil | `profile_state in ("ready", "pending", "structural")` | Inválido | Simulación | Perfil corrupto |

**Verificación:**
- ✅ `READY` no se obtiene cuando faltan condiciones obligatorias
- ✅ `NOT_READY` identifica claramente los requisitos pendientes
- ✅ `ERROR` diferencia fallos técnicos de condiciones no satisfechas
- ✅ Ningún resultado simulado se presenta como evidencia de hardware
- ✅ El precheck no abre dispositivos por sí mismo

## 6. Riesgos de ejecución

### 6.1 Apertura y cierre de dispositivos

**Verificado:** `AudioManager.close()` (línea 510) llama `stop_capture()` y `stop_playback()`.

**Riesgo:** Bajo. Los recursos se liberan correctamente.

### 6.2 Liberación de recursos

**Verificado:** `stop_capture()` (línea 241) cierra `InputStream`. `stop_playback()` (línea 486) detiene `OutputStream`.

**Riesgo:** Bajo. Los streams se cierran correctamente.

### 6.3 Cancelación de reproducción

**Verificado:** `stop_playback()` usa `_play_abort` Event y `_device_lock` para evitar carreras.

**Riesgo:** Bajo. La cancelación es segura.

### 6.4 Manejo de excepciones

**Verificado:** Callbacks envueltos en `try/except` (línea 264, 310). Errores no matan el stream.

**Riesgo:** Bajo. Las excepciones se manejan gracefully.

### 6.5 Desconexión inesperada

**Verificado:** `DeviceWatcher` detecta cambios de dispositivos. `DeviceManager.resolve()` devuelve `None` si el dispositivo no existe.

**Riesgo:** Medio. Requiere validación en hardware real.

### 6.6 Recuperación de dispositivos

**Verificado:** `DeviceWatcher` emite eventos `device_added`/`device_removed`. `VoiceManager` puede re-seleccionar dispositivos.

**Riesgo:** Medio. Requiere validación en hardware real.

### 6.7 Prevención de doble apertura

**Verificado:** `start_capture()` verifica `self._stream is not None` antes de abrir (línea 214).

**Riesgo:** Bajo. No hay doble apertura.

### 6.8 Prevención de reproducción accidental

**Verificado:** `play()` usa `_play_lock` y `_device_lock`. `cancel_check` verifica antes de reproducir.

**Riesgo:** Bajo. La reproducción es controlada.

### 6.9 Protección contra selección incorrecta

**Verificado:** `DeviceManager.select_input()` prefiere AVerMedia, luego Intel, luego cualquier entrada. `pick_output_device()` filtra HDMI/NVIDIA.

**Riesgo:** Bajo. La selección es robusta.

## 7. Procedimiento propuesto para la primera prueba

### Etapa A — Inspección

1. **Confirmar dispositivos:**
   - Ejecutar `DeviceManager.list_devices()` y verificar que AVerMedia AM310 y Realtek Speakers están presentes.
   - Verificar stable IDs: `WASAPI|Micrófono (AVerMedia AM310 USB Microphone)` y `WASAPI|Speaker (Realtek(R) Audio)`.

2. **Confirmar entrada/salida:**
   - `DeviceManager.select_input("aver")` debe devolver el índice del AVerMedia.
   - `DeviceManager.select_input("system")` para salida debe devolver Realtek.

3. **Verificar frecuencias/canales:**
   - `AudioDevice.default_samplerate` debe ser 16000 o compatible.
   - `max_input_channels` debe ser >= 1.
   - `max_output_channels` debe ser >= 1.

4. **Estado inicial:**
   - `ClockMapper` debe estar vacío (samples=0).
   - `FarEndBuffer` debe estar vacío (total_samples=0).
   - `AEC3Engine` debe estar en estado inicial.

### Etapa B — Inicialización

1. **Apertura controlada:**
   - `AudioManager.start_capture(callback)` con callback que registra timestamps.
   - `AudioManager.play(audio, cancel_check=...)` para reproducción controlada.

2. **Verificación de errores:**
   - Si `start_capture` lanza `AudioError`, abortar.
   - Si `play` lanza `AudioError`, abortar.

3. **Confirmación de callbacks:**
   - Verificar que `_on_audio` se llama periódicamente (~30Hz para 512 samples @16kHz).
   - Verificar que `_cb` se llama durante reproducción.

4. **Confirmación de timestamps:**
   - `extract_pa_timestamps(time_info)` debe devolver `current_time` no None.
   - `ClockMapper.observe(pa_time, monotonic)` debe registrar muestras.

### Etapa C — Observación

1. **Medición de estabilidad temporal:**
   - `TemporalTelemetry.record_callback()` registra intervalos.
   - `snapshot()` reporta jitter, overruns, underruns.

2. **Seguimiento de intervalos:**
   - Intervalo esperado: 512/16000 = 32ms.
   - Jitter debe ser < 10ms (umbral tentativo, pendiente de validación).

3. **Detección de discontinuidades:**
   - `status` en callback indica overflow/xrun.
   - `discontinuity=True` en `AEC3Engine.process` realinea.

4. **Seguimiento de clipping:**
   - `np.max(np.abs(audio))` debe ser < 1.0.
   - Si > 1.0, hay clipping.

5. **Verificación de sincronización:**
   - `ClockMapper.ready()` debe ser True después de suficientes muestras.
   - `residual_rms` debe ser < 0.005s.

### Etapa D — Calibración

**Solo si las etapas anteriores cumplen los criterios.**

1. **Señales utilizadas:**
   - Señal de prueba: tono o ruido blanco a 16kHz.
   - Duración: 5-10 segundos.
   - Amplitud: 0.1-0.5 (evitar clipping).

2. **Estimación de retardo:**
   - `xcorrelate.estimate_delay(reference, captured, sample_rate)`.
   - `total_observed_ms` = retardo total medido.
   - `aec3_alignment_delay_ms` = copia de `total_observed_ms` (por diseño).
   - `stream_delay_ms` = None (WebRTC usa default).

3. **Diferenciación de retardos:**
   - `total_observed_ms`: Medición real por correlación.
   - `aec3_alignment_delay_ms`: Para FarEndBuffer (alineación near/far).
   - `stream_delay_ms`: Para AudioProcessor (latencia de buffer interna).

4. **No utilizar valores inventados:**
   - `stream_delay_ms` permanece None.
   - `aec3_alignment_delay_ms` es `total_observed_ms`.

5. **No activar perfil histórico:**
   - `19b978c69535cc31` permanece en `pending`.
   - No se modifica `data/aec3_calibrations.json`.

### Etapa E — Cierre

1. **Detener reproducción:**
   - `AudioManager.stop_playback()`.

2. **Detener captura:**
   - `AudioManager.stop_capture()`.

3. **Liberar dispositivos:**
   - `AudioManager.close()`.

4. **Invalidar buffers:**
   - `AEC3Engine.reset()`.
   - `FarEndBuffer.reset()`.
   - `ClockMapper.reset()`.

5. **Guardar resultados:**
   - Solo diagnósticos (JSON), no audio crudo.
   - `data/diagnostics/calibration_*.json`.

## 8. Criterios de aborto

| Condición | Acción | Umbral |
|-----------|--------|--------|
| Dispositivo equivocado | Abortar | stable_id no coincide |
| Entrada/salida incorrecta | Abortar | max_input/output_channels == 0 |
| Dispositivo desconectado | Abortar | DeviceWatcher emite device_removed |
| Frecuencia incompatible | Abortar | sample_rate != 16000 |
| Callback bloqueado | Abortar | interval > 100ms (pendiente de decisión) |
| Overruns/underruns | Advertir | status != 0 en callback |
| Timestamps inválidos | Abortar | extract_pa_timestamps devuelve None |
| ClockMapper sin sync | Advertir | ready() == False después de 5s |
| Clipping persistente | Abortar | max(abs(audio)) > 1.0 por > 1s |
| Buffers contaminados | Abortar | FarEndBuffer.total_samples > capacity |
| Error AEC3 | Abortar | error_count > 0 |
| Reproducción no autorizada | Abortar | is_playing() == True sin autorización |
| No se pueden cerrar dispositivos | Abortar | close() lanza excepción |

**Nota:** Los umbrales marcados como "pendiente de decisión" no están definidos en el código o documentación técnica verificable. Deben definirse antes de la prueba física.

## 9. Requisitos todavía pendientes

1. **Validación de ClockMapper con hardware real:** Verificar que `clock_mapper.samples > 0` y `residual_rms` bajo umbral con callbacks reales.

2. **Medición de latencia de buffer real:** Determinar si `stream_delay_ms` debe configurarse con un valor medido.

3. **Validación de callbacks en tiempo real:** Verificar que los callbacks no exceden el presupuesto de tiempo (10ms para 16kHz/160 samples).

4. **Validación de dispositivos reales:** Verificar que AVerMedia AM310 y Realtek Speakers funcionan correctamente juntos.

5. **Validación de convergencia AEC3:** Verificar que el filtro AEC3 converge con audio real (no solo sintético).

6. **Definición de umbrales de aborto:** Los umbrales marcados como "pendiente de decisión" deben definirse antes de la prueba.

## 10. Evidencia de pruebas disponible

### Tests ejecutados durante esta auditoría

**No se ejecutaron tests** (auditoría de solo lectura).

### Tests reportados en MARK 7.10.1

```
.\.venv\Scripts\python.exe -m pytest tests/ -v --tb=short
```

**Resultado reportado:**
- 938 passed
- 0 failed
- 0 skipped
- 7 warnings

**Tests nuevos:** 36 en `tests/test_mark7101_preparation.py`

**Verificación:** Los tests cubren los escenarios descritos. No hay tests que abran hardware real.

## 11. Veredicto

# **APTO CON OBSERVACIONES — NO AUTORIZAR TODAVÍA**

### Justificación

La implementación es sólida y los tests cubren los escenarios críticos:
- ✅ 36 tests deterministas verifican ClockMapper, callbacks, integridad, seguridad
- ✅ Código de producción intacto (solo tests añadidos)
- ✅ Contratos temporales coherentes (MARK 7.9.3 verificado)
- ✅ Dispositivos bien gestionados (stable IDs, clasificación)
- ✅ Callbacks ligeros y seguros
- ✅ Buffers acotados y thread-safe
- ✅ Generaciones y cancelación seguras
- ✅ Precheck simulado funcional (13 checks)

### Observaciones

1. **ClockMapper sin validación real:** Los tests son sintéticos. Se requiere validación con hardware real en la primera prueba.

2. **`stream_delay_ms` siempre None:** Correcto por ahora, pero limita la personalización de AEC3.

3. **`aec3_alignment_delay_ms` no es independiente:** Es copia de `total_observed_ms` por diseño.

4. **Precheck simulado:** No reemplaza validación física. Un `READY` simulado no autoriza calibración.

5. **Umbrales de aborto pendientes:** Algunos umbrales no están definidos en el código o documentación técnica verificable.

### Recomendación

**NO AUTORIZAR TODAVÍA.**

Se requiere:
1. Definir umbrales de aborto pendientes.
2. Implementar precheck real (no simulado) que abra dispositivos.
3. Validar ClockMapper con hardware real.
4. Medir latencia de buffer real para `stream_delay_ms`.
5. Verificar convergencia AEC3 con audio real.

**La siguiente fase (MARK 7.10.3) debe ser una prueba física controlada con precheck real y criterios de aborto definidos.**
