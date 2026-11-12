# Vinculación Segura de Dispositivos

## Resumen

Este documento describe el sistema de vinculación segura de dispositivos implementado en MARK 7.15 para JARVIS.

## Componentes

### DevicePairingManager

Gestor principal de vinculación de dispositivos.

#### Responsabilidades
- Generación de solicitudes de vinculación
- Autorización y rechazo de dispositivos
- Asignación de identificadores únicos
- Asociación de dispositivos a perfiles de usuario
- Consulta de dispositivos vinculados
- Revocación y desvinculación de dispositivos
- Registro de última conexión
- Almacenamiento de información técnica sin contenido privado

#### Estados de Dispositivo
- `PENDING`: Solicitud pendiente de autorización
- `AUTHORIZED`: Dispositivo autorizado
- `REVOKED`: Dispositivo revocado
- `EXPIRED`: Dispositivo expirado

### DeviceProfile

Perfil de un dispositivo vinculado.

#### Campos
- **Identificación**: device_id, client_id, client_type, device_name
- **Información**: device_info (modelo, OS, versión de app)
- **Estado**: status, created_at, authorized_at, last_connected, revoked_at, expires_at
- **Permisos**: permissions (conjunto de PermissionLevel)
- **Tokens**: access_token, refresh_token, expiraciones
- **Estadísticas**: connection_count, last_ip, last_user_agent

### PairingRequest

Solicitud de vinculación de dispositivo.

#### Campos
- **Identificación**: request_id, client_id, client_type, device_name
- **Información**: device_info
- **Estado**: status, created_at, expires_at, authorized_at, rejected_at
- **Token**: pairing_token (para verificación)

## Flujo de Vinculación

### 1. Solicitud de Vinculación

```
Cliente móvil solicita vinculación
   ↓
DevicePairingManager.create_pairing_request()
   ↓
Genera PairingRequest con token único
   ↓
Notifica al propietario de JARVIS
   ↓
Solicitud queda en estado PENDING
```

### 2. Autorización

```
Propietario revisa solicitud
   ↓
DevicePairingManager.authorize_pairing_request()
   ↓
Crea DeviceProfile con permisos
   ↓
Genera access_token y refresh_token
   ↓
Dispositivo queda en estado AUTHORIZED
```

### 3. Rechazo

```
Propietario rechaza solicitud
   ↓
DevicePairingManager.reject_pairing_request()
   ↓
Solicitud queda en estado REVOKED
   ↓
No se crea DeviceProfile
```

### 4. Revocación

```
Propietario revoca dispositivo
   ↓
DevicePairingManager.revoke_device()
   ↓
Dispositivo queda en estado REVOKED
   ↓
Tokens invalidados
   ↓
Dispositivo no puede autenticarse
```

## Permisos por Defecto

Los dispositivos autorizados reciben los siguientes permisos por defecto:

- `CONVERSATIONAL`: Acceso conversacional
- `AUDIO_SEND`: Envío de audio
- `AUDIO_RECEIVE`: Recepción de audio

### Permisos Opcionales

Los siguientes permisos pueden otorgarse manualmente:

- `MEMORY_ACCESS`: Acceso a memoria
- `NOTES_ACCESS`: Acceso a notas
- `FILES_ACCESS`: Acceso a archivos
- `PC_CONTROL`: Control del PC
- `ACTIONS_EXECUTE`: Ejecución de acciones
- `ADMIN_ACCESS`: Acceso administrativo

## Seguridad

### Tokens
- **Access Token**: Token de corta duración (1 hora por defecto)
- **Refresh Token**: Token de larga duración (24 horas por defecto)
- **Pairing Token**: Token temporal para vinculación (5 minutos)

### Rate Limiting
- **Auth attempts**: 5 por minuto por cliente
- **Pairing requests**: 10 por hora por cliente
- **Connections**: 3 por dispositivo
- **Messages**: 100 por segundo por cliente
- **Audio packets**: 50 por segundo por cliente

### Protección contra Abuso
- **Brute force**: 5 intentos en 5 minutos
- **Flood**: 1000 mensajes en 1 minuto
- **Packet size**: Máximo 1 MB por paquete

## API

### Crear Solicitud de Pairing

```python
request = pairing_manager.create_pairing_request(
    client_id="client1",
    client_type="ios",
    device_name="iPhone 14",
    device_info={"model": "iPhone 14", "os_version": "iOS 17.0"}
)
```

### Autorizar Solicitud

```python
device = pairing_manager.authorize_pairing_request(
    request_id=request.request_id,
    permissions={PermissionLevel.CONVERSATIONAL, PermissionLevel.AUDIO_SEND}
)
```

### Rechazar Solicitud

```python
pairing_manager.reject_pairing_request(request.request_id)
```

### Revocar Dispositivo

```python
pairing_manager.revoke_device(device.device_id)
```

### Validar Token

```python
device = pairing_manager.validate_access_token(access_token)
```

### Renovar Token

```python
new_token, expires_at = pairing_manager.refresh_access_token(refresh_token)
```

### Verificar Permiso

```python
has_permission = pairing_manager.check_permission(
    device.device_id, PermissionLevel.MEMORY_ACCESS
)
```

## Integración con WebSocket

El sistema de pairing se integra con el servidor WebSocket seguro:

### Flujo de Conexión

1. **Cliente solicita pairing** → `PAIRING_REQUEST` message
2. **Propietario autoriza** → Dispositivo recibe tokens
3. **Cliente autentica** → `AUTH` message con access_token
4. **Cliente inicia sesión** → `SESSION_START` message
5. **Cliente envía audio** → `AUDIO` messages
6. **Cliente recibe audio** → `AUDIO` messages del servidor

### Mensajes del Protocolo

#### Pairing Request
```json
{
    "type": "pairing_request",
    "data": {
        "client_id": "client1",
        "client_type": "ios",
        "device_name": "iPhone 14",
        "device_info": {
            "model": "iPhone 14",
            "os_version": "iOS 17.0"
        }
    }
}
```

#### Pairing Response
```json
{
    "type": "pairing_response",
    "request_id": "request_id",
    "status": "pending",
    "message": "Pairing request created. Please authorize from JARVIS."
}
```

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

## Consideraciones de Seguridad

### No Almacenar Secretos
- Los tokens nunca se registran en logs
- Los tokens nunca se incluyen en mensajes de error
- Los tokens nunca se documentan en archivos

### Validación de Dispositivo
- Cada token está asociado a un device_id específico
- Los tokens no pueden ser reutilizados entre dispositivos
- Los dispositivos revocados no pueden autenticarse

### Separación de Sesiones
- Cada dispositivo tiene sus propias sesiones
- Las sesiones están aisladas entre dispositivos
- El contexto conversacional es por sesión

### Protección contra Replay
- Los tokens tienen expiración
- Los tokens se pueden revocar inmediatamente
- Los intentos de autenticación están limitados

## Próximos Pasos

1. **Implementar UI de Pairing**: Interfaz para que el propietario autorice dispositivos
2. **Notificaciones**: Alertas cuando hay solicitudes de pairing pendientes
3. **Auditoría**: Registro de eventos de seguridad (sin contenido sensible)
4. **Multi-usuario**: Soporte para múltiples usuarios con diferentes dispositivos
5. **Biometría**: Integración con autenticación biométrica en dispositivos móviles
