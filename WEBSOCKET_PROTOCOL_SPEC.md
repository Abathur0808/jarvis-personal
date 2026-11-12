# Especificación del Protocolo WebSocket para Audio Remoto

## Resumen

Este documento especifica el protocolo WebSocket para streaming de audio bidireccional entre clientes móviles y JARVIS.

## Versión

**Versión**: 1.0  
**Fecha**: 2026-11-10  
**Estado**: Implementado

## Tipos de Mensajes

### AUTH

Mensaje de autenticación inicial.

#### Request
```json
{
    "type": "auth",
    "data": {
        "client_id": "string",
        "client_type": "ios|android|web|desktop",
        "token": "string",
        "device_info": {
            "model": "string",
            "os_version": "string",
            "app_version": "string"
        }
    }
}
```

#### Response (Success)
```json
{
    "type": "auth",
    "success": true,
    "expires_at": 1234567890.123
}
```

#### Response (Error)
```json
{
    "type": "error",
    "error": "string"
}
```

### SESSION_START

Mensaje de inicio de sesión de audio.

#### Request
```json
{
    "type": "session_start",
    "data": {
        "client_id": "string",
        "client_type": "ios|android|web|desktop",
        "sample_rate": 16000,
        "channels": 1,
        "format": "pcm_float32|pcm_int16|pcm_int24|pcm_int32|opus|aac|mp3",
        "codec": "raw_pcm|opus|aac|mp3",
        "quality": "low|medium|high|ultra"
    }
}
```

#### Response (Success)
```json
{
    "type": "session_start",
    "success": true,
    "session_id": "string"
}
```

#### Response (Error)
```json
{
    "type": "error",
    "error": "string"
}
```

### AUDIO

Mensaje de audio (bidireccional).

#### Request (Client → Server)
```json
{
    "type": "audio",
    "session_id": "string",
    "packet_id": 1,
    "timestamp": 1234567890.123,
    "sequence_number": 1,
    "sample_rate": 16000,
    "channels": 1,
    "format": "pcm_float32",
    "codec": "raw_pcm",
    "packet_type": "audio|control|auth|heartbeat",
    "is_keyframe": false,
    "duration_ms": 0.0,
    "audio_data": "base64_encoded_audio"
}
```

#### Response (Server → Client)
```json
{
    "type": "audio",
    "status": "received",
    "packet_id": 1,
    "sequence_number": 1
}
```

#### Response (Server → Client Audio)
```json
{
    "type": "audio",
    "session_id": "string",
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

### CONTROL

Mensaje de control.

#### Request
```json
{
    "type": "control",
    "action": "ping|get_status|set_config",
    "data": {
        "timestamp": 1234567890.123,
        "config": {
            "sample_rate": 16000,
            "channels": 1,
            "quality": "medium"
        }
    }
}
```

#### Response
```json
{
    "type": "control",
    "action": "pong|status|config_updated",
    "data": {
        "timestamp": 1234567890.123,
        "status": {
            "connection_id": "string",
            "client_id": "string",
            "auth_status": "authenticated",
            "session_id": "string",
            "packets_received": 100,
            "packets_sent": 50,
            "bytes_received": 1024000,
            "bytes_sent": 512000
        }
    }
}
```

### HEARTBEAT

Mensaje de heartbeat para mantener la conexión.

#### Request
```json
{
    "type": "heartbeat",
    "timestamp": 1234567890.123
}
```

#### Response
```json
{
    "type": "heartbeat",
    "timestamp": 1234567890.123
}
```

### SESSION_END

Mensaje de fin de sesión.

#### Request
```json
{
    "type": "session_end",
    "session_id": "string"
}
```

#### Response
```json
{
    "type": "session_end",
    "status": "ended"
}
```

### ERROR

Mensaje de error.

#### Response
```json
{
    "type": "error",
    "error": "string",
    "code": "AUTH_FAILED|SESSION_NOT_FOUND|INVALID_MESSAGE|RATE_LIMITED"
}
```

## Formato de Audio

### PCM Float32
- **Formato**: IEEE 754 float32
- **Rango**: -1.0 a 1.0
- **Sample Rate**: 16000 Hz (default)
- **Channels**: 1 (mono) o 2 (stereo)
- **Encoding**: Base64

### PCM Int16
- **Formato**: 16-bit signed integer
- **Rango**: -32768 a 32767
- **Sample Rate**: 16000 Hz (default)
- **Channels**: 1 (mono) o 2 (stereo)
- **Encoding**: Base64

### PCM Int24
- **Formato**: 24-bit signed integer
- **Rango**: -8388608 a 8388607
- **Sample Rate**: 16000 Hz (default)
- **Channels**: 1 (mono) o 2 (stereo)
- **Encoding**: Base64

### PCM Int32
- **Formato**: 32-bit signed integer
- **Rango**: -2147483648 a 2147483647
- **Sample Rate**: 16000 Hz (default)
- **Channels**: 1 (mono) o 2 (stereo)
- **Encoding**: Base64

### Opus
- **Formato**: Opus codec
- **Sample Rate**: 16000 Hz (default)
- **Channels**: 1 (mono) o 2 (stereo)
- **Encoding**: Base64
- **Bitrate**: Variable

### AAC
- **Formato**: AAC codec
- **Sample Rate**: 16000 Hz (default)
- **Channels**: 1 (mono) o 2 (stereo)
- **Encoding**: Base64
- **Bitrate**: Variable

### MP3
- **Formato**: MP3 codec
- **Sample Rate**: 16000 Hz (default)
- **Channels**: 1 (mono) o 2 (stereo)
- **Encoding**: Base64
- **Bitrate**: Variable

## Calidad de Audio

### LOW
- **Sample Rate**: 8000 Hz
- **Channels**: 1 (mono)
- **Format**: PCM Int16
- **Bitrate**: ~64 kbps
- **Latencia**: ~100ms

### MEDIUM
- **Sample Rate**: 16000 Hz
- **Channels**: 1 (mono)
- **Format**: PCM Float32
- **Bitrate**: ~256 kbps
- **Latencia**: ~50ms

### HIGH
- **Sample Rate**: 44100 Hz
- **Channels**: 2 (stereo)
- **Format**: PCM Float32
- **Bitrate**: ~1411 kbps
- **Latencia**: ~20ms

### ULTRA
- **Sample Rate**: 48000 Hz
- **Channels**: 2 (stereo)
- **Format**: PCM Float32
- **Bitrate**: ~1536 kbps
- **Latencia**: ~10ms

## Buffering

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

## Errores

### Códigos de Error
- `AUTH_FAILED`: Autenticación fallida
- `SESSION_NOT_FOUND`: Sesión no encontrada
- `INVALID_MESSAGE`: Mensaje inválido
- `RATE_LIMITED`: Límite de tasa excedido
- `TOKEN_EXPIRED`: Token expirado
- `CLIENT_NOT_FOUND`: Cliente no encontrado
- `SERVER_ERROR`: Error del servidor

### Mensajes de Error
- `Invalid token`: Token inválido
- `Token expired`: Token expirado
- `Client ID mismatch`: ID de cliente no coincide
- `No active session`: No hay sesión activa
- `Missing audio_data`: Falta audio_data
- `Unknown message type`: Tipo de mensaje desconocido
- `Unknown control action`: Acción de control desconocida

## Ejemplos

### Ejemplo de Conexión Completa

```javascript
// 1. Conectar WebSocket
const ws = new WebSocket('ws://localhost:8000/ws/audio');

// 2. Autenticar
ws.send(JSON.stringify({
    type: 'auth',
    data: {
        client_id: 'client1',
        client_type: 'ios',
        token: 'auth_token'
    }
}));

// 3. Iniciar sesión
ws.send(JSON.stringify({
    type: 'session_start',
    data: {
        client_id: 'client1',
        client_type: 'ios',
        sample_rate: 16000,
        channels: 1,
        format: 'pcm_float32',
        codec: 'raw_pcm',
        quality: 'medium'
    }
}));

// 4. Enviar audio
const audioData = new Float32Array(16000);
const audioBase64 = btoa(String.fromCharCode(...audioData));

ws.send(JSON.stringify({
    type: 'audio',
    session_id: 'session_id',
    packet_id: 1,
    timestamp: Date.now() / 1000,
    sequence_number: 1,
    sample_rate: 16000,
    channels: 1,
    format: 'pcm_float32',
    codec: 'raw_pcm',
    packet_type: 'audio',
    is_keyframe: false,
    duration_ms: 0.0,
    audio_data: audioBase64
}));

// 5. Recibir audio
ws.onmessage = (event) => {
    const message = JSON.parse(event.data);
    if (message.type === 'audio') {
        // Procesar audio recibido
        const audioBytes = atob(message.audio_data);
        const audioArray = new Float32Array(audioBytes.length / 4);
        // Convertir bytes a Float32Array
    }
};

// 6. Heartbeat
setInterval(() => {
    ws.send(JSON.stringify({
        type: 'heartbeat',
        timestamp: Date.now() / 1000
    }));
}, 30000);

// 7. Fin de sesión
ws.send(JSON.stringify({
    type: 'session_end',
    session_id: 'session_id'
}));
```

### Ejemplo de Servidor

```python
from fastapi import FastAPI, WebSocket
from backend.voice.universal.websocket_server import WebSocketAudioServer

app = FastAPI()
server = WebSocketAudioServer()

@app.websocket("/ws/audio")
async def websocket_audio(websocket: WebSocket):
    await server._handle_websocket(websocket)

# Añadir token de autenticación
server.add_auth_token("auth_token", "client1", 3600)

# Iniciar servidor
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
```

## Consideraciones de Implementación

### Performance
- **Buffering**: Usar buffers eficientes para audio
- **Compresión**: Considerar compresión para reducir ancho de banda
- **Jitter**: Implementar jitter buffer adaptativo
- **Latencia**: Minimizar latencia con buffers pequeños

### Seguridad
- **Tokens**: Usar tokens seguros con expiración
- **Validación**: Validar todos los mensajes
- **Rate Limiting**: Implementar rate limiting
- **Cifrado**: Usar WSS (WebSocket Secure) en producción

### Confiabilidad
- **Reconexión**: Implementar reconexión automática
- **Heartbeat**: Usar heartbeat para detectar desconexiones
- **Timeout**: Implementar timeouts para conexiones inactivas
- **Error Handling**: Manejar errores gracefully

### Escalabilidad
- **Sesiones**: Gestionar múltiples sesiones concurrentes
- **Recursos**: Liberar recursos al cerrar sesiones
- **Monitoreo**: Monitorear métricas de rendimiento
- **Logging**: Registrar eventos importantes
