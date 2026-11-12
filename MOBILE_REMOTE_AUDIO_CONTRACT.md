# Contrato de Audio Remoto para Clientes Móviles

## Propósito

Este documento define el contrato para que clientes iOS y Android se conecten a JARVIS como fuentes de audio remotas, compartiendo el mismo BrainManager, memoria, identidad y contexto.

## Arquitectura

```
┌─────────────────┐         ┌─────────────────┐         ┌─────────────────┐
│   iOS Client    │         │  JARVIS Server  │         │ Android Client  │
│                 │         │                 │         │                 │
│  ┌───────────┐  │         │  ┌───────────┐  │         │  ┌───────────┐  │
│  │ Microphone│  │         │  │ RemoteAudio│  │         │  │ Microphone│  │
│  │  Capture  │  │         │  │   Source   │  │         │  │  Capture  │  │
│  └─────┬─────┘  │         │  └─────┬─────┘  │         │  └─────┬─────┘  │
│        │        │         │        │        │         │        │        │
│  ┌─────▼─────┐  │         │  ┌─────▼─────┐  │         │  ┌─────▼─────┐  │
│  │  WebRTC   │  │◄───────►│  │  WebRTC   │  │◄───────►│  │  WebRTC   │  │
│  │  or WS    │  │         │  │  or WS    │  │         │  │  or WS    │  │
│  └───────────┘  │         │  └───────────┘  │         │  └───────────┘  │
└─────────────────┘         └─────────────────┘         └─────────────────┘
```

## Componentes

### RemoteAudioSource

Interfaz principal para fuentes de audio remotas.

#### Métodos

##### `connect(client_id, client_type)`
Conecta un cliente remoto.

**Argumentos:**
- `client_id` (str): Identificador único del cliente
- `client_type` (RemoteClientType): Tipo de cliente (IOS, ANDROID, WEB, DESKTOP)

**Retorna:**
- `str`: session_id de la sesión creada

**Ejemplo:**
```python
session_id = remote_source.connect("iphone_user_001", RemoteClientType.IOS)
```

##### `disconnect(session_id)`
Desconecta una sesión.

**Argumentos:**
- `session_id` (str): ID de la sesión

**Retorna:**
- `None`

##### `send_audio(session_id, audio, sample_rate)`
Envía audio a un cliente remoto.

**Argumentos:**
- `session_id` (str): ID de la sesión
- `audio` (np.ndarray): Array de audio float32
- `sample_rate` (int): Frecuencia de muestreo

**Retorna:**
- `None`

##### `receive_audio(session_id)`
Recibe audio de un cliente remoto.

**Argumentos:**
- `session_id` (str): ID de la sesión

**Retorna:**
- `np.ndarray | None`: Array de audio o None si no hay audio

##### `get_session(session_id)`
Obtiene información de una sesión.

**Argumentos:**
- `session_id` (str): ID de la sesión

**Retorna:**
- `RemoteAudioSession | None`: Información de la sesión

##### `list_sessions()`
Lista todas las sesiones activas.

**Retorna:**
- `list[RemoteAudioSession]`: Lista de sesiones

##### `authenticate(session_id, token)`
Autentica una sesión.

**Argumentos:**
- `session_id` (str): ID de la sesión
- `token` (str): Token de autenticación

**Retorna:**
- `bool`: True si la autenticación fue exitosa

##### `get_config()`
Obtiene la configuración actual.

**Retorna:**
- `RemoteAudioConfig`: Configuración actual

##### `set_config(config)`
Establece la configuración.

**Argumentos:**
- `config` (RemoteAudioConfig): Nueva configuración

**Retorna:**
- `None`

### RemoteAudioSession

Representa una sesión de audio remoto.

#### Campos

- `session_id`: ID único de la sesión
- `client_id`: ID del cliente
- `client_type`: Tipo de cliente (IOS, ANDROID, WEB, DESKTOP)
- `state`: Estado de conexión (DISCONNECTED, CONNECTING, CONNECTED, AUTHENTICATING, AUTHENTICATED, STREAMING, ERROR, RECONNECTING)
- `connected_at`: Timestamp de conexión
- `last_activity`: Última actividad
- `sample_rate`: Frecuencia de muestreo
- `channels`: Número de canales
- `format`: Formato de audio (PCM_FLOAT32, PCM_INT16, PCM_INT24, PCM_INT32, OPUS, AAC, MP3)
- `codec`: Codec de audio (RAW_PCM, OPUS, AAC, MP3)
- `quality`: Calidad de audio (LOW, MEDIUM, HIGH, ULTRA)
- `buffer_size`: Tamaño de buffer
- `max_buffer_size`: Tamaño máximo de buffer
- `buffer_threshold`: Umbral de buffer
- `packets_received`: Paquetes recibidos
- `packets_dropped`: Paquetes descartados
- `bytes_received`: Bytes recibidos
- `last_packet_time`: Último paquete
- `authenticated`: Si está autenticado
- `auth_token`: Token de autenticación
- `auth_expires_at`: Expiración del token

### RemoteAudioConfig

Configuración de audio remoto.

#### Campos

##### Transporte
- `transport`: Tipo de transporte (websocket, webrtc, udp)
- `encryption`: Si usar cifrado
- `compression`: Si usar compresión

##### Audio
- `sample_rate`: Frecuencia de muestreo (default: 16000)
- `channels`: Número de canales (default: 1)
- `format`: Formato de audio (default: PCM_FLOAT32)
- `codec`: Codec de audio (default: RAW_PCM)
- `quality`: Calidad de audio (default: MEDIUM)

##### Buffering
- `buffer_size`: Tamaño de buffer (default: 1024)
- `max_buffer_size`: Tamaño máximo de buffer (default: 8192)
- `buffer_threshold`: Umbral de buffer (default: 512)

##### Timeouts
- `connection_timeout_s`: Timeout de conexión (default: 30.0)
- `idle_timeout_s`: Timeout de inactividad (default: 300.0)
- `packet_timeout_s`: Timeout de paquetes (default: 5.0)

##### Reconexión
- `max_reconnect_attempts`: Máximo de intentos (default: 5)
- `reconnect_delay_s`: Delay de reconexión (default: 1.0)
- `reconnect_backoff`: Backoff de reconexión (default: 2.0)

## Flujo de Conexión

### 1. Conexión Inicial

```python
# Cliente iOS se conecta
session_id = remote_source.connect("iphone_user_001", RemoteClientType.IOS)

# Sesión creada con estado CONNECTED
session = remote_source.get_session(session_id)
assert session.state == RemoteConnectionState.CONNECTED
```

### 2. Autenticación

```python
# Cliente se autentica
success = remote_source.authenticate(session_id, "auth_token_123")
assert success == True

# Sesión actualizada
session = remote_source.get_session(session_id)
assert session.state == RemoteConnectionState.AUTHENTICATED
assert session.authenticated == True
```

### 3. Streaming de Audio

```python
# Cliente envía audio
audio = np.random.randn(16000).astype(np.float32) * 0.1
remote_source.send_audio(session_id, audio, 16000)

# Servidor recibe audio
audio = remote_source.receive_audio(session_id)
if audio is not None:
    # Procesar audio
    pass
```

### 4. Desconexión

```python
# Cliente se desconecta
remote_source.disconnect(session_id)

# Sesión eliminada
session = remote_source.get_session(session_id)
assert session is None
```

## Configuración Recomendada

### Para iOS

```python
config = RemoteAudioConfig(
    transport="webrtc",  # WebRTC para baja latencia
    encryption=True,
    compression=False,
    sample_rate=16000,
    channels=1,
    format=RemoteAudioFormat.PCM_FLOAT32,
    codec=RemoteAudioCodec.RAW_PCM,
    quality=RemoteAudioQuality.MEDIUM,
    buffer_size=1024,
    max_buffer_size=8192,
    buffer_threshold=512,
    connection_timeout_s=30.0,
    idle_timeout_s=300.0,
    packet_timeout_s=5.0,
    max_reconnect_attempts=5,
    reconnect_delay_s=1.0,
    reconnect_backoff=2.0,
)
```

### Para Android

```python
config = RemoteAudioConfig(
    transport="websocket",  # WebSocket para compatibilidad
    encryption=True,
    compression=False,
    sample_rate=16000,
    channels=1,
    format=RemoteAudioFormat.PCM_FLOAT32,
    codec=RemoteAudioCodec.RAW_PCM,
    quality=RemoteAudioQuality.MEDIUM,
    buffer_size=1024,
    max_buffer_size=8192,
    buffer_threshold=512,
    connection_timeout_s=30.0,
    idle_timeout_s=300.0,
    packet_timeout_s=5.0,
    max_reconnect_attempts=5,
    reconnect_delay_s=1.0,
    reconnect_backoff=2.0,
)
```

## Consideraciones de Implementación

### WebRTC vs WebSocket

**WebRTC:**
- ✅ Baja latencia
- ✅ Soporte nativo en iOS/Android
- ✅ Manejo de pérdida de paquetes
- ❌ Más complejo de implementar
- ❌ Requiere STUN/TURN servers

**WebSocket:**
- ✅ Más simple de implementar
- ✅ Compatible con todos los clientes
- ✅ Fácil de depurar
- ❌ Mayor latencia
- ❌ No maneja pérdida de paquetes automáticamente

### Seguridad

- **Autenticación**: Token-based con expiración
- **Cifrado**: TLS/DTLS para transporte
- **Autorización**: Verificar permisos del cliente
- **Rate Limiting**: Limitar paquetes por segundo

### Buffering

- **Buffer Size**: 1024 muestras (64ms a 16kHz)
- **Max Buffer**: 8192 muestras (512ms a 16kHz)
- **Threshold**: 512 muestras (32ms a 16kHz)
- **Backpressure**: Si buffer está lleno, descartar paquetes antiguos

### Reconexión

- **Max Attempts**: 5 intentos
- **Delay**: 1 segundo inicial
- **Backoff**: 2x exponencial
- **Timeout**: 30 segundos para conexión

## Testing

### Mock Implementation

Para testing, usar `MockRemoteAudioSource`:

```python
from backend.voice.universal import MockRemoteAudioSource, RemoteClientType

source = MockRemoteAudioSource()
session_id = source.connect("test_client", RemoteClientType.IOS)

# Simular envío de audio
audio = np.random.randn(16000).astype(np.float32) * 0.1
source.send_audio(session_id, audio, 16000)

# Simular recepción
source.add_audio_to_buffer(session_id, audio)
received = source.receive_audio(session_id)
```

### Tests Automatizados

Ver `tests/test_universal_architecture.py` para ejemplos de tests.

## Próximos Pasos

1. **Implementar WebRTC**: Para baja latencia en iOS/Android
2. **Implementar WebSocket**: Para compatibilidad universal
3. **Cliente iOS**: App nativa con AVAudioEngine
4. **Cliente Android**: App nativa con AudioRecord
5. **Autenticación**: Integrar con sistema de autenticación de JARVIS
6. **Optimización**: Ajustar buffers según red y dispositivo
