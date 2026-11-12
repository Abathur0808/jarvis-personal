# MARK 7.10.3-C2.2 — Investigación de señal nula y métricas temporales

## Resumen ejecutivo

Se investigó por qué la captura física de 10 segundos del micrófono AVerMedia AM310 reportó `Pico máximo: 0.0000` a pesar de finalizar con `ESTADO: PASS`.

**Causa raíz identificada:** El script solo rastreaba `clipping_peak`, que únicamente se actualiza cuando `peak > 1.0`. Si la señal era silenciosa (todos ceros) o tenía audio normal (pico < 1.0), `clipping_peak` permanecía en 0.0. **No existía métrica para el pico real de la señal.**

**Corrección aplicada:** Se añadieron métricas de `peak_amplitude`, `rms_amplitude`, `silence_detected`, `nonzero_samples` y `nan_inf_count` para distinguir entre captura técnica exitosa y señal acústica válida.

---

## 1. Causa raíz demostrada

### Análisis del código original

En `scripts/capture_am310_test.py`, el callback calculaba:

```python
peak = float(np.max(np.abs(block)))
if peak > 1.0:
    self._metrics.clipping_count += 1
    self._metrics.clipping_peak = max(self._metrics.clipping_peak, peak)
```

**Problema:** `clipping_peak` solo se actualiza si `peak > 1.0`. Si la señal era:
- **Silencio total** (todos ceros): `peak = 0.0` → `clipping_peak` permanece en 0.0
- **Audio normal** (pico < 1.0): `peak = 0.3` → `clipping_peak` permanece en 0.0

El informe mostraba `Pico máximo: {m.clipping_peak:.4f}` que siempre era 0.0 a menos que hubiera clipping severo.

### Hipótesis descartadas

| Hipótesis | Estado | Evidencia |
|-----------|--------|-----------|
| Buffer vacío o rellenado con ceros | **Descartada** | `total_samples = 478720` confirma datos recibidos |
| Error de dimensiones/canales | **Descartada** | `indata[:, 0]` extrae correctamente canal 0 de estéreo |
| Error de acumulación de métricas | **Descartada** | `callbacks_count = 935` correcto |
| Error en remuestreo | **Descartada** | `resample_ratio = 0.3333` correcto (48k→16k) |
| Timestamps incorrectos | **Descartada** | `currentTime` y `inputBufferAdcTime` coherentes |
| Flags PortAudio incorrectos | **Descartada** | `input_overflow = 0` correcto |

### Conclusión

El pico cero **no indica un error de software**. Indica que la señal capturada tenía pico < 1.0 (probablemente silencio o audio muy bajo). El script simplemente no medía el pico real.

---

## 2. Archivos inspeccionados y modificados

### Inspeccionados

- `scripts/capture_am310_test.py` — Script de captura
- `backend/voice/temporal_diag.py` — Telemetría temporal
- `backend/voice/audio.py` — AudioManager (referencia)
- `tests/test_mark7103c2_capture.py` — Tests existentes

### Modificados

- `scripts/capture_am310_test.py` — Añadidas métricas de señal
- `tests/test_mark7103c2_capture.py` — Añadidos 11 tests nuevos

---

## 3. Cambios implementados

### Nuevas métricas en `CaptureMetrics`

```python
peak_amplitude: float = 0.0      # Pico real de la señal (no solo clipping)
rms_amplitude: float = 0.0       # RMS de la señal
silence_detected: bool = False   # True si toda la captura es silencio
nonzero_samples: int = 0         # Muestras distintas de cero
nan_inf_count: int = 0           # Valores NaN o infinitos detectados
```

### Callback actualizado

```python
# Verificar NaN/Inf
if not np.all(np.isfinite(block)):
    self._metrics.nan_inf_count += int(np.sum(~np.isfinite(block)))

# Pico real de la señal
peak = float(np.max(np.abs(block)))
self._metrics.peak_amplitude = max(self._metrics.peak_amplitude, peak)

# RMS de la señal
rms = float(np.sqrt(np.mean(block ** 2)))
self._metrics.rms_amplitude = max(self._metrics.rms_amplitude, rms)

# Contar muestras no nulas
nonzero = int(np.count_nonzero(block))
self._metrics.nonzero_samples += nonzero
```

### Detección de silencio

```python
if self._metrics.total_samples > 0:
    self._metrics.silence_detected = (
        self._metrics.nonzero_samples == 0 or
        self._metrics.peak_amplitude < 1e-6
    )
```

### Nuevo estado final

```python
elif metrics.silence_detected:
    print("\nESTADO: WARNING (captura silenciosa - sin señal acústica)")
    return 3
else:
    print("\nESTADO: PASS (captura exitosa con señal)")
    return 0
```

---

## 4. Pruebas nuevas y resultados

### Tests añadidos (11 nuevos)

| Test | Descripción | Resultado |
|------|-------------|-----------|
| `test_silent_block_all_zeros` | Bloque completamente silencioso | ✅ PASS |
| `test_nonzero_block_with_signal` | Bloque con señal no nula | ✅ PASS |
| `test_stereo_different_channels` | Estéreo con actividad diferente | ✅ PASS |
| `test_nan_inf_detection` | Detección de NaN/Inf | ✅ PASS |
| `test_peak_and_rms_calculation` | Cálculo correcto de pico y RMS | ✅ PASS |
| `test_frame_and_sample_counting` | Conteo de frames y muestras | ✅ PASS |
| `test_resample_dimensions` | Remuestreo con dimensiones correctas | ✅ PASS |
| `test_silence_detection_logic` | Lógica de detección de silencio | ✅ PASS |
| `test_input_output_flags_differentiation` | Flags entrada/salida diferenciados | ✅ PASS |
| `test_technical_success_but_silent` | Captura técnica exitosa pero silenciosa | ✅ PASS |
| `test_technical_and_acoustic_success` | Captura técnica y acústica exitosa | ✅ PASS |

### Resultados

- **Tests en archivo de captura:** 34/34 ✅
- **Suite completa:** 1001/1001 ✅

---

## 5. Interpretación de los resultados físicos

### Datos de la captura real

| Métrica | Valor | Interpretación |
|---------|-------|----------------|
| Callbacks | 935 | ✅ Flujo técnico correcto |
| Muestras totales | 478,720 | ✅ Datos recibidos |
| Input overflow | 0 | ✅ Sin pérdida de datos |
| Clipping | 0 | ✅ Sin saturación |
| Pico máximo (clipping) | 0.0000 | ⚠️ Solo medía clipping |
| Intervalos P50 | 15ms | ⚠️ Mayor que esperado (10.7ms) |
| Intervalos P99 | 31ms | ⚠️ Outliers significativos |

### Análisis de intervalos

Los intervalos muestran:
- **Media:** 10.67ms (esperado ~10.7ms para 512 frames a 48kHz)
- **P50:** 15ms (más alto que la media)
- **P99:** 31ms (outliers)

Esto sugiere **jitter temporal** en el callback de PortAudio, posiblemente por:
- Carga del sistema
- Latencia de WASAPI
- Buffer underruns no reportados como flags

### Conclusión sobre la señal

La captura fue **técnicamente exitosa** (stream abierto/cerrado, datos recibidos, sin errores) pero **acústicamente no verificable** con las métricas originales. Con las nuevas métricas, una nueva captura mostraría:
- `peak_amplitude`: valor real del pico
- `rms_amplitude`: energía de la señal
- `silence_detected`: True/False
- `nonzero_samples`: cantidad de muestras con señal

---

## 6. ¿Requiere nueva prueba física?

**Sí, pero no es urgente.**

La corrección de software está completa y probada. Para determinar si el micrófono AM310 está captando señal acústica real, se necesita una nueva captura física con las métricas actualizadas.

**Procedimiento sugerido:**
1. Ejecutar `scripts/capture_am310_test.py --duration 10`
2. Hablar cerca del micrófono durante la captura
3. Verificar que `peak_amplitude > 0.01` y `silence_detected = False`

**No se ejecutó** porque las restricciones prohibían acceso físico a dispositivos.

---

## 7. Veredicto

# **PASS CON OBSERVACIONES**

### Justificación

- ✅ **Defecto de software corregido:** El script ahora mide el pico real de la señal
- ✅ **Métricas completas:** Pico, RMS, silencio, NaN/Inf, muestras no nulas
- ✅ **Tests exhaustivos:** 11 tests nuevos cubren todos los casos
- ✅ **Suite completa:** 1001/1001 tests pasan
- ⚠️ **Señal acústica no verificada:** Requiere nueva captura física para confirmar
- ⚠️ **Jitter temporal observado:** P50=15ms, P99=31ms sugieren variabilidad en callbacks

### Recomendaciones

1. **Ejecutar nueva captura física** con las métricas actualizadas para verificar señal real
2. **Investigar jitter temporal** si los intervalos P99 siguen siendo altos
3. **Considerar aumentar blocksize** si el jitter es problemático para producción

---

## 8. Confirmaciones de seguridad

- ✅ **NO se abrió dispositivos de audio** durante esta corrección
- ✅ **NO se reprodujo audio**
- ✅ **NO se guardó audio crudo**
- ✅ **NO se ejecutó calibración AEC3**
- ✅ **NO se modificaron perfiles de calibración**
- ✅ **NO se cambió selección AM310 WASAPI / Realtek**
- ✅ **NO se sustituyó Fish TTS**
- ✅ **NO se degradaron funcionalidades de telemetría**

---

## Archivos modificados

- `scripts/capture_am310_test.py` — Métricas de señal añadidas
- `tests/test_mark7103c2_capture.py` — 11 tests nuevos
- `MARK_7.10.3_C2.2_REPORT.md` — Este informe

## Tests ejecutados

```bash
.\.venv\Scripts\python.exe -m pytest tests/test_mark7103c2_capture.py -v
# 34 passed

.\.venv\Scripts\python.exe -m pytest tests/ -v --tb=short -q
# 1001 passed, 7 warnings
```
