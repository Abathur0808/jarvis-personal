# MARK 7.9.3 — Corrección del contrato temporal AEC3 y validación automatizada

## Resumen ejecutivo

Se corrigieron los defectos de implementación identificados en la auditoría MARK 7.9.2. Los cambios establecen un contrato temporal coherente entre calibración, almacenamiento y el motor AEC3, eliminando la confusión de nomenclatura y la estimación falsa de `stream_delay_ms`.

## Archivos modificados

| Archivo | Cambios |
|---------|---------|
| `backend/voice/full_duplex.py` | Renombrado `stream_delay_ms` → `far_delay_ms`; validación de tipo int; corrección de `float()` → `int()` |
| `backend/voice/manager.py` | `VoiceConfig.stream_delay_ms` cambiado a `int \| None` |
| `backend/voice/calibration_store.py` | `CalibrationProfile.stream_delay_ms` cambiado a `int \| None`; validación actualizada |
| `scripts/calibrate_aec3.py` | Eliminada estimación falsa de `stream_delay_ms`; documentación actualizada |
| `tests/test_mark793_contracts.py` | **Nuevo**: 26 tests deterministas |
| `tests/test_mark79_calibration.py` | Actualizado para `stream_delay_ms` como int |
| `tests/test_mark76_hotswap.py` | Actualizado para `far_delay_ms` |

## Defectos corregidos

### 1. Confusión de nomenclatura `stream_delay_ms`

**Antes:**
- `AEC3Engine.stream_delay_ms` = retardo de `FarEndBuffer` (alineación near/far)
- `AudioProcessor.stream_delay_ms` = pista de latencia de buffer WebRTC

**Después:**
- `AEC3Engine.far_delay_ms` = retardo de `FarEndBuffer` (inequívoco)
- `AudioProcessor.stream_delay_ms` = pista de latencia de buffer WebRTC (solo en constructor)

### 2. Tipo incorrecto de `stream_delay_ms`

**Antes:** `float(stream_delay_ms)` — fallaba con `TypeError` si el valor no era entero.

**Después:** Validación estricta:
- `int` requerido (no `float`, no `bool`)
- `>= 0` requerido
- `None` = no especificado (WebRTC usa default interno)

### 3. Estimación falsa de `stream_delay_ms`

**Antes:** `stream_delay_ms = out_period_ms + in_period_ms` (suma de periodos de callback).

**Después:** `stream_delay_ms = None` siempre. No existe medición técnica válida para determinar la latencia de buffer interna de `AudioProcessor`.

### 4. `aec3_alignment_delay_ms` como copia de `total_observed_ms`

**Estado:** Documentado explícitamente que NO es una medición independiente. Es el mismo valor por diseño de la arquitectura actual.

## Contratos temporales

### Antes (MARK 7.9)

```
total_observed_ms = correlación cruzada (medición real)
aec3_alignment_delay_ms = copia de total_observed_ms (no independiente)
stream_delay_ms = suma de periodos de callback (estimación falsa)
```

### Después (MARK 7.9.3)

```
total_observed_ms = correlación cruzada (medición real)
aec3_alignment_delay_ms = copia de total_observed_ms (documentado como no independiente)
stream_delay_ms = None (sin medición válida; WebRTC usa default)
```

## Flujo de valores

```
calibrate_aec3.py
    ↓ _estimate_latency_breakdown()
    ├─ total_observed_ms = agg["delay_ms_mean"] (correlación)
    ├─ aec3_alignment_delay_ms = total_observed_ms (por diseño)
    └─ stream_delay_ms = None (sin medición)
    ↓
CalibrationProfile (schema_version=2)
    ├─ stream_delay_ms: int | None = None
    └─ separation_reliable: bool
    ↓
CalibrationStore.get() → solo si profile_state() == 'ready'
    ↓
VoiceManager._apply_calibration_profile()
    ├─ config.aec3_delay_ms = aec3_alignment_delay_ms (FarEndBuffer)
    └─ config.stream_delay_ms = profile.stream_delay_ms (None)
    ↓
FullDuplexConfig.stream_delay_ms = None
    ↓
AEC3Engine.__init__(stream_delay_ms=None)
    ├─ self.far_delay_ms = delay_ms (FarEndBuffer)
    ├─ self._ap_stream_delay_ms = None (validado)
    └─ AudioProcessor(stream_delay_ms=0)  # default WebRTC
```

## Política cuando `stream_delay_ms` no puede medirse

**Decisión:** `stream_delay_ms = None` siempre.

**Justificación:**
- No existe una fuente de medición técnica válida para la latencia de buffer interna de `AudioProcessor`.
- La suma de periodos de callback NO representa latencia de buffer de audio.
- WebRTC AEC3 tiene su propio mecanismo interno de estimación de delay.
- Introducir un valor arbitrario sería peor que usar el default de WebRTC.

**Validación aplicada si en el futuro se incorpora medición:**
- Tipo: `int` (no `float`, no `bool`)
- Rango: `>= 0`
- `None` = no especificado
- Rechazo de valores negativos o no enteros

## Tests nuevos

`tests/test_mark793_contracts.py` — 26 tests:

| Categoría | Tests |
|-----------|-------|
| Construcción AudioProcessor | 6 |
| Separación de retardos | 4 |
| Validación stream_delay_ms | 7 |
| Perfiles de calibración | 6 |
| Estados de perfil | 3 |
| Compatibilidad histórica | 1 |

**Cobertura clave:**
- `stream_delay_ms=None` omite el argumento ✓
- `stream_delay_ms=50` (int) llega correctamente ✓
- `stream_delay_ms=50.7` (float) rechazado ✓
- `stream_delay_ms=-10` rechazado ✓
- `far_delay_ms` no afecta `stream_delay_ms` ✓
- `set_delay_ms` solo modifica `far_delay_ms` ✓
- Perfil histórico `19b978c69535cc31` intacto ✓

## Resultado de tests

### `test_full_duplex.py`

```
59 passed in 1.12s
```

### Suite completa

```
901 passed, 1 failed, 7 warnings in 172.35s
```

**Fallo preexistente (no relacionado):**
- `tests/test_conversational_suite.py::test_context_name` — El asistente responde "Me llamo JARVIS" en lugar de mencionar "diego". Es un test de conversación, no de audio/calibración.

**Skips:** 0 (todos los módulos están instalados en `.venv`).

## Confirmación de perfil histórico

El perfil `19b978c69535cc31` **NO fue modificado**:
- `data/aec3_calibrations.json` no fue tocado.
- `CalibrationProfile.from_dict()` con schema_version=1 produce `stream_delay_ms=None`, `separation_reliable=False`, `profile_state()='pending'`.
- El valor `aec3_delay_ms=289.5` se preserva (información histórica intacta).

## Limitaciones pendientes de validación física

1. **ClockMapper con hardware real:** No hay evidencia de que `clock_mapper.samples > 0` con PortAudio real. Solo mocks.

2. **`stream_delay_ms` siempre None:** No existe medición técnica válida. WebRTC usa su valor interno.

3. **`aec3_alignment_delay_ms` no es independiente:** Es copia de `total_observed_ms` por diseño. Si en el futuro se implementa una medición separada, este campo debería actualizarse.

4. **Separación de retardos:** `separation_reliable=True` solo valida sincronización de relojes, no medición de `stream_delay_ms`.

## Veredicto

# **IMPLEMENTACIÓN CORREGIDA — APTO PARA AUDITORÍA DE CÓDIGO**

Los defectos de implementación han sido corregidos:
- Contratos temporales coherentes y documentados.
- Tipo `int` para `stream_delay_ms` validado.
- Nomenclatura `far_delay_ms` vs `stream_delay_ms` aclarada.
- Estimación falsa eliminada.
- 26 tests nuevos verifican el contrato.
- 59 tests de `test_full_duplex.py` pasan.
- 901 tests de la suite pasan (1 fallo preexistente no relacionado).

**NO se autoriza calibración física en esta fase.** La siguiente etapa será una revisión independiente del informe y del código modificado.
