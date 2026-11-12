# Arquitectura Universal Adaptativa de JARVIS

## Resumen

JARVIS ha evolucionado desde una arquitectura específica del HP Omen con AVerMedia AM310 a una arquitectura universal que puede adaptarse a diferentes plataformas, hardware y entornos.

## Componentes Principales

### 1. Capa Universal de Hardware y Dispositivos

#### AudioInputAdapter / AudioOutputAdapter
Interfaces para abstracción de dispositivos de entrada y salida de audio.

#### AudioDeviceDiscovery
Descubrimiento automático de dispositivos de audio disponibles.

#### AudioCapabilityInspector
Inspección detallada de capacidades de dispositivos (sample rates, canales, formatos, buffers).

#### AudioHotplugMonitor
Monitoreo de conexión/desconexión de dispositivos en tiempo real.

#### EnvironmentDiscovery
Descubrimiento del entorno de ejecución (plataforma, CPU, memoria, GPU, almacenamiento, red, permisos).

#### HardwareCapabilityProvider
Proveedor de información detallada de hardware.

#### RuntimeProfileManager
Gestión de perfiles de ejecución basados en capacidades detectadas.

### 2. Fuentes de Audio Remotas

#### RemoteAudioSource
Contrato para clientes móviles (iOS, Android) que se conectan como fuentes de audio remotas.

#### RemoteAudioSession
Gestión de sesiones de audio remoto con autenticación, buffering y estadísticas.

#### RemoteAudioConfig
Configuración de transporte, audio, buffering y reconexión.

### 3. Implementaciones

#### SystemEnvironmentDiscovery
Implementación usando `platform` y `psutil`.

#### SystemHardwareCapabilityProvider
Implementación usando `psutil` y `nvidia-smi`.

#### SystemAudioDeviceDiscovery
Implementación usando `sounddevice` (PortAudio).

#### SystemAudioHotplugMonitor
Implementación usando sondeo periódico (puede mejorarse con audio-hotplug).

#### SystemRuntimeProfileManager
Implementación con persistencia en disco.

#### MockRemoteAudioSource
Implementación mock para testing.

## Flujo de Datos

```
┌─────────────────────────────────────────────────────────────┐
│                    UniversalAudioManager                     │
├─────────────────────────────────────────────────────────────┤
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐      │
│  │ Environment  │  │   Hardware   │  │   Device     │      │
│  │  Discovery   │  │  Capability  │  │  Discovery   │      │
│  │              │  │  Provider    │  │              │      │
│  └──────────────┘  └──────────────┘  └──────────────┘      │
│         │                  │                  │            │
│         └──────────────────┴──────────────────┘            │
│                            │                               │
│                    ┌───────▼────────┐                      │
│                    │ RuntimeProfile │                      │
│                    │    Manager     │                      │
│                    └───────┬────────┘                      │
│                            │                               │
│         ┌──────────────────┼──────────────────┐            │
│         │                  │                  │            │
│  ┌──────▼──────┐   ┌──────▼──────┐   ┌──────▼──────┐      │
│  │ AudioInput  │   │ AudioOutput │   │ RemoteAudio │      │
│  │  Adapter    │   │  Adapter    │   │   Source    │      │
│  └─────────────┘   └─────────────┘   └─────────────┘      │
│                                                             │
│  ┌─────────────────────────────────────────────────────┐   │
│  │              AudioHotplugMonitor                     │   │
│  │         (Monitoreo de cambios de dispositivos)       │   │
│  └─────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────┘
```

## Adaptabilidad

### Detección Automática
- Plataforma (Windows, Linux, macOS, iOS, Android)
- CPU (núcleos, frecuencia, arquitectura)
- Memoria (total, disponible)
- GPU (disponibilidad, memoria, CUDA)
- Almacenamiento (total, disponible)
- Red (disponibilidad, tipo)
- Permisos (micrófono, cámara)
- Dependencias (sounddevice, numpy, psutil, faster-whisper)

### Selección de Dispositivos
- Automática basada en capacidades
- Manual por stable_id
- Fallback a dispositivos alternativos
- Soporte para USB, Bluetooth, integrado

### Perfiles de Ejecución
- Generación automática basada en entorno
- Ajuste de sample rate, block size, canales
- Selección de modelo STT según recursos
- Configuración de VAD según plataforma
- Persistencia en disco

### Fuentes Remotas
- Soporte para iOS y Android
- Autenticación y sesiones
- Buffering y manejo de pérdida de paquetes
- Reconexión automática
- Configuración de calidad y formato

## Integración con MARK 7.11

La capa universal **NO modifica** el pipeline existente:
- DeviceManager → AudioManager → StreamingResampler → StereoToMonoConverter → VoiceManager → VAD → Whisper/STT

Es una capa de abstracción que permite:
- Incorporar nuevos proveedores sin cambiar el núcleo
- Adaptarse a diferentes entornos
- Soportar clientes móviles
- Detectar y manejar cambios de hardware

## Plataformas Soportadas

| Plataforma | Estado | Notas |
|------------|--------|-------|
| Windows | ✅ Implementado | WASAPI, DirectSound, WinMM |
| Linux | ✅ Implementado | ALSA, PulseAudio, JACK |
| macOS | ✅ Implementado | CoreAudio |
| iOS | 🔄 Contrato | RemoteAudioSource definido |
| Android | 🔄 Contrato | RemoteAudioSource definido |
| Web | 🔄 Contrato | RemoteAudioSource definido |

## Dependencias

### Existentes (reutilizadas)
- `sounddevice` - Captura y reproducción de audio
- `numpy` - Procesamiento de arrays
- `psutil` - Información del sistema
- `platform` - Detección de plataforma

### Nuevas (opcionales)
- `audio-hotplug` - Monitoreo de hotplug (mejora futura)
- `pyminiaudio` - Alternativa a sounddevice (evaluación futura)

## Limitaciones Actuales

1. **Hotplug Monitor**: Implementación básica con sondeo. Puede mejorarse con `audio-hotplug` o APIs nativas.
2. **GPU Detection**: Implementación básica. Puede mejorarse con `pynvml` o APIs específicas.
3. **Remote Audio**: Solo contrato y mock. Implementación real requiere WebSocket/WebRTC.
4. **iOS/Android**: Solo contratos definidos. Requiere implementación de clientes nativos.

## Próximos Pasos

1. **Mejorar Hotplug Monitor**: Integrar `audio-hotplug` para detección nativa.
2. **Implementar Remote Audio**: WebSocket/WebRTC para clientes móviles.
3. **Mejorar GPU Detection**: Integrar `pynvml` para NVIDIA, `pyadl` para AMD.
4. **Testing en Plataformas**: Validar en Linux, macOS, iOS, Android.
5. **Optimización**: Ajustar perfiles según benchmarks reales.

## Conclusión

La arquitectura universal permite que JARVIS se adapte a diferentes entornos sin modificar el núcleo del sistema. Es una base sólida para el soporte de múltiples plataformas y clientes móviles.
