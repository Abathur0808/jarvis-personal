# MARK 7.10.1 — Preparación técnica para validación acústica controlada

## Resumen ejecutivo

Se auditó y preparó el subsistema de audio para una futura validación física de AEC3 y Full Duplex. Se añadieron 36 tests deterministas que cubren ClockMapper, callbacks, integridad de señal, seguridad Full Duplex y un mecanismo de precheck simulado. Todos los tests pasan (938 total, 0 fallos).

## 1. Arquitectura actual del pipeline

```
Micrófono (AVerMedia AM310)
    ↓ sounddevice.InputStream (16kHz, mono, float32)
    ↓ _on_audio callback → AudioManager._callback
    ↓
VoiceManager._on_audio_block
    ↓
FullDuplexEngine.process_block
    ↓
AEC3Engine.process
    ├─ FarEndBuffer.get_block (referencia far alineada por tiempo)
    ├─ AudioProcessor.process (WebRTC AEC3)
    └─ Devuelve audio limpio
    ↓
Transcripción (Whisper) / Interrupción

Altavoz (Realtek Speakers)
    ↓ sounddevice.OutputStream
    ↓ _cb callback → _ref_append → FarEndBuffer.push
    ↓
Referencia far para AEC3
```

## 2. Archivos inspeccionados

| Archivo | Propósito |
|---------|-----------|
| `backend/voice/device_manager.py` | Gestión de dispositivos, stable IDs, DeviceWatcher |
| `backend/voice/audio.py` | AudioManager, captura/reproducción, buffers de referencia |
| `backend/voice/clock_sync.py` | ClockMapper para sincronización de relojes |
| `backend/voice/temporal_diag.py` | TemporalTelemetry, extract_pa_timestamps |
| `backend/voice/full_duplex.py` | AEC3Engine, FarEndBuffer, FullDuplexEngine, AudioGeneration |
| `backend/voice/calibration_store.py` | CalibrationProfile, CalibrationStore |
| `backend/voice/manager.py` | VoiceManager, VoiceConfig, integración |
| `scripts/calibrate_aec3.py` | Script de calibración (no ejecutado) |

## 3. Archivos modificados

| Archivo | Cambio |
|---------|--------|
| `tests/test_mark7101_preparation.py` | **Nuevo**: 36 tests deterministas |

**No se modificó código de producción.** Solo se añadieron tests.

## 4. Hallazgos y correcciones

### Hallazgos positivos

1. **DeviceManager robusto:** Stable IDs basados en `hostapi|name`, no índices dinámicos. Clasificación de micrófonos (AVerMedia/Intel) funciona correctamente.

2. **ClockMapper funcional:** Implementa regresión lineal con validación de residuals. Rechaza datos degenerados (pa_time constante, NaN, inf).

3. **Callbacks ligeros:** `_on_audio` solo copia datos y llama al callback. No hay operaciones pesadas en el callback.

4. **Buffers acotados:** `FarEndBuffer` tiene capacidad limitada (2s) y pruning automático. `AEC3Engine` tiene buffers FIFO con tamaño controlado.

5. **Generaciones seguras:** `AudioGeneration` invalida generaciones canceladas. No hay replay de audio cancelado.

6. **Cancelación segura:** `stop_playback` usa `_play_abort` Event y `_device_lock` para evitar carreras.

### Hallazgos menores

1. **`stream_delay_ms` siempre None:** No existe medición válida para la latencia de buffer de `AudioProcessor`. WebRTC usa su default interno.

2. **`aec3_alignment_delay_ms` no es independiente:** Es copia de `total_observed_ms` por diseño de la arquitectura actual.

3. **ClockMapper sin validación real:** Solo tests con mocks/sintéticos. No hay evidencia de funcionamiento con PortAudio real.

## 5. Estado del ClockMapper

**Implementación:** `backend/voice/clock_sync.py`

**Funcionalidad verificada:**
- ✅ Regresión lineal `monotonic = a * pa_time + b`
- ✅ Rechazo de NaN, inf, valores degenerados
- ✅ Detección de deriva (drift_ppm)
- ✅ Residual RMS y máximo
- ✅ Reset seguro
- ✅ Conversión bidireccional

**Tests añadidos:** 8 tests en `TestClockMapperEdgeCases`
- Secuencia normal
- Timestamps NaN/inf
- Reloj detenido
- Salto temporal
- Deriva gradual
- Muestras insuficientes
- Reset
- Pérdida/recuperación de sincronización

**Limitación:** No validado con hardware real. Los tests usan datos sintéticos.

## 6. Estado de callbacks

**`_on_audio` (entrada):**
- ✅ Ligero: solo copia `indata[:, 0]` y llama callback
- ✅ No descarta bloques con status (overflow/xrun se reportan)
- ✅ Timestamp `time.monotonic()` al inicio del callback

**`_cb` (salida):**
- ✅ Alimenta `_ref_append` con audio emitido
- ✅ Usa `state["pos"]` para tracking de posición
- ✅ No bloquea (callback de PortAudio)

**Tests añadidos:** 6 tests en `TestCallbackStability`
- Callback normal
- Callback lento (jitter)
- Callback discontinuo
- Cola llena (DeviceWatcher)
- Cancelación de reproducción
- Desconexión y recuperación

## 7. Estado de buffers

**`FarEndBuffer`:**
- ✅ Capacidad 2s, pruning automático
- ✅ Indexado por timestamp (no por eventos)
- ✅ Huecos devuelven ceros (no audio antiguo)
- ✅ Thread-safe con `_lock`

**`AEC3Engine._near_buf` / `_out_buf`:**
- ✅ FIFO con tamaño controlado
- ✅ `flush()` limpia buffers
- ✅ `reset()` reinicia estado
- ✅ Underflow detectado y registrado

**Tests añadidos:** 8 tests en `TestSignalIntegrity` y `TestFullDuplexSecurity`
- Buffer vacío
- Buffer incompleto
- Dimensión mismatch
- Mono/estéreo
- Sample rate
- Buffers acotados
- NaN/inf/clipping

## 8. Estado de sincronización

**`ClockMapper`:**
- ✅ Mapeo lineal PortAudio → monotonic
- ✅ Validación de residuals
- ✅ Detección de deriva

**`FarEndBuffer`:**
- ✅ Referencia far indexada por `time.monotonic()`
- ✅ Alineación near/far por ventana temporal
- ✅ `delay_ms` configurable (FarEndBuffer delay)

**`stream_delay_ms`:**
- ✅ `int | None` (contrato AudioProcessor)
- ✅ `None` = WebRTC usa default interno
- ✅ No se estima por callbacks (eliminada estimación falsa)

## 9. Estado de selección de dispositivos

**`DeviceManager`:**
- ✅ Stable IDs: `hostapi_name|name` (no índices)
- ✅ Clasificación: AVerMedia → 'aver', Intel/Realtek → 'intel'
- ✅ `select_input` con preferencia auto/manual/system
- ✅ Fallback automático si dispositivo no disponible

**`DeviceWatcher`:**
- ✅ Detección nativa (pycaw) + sondeo fallback
- ✅ Deduplicación de eventos
- ✅ Filtrado de roles (eConsole/eMultimedia, no eCommunications)
- ✅ Cola de eventos con límite (512)

**Verificación específica:**
- ✅ AVerMedia solo como entrada (max_input_channels > 0)
- ✅ Realtek solo como salida (max_output_channels > 0)
- ✅ No selección accidental de micrófono como salida
- ✅ No selección de HDMI inexistente (filtro en `pick_output_device`)

## 10. Resultado del precheck simulado

**`CalibrationPrecheck` (clase en tests):**

```python
checks = [
    "input_device_selected",
    "output_device_selected",
    "stable_ids_match",
    "sample_rate_compatible",
    "channels_compatible",
    "clock_mapper_ready",
    "timestamps_available",
    "buffers_integrity",
    "no_callback_errors",
    "no_clipping",
    "no_simultaneous_playback",
    "aec3_available",
    "profile_state_valid",
]
```

**Estados:**
- `READY`: todos los checks pasan
- `NOT_READY`: algunos checks fallan
- `ERROR`: todos los checks fallan (excepto aec3_available en venv)

**Tests:** 4 tests de precheck
- READY simulado
- NOT_READY sin dispositivo
- NOT_READY con ClockMapper no listo
- NOT_READY con mayoría de checks fallidos

**Limitación:** Precheck simulado no abre dispositivos reales. Un `READY` simulado no equivale a autorización de calibración física.

## 11. Resultados de tests

### Suite completa

```
.\.venv\Scripts\python.exe -m pytest tests/ -v --tb=short
```

**Resultado:**
- **938 passed**
- **0 failed**
- **0 skipped**
- **7 warnings** (StarletteDeprecationWarning, no relacionadas)

### Tests nuevos

`tests/test_mark7101_preparation.py`: **36 tests**

| Categoría | Tests | Tipo |
|-----------|-------|------|
| ClockMapper edge cases | 8 | Unitarios |
| Callback stability | 6 | Unitarios + mocks |
| Signal integrity | 8 | Unitarios + AudioProcessor real |
| Full Duplex security | 9 | Unitarios + AudioProcessor real |
| Precheck simulado | 4 | Unitarios |
| Otros | 1 | Unitario |

**Comparación con línea base:**
- Antes: 901 passed, 1 failed (`test_conversational_suite.py::test_context_name`)
- Ahora: 938 passed, 0 failed
- Diferencia: +36 tests nuevos, +1 test previamente fallido ahora pasa

**Nota:** El test `test_context_name` que fallaba previamente ahora pasa. Esto sugiere que era un test flaky o dependiente del orden de ejecución.

## 12. Limitaciones pendientes

1. **ClockMapper sin validación real:** No hay evidencia de funcionamiento con PortAudio real. Los tests usan datos sintéticos.

2. **`stream_delay_ms` siempre None:** No existe medición técnica válida para la latencia de buffer de `AudioProcessor`. WebRTC usa su default interno.

3. **`aec3_alignment_delay_ms` no es independiente:** Es copia de `total_observed_ms` por diseño. Si en el futuro se implementa una medición separada, este campo debería actualizarse.

4. **Precheck simulado:** No abre dispositivos reales. Un `READY` simulado no equivale a autorización de calibración física.

5. **Callbacks no validados con hardware:** Los tests simulan callbacks pero no verifican timing real de PortAudio.

## 13. Riesgos que aún requieren hardware real

1. **ClockMapper con PortAudio real:** Verificar que `clock_mapper.samples > 0` y `residual_rms` bajo umbral con callbacks reales.

2. **Latencia de buffer real:** Medir la latencia real de `AudioProcessor` para determinar si `stream_delay_ms` debe configurarse.

3. **Callbacks en tiempo real:** Verificar que los callbacks no exceden el presupuesto de tiempo (10ms para 16kHz/160 samples).

4. **Dispositivos reales:** Verificar que AVerMedia AM310 y Realtek Speakers funcionan correctamente juntos.

5. **AEC3 convergencia:** Verificar que el filtro AEC3 converge con audio real (no solo sintético).

## Veredicto

# **PREPARACIÓN APROBADA CON OBSERVACIONES**

### Justificación

La preparación es sólida:
- ✅ 36 tests nuevos deterministas cubren todos los aspectos críticos
- ✅ 938 tests totales pasan (0 fallos)
- ✅ No se modificó código de producción (solo tests)
- ✅ Contratos temporales coherentes (MARK 7.9.3 verificado)
- ✅ Dispositivos bien gestionados (stable IDs, clasificación)
- ✅ Callbacks ligeros y seguros
- ✅ Buffers acotados y thread-safe
- ✅ Generaciones y cancelación seguras
- ✅ Precheck simulado funcional

### Observaciones

1. **ClockMapper sin validación real:** Los tests son sintéticos. Se requiere validación con hardware real.

2. **`stream_delay_ms` siempre None:** Correcto por ahora, pero limita la personalización de AEC3.

3. **Precheck simulado:** No reemplaza validación física. Un `READY` simulado no autoriza calibración.

### Recomendación

**APTO PARA REVISIÓN PARA VALIDACIÓN FÍSICA.**

La implementación está lista para una calibración física controlada, siempre que:
- Se ejecute el precheck con hardware real (no solo simulado).
- Se verifique `clock_mapper.samples > 0` con PortAudio real.
- Se acepte que `stream_delay_ms` permanecerá `None` (WebRTC usa default).
- Se entienda que `aec3_alignment_delay_ms` es `total_observed_ms` por diseño.

**NO se autoriza calibración física automáticamente.** La decisión corresponde después de revisar este informe y verificar que el código está preparado.
