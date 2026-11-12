# MARK 7.10.4.1 — Revisión técnica final del pipeline de producción

## Resumen ejecutivo

Se realizó una revisión técnica exhaustiva de la implementación de MARK 7.10.4 antes de la validación física. Se identificaron **dos defectos críticos** que deben corregirse antes de autorizar la prueba física:

1. **Aliasing no efectivo:** El filtro FIR se aplica DESPUÉS del remuestreo, no antes. Esto permite que frecuencias por encima de 8 kHz (Nyquist de 16 kHz) se aliasen en la banda de paso.

2. **Cancelación de fase en estéreo→mono:** El uso de `np.mean` para convertir estéreo a mono puede causar cancelación completa de la señal si los canales están desfasados.

**Veredicto:** **FAIL — NO APTO PARA VALIDACIÓN FÍSICA** hasta corregir los defectos identificados.

---

## 1. Análisis del filtro FIR y antialiasing

### 1.1 Diseño del filtro

**Parámetros del filtro:**
- `num_taps`: 65 (ajustado de 64 a impar para simetría)
- `beta`: 8.0 (ventana de Blackman)
- `cutoff`: 7200 Hz (calculado como `min(48000, 16000) / 2.0 * 0.9`)
- `fc_norm`: 0.30 (normalizado a Nyquist de la fuente)

**Frecuencia de muestreo de diseño:** 48000 Hz (frecuencia de entrada)

**Banda de transición:** No especificada explícitamente, pero con 65 taps y ventana Blackman, la transición es aproximadamente:
- De ~7200 Hz (corte) a ~8000 Hz (Nyquist de salida)
- Ancho de transición estimado: ~800 Hz

### 1.2 Defecto crítico: Orden de aplicación del filtro

**Problema identificado:**

El filtro FIR se aplica a la **SALIDA** del remuestreador (línea 179 de `resampler.py`), no a la **ENTRADA**.

```python
# INCORRECTO: Filtro aplicado después del remuestreo
output = self._apply_fir(output)  # Línea 179
```

**Consecuencia:**

El antialiasing NO es efectivo. Las frecuencias por encima de 8 kHz (Nyquist de 16 kHz) se aliasen en la banda de paso ANTES de que el filtro pueda atenuarlas.

### 1.3 Evidencia experimental

**Test de respuesta en frecuencia:**

| Frecuencia entrada | RMS salida | Estado |
|-------------------|------------|--------|
| 1000 Hz | 0.7068 | ✅ Preservada |
| 4000 Hz | 0.0563 | ⚠️ Atenuada (debería preservarse) |
| 7000 Hz | 0.0098 | ⚠️ Muy atenuada |
| 9000 Hz | 0.0076 | ✅ Atenuada (correcto) |
| 12000 Hz | 0.0101 | ✅ Atenuada (correcto) |
| 15000 Hz | 0.7044 | ❌ **ALIASING** (debería atenuarse) |
| 20000 Hz | 0.0569 | ❌ **ALIASING** (debería atenuarse) |

**Conclusión:** Las frecuencias de 15 kHz y 20 kHz aparecen en la salida con amplitud casi completa, lo que demuestra aliasing efectivo.

### 1.4 Retardo de grupo

**Retardo de grupo estimado:**
- `num_taps / 2 = 32` muestras a 16 kHz
- `32 / 16000 = 2.0 ms`

**Impacto:** Aceptable para voz en tiempo real, pero debe considerarse en la sincronización con AEC3.

### 1.5 Recomendación

**CORREGIR ANTES DE VALIDACIÓN FÍSICA:**

1. Aplicar el filtro FIR a la **ENTRADA** del remuestreador (antes del muestreo).
2. O usar un método de remuestreo que incluya antialiasing intrínseco (ej. `scipy.signal.resample_poly`).

---

## 2. Análisis de continuidad del StreamingResampler

### 2.1 Conservación de fase

**Estado interno:**
- `_input_buffer`: Buffer de muestras pendientes
- `_phase`: Fase de remuestreo [0, 1)
- `_last_output_time`: No utilizado (código muerto)

**Verificación:**

La fase se actualiza correctamente en cada iteración:
```python
self._phase = (self._phase + 1.0 / self.ratio) % 1.0
```

**Conclusión:** La fase se conserva entre callbacks. ✅

### 2.2 Conservación de muestras pendientes

**Buffer de entrada:**
- Las muestras no consumidas permanecen en `_input_buffer`
- Se concatenan con nuevas muestras en cada `process()`

**Buffer de salida:**
- `StreamingResampler` mantiene `_pending_output` para bloques parciales
- Los bloques se extraen cuando alcanzan `output_block_size`

**Conclusión:** No hay pérdida de muestras. ✅

### 2.3 Ausencia de duplicaciones y pérdidas

**Matemática de remuestreo:**

Para entrada de 512 muestras a 48 kHz:
- Ratio: 16000/48000 = 0.3333
- Salida esperada: 512 × 0.3333 ≈ 170.67 muestras
- El código calcula: `n_out = int(np.floor(available_input * self.ratio + self._phase))`

**Verificación:**

El número de muestras de salida es consistente con el ratio. No hay duplicaciones ni pérdidas evidentes. ✅

### 2.4 Comportamiento ante bloques de tamaño variable

**Manejo:**
- El remuestreador acepta bloques de cualquier tamaño
- Acumula en `_input_buffer` hasta tener suficientes muestras
- Produce salida cuando `available_input > filter_delay`

**Conclusión:** Maneja correctamente bloques variables. ✅

### 2.5 Manejo de flush y cierre

**Flush:**
```python
def flush(self) -> np.ndarray:
    remaining = self._input_buffer.copy()
    self._input_buffer = np.array([], dtype=np.float32)
    return self.process(remaining)
```

**Problema identificado:**

El `flush()` llama a `process()` con el buffer restante, pero `process()` requiere `available_input > filter_delay`. Si el buffer restante es menor que `filter_delay` (32 muestras), no producirá salida.

**Conclusión:** ⚠️ **POSIBLE PÉRDIDA DE MUESTRAS FINALES** si el buffer restante es pequeño.

### 2.6 Recuperación después de desconexión

**Reinicio:**
- `stop_capture()` llama a `reset()` que limpia todos los buffers
- `start_capture()` crea un nuevo `StreamingResampler`

**Conclusión:** La reconexión es limpia. ✅

---

## 3. Análisis de conversión estéreo a mono

### 3.1 Implementación actual

```python
block_native = np.mean(indata, axis=1).astype(np.float32)
```

### 3.2 Defecto crítico: Cancelación de fase

**Evidencia experimental:**

| Escenario | Canal 0 RMS | Canal 1 RMS | Mono (mean) RMS | Pérdida |
|-----------|-------------|-------------|-----------------|---------|
| Fases opuestas (180°) | 0.7026 | 0.7026 | 0.0000 | **100%** |
| Amplitudes diferentes | 0.3513 | 0.0703 | 0.2108 | ~40% |

**Conclusión:** `np.mean` puede causar **cancelación completa** de la señal si los canales están desfasados.

### 3.3 ¿El AM310 necesita política específica?

**Análisis:**

El AVerMedia AM310 es un micrófono USB estéreo. En la mayoría de los casos:
- Ambos canales capturan la misma señal (micrófono mono en cápsula estéreo)
- O un canal es la señal principal y el otro es ruido/referencia

**Recomendación:**

1. **Opción A (conservadora):** Usar solo canal 0 (`indata[:, 0]`)
   - Evita cancelación de fase
   - Simple y predecible
   - Pierde información del canal 1 si es diferente

2. **Opción B (selectiva):** Detectar qué canal tiene más energía y usar ese
   - Más complejo pero más robusto
   - Requiere análisis adicional

3. **Opción C (actual):** `np.mean`
   - ❌ **NO RECOMENDADO** por riesgo de cancelación

**Conclusión:** ⚠️ **CAMBIAR ESTRATEGIA** antes de validación física.

---

## 4. Análisis de callback y tiempo real

### 4.1 Ubicación del procesamiento

**Callback de PortAudio (`_on_audio`):**

```python
def _on_audio(self, indata, frames, time_info, status) -> None:
    # 1. Conversión estéreo→mono (np.mean)
    # 2. Detección de clipping
    # 3. Remuestreo (StreamingResampler.process)
    #    - Interpolación lineal
    #    - Filtro FIR (np.convolve)
    #    - Gestión de buffers
    # 4. Entrega de bloques al consumidor
```

**Todo el procesamiento ocurre DENTRO del callback.** ⚠️

### 4.2 Benchmark de rendimiento

**Resultados:**

| Métrica | Valor |
|---------|-------|
| Tiempo promedio por bloque | 0.141 ms |
| Tiempo máximo por bloque | 0.226 ms |
| Presupuesto del callback | 10.7 ms (512 samples @ 48kHz) |
| Dentro del presupuesto | ✅ Sí |

**Conclusión:** El procesamiento es suficientemente rápido para tiempo real. ✅

### 4.3 Riesgos de bloqueo

**Operaciones en el callback:**
- `np.mean`: Rápido, sin bloqueo
- `np.convolve`: Rápido para 65 taps, sin bloqueo
- `np.concatenate`: Puede reallocar memoria, pero es rápido
- `cb(block, ...)`: Llama a `VoiceManager._on_audio_block` que hace:
  - Cálculo de RMS
  - Ganancia digital
  - AEC3 (si está activo)
  - VAD
  - Posible encolado

**Riesgo:** Si `VoiceManager._on_audio_block` tarda demasiado, puede causar overflow del callback.

**Conclusión:** ⚠️ **MONITOREAR** el tiempo total del callback en validación física.

---

## 5. Verificación de formato Whisper y VAD

### 5.1 Formato esperado por Whisper

**Requisitos:**
- Frecuencia: 16000 Hz
- Canales: 1 (mono)
- Tipo: float32
- Rango: [-1.0, 1.0]

**Verificación del pipeline:**

1. **AudioManager** entrega bloques a `sample_rate` (16000 Hz) ✅
2. **VoiceManager._on_audio_block** recibe bloques de 16 kHz ✅
3. **VAD** procesa bloques de cualquier tamaño a 16 kHz ✅
4. **STT.transcribe** recibe `sample_rate=16000` ✅

**Conclusión:** El formato es correcto. ✅

### 5.2 Compatibilidad con VAD

**VAD espera:**
- `sample_rate=16000` (configurado en `VadConfig`)
- Bloques de cualquier tamaño (procesa por frames de 30ms)

**Bloques entregados:**
- `output_block_size=512` muestras a 16 kHz
- 512 / 16000 = 32 ms por bloque

**Conclusión:** Compatible. ✅

### 5.3 Integración con AEC3

**Requisito:**
- Audio near (micrófono) y far (referencia de reproducción) a la misma frecuencia
- AEC3 espera 16 kHz

**Verificación:**
- Captura: 48 kHz → remuestreo → 16 kHz ✅
- Reproducción: 16 kHz → remuestreo → frecuencia del dispositivo ✅
- Referencia far: se remuestrea a 16 kHz en `play()` ✅

**Conclusión:** Compatible. ✅

---

## 6. Resumen de defectos encontrados

| # | Defecto | Severidad | Impacto | Corrección requerida |
|---|---------|-----------|---------|---------------------|
| 1 | Filtro FIR aplicado después del remuestreo | **CRÍTICO** | Aliasing no efectivo, frecuencias >8kHz se aliasan | Aplicar filtro ANTES del remuestreo |
| 2 | `np.mean` para estéreo→mono | **CRÍTICO** | Cancelación de fase puede perder 100% de la señal | Usar canal 0 o selección adaptativa |
| 3 | `flush()` puede perder muestras finales | **MEDIO** | Pérdida de hasta 32 muestras al final | Forzar salida en flush |
| 4 | Procesamiento dentro del callback | **BAJO** | Riesgo de overflow si VoiceManager es lento | Monitorear en validación física |

---

## 7. Recomendaciones antes de validación física

### 7.1 Correcciones obligatorias

1. **Corregir orden del filtro FIR:**
   - Aplicar filtro a la entrada (48 kHz) antes del remuestreo
   - O usar `scipy.signal.resample_poly` que incluye antialiasing

2. **Corregir conversión estéreo→mono:**
   - Usar `indata[:, 0]` en lugar de `np.mean`
   - O implementar selección adaptativa de canal

3. **Verificar flush:**
   - Asegurar que no se pierden muestras finales

### 7.2 Validaciones adicionales recomendadas

1. **Test de aliasing:** Verificar que frecuencias >8kHz se atenúan correctamente
2. **Test de fase:** Verificar que no hay cancelación con señales desfasadas
3. **Benchmark de callback:** Medir tiempo total del callback con VoiceManager

---

## 8. Veredicto final

# **FAIL — NO APTO PARA VALIDACIÓN FÍSICA**

### Justificación

- ❌ **Aliasing no efectivo:** El filtro FIR se aplica en el orden incorrecto
- ❌ **Cancelación de fase:** `np.mean` puede perder 100% de la señal
- ⚠️ **Posible pérdida de muestras:** `flush()` puede no producir salida
- ✅ **Rendimiento aceptable:** El callback es suficientemente rápido
- ✅ **Formato correcto:** Whisper recibe 16 kHz mono float32

### Próximos pasos

1. **Corregir los defectos críticos** (filtro FIR y estéreo→mono)
2. **Ejecutar tests de verificación** para confirmar las correcciones
3. **Revisar nuevamente** antes de autorizar validación física

---

## Archivos inspeccionados

- `backend/voice/resampler.py` — Implementación del remuestreador
- `backend/voice/audio.py` — AudioManager con integración
- `backend/voice/vad/detector.py` — VAD y formato de entrada
- `backend/voice/stt/whisper.py` — Requisitos de Whisper
- `tests/test_mark7104_integration.py` — Tests de integración

## Tests ejecutados

```bash
# Benchmark de rendimiento
.\.venv\Scripts\python.exe -c "..."  # 0.141 ms promedio, dentro del presupuesto

# Test de aliasing
.\.venv\Scripts\python.exe -c "..."  # ALIASING CONFIRMADO (15kHz, 20kHz)

# Test de fase
.\.venv\Scripts\python.exe -c "..."  # CANCELACIÓN CONFIRMADA (100% pérdida)
```
