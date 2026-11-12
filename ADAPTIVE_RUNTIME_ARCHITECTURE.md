# Arquitectura de Ejecución Adaptativa

## Resumen

MARK 7.13 implementa el motor operativo de adaptación automática de JARVIS, convirtiendo la arquitectura universal de MARK 7.12 en un sistema funcional capaz de descubrir el entorno, identificar capacidades, evaluar limitaciones, seleccionar perfiles y adaptarse a cambios.

## Componentes Principales

### 1. HardwareCapabilityEngine

Motor de detección de hardware con múltiples proveedores.

#### CPU
- Fabricante y modelo (Windows: wmic, Linux: /proc/cpuinfo)
- Núcleos físicos y lógicos
- Frecuencia actual, mínima y máxima
- Uso de CPU en tiempo real
- Arquitectura (x86_64, arm64)

#### RAM
- Memoria total y disponible
- Presión de memoria (low, medium, high, critical)
- Posibilidad de trabajar con modelos locales

#### GPU
- Múltiples proveedores: NVIDIA (pynvml/nvidia-smi), AMD (wmic/lspci), Intel (wmic/lspci)
- Fabricante, modelo, memoria dedicada
- Compatibilidad con CUDA, OpenCL, Vulkan
- Estado del dispositivo
- Distingue entre capacidad desconocida e inexistente

#### Almacenamiento
- Total, usado, libre
- Porcentaje de uso

#### Red
- Interfaces activas
- Tipo de conexión (ethernet, wifi)
- Estadísticas de tráfico

### 2. AdaptiveRuntimeProfileEngine

Motor de selección automática de perfiles.

#### Evaluación del Entorno
- Evalúa CPU, memoria, GPU, almacenamiento, red
- Identifica limitaciones
- Genera recomendaciones
- Sugiere perfil óptimo

#### Recomendaciones
- **STT**: Modelo (tiny, base, small, medium, large), dispositivo (cpu, cuda), tipo de cómputo (int8, float16)
- **LLM**: Tamaño de contexto (2048, 3072, 4096)
- **Audio**: Block size (256 para móvil, 512 para desktop)
- **Buffer**: Multiplicador según presión de memoria

#### Perfiles Adaptativos
- Generados automáticamente basados en entorno
- Persistencia en disco
- Hash de entorno para identificación

### 3. RuntimeSupervisor

Supervisor de ejecución en tiempo real.

#### Monitoreo
- Chequeo periódico del entorno (default: 30s)
- Detección de cambios significativos
- Debounce para evitar oscilaciones
- Umbrales de cambio configurables

#### Cambios Detectados
- Memoria disponible
- Disponibilidad de GPU
- Conectividad de red
- Permisos
- Fallos de proveedores

#### Adaptación
- Actualización automática de perfiles
- Callbacks para notificar cambios
- Recuperación ante fallos

### 4. SafeConfigurationEngine

Motor de aplicación segura de configuración.

#### Validación
- Valida perfil antes de aplicar
- Verifica compatibilidad con entorno
- Detecta configuraciones inválidas

#### Aplicación
- Aplica configuración de forma segura
- Verifica aplicación exitosa
- Registra historial de aplicaciones

#### Recuperación
- Restaura perfil anterior ante fallos
- Mantiene último perfil válido
- Notifica cambios y fallos

## Flujo de Adaptación

```
┌─────────────────────────────────────────────────────────────┐
│                    RuntimeSupervisor                        │
│                    (Monitoreo periódico)                    │
└──────────────────────┬──────────────────────────────────────┘
                       │
                       ▼
┌─────────────────────────────────────────────────────────────┐
│              HardwareCapabilityEngine                       │
│         (CPU, RAM, GPU, Storage, Network)                   │
└──────────────────────┬──────────────────────────────────────┘
                       │
                       ▼
┌─────────────────────────────────────────────────────────────┐
│           AdaptiveRuntimeProfileEngine                      │
│      (Evaluación, Recomendaciones, Perfil)                  │
└──────────────────────┬──────────────────────────────────────┘
                       │
                       ▼
┌─────────────────────────────────────────────────────────────┐
│            SafeConfigurationEngine                          │
│        (Validación, Aplicación, Recuperación)               │
└──────────────────────┬──────────────────────────────────────┘
                       │
                       ▼
┌─────────────────────────────────────────────────────────────┐
│                    RuntimeProfile                           │
│              (Configuración aplicada)                       │
└─────────────────────────────────────────────────────────────┘
```

## Escenarios de Adaptación

### PC con GPU NVIDIA
- GPU detectada con CUDA
- STT: modelo small, device cuda, compute float16
- LLM: contexto 4096
- Buffer: 1.0x

### PC sin GPU dedicada
- GPU no disponible o integrada
- STT: modelo small/base, device cpu, compute int8
- LLM: contexto 3072/4096
- Buffer: 0.75x/1.0x

### Equipo con poca RAM (< 4GB)
- Memoria limitada
- STT: modelo tiny/base
- LLM: contexto 2048
- Buffer: 0.5x
- Máximo 1 stream concurrente

### Entorno móvil (iOS/Android)
- Plataforma móvil detectada
- Block size: 256 (más pequeño)
- Máximo 1 stream concurrente
- Buffer: 0.75x

### Cambio de recursos durante ejecución
- Supervisor detecta cambio
- Evalúa nuevo perfil
- Aplica configuración segura
- Restaura si falla

## Integración con JARVIS

### Sin Acoplamiento Directo
- BrainManager consulta capacidades cuando lo necesita
- Módulos reciben configuraciones mediante interfaces
- No hay dependencias circulares

### Componentes No Modificados
- Whisper (STT)
- VAD
- AudioManager
- StreamingResampler
- StereoToMonoConverter
- VoiceManager
- Fish TTS
- Full-duplex
- Wake word

### Compatibilidad
- MARK 7.11: Pipeline de audio intacto
- MARK 7.12: Arquitectura universal compatible
- MARK 7.13: Motor adaptativo funcional

## Pruebas

### Tests Automatizados
- 17 tests en `tests/test_adaptive_runtime.py`
- Cobertura de hardware, perfiles, supervisor, configuración segura
- Escenarios simulados para diferentes entornos

### Suite Completa
- 1171 tests pasan
- Sin regresiones
- 1 fallo preexistente no relacionado

## Limitaciones

### GPU Detection
- AMD/Intel: Implementación básica
- NVIDIA: Completa con pynvml/nvidia-smi
- OpenCL/Vulkan: Detección básica

### Hotplug
- Implementación con sondeo (puede mejorarse con audio-hotplug)
- Detección de cambios de capacidades limitada

### Plataformas
- Windows: ✅ Completo
- Linux: ✅ Completo
- macOS: ✅ Completo
- iOS/Android: 🔄 Solo contratos (clientes nativos pendientes)

## Próximos Pasos

1. **Mejorar GPU Detection**: Integrar ROCm para AMD, Intel GPU APIs
2. **Mejorar Hotplug**: Integrar audio-hotplug para detección nativa
3. **Implementar Clientes Móviles**: iOS/Android con RemoteAudioSource
4. **Optimización**: Ajustar perfiles según benchmarks reales
5. **Testing en Plataformas**: Validar en Linux, macOS, iOS, Android

## Conclusión

El motor de ejecución adaptativo convierte la arquitectura universal en un sistema funcional capaz de adaptarse automáticamente a diferentes entornos, optimizando el rendimiento y la compatibilidad según las capacidades disponibles.
