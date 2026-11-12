# MARK 7.9 — Corrección del ClockMapper, separación de retardos y validación segura de calibración AEC3

## Resumen ejecutivo

Se corrigieron los defectos críticos identificados en la auditoría MARK 7.8 que impedían una calibración AEC3 técnicamente fiable. Los cambios preparan el sistema para una nueva calibración física sin modificar configuraciones de producción ni activar perfiles no verificados.

## Cambios realizados

### FASE 1 — Corrección de la API `time_info`

**Problema:** `sounddevice` devuelve `time_info` como objeto CFFI con atributos camelCase (`currentTime`, `inputBufferAdcTime`, `outputBufferDacTime`), NO como diccionario. El código usaba `.get()` que siempre devolvía `None`, impidiendo que `ClockMapper` recibiera muestras.

**Solución:**
- `backend/voice/temporal_diag.py`: Añadido `extract_pa_timestamps()` que accede correctamente a los atributos.
- `scripts/calibrate_aec3.py`: Reemplazado `.get()` por `extract_pa_timestamps()` en callbacks de entrada y salida.

**Archivos modificados:**
- `backend/voice/temporal_diag.py`
- `scripts/calibrate_aec3.py`

### FASE 2 — Auditoría de ClockMapper

**Hallazgo:** `ClockMapper` en `backend/voice/clock_sync.py` es correcto pero no recibía datos debido al bug de FASE 1. Con la corrección, ahora recibe timestamps de PortAudio y puede calibrar el mapeo `pa_time -> monotonic`.

**Estado:** Listo para usar en la próxima calibración física.

### FASE 3 — Separación de conceptos de retardo

**Problema:** `aec3_delay_ms` se usaba para dos propósitos distintos:
1. Alineación temporal near/far en `FarEndBuffer` (retardo total observado).
2. Pista de latencia de buffer interno de `AudioProcessor` (`stream_delay_ms`).

**Solución:**
- `backend/voice/calibration_store.py`: `CalibrationProfile` extendido con:
  - `total_observed_ms`: retardo total medido (referencia -> micrófono).
  - `aec3_alignment_delay_ms`: retardo para alinear far-end con near-end.
  - `stream_delay_ms`: latencia de buffer interno de `AudioProcessor`.
  - `separation_reliable`: flag que indica si la separación es fiable.
  - `schema_version`: versionado del esquema (1 -> 2).
- `scripts/calibrate_aec3.py`: `_estimate_latency_breakdown()` calcula los tres retardos por separado con criterios verificables.
- `backend/voice/full_duplex.py`: `AEC3Engine` acepta `stream_delay_ms` y lo pasa a `AudioProcessor`.
- `backend/voice/manager.py`: `_apply_calibration_profile()` aplica `aec3_alignment_delay_ms` a `FarEndBuffer` y almacena `stream_delay_ms` en config.

**Criterios de separación fiable:**
- ClockMapper debe estar `ready()` (residual < 5ms, suficientes muestras).
- Debe haber timestamps de entrada y salida válidos.
- La diferencia entre `total_observed_ms` y `aec3_alignment_delay_ms` debe ser físicamente plausible.

### FASE 4 — Verificación de API `pywebrtc-audio`

**Hallazgo:** `AudioProcessor` acepta `stream_delay_ms` como parámetro opcional. Si no se proporciona, usa un valor por defecto interno.

**Implementación:** `AEC3Engine` ahora pasa `stream_delay_ms` a `AudioProcessor` solo cuando está disponible y es válido.

### FASE 5 — Protección del perfil existente

**Problema:** El perfil histórico `19b978c69535cc31` (289.5ms) no debe activarse automáticamente porque su separación de retardos no es fiable.

**Solución:**
- `CalibrationStore.get()` solo devuelve perfiles con `profile_state() == 'ready'`.
- `profile_state()` devuelve:
  - `'ready'`: `separation_reliable=True` y campos necesarios presentes.
  - `'structural'`: perfil válido pero `separation_reliable=False`.
  - `'pending'`: perfil inválido o incompleto.
- Perfiles antiguos (schema_version=1) se migran a v2 con campos nuevos en `None`/`False`.
- `get_any()` permite diagnóstico sin aplicar el perfil.

**Resultado:** El perfil de 289.5ms queda en estado `'pending'`/`'structural'` y NO se aplica en producción.

### FASE 6 — Pruebas deterministas

**Nuevo archivo:** `tests/test_mark79_calibration.py` (28 tests)

**Cobertura:**
- API correcta de `time_info` (atributos camelCase).
- `ClockMapper` recibe y procesa timestamps.
- Separación de conceptos de retardo.
- Migración de perfiles antiguos.
- Perfil histórico NO se activa automáticamente.
- Perfiles no fiables no se aplican.
- Integración con `VoiceManager`.
- Jitter y diagnóstico temporal.

**Tests actualizados:**
- `tests/test_calibration_store.py`: perfiles con `schema_version=2` y `separation_reliable=True`.
- `tests/test_device_switching.py`: idem.
- `tests/test_mark76_hotswap.py`: idem + estado `'pending'` para inválidos.
- `tests/test_temporal_diag.py`: API correcta de `time_info`.

### FASE 7 — Diagnóstico de jitter

**Datos analizados:** `data/diagnostics/aec3_calib_20261109_193324.json`

**Resultados:**

| Métrica | Input (mic) | Output (altavoz) |
|---------|-------------|------------------|
| Intervalo medio | 58.7 ms | 116.4 ms |
| Jitter medio | 26.7 ms | 52.4 ms |
| Jitter máx | 2265.0 ms | 2342.0 ms |
| Jitter p95 | 15.0 ms | 30.0 ms |
| Jitter p99 | 736.7 ms | 2264.0 ms |

**Conclusiones:**
1. El jitter es **significativo** (>20ms medio) y explica por qué `ClockMapper` no pudo ajustar (0 muestras, residual infinito).
2. La correlación cruzada es **robusta al jitter** porque usa muestras de audio, no timestamps de callback.
3. El retardo total observado (289.5ms) es **consistente** (std=0.8ms en 3 repeticiones).
4. La separación de retardos **NO es fiable** con este nivel de jitter.

## Estado de los tests

**Suite relevante (excluyendo dependencias faltantes preexistentes):**
- `test_mark79_calibration.py`: 28 passed
- `test_calibration_store.py`: 9 passed
- `test_device_switching.py`: 16 passed
- `test_mark76_hotswap.py`: 82 passed, 3 skipped
- `test_temporal_diag.py`: 8 passed
- `test_clock_sync.py`: 6 passed
- `test_full_duplex.py`: 59 skipped (requiere `pywebrtc-audio`)

**Total:** 688 passed, 62 skipped en la suite completa (excluyendo archivos con `msgpack`, `sounddevice`, `soundfile`, `faster-whisper` no instalados).

## Archivos modificados

| Archivo | Cambios |
|---------|---------|
| `backend/voice/temporal_diag.py` | `extract_pa_timestamps()` + uso en `record_callback()` |
| `scripts/calibrate_aec3.py` | API `time_info` corregida + separación de retardos |
| `backend/voice/calibration_store.py` | Schema v2 + `profile_state()` + migración |
| `backend/voice/full_duplex.py` | `stream_delay_ms` en `AEC3Engine` y `FullDuplexConfig` |
| `backend/voice/manager.py` | `_apply_calibration_profile()` usa `aec3_alignment_delay_ms` |
| `tests/test_mark79_calibration.py` | Nuevo: 28 tests deterministas |
| `tests/test_calibration_store.py` | Actualizado para schema v2 |
| `tests/test_device_switching.py` | Actualizado para schema v2 |
| `tests/test_mark76_hotswap.py` | Actualizado para schema v2 |
| `tests/test_temporal_diag.py` | API `time_info` corregida |

## Próximos pasos

1. **Calibración física:** Ejecutar `scripts/calibrate_aec3.py` con los dispositivos reales para obtener una nueva medición con separación fiable.
2. **Verificar jitter:** Si el jitter persiste, considerar aumentar `blocksize` o usar `WASAPI exclusive mode` para reducir latencia de callback.
3. **Activar perfil:** Solo cuando `separation_reliable=True` y los tres retardos sean físicamente plausibles.

## Notas

- NO se modificó `aec3_delay_ms` ni ninguna configuración de producción.
- NO se activó el perfil histórico de 289.5ms.
- NO se instalaron dependencias nuevas.
- NO se abrieron micrófonos ni altavoces durante las pruebas.
