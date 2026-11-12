"""Gestor de sesiones remotas para JARVIS.

Implementa gestión de sesiones remotas con aislamiento, recuperación y control.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable

import numpy as np

from backend.voice.universal import (
    RemoteAudioSession,
    RemoteConnectionState,
    RemoteClientType,
)


class SessionState(Enum):
    """Estados de una sesión remota."""
    ACTIVE = "active"
    PAUSED = "paused"
    DISCONNECTED = "disconnected"
    EXPIRED = "expired"
    ABANDONED = "abandoned"


@dataclass
class RemoteSession:
    """Sesión remota extendida."""
    
    # Identificación
    session_id: str
    client_id: str
    device_id: str
    client_type: RemoteClientType
    
    # Estado
    state: SessionState = SessionState.ACTIVE
    created_at: float = field(default_factory=time.time)
    last_activity: float = field(default_factory=time.time)
    expires_at: float | None = None
    
    # Configuración de audio
    sample_rate: int = 16000
    channels: int = 1
    format: str = "pcm_float32"
    codec: str = "raw_pcm"
    quality: str = "medium"
    
    # Buffering
    buffer_size: int = 1024
    max_buffer_size: int = 8192
    buffer_threshold: int = 512
    
    # Estadísticas
    packets_received: int = 0
    packets_sent: int = 0
    bytes_received: int = 0
    bytes_sent: int = 0
    last_packet_time: float | None = None
    
    # Contexto conversacional
    conversation_context: dict[str, Any] = field(default_factory=dict)
    user_preferences: dict[str, Any] = field(default_factory=dict)
    
    # Permisos
    permissions: set[str] = field(default_factory=set)
    
    # Reconexión
    reconnect_count: int = 0
    last_reconnect_time: float | None = None
    max_reconnect_attempts: int = 5
    
    def to_dict(self) -> dict[str, Any]:
        """Convierte a diccionario para serialización."""
        return {
            "session_id": self.session_id,
            "client_id": self.client_id,
            "device_id": self.device_id,
            "client_type": self.client_type.value,
            "state": self.state.value,
            "created_at": self.created_at,
            "last_activity": self.last_activity,
            "expires_at": self.expires_at,
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "format": self.format,
            "codec": self.codec,
            "quality": self.quality,
            "buffer_size": self.buffer_size,
            "max_buffer_size": self.max_buffer_size,
            "buffer_threshold": self.buffer_threshold,
            "packets_received": self.packets_received,
            "packets_sent": self.packets_sent,
            "bytes_received": self.bytes_received,
            "bytes_sent": self.bytes_sent,
            "last_packet_time": self.last_packet_time,
            "conversation_context": self.conversation_context,
            "user_preferences": self.user_preferences,
            "permissions": list(self.permissions),
            "reconnect_count": self.reconnect_count,
            "last_reconnect_time": self.last_reconnect_time,
            "max_reconnect_attempts": self.max_reconnect_attempts,
        }


@dataclass
class SessionConfig:
    """Configuración del gestor de sesiones."""
    
    # Timeouts
    session_timeout_s: float = 3600  # 1 hora
    idle_timeout_s: float = 300  # 5 minutos
    heartbeat_interval_s: float = 30.0
    
    # Límites
    max_sessions_per_device: int = 3
    max_sessions_per_client: int = 5
    max_total_sessions: int = 50
    
    # Reconexión
    max_reconnect_attempts: int = 5
    reconnect_backoff_s: float = 1.0
    reconnect_max_backoff_s: float = 30.0
    
    # Limpieza
    cleanup_interval_s: float = 60.0
    abandoned_session_timeout_s: float = 600  # 10 minutos


class RemoteSessionManager:
    """Gestor de sesiones remotas."""
    
    def __init__(self, config: SessionConfig | None = None) -> None:
        self._config = config or SessionConfig()
        self._sessions: dict[str, RemoteSession] = {}
        self._device_sessions: dict[str, set[str]] = {}  # device_id -> {session_ids}
        self._client_sessions: dict[str, set[str]] = {}  # client_id -> {session_ids}
        self._audio_buffers: dict[str, list[np.ndarray]] = {}
        
        # Callbacks
        self._session_created_callback: Callable[[RemoteSession], None] | None = None
        self._session_ended_callback: Callable[[str], None] | None = None
        self._session_reconnected_callback: Callable[[RemoteSession], None] | None = None
        self._session_abandoned_callback: Callable[[str], None] | None = None
        self._session_expired_callback: Callable[[str], None] | None = None
    
    def create_session(
        self, 
        client_id: str, 
        device_id: str, 
        client_type: RemoteClientType,
        permissions: set[str] | None = None
    ) -> RemoteSession:
        """Crea una nueva sesión remota."""
        # Verificar límites
        if not self._check_session_limits(client_id, device_id):
            raise Exception("Session limit exceeded")
        
        # Crear sesión
        session_id = str(uuid.uuid4())
        session = RemoteSession(
            session_id=session_id,
            client_id=client_id,
            device_id=device_id,
            client_type=client_type,
            permissions=permissions or set(),
        )
        
        # Guardar sesión
        self._sessions[session_id] = session
        self._audio_buffers[session_id] = []
        
        # Actualizar índices
        if device_id not in self._device_sessions:
            self._device_sessions[device_id] = set()
        self._device_sessions[device_id].add(session_id)
        
        if client_id not in self._client_sessions:
            self._client_sessions[client_id] = set()
        self._client_sessions[client_id].add(session_id)
        
        # Notificar callback
        if self._session_created_callback:
            try:
                self._session_created_callback(session)
            except Exception:
                pass
        
        return session
    
    def get_session(self, session_id: str) -> RemoteSession | None:
        """Obtiene una sesión por ID."""
        return self._sessions.get(session_id)
    
    def get_session_by_client(self, client_id: str) -> RemoteSession | None:
        """Obtiene la sesión activa de un cliente."""
        session_ids = self._client_sessions.get(client_id, set())
        for session_id in session_ids:
            session = self._sessions.get(session_id)
            if session and session.state == SessionState.ACTIVE:
                return session
        return None
    
    def get_session_by_device(self, device_id: str) -> RemoteSession | None:
        """Obtiene la sesión activa de un dispositivo."""
        session_ids = self._device_sessions.get(device_id, set())
        for session_id in session_ids:
            session = self._sessions.get(session_id)
            if session and session.state == SessionState.ACTIVE:
                return session
        return None
    
    def list_sessions(self) -> list[RemoteSession]:
        """Lista todas las sesiones."""
        return list(self._sessions.values())
    
    def list_active_sessions(self) -> list[RemoteSession]:
        """Lista sesiones activas."""
        return [s for s in self._sessions.values() if s.state == SessionState.ACTIVE]
    
    def list_device_sessions(self, device_id: str) -> list[RemoteSession]:
        """Lista sesiones de un dispositivo."""
        session_ids = self._device_sessions.get(device_id, set())
        return [self._sessions[sid] for sid in session_ids if sid in self._sessions]
    
    def list_client_sessions(self, client_id: str) -> list[RemoteSession]:
        """Lista sesiones de un cliente."""
        session_ids = self._client_sessions.get(client_id, set())
        return [self._sessions[sid] for sid in session_ids if sid in self._sessions]
    
    def end_session(self, session_id: str) -> None:
        """Termina una sesión."""
        if session_id not in self._sessions:
            return
        
        session = self._sessions[session_id]
        session.state = SessionState.DISCONNECTED
        
        # Limpiar buffers
        if session_id in self._audio_buffers:
            del self._audio_buffers[session_id]
        
        # Actualizar índices
        if session.device_id in self._device_sessions:
            self._device_sessions[session.device_id].discard(session_id)
        
        if session.client_id in self._client_sessions:
            self._client_sessions[session.client_id].discard(session_id)
        
        # Notificar callback
        if self._session_ended_callback:
            try:
                self._session_ended_callback(session_id)
            except Exception:
                pass
        
        # Eliminar sesión
        del self._sessions[session_id]
    
    def pause_session(self, session_id: str) -> None:
        """Pausa una sesión."""
        session = self._sessions.get(session_id)
        if session:
            session.state = SessionState.PAUSED
    
    def resume_session(self, session_id: str) -> None:
        """Reanuda una sesión."""
        session = self._sessions.get(session_id)
        if session:
            session.state = SessionState.ACTIVE
            session.last_activity = time.time()
    
    def reconnect_session(self, session_id: str) -> bool:
        """Reconecta una sesión."""
        session = self._sessions.get(session_id)
        if not session:
            return False
        
        # Verificar límite de reconexiones
        if session.reconnect_count >= session.max_reconnect_attempts:
            return False
        
        session.reconnect_count += 1
        session.last_reconnect_time = time.time()
        session.state = SessionState.ACTIVE
        session.last_activity = time.time()
        
        # Notificar callback
        if self._session_reconnected_callback:
            try:
                self._session_reconnected_callback(session)
            except Exception:
                pass
        
        return True
    
    def update_activity(self, session_id: str) -> None:
        """Actualiza la actividad de una sesión."""
        session = self._sessions.get(session_id)
        if session:
            session.last_activity = time.time()
    
    def add_audio_to_buffer(self, session_id: str, audio: np.ndarray) -> None:
        """Añade audio al buffer de una sesión."""
        if session_id in self._audio_buffers:
            self._audio_buffers[session_id].append(audio)
    
    def get_audio_from_buffer(self, session_id: str) -> np.ndarray | None:
        """Obtiene audio del buffer de una sesión."""
        if session_id not in self._audio_buffers:
            return None
        
        buffer = self._audio_buffers[session_id]
        if not buffer:
            return None
        
        return buffer.pop(0)
    
    def update_session_stats(
        self, 
        session_id: str, 
        packets_received: int = 0,
        packets_sent: int = 0,
        bytes_received: int = 0,
        bytes_sent: int = 0
    ) -> None:
        """Actualiza estadísticas de una sesión."""
        session = self._sessions.get(session_id)
        if session:
            session.packets_received += packets_received
            session.packets_sent += packets_sent
            session.bytes_received += bytes_received
            session.bytes_sent += bytes_sent
            session.last_packet_time = time.time()
            session.last_activity = time.time()
    
    def update_conversation_context(
        self, 
        session_id: str, 
        context: dict[str, Any]
    ) -> None:
        """Actualiza el contexto conversacional de una sesión."""
        session = self._sessions.get(session_id)
        if session:
            session.conversation_context.update(context)
    
    def get_conversation_context(self, session_id: str) -> dict[str, Any]:
        """Obtiene el contexto conversacional de una sesión."""
        session = self._sessions.get(session_id)
        return session.conversation_context if session else {}
    
    def update_user_preferences(
        self, 
        session_id: str, 
        preferences: dict[str, Any]
    ) -> None:
        """Actualiza las preferencias de usuario de una sesión."""
        session = self._sessions.get(session_id)
        if session:
            session.user_preferences.update(preferences)
    
    def get_user_preferences(self, session_id: str) -> dict[str, Any]:
        """Obtiene las preferencias de usuario de una sesión."""
        session = self._sessions.get(session_id)
        return session.user_preferences if session else {}
    
    def grant_permission(self, session_id: str, permission: str) -> None:
        """Otorga un permiso a una sesión."""
        session = self._sessions.get(session_id)
        if session:
            session.permissions.add(permission)
    
    def revoke_permission(self, session_id: str, permission: str) -> None:
        """Revoca un permiso de una sesión."""
        session = self._sessions.get(session_id)
        if session:
            session.permissions.discard(permission)
    
    def check_permission(self, session_id: str, permission: str) -> bool:
        """Verifica si una sesión tiene un permiso."""
        session = self._sessions.get(session_id)
        return session and permission in session.permissions
    
    def _check_session_limits(self, client_id: str, device_id: str) -> bool:
        """Verifica límites de sesiones."""
        # Verificar límite total
        if len(self._sessions) >= self._config.max_total_sessions:
            return False
        
        # Verificar límite por dispositivo
        device_sessions = self._device_sessions.get(device_id, set())
        active_device_sessions = [
            sid for sid in device_sessions
            if self._sessions.get(sid) and self._sessions[sid].state == SessionState.ACTIVE
        ]
        if len(active_device_sessions) >= self._config.max_sessions_per_device:
            return False
        
        # Verificar límite por cliente
        client_sessions = self._client_sessions.get(client_id, set())
        active_client_sessions = [
            sid for sid in client_sessions
            if self._sessions.get(sid) and self._sessions[sid].state == SessionState.ACTIVE
        ]
        if len(active_client_sessions) >= self._config.max_sessions_per_client:
            return False
        
        return True
    
    def cleanup_expired_sessions(self) -> None:
        """Limpia sesiones expiradas."""
        now = time.time()
        expired = []
        
        for session_id, session in self._sessions.items():
            # Verificar expiración por tiempo
            if session.expires_at and now > session.expires_at:
                expired.append(session_id)
                continue
            
            # Verificar timeout de inactividad
            if now - session.last_activity > self._config.idle_timeout_s:
                expired.append(session_id)
                continue
            
            # Verificar sesión abandonada
            if (session.state == SessionState.ACTIVE and 
                now - session.last_activity > self._config.abandoned_session_timeout_s):
                session.state = SessionState.ABANDONED
                if self._session_abandoned_callback:
                    try:
                        self._session_abandoned_callback(session_id)
                    except Exception:
                        pass
        
        for session_id in expired:
            self.end_session(session_id)
            if self._session_expired_callback:
                try:
                    self._session_expired_callback(session_id)
                except Exception:
                    pass
    
    def set_session_created_callback(
        self, 
        callback: Callable[[RemoteSession], None]
    ) -> None:
        """Establece callback para sesión creada."""
        self._session_created_callback = callback
    
    def set_session_ended_callback(
        self, 
        callback: Callable[[str], None]
    ) -> None:
        """Establece callback para sesión terminada."""
        self._session_ended_callback = callback
    
    def set_session_reconnected_callback(
        self, 
        callback: Callable[[RemoteSession], None]
    ) -> None:
        """Establece callback para sesión reconectada."""
        self._session_reconnected_callback = callback
    
    def set_session_abandoned_callback(
        self, 
        callback: Callable[[str], None]
    ) -> None:
        """Establece callback para sesión abandonada."""
        self._session_abandoned_callback = callback
    
    def set_session_expired_callback(
        self, 
        callback: Callable[[str], None]
    ) -> None:
        """Establece callback para sesión expirada."""
        self._session_expired_callback = callback
    
    def get_stats(self) -> dict[str, Any]:
        """Obtiene estadísticas del gestor de sesiones."""
        return {
            "total_sessions": len(self._sessions),
            "active_sessions": len(self.list_active_sessions()),
            "device_sessions": {k: len(v) for k, v in self._device_sessions.items()},
            "client_sessions": {k: len(v) for k, v in self._client_sessions.items()},
        }
