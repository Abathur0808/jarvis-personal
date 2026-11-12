# Continuidad Universal de Dispositivos de Audio

## Resumen

MARK 7.14 implementa la continuidad operativa del sistema de voz de JARVIS, permitiendo que el sistema reaccione a cambios reales de dispositivos de entrada, recupere la captura automáticamente y prepare una conexión de audio remoto para dispositivos móviles.

## Componentes Principales

### 1. DeviceContinuityManager

Gestor de continuidad de dispositivos de audio que maneja failover automático entre dispositivos de entrada y salida.

#### Características
- **Failover automático**: Cambia automáticamente a dispositivos alternativos cuando el actual falla
- **Estrategias de selección**: Prioridad, estabilidad, rendimiento, preferencia del usuario
- **Supervisión en tiempo real**: Monitorea la salud de los dispositivos
- **Recuperación automática**: Intenta recuperar dispositivos cuando vuelven a estar disponibles
- **Prevención de oscilaciones**: Backoff y límites de reintentos

#### Estados de Dispositivo
- `DEVICE_AVAILABLE`: Dispositivo disponible y funcionando
- `DEVICE_UNAVAILABLE`: Dispositivo no disponible
- `CONNECTING`: Conectando al dispositivo
- `CAPTURING`: Capturando audio
- `RECOVERING`: Recuperando de un fallo
- `ERROR`: Error en el dispositivo

#### Estrategias de Failover
- **PRIORITY**: Usa orden de prioridad configurado
- **STABILITY**: Usa dispositivo más estable
- **PERFORMANCE**: Usa dispositivo de mejor rendimiento
- **USER_PREFERENCE**: Respeta preferencia del usuario

### 2. DeviceProfile

Perfil de capacidades de un dispositivo específico.

#### Campos
- **Identificación**: stable_id, name, device_type, platform
- **Audio**: sample_rates, channels, formats
- **Buffer**: min_buffer_size, max_buffer_size, preferred_buffer_size
- **Latencia**: min_latency_ms, max_latency_ms
- **Estado**: is_available, requires_permission, permission_granted
- **Metadatos**: manufacturer, model, bus_type
- **Métricas**: stability_score, performance_score, last_used, error_count

### 3. RemoteAudioTransportManager

Gestor de transporte de audio remoto para clientes móviles.

#### Transportes Soportados
- **WebSocket**: Para compatibilidad universal
- **WebRTC**: Para baja latencia
- **UDP**: Para máxima eficiencia (futuro)

#### Características
- **Sesiones**: Gestión de sesiones de audio remoto
- **Autenticación**: Validación de tokens
- **Buffering**: Manejo de buffers y jitter
- **Reconexión**: Reconexión automática
- **Métricas**: Latencia, paquetes perdidos, bytes transferidos

### 4. AudioPacket

Paquete de audio para transporte.

#### Campos
- **Identificación**: session_id, packet_id, timestamp, sequence_number
- **Audio**: audio_data, sample_rate, channels, format, codec
- **Metadatos**: packet_type, is_keyframe, duration_ms
- **Estado**: sent_at, received_at

## Flujo de Continuidad

```
┌─────────────────────────────────────────────────────────────┐
│                  DeviceContinuityManager                    │
│                  (Gestor de continuidad)                    │
└──────────────────────┬──────────────────────────────────────┘
                       │
                       ▼
┌─────────────────────────────────────────────────────────────┐
│                   DeviceProfile                             │
│              (Perfil de dispositivo)                        │
└──────────────────────┬──────────────────────────────────────┘
                       │
                       ▼
┌─────────────────────────────────────────────────────────────┐
│                 AudioHotplugMonitor                         │
│              (Monitoreo de dispositivos)                    │
└──────────────────────┬──────────────────────────────────────┘
                       │
                       ▼
┌─────────────────────────────────────────────────────────────┐
│              SystemAudioDeviceDiscovery                     │
│              (Descubrimiento de dispositivos)               │
└─────────────────────────────────────────────────────────────┘
```

## Flujo de Failover

```
1. Dispositivo actual falla
   ↓
2. DeviceContinuityManager detecta el fallo
   ↓
3. Marca el dispositivo como no disponible
   ↓
4. Detiene la captura correctamente
   ↓
5. Limpia recursos y callbacks pendientes
   ↓
6. Consulta dispositivos disponibles
   ↓
7. Consulta capacidades reales de cada candidato
   ↓
8. Selecciona el siguiente dispositivo compatible
   ↓
9. Aplica el perfil de procesamiento adecuado
   ↓
10. Reabre la captura
    ↓
11. Reconecta el flujo hacia VAD y Whisper
    ↓
12. Confirma que el flujo está operativo
```

## Flujo de Audio Remoto

```
┌─────────────────┐         ┌─────────────────┐         ┌─────────────────┐
│   iOS Client    │         │  JARVIS Server  │         │ Android Client  │
│                 │         │                 │         │                 │
│  ┌───────────┐  │         │  ┌───────────┐  │         │  ┌───────────┐  │
│  │ Microphone│  │         │  │ RemoteAudio│  │         │  │ Microphone│  │
│  │  Capture  │  │         │  │TransportMgr│  │         │  │  Capture  │  │
│  └─────┬─────┘  │         │  └─────┬─────┘  │         │  └─────┬─────┘  │
│        │        │         │        │        │         │        │        │
│  ┌─────▼─────┐  │         │  ┌─────▼─────┐  │         │  ┌─────▼─────┐  │
│  │  WebRTC   │  │◄───────►│  │  WebRTC   │  │◄───────►│  │  WebRTC   │  │
│  │  or WS    │  │         │  │  or WS    │  │         │  │  or WS    │  │
│  └───────────┘  │         │  └───────────┘  │         │  └───────────┘  │
└─────────────────┘         └─────────────────┘         └─────────────────┘
```

## Configuración Independiente de Entrada y Salida

### Input Device Manager
- Gestiona dispositivos de entrada (micrófonos)
- Selección automática basada en capacidades
- Failover automático entre micrófonos
- Perfiles de capacidades por dispositivo

### Output Device Manager
- Gestiona dispositivos de salida (altavoces, auriculares)
- Selección automática basada en capacidades
- Failover automático entre salidas
- Perfiles de capacidades por dispositivo

### Separación
- La selección de entrada nunca modifica automáticamente la salida
- Cada dispositivo tiene su propio perfil de capacidades
- Los índices de dispositivos son dinámicos, se usan identificadores estables

## Caso de Referencia: HP Omen

### Dispositivos Configurados
- **Entrada principal**: AVerMedia AM310 (USB)
- **Entrada alternativa**: Micrófono integrado HP Omen
- **Salida preferida**: Realtek Speakers

### Comportamiento
- Si AM310 se desconecta → Cambia a micrófono integrado
- Si AM310 vuelve → Recupera AM310 sin alterar salida
- Salida Realtek se mantiene independientemente de cambios en entrada

## Capacidades y Perfiles por Dispositivo

### Consulta de Capacidades
- Frecuencias de muestreo admitidas
- Número de canales
- Formatos de audio
- Profundidad de bits
- Latencia estimada
- Capacidades de captura
- Disponibilidad y estado
- Compatibilidad con el pipeline actual

### Selección Automática
- El sistema selecciona automáticamente la configuración compatible
- Utiliza el procesamiento necesario para entregar audio al pipeline
- Mantiene la integridad de StereoToMonoConverter, FIR antialiasing, StreamingResampler, VAD, Whisper

## Validación del Hardware Real

### HP Omen
- **CPU**: Intel Core i7 de décima generación
- **RAM**: 16 GB
- **GPU**: NVIDIA RTX 2070 Max-Q
- **SO**: Windows 11

### Clasificación Dinámica
- No se clasifica únicamente por reglas genéricas
- Distingue entre GPU NVIDIA dedicada, memoria RAM disponible, memoria de GPU disponible
- Considera capacidades reales del hardware
- Evalúa presión de recursos
- Determina posibilidad de ejecutar Whisper con CUDA
- Considera capacidad disponible para Ollama y el resto del sistema

## Conectividad de Audio Remoto

### Alternativas Evaluadas

#### WebRTC
- ✅ Baja latencia
- ✅ Soporte nativo en iOS/Android
- ✅ Manejo de pérdida de paquetes
- ❌ Más complejo de implementar
- ❌ Requiere STUN/TURN servers

#### WebSocket
- ✅ Más simple de implementar
- ✅ Compatible con todos los clientes
- ✅ Fácil de depurar
- ❌ Mayor latencia
- ❌ No maneja pérdida de paquetes automáticamente

#### UDP
- ✅ Máxima eficiencia
- ✅ Menor latencia
- ❌ No confiable
- ❌ Requiere implementación de confiabilidad

### Selección
- **WebSocket**: Para compatibilidad universal y simplicidad
- **WebRTC**: Para baja latencia en iOS/Android (futuro)

## Requisitos de Seguridad

### Autenticación y Autorización
- Identificación de dispositivos remotos
- Autenticación con tokens
- Autorización de acceso
- Vinculación segura de dispositivos

### Protección
- No almacenar audio personal sin autorización
- No exponer servicios a Internet sin diseño de seguridad explícito
- No depender de servicios pagos ni proveedores externos obligatorios

## Supervisión y Recuperación

### Integración con RuntimeSupervisor
- Detección de desconexiones de dispositivos
- Fallos de apertura de streams
- Errores de captura
- Pérdida de conectividad remota
- Cambios de capacidades
- Dispositivos que reaparecen
- Recursos que dejan de estar disponibles

### Estados Claros
- DEVICE_AVAILABLE
- DEVICE_UNAVAILABLE
- CONNECTING
- CAPTURING
- RECOVERING
- REMOTE_CONNECTED
- REMOTE_DISCONNECTED
- ERROR

### Prevención de Problemas
- Evitar bloqueos del pipeline principal durante reconexiones
- Límites de recuperación
- Backoff exponencial
- Prevención de ciclos infinitos

## Pruebas

### Tests Automatizados
- 17 tests en `tests/test_device_continuity.py`
- Cobertura de continuidad, failover, transporte remoto
- Escenarios simulados para diferentes dispositivos

### Escenarios Probados
- AM310 disponible
- AM310 desconectado
- Micrófono integrado disponible
- Failover automático AM310 → micrófono integrado
- AM310 reconectado
- Recuperación del dispositivo prioritario
- Fallo de apertura de un dispositivo
- Cambio de frecuencia de muestreo
- Dispositivos con diferentes canales
- Dispositivo sin capacidades compatibles
- Salida Realtek preservada durante failover
- Dispositivo remoto conectado
- Dispositivo remoto desconectado
- Reconexión remota
- Error de autenticación
- Paquetes perdidos o retrasados
- Perfil adaptativo actualizado
- Recursos liberados correctamente
- Fallos simultáneos de dispositivos
- Prevención de oscilaciones entre dispositivos

## Limitaciones

### Hotplug
- Implementación con sondeo (puede mejorarse con audio-hotplug)
- Detección de cambios de capacidades limitada

### GPU Detection
- AMD/Intel: Implementación básica
- NVIDIA: Completa con pynvml/nvidia-smi

### Plataformas
- Windows: ✅ Completo
- Linux: ✅ Completo
- macOS: ✅ Completo
- iOS: 🔄 Solo contratos (clientes nativos pendientes)
- Android: 🔄 Solo contratos (clientes nativos pendientes)

### Audio Remoto
- WebSocket y WebRTC implementados como contratos
- Implementación real requiere WebSocket/WebRTC servers
- Clientes iOS/Android no implementados

## Próximos Pasos

1. **Mejorar Hotplug**: Integrar audio-hotplug para detección nativa
2. **Implementar Clientes Móviles**: iOS/Android con RemoteAudioSource
3. **Optimización**: Ajustar perfiles según benchmarks reales
4. **Testing en Plataformas**: Validar en Linux, macOS, iOS, Android
5. **Seguridad**: Implementar autenticación robusta para clientes remotos

## Conclusión

La continuidad universal de dispositivos permite que JARVIS funcione de manera confiable en diferentes entornos, adaptándose automáticamente a cambios en el hardware y preparando la infraestructura para clientes móviles.
