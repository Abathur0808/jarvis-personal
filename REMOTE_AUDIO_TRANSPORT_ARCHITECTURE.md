# Arquitectura de Transporte de Audio Remoto

## Resumen

Este documento describe la arquitectura de transporte de audio remoto para clientes móviles (iOS, Android) que se conectan a JARVIS como fuentes de audio remotas.

## Alternativas Evaluadas

### WebRTC

#### Ventajas
- ✅ Baja latencia (20-50ms)
- ✅ Soporte nativo en iOS/Android
- ✅ Manejo automático de pérdida de paquetes
- ✅ Compresión de audio integrada
- ✅ Soporte para full-duplex
- ✅ Estándar web

#### Desventajas
- ❌ Más complejo de implementar
- ❌ Requiere STUN/TURN servers
- ❌ Mayor consumo de recursos
- ❌ Requiere signaling server

#### Casos de Uso
- Conversación de voz en tiempo real
- Full-duplex
- Baja latencia crítica

### WebSocket

#### Ventajas
- ✅ Más simple de implementar
- ✅ Compatible con todos los clientes
- ✅ Fácil de depurar
- ✅ No requiere STUN/TURN
- ✅ Menor consumo de recursos

#### Desventajas
- ❌ Mayor latencia (50-200ms)
- ❌ No maneja pérdida de paquetes automáticamente
- ❌ No tiene compresión integrada
- ❌ Requiere implementación de reconexión

#### Casos de Uso
- Compatibilidad universal
- Simplicidad de implementación
- Debugging fácil

### UDP

#### Ventajas
- ✅ Máxima eficiencia
- ✅ Menor latencia
- ✅ Menor overhead

#### Desventajas
- ❌ No confiable
- ❌ No hay garantía de entrega
- ❌ Requiere implementación de confiabilidad
- ❌ No funciona bien con NAT/firewall

#### Casos de Uso
- Streaming de alta calidad
- Redes locales confiables
- Aplicaciones con requisitos de latencia extrema

## Selección

### WebSocket (Implementado)
- **Razón**: Simplicidad, compatibilidad universal, fácil debugging
- **Uso**: Implementación inicial, testing, desarrollo

### WebRTC (Futuro)
- **Razón**: Baja latencia, soporte nativo móvil, manejo de pérdida de paquetes
- **Uso**: Producción, aplicaciones móviles nativas

### UDP (Futuro)
- **Razón**: Máxima eficiencia, menor latencia
- **Uso**: Redes locales, aplicaciones con requisitos extremos

## Arquitectura

```
┌─────────────────────────────────────────────────────────────┐
│                    RemoteAudioTransportManager               │
│                    (Gestor de transporte)                    │
└──────────────────────┬──────────────────────────────────────┘
                       │
                       ▼
┌─────────────────────────────────────────────────────────────┐
│                    Transport Selection                       │
│              (WebSocket, WebRTC, UDP)                        │
└──────────────────────┬──────────────────────────────────────┘
                       │
                       ▼
┌─────────────────────────────────────────────────────────────┐
│                    AudioPacket                               │
│              (Paquete de audio)                              │
└──────────────────────┬──────────────────────────────────────┘
                       │
                       ▼
┌─────────────────────────────────────────────────────────────┐
│                    Session Management                        │
│              (Sesiones de audio remoto)                      │
└──────────────────────┬──────────────────────────────────────┘
                       │
                       ▼
┌─────────────────────────────────────────────────────────────┐
│                    Buffer Management                         │
│              (Buffers y jitter)                              │
└─────────────────────────────────────────────────────────────┘
```

## Componentes

### RemoteAudioTransportManager

Gestor principal de transporte de audio remoto.

#### Responsabilidades
- Selección de transporte (WebSocket, WebRTC, UDP)
- Gestión de sesiones
- Autenticación y autorización
- Buffering y jitter
- Reconexión automática
- Métricas de rendimiento

#### Métodos
- `connect(host, port)`: Conecta al servidor
- `disconnect()`: Desconecta del servidor
- `create_session(client_id, client_type)`: Crea sesión
- `destroy_session(session_id)`: Destruye sesión
- `send_audio(session_id, audio, sample_rate)`: Envía audio
- `receive_audio(session_id)`: Recibe audio
- `authenticate(session_id, token)`: Autentica sesión

### WebSocketTransport

Transporte WebSocket para audio remoto.

#### Características
- Simple y compatible
- Fácil de implementar
- No requiere STUN/TURN
- Mayor latencia que WebRTC

#### Métodos
- `connect(host, port)`: Conecta al servidor
- `disconnect()`: Desconecta
- `send_audio(session_id, audio, sample_rate)`: Envía audio
- `receive_audio()`: Recibe audio
- `set_receive_callback(callback)`: Establece callback

### WebRTCTransport

Transporte WebRTC para audio remoto.

#### Características
- Baja latencia
- Soporte nativo móvil
- Manejo de pérdida de paquetes
- Requiere STUN/TURN

#### Métodos
- `connect(host, port)`: Conecta al servidor
- `disconnect()`: Desconecta
- `send_audio(session_id, audio, sample_rate)`: Envía audio
- `receive_audio()`: Recibe audio
- `set_receive_callback(callback)`: Establece callback

### AudioPacket

Paquete de audio para transporte.

#### Campos
- **Identificación**: session_id, packet_id, timestamp, sequence_number
- **Audio**: audio_data, sample_rate, channels, format, codec
- **Metadatos**: packet_type, is_keyframe, duration_ms
- **Estado**: sent_at, received_at

#### Métodos
- `to_bytes()`: Convierte a bytes para transmisión
- `from_bytes(data)`: Crea desde bytes recibidos

## Flujo de Datos

### Envío de Audio

```
1. Cliente captura audio
   ↓
2. Cliente envía audio al servidor
   ↓
3. Servidor recibe audio
   ↓
4. Servidor procesa audio (VAD, STT, etc.)
   ↓
5. Servidor envía respuesta al cliente
   ↓
6. Cliente reproduce respuesta
```

### Recepción de Audio

```
1. Servidor envía audio al cliente
   ↓
2. Cliente recibe audio
   ↓
3. Cliente procesa audio
   ↓
4. Cliente envía confirmación al servidor
```

## Seguridad

### Autenticación
- Token-based authentication
- Expiración de tokens
- Validación de permisos

### Autorización
- Verificación de permisos del cliente
- Control de acceso a recursos
- Rate limiting

### Cifrado
- TLS/DTLS para transporte
- Cifrado de datos en tránsito
- Cifrado de datos en reposo (si se almacena)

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

## Implementación

### WebSocket

```python
# Cliente
import websockets
import json

async def send_audio(websocket, audio_data):
    packet = {
        "type": "audio",
        "data": audio_data.hex(),
        "sample_rate": 16000,
        "channels": 1,
    }
    await websocket.send(json.dumps(packet))

# Servidor
async def handle_client(websocket, path):
    async for message in websocket:
        packet = json.loads(message)
        if packet["type"] == "audio":
            audio_data = bytes.fromhex(packet["data"])
            # Procesar audio
```

### WebRTC

```python
# Cliente
from aiortc import RTCPeerConnection, RTCSessionDescription

async def create_offer():
    pc = RTCPeerConnection()
    # Configurar audio track
    offer = await pc.createOffer()
    await pc.setLocalDescription(offer)
    return pc.localDescription

# Servidor
from aiortc import RTCPeerConnection, RTCSessionDescription

async def handle_offer(offer):
    pc = RTCPeerConnection()
    await pc.setRemoteDescription(offer)
    answer = await pc.createAnswer()
    await pc.setLocalDescription(answer)
    return pc.localDescription
```

## Próximos Pasos

1. **Implementar WebRTC**: Para baja latencia en iOS/Android
2. **Implementar WebSocket**: Para compatibilidad universal
3. **Cliente iOS**: App nativa con AVAudioEngine
4. **Cliente Android**: App nativa con AudioRecord
5. **Autenticación**: Integrar con sistema de autenticación de JARVIS
6. **Optimización**: Ajustar buffers según red y dispositivo
7. **Testing**: Probar en diferentes redes y dispositivos
