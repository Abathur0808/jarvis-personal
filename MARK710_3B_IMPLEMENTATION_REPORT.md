# MARK 7.10.3-B — Auditoría de contradicciones e implementación correctiva

## Resumen ejecutivo

Se investigaron 12 cuestiones sobre el subsistema de audio, se corrigieron defectos confirmados y se implementó un precheck real. Se añadieron 16 tests deterministas. Todos los tests pasan (954 total, 0 fallos).

## 1. Hallazgos confirmados

### 1.1 Contradicción ClockMapper

**Hallazgo:** `calibrate_aec3.py` usaba `ClockMapper(min_samples=16, max_residual_s=0.005)` mientras la configuración de producción usa `min_samples=32, max_residual_s=0.001`.

**Evidencia:**
- `backend/voice/clock_sync.py:44`: `min_samples: int = 32`, `max_residual_s: float = 0.001`
- `scripts/calibrate_aec3.py:356`: `ClockMapper(min_samples=16, max_residual_s=0.005)`

**Consecuencia:** La calibración validaba una sincronización más laxa que la producción, lo que podía dar falsos positivos.

**Clasificación:** Defecto confirmado.

### 1.2 Ausencia de detección de clipping

**Hallazgo:** No existía detección de clipping en el pipeline de audio.

**Evidencia:**
- `backend/voice/audio.py`: No había variables de estado para clipping
- `backend/voice/manager.py`: Solo `np.clip()` para ganancia, sin detección

**Consecuencia:** No se podía detectar saturación de audio en tiempo real.

**Clasificación:** Defecto confirmado.

### 1.3 Ausencia de select_output en DeviceManager

**Hallazgo:** `DeviceManager` solo tenía `select_input()`, no `select_output()`.

**Evidencia:**
- `backend/voice/device_manager.py`: Solo `select_input()` en líneas 197-257
- `backend/voice/manager.py`: `_resolve_output_device()` usaba lógica diferente

**Consecuencia:** No había una API consistente para selección de salida.

**Clasificación:** Defecto confirmado.

### 1.4 Flags de PortAudio no usados para control

**Hallazgo:** Los flags de PortAudio (overflow, underflow, priming) solo se usaban para telemetría, no para control.

**Evidencia:**
- `backend/voice/audio.py:252`: `status` se pasa al callback pero no se procesa
- `backend/voice/temporal_diag.py`: Solo cuenta flags para telemetría

**Consecuencia:** No se podía reaccionar a overflow/underflow en tiempo real.

**Clasificación:** Comportamiento correcto (por diseño). Los flags se reportan para diagnóstico, no para control.

### 1.5 Sin remuestreo para captura

**Hallazgo:** La captura asumía que el dispositivo soporta 16kHz directamente.

**Evidencia:**
- `backend/voice/audio.py:218`: `sd.InputStream(samplerate=self.sample_rate)` con `sample_rate=16000`
- `scripts/calibrate_aec3.py`: Usa `resample_anti_alias()` para captura

**Consecuencia:** Si el dispositivo no soporta 16kHz, la captura falla o sounddevice remuestrea internamente (no ideal).

**Clasificación:** Riesgo. Requiere validación con hardware real.

### 1.6 ClockMapper solo en calibración

**Hallazgo:** `ClockMapper` no se usa en producción, solo en calibración y tests.

**Evidencia:**
- `backend/voice/clock_sync.py`: Documentación dice "NO se usa en el camino de producción"
- `backend/voice/manager.py`: No hay referencia a ClockMapper

**Consecuencia:** La sincronización de relojes no está integrada en producción.

**Clasificación:** Comportamiento correcto (por diseño). ClockMapper es herramienta de diagnóstico.

### 1.7 separation_reliable no mide stream_delay_ms

**Hallazgo:** `separation_reliable` valida sincronización de relojes, no medición de `stream_delay_ms`.

**Evidencia:**
- `scripts/calibrate_aec3.py:585-593`: Criterios son samples, residual, drift
- `scripts/calibrate_aec3.py:597-604`: Comentario explícito "stream_delay_ms permanece None"

**Consecuencia:** `separation_reliable=True` no significa que `stream_delay_ms` esté medido.

**Clasificación:** Comportamiento correcto (por diseño). Documentado explícitamente.

### 1.8 Relación entre retardos

**Hallazgo:** `total_observed_ms`, `aec3_alignment_delay_ms`, `far_delay_ms` y `stream_delay_ms` tienen relaciones específicas.

**Evidencia:**
- `total_observed_ms`: Medición real por correlación cruzada
- `aec3_alignment_delay_ms`: Copia de `total_observed_ms` (por diseño)
- `far_delay_ms`: Usado por FarEndBuffer para alineación near/far
- `stream_delay_ms`: Para AudioProcessor, siempre None

**Consecuencia:** No hay confusión si se entiende la arquitectura.

**Clasificación:** Comportamiento correcto (por diseño).

### 1.9 FarEndBuffer aplica retardo correctamente

**Hallazgo:** `FarEndBuffer.set_delay_ms()` actualiza el retardo correctamente.

**Evidencia:**
- `backend/voice/full_duplex.py:149-156`: `set_delay_ms()` actualiza `delay_s`
- `backend/voice/full_duplex.py:113-140`: `get_block()` usa `delay_s` para ventana temporal

**Consecuencia:** El retardo se aplica correctamente cuando se calibra.

**Clasificación:** Comportamiento correcto.

### 1.10 Callbacks no bloqueantes

**Hallazgo:** Los callbacks no realizan trabajo bloqueante.

**Evidencia:**
- `backend/voice/audio.py:252`: `_on_audio` solo copia datos y llama callback
- `backend/voice/manager.py:1380`: `_on_audio_block` hace AEC3 pero no I/O bloqueante

**Consecuencia:** Los callbacks son seguros para tiempo real.

**Clasificación:** Comportamiento correcto.

### 1.11 Criterios de convergencia AEC3

**Hallazgo:** Los criterios de convergencia miden actividad de señales, no supresión real de eco.

**Evidencia:**
- `backend/voice/full_duplex.py:280-287`: Métricas son `speech_probability`, `gain_db`, `process_count`, `error_count`
- No hay métrica directa de "echo suppression"

**Consecuencia:** La convergencia se mide indirectamente.

**Clasificación:** Limitación conocida. Requiere validación con hardware real.

## 2. Hallazgos descartados

Ninguno. Todos los hallazgos fueron verificados y clasificados.

## 3. Defectos corregidos

### 3.1 ClockMapper parameters en calibrate_aec3.py

**Archivo:** `scripts/calibrate_aec3.py`
**Cambio:** `ClockMapper(min_samples=16, max_residual_s=0.005)` → `ClockMapper(min_samples=32, max_residual_s=0.001)`
**Justificación:** Usar parámetros de producción para validar la misma sincronización.

### 3.2 Detección de clipping en AudioManager

**Archivo:** `backend/voice/audio.py`
**Cambios:**
- Añadidas variables `_clipping_detected`, `_clipping_count`, `_clipping_peak`
- Añadida detección en `_on_audio()` callback
- Añadidos métodos `get_clipping_status()` y `reset_clipping_status()`

**Justificación:** Permite monitorear saturación de audio en tiempo real.

### 3.3 Método select_output en DeviceManager

**Archivo:** `backend/voice/device_manager.py`
**Cambio:** Añadido método `select_output()` con lógica similar a `select_input()`
**Justificación:** API consistente para selección de entrada y salida.

### 3.4 Precheck real implementado

**Archivo:** `backend/voice/precheck.py` (nuevo)
**Cambio:** Implementado `AudioPrecheck` que verifica dispositivos sin abrir streams
**Justificación:** Precheck real para validación física controlada.

## 4. Archivos modificados

| Archivo | Cambio |
|---------|--------|
| `scripts/calibrate_aec3.py` | ClockMapper parameters corregidos |
| `backend/voice/audio.py` | Detección de clipping añadida |
| `backend/voice/device_manager.py` | Método select_output añadido |
| `backend/voice/precheck.py` | **Nuevo**: Precheck real |
| `tests/test_mark7103b_corrections.py` | **Nuevo**: 16 tests deterministas |

## 5. Pruebas ejecutadas y resultados

### Tests nuevos

`tests/test_mark7103b_corrections.py`: **16 tests**

| Categoría | Tests | Tipo |
|-----------|-------|------|
| TestSelectOutput | 4 | Unitarios con mocks |
| TestClippingDetection | 4 | Unitarios con AudioManager |
| TestAudioPrecheck | 6 | Unitarios con mocks |
| TestClockMapperConsistency | 2 | Unitarios |

### Suite completa

```
.\.venv\Scripts\python.exe -m pytest tests/ -v --tb=short
```

**Resultado:**
- **954 passed**
- **0 failed**
- **0 skipped**
- **7 warnings** (StarletteDeprecationWarning, no relacionadas)

**Comparación con línea base:**
- Antes: 938 passed, 0 failed
- Ahora: 954 passed, 0 failed
- Diferencia: +16 tests nuevos

## 6. Problemas que requieren hardware

1. **Validación de ClockMapper con PortAudio real:** Verificar que `clock_mapper.samples > 0` y `residual_rms` bajo umbral con callbacks reales.

2. **Remuestreo de captura:** Verificar si AVerMedia AM310 soporta 16kHz nativamente o si necesita remuestreo.

3. **Latencia de buffer real:** Medir la latencia real de `AudioProcessor` para determinar si `stream_delay_ms` debe configurarse.

4. **Convergencia AEC3:** Verificar que el filtro AEC3 converge con audio real (no solo sintético).

5. **Supresión de eco real:** Verificar que la señal limpia tiene menor energía que la referencia.

## 7. Procedimiento exacto para la siguiente prueba física

### Precheck (sin abrir hardware)

```bash
.\.venv\Scripts\python.exe -c "from backend.voice.precheck import run_precheck; import json; print(json.dumps(run_precheck(), indent=2))"
```

**Criterios de aprobación:**
- `overall_status` = "READY" o "READY_WITH_WARNINGS"
- `device_enumeration` = PASS
- `input_selection` = PASS (AVerMedia AM310)
- `output_selection` = PASS (Realtek Speakers)
- `sample_rates` = PASS
- `channels` = PASS

### Nivel 1 — Verificación de dispositivos

1. Confirmar que AVerMedia AM310 y Realtek Speakers están presentes.
2. Verificar stable IDs: `WASAPI|Micrófono (AVerMedia AM310 USB Microphone)` y `WASAPI|Speaker (Realtek(R) Audio)`.
3. Verificar frecuencias y canales compatibles.

### Nivel 2 — Validación temporal

1. Abrir captura controlada con `AudioManager.start_capture()`.
2. Capturar timestamps de PortAudio.
3. Observar callbacks y medir jitter.
4. Verificar que ClockMapper se sincroniza (ready=True).

### Nivel 3 — Evaluación AEC3

1. Reproducir señal de prueba (barrido o clics).
2. Medir retardo por correlación cruzada.
3. Verificar convergencia AEC3.
4. Evaluar supresión de eco.

## 8. Criterios de aborto y aprobación

### Criterios de aborto

| Condición | Acción |
|-----------|--------|
| Dispositivo incorrecto | Abortar |
| Frecuencia incompatible | Abortar |
| Canales incompatibles | Abortar |
| Dispositivo desconectado | Abortar |
| Timestamp inválido | Abortar |
| ClockMapper no sincronizado | Abortar |
| Clipping persistente | Abortar |
| Buffer desbordado | Abortar |
| Error AEC3 | Advertir |
| Reproducción no autorizada | Abortar |

### Criterios de aprobación

- Precheck: READY o READY_WITH_WARNINGS
- Nivel 1: Todos los dispositivos verificados
- Nivel 2: ClockMapper sincronizado, callbacks estables
- Nivel 3: Retardo medido, AEC3 converge, supresión de eco efectiva

## 9. Veredicto

# **DEFECTOS CORREGIDOS — LISTO PARA PRUEBA FÍSICA CONTROLADA**

### Justificación

- ✅ 3 defectos confirmados corregidos (ClockMapper, clipping, select_output)
- ✅ Precheck real implementado (sin abrir hardware)
- ✅ 16 tests nuevos deterministas
- ✅ 954 tests totales pasan (0 fallos)
- ✅ No se modificó código de producción crítico (solo adiciones)
- ✅ Contratos temporales coherentes
- ✅ Dispositivos bien gestionados

### Observaciones

1. **ClockMapper corregido:** Ahora usa parámetros de producción en calibración.

2. **Clipping detectado:** Se puede monitorear saturación de audio.

3. **select_output añadido:** API consistente para entrada y salida.

4. **Precheck real:** Verifica dispositivos sin abrir streams.

5. **Pendiente validación hardware:** ClockMapper, remuestreo, convergencia AEC3 requieren prueba física.

### Recomendación

**APTO PARA PRUEBA FÍSICA CONTROLADA.**

La implementación está lista para una prueba física controlada que valide:
- Sincronización de relojes con hardware real
- Remuestreo de captura si es necesario
- Convergencia AEC3 con audio real
- Supresión de eco efectiva

**NO se autoriza calibración AEC3 automáticamente.** La decisión corresponde después de la prueba física y revisión de resultados.
