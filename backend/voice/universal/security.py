"""Sistema de seguridad para acceso remoto a JARVIS.

Implementa vinculación de dispositivos, autenticación, autorización,
rate limiting y protección contra abuso.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable

import numpy as np


class DeviceStatus(Enum):
    """Estados de un dispositivo vinculado."""
    PENDING = "pending"
    AUTHORIZED = "authorized"
    REVOKED = "revoked"
    EXPIRED = "expired"


class PermissionLevel(Enum):
    """Niveles de permisos para dispositivos."""
    CONVERSATIONAL = "conversational"  # Solo conversación
    AUDIO_SEND = "audio_send"  # Enviar audio
    AUDIO_RECEIVE = "audio_receive"  # Recibir audio
    MEMORY_ACCESS = "memory_access"  # Acceso a memoria
    NOTES_ACCESS = "notes_access"  # Acceso a notas
    FILES_ACCESS = "files_access"  # Acceso a archivos
    PC_CONTROL = "pc_control"  # Control del PC
    ACTIONS_EXECUTE = "actions_execute"  # Ejecución de acciones
    ADMIN_ACCESS = "admin_access"  # Acceso administrativo


@dataclass
class DeviceProfile:
    """Perfil de un dispositivo vinculado."""
    
    # Identificación
    device_id: str
    client_id: str
    client_type: str  # ios, android, windows, web, desktop
    device_name: str
    device_info: dict[str, Any] = field(default_factory=dict)
    
    # Estado
    status: DeviceStatus = DeviceStatus.PENDING
    created_at: float = field(default_factory=time.time)
    authorized_at: float | None = None
    last_connected: float | None = None
    revoked_at: float | None = None
    expires_at: float | None = None
    
    # Permisos
    permissions: set[PermissionLevel] = field(default_factory=set)
    
    # Tokens
    access_token: str | None = None
    refresh_token: str | None = None
    access_token_expires_at: float | None = None
    refresh_token_expires_at: float | None = None
    
    # Estadísticas
    connection_count: int = 0
    last_ip: str | None = None
    last_user_agent: str | None = None
    
    def to_dict(self) -> dict[str, Any]:
        """Convierte a diccionario para serialización."""
        return {
            "device_id": self.device_id,
            "client_id": self.client_id,
            "client_type": self.client_type,
            "device_name": self.device_name,
            "device_info": self.device_info,
            "status": self.status.value,
            "created_at": self.created_at,
            "authorized_at": self.authorized_at,
            "last_connected": self.last_connected,
            "revoked_at": self.revoked_at,
            "expires_at": self.expires_at,
            "permissions": [p.value for p in self.permissions],
            "connection_count": self.connection_count,
            "last_ip": self.last_ip,
            "last_user_agent": self.last_user_agent,
        }


@dataclass
class PairingRequest:
    """Solicitud de vinculación de dispositivo."""
    
    # Identificación
    request_id: str
    client_id: str
    client_type: str
    device_name: str
    device_info: dict[str, Any] = field(default_factory=dict)
    
    # Estado
    status: DeviceStatus = DeviceStatus.PENDING
    created_at: float = field(default_factory=time.time)
    expires_at: float = field(default_factory=lambda: time.time() + 300)  # 5 minutos
    authorized_at: float | None = None
    rejected_at: float | None = None
    
    # Token de vinculación
    pairing_token: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    
    def to_dict(self) -> dict[str, Any]:
        """Convierte a diccionario para serialización."""
        return {
            "request_id": self.request_id,
            "client_id": self.client_id,
            "client_type": self.client_type,
            "device_name": self.device_name,
            "device_info": self.device_info,
            "status": self.status.value,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "authorized_at": self.authorized_at,
            "rejected_at": self.rejected_at,
        }


@dataclass
class SecurityConfig:
    """Configuración de seguridad."""
    
    # Tokens
    access_token_expiry_s: float = 3600  # 1 hora
    refresh_token_expiry_s: float = 86400  # 24 horas
    pairing_token_expiry_s: float = 300  # 5 minutos
    
    # Rate limiting
    max_auth_attempts_per_minute: int = 5
    max_pairing_requests_per_hour: int = 10
    max_connections_per_device: int = 3
    max_messages_per_second: int = 100
    max_packet_size_bytes: int = 1024 * 1024  # 1 MB
    max_audio_packets_per_second: int = 50
    max_session_creations_per_minute: int = 10
    max_reconnections_per_minute: int = 5
    
    # Protección contra abuso
    brute_force_threshold: int = 5
    brute_force_window_s: float = 300  # 5 minutos
    flood_threshold: int = 1000
    flood_window_s: float = 60  # 1 minuto
    
    # Permisos por defecto
    default_permissions: set[PermissionLevel] = field(default_factory=lambda: {
        PermissionLevel.CONVERSATIONAL,
        PermissionLevel.AUDIO_SEND,
        PermissionLevel.AUDIO_RECEIVE,
    })
    
    # Seguridad del transporte
    require_tls: bool = False  # Cambiar a True en producción
    allowed_origins: list[str] = field(default_factory=lambda: ["*"])
    max_message_size_bytes: int = 1024 * 1024  # 1 MB
    heartbeat_interval_s: float = 30.0
    connection_timeout_s: float = 300.0  # 5 minutos
    
    # Privacidad
    log_audio_content: bool = False
    log_tokens: bool = False
    log_secrets: bool = False


class DevicePairingManager:
    """Gestor de vinculación de dispositivos."""
    
    def __init__(self, config: SecurityConfig | None = None) -> None:
        self._config = config or SecurityConfig()
        self._devices: dict[str, DeviceProfile] = {}
        self._pairing_requests: dict[str, PairingRequest] = {}
        self._auth_attempts: dict[str, list[float]] = {}  # client_id -> [timestamps]
        self._pairing_attempts: dict[str, list[float]] = {}  # client_id -> [timestamps]
        self._connection_attempts: dict[str, list[float]] = {}  # client_id -> [timestamps]
        
        # Callbacks
        self._device_authorized_callback: Callable[[DeviceProfile], None] | None = None
        self._device_revoked_callback: Callable[[DeviceProfile], None] | None = None
        self._pairing_requested_callback: Callable[[PairingRequest], None] | None = None
        self._pairing_approved_callback: Callable[[PairingRequest, DeviceProfile], None] | None = None
        self._pairing_rejected_callback: Callable[[PairingRequest], None] | None = None
        self._device_persisted_callback: Callable[[DeviceProfile], None] | None = None
    
    def create_pairing_request(
        self, 
        client_id: str, 
        client_type: str, 
        device_name: str,
        device_info: dict[str, Any] | None = None
    ) -> PairingRequest:
        """Crea una solicitud de vinculación."""
        # Verificar rate limiting
        if not self._check_pairing_rate_limit(client_id):
            raise Exception("Rate limit exceeded for pairing requests")
        
        # Crear solicitud
        request_id = str(uuid.uuid4())
        request = PairingRequest(
            request_id=request_id,
            client_id=client_id,
            client_type=client_type,
            device_name=device_name,
            device_info=device_info or {},
        )
        
        self._pairing_requests[request_id] = request
        
        # Notificar callback
        if self._pairing_requested_callback:
            try:
                self._pairing_requested_callback(request)
            except Exception:
                pass
        
        return request
    
    def authorize_pairing_request(
        self, 
        request_id: str, 
        permissions: set[PermissionLevel] | None = None
    ) -> DeviceProfile:
        """Autoriza una solicitud de vinculación."""
        if request_id not in self._pairing_requests:
            raise Exception("Pairing request not found")
        
        request = self._pairing_requests[request_id]
        
        # Verificar expiración
        if time.time() > request.expires_at:
            request.status = DeviceStatus.EXPIRED
            raise Exception("Pairing request expired")
        
        # Crear perfil de dispositivo
        device_id = str(uuid.uuid4())
        device = DeviceProfile(
            device_id=device_id,
            client_id=request.client_id,
            client_type=request.client_type,
            device_name=request.device_name,
            device_info=request.device_info,
            status=DeviceStatus.AUTHORIZED,
            authorized_at=time.time(),
            permissions=permissions.copy() if permissions else self._config.default_permissions.copy(),
        )
        
        # Generar tokens
        device.access_token = self._generate_token()
        device.refresh_token = self._generate_token()
        device.access_token_expires_at = time.time() + self._config.access_token_expiry_s
        device.refresh_token_expires_at = time.time() + self._config.refresh_token_expiry_s
        
        # Guardar dispositivo
        self._devices[device_id] = device
        
        # Actualizar solicitud
        request.status = DeviceStatus.AUTHORIZED
        request.authorized_at = time.time()
        
        # Notificar callbacks
        if self._device_authorized_callback:
            try:
                self._device_authorized_callback(device)
            except Exception:
                pass
        
        if self._pairing_approved_callback:
            try:
                self._pairing_approved_callback(request, device)
            except Exception:
                pass
        
        # Notificar callback de persistencia
        if self._device_persisted_callback:
            try:
                self._device_persisted_callback(device)
            except Exception:
                pass
        
        return device
    
    def reject_pairing_request(self, request_id: str) -> None:
        """Rechaza una solicitud de vinculación."""
        if request_id not in self._pairing_requests:
            raise Exception("Pairing request not found")
        
        request = self._pairing_requests[request_id]
        request.status = DeviceStatus.REVOKED
        request.rejected_at = time.time()
        
        # Notificar callback
        if self._pairing_rejected_callback:
            try:
                self._pairing_rejected_callback(request)
            except Exception:
                pass
    
    def revoke_device(self, device_id: str) -> None:
        """Revoca un dispositivo."""
        if device_id not in self._devices:
            raise Exception("Device not found")
        
        device = self._devices[device_id]
        device.status = DeviceStatus.REVOKED
        device.revoked_at = time.time()
        
        # Invalidar tokens
        device.access_token = None
        device.refresh_token = None
        device.access_token_expires_at = None
        device.refresh_token_expires_at = None
        
        # Notificar callback
        if self._device_revoked_callback:
            try:
                self._device_revoked_callback(device)
            except Exception:
                pass
    
    def get_device(self, device_id: str) -> DeviceProfile | None:
        """Obtiene un dispositivo por ID."""
        return self._devices.get(device_id)
    
    def get_device_by_client_id(self, client_id: str) -> DeviceProfile | None:
        """Obtiene un dispositivo por client_id."""
        for device in self._devices.values():
            if device.client_id == client_id:
                return device
        return None
    
    def list_devices(self) -> list[DeviceProfile]:
        """Lista todos los dispositivos."""
        return list(self._devices.values())
    
    def list_authorized_devices(self) -> list[DeviceProfile]:
        """Lista dispositivos autorizados."""
        return [d for d in self._devices.values() if d.status == DeviceStatus.AUTHORIZED]
    
    def list_pending_pairing_requests(self) -> list[PairingRequest]:
        """Lista solicitudes de vinculación pendientes."""
        return [r for r in self._pairing_requests.values() if r.status == DeviceStatus.PENDING]
    
    def validate_access_token(self, token: str) -> DeviceProfile | None:
        """Valida un access token."""
        for device in self._devices.values():
            if device.access_token == token:
                # Verificar expiración
                if device.access_token_expires_at and time.time() > device.access_token_expires_at:
                    return None
                # Verificar estado
                if device.status != DeviceStatus.AUTHORIZED:
                    return None
                return device
        return None
    
    def validate_refresh_token(self, token: str) -> DeviceProfile | None:
        """Valida un refresh token."""
        for device in self._devices.values():
            if device.refresh_token == token:
                # Verificar expiración
                if device.refresh_token_expires_at and time.time() > device.refresh_token_expires_at:
                    return None
                # Verificar estado
                if device.status != DeviceStatus.AUTHORIZED:
                    return None
                return device
        return None
    
    def refresh_access_token(self, refresh_token: str) -> tuple[str, float] | None:
        """Renueva un access token usando un refresh token."""
        device = self.validate_refresh_token(refresh_token)
        if not device:
            return None
        
        # Generar nuevo access token
        new_access_token = self._generate_token()
        device.access_token = new_access_token
        device.access_token_expires_at = time.time() + self._config.access_token_expiry_s
        
        return new_access_token, device.access_token_expires_at
    
    def check_permission(self, device_id: str, permission: PermissionLevel) -> bool:
        """Verifica si un dispositivo tiene un permiso."""
        device = self._devices.get(device_id)
        if not device:
            return False
        
        if device.status != DeviceStatus.AUTHORIZED:
            return False
        
        return permission in device.permissions
    
    def grant_permission(self, device_id: str, permission: PermissionLevel) -> None:
        """Otorga un permiso a un dispositivo."""
        device = self._devices.get(device_id)
        if not device:
            raise Exception("Device not found")
        
        device.permissions.add(permission)
    
    def revoke_permission(self, device_id: str, permission: PermissionLevel) -> None:
        """Revoca un permiso de un dispositivo."""
        device = self._devices.get(device_id)
        if not device:
            raise Exception("Device not found")
        
        device.permissions.discard(permission)
    
    def _generate_token(self) -> str:
        """Genera un token seguro."""
        return secrets.token_urlsafe(32)
    
    def _check_auth_rate_limit(self, client_id: str) -> bool:
        """Verifica rate limiting para autenticación."""
        now = time.time()
        window_start = now - 60  # 1 minuto
        
        if client_id not in self._auth_attempts:
            self._auth_attempts[client_id] = []
        
        # Limpiar intentos antiguos
        self._auth_attempts[client_id] = [
            t for t in self._auth_attempts[client_id] if t > window_start
        ]
        
        # Verificar límite
        if len(self._auth_attempts[client_id]) >= self._config.max_auth_attempts_per_minute:
            return False
        
        # Registrar intento
        self._auth_attempts[client_id].append(now)
        return True
    
    def _check_pairing_rate_limit(self, client_id: str) -> bool:
        """Verifica rate limiting para pairing."""
        now = time.time()
        window_start = now - 3600  # 1 hora
        
        if client_id not in self._pairing_attempts:
            self._pairing_attempts[client_id] = []
        
        # Limpiar intentos antiguos
        self._pairing_attempts[client_id] = [
            t for t in self._pairing_attempts[client_id] if t > window_start
        ]
        
        # Verificar límite
        if len(self._pairing_attempts[client_id]) >= self._config.max_pairing_requests_per_hour:
            return False
        
        # Registrar intento
        self._pairing_attempts[client_id].append(now)
        return True
    
    def _check_connection_rate_limit(self, client_id: str) -> bool:
        """Verifica rate limiting para conexiones."""
        now = time.time()
        window_start = now - 60  # 1 minuto
        
        if client_id not in self._connection_attempts:
            self._connection_attempts[client_id] = []
        
        # Limpiar intentos antiguos
        self._connection_attempts[client_id] = [
            t for t in self._connection_attempts[client_id] if t > window_start
        ]
        
        # Verificar límite
        if len(self._connection_attempts[client_id]) >= self._config.max_reconnections_per_minute:
            return False
        
        # Registrar intento
        self._connection_attempts[client_id].append(now)
        return True
    
    def set_device_authorized_callback(
        self, 
        callback: Callable[[DeviceProfile], None]
    ) -> None:
        """Establece callback para dispositivo autorizado."""
        self._device_authorized_callback = callback
    
    def set_device_revoked_callback(
        self, 
        callback: Callable[[DeviceProfile], None]
    ) -> None:
        """Establece callback para dispositivo revocado."""
        self._device_revoked_callback = callback
    
    def set_pairing_requested_callback(
        self, 
        callback: Callable[[PairingRequest], None]
    ) -> None:
        """Establece callback para solicitud de pairing."""
        self._pairing_requested_callback = callback
    
    def set_pairing_approved_callback(
        self, 
        callback: Callable[[PairingRequest, DeviceProfile], None]
    ) -> None:
        """Establece callback para pairing aprobado."""
        self._pairing_approved_callback = callback
    
    def set_pairing_rejected_callback(
        self, 
        callback: Callable[[PairingRequest], None]
    ) -> None:
        """Establece callback para pairing rechazado."""
        self._pairing_rejected_callback = callback
    
    def set_device_persisted_callback(
        self, 
        callback: Callable[[DeviceProfile], None]
    ) -> None:
        """Establece callback para dispositivo persistido."""
        self._device_persisted_callback = callback
    
    def cleanup_expired_requests(self) -> None:
        """Limpia solicitudes de pairing expiradas."""
        now = time.time()
        expired = [
            rid for rid, req in self._pairing_requests.items()
            if req.status == DeviceStatus.PENDING and now > req.expires_at
        ]
        for rid in expired:
            self._pairing_requests[rid].status = DeviceStatus.EXPIRED
    
    def cleanup_expired_devices(self) -> None:
        """Limpia dispositivos expirados."""
        now = time.time()
        expired = [
            did for did, dev in self._devices.items()
            if dev.expires_at and now > dev.expires_at
        ]
        for did in expired:
            self._devices[did].status = DeviceStatus.EXPIRED
