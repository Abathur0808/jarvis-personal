# Implementación de Failover de Dispositivos

## Resumen

Este documento describe la implementación completa del sistema de failover de dispositivos de audio en MARK 7.14.1.

## Componentes

### DeviceContinuityManager

Gestor principal de continuidad de dispositivos.

#### Responsabilidades
- Monitoreo de dispositivos de entrada y salida
- Detección de fallos y desconexiones
- Selección automática de dispositivos alternativos
- Recuperación de dispositivos cuando vuelven
- Prevención de oscilaciones y ciclos infinitos

#### Estados
- `DEVICE_AVAILABLE`: Dispositivo disponible y funcionando
- `DEVICE_UNAVAILABLE`: Dispositivo no disponible
- `CONNECTING`: Conectando al dispositivo
- `CAPTURING`: Capturando audio
- `RECOVERING`: Recuperando de un fallo
- `ERROR`: Error en el dispositivo

### DeviceProfile

Perfil de capacidades de un dispositivo específico.

#### Campos
- **Identificación**: stable_id, name, device_type, platform
- **Audio**: sample_rates, channels, formats
- **Buffer**: min_buffer_size, max_buffer_size, preferred_buffer_size
- **Latencia**: min_latency_ms, max_latency_ms
- **Estado**: is_available, requires_permission, permission_granted
- **Metadatos**: manufacturer, model, bus_type
- **Métricas**: stability_score, performance_score, last_used, error_count

### Estrategias de Failover

#### PRIORITY
- Usa orden de prioridad configurado
- Menor número = mayor prioridad
- Default: 999 (sin prioridad)

#### STABILITY
- Usa dispositivo más estable
- Basado en stability_score
- Mayor score = más estable

#### PERFORMANCE
- Usa dispositivo de mejor rendimiento
- Basado en performance_score
- Mayor score = mejor rendimiento

#### USER_PREFERENCE
- Respeta preferencia del usuario
- Usa dispositivo preferido si está disponible
- Fallback al primero disponible

## Flujo de Failover

### 1. Detección de Fallo

```
Dispositivo actual falla
   ↓
DeviceContinuityManager detecta el fallo
   ↓
Marca el dispositivo como no disponible
   ↓
Detiene la captura correctamente
   ↓
Limpia recursos y callbacks pendientes
```

### 2. Selección de Alternativa

```
Consulta dispositivos disponibles
   ↓
Consulta capacidades reales de cada candidato
   ↓
Selecciona el siguiente dispositivo compatible
   ↓
Aplica el perfil de procesamiento adecuado
```

### 3. Reconexión

```
Reabre la captura
   ↓
Reconecta el flujo hacia VAD y Whisper
   ↓
Confirma que el flujo está operativo
```

### 4. Recuperación

```
Dispositivo original vuelve a estar disponible
   ↓
Evalúa si corresponde recuperarlo
   ↓
Según prioridad, estabilidad y configuración del usuario
   ↓
Si corresponde, recupera el dispositivo original
```

## Configuración

### DeviceContinuityConfig

```python
{
    "failover_strategy": "priority",  # priority, stability, performance, user_preference
    "device_priorities": {},  # stable_id -> prioridad
    "device_check_timeout_s": 5.0,
    "failover_timeout_s": 10.0,
    "recovery_timeout_s": 30.0,
    "max_failover_attempts": 3,
    "max_recovery_attempts": 5,
    "failover_backoff_s": 1.0,
    "recovery_backoff_s": 2.0,
    "min_stability_score": 0.5,
    "min_performance_score": 0.5,
    "max_error_count": 10,
    "preferred_input_device": None,
    "preferred_output_device": None,
    "auto_recover": True,
    "recovery_check_interval_s": 5.0,
}
```

## Caso de Referencia: HP Omen

### Dispositivos Configurados

#### Entrada
- **Principal**: AVerMedia AM310 (USB)
- **Alternativa**: Micrófono integrado HP Omen

#### Salida
- **Preferida**: Realtek Speakers

### Comportamiento

#### Escenario 1: AM310 disponible
- Usa AM310 como entrada
- Usa Realtek como salida
- Estado: CAPTURING

#### Escenario 2: AM310 desconectado
- Detecta desconexión
- Cambia a micrófono integrado
- Mantiene Realtek como salida
- Estado: RECOVERING → CAPTURING

#### Escenario 3: AM310 reconectado
- Detecta reconexión
- Evalúa si recuperar AM310
- Si corresponde, recupera AM310
- Mantiene Realtek como salida
- Estado: CAPTURING

## Prevención de Oscilaciones

### Backoff
- **Failover**: 1 segundo entre intentos
- **Recovery**: 2 segundos entre intentos
- **Max attempts**: 3 failover, 5 recovery

### Límites
- **Max failover attempts**: 3
- **Max recovery attempts**: 5
- **Max error count**: 10

### Umbrales
- **Min stability score**: 0.5
- **Min performance score**: 0.5

## Métricas

### DeviceProfile
- **stability_score**: 0.0 a 1.0 (mayor = más estable)
- **performance_score**: 0.0 a 1.0 (mayor = mejor rendimiento)
- **last_used**: Timestamp del último uso
- **error_count**: Número de errores

### DeviceContinuityManager
- **failover_count**: Número de failovers realizados
- **recovery_count**: Número de recuperaciones realizadas
- **last_failover_time**: Timestamp del último failover
- **last_recovery_time**: Timestamp de la última recuperación

## Pruebas

### Tests Automatizados
- 8 tests en `tests/test_websocket_remote.py`
- Cobertura de failover, recuperación, estrategias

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
- Implementación con sondeo
- Puede no detectar cambios instantáneamente
- No hay soporte para eventos nativos del sistema

### GPU Detection
- AMD/Intel: Implementación básica
- NVIDIA: Completa con pynvml/nvidia-smi

### Plataformas
- Windows: ✅ Completo
- Linux: ✅ Completo
- macOS: ✅ Completo
- iOS: 🔄 Solo contratos (clientes nativos pendientes)
- Android: 🔄 Solo contratos (clientes nativos pendientes)

## Próximos Pasos

1. **Mejorar Hotplug**: Integrar audio-hotplug para detección nativa
2. **Implementar Clientes Móviles**: iOS/Android con RemoteAudioSource
3. **Optimización**: Ajustar perfiles según benchmarks reales
4. **Testing en Plataformas**: Validar en Linux, macOS, iOS, Android
5. **Seguridad**: Implementar autenticación robusta para clientes remotos
