# Especificación de Integración de Clientes Móviles

## Resumen

Este documento especifica cómo integrar futuros clientes iOS y Android con el sistema de acceso remoto seguro de JARVIS implementado en MARK 7.15.

## Arquitectura

### Componentes del Cliente Móvil

#### RemoteAudioSource
- Captura de audio del micrófono del dispositivo
- Procesamiento de audio en tiempo real
- Envío de audio al servidor JARVIS
- Recepción de audio del servidor JARVIS
- Reproducción de audio en el dispositivo

#### PairingManager
- Solicitud de vinculación de dispositivo
- Autenticación con tokens
- Renovación de tokens
- Gestión de permisos
- Reconexión automática

#### SessionManager
- Gestión de sesiones de audio
- Contexto conversacional
- Preferencias de usuario
- Estado de conexión
- Manejo de errores

#### SecurityManager
- Almacenamiento seguro de tokens
- Validación de permisos
- Protección contra ataques
- Auditoría de eventos

## Flujo de Pairing

### 1. Solicitud de Vinculación

```swift
// iOS
let pairingRequest = PairingRequest(
    clientId: "ios_client_123",
    clientType: "ios",
    deviceName: "iPhone 14",
    deviceInfo: [
        "model": "iPhone 14",
        "os_version": "iOS 17.0",
        "app_version": "1.0.0"
    ]
)

// Enviar solicitud al servidor
websocket.send(pairingRequest)
```

```kotlin
// Android
val pairingRequest = PairingRequest(
    clientId = "android_client_123",
    clientType = "android",
    deviceName = "Pixel 8",
    deviceInfo = mapOf(
        "model" to "Pixel 8",
        "os_version" to "Android 14",
        "app_version" to "1.0.0"
    )
)

// Enviar solicitud al servidor
websocket.send(pairingRequest)
```

### 2. Respuesta del Servidor

```json
{
    "type": "pairing_response",
    "request_id": "request_id",
    "status": "pending",
    "message": "Pairing request created. Please authorize from JARVIS."
}
```

### 3. Autorización del Propietario

El propietario de JARVIS autoriza la solicitud desde la interfaz de JARVIS:

```python
# En JARVIS
pairing_manager.authorize_pairing_request(
    request_id=request_id,
    permissions={
        PermissionLevel.CONVERSATIONAL,
        PermissionLevel.AUDIO_SEND,
        PermissionLevel.AUDIO_RECEIVE,
        PermissionLevel.MEMORY_ACCESS
    }
)
```

### 4. Recepción de Tokens

```json
{
    "type": "pairing_response",
    "request_id": "request_id",
    "status": "authorized",
    "device_id": "device_id",
    "access_token": "access_token",
    "refresh_token": "refresh_token",
    "expires_at": 1234567890.123
}
```

## Autenticación

### 1. Autenticación con Access Token

```swift
// iOS
let authRequest = AuthRequest(
    clientId: "ios_client_123",
    clientType: "ios",
    accessToken: accessToken,
    deviceId: deviceId
)

websocket.send(authRequest)
```

```kotlin
// Android
val authRequest = AuthRequest(
    clientId = "android_client_123",
    clientType = "android",
    accessToken = accessToken,
    deviceId = deviceId
)

websocket.send(authRequest)
```

### 2. Respuesta del Servidor

```json
{
    "type": "auth",
    "success": true,
    "device_id": "device_id",
    "permissions": ["conversational", "audio_send", "audio_receive"],
    "expires_at": 1234567890.123
}
```

### 3. Renovación de Token

```swift
// iOS
let refreshRequest = TokenRefreshRequest(
    refreshToken: refreshToken,
    deviceId: deviceId
)

websocket.send(refreshRequest)
```

```kotlin
// Android
val refreshRequest = TokenRefreshRequest(
    refreshToken = refreshToken,
    deviceId = deviceId
)

websocket.send(refreshRequest)
```

### 4. Respuesta de Renovación

```json
{
    "type": "token_refresh",
    "success": true,
    "access_token": "new_access_token",
    "expires_at": 1234567890.123
}
```

## Protocolo de Audio

### 1. Inicio de Sesión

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

### 2. Envío de Audio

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

### 3. Recepción de Audio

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

### 4. Fin de Sesión

```json
{
    "type": "session_end",
    "session_id": "session_id"
}
```

## Gestión de Sesiones

### 1. Crear Sesión

```swift
// iOS
let sessionStart = SessionStartRequest(
    clientId: "ios_client_123",
    clientType: "ios",
    sampleRate: 16000,
    channels: 1,
    format: "pcm_float32",
    codec: "raw_pcm",
    quality: "medium"
)

websocket.send(sessionStart)
```

### 2. Recuperar Sesión

```swift
// iOS
let session = sessionManager.getSessionByClient(clientId: "ios_client_123")
if let session = session {
    // Sesión existente encontrada
    // Continuar con la sesión
} else {
    // Crear nueva sesión
}
```

### 3. Cerrar Sesión

```swift
// iOS
let sessionEnd = SessionEndRequest(
    sessionId: sessionId
)

websocket.send(sessionEnd)
```

## Permisos

### 1. Verificar Permisos

```swift
// iOS
let permissions = device.permissions
if permissions.contains(.conversational) {
    // Permitir conversación
}
if permissions.contains(.audioSend) {
    // Permitir envío de audio
}
if permissions.contains(.audioReceive) {
    // Permitir recepción de audio
}
```

### 2. Solicitar Permisos Adicionales

```swift
// iOS
let permissionRequest = PermissionRequest(
    deviceId: deviceId,
    permissions: [.memoryAccess, .notesAccess]
)

websocket.send(permissionRequest)
```

## Reconexión

### 1. Detección de Desconexión

```swift
// iOS
websocket.onDisconnect = { error in
    // Manejar desconexión
    sessionManager.handleDisconnection()
}
```

### 2. Reconexión Automática

```swift
// iOS
func reconnect() {
    // Intentar reconectar con backoff exponencial
    let backoff = min(pow(2.0, Double(reconnectAttempts)), 30.0)
    DispatchQueue.main.asyncAfter(deadline: .now() + backoff) {
        self.connect()
    }
    reconnectAttempts += 1
}
```

### 3. Recuperación de Sesión

```swift
// iOS
func recoverSession() {
    // Intentar recuperar sesión existente
    if let session = sessionManager.getSessionByClient(clientId: clientId) {
        // Sesión recuperada
        sessionManager.resumeSession(session)
    } else {
        // Crear nueva sesión
        sessionManager.createSession()
    }
}
```

## Estados de Conexión

### 1. Estados del Cliente

```swift
// iOS
enum ConnectionState {
    case disconnected
    case connecting
    case connected
    case authenticated
    case streaming
    case error(String)
}
```

### 2. Estados del Servidor

```json
{
    "type": "control",
    "action": "status",
    "data": {
        "connection_id": "connection_id",
        "client_id": "client_id",
        "auth_status": "authenticated",
        "session_id": "session_id",
        "packets_received": 100,
        "packets_sent": 50,
        "bytes_received": 1024000,
        "bytes_sent": 512000
    }
}
```

## Manejo de Errores

### 1. Errores de Autenticación

```json
{
    "type": "error",
    "error": "Invalid or expired access token"
}
```

### 2. Errores de Sesión

```json
{
    "type": "error",
    "error": "No active session"
}
```

### 3. Errores de Permisos

```json
{
    "type": "error",
    "error": "Insufficient permissions for audio sending"
}
```

### 4. Errores de Rate Limiting

```json
{
    "type": "error",
    "error": "Rate limit exceeded: Rate limit exceeded for auth_attempt"
}
```

## Consideraciones de iOS

### Restricciones de iOS

#### Ejecución en Segundo Plano
- iOS no permite ejecución permanente en segundo plano
- El micrófono solo funciona cuando la app está en primer plano
- Las notificaciones push pueden despertar la app brevemente

#### Permisos del Micrófono
- Requiere permiso explícito del usuario
- Solo funciona cuando la app está en primer plano
- No funciona en segundo plano

#### Gestión de Memoria
- iOS puede terminar apps en segundo plano
- Las sesiones pueden ser interrumpidas
- Se requiere reconexión automática

### Recomendaciones para iOS

#### Activación por Botón
- Usar botón para iniciar/terminar sesiones
- No depender de escucha permanente
- Mostrar estado de conexión claramente

#### Manos Libres
- Usar Siri o atajos de voz cuando sea posible
- Implementar comandos de voz
- Usar notificaciones para alertas

#### Seguridad al Conducir
- Usar modo manos libres
- Minimizar interacción con la pantalla
- Usar comandos de voz
- Desactivar funciones que requieran atención visual

## Consideraciones de Android

### Restricciones de Android

#### Ejecución en Segundo Plano
- Android 12+ tiene restricciones en ejecución en segundo plano
- El micrófono solo funciona cuando la app está en primer plano
- Las notificaciones pueden mantener la app activa

#### Permisos del Micrófono
- Requiere permiso explícito del usuario
- Solo funciona cuando la app está en primer plano
- No funciona en segundo plano

#### Gestión de Batería
- Android puede optimizar el consumo de batería
- Las apps en segundo plano pueden ser pausadas
- Se requiere manejo de estados de ahorro de energía

### Recomendaciones para Android

#### Activación por Botón
- Usar botón para iniciar/terminar sesiones
- No depender de escucha permanente
- Mostrar estado de conexión claramente

#### Manos Libres
- Usar Google Assistant o atajos de voz cuando sea posible
- Implementar comandos de voz
- Usar notificaciones para alertas

#### Seguridad al Conducir
- Usar modo manos libres
- Minimizar interacción con la pantalla
- Usar comandos de voz
- Desactivar funciones que requieran atención visual

## Implementación de Referencia

### iOS (Swift)

```swift
import Foundation
import AVFoundation

class JARVISClient {
    private var websocket: WebSocket?
    private var sessionId: String?
    private var accessToken: String?
    private var refreshToken: String?
    private var deviceId: String?
    
    func connect() {
        // Implementar conexión WebSocket
    }
    
    func authenticate() {
        // Implementar autenticación
    }
    
    func startSession() {
        // Implementar inicio de sesión
    }
    
    func sendAudio(_ audioData: Data) {
        // Implementar envío de audio
    }
    
    func receiveAudio() {
        // Implementar recepción de audio
    }
    
    func endSession() {
        // Implementar fin de sesión
    }
    
    func disconnect() {
        // Implementar desconexión
    }
}
```

### Android (Kotlin)

```kotlin
import android.media.AudioRecord
import android.media.AudioTrack
import okhttp3.WebSocket
import okhttp3.WebSocketListener

class JARVISClient {
    private var websocket: WebSocket?
    private var sessionId: String?
    private var accessToken: String?
    private var refreshToken: String?
    private var deviceId: String?
    
    fun connect() {
        // Implementar conexión WebSocket
    }
    
    fun authenticate() {
        // Implementar autenticación
    }
    
    fun startSession() {
        // Implementar inicio de sesión
    }
    
    fun sendAudio(audioData: ByteArray) {
        // Implementar envío de audio
    }
    
    fun receiveAudio() {
        // Implementar recepción de audio
    }
    
    fun endSession() {
        // Implementar fin de sesión
    }
    
    fun disconnect() {
        // Implementar desconexión
    }
}
```

## Próximos Pasos

1. **Implementar Cliente iOS**: Aplicación nativa para iOS
2. **Implementar Cliente Android**: Aplicación nativa para Android
3. **Implementar UI**: Interfaz de usuario para clientes móviles
4. **Implementar Testing**: Pruebas en dispositivos reales
5. **Implementar Optimización**: Optimización de rendimiento y batería
