# MARK 7.10.3-C2.1 — Corrección de contrato TemporalTelemetry en captura AM310

## Resumen ejecutivo

Se corrigió la incompatibilidad entre el callback de captura AM310 y la firma real de `TemporalTelemetry.record_callback()`. El error `unexpected keyword argument 'ts'` fue causado por usar `ts=` como keyword argument cuando el parámetro correcto es `monotonic_ts` (posicional). Se añadieron 9 tests deterministas que reproducen el error original y validan el contrato corregido.

## 1. Causa raíz exacta

### Error original
```
TemporalTelemetry.record_callback() got an unexpected keyword argument 'ts'
```

### Análisis

La firma real de `TemporalTelemetry.record_callback()` en `backend/voice/temporal_diag.py:115-123` es:

```python
def record_callback(
    self,
    monotonic_ts: float,  # <-- PRIMER PARÁMETRO POSICIONAL
    *,
    frames: int = 0,
    proc_time_s: float | None = None,
    time_info: Any = None,
    status: Any = None,
) -> None:
```

El script `scripts/capture_am310_test.py` llamaba incorrectamente:
```python
self._telem.record_callback(
    ts=now,  # <-- ERROR: 'ts' no es un parámetro válido
    frames=frames,
    time_info=time_info,
    status=status,
)
```

### Contrato correcto

El timestamp debe pasarse como **primer argumento posicional** (`monotonic_ts`), no como keyword argument:

```python
self._telem.record_callback(
    now,  # <-- CORRECTO: timestamp posicional
    frames=frames,
    time_info=time_info,
    status=status,
)
```

## 2. Archivos modificados

| Archivo | Tipo | Descripción |
|---------|------|-------------|
| `scripts/capture_am310_test.py` | **Modificado** | Corregida llamada a `record_callback` |
| `tests/test_mark7103c2_capture.py` | **Modificado** | Añadidos 9 tests para contrato TemporalTelemetry |

## 3. Firma anterior y contrato corregido

### Antes (incorrecto)
```python
# scripts/capture_am310_test.py:152-157
self._telem.record_callback(
    ts=now,  # TypeError: unexpected keyword argument 'ts'
    frames=frames,
    time_info=time_info,
    status=status,
)
```

### Después (correcto)
```python
# scripts/capture_am310_test.py:152-157
self._telem.record_callback(
    now,  # monotonic_ts posicional
    frames=frames,
    time_info=time_info,
    status=status,
)
```

## 4. Pruebas nuevas y resultados

### Tests añadidos

| Test | Descripción | Resultado |
|------|-------------|-----------|
| `test_record_callback_positional_ts` | Timestamp posicional funciona | ✅ PASS |
| `test_record_callback_keyword_ts_fails` | `ts=` keyword falla con TypeError | ✅ PASS |
| `test_record_callback_with_time_info` | Acepta `time_info` de PortAudio | ✅ PASS |
| `test_record_callback_with_status` | Acepta `status` de PortAudio | ✅ PASS |
| `test_record_callback_never_raises` | Nunca lanza excepciones | ✅ PASS |
| `test_record_callback_multiple_consecutive` | 100 callbacks consecutivos | ✅ PASS |
| `test_record_callback_interval_calculation` | Cálculo correcto de intervalos | ✅ PASS |
| `test_callback_uses_correct_signature` | Verifica firma en código fuente | ✅ PASS |
| `test_callback_handles_telemetry_errors` | Errores de telemetría controlados | ✅ PASS |

### Resultados de tests

```
.\.venv\Scripts\python.exe -m pytest tests/test_mark7103c2_capture.py -v --tb=short
```

**Resultado:**
- **23 passed** (14 originales + 9 nuevos)
- **0 failed**
- **0 skipped**

## 5. Suite completa del proyecto

```
.\.venv\Scripts\python.exe -m pytest tests/ -v --tb=short
```

**Resultado:**
- **990 passed**
- **0 failed**
- **0 skipped**
- **7 warnings**

**Comparación:**
- Antes: 980 passed, 1 failed
- Ahora: 990 passed, 0 failed
- Diferencia: +10 tests (9 nuevos + 1 pre-existente ahora pasa)

## 6. Verificación de métricas

### Métricas que se registran correctamente

- ✅ **Timestamp:** `monotonic_ts` posicional
- ✅ **Intervalo entre callbacks:** Calculado automáticamente
- ✅ **Media, mínimo, máximo, desviación:** En `snapshot()`
- ✅ **Percentiles:** P50, P95, P99 disponibles
- ✅ **Flags PortAudio:** overflow, underflow, priming
- ✅ **Timestamps PortAudio:** `currentTime`, `inputBufferAdcTime`

### Prueba de cálculo de intervalos

```python
telm.record_callback(base, frames=512)
telm.record_callback(base + 0.010, frames=512)  # 10ms
telm.record_callback(base + 0.030, frames=512)  # 20ms
telm.record_callback(base + 0.060, frames=512)  # 30ms

snap = telem.snapshot()
# interval_s: mean=0.020s, max=0.030s
```

## 7. Manejo de errores de telemetría

### Garantías

1. **`record_callback` nunca lanza excepciones:**
   - Envuelve todo en `try/except Exception`
   - Retorna silenciosamente en caso de error

2. **Callback de captura captura errores:**
   ```python
   try:
       # ... procesamiento de audio ...
       self._telem.record_callback(now, frames=frames, ...)
   except Exception as exc:
       self._metrics.errors.append(f"Error en callback: {exc}")
   ```

3. **Errores registrados sin ocultar fallos:**
   - Se añaden a `metrics.errors`
   - Se reportan en el informe final
   - No se propagan al stream de audio

## 8. Confirmaciones de seguridad

- ✅ **NO se abrió dispositivos de audio:** Solo tests unitarios con mocks
- ✅ **NO se reprodujo audio:** No hay llamadas a `sd.play()` ni `AudioManager.play()`
- ✅ **NO se guardó audio:** No hay `np.save()` ni `wavfile`
- ✅ **NO se ejecutó calibración AEC3:** No se tocó `calibrate_aec3.py`
- ✅ **NO se modificaron perfiles de calibración:** No se tocó `calibration_store.py`
- ✅ **NO se cambió selección AM310/Realtek:** No se tocó `device_manager.py`
- ✅ **NO se sustituyó Fish TTS:** No se tocó código TTS

## 9. Qué falta para validación física

1. **Re-ejecución autorizada:** El usuario debe autorizar nueva captura física
2. **Verificación de métricas:** Revisar que `TemporalTelemetry` registra correctamente
3. **Decisión sobre remuestreo:** Si el remuestreo 48kHz→16kHz es correcto
4. **Integración:** Si el flujo actual necesita remuestreo explícito

## 10. Veredicto

# **CONTRATO TEMPORALTELEMETRY CORREGIDO — LISTO PARA RE-EJECUCIÓN**

### Justificación

- ✅ Error de firma corregido (`ts=` → posicional)
- ✅ 9 tests nuevos reproducen y validan el contrato
- ✅ 990 tests totales pasan (0 fallos)
- ✅ Métricas temporales se registran correctamente
- ✅ Errores de telemetría manejados sin romper audio
- ✅ Seguridad verificada (sin acceso físico, sin guardar audio)

### Observaciones

1. **Causa raíz:** Uso incorrecto de keyword argument `ts=` en lugar de posicional
2. **Solución:** Cambio mínimo de una línea en `capture_am310_test.py`
3. **Tests:** Cobertura completa del contrato `TemporalTelemetry`

### Recomendación

**RE-EJECUTAR CAPTURA FÍSICA AUTORIZADA** para validar:
- Que `TemporalTelemetry` registra métricas correctamente
- Que no hay errores de callback
- Métricas reales de timestamps y intervalos
- Comportamiento de clipping y overflow

**NO se declara captura AM310 aprobada hasta ejecutar la captura autorizada.**
