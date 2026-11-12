# Comparación de Bibliotecas de Audio

## Resumen Ejecutivo

Se investigaron 6 proyectos open source para determinar la mejor combinación de dependencias para la arquitectura universal de JARVIS.

## Proyectos Evaluados

### 1. miniaudio / pyminiaudio

**Repositorio:** https://github.com/mackron/miniaudio, https://github.com/irmen/pyminiaudio

**Descripción:** Biblioteca C de un solo archivo para playback y captura de audio, con bindings Python.

**Plataformas:** Windows, macOS, Linux, iOS, Android, Web (Emscripten)

**Python:** 3.10+ (pyminiaudio), compatible con PyPy

**Licencia:** MIT

**Ventajas:**
- ✅ Multiplataforma real (incluye iOS/Android)
- ✅ Un solo archivo C, sin dependencias
- ✅ Soporte para WASAPI, CoreAudio, ALSA, PulseAudio, JACK, AAudio, OpenSL
- ✅ Decoders integrados (WAV, FLAC, MP3, Vorbis)
- ✅ Pythonic API con pyminiaudio
- ✅ Mantenimiento activo

**Desventajas:**
- ❌ No tiene detección de hotplug nativa
- ❌ API de bajo nivel (requiere más código)
- ❌ No expone todas las capacidades del dispositivo

**Compatibilidad con FastAPI:** ✅ Sí (es solo una biblioteca de audio)

**Veredicto:** ✅ **RECOMENDADO** - Buena opción para reemplazar sounddevice en el futuro

---

### 2. CPAL (Rust Audio)

**Repositorio:** https://github.com/RustAudio/cpal

**Descripción:** Biblioteca de audio de bajo nivel escrita en Rust.

**Plataformas:** Windows (WASAPI, ASIO), macOS (CoreAudio), Linux (ALSA, JACK, PulseAudio, PipeWire), iOS, Android (AAudio), WebAssembly

**Python:** No directamente (requiere bindings o FFI)

**Licencia:** Apache-2.0

**Ventajas:**
- ✅ Multiplataforma excelente
- ✅ Soporte para ASIO (baja latencia)
- ✅ API moderna y segura (Rust)
- ✅ Enumeración de dispositivos completa
- ✅ Soporte para hotplug (parcial, issue #373 abierto)

**Desventajas:**
- ❌ Requiere Rust toolchain
- ❌ No tiene bindings Python oficiales
- ❌ Integración compleja con Python
- ❌ Hotplug aún no está completo
- ❌ No es práctico para proyecto Python puro

**Compatibilidad con FastAPI:** ⚠️ Requiere FFI o servicio separado

**Veredicto:** ❌ **NO RECOMENDADO** - Costo de integración alto para beneficio marginal

---

### 3. audio-hotplug

**Repositorio:** https://github.com/LedFx/audio-hotplug

**Descripción:** Biblioteca Python para detección de hotplug de dispositivos de audio.

**Plataformas:** Windows (pycaw), macOS (pyobjc), Linux (pyudev)

**Python:** 3.8+

**Licencia:** MIT

**Ventajas:**
- ✅ Enfoque específico en hotplug
- ✅ Debouncing para evitar callback storms
- ✅ Soporte async
- ✅ Ligero y enfocado

**Desventajas:**
- ❌ Solo detección, no captura/reproducción
- ❌ Requiere dependencias específicas por plataforma
- ❌ No tan maduro como otras opciones

**Compatibilidad con FastAPI:** ✅ Sí

**Veredicto:** ⚠️ **OPCIONAL** - Útil como complemento para hotplug, pero no esencial

---

### 4. sensortap

**Repositorio:** https://github.com/BaselAshraf81/sensortap

**Descripción:** Framework de descubrimiento de sensores para Python.

**Plataformas:** Windows (completo), Linux (planeado)

**Python:** 3.8+

**Licencia:** MIT

**Ventajas:**
- ✅ Arquitectura de adaptadores elegante
- ✅ Descubrimiento de sensores diverso
- ✅ Consent-gated para sensores sensibles
- ✅ CLI y API Python

**Desventajas:**
- ❌ Enfoque en sensores, no audio específico
- ❌ Windows-only actualmente
- ❌ No es una biblioteca de audio

**Compatibilidad con FastAPI:** ✅ Sí

**Veredicto:** ❌ **NO RECOMENDADO** - No es específico de audio

---

### 5. psutil

**Repositorio:** https://github.com/giampaolo/psutil

**Descripción:** Biblioteca para información de procesos y sistema.

**Plataformas:** Linux, Windows, macOS, FreeBSD, OpenBSD, NetBSD, Solaris, AIX

**Python:** 2.7, 3.4+

**Licencia:** BSD

**Ventajas:**
- ✅ Multiplataforma excelente
- ✅ Información de CPU, memoria, disco, red
- ✅ Muy maduro y mantenido
- ✅ Wheels precompilados

**Desventajas:**
- ❌ No es específico de audio
- ❌ No detecta dispositivos de audio

**Compatibilidad con FastAPI:** ✅ Sí

**Veredicto:** ✅ **YA EN USO** - Usado para EnvironmentDiscovery

---

### 6. sounddevice (actual)

**Repositorio:** https://github.com/spatialaudio/python-sounddevice

**Descripción:** Bindings Python para PortAudio.

**Plataformas:** Windows, macOS, Linux

**Python:** 3.7+

**Licencia:** MIT

**Ventajas:**
- ✅ Basado en PortAudio (maduro)
- ✅ API simple y Pythonic
- ✅ Ya integrado en JARVIS
- ✅ Soporte para WASAPI, CoreAudio, ALSA

**Desventajas:**
- ❌ No soporta iOS/Android directamente
- ❌ No tiene hotplug nativo
- ❌ Limitado en algunas plataformas

**Compatibilidad con FastAPI:** ✅ Sí

**Veredicto:** ✅ **MANTENER** - Ya funciona bien, no hay razón para cambiar

---

## Decisión de Adopción

### Combinación Recomendada

1. **sounddevice** (actual) - Captura y reproducción de audio
2. **psutil** (actual) - Información del sistema
3. **pyminiaudio** (futuro) - Alternativa para plataformas móviles
4. **audio-hotplug** (opcional) - Mejora de detección de hotplug

### Justificación

- **No cambiar sounddevice**: Ya funciona bien en Windows/Linux/macOS
- **Mantener psutil**: Ya usado para EnvironmentDiscovery
- **Evaluar pyminiaudio**: Para soporte futuro de iOS/Android
- **Considerar audio-hotplug**: Para mejorar detección de hotplug

### No Adoptar

- **CPAL**: Requiere Rust, costo de integración alto
- **sensortap**: No es específico de audio
- **Múltiples motores de audio**: No es necesario, sounddevice es suficiente

## Matriz de Compatibilidad

| Biblioteca | Windows | Linux | macOS | iOS | Android | Python | FastAPI |
|------------|---------|-------|-------|-----|---------|--------|---------|
| sounddevice | ✅ | ✅ | ✅ | ❌ | ❌ | ✅ | ✅ |
| pyminiaudio | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| CPAL | ✅ | ✅ | ✅ | ✅ | ✅ | ⚠️ | ⚠️ |
| audio-hotplug | ✅ | ✅ | ✅ | ❌ | ❌ | ✅ | ✅ |
| sensortap | ✅ | ❌ | ❌ | ❌ | ❌ | ✅ | ✅ |
| psutil | ✅ | ✅ | ✅ | ❌ | ❌ | ✅ | ✅ |

## Conclusión

La combinación actual (sounddevice + psutil) es suficiente para la mayoría de casos. Para soporte futuro de iOS/Android, se recomienda evaluar pyminiaudio como alternativa o complemento.

No se recomienda introducir Rust (CPAL) o múltiples motores de audio, ya que el costo de integración no justifica el beneficio.
