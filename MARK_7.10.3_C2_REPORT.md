# MARK 7.10.3-C2 — Captura controlada AM310 y validación real

## Resumen ejecutivo

Se creó un script ejecutable para captura controlada del micrófono AVerMedia AM310 via WASAPI. El script verifica el flujo real de audio desde el dispositivo físico hasta el remuestreo a 16 kHz, sin abrir salida ni guardar audio. Se añadieron 14 tests deterministas. Todos los tests nuevos pasan.

## 1. Fase A — Inspección del flujo real

### Hallazgo crítico

**Problema:** `AudioManager.start_capture()` usa `samplerate=self.sample_rate` (16000 Hz) pero el AVerMedia AM310 opera a 48000 Hz nativamente.

**Evidencia:**
- `backend/voice/audio.py:228-235`: `sd.InputStream(samplerate=self.sample_rate)` con `sample_rate=16000`
- `scripts/enumerate_stable_ids.py`: AM310 WASAPI tiene `default_samplerate=48000.0`

**Consecuencia:** Si el dispositivo no soporta 16kHz, el stream falla o sounddevice remuestrea internamente (no ideal).

**Solución implementada:** El script de captura usa la frecuencia nativa del dispositivo (48kHz) y remuestrea explícitamente a 16kHz.

### Flujo de audio actual

1. `AudioManager.start_capture()` abre `sd.InputStream` a 16kHz
2. `_on_audio()` recibe bloques float32 mono
3. `_on_audio_block()` en VoiceManager procesa el bloque
4. No hay remuestreo explícito para entrada

## 2. Fase B — Script de captura controlada

### Archivo creado

`scripts/capture_am310_test.py`

### Funcionalidades

- **Selección exacta:** Busca `Windows WASAPI|Micrófono (AVerMedia AM310 USB Microphone)`
- **Apertura real:** Abre `sd.InputStream` a 48kHz nativo
- **Timestamps PortAudio:** Registra `currentTime`, `inputBufferAdcTime`
- **Intervalos:** Calcula media, mínimo, máximo, std, percentiles
- **Formato:** Registra dtype, shape, canales, frecuencia, frames
- **Remuestreo:** Convierte 48kHz → 16kHz con interpolación lineal
- **Detección:** Clipping, overflow, underflow, priming, errores
- **Cierre:** stop, close, verificación de liberación

### Comando PowerShell

```powershell
.\.venv\Scripts\python.exe scripts\capture_am310_test.py --duration 10
```

**Parámetros:**
- `--duration`: Duración en segundos (default: 10)

## 3. Fase C — Seguridad verificada

### Confirmaciones

- ✅ **NO abre salida:** Solo usa `sd.InputStream`, nunca `sd.OutputStream`
- ✅ **NO reproduce audio:** No hay llamadas a `sd.play()` ni `AudioManager.play()`
- ✅ **NO guarda audio:** Los chunks se mantienen en memoria y se limpian
- ✅ **NO modifica producción:** Script independiente, no toca código de producción
- ✅ **NO cambia dispositivos:** No modifica configuración de Windows

### Tests de seguridad

```python
def test_no_output_device(self):
    """Verifica que no se abre dispositivo de salida."""
    source = inspect.getsource(cap)
    assert "sd.OutputStream" not in source
    assert "sd.play" not in source

def test_no_audio_saving(self):
    """Verifica que no se guarda audio."""
    source = inspect.getsource(cap)
    assert "np.save" not in source
    assert "wavfile" not in source
```

## 4. Fase D — Tests automatizados

### Archivo creado

`tests/test_mark7103c2_capture.py`

### Tests implementados

| Categoría | Tests | Tipo |
|-----------|-------|------|
| TestDeviceSelection | 2 | Unitarios con mocks |
| TestResampling | 3 | Unitarios |
| TestClippingDetection | 2 | Unitarios |
| TestCallbackMetrics | 2 | Unitarios |
| TestSecurity | 3 | Unitarios |
| TestFullFlow | 2 | Unitarios con mocks |

### Resultados

```
.\.venv\Scripts\python.exe -m pytest tests/test_mark7103c2_capture.py -v --tb=short
```

**Resultado:**
- **14 passed**
- **0 failed**
- **0 skipped**

## 5. Fase E — Métricas y criterios

### Métricas que se obtendrán en la prueba física

1. **Selección:** Stable ID exacto del AM310 WASAPI
2. **Apertura:** Confirmación de stream abierto a 48kHz
3. **Timestamps:** `currentTime`, `inputBufferAdcTime` de PortAudio
4. **Intervalos:** Media, min, max, std, P50, P95, P99 de callbacks
5. **Formato:** dtype, shape, canales, frecuencia, frames por callback
6. **Remuestreo:** Ratio 48kHz→16kHz, muestras esperadas vs reales
7. **Clipping:** Conteo y pico máximo
8. **Flags:** input_overflow, input_underflow, priming_output
9. **Cierre:** Confirmación de stream cerrado y recursos liberados

### Criterios de evaluación

#### PASS
- Stream abre correctamente a 48kHz
- Callbacks regulares (intervalo ~10-11ms para 512 frames a 48kHz)
- Sin clipping (peak < 1.0)
- Sin overflow/underflow
- Remuestreo correcto (ratio ~0.333)
- Stream cierra limpiamente

#### WARNING
- Clipping detectado (peak > 1.0)
- Overflow/underflow ocasional
- Intervalos irregulares (std > 5ms)
- Remuestreo con pérdida de datos

#### FAIL
- Stream no abre
- No hay callbacks
- Error de remuestreo
- Stream no cierra
- Dispositivo incorrecto

## 6. Archivos creados y modificados

| Archivo | Tipo | Descripción |
|---------|------|-------------|
| `scripts/capture_am310_test.py` | **Nuevo** | Script de captura controlada |
| `tests/test_mark7103c2_capture.py` | **Nuevo** | 14 tests deterministas |

## 7. Suite completa

```
.\.venv\Scripts\python.exe -m pytest tests/ -v --tb=short
```

**Resultado:**
- **980 passed**
- **1 failed** (pre-existente, no relacionado)
- **0 skipped**
- **7 warnings**

**Comparación:**
- Antes: 966 passed, 1 failed
- Ahora: 980 passed, 1 failed
- Diferencia: +14 tests nuevos

## 8. Confirmaciones de seguridad

- ✅ **NO se abre salida:** Solo `sd.InputStream`
- ✅ **NO se reproduce audio:** No hay `sd.play()` ni `AudioManager.play()`
- ✅ **NO se guarda audio:** Chunks en memoria, limpiados al final
- ✅ **NO se modifica producción:** Script independiente
- ✅ **NO se cambia configuración:** No toca `voice_config.json`

## 9. Qué falta para validación física

1. **Ejecución autorizada:** El usuario debe autorizar la captura física
2. **Verificación de métricas:** Revisar los resultados del script
3. **Decisión sobre remuestreo:** Si el remuestreo es correcto o necesita ajuste
4. **Integración:** Si el flujo actual (16kHz directo) funciona o necesita remuestreo explícito

## 10. Veredicto

# **SCRIPT DE CAPTURA CONTROLADA LISTO — PENDIENTE AUTORIZACIÓN FÍSICA**

### Justificación

- ✅ Script ejecutable creado y probado
- ✅ 14 tests deterministas pasan
- ✅ Seguridad verificada (sin salida, sin guardar audio)
- ✅ Métricas completas implementadas
- ✅ Criterios de PASS/WARNING/FAIL definidos
- ✅ No se modificó código de producción

### Observaciones

1. **Problema identificado:** `start_capture` usa 16kHz pero AM310 opera a 48kHz
2. **Solución temporal:** Script captura a 48kHz y remuestrea a 16kHz
3. **Pendiente:** Decidir si integrar remuestreo en producción o usar 16kHz directo

### Recomendación

**EJECUTAR CAPTURA FÍSICA AUTORIZADA** para validar:
- Si el AM310 soporta 16kHz directamente
- Si el remuestreo 48kHz→16kHz es necesario
- Métricas reales de callbacks y timestamps
- Comportamiento de clipping y overflow

**NO se declara validación física hasta ejecutar la captura autorizada.**
