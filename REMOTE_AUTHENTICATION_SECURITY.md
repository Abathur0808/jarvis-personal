# Autenticación y Autorización Segura

## Resumen

Este documento describe el sistema de autenticación y autorización implementado en MARK 7.15 para JARVIS.

## Componentes

### DevicePairingManager

Gestor de autenticación y autorización basado en dispositivos.

#### Responsabilidades
- Validación de access tokens
- Validación de refresh tokens
- Renovación de tokens
- Verificación de permisos
- Gestión de estados de dispositivo
- Protección contra reutilización de credenciales

### SecurityConfig

Configuración de seguridad.

#### Parámetros
- **access_token_expiry_s**: 3600 segundos (1 hora)
- **refresh_token_expiry_s**: 86400 segundos (24 horas)
- **pairing_token_expiry_s**: 300 segundos (5 minutos)
- **max_auth_attempts_per_minute**: 5
- **max_pairing_requests_per_hour**: 10
- **max_connections_per_device**: 3
- **max_messages_per_second**: 100
- **max_packet_size_bytes**: 1 MB
- **max_audio_packets_per_second**: 50
- **max_session_creations_per_minute**: 10
- **max_reconnections_per_minute**: 5

## Tipos de Tokens

### Access Token
- **Propósito**: Autenticación de solicitudes API
- **Duración**: 1 hora (configurable)
- **Almacenamiento**: En memoria del cliente
- **Renovación**: Automática con refresh token
- **Revocación**: Inmediata al revocar dispositivo

### Refresh Token
- **Propósito**: Renovación de access tokens
- **Duración**: 24 horas (configurable)
- **Almacenamiento**: En memoria del cliente
- **Renovación**: Genera nuevo access token
- **Revocación**: Inmediata al revocar dispositivo

### Pairing Token
- **Propósito**: Verificación de solicitudes de vinculación
- **Duración**: 5 minutos (configurable)
- **Almacenamiento**: Temporal durante pairing
- **Renovación**: No aplica
- **Revocación**: Automática al expirar

## Flujo de Autenticación

### 1. Pairing

```
Cliente solicita pairing
   ↓
Servidor genera pairing_token
   ↓
Propietario autoriza
   ↓
Servidor genera access_token y refresh_token
   ↓
Cliente recibe tokens
```

### 2. Autenticación

```
Cliente envía access_token
   ↓
Servidor valida token
   ↓
Servidor verifica device_id
   ↓
Servidor verifica estado del dispositivo
   ↓
Servidor verifica permisos
   ↓
Acceso concedido
```

### 3. Renovación de Token

```
Cliente envía refresh_token
   ↓
Servidor valida refresh_token
   ↓
Servidor genera nuevo access_token
   ↓
Cliente recibe nuevo access_token
```

### 4. Revocación

```
Propietario revoca dispositivo
   ↓
Servidor invalida tokens
   ↓
Dispositivo no puede autenticarse
```

## Validación de Tokens

### Access Token

```python
device = pairing_manager.validate_access_token(access_token)
if device:
    # Token válido
    # Verificar device_id, estado, permisos
else:
    # Token inválido o expirado
```

### Refresh Token

```python
device = pairing_manager.validate_refresh_token(refresh_token)
if device:
    # Refresh token válido
    # Generar nuevo access token
else:
    # Refresh token inválido o expirado
```

## Permisos

### Niveles de Permiso

#### CONVERSATIONAL
- Acceso conversacional básico
- Enviar y recibir mensajes de texto
- Acceso a funcionalidades de conversación

#### AUDIO_SEND
- Envío de audio al servidor
- Streaming de audio en tiempo real
- Control de calidad de audio

#### AUDIO_RECEIVE
- Recepción de audio del servidor
- Reproducción de respuestas de audio
- Control de volumen y calidad

#### MEMORY_ACCESS
- Acceso a memoria conversacional
- Recuperación de contexto previo
- Almacenamiento de preferencias

#### NOTES_ACCESS
- Acceso a notas del usuario
- Creación y edición de notas
- Búsqueda en notas

#### FILES_ACCESS
- Acceso a archivos del sistema
- Lectura y escritura de archivos
- Gestión de archivos

#### PC_CONTROL
- Control del PC local
- Ejecución de comandos
- Gestión de aplicaciones

#### ACTIONS_EXECUTE
- Ejecución de acciones del sistema
- Automatización de tareas
- Integración con servicios externos

#### ADMIN_ACCESS
- Acceso administrativo
- Configuración del sistema
- Gestión de usuarios y dispositivos

### Verificación de Permisos

```python
has_permission = pairing_manager.check_permission(
    device_id, PermissionLevel.MEMORY_ACCESS
)
```

### Otorgamiento de Permisos

```python
pairing_manager.grant_permission(device_id, PermissionLevel.MEMORY_ACCESS)
```

### Revocación de Permisos

```python
pairing_manager.revoke_permission(device_id, PermissionLevel.MEMORY_ACCESS)
```

## Seguridad

### Protección contra Fuerza Bruta

- **Límite**: 5 intentos por minuto por cliente
- **Ventana**: 1 minuto
- **Acción**: Bloqueo temporal

### Protección contra Flood

- **Límite**: 1000 mensajes por minuto por cliente
- **Ventana**: 1 minuto
- **Acción**: Desconexión

### Protección contra Replay

- **Tokens**: Expiración automática
- **Revocación**: Inmediata al revocar dispositivo
- **Validación**: Verificación de device_id y estado

### Separación de Sesiones

- **Dispositivos**: Cada dispositivo tiene sus propias sesiones
- **Clientes**: Cada cliente tiene sus propias sesiones
- **Contexto**: Contexto conversacional por sesión

### No Almacenar Secretos

- **Logs**: Nunca registrar tokens en logs
- **Errores**: Nunca incluir tokens en mensajes de error
- **Documentación**: Nunca documentar tokens en archivos

## Rate Limiting

### Límites por Tipo de Operación

#### Autenticación
- **Límite**: 5 intentos por minuto
- **Ventana**: 1 minuto
- **Por**: client_id

#### Pairing
- **Límite**: 10 solicitudes por hora
- **Ventana**: 1 hora
- **Por**: client_id

#### Conexiones
- **Límite**: 3 conexiones por dispositivo
- **Ventana**: Continuo
- **Por**: device_id

#### Mensajes
- **Límite**: 100 mensajes por segundo
- **Ventana**: 1 segundo
- **Por**: client_id

#### Paquetes de Audio
- **Límite**: 50 paquetes por segundo
- **Ventana**: 1 segundo
- **Por**: client_id

#### Creación de Sesiones
- **Límite**: 10 sesiones por minuto
- **Ventana**: 1 minuto
- **Por**: client_id

#### Reconexiones
- **Límite**: 5 reconexiones por minuto
- **Ventana**: 1 minuto
- **Por**: client_id

## Integración con WebSocket

### Mensajes de Autenticación

#### Auth Request
```json
{
    "type": "auth",
    "data": {
        "client_id": "client1",
        "client_type": "ios",
        "access_token": "access_token",
        "device_id": "device_id"
    }
}
```

#### Auth Response
```json
{
    "type": "auth",
    "success": true,
    "device_id": "device_id",
    "permissions": ["conversational", "audio_send", "audio_receive"],
    "expires_at": 1234567890.123
}
```

#### Token Refresh Request
```json
{
    "type": "token_refresh",
    "data": {
        "refresh_token": "refresh_token",
        "device_id": "device_id"
    }
}
```

#### Token Refresh Response
```json
{
    "type": "token_refresh",
    "success": true,
    "access_token": "new_access_token",
    "expires_at": 1234567890.123
}
```

## Consideraciones de Seguridad

### No Exponer a Internet
- El servidor WebSocket no debe exponerse a Internet automáticamente
- Usar VPN o túneles seguros para acceso remoto
- Configurar firewall para bloquear puertos no necesarios

### Validación de Origen
- Verificar origen de las conexiones
- Usar CORS para restringir orígenes permitidos
- Validar headers de seguridad

### Cifrado
- Usar WSS (WebSocket Secure) en producción
- Configurar certificados SSL/TLS
- Validar certificados en el cliente

### Auditoría
- Registrar eventos de autenticación (sin tokens)
- Registrar intentos de acceso no autorizado
- Registrar revocaciones de dispositivos
- Monitorear patrones de abuso

## Próximos Pasos

1. **Implementar WSS**: Configurar TLS para producción
2. **Implementar VPN**: Integración con VPN para acceso seguro
3. **Implementar Auditoría**: Registro de eventos de seguridad
4. **Implementar MFA**: Autenticación multifactor
5. **Implementar Biometría**: Integración con autenticación biométrica
