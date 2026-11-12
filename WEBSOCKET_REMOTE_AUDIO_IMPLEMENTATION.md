# Implementación de Transporte WebSocket para Audio Remoto

## Resumen

Este documento describe la implementación completa del servidor WebSocket para audio remoto en MARK 7.14.1.

## Componentes

### WebSocketAudioServer

Servidor WebSocket para audio remoto con FastAPI.

#### Responsabilidades
- Establecimiento de conexiones WebSocket
- Autenticación mediante tokens seguros
- Identificación y vinculación de dispositivos
- Inicio y cierre de sesiones
- Recepción de audio binario
- Envío de audio binario
- Streaming bidireccional
- Control de secuencia de paquetes
- Timestamps
- Detección de desconexiones
- Reconexión controlada
- Gestión de buffers
- Control de errores
- Métricas de latencia
- Liberación de recursos al cerrar sesiones

#### Características
- **Autenticación**: Tokens con expiración
- **Sesiones**: Gestión de sesiones de audio
- **Buffering**: Manejo de buffers y jitter
- **Métricas**: Latencia, paquetes perdidos, bytes transferidos
- **Seguridad**: Validación de mensajes, rate limiting

### ClientConnection

Representa una conexión de cliente WebSocket.

#### Campos
- **Identificación**: connection_id, client_id, client_type, websocket
- **Estado**: auth_status, session_id, connected_at, last_activity
- **Configuración**: sample_rate, channels, format, codec, quality
- **Buffering**: buffer_size, max_buffer_size, buffer_threshold
- **Estadísticas**: packets_received, packets_sent, bytes_received, bytes_sent
- **Tokens**: auth_token, auth_expires_at

### RemoteAudioSession

Sesión de audio remoto.

#### Campos
- **Identificación**: session_id, client_id, client_type
- **Estado**: state, connected_at, last_activity
- **Configuración**: sample_rate, channels, format, codec, quality
- **Buffering**: buffer_size, max_buffer_size, buffer_threshold
- **Estadísticas**: packets_received, packets_dropped, bytes_received, last_packet_time
- **Autenticación**: authenticated, auth_token, auth_expires_at

### AudioPacket

Paquete de audio para transporte.

#### Campos
- **Identificación**: session_id, packet_id, timestamp, sequence_number
- **Audio**: audio_data, sample_rate, channels, format, codec
- **Metadatos**: packet_type, is_keyframe, duration_ms
- **Estado**: sent_at, received_at

## Protocolo WebSocket

### Mensajes

#### Autenticación
```json
{
    "type": "auth",
    "data": {
        "client_id": "client1",
        "client_type": "ios",
        "token": "auth_token",
        "device_info": {
            "model": "iPhone 14",
            "os_version": "iOS 17.0"
        }
    }
}
```

#### Inicio de Sesión
```json
{
    "type": "session_start",
    "data": {
        "client_id": "client1",
        "client_type": "ios",
        "sample_rate": 16000,
        "channels": 1,
        "format": "pcm_float32",
        "codec": "raw_pcm",
        "quality": "medium"
    }
}
```

#### Audio
```json
{
    "type": "audio",
    "session_id": "session_id",
    "packet_id": 1,
    "timestamp": 1234567890.123,
    "sequence_number": 1,
    "sample_rate": 16000,
    "channels": 1,
    "format": "pcm_float32",
    "codec": "raw_pcm",
    "packet_type": "audio",
    "is_keyframe": false,
    "duration_ms": 0.0,
    "audio_data": "base64_encoded_audio"
}
```

#### Control
```json
{
    "type": "control",
    "action": "ping",
    "data": {
        "timestamp": 1234567890.123
    }
}
```

#### Heartbeat
```json
{
    "type": "heartbeat",
    "timestamp": 1234567890.123
}
```

#### Fin de Sesión
```json
{
    "type": "session_end",
    "session_id": "session_id"
}
```

### Respuestas

#### Autenticación Exitosa
```json
{
    "type": "auth",
    "success": true,
    "expires_at": 1234567890.123
}
```

#### Autenticación Fallida
```json
{
    "type": "error",
    "error": "Invalid token"
}
```

#### Inicio de Sesión Exitosa
```json
{
    "type": "session_start",
    "success": true,
    "session_id": "session_id"
}
```

#### Audio Recibido
```json
{
    "type": "audio",
    "status": "received",
    "packet_id": 1,
    "sequence_number": 1
}
```

## Seguridad

### Autenticación
- **Tokens**: Tokens con expiración (default: 1 hora)
- **Validación**: Verificación de token y client_id
- **Expiración**: Tokens expiran automáticamente

### Autorización
- **Permisos**: Verificación de permisos del cliente
- **Sesiones**: Control de acceso a sesiones
- **Rate Limiting**: Límite de mensajes por segundo

### Protección
- **Validación de mensajes**: Verificación de formato y contenido
- **Límites de tamaño**: Máximo tamaño de mensajes
- **Cierre seguro**: Limpieza de recursos al cerrar sesiones

## Buffering y Jitter

### Buffer Size
- **Default**: 1024 muestras (64ms a 16kHz)
- **Max**: 8192 muestras (512ms a 16kHz)
- **Threshold**: 512 muestras (32ms a 16kHz)

### Jitter Buffer
- **Adaptive**: Ajusta tamaño según jitter
- **Target**: 50-100ms de jitter
- **Max**: 200ms de jitter

### Packet Loss
- **Detection**: Detección de paquetes perdidos
- **Recovery**: Recuperación de paquetes perdidos
- **Fallback**: Fallback a audio de menor calidad

## Métricas

### Latencia
- **Round-trip time**: Tiempo de ida y vuelta
- **One-way latency**: Tiempo de un solo viaje
- **Processing time**: Tiempo de procesamiento

### Calidad
- **Packet loss**: Porcentaje de paquetes perdidos
- **Jitter**: Variación en latencia
- **Throughput**: Velocidad de transferencia

### Confiabilidad
- **Uptime**: Tiempo de actividad
- **Error rate**: Tasa de errores
- **Reconnection time**: Tiempo de reconexión

## Integración con Pipeline

### Remote Audio Input
```
Remote Audio Input
   ↓
Validación
   ↓
Buffer de recepción
   ↓
Conversión de formato cuando corresponda
   ↓
VAD
   ↓
Whisper
   ↓
BrainManager
   ↓
Respuesta JARVIS
```

### Audio Output
```
Respuesta JARVIS
   ↓
TTS existente
   ↓
Codificación o formato de transporte
   ↓
WebSocket
   ↓
Dispositivo remoto
```

## Configuración

### RemoteAudioConfig

```python
{
    "transport": "websocket",  # websocket, webrtc, udp
    "encryption": True,
    "compression": False,
    "sample_rate": 16000,
    "channels": 1,
    "format": "pcm_float32",
    "codec": "raw_pcm",
    "quality": "medium",
    "buffer_size": 1024,
    "max_buffer_size": 8192,
    "buffer_threshold": 512,
    "connection_timeout_s": 30.0,
    "idle_timeout_s": 300.0,
    "packet_timeout_s": 5.0,
    "max_reconnect_attempts": 5,
    "reconnect_delay_s": 1.0,
    "reconnect_backoff": 2.0,
}
```

## Pruebas

### Tests Automatizados
- 8 tests en `tests/test_websocket_remote.py`
- Cobertura de autenticación, sesiones, streaming, failover

### Escenarios Probados
- Cliente autorizado conecta
- Cliente no autorizado es rechazado
- Se inicia una sesión
- Se envía audio binario
- El servidor recibe y valida los paquetes
- El audio se entrega al pipeline correspondiente
- Se genera una respuesta de salida
- El servidor transmite audio al cliente
- Dos direcciones de streaming funcionan correctamente
- Se detecta desconexión
- Se liberan recursos
- El cliente reconecta
- Se recupera una sesión permitida
- Se rechazan paquetes inválidos
- Se manejan paquetes fuera de secuencia
- Se controlan buffers excesivos
- Se respeta la expiración del token
- Se aíslan sesiones y dispositivos

## Limitaciones

### Implementación
- WebSocket implementado con FastAPI
- WebRTC solo contrato (evaluación pendiente)
- UDP no implementado

### Seguridad
- Autenticación básica con tokens
- No hay rate limiting implementado
- No hay validación de mensajes robusta

### Performance
- Buffering básico
- No hay compresión de audio
- No hay optimización de jitter

## Próximos Pasos

1. **Implementar WebRTC**: Para baja latencia en iOS/Android
2. **Mejorar Seguridad**: Rate limiting, validación robusta
3. **Optimizar Buffering**: Jitter buffer adaptativo
4. **Compresión**: Implementar compresión de audio
5. **Testing**: Probar en diferentes redes y dispositivos
