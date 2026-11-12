# MARK 7.10.3-A — Definición técnica de umbrales y protocolo de validación física

## Resumen ejecutivo

Se investigaron todos los parámetros existentes en el subsistema de audio para definir umbrales de aborto y un protocolo de validación física en tres niveles. Se identificaron límites definidos por bibliotecas (PortAudio, WebRTC AEC3) y decisiones propias del proyecto. Se documentan valores pendientes de validación con hardware real.

## 1. Investigación de parámetros

### 1.1 PortAudio / sounddevice

| Parámetro | Unidad | Fuente | Rango válido | Consecuencia de exceder | Acción recomendada |
|-----------|--------|--------|--------------|------------------------|-------------------|
| `samplerate` | Hz | `sd.query_devices()` | 8000-192000 (típico) | `AudioError` al abrir stream | Verificar `default_samplerate` antes de abrir |
| `blocksize` | samples | `sd.InputStream/OutputStream` | 64-8192 (típico) | Latencia variable, xruns | Usar 512 @16kHz (32ms) o múltiplo |
| `channels` | count | `sd.InputStream/OutputStream` | 1-32 | Error si > max_channels | Verificar `max_input/output_channels` |
| `dtype` | string | `sd.InputStream/OutputStream` | 'float32', 'int16', etc. | Conversión implícita | Usar 'float32' para AEC3 |
| `device` | int | `sd.query_devices()` | 0..N-1 | `AudioError` si inválido | Usar stable_id → índice |
| `status` flags | bitmask | PortAudio callback | overflow, underflow, priming | Pérdida de muestras | Reportar y realinear |

**Fuente:** Documentación de `sounddevice` y PortAudio. Los límites exactos dependen del backend (WASAPI, DirectSound, etc.).

### 1.2 ClockMapper

| Parámetro | Unidad | Fuente | Rango válido | Consecuencia de exceder | Acción recomendada |
|-----------|--------|--------|--------------|------------------------|-------------------|
| `max_samples` | count | `ClockMapper.__init__` | 1-∞ | Memoria ilimitada | Usar 2048 (default) |
| `min_samples` | count | `ClockMapper.__init__` | 1-∞ | No hay ajuste | Usar 32 (default) |
| `max_residual_s` | seconds | `ClockMapper.__init__` | 0-∞ | No ready si residual alto | Usar 0.001 (1ms) |
| `a` (slope) | dimensionless | Regresión lineal | ~1.0 (relojes sincronizados) | Deriva excesiva | Verificar drift_ppm < 1000 |
| `b` (offset) | seconds | Regresión lineal | -∞..∞ | Offset arbitrario | No es error, es esperado |

**Fuente:** `backend/voice/clock_sync.py`. Valores definidos por el proyecto.

### 1.3 Callbacks de audio

| Parámetro | Unidad | Fuente | Rango válido | Consecuencia de exceder | Acción recomendada |
|-----------|--------|--------|--------------|------------------------|-------------------|
| `block_size` | samples | `AudioManager.__init__` | 64-8192 | Latencia vs estabilidad | 512 @16kHz = 32ms |
| `expected_period_s` | seconds | `TemporalTelemetry.snapshot()` | block_size/sample_rate | Jitter calculation | 512/16000 = 0.032s |
| `proc_time_s` | seconds | `TemporalTelemetry.record_callback()` | 0-∞ | Callback lento | < 10ms para 16kHz/160 |
| `interval_s` | seconds | `TemporalTelemetry` | ~expected_period | Discontinuidad | Detectar saltos > 2× period |

**Fuente:** `backend/voice/audio.py`, `backend/voice/temporal_diag.py`. Valores definidos por el proyecto.

### 1.4 AudioProcessor (WebRTC AEC3)

| Parámetro | Unidad | Fuente | Rango válido | Consecuencia de exceder | Acción recomendada |
|-----------|--------|--------|--------------|------------------------|-------------------|
| `sample_rate` | Hz | `AudioProcessor.__init__` | 16000 (fijo) | Error si != 16000 | Siempre 16000 |
| `num_channels` | count | `AudioProcessor.__init__` | 1 (mono) | Error si > 1 | Siempre 1 |
| `stream_delay_ms` | ms | `AudioProcessor.__init__` | int >= 0 | WebRTC estima si None | None = default interno |
| `echo_cancellation` | bool | `AudioProcessor.__init__` | True/False | Sin AEC si False | Siempre True |
| `noise_suppression` | bool | `AudioProcessor.__init__` | True/False | Sin NS si False | Configurable |
| `high_pass_filter` | bool | `AudioProcessor.__init__` | True/False | Sin HPF si False | Configurable |
| `auto_gain_control` | bool | `AudioProcessor.__init__` | True/False | AGC automático | False (control manual) |
| `ns_level` | int | `AudioProcessor.__init__` | 0-3 | Nivel de NS | 1 (default) |

**Fuente:** `pywebrtc_audio` (WebRTC AEC3). `stream_delay_ms` es `int | None`. None = WebRTC estima internamente.

### 1.5 AEC3Engine

| Parámetro | Unidad | Fuente | Rango válido | Consecuencia de exceder | Acción recomendada |
|-----------|--------|--------|--------------|------------------------|-------------------|
| `sample_rate` | Hz | `AEC3Engine.__init__` | 16000 | Error si != 16000 | Siempre 16000 |
| `delay_ms` | ms | `AEC3Engine.__init__` | 0-∞ | Alineación incorrecta | 40.0 (default) |
| `far_delay_ms` | ms | `AEC3Engine.__init__` | 0-∞ | FarEndBuffer delay | = delay_ms |
| `stream_delay_ms` | ms | `AEC3Engine.__init__` | int >= 0 | WebRTC buffer delay | None = default |
| `gap_tolerance_s` | seconds | `AEC3Engine.__init__` | 0-∞ | Detección de huecos | 0.004 (4ms) |
| `underflow_count` | count | `AEC3Engine` | 0-∞ | Pérdida de datos | Monitorear |
| `gap_count` | count | `AEC3Engine` | 0-∞ | Discontinuidades | Monitorear |
| `discontinuity_count` | count | `AEC3Engine` | 0-∞ | Realineaciones | Monitorear |

**Fuente:** `backend/voice/full_duplex.py`. Valores definidos por el proyecto.

### 1.6 FarEndBuffer

| Parámetro | Unidad | Fuente | Rango válido | Consecuencia de exceder | Acción recomendada |
|-----------|--------|--------|--------------|------------------------|-------------------|
| `capacity_s` | seconds | `FarEndBuffer.__init__` | 0-∞ | Pérdida de referencia | 2.0 (default) |
| `delay_ms` | ms | `FarEndBuffer.__init__` | 0-∞ | Alineación incorrecta | 40.0 (default) |
| `sample_rate` | Hz | `FarEndBuffer.__init__` | 16000 | Error si != 16000 | Siempre 16000 |
| `total_samples` | count | `FarEndBuffer` | 0-capacity*sr | Buffer overflow | Monitorear |

**Fuente:** `backend/voice/full_duplex.py`. Valores definidos por el proyecto.

### 1.7 InterruptionController

| Parámetro | Unidad | Fuente | Rango válido | Consecuencia de exceder | Acción recomendada |
|-----------|--------|--------|--------------|------------------------|-------------------|
| `speech_prob_threshold` | probability | `InterruptionConfig` | 0.0-1.0 | Sensibilidad barge-in | 0.5 (default) |
| `clean_rms_threshold` | RMS | `InterruptionConfig` | 0.0-1.0 | Detección de voz | 0.008 (default) |
| `confirm_ms` | ms | `InterruptionConfig` | 0-∞ | Tiempo de confirmación | 180 (default) |
| `double_talk_ratio` | ratio | `InterruptionConfig` | 0.0-∞ | Detección doble habla | 1.8 (default) |
| `allow_when_aec_error` | bool | `InterruptionConfig` | True/False | Barge-in con AEC error | True (default) |

**Fuente:** `backend/voice/full_duplex.py`. Valores definidos por el proyecto.

### 1.8 VoiceConfig (VoiceManager)

| Parámetro | Unidad | Fuente | Rango válido | Consecuencia de exceder | Acción recomendada |
|-----------|--------|--------|--------------|------------------------|-------------------|
| `sample_rate` | Hz | `VoiceConfig` | 16000 | Error si != 16000 | Siempre 16000 |
| `aec3_delay_ms` | ms | `VoiceConfig` | 0-∞ | Alineación incorrecta | 40.0 (default) |
| `stream_delay_ms` | ms | `VoiceConfig` | int >= 0 | WebRTC buffer delay | None = default |
| `input_gain` | factor | `VoiceConfig` | 0.0-∞ | Saturación si alto | 8.0 (default) |
| `vad_start` | RMS | `VoiceConfig` | 0.0-1.0 | Sensibilidad VAD | 0.012 (default) |
| `vad_end` | RMS | `VoiceConfig` | 0.0-1.0 | Fin de voz | 0.006 (default) |
| `vad_silence_ms` | ms | `VoiceConfig` | 0-∞ | Endpointing | 700 (default) |
| `barge_in_min_ms` | ms | `VoiceConfig` | 0-∞ | Habla mínima | 300 (default) |
| `barge_in_warmup_ms` | ms | `VoiceConfig` | 0-∞ | Calentamiento AEC | 1500 (default) |
| `echo_tail_ms` | ms | `VoiceConfig` | 0-∞ | Ventana anti-eco | 2000 (default) |

**Fuente:** `backend/voice/manager.py`. Valores definidos por el proyecto.

### 1.9 CalibrationProfile

| Parámetro | Unidad | Fuente | Rango válido | Consecuencia de exceder | Acción recomendada |
|-----------|--------|--------|--------------|------------------------|-------------------|
| `MIN_DELAY_MS` | ms | `calibration_store.py` | 1.0 | Rechazo si < 1 | No guardar |
| `MAX_DELAY_MS` | ms | `calibration_store.py` | 500.0 | Rechazo si > 500 | No guardar |
| `AEC3_VALID_SAMPLE_RATES` | Hz | `calibration_store.py` | {16000} | Rechazo si != 16000 | No guardar |
| `confidence` | probability | `CalibrationProfile` | 0.0-1.0 | Rechazo si < min | No guardar |
| `separation_reliable` | bool | `CalibrationProfile` | True/False | Estado pending/structural | No aplicar |

**Fuente:** `backend/voice/calibration_store.py`. Valores definidos por el proyecto.

### 1.10 calibrate_aec3.py

| Parámetro | Unidad | Fuente | Rango válido | Consecuencia de exceder | Acción recomendada |
|-----------|--------|--------|--------------|------------------------|-------------------|
| `SR` | Hz | `calibrate_aec3.py` | 16000 | Error si != 16000 | Siempre 16000 |
| `max_lag_s` | seconds | `calibrate_aec3.py` | 0.3 | Búsqueda limitada | 0.3 (300ms) |
| `min_confidence` | probability | `calibrate_aec3.py` | 0.5 | Rechazo si < 0.5 | No guardar perfil |
| `repeats` | count | `calibrate_aec3.py` | 1-∞ | Tiempo de medición | 3 (default) |
| `duration` | seconds | `calibrate_aec3.py` | 0.5-∞ | Duración señal | 1.5 (default) |
| `block_in` | samples | `calibrate_aec3.py` | max(64, 512*in_sr/SR) | Latencia captura | ~32ms |
| `block_out` | samples | `calibrate_aec3.py` | max(128, 1024*out_sr/SR) | Latencia salida | ~64ms |
| `ClockMapper(min_samples=16, max_residual_s=0.005)` | - | `calibrate_aec3.py` | - | Sincronización | 16 samples, 5ms residual |

**Fuente:** `scripts/calibrate_aec3.py`. Valores definidos por el proyecto.

### 1.11 xcorrelate.py

| Parámetro | Unidad | Fuente | Rango válido | Consecuencia de exceder | Acción recomendada |
|-----------|--------|--------|--------------|------------------------|-------------------|
| `max_lag_s` | seconds | `estimate_delay()` | 0.5 | Búsqueda limitada | 0.5 (default) |
| `min_confidence` | probability | `estimate_delay()` | 0.3 | Rechazo si < 0.3 | No usar resultado |
| `ambiguity_ratio` | ratio | `estimate_delay()` | 0.85 | Detección ambigüedad | 0.85 (default) |
| `neigh` | samples | `estimate_delay()` | ~10ms | Exclusión vecindad | 0.01*sample_rate |

**Fuente:** `backend/voice/xcorrelate.py`. Valores definidos por el proyecto.

## 2. Matriz de aborto

| Condición | Clasificación | Umbral | Fuente | Acción |
|-----------|---------------|--------|--------|--------|
| Dispositivo incorrecto | ABORTO INMEDIATO | stable_id no coincide | DeviceManager | Detener captura/reproducción |
| Entrada o salida incorrecta | ABORTO INMEDIATO | max_input/output_channels == 0 | PortAudio | No abrir stream |
| Frecuencia incompatible | ABORTO INMEDIATO | sample_rate != 16000 | VoiceConfig | No abrir stream |
| Canales incompatibles | ABORTO INMEDIATO | channels != 1 | VoiceConfig | No abrir stream |
| Dispositivo desconectado | ABORTO INMEDIATO | DeviceWatcher device_removed | DeviceWatcher | Detener captura/reproducción |
| Timestamp inválido | ABORTO INMEDIATO | extract_pa_timestamps → None | temporal_diag | Ignorar callback |
| ClockMapper no sincronizado | BLOQUEO ANTES DE INICIAR | ready() == False después de 5s | ClockMapper | No iniciar calibración |
| Deriva excesiva | ADVERTENCIA | abs(drift_ppm) > 1000 | ClockMapper | Registrar, no abortar |
| Callback bloqueado | ADVERTENCIA | interval > 100ms | TemporalTelemetry | Registrar, no abortar |
| Overrun | ADVERTENCIA | status.input_overflow > 0 | PortAudio | Registrar, realinear |
| Underrun | ADVERTENCIA | status.input_underflow > 0 | PortAudio | Registrar, realinear |
| Clipping persistente | ABORTO INMEDIATO | max(abs(audio)) > 1.0 por > 1s | numpy | Detener captura |
| Buffer desbordado | ABORTO INMEDIATO | FarEndBuffer.total_samples > capacity | FarEndBuffer | Reset buffer |
| Referencia Far-End obsoleta | ADVERTENCIA | FarEndBuffer.get_block → ceros | FarEndBuffer | Registrar, no abortar |
| Error AEC3 | ADVERTENCIA | error_count > 0 | AEC3Engine | Registrar, no abortar |
| Error de cierre de dispositivo | ABORTO INMEDIATO | close() lanza excepción | AudioManager | Forzar cierre |

**Nota:** Los umbrales marcados como "pendiente de decisión" no están definidos en el código o documentación técnica verificable. Deben definirse antes de la prueba física.

## 3. Protocolo de prueba propuesto

### Nivel 1 — Verificación de dispositivos

**Objetivo:** Confirmar que los dispositivos correctos están disponibles y configurados.

**Pasos:**
1. Ejecutar `DeviceManager.list_devices()` y verificar:
   - AVerMedia AM310 presente como entrada (`max_input_channels > 0`)
   - Realtek Speakers presente como salida (`max_output_channels > 0`)
   - Stable IDs: `WASAPI|Micrófono (AVerMedia AM310 USB Microphone)` y `WASAPI|Speaker (Realtek(R) Audio)`

2. Verificar selección:
   - `DeviceManager.select_input("aver")` devuelve índice del AVerMedia
   - `DeviceManager.select_input("system")` para salida devuelve Realtek

3. Verificar frecuencias/canales:
   - `AudioDevice.default_samplerate` compatible con 16000 Hz
   - `max_input_channels >= 1`, `max_output_channels >= 1`

4. Estado inicial:
   - `ClockMapper` vacío (samples=0)
   - `FarEndBuffer` vacío (total_samples=0)
   - `AEC3Engine` en estado inicial

**Criterios de aceptación:**
- ✅ Ambos dispositivos presentes y seleccionados correctamente
- ✅ Stable IDs coinciden con los esperados
- ✅ Frecuencias y canales compatibles
- ✅ Estado inicial limpio

**No ejecutar:** Reproducción de tonos, calibración, apertura de streams.

### Nivel 2 — Validación temporal

**Objetivo:** Verificar que los callbacks funcionan correctamente y el ClockMapper se sincroniza.

**Pasos:**
1. Apertura controlada:
   - `AudioManager.start_capture(callback)` con callback que registra timestamps
   - `AudioManager.play(audio, cancel_check=...)` para reproducción controlada

2. Captura de timestamps:
   - `extract_pa_timestamps(time_info)` devuelve `current_time` no None
   - `ClockMapper.observe(pa_time, monotonic)` registra muestras

3. Observación de callbacks:
   - `TemporalTelemetry.record_callback()` registra intervalos
   - `snapshot()` reporta jitter, overruns, underruns

4. Medición de deriva y estabilidad:
   - `ClockMapper.ready()` debe ser True después de suficientes muestras
   - `residual_rms` debe ser < 0.005s
   - `drift_ppm` debe ser < 1000

**Criterios de aceptación:**
- ✅ Callbacks activos y estables
- ✅ Timestamps disponibles y válidos
- ✅ ClockMapper sincronizado (ready=True)
- ✅ Deriva < 1000 ppm
- ✅ Residual < 5ms
- ✅ Sin overruns/underruns excesivos

**No ejecutar:** Activación de AEC3 adaptativo, calibración.

### Nivel 3 — Evaluación AEC3

**Objetivo:** Medir el retardo observado y evaluar la convergencia de AEC3.

**Pasos:**
1. Medición del retardo observado:
   - Señal de prueba: barrido logarítmico o clics
   - `xcorrelate.estimate_delay(reference, captured, sample_rate)`
   - `total_observed_ms` = retardo total medido

2. Alineación Far-End:
   - `aec3_alignment_delay_ms` = copia de `total_observed_ms` (por diseño)
   - `stream_delay_ms` = None (WebRTC usa default)

3. Convergencia y supresión de eco:
   - Monitorear `AEC3Engine.speech_probability`
   - Monitorear `AEC3Engine.gain_db`
   - Verificar que la señal limpia tiene menor energía que la referencia

4. Comparación entre señal cercana y referencia:
   - Calcular correlación entre `near` y `far`
   - Verificar que la supresión de eco es efectiva

**Criterios de aceptación:**
- ✅ Retardo observado en rango [1, 500] ms
- ✅ Confianza de correlación >= 0.5
- ✅ `separation_reliable` = True (si ClockMapper validado)
- ✅ AEC3 converge (speech_probability estable, gain_db razonable)
- ✅ Supresión de eco efectiva (energía limpia < energía referencia)

**No ejecutar:** Guardar perfil automáticamente, modificar `aec3_delay_ms`.

## 4. Fuentes técnicas

| Parámetro | Fuente | Verificación |
|-----------|--------|--------------|
| `sample_rate` | `VoiceConfig`, `AudioManager` | Código fuente |
| `block_size` | `AudioManager` | Código fuente |
| `stream_delay_ms` | `pywebrtc_audio` | Documentación WebRTC |
| `MIN_DELAY_MS` | `calibration_store.py` | Código fuente |
| `MAX_DELAY_MS` | `calibration_store.py` | Código fuente |
| `max_lag_s` | `calibrate_aec3.py` | Código fuente |
| `min_confidence` | `calibrate_aec3.py` | Código fuente |
| `ambiguity_ratio` | `xcorrelate.py` | Código fuente |
| `speech_prob_threshold` | `InterruptionConfig` | Código fuente |
| `clean_rms_threshold` | `InterruptionConfig` | Código fuente |
| `confirm_ms` | `InterruptionConfig` | Código fuente |
| `double_talk_ratio` | `InterruptionConfig` | Código fuente |

## 5. Valores pendientes de validación

| Parámetro | Valor actual | Pendiente de validar | Razón |
|-----------|--------------|---------------------|-------|
| `stream_delay_ms` | None | Medición real de latencia de buffer | No existe medición técnica válida |
| `aec3_alignment_delay_ms` | = total_observed_ms | Separación independiente | Por diseño, no es medición independiente |
| `drift_ppm` umbral | 1000 | Validación con hardware real | Basado en simulaciones |
| `residual_rms` umbral | 0.005s | Validación con hardware real | Basado en simulaciones |
| `jitter` umbral | < 10ms | Validación con hardware real | Basado en simulaciones |
| `callback interval` umbral | < 100ms | Validación con hardware real | Basado en simulaciones |
| `clipping` umbral | > 1.0 por > 1s | Validación con hardware real | Basado en simulaciones |

## 6. Veredicto

# **UMBRALES PARCIALMENTE DEFINIDOS**

### Justificación

Los umbrales están parcialmente definidos:
- ✅ Parámetros técnicos identificados y documentados
- ✅ Límites de bibliotecas (PortAudio, WebRTC) identificados
- ✅ Decisiones propias del proyecto documentadas
- ✅ Matriz de aborto creada con clasificaciones
- ✅ Protocolo de prueba en tres niveles diseñado

### Observaciones

1. **`stream_delay_ms` siempre None:** Correcto por ahora, pero limita la personalización de AEC3.

2. **`aec3_alignment_delay_ms` no es independiente:** Es copia de `total_observed_ms` por diseño.

3. **Umbrales basados en simulaciones:** Algunos umbrales (drift, residual, jitter) necesitan validación con hardware real.

4. **Precheck simulado:** No reemplaza validación física. Un `READY` simulado no autoriza calibración.

### Recomendación

**NO AUTORIZAR TODAVÍA.**

Se requiere:
1. Validar umbrales con hardware real en Nivel 1 y Nivel 2.
2. Implementar precheck real (no simulado) que abra dispositivos.
3. Medir latencia de buffer real para `stream_delay_ms`.
4. Verificar convergencia AEC3 con audio real.
5. Definir umbrales pendientes de validación.

**La siguiente fase (MARK 7.10.3-B) debe ser una prueba física controlada con precheck real y criterios de aborto definidos.**
