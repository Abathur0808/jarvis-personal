# Gestión de Sesiones Remotas

## Resumen

Este documento describe el sistema de gestión de sesiones remotas implementado en MARK 7.15 para JARVIS.

## Componentes

### RemoteSessionManager

Gestor principal de sesiones remotas.

#### Responsabilidades
- Creación de sesiones
- Identificación de dispositivos conectados
- Asociación de sesiones a usuarios
- Mantenimiento de contexto conversacional
- Cierre de sesiones
- Detección de sesiones abandonadas
- Recuperación de conexiones interrumpidas
- Control de sesiones simultáneas
- Prevención de sesiones duplicadas
- Aplicación de permisos por dispositivo

### RemoteSession

Sesión remota extendida.

#### Campos
- **Identificación**: session_id, client_id, device_id, client_type
- **Estado**: state, created_at, last_activity, expires_at
- **Configuración**: sample_rate, channels, format, codec, quality
- **Buffering**: buffer_size, max_buffer_size, buffer_threshold
- **Estadísticas**: packets_received, packets_sent, bytes_received, bytes_sent
- **Contexto**: conversation_context, user_preferences
- **Permisos**: permissions
- **Reconexión**: reconnect_count, last_reconnect_time, max_reconnect_attempts

### SessionConfig

Configuración del gestor de sesiones.

#### Parámetros
- **session_timeout_s**: 3600 segundos (1 hora)
- **idle_timeout_s**: 300 segundos (5 minutos)
- **heartbeat_interval_s**: 30 segundos
- **max_sessions_per_device**: 3
- **max_sessions_per_client**: 5
- **max_total_sessions**: 50
- **max_reconnect_attempts**: 5
- **reconnect_backoff_s**: 1.0 segundo
- **reconnect_max_backoff_s**: 30.0 segundos
- **cleanup_interval_s**: 60 segundos
- **abandoned_session_timeout_s**: 600 segundos (10 minutos)

## Estados de Sesión

### ACTIVE
- Sesión activa y funcionando
- Recibiendo y enviando audio
- Contexto conversacional activo

### PAUSED
- Sesión pausada temporalmente
- No recibe audio
- Contexto preservado

### DISCONNECTED
- Sesión desconectada
- Recursos liberados
- No se puede reanudar

### EXPIRED
- Sesión expirada por tiempo
- No se puede reanudar
- Recursos liberados

### ABANDONED
- Sesión abandonada por inactividad
- No se puede reanudar
- Recursos liberados

## Flujo de Sesión

### 1. Creación de Sesión

```
Cliente autenticado solicita sesión
   ↓
RemoteSessionManager.create_session()
   ↓
Verifica límites de sesiones
   ↓
Crea RemoteSession
   ↓
Asocia a device_id y client_id
   ↓
Sesión queda en estado ACTIVE
```

### 2. Actividad de Sesión

```
Cliente envía audio
   ↓
RemoteSessionManager.update_activity()
   ↓
Actualiza last_activity
   ↓
Sesión permanece activa
```

### 3. Pausa de Sesión

```
Cliente solicita pausa
   ↓
RemoteSessionManager.pause_session()
   ↓
Sesión queda en estado PAUSED
   ↓
Contexto preservado
```

### 4. Reanudación de Sesión

```
Cliente solicita reanudación
   ↓
RemoteSessionManager.resume_session()
   ↓
Sesión vuelve a estado ACTIVE
   ↓
Contexto restaurado
```

### 5. Reconexión de Sesión

```
Cliente se reconecta
   ↓
RemoteSessionManager.reconnect_session()
   ↓
Verifica límite de reconexiones
   ↓
Sesión vuelve a estado ACTIVE
   ↓
Contexto restaurado
```

### 6. Cierre de Sesión

```
Cliente solicita cierre
   ↓
RemoteSessionManager.end_session()
   ↓
Sesión queda en estado DISCONNECTED
   ↓
Recursos liberados
   ↓
Sesión eliminada
```

## Contexto Conversacional

### Almacenamiento

El contexto conversacional se almacena en la sesión:

```python
session.conversation_context = {
    "topic": "weather",
    "location": "New York",
    "previous_messages": [...],
    "user_preferences": {...}
}
```

### Compartición entre Dispositivos

Si el usuario inicia una conversación desde Windows y continúa desde iPhone:

1. **Windows**: Crea sesión con contexto inicial
2. **iPhone**: Se conecta y recupera la misma sesión
3. **Contexto**: Se mantiene el mismo contexto conversacional
4. **Memoria**: Se comparte la misma memoria de JARVIS

### Prevención de Duplicación

- **Sesiones únicas**: Cada sesión tiene un ID único
- **Contexto compartido**: El contexto es por sesión, no por dispositivo
- **Memoria compartida**: La memoria es de JARVIS, no de dispositivos

## Permisos por Sesión

### Otorgamiento

```python
session_manager.grant_permission(session_id, "audio_send")
```

### Revocación

```python
session_manager.revoke_permission(session_id, "audio_send")
```

### Verificación

```python
has_permission = session_manager.check_permission(session_id, "audio_send")
```

## Límites de Sesiones

### Por Dispositivo
- **Máximo**: 3 sesiones activas por dispositivo
- **Verificación**: Antes de crear nueva sesión

### Por Cliente
- **Máximo**: 5 sesiones activas por cliente
- **Verificación**: Antes de crear nueva sesión

### Total
- **Máximo**: 50 sesiones activas en total
- **Verificación**: Antes de crear nueva sesión

## Limpieza de Sesiones

### Sesiones Expiradas

```python
session_manager.cleanup_expired_sessions()
```

### Sesiones Abandonadas

Las sesiones abandonadas se detectan automáticamente:

- **Timeout**: 10 minutos sin actividad
- **Estado**: Cambia a ABANDONED
- **Limpieza**: Se eliminan automáticamente

### Sesiones Huérfanas

Las sesiones huérfanas se limpian automáticamente:

- **Timeout**: 1 hora sin actividad
- **Estado**: Cambia a EXPIRED
- **Limpieza**: Se eliminan automáticamente

## Recuperación de Conexiones

### Reconexión Automática

```python
session_manager.reconnect_session(session_id)
```

### Backoff Exponencial

- **Intento 1**: 1 segundo
- **Intento 2**: 2 segundos
- **Intento 3**: 4 segundos
- **Intento 4**: 8 segundos
- **Intento 5**: 16 segundos
- **Máximo**: 30 segundos

### Límite de Reconexiones

- **Máximo**: 5 intentos de reconexión
- **Verificación**: Antes de cada intento

## Integración con WebSocket

### Mensajes de Sesión

#### Session Start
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

#### Session Start Response
```json
{
    "type": "session_start",
    "success": true,
    "session_id": "session_id",
    "permissions": ["conversational", "audio_send", "audio_receive"]
}
```

#### Session End
```json
{
    "type": "session_end",
    "session_id": "session_id"
}
```

#### Session End Response
```json
{
    "type": "session_end",
    "status": "ended"
}
```

## Consideraciones de Seguridad

### Aislamiento de Sesiones

- **Dispositivos**: Cada dispositivo tiene sus propias sesiones
- **Clientes**: Cada cliente tiene sus propias sesiones
- **Contexto**: Contexto conversacional por sesión

### Prevención de Duplicación

- **Sesiones únicas**: Cada sesión tiene un ID único
- **Verificación**: No se permiten sesiones duplicadas
- **Límites**: Límites estrictos de sesiones simultáneas

### Limpieza de Recursos

- **Buffers**: Se liberan al terminar sesión
- **Contexto**: Se preserva durante la sesión
- **Memoria**: Se libera al terminar sesión

### Recuperación de Conexiones

- **Backoff**: Reintentos con backoff exponencial
- **Límites**: Máximo de intentos de reconexión
- **Timeout**: Sesiones abandonadas se limpian automáticamente

## Próximos Pasos

1. **Implementar UI de Sesiones**: Interfaz para gestionar sesiones
2. **Implementar Notificaciones**: Alertas de sesiones abandonadas
3. **Implementar Auditoría**: Registro de eventos de sesión
4. **Implementar Multi-usuario**: Soporte para múltiples usuarios
5. **Implementar Persistencia**: Almacenamiento de contexto en base de datos
