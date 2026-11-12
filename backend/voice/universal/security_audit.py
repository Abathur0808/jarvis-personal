"""Auditoría de seguridad para JARVIS.

Implementa registro de eventos de seguridad sin información sensible.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable

from backend.voice.universal.persistence import SecurityPersistence


class SecurityEventType(Enum):
    """Tipos de eventos de seguridad."""
    PAIRING_REQUESTED = "pairing_requested"
    PAIRING_AUTHORIZED = "pairing_authorized"
    PAIRING_REJECTED = "pairing_rejected"
    DEVICE_LINKED = "device_linked"
    DEVICE_REVOKED = "device_revoked"
    AUTH_SUCCESS = "auth_success"
    AUTH_FAILED = "auth_failed"
    TOKEN_REFRESHED = "token_refreshed"
    RATE_LIMIT_EXCEEDED = "rate_limit_exceeded"
    PERMISSION_CHANGED = "permission_changed"
    SESSION_CREATED = "session_created"
    SESSION_ENDED = "session_ended"
    CONNECTION_REJECTED = "connection_rejected"
    ORIGIN_REJECTED = "origin_rejected"
    TLS_ERROR = "tls_error"
    SUSPICIOUS_ACTIVITY = "suspicious_activity"


@dataclass
class SecurityEvent:
    """Evento de seguridad."""
    
    # Identificación
    event_id: str
    event_type: SecurityEventType
    timestamp: float = field(default_factory=time.time)
    
    # Contexto
    device_id: str | None = None
    client_id: str | None = None
    session_id: str | None = None
    
    # Detalles (sin información sensible)
    details: dict[str, Any] = field(default_factory=dict)
    
    # Red
    ip_address: str | None = None
    user_agent: str | None = None
    origin: str | None = None
    
    # Resultado
    success: bool = True
    error_message: str | None = None
    
    def to_dict(self) -> dict[str, Any]:
        """Convierte a diccionario para serialización."""
        return {
            "event_id": self.event_id,
            "event_type": self.event_type.value,
            "timestamp": self.timestamp,
            "device_id": self.device_id,
            "client_id": self.client_id,
            "session_id": self.session_id,
            "details": self.details,
            "ip_address": self.ip_address,
            "user_agent": self.user_agent,
            "origin": self.origin,
            "success": self.success,
            "error_message": self.error_message,
        }


@dataclass
class AuditConfig:
    """Configuración de auditoría."""
    
    # Persistencia
    enable_persistence: bool = True
    db_path: str = "jarvis_audit.db"
    
    # Retención
    retention_days: int = 90
    max_events: int = 10000
    
    # Filtros
    log_successful_auth: bool = True
    log_failed_auth: bool = True
    log_rate_limits: bool = True
    log_permission_changes: bool = True
    log_session_events: bool = True
    log_connection_events: bool = True
    
    # Privacidad
    log_ip_address: bool = True
    log_user_agent: bool = True
    log_origin: bool = True
    
    # Rotación
    enable_rotation: bool = True
    rotation_interval_hours: int = 24
    max_log_files: int = 7


class SecurityAuditor:
    """Auditor de seguridad."""
    
    def __init__(
        self, 
        config: AuditConfig | None = None,
        persistence: SecurityPersistence | None = None,
    ) -> None:
        self._config = config or AuditConfig()
        self._persistence = persistence
        self._events: list[SecurityEvent] = []
        self._callbacks: list[Callable[[SecurityEvent], None]] = []
        self._initialized = False
    
    def initialize(self) -> None:
        """Inicializa el auditor."""
        if self._initialized:
            return
        
        # Inicializar persistencia si está habilitada
        if self._config.enable_persistence and self._persistence is None:
            from backend.voice.universal.persistence import PersistenceConfig
            self._persistence = SecurityPersistence(PersistenceConfig(db_path=self._config.db_path))
            self._persistence.initialize()
        
        self._initialized = True
    
    def log_event(
        self,
        event_type: SecurityEventType,
        device_id: str | None = None,
        client_id: str | None = None,
        session_id: str | None = None,
        details: dict[str, Any] | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
        origin: str | None = None,
        success: bool = True,
        error_message: str | None = None,
    ) -> SecurityEvent:
        """Registra un evento de seguridad."""
        # Filtrar eventos según configuración
        if not self._should_log_event(event_type, success):
            return None
        
        # Crear evento
        event = SecurityEvent(
            event_id=self._generate_event_id(),
            event_type=event_type,
            device_id=device_id,
            client_id=client_id,
            session_id=session_id,
            details=details or {},
            ip_address=ip_address if self._config.log_ip_address else None,
            user_agent=user_agent if self._config.log_user_agent else None,
            origin=origin if self._config.log_origin else None,
            success=success,
            error_message=error_message,
        )
        
        # Añadir a memoria
        self._events.append(event)
        
        # Limitar eventos en memoria
        if len(self._events) > self._config.max_events:
            self._events = self._events[-self._config.max_events:]
        
        # Persistir si está habilitado
        if self._config.enable_persistence and self._persistence:
            try:
                self._persistence.log_audit_event(
                    event_type=event.event_type.value,
                    device_id=event.device_id,
                    client_id=event.client_id,
                    session_id=event.session_id,
                    details=event.details,
                    ip_address=event.ip_address,
                    user_agent=event.user_agent,
                )
            except Exception:
                pass  # No fallar por errores de persistencia
        
        # Notificar callbacks
        for callback in self._callbacks:
            try:
                callback(event)
            except Exception:
                pass
        
        return event
    
    def _should_log_event(self, event_type: SecurityEventType, success: bool) -> bool:
        """Verifica si un evento debe ser registrado."""
        # Eventos de autenticación
        if event_type == SecurityEventType.AUTH_SUCCESS and not self._config.log_successful_auth:
            return False
        if event_type == SecurityEventType.AUTH_FAILED and not self._config.log_failed_auth:
            return False
        
        # Eventos de rate limiting
        if event_type == SecurityEventType.RATE_LIMIT_EXCEEDED and not self._config.log_rate_limits:
            return False
        
        # Eventos de permisos
        if event_type == SecurityEventType.PERMISSION_CHANGED and not self._config.log_permission_changes:
            return False
        
        # Eventos de sesión
        if event_type in [SecurityEventType.SESSION_CREATED, SecurityEventType.SESSION_ENDED] and not self._config.log_session_events:
            return False
        
        # Eventos de conexión
        if event_type in [SecurityEventType.CONNECTION_REJECTED, SecurityEventType.ORIGIN_REJECTED] and not self._config.log_connection_events:
            return False
        
        return True
    
    def _generate_event_id(self) -> str:
        """Genera un ID único para el evento."""
        import uuid
        return str(uuid.uuid4())
    
    def get_events(
        self,
        limit: int = 100,
        offset: int = 0,
        event_type: SecurityEventType | None = None,
        device_id: str | None = None,
        client_id: str | None = None,
        success: bool | None = None,
    ) -> list[SecurityEvent]:
        """Obtiene eventos de seguridad."""
        # Si hay persistencia, usarla
        if self._config.enable_persistence and self._persistence:
            try:
                events = self._persistence.get_audit_log(
                    limit=limit,
                    offset=offset,
                    event_type=event_type.value if event_type else None,
                    device_id=device_id,
                    client_id=client_id,
                )
                return [self._dict_to_event(e) for e in events]
            except Exception:
                pass
        
        # Fallback a memoria
        filtered = self._events
        
        if event_type:
            filtered = [e for e in filtered if e.event_type == event_type]
        
        if device_id:
            filtered = [e for e in filtered if e.device_id == device_id]
        
        if client_id:
            filtered = [e for e in filtered if e.client_id == client_id]
        
        if success is not None:
            filtered = [e for e in filtered if e.success == success]
        
        return filtered[offset:offset + limit]
    
    def _dict_to_event(self, data: dict[str, Any]) -> SecurityEvent:
        """Convierte un diccionario a SecurityEvent."""
        return SecurityEvent(
            event_id=data.get("event_id", ""),
            event_type=SecurityEventType(data.get("event_type", "unknown")),
            timestamp=data.get("timestamp", time.time()),
            device_id=data.get("device_id"),
            client_id=data.get("client_id"),
            session_id=data.get("session_id"),
            details=data.get("details", {}),
            ip_address=data.get("ip_address"),
            user_agent=data.get("user_agent"),
            origin=data.get("origin"),
            success=data.get("success", True),
            error_message=data.get("error_message"),
        )
    
    def get_event_stats(self) -> dict[str, Any]:
        """Obtiene estadísticas de eventos."""
        stats = {
            "total_events": len(self._events),
            "by_type": {},
            "by_success": {"success": 0, "failed": 0},
            "recent_events": [],
        }
        
        for event in self._events:
            # Por tipo
            event_type = event.event_type.value
            stats["by_type"][event_type] = stats["by_type"].get(event_type, 0) + 1
            
            # Por éxito
            if event.success:
                stats["by_success"]["success"] += 1
            else:
                stats["by_success"]["failed"] += 1
        
        # Eventos recientes
        stats["recent_events"] = [e.to_dict() for e in self._events[-10:]]
        
        return stats
    
    def cleanup_old_events(self, retention_days: int | None = None) -> int:
        """Limpia eventos antiguos."""
        if retention_days is None:
            retention_days = self._config.retention_days
        
        cutoff_time = time.time() - (retention_days * 24 * 3600)
        
        # Limpiar de memoria
        before_count = len(self._events)
        self._events = [e for e in self._events if e.timestamp > cutoff_time]
        deleted = before_count - len(self._events)
        
        # Limpiar de persistencia
        if self._config.enable_persistence and self._persistence:
            try:
                deleted += self._persistence.cleanup_old_audit_logs(retention_days)
            except Exception:
                pass
        
        return deleted
    
    def add_callback(self, callback: Callable[[SecurityEvent], None]) -> None:
        """Añade un callback para eventos de seguridad."""
        self._callbacks.append(callback)
    
    def remove_callback(self, callback: Callable[[SecurityEvent], None]) -> None:
        """Elimina un callback."""
        if callback in self._callbacks:
            self._callbacks.remove(callback)
    
    def close(self) -> None:
        """Cierra el auditor."""
        if self._persistence:
            self._persistence.close()
        self._initialized = False
    
    def __enter__(self) -> "SecurityAuditor":
        """Context manager entry."""
        self.initialize()
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        """Context manager exit."""
        self.close()
