# Informe de Rate Limiting

## Resumen

Este documento describe el sistema de rate limiting implementado en MARK 7.15 para JARVIS.

## Componentes

### RateLimiter

Rate limiter para protección contra abuso.

#### Responsabilidades
- Límites configurables por tipo de operación
- Protección contra fuerza bruta
- Protección contra flood
- Límites por dispositivo y origen
- Estadísticas de uso
- Reset de límites por cliente

### RateLimitConfig

Configuración de rate limiting.

#### Parámetros
- **max_auth_attempts_per_minute**: 5
- **max_pairing_requests_per_hour**: 10
- **max_connections_per_device**: 3
- **max_messages_per_second**: 100
- **max_packet_size_bytes**: 1 MB
- **max_audio_packets_per_second**: 50
- **max_session_creations_per_minute**: 10
- **max_reconnections_per_minute**: 5
- **brute_force_threshold**: 5
- **brute_force_window_s**: 300 segundos (5 minutos)
- **flood_threshold**: 1000
- **flood_window_s**: 60 segundos (1 minuto)
- **max_connections_per_ip**: 10
- **max_sessions_per_ip**: 5
- **max_total_connections**: 100
- **max_total_sessions**: 50

## Tipos de Rate Limiting

### Autenticación

#### Límite
- **Máximo**: 5 intentos por minuto
- **Ventana**: 1 minuto
- **Por**: client_id

#### Implementación
```python
result = rate_limiter.check_auth_attempt(client_id)
if not result.allowed:
    # Rechazar autenticación
```

### Pairing

#### Límite
- **Máximo**: 10 solicitudes por hora
- **Ventana**: 1 hora
- **Por**: client_id

#### Implementación
```python
result = rate_limiter.check_pairing_request(client_id)
if not result.allowed:
    # Rechazar solicitud de pairing
```

### Conexiones

#### Límite
- **Máximo**: 3 conexiones por dispositivo
- **Ventana**: Continuo
- **Por**: device_id

#### Implementación
```python
result = rate_limiter.check_connection(client_id)
if not result.allowed:
    # Rechazar conexión
```

### Mensajes

#### Límite
- **Máximo**: 100 mensajes por segundo
- **Ventana**: 1 segundo
- **Por**: client_id

#### Implementación
```python
result = rate_limiter.check_message(client_id)
if not result.allowed:
    # Rechazar mensaje
```

### Paquetes de Audio

#### Límite
- **Máximo**: 50 paquetes por segundo
- **Ventana**: 1 segundo
- **Por**: client_id

#### Implementación
```python
result = rate_limiter.check_audio_packet(client_id)
if not result.allowed:
    # Rechazar paquete de audio
```

### Creación de Sesiones

#### Límite
- **Máximo**: 10 sesiones por minuto
- **Ventana**: 1 minuto
- **Por**: client_id

#### Implementación
```python
result = rate_limiter.check_session_creation(client_id)
if not result.allowed:
    # Rechazar creación de sesión
```

### Reconexiones

#### Límite
- **Máximo**: 5 reconexiones por minuto
- **Ventana**: 1 minuto
- **Por**: client_id

#### Implementación
```python
result = rate_limiter.check_connection(client_id)
if not result.allowed:
    # Rechazar reconexión
```

## Protección contra Abuso

### Fuerza Bruta

#### Límite
- **Máximo**: 5 intentos en 5 minutos
- **Ventana**: 5 minutos
- **Por**: client_id

#### Implementación
```python
result = rate_limiter.check_brute_force(client_id)
if not result.allowed:
    # Bloquear temporalmente
```

### Flood

#### Límite
- **Máximo**: 1000 mensajes en 1 minuto
- **Ventana**: 1 minuto
- **Por**: client_id

#### Implementación
```python
result = rate_limiter.check_flood(client_id)
if not result.allowed:
    # Desconectar cliente
```

### Paquetes Excesivos

#### Límite
- **Máximo**: 1 MB por paquete
- **Acción**: Rechazo del paquete

#### Implementación
```python
result = rate_limiter.check_packet_size(size_bytes)
if not result.allowed:
    # Rechazar paquete
```

### Conexiones Globales

#### Límite
- **Máximo**: 100 conexiones totales
- **Acción**: Rechazo de nueva conexión

#### Implementación
```python
result = rate_limiter.check_global_connections(current_count)
if not result.allowed:
    # Rechazar conexión
```

### Sesiones Globales

#### Límite
- **Máximo**: 50 sesiones totales
- **Acción**: Rechazo de nueva sesión

#### Implementación
```python
result = rate_limiter.check_global_sessions(current_count)
if not result.allowed:
    # Rechazar sesión
```

## Resultados de Rate Limiting

### RateLimitResult

```python
@dataclass
class RateLimitResult:
    allowed: bool
    remaining: int
    reset_time: float
    reason: str | None = None
```

#### Campos
- **allowed**: Si la operación está permitida
- **remaining**: Intentos restantes en la ventana
- **reset_time**: Timestamp de reinicio de la ventana
- **reason**: Razón del rechazo (si aplica)

## Estadísticas

### get_stats()

```python
stats = rate_limiter.get_stats()
```

#### Estadísticas Disponibles
- **total_attempts**: Total de intentos registrados
- **total_connections**: Total de conexiones registradas
- **total_sessions**: Total de sesiones registradas
- **total_messages**: Total de mensajes registrados
- **total_audio_packets**: Total de paquetes de audio registrados
- **brute_force_attempts**: Total de intentos de fuerza bruta
- **flood_attempts**: Total de intentos de flood

## Reset de Límites

### reset_client()

```python
rate_limiter.reset_client(client_id)
```

#### Efectos
- Elimina todos los límites para un cliente
- Limpia todas las estructuras de datos
- Permite nuevo ciclo de rate limiting

## Integración con WebSocket

### Autenticación

```python
# Verificar rate limiting de autenticación
rate_result = rate_limiter.check_auth_attempt(client_id)
if not rate_result.allowed:
    await websocket.send_text(json.dumps({
        "type": "error",
        "error": f"Rate limit exceeded: {rate_result.reason}"
    }))
    return False

# Verificar protección contra fuerza bruta
brute_result = rate_limiter.check_brute_force(client_id)
if not brute_result.allowed:
    await websocket.send_text(json.dumps({
        "type": "error",
        "error": f"Brute force protection: {brute_result.reason}"
    }))
    return False
```

### Mensajes

```python
# Verificar rate limiting de mensajes
rate_result = rate_limiter.check_message(client_id)
if not rate_result.allowed:
    await websocket.send_text(json.dumps({
        "type": "error",
        "error": f"Rate limit exceeded: {rate_result.reason}"
    }))
    break

# Verificar flood
flood_result = rate_limiter.check_flood(client_id)
if not flood_result.allowed:
    await websocket.send_text(json.dumps({
        "type": "error",
        "error": f"Flood protection: {flood_result.reason}"
    }))
    break
```

### Audio

```python
# Verificar rate limiting de audio
audio_rate = rate_limiter.check_audio_packet(client_id)
if not audio_rate.allowed:
    await websocket.send_text(json.dumps({
        "type": "error",
        "error": f"Audio rate limit exceeded: {audio_rate.reason}"
    }))
    return

# Verificar tamaño de paquete
size_result = rate_limiter.check_packet_size(len(audio_bytes))
if not size_result.allowed:
    await websocket.send_text(json.dumps({
        "type": "error",
        "error": f"Packet too large: {size_result.reason}"
    }))
    return
```

## Pruebas de Rate Limiting

### Tests Automatizados

- **36 tests** en `tests/test_secure_websocket.py`
- Cobertura de todos los tipos de rate limiting

### Escenarios Probados

#### Autenticación
- ✅ Límite de 5 intentos por minuto
- ✅ Rechazo al exceder límite
- ✅ Protección contra fuerza bruta

#### Pairing
- ✅ Límite de 10 solicitudes por hora
- ✅ Rechazo al exceder límite

#### Mensajes
- ✅ Límite de 100 mensajes por segundo
- ✅ Rechazo al exceder límite
- ✅ Protección contra flood

#### Audio
- ✅ Límite de 50 paquetes por segundo
- ✅ Rechazo al exceder límite
- ✅ Límite de tamaño de paquete

#### Sesiones
- ✅ Límite de 10 sesiones por minuto
- ✅ Rechazo al exceder límite

#### Reconexiones
- ✅ Límite de 5 reconexiones por minuto
- ✅ Rechazo al exceder límite

## Consideraciones de Seguridad

### No Interrumpir Conversaciones Normales

- Los límites están configurados para no afectar conversaciones normales
- Los límites son por cliente, no globales
- Los límites se resetean automáticamente

### Protección contra Abuso

- Límites estrictos para operaciones sensibles
- Protección contra fuerza bruta
- Protección contra flood
- Límites de tamaño de paquete

### Monitoreo

- Estadísticas de uso disponibles
- Detección de patrones de abuso
- Alertas de límites excedidos

## Próximos Pasos

1. **Implementar Límites por IP**: Límites adicionales por dirección IP
2. **Implementar Límites por Origen**: Límites por origen de conexión
3. **Implementar Alertas**: Notificaciones de abuso detectado
4. **Implementar Dashboard**: Panel de monitoreo de rate limiting
5. **Implementar Ajuste Dinámico**: Ajuste automático de límites según carga
