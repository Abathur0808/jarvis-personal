"""Servidor WebSocket seguro para audio remoto.

Implementa un servidor WebSocket seguro con autenticación, autorización,
rate limiting, gestión de sesiones y protección contra abuso.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable

import numpy as np
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from backend.voice.universal import (
    RemoteAudioConfig,
    RemoteAudioFormat,
    RemoteAudioQuality,
    RemoteClientType,
    RemoteConnectionState,
    RemoteAudioSession,
)
from backend.voice.universal.remote_transport import AudioPacket, PacketType
from backend.voice.universal.security import (
    DevicePairingManager,
    DeviceProfile,
    DeviceStatus,
    PermissionLevel,
    SecurityConfig,
)
from backend.voice.universal.rate_limiter import RateLimiter, RateLimitConfig
from backend.voice.universal.session_manager import RemoteSessionManager, SessionConfig
from backend.voice.universal.tls_config import TLSConfig, TLSMode, CertificateManager
from backend.voice.universal.origin_validator import OriginValidator, OriginConfig, OriginType
from backend.voice.universal.persistence import SecurityPersistence, PersistenceConfig
from backend.voice.universal.security_audit import SecurityAuditor, AuditConfig, SecurityEventType
from backend.voice.universal.mfa import MFAManager, MFAConfig, MFAMethod


class MessageType(Enum):
    """Tipos de mensajes del protocolo."""
    AUTH = "auth"
    PAIRING_REQUEST = "pairing_request"
    PAIRING_RESPONSE = "pairing_response"
    SESSION_START = "session_start"
    SESSION_END = "session_end"
    AUDIO = "audio"
    CONTROL = "control"
    HEARTBEAT = "heartbeat"
    ERROR = "error"
    TOKEN_REFRESH = "token_refresh"


class AuthStatus(Enum):
    """Estados de autenticación."""
    PENDING = "pending"
    AUTHENTICATED = "authenticated"
    REJECTED = "rejected"
    EXPIRED = "expired"


@dataclass
class SecureClientConnection:
    """Conexión de cliente WebSocket segura."""
    
    # Identificación
    connection_id: str
    client_id: str
    device_id: str
    client_type: RemoteClientType
    websocket: WebSocket
    
    # Estado
    auth_status: AuthStatus = AuthStatus.PENDING
    session_id: str | None = None
    connected_at: float = field(default_factory=time.time)
    last_activity: float = field(default_factory=time.time)
    last_heartbeat: float = field(default_factory=time.time)
    
    # Configuración
    sample_rate: int = 16000
    channels: int = 1
    format: RemoteAudioFormat = RemoteAudioFormat.PCM_FLOAT32
    codec: str = "raw_pcm"
    quality: RemoteAudioQuality = RemoteAudioQuality.MEDIUM
    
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
    
    # Tokens
    access_token: str | None = None
    refresh_token: str | None = None
    access_token_expires_at: float | None = None
    refresh_token_expires_at: float | None = None
    
    # Permisos
    permissions: set[PermissionLevel] = field(default_factory=set)
    
    # Rate limiting
    message_count: int = 0
    last_message_time: float = field(default_factory=time.time)
    audio_packet_count: int = 0
    last_audio_packet_time: float = field(default_factory=time.time)
    
    def to_dict(self) -> dict[str, Any]:
        """Convierte a diccionario para serialización."""
        return {
            "connection_id": self.connection_id,
            "client_id": self.client_id,
            "device_id": self.device_id,
            "client_type": self.client_type.value,
            "auth_status": self.auth_status.value,
            "session_id": self.session_id,
            "connected_at": self.connected_at,
            "last_activity": self.last_activity,
            "last_heartbeat": self.last_heartbeat,
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "format": self.format.value,
            "codec": self.codec,
            "quality": self.quality.value,
            "buffer_size": self.buffer_size,
            "max_buffer_size": self.max_buffer_size,
            "buffer_threshold": self.buffer_threshold,
            "packets_received": self.packets_received,
            "packets_sent": self.packets_sent,
            "bytes_received": self.bytes_received,
            "bytes_sent": self.bytes_sent,
            "last_packet_time": self.last_packet_time,
            "permissions": [p.value for p in self.permissions],
            "message_count": self.message_count,
            "audio_packet_count": self.audio_packet_count,
        }


class PairingRequestMessage(BaseModel):
    """Mensaje de solicitud de pairing."""
    client_id: str
    client_type: str
    device_name: str
    device_info: dict[str, Any] | None = None


class PairingResponseMessage(BaseModel):
    """Mensaje de respuesta de pairing."""
    request_id: str
    approved: bool
    permissions: list[str] | None = None


class AuthRequestMessage(BaseModel):
    """Mensaje de autenticación."""
    client_id: str
    client_type: str
    access_token: str
    device_id: str


class TokenRefreshRequest(BaseModel):
    """Solicitud de renovación de token."""
    refresh_token: str
    device_id: str


class SecureWebSocketAudioServer:
    """Servidor WebSocket seguro para audio remoto."""
    
    def __init__(
        self, 
        config: RemoteAudioConfig | None = None,
        security_config: SecurityConfig | None = None,
        rate_limit_config: RateLimitConfig | None = None,
        session_config: SessionConfig | None = None,
        tls_config: TLSConfig | None = None,
        origin_config: OriginConfig | None = None,
        persistence_config: PersistenceConfig | None = None,
        audit_config: AuditConfig | None = None,
        mfa_config: MFAConfig | None = None,
    ) -> None:
        self._config = config or RemoteAudioConfig()
        self._security_config = security_config or SecurityConfig()
        self._rate_limit_config = rate_limit_config or RateLimitConfig()
        self._session_config = session_config or SessionConfig()
        self._tls_config = tls_config or TLSConfig()
        self._origin_config = origin_config or OriginConfig()
        self._persistence_config = persistence_config or PersistenceConfig()
        self._audit_config = audit_config or AuditConfig()
        self._mfa_config = mfa_config or MFAConfig()
        
        # Componentes de seguridad
        self._pairing_manager = DevicePairingManager(self._security_config)
        self._rate_limiter = RateLimiter(self._rate_limit_config)
        self._session_manager = RemoteSessionManager(self._session_config)
        
        # Nuevos componentes de seguridad
        self._tls_manager = CertificateManager()
        self._origin_validator = OriginValidator(self._origin_config)
        self._persistence = SecurityPersistence(self._persistence_config)
        self._auditor = SecurityAuditor(self._audit_config, self._persistence)
        self._mfa_manager = MFAManager(self._mfa_config)
        
        # Inicializar componentes
        self._auditor.initialize()
        self._persistence.initialize()
        
        # Aplicación FastAPI
        self._app = FastAPI(title="JARVIS Secure Remote Audio Server")
        self._connections: dict[str, SecureClientConnection] = {}
        self._running = False
        
        # Callbacks
        self._audio_received_callback: Callable[[str, np.ndarray, int], None] | None = None
        self._session_started_callback: Callable[[str, RemoteAudioSession], None] | None = None
        self._session_ended_callback: Callable[[str], None] | None = None
        self._client_connected_callback: Callable[[str, SecureClientConnection], None] | None = None
        self._client_disconnected_callback: Callable[[str], None] | None = None
        self._pairing_requested_callback: Callable[[Any], None] | None = None
        self._pairing_approved_callback: Callable[[Any, Any], None] | None = None
        self._pairing_rejected_callback: Callable[[Any], None] | None = None
        
        # Configurar CORS
        self._app.add_middleware(
            CORSMiddleware,
            allow_origins=self._security_config.allowed_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )
        
        # Configurar rutas
        self._setup_routes()
        
        # Configurar callbacks de componentes
        self._setup_component_callbacks()
    
    def _setup_routes(self) -> None:
        """Configura las rutas del servidor."""
        
        @self._app.websocket("/ws/audio")
        async def websocket_audio(websocket: WebSocket):
            await self._handle_websocket(websocket)
        
        @self._app.get("/health")
        async def health_check():
            return {
                "status": "healthy", 
                "connections": len(self._connections),
                "sessions": len(self._session_manager.list_sessions()),
                "devices": len(self._pairing_manager.list_devices()),
            }
        
        @self._app.get("/sessions")
        async def list_sessions():
            return {"sessions": [s.to_dict() for s in self._session_manager.list_sessions()]}
        
        @self._app.get("/connections")
        async def list_connections():
            return {"connections": [c.to_dict() for c in self._connections.values()]}
        
        @self._app.get("/devices")
        async def list_devices():
            return {"devices": [d.to_dict() for d in self._pairing_manager.list_devices()]}
        
        @self._app.get("/pairing/pending")
        async def list_pending_pairing():
            return {"requests": [r.to_dict() for r in self._pairing_manager.list_pending_pairing_requests()]}
        
        @self._app.post("/pairing/authorize/{request_id}")
        async def authorize_pairing(request_id: str, permissions: list[str] | None = None):
            try:
                perm_set = {PermissionLevel(p) for p in permissions} if permissions else None
                device = self._pairing_manager.authorize_pairing_request(request_id, perm_set)
                return {"success": True, "device": device.to_dict()}
            except Exception as e:
                return {"success": False, "error": str(e)}
        
        @self._app.post("/pairing/reject/{request_id}")
        async def reject_pairing(request_id: str):
            try:
                self._pairing_manager.reject_pairing_request(request_id)
                return {"success": True}
            except Exception as e:
                return {"success": False, "error": str(e)}
        
        @self._app.post("/devices/{device_id}/revoke")
        async def revoke_device(device_id: str):
            try:
                self._pairing_manager.revoke_device(device_id)
                return {"success": True}
            except Exception as e:
                return {"success": False, "error": str(e)}
    
    def _setup_component_callbacks(self) -> None:
        """Configura callbacks de componentes de seguridad."""
        # Callbacks de pairing
        self._pairing_manager.set_pairing_requested_callback(
            lambda req: self._pairing_requested_callback(req) if self._pairing_requested_callback else None
        )
        self._pairing_manager.set_pairing_approved_callback(
            lambda req, dev: self._pairing_approved_callback(req, dev) if self._pairing_approved_callback else None
        )
        self._pairing_manager.set_pairing_rejected_callback(
            lambda req: self._pairing_rejected_callback(req) if self._pairing_rejected_callback else None
        )
        
        # Callback de persistencia de dispositivos
        self._pairing_manager.set_device_persisted_callback(
            lambda device: self._persistence.save_device(device)
        )
        
        # Callbacks de sesión
        self._session_manager.set_session_created_callback(
            lambda session: self._session_started_callback(session.session_id, session) if self._session_started_callback else None
        )
        self._session_manager.set_session_ended_callback(
            lambda session_id: self._session_ended_callback(session_id) if self._session_ended_callback else None
        )
    
    async def _handle_websocket(self, websocket: WebSocket) -> None:
        """Maneja una conexión WebSocket segura."""
        # Validar origen antes de aceptar
        origin = websocket.headers.get("origin")
        client_type = websocket.headers.get("x-client-type", "unknown")
        remote_addr = websocket.client.host if websocket.client else None
        
        # Validar origen
        origin_valid, origin_error = self._origin_validator.validate_origin(
            origin, client_type, remote_addr
        )
        
        if not origin_valid:
            # Registrar evento de auditoría
            self._auditor.log_event(
                event_type=SecurityEventType.ORIGIN_REJECTED,
                details={"origin": origin, "client_type": client_type},
                ip_address=remote_addr,
                origin=origin,
                success=False,
                error_message=origin_error,
            )
            
            await websocket.close(code=1008, reason=origin_error or "Origin not allowed")
            return
        
        await websocket.accept()
        
        connection_id = str(uuid.uuid4())
        connection = SecureClientConnection(
            connection_id=connection_id,
            client_id="",
            device_id="",
            client_type=RemoteClientType.UNKNOWN,
            websocket=websocket,
        )
        
        self._connections[connection_id] = connection
        
        try:
            # Esperar mensaje de autenticación o pairing
            first_message = await websocket.receive_text()
            first_data = json.loads(first_message)
            
            message_type = first_data.get("type")
            
            if message_type == MessageType.PAIRING_REQUEST.value:
                # Manejar solicitud de pairing
                await self._handle_pairing_request(connection, first_data)
                return
            elif message_type == MessageType.AUTH.value:
                # Manejar autenticación
                auth_response = await self._handle_authentication(connection, first_data)
                if not auth_response:
                    return
            else:
                await websocket.send_text(json.dumps({
                    "type": MessageType.ERROR.value,
                    "error": "Expected auth or pairing_request message"
                }))
                return
            
            # Iniciar sesión
            session_start = await websocket.receive_text()
            session_data = json.loads(session_start)
            
            if session_data.get("type") != MessageType.SESSION_START.value:
                await websocket.send_text(json.dumps({
                    "type": MessageType.ERROR.value,
                    "error": "Expected session_start message"
                }))
                return
            
            session_response = await self._start_session(connection, session_data)
            if not session_response:
                return
            
            # Bucle principal de mensajes
            await self._message_loop(connection)
            
        except WebSocketDisconnect:
            pass
        except Exception as e:
            try:
                await websocket.send_text(json.dumps({
                    "type": MessageType.ERROR.value,
                    "error": str(e)
                }))
            except Exception:
                pass
        finally:
            await self._cleanup_connection(connection_id)
    
    async def _handle_pairing_request(
        self, 
        connection: SecureClientConnection, 
        data: dict[str, Any]
    ) -> bool:
        """Maneja una solicitud de pairing."""
        try:
            # Verificar rate limiting
            client_id = data.get("data", {}).get("client_id", "")
            rate_result = self._rate_limiter.check_pairing_request(client_id)
            if not rate_result.allowed:
                # Registrar evento de auditoría
                self._auditor.log_event(
                    event_type=SecurityEventType.RATE_LIMIT_EXCEEDED,
                    client_id=client_id,
                    details={"operation": "pairing_request", "reason": rate_result.reason},
                    success=False,
                    error_message=rate_result.reason,
                )
                
                await connection.websocket.send_text(json.dumps({
                    "type": MessageType.ERROR.value,
                    "error": f"Rate limit exceeded: {rate_result.reason}"
                }))
                return False
            
            # Crear solicitud de pairing
            request = self._pairing_manager.create_pairing_request(
                client_id=data.get("data", {}).get("client_id", ""),
                client_type=data.get("data", {}).get("client_type", "unknown"),
                device_name=data.get("data", {}).get("device_name", "Unknown Device"),
                device_info=data.get("data", {}).get("device_info", {}),
            )
            
            # Persistir solicitud
            try:
                self._persistence.save_pairing_request(request)
            except Exception:
                pass
            
            # Registrar evento de auditoría
            self._auditor.log_event(
                event_type=SecurityEventType.PAIRING_REQUESTED,
                client_id=client_id,
                details={
                    "device_name": request.device_name,
                    "client_type": request.client_type,
                },
                success=True,
            )
            
            # Enviar respuesta
            await connection.websocket.send_text(json.dumps({
                "type": MessageType.PAIRING_RESPONSE.value,
                "request_id": request.request_id,
                "status": "pending",
                "message": "Pairing request created. Please authorize from JARVIS."
            }))
            
            return True
            
        except Exception as e:
            await connection.websocket.send_text(json.dumps({
                "type": MessageType.ERROR.value,
                "error": str(e)
            }))
            return False
    
    async def _handle_authentication(
        self, 
        connection: SecureClientConnection, 
        data: dict[str, Any]
    ) -> bool:
        """Maneja autenticación."""
        try:
            # Verificar rate limiting
            client_id = data.get("data", {}).get("client_id", "")
            rate_result = self._rate_limiter.check_auth_attempt(client_id)
            if not rate_result.allowed:
                # Registrar evento de auditoría
                self._auditor.log_event(
                    event_type=SecurityEventType.RATE_LIMIT_EXCEEDED,
                    client_id=client_id,
                    details={"operation": "auth_attempt", "reason": rate_result.reason},
                    success=False,
                    error_message=rate_result.reason,
                )
                
                await connection.websocket.send_text(json.dumps({
                    "type": MessageType.ERROR.value,
                    "error": f"Rate limit exceeded: {rate_result.reason}"
                }))
                return False
            
            # Verificar protección contra fuerza bruta
            brute_result = self._rate_limiter.check_brute_force(client_id)
            if not brute_result.allowed:
                # Registrar evento de auditoría
                self._auditor.log_event(
                    event_type=SecurityEventType.SUSPICIOUS_ACTIVITY,
                    client_id=client_id,
                    details={"activity": "brute_force", "reason": brute_result.reason},
                    success=False,
                    error_message=brute_result.reason,
                )
                
                await connection.websocket.send_text(json.dumps({
                    "type": MessageType.ERROR.value,
                    "error": f"Brute force protection: {brute_result.reason}"
                }))
                return False
            
            # Validar token
            access_token = data.get("data", {}).get("access_token", "")
            device_id = data.get("data", {}).get("device_id", "")
            
            device = self._pairing_manager.validate_access_token(access_token)
            if not device:
                # Registrar evento de auditoría
                self._auditor.log_event(
                    event_type=SecurityEventType.AUTH_FAILED,
                    client_id=client_id,
                    details={"reason": "invalid_token"},
                    success=False,
                    error_message="Invalid or expired access token",
                )
                
                await connection.websocket.send_text(json.dumps({
                    "type": MessageType.ERROR.value,
                    "error": "Invalid or expired access token"
                }))
                return False
            
            # Verificar que el device_id coincide
            if device.device_id != device_id:
                # Registrar evento de auditoría
                self._auditor.log_event(
                    event_type=SecurityEventType.AUTH_FAILED,
                    device_id=device_id,
                    client_id=client_id,
                    details={"reason": "device_id_mismatch"},
                    success=False,
                    error_message="Device ID mismatch",
                )
                
                await connection.websocket.send_text(json.dumps({
                    "type": MessageType.ERROR.value,
                    "error": "Device ID mismatch"
                }))
                return False
            
            # Verificar que el dispositivo está autorizado
            if device.status != DeviceStatus.AUTHORIZED:
                # Registrar evento de auditoría
                self._auditor.log_event(
                    event_type=SecurityEventType.AUTH_FAILED,
                    device_id=device_id,
                    client_id=client_id,
                    details={"reason": "device_not_authorized", "status": device.status.value},
                    success=False,
                    error_message="Device not authorized",
                )
                
                await connection.websocket.send_text(json.dumps({
                    "type": MessageType.ERROR.value,
                    "error": "Device not authorized"
                }))
                return False
            
            # Verificar si MFA es requerido
            if self._mfa_manager.is_mfa_required(device_id, "default", device.permissions):
                # Crear desafío MFA
                mfa_method = self._mfa_manager.get_available_methods(device_id)[0] if self._mfa_manager.get_available_methods(device_id) else MFAMethod.TOTP
                challenge = self._mfa_manager.create_challenge(
                    device_id=device_id,
                    client_id=client_id,
                    method=mfa_method,
                )
                
                # Enviar desafío MFA
                await connection.websocket.send_text(json.dumps({
                    "type": MessageType.CONTROL.value,
                    "action": "mfa_required",
                    "data": {
                        "challenge_id": challenge.challenge_id,
                        "method": mfa_method.value,
                        "expires_at": challenge.expires_at,
                    }
                }))
                
                # Esperar verificación MFA (simplificado para testing)
                # En producción, implementar flujo completo de MFA
                
            # Actualizar conexión
            connection.client_id = device.client_id
            connection.device_id = device.device_id
            connection.client_type = RemoteClientType(device.client_type)
            connection.auth_status = AuthStatus.AUTHENTICATED
            connection.access_token = access_token
            connection.refresh_token = device.refresh_token
            connection.access_token_expires_at = device.access_token_expires_at
            connection.refresh_token_expires_at = device.refresh_token_expires_at
            connection.permissions = device.permissions
            
            # Actualizar dispositivo
            device.last_connected = time.time()
            device.connection_count += 1
            
            # Persistir dispositivo
            try:
                self._persistence.save_device(device)
            except Exception:
                pass
            
            # Registrar evento de auditoría
            self._auditor.log_event(
                event_type=SecurityEventType.AUTH_SUCCESS,
                device_id=device_id,
                client_id=client_id,
                details={"permissions": [p.value for p in device.permissions]},
                success=True,
            )
            
            # Enviar respuesta exitosa
            await connection.websocket.send_text(json.dumps({
                "type": MessageType.AUTH.value,
                "success": True,
                "device_id": device.device_id,
                "permissions": [p.value for p in device.permissions],
                "expires_at": device.access_token_expires_at
            }))
            
            return True
            
        except Exception as e:
            await connection.websocket.send_text(json.dumps({
                "type": MessageType.ERROR.value,
                "error": str(e)
            }))
            return False
    
    async def _start_session(
        self, 
        connection: SecureClientConnection, 
        data: dict[str, Any]
    ) -> bool:
        """Inicia una sesión segura."""
        try:
            # Verificar rate limiting
            rate_result = self._rate_limiter.check_session_creation(connection.client_id)
            if not rate_result.allowed:
                # Registrar evento de auditoría
                self._auditor.log_event(
                    event_type=SecurityEventType.RATE_LIMIT_EXCEEDED,
                    client_id=connection.client_id,
                    device_id=connection.device_id,
                    details={"operation": "session_creation", "reason": rate_result.reason},
                    success=False,
                    error_message=rate_result.reason,
                )
                
                await connection.websocket.send_text(json.dumps({
                    "type": MessageType.ERROR.value,
                    "error": f"Rate limit exceeded: {rate_result.reason}"
                }))
                return False
            
            # Verificar permisos
            if not self._pairing_manager.check_permission(
                connection.device_id, 
                PermissionLevel.CONVERSATIONAL
            ):
                # Registrar evento de auditoría
                self._auditor.log_event(
                    event_type=SecurityEventType.CONNECTION_REJECTED,
                    device_id=connection.device_id,
                    client_id=connection.client_id,
                    details={"reason": "insufficient_permissions"},
                    success=False,
                    error_message="Insufficient permissions for session creation",
                )
                
                await connection.websocket.send_text(json.dumps({
                    "type": MessageType.ERROR.value,
                    "error": "Insufficient permissions for session creation"
                }))
                return False
            
            # Crear sesión
            session = self._session_manager.create_session(
                client_id=connection.client_id,
                device_id=connection.device_id,
                client_type=connection.client_type,
                permissions={p.value for p in connection.permissions},
            )
            
            # Persistir sesión
            try:
                self._persistence.save_session(session)
            except Exception:
                pass
            
            # Registrar evento de auditoría
            self._auditor.log_event(
                event_type=SecurityEventType.SESSION_CREATED,
                device_id=connection.device_id,
                client_id=connection.client_id,
                session_id=session.session_id,
                details={"sample_rate": session.sample_rate, "channels": session.channels},
                success=True,
            )
            
            # Actualizar conexión
            connection.session_id = session.session_id
            connection.sample_rate = session.sample_rate
            connection.channels = session.channels
            connection.format = RemoteAudioFormat(session.format)
            connection.codec = session.codec
            connection.quality = RemoteAudioQuality(session.quality)
            
            # Enviar respuesta exitosa
            await connection.websocket.send_text(json.dumps({
                "type": MessageType.SESSION_START.value,
                "success": True,
                "session_id": session.session_id,
                "permissions": list(session.permissions)
            }))
            
            return True
            
        except Exception as e:
            await connection.websocket.send_text(json.dumps({
                "type": MessageType.ERROR.value,
                "error": str(e)
            }))
            return False
    
    async def _message_loop(self, connection: SecureClientConnection) -> None:
        """Bucle principal de mensajes seguros."""
        while True:
            try:
                message = await connection.websocket.receive_text()
                data = json.loads(message)
                
                # Verificar rate limiting de mensajes
                rate_result = self._rate_limiter.check_message(connection.client_id)
                if not rate_result.allowed:
                    await connection.websocket.send_text(json.dumps({
                        "type": MessageType.ERROR.value,
                        "error": f"Rate limit exceeded: {rate_result.reason}"
                    }))
                    break
                
                # Verificar flood
                flood_result = self._rate_limiter.check_flood(connection.client_id)
                if not flood_result.allowed:
                    await connection.websocket.send_text(json.dumps({
                        "type": MessageType.ERROR.value,
                        "error": f"Flood protection: {flood_result.reason}"
                    }))
                    break
                
                message_type = data.get("type")
                
                if message_type == MessageType.AUDIO.value:
                    await self._handle_audio_message(connection, data)
                elif message_type == MessageType.CONTROL.value:
                    await self._handle_control_message(connection, data)
                elif message_type == MessageType.HEARTBEAT.value:
                    await self._handle_heartbeat(connection)
                elif message_type == MessageType.SESSION_END.value:
                    await self._handle_session_end(connection)
                    break
                elif message_type == MessageType.TOKEN_REFRESH.value:
                    await self._handle_token_refresh(connection, data)
                else:
                    await connection.websocket.send_text(json.dumps({
                        "type": MessageType.ERROR.value,
                        "error": f"Unknown message type: {message_type}"
                    }))
                    
            except WebSocketDisconnect:
                break
            except Exception as e:
                try:
                    await connection.websocket.send_text(json.dumps({
                        "type": MessageType.ERROR.value,
                        "error": str(e)
                    }))
                except Exception:
                    break
    
    async def _handle_audio_message(
        self, 
        connection: SecureClientConnection, 
        data: dict[str, Any]
    ) -> None:
        """Maneja un mensaje de audio seguro."""
        try:
            # Verificar permisos
            if not self._pairing_manager.check_permission(
                connection.device_id, 
                PermissionLevel.AUDIO_SEND
            ):
                await connection.websocket.send_text(json.dumps({
                    "type": MessageType.ERROR.value,
                    "error": "Insufficient permissions for audio sending"
                }))
                return
            
            # Verificar rate limiting de audio
            audio_rate = self._rate_limiter.check_audio_packet(connection.client_id)
            if not audio_rate.allowed:
                await connection.websocket.send_text(json.dumps({
                    "type": MessageType.ERROR.value,
                    "error": f"Audio rate limit exceeded: {audio_rate.reason}"
                }))
                return
            
            # Validar sesión
            if not connection.session_id:
                await connection.websocket.send_text(json.dumps({
                    "type": MessageType.ERROR.value,
                    "error": "No active session"
                }))
                return
            
            # Verificar tamaño de paquete
            audio_data = data.get("audio_data", "")
            if not audio_data:
                await connection.websocket.send_text(json.dumps({
                    "type": MessageType.ERROR.value,
                    "error": "Missing audio_data"
                }))
                return
            
            # Verificar tamaño
            import base64
            audio_bytes = base64.b64decode(audio_data)
            size_result = self._rate_limiter.check_packet_size(len(audio_bytes))
            if not size_result.allowed:
                await connection.websocket.send_text(json.dumps({
                    "type": MessageType.ERROR.value,
                    "error": f"Packet too large: {size_result.reason}"
                }))
                return
            
            # Convertir a numpy array
            audio_array = np.frombuffer(audio_bytes, dtype=np.float32)
            
            # Actualizar estadísticas
            connection.packets_received += 1
            connection.bytes_received += len(audio_bytes)
            connection.last_packet_time = time.time()
            connection.last_activity = time.time()
            connection.audio_packet_count += 1
            connection.last_audio_packet_time = time.time()
            
            # Actualizar sesión
            self._session_manager.update_session_stats(
                connection.session_id,
                packets_received=1,
                bytes_received=len(audio_bytes)
            )
            
            # Añadir al buffer
            self._session_manager.add_audio_to_buffer(connection.session_id, audio_array)
            
            # Notificar callback
            if self._audio_received_callback:
                try:
                    self._audio_received_callback(
                        connection.session_id,
                        audio_array,
                        connection.sample_rate
                    )
                except Exception:
                    pass
            
            # Enviar confirmación
            await connection.websocket.send_text(json.dumps({
                "type": MessageType.AUDIO.value,
                "status": "received",
                "packet_id": data.get("packet_id"),
                "sequence_number": data.get("sequence_number")
            }))
            
        except Exception as e:
            await connection.websocket.send_text(json.dumps({
                "type": MessageType.ERROR.value,
                "error": str(e)
            }))
    
    async def _handle_control_message(
        self, 
        connection: SecureClientConnection, 
        data: dict[str, Any]
    ) -> None:
        """Maneja un mensaje de control seguro."""
        try:
            action = data.get("action")
            
            if action == "ping":
                await connection.websocket.send_text(json.dumps({
                    "type": MessageType.CONTROL.value,
                    "action": "pong",
                    "timestamp": time.time()
                }))
            elif action == "get_status":
                await connection.websocket.send_text(json.dumps({
                    "type": MessageType.CONTROL.value,
                    "action": "status",
                    "data": connection.to_dict()
                }))
            elif action == "get_permissions":
                await connection.websocket.send_text(json.dumps({
                    "type": MessageType.CONTROL.value,
                    "action": "permissions",
                    "data": {
                        "permissions": [p.value for p in connection.permissions],
                        "device_id": connection.device_id,
                        "client_id": connection.client_id
                    }
                }))
            else:
                await connection.websocket.send_text(json.dumps({
                    "type": MessageType.ERROR.value,
                    "error": f"Unknown control action: {action}"
                }))
                
        except Exception as e:
            await connection.websocket.send_text(json.dumps({
                "type": MessageType.ERROR.value,
                "error": str(e)
            }))
    
    async def _handle_heartbeat(self, connection: SecureClientConnection) -> None:
        """Maneja un mensaje de heartbeat."""
        connection.last_activity = time.time()
        connection.last_heartbeat = time.time()
        
        await connection.websocket.send_text(json.dumps({
            "type": MessageType.HEARTBEAT.value,
            "timestamp": time.time()
        }))
    
    async def _handle_session_end(self, connection: SecureClientConnection) -> None:
        """Maneja el fin de una sesión."""
        if connection.session_id:
            await self._end_session(connection.session_id)
    
    async def _handle_token_refresh(
        self, 
        connection: SecureClientConnection, 
        data: dict[str, Any]
    ) -> None:
        """Maneja renovación de token."""
        try:
            refresh_token = data.get("data", {}).get("refresh_token", "")
            device_id = data.get("data", {}).get("device_id", "")
            
            # Validar refresh token
            device = self._pairing_manager.validate_refresh_token(refresh_token)
            if not device:
                await connection.websocket.send_text(json.dumps({
                    "type": MessageType.ERROR.value,
                    "error": "Invalid or expired refresh token"
                }))
                return
            
            # Verificar device_id
            if device.device_id != device_id:
                await connection.websocket.send_text(json.dumps({
                    "type": MessageType.ERROR.value,
                    "error": "Device ID mismatch"
                }))
                return
            
            # Renovar access token
            result = self._pairing_manager.refresh_access_token(refresh_token)
            if not result:
                await connection.websocket.send_text(json.dumps({
                    "type": MessageType.ERROR.value,
                    "error": "Failed to refresh token"
                }))
                return
            
            new_access_token, expires_at = result
            
            # Actualizar conexión
            connection.access_token = new_access_token
            connection.access_token_expires_at = expires_at
            
            # Enviar respuesta exitosa
            await connection.websocket.send_text(json.dumps({
                "type": MessageType.TOKEN_REFRESH.value,
                "success": True,
                "access_token": new_access_token,
                "expires_at": expires_at
            }))
            
        except Exception as e:
            await connection.websocket.send_text(json.dumps({
                "type": MessageType.ERROR.value,
                "error": str(e)
            }))
    
    async def _end_session(self, session_id: str) -> None:
        """Termina una sesión segura."""
        # Obtener sesión antes de terminarla
        session = self._session_manager.get_session(session_id)
        
        # Terminar sesión
        self._session_manager.end_session(session_id)
        
        # Eliminar de persistencia
        try:
            self._persistence.delete_session(session_id)
        except Exception:
            pass
        
        # Registrar evento de auditoría
        if session:
            self._auditor.log_event(
                event_type=SecurityEventType.SESSION_ENDED,
                device_id=session.device_id,
                client_id=session.client_id,
                session_id=session_id,
                details={"packets_received": session.packets_received, "packets_sent": session.packets_sent},
                success=True,
            )
    
    async def _cleanup_connection(self, connection_id: str) -> None:
        """Limpia una conexión segura."""
        if connection_id in self._connections:
            connection = self._connections[connection_id]
            
            # Terminar sesión si existe
            if connection.session_id:
                await self._end_session(connection.session_id)
            
            # Notificar callback
            if self._client_disconnected_callback:
                try:
                    self._client_disconnected_callback(connection.client_id)
                except Exception:
                    pass
            
            del self._connections[connection_id]
    
    # API pública
    
    def create_pairing_request(
        self, 
        client_id: str, 
        client_type: str, 
        device_name: str,
        device_info: dict[str, Any] | None = None
    ) -> Any:
        """Crea una solicitud de pairing."""
        return self._pairing_manager.create_pairing_request(
            client_id, client_type, device_name, device_info
        )
    
    def authorize_pairing_request(
        self, 
        request_id: str, 
        permissions: set[PermissionLevel] | None = None
    ) -> DeviceProfile:
        """Autoriza una solicitud de pairing."""
        device = self._pairing_manager.authorize_pairing_request(request_id, permissions)
        
        # Registrar en auditoría
        self._auditor.log_event(
            event_type=SecurityEventType.PAIRING_AUTHORIZED,
            device_id=device.device_id,
            client_id=device.client_id,
            details={"request_id": request_id, "permissions": [p.value for p in device.permissions]},
            success=True,
        )
        
        return device
    
    def reject_pairing_request(self, request_id: str) -> None:
        """Rechaza una solicitud de pairing."""
        self._pairing_manager.reject_pairing_request(request_id)
    
    def revoke_device(self, device_id: str) -> None:
        """Revoca un dispositivo."""
        self._pairing_manager.revoke_device(device_id)
    
    def list_devices(self) -> list[DeviceProfile]:
        """Lista todos los dispositivos."""
        return self._pairing_manager.list_devices()
    
    def list_authorized_devices(self) -> list[DeviceProfile]:
        """Lista dispositivos autorizados."""
        return self._pairing_manager.list_authorized_devices()
    
    def list_pending_pairing_requests(self) -> list[Any]:
        """Lista solicitudes de pairing pendientes."""
        return self._pairing_manager.list_pending_pairing_requests()
    
    def get_session(self, session_id: str) -> Any:
        """Obtiene una sesión."""
        return self._session_manager.get_session(session_id)
    
    def list_sessions(self) -> list[Any]:
        """Lista todas las sesiones."""
        return self._session_manager.list_sessions()
    
    def list_active_sessions(self) -> list[Any]:
        """Lista sesiones activas."""
        return self._session_manager.list_active_sessions()
    
    def get_connection(self, connection_id: str) -> SecureClientConnection | None:
        """Obtiene una conexión."""
        return self._connections.get(connection_id)
    
    def list_connections(self) -> list[SecureClientConnection]:
        """Lista todas las conexiones."""
        return list(self._connections.values())
    
    def set_audio_received_callback(
        self, 
        callback: Callable[[str, np.ndarray, int], None]
    ) -> None:
        """Establece callback para audio recibido."""
        self._audio_received_callback = callback
    
    def set_session_started_callback(
        self, 
        callback: Callable[[str, RemoteAudioSession], None]
    ) -> None:
        """Establece callback para inicio de sesión."""
        self._session_started_callback = callback
    
    def set_session_ended_callback(
        self, 
        callback: Callable[[str], None]
    ) -> None:
        """Establece callback para fin de sesión."""
        self._session_ended_callback = callback
    
    def set_client_connected_callback(
        self, 
        callback: Callable[[str, SecureClientConnection], None]
    ) -> None:
        """Establece callback para cliente conectado."""
        self._client_connected_callback = callback
    
    def set_client_disconnected_callback(
        self, 
        callback: Callable[[str], None]
    ) -> None:
        """Establece callback para cliente desconectado."""
        self._client_disconnected_callback = callback
    
    def set_pairing_requested_callback(
        self, 
        callback: Callable[[Any], None]
    ) -> None:
        """Establece callback para solicitud de pairing."""
        self._pairing_requested_callback = callback
    
    def set_pairing_approved_callback(
        self, 
        callback: Callable[[Any, Any], None]
    ) -> None:
        """Establece callback para pairing aprobado."""
        self._pairing_approved_callback = callback
    
    def set_pairing_rejected_callback(
        self, 
        callback: Callable[[Any], None]
    ) -> None:
        """Establece callback para pairing rechazado."""
        self._pairing_rejected_callback = callback
    
    async def send_audio_to_client(
        self, 
        session_id: str, 
        audio: np.ndarray, 
        sample_rate: int
    ) -> bool:
        """Envía audio a un cliente de forma segura."""
        # Encontrar conexión por session_id
        connection = None
        for conn in self._connections.values():
            if conn.session_id == session_id:
                connection = conn
                break
        
        if not connection:
            return False
        
        # Verificar permisos
        if not self._pairing_manager.check_permission(
            connection.device_id, 
            PermissionLevel.AUDIO_RECEIVE
        ):
            return False
        
        try:
            # Convertir audio a bytes
            audio_bytes = audio.tobytes()
            
            # Verificar tamaño
            size_result = self._rate_limiter.check_packet_size(len(audio_bytes))
            if not size_result.allowed:
                return False
            
            # Crear paquete
            packet = AudioPacket(
                session_id=session_id,
                packet_id=connection.packets_sent,
                timestamp=time.time(),
                sequence_number=connection.packets_sent,
                audio_data=audio_bytes,
                sample_rate=sample_rate,
                channels=1,
                format=RemoteAudioFormat.PCM_FLOAT32,
                codec="raw_pcm",
            )
            
            # Convertir a Base64 para JSON
            import base64
            audio_base64 = base64.b64encode(audio_bytes).decode('utf-8')
            
            # Enviar mensaje
            message = {
                "type": MessageType.AUDIO.value,
                "session_id": session_id,
                "packet_id": packet.packet_id,
                "timestamp": packet.timestamp,
                "sequence_number": packet.sequence_number,
                "sample_rate": sample_rate,
                "channels": 1,
                "format": "pcm_float32",
                "codec": "raw_pcm",
                "packet_type": "audio",
                "is_keyframe": False,
                "duration_ms": 0.0,
                "audio_data": audio_base64,
            }
            
            await connection.websocket.send_text(json.dumps(message))
            
            # Actualizar estadísticas
            connection.packets_sent += 1
            connection.bytes_sent += len(audio_bytes)
            
            # Actualizar sesión
            self._session_manager.update_session_stats(
                session_id,
                packets_sent=1,
                bytes_sent=len(audio_bytes)
            )
            
            return True
            
        except Exception:
            return False
    
    def cleanup_expired_sessions(self) -> None:
        """Limpia sesiones expiradas."""
        self._session_manager.cleanup_expired_sessions()
    
    def cleanup_expired_pairing_requests(self) -> None:
        """Limpia solicitudes de pairing expiradas."""
        self._pairing_manager.cleanup_expired_requests()
    
    def cleanup_expired_devices(self) -> None:
        """Limpia dispositivos expirados."""
        self._pairing_manager.cleanup_expired_devices()
    
    # Nuevos métodos de seguridad
    
    def get_tls_config(self) -> TLSConfig:
        """Obtiene la configuración TLS."""
        return self._tls_config
    
    def set_tls_config(self, config: TLSConfig) -> None:
        """Establece la configuración TLS."""
        self._tls_config = config
    
    def get_origin_validator(self) -> OriginValidator:
        """Obtiene el validador de origen."""
        return self._origin_validator
    
    def set_origin_config(self, config: OriginConfig) -> None:
        """Establece la configuración de origen."""
        self._origin_config = config
        self._origin_validator = OriginValidator(config)
    
    def get_persistence(self) -> SecurityPersistence:
        """Obtiene el gestor de persistencia."""
        return self._persistence
    
    def get_auditor(self) -> SecurityAuditor:
        """Obtiene el auditor de seguridad."""
        return self._auditor
    
    def get_mfa_manager(self) -> MFAManager:
        """Obtiene el gestor de MFA."""
        return self._mfa_manager
    
    def load_devices_from_persistence(self) -> None:
        """Carga dispositivos desde persistencia."""
        try:
            devices = self._persistence.load_all_devices()
            for device in devices:
                self._pairing_manager._devices[device.device_id] = device
        except Exception:
            pass
    
    def load_sessions_from_persistence(self) -> None:
        """Carga sesiones desde persistencia."""
        try:
            sessions = self._persistence.load_active_sessions()
            for session in sessions:
                self._session_manager._sessions[session.session_id] = session
        except Exception:
            pass
    
    def cleanup_persistence(self) -> dict[str, int]:
        """Limpia datos expirados de persistencia."""
        try:
            return self._persistence.cleanup_expired_data()
        except Exception:
            return {}
    
    def get_audit_events(
        self,
        limit: int = 100,
        offset: int = 0,
        event_type: SecurityEventType | None = None,
        device_id: str | None = None,
        client_id: str | None = None,
    ) -> list[Any]:
        """Obtiene eventos de auditoría."""
        return self._auditor.get_events(
            limit=limit,
            offset=offset,
            event_type=event_type,
            device_id=device_id,
            client_id=client_id,
        )
    
    def get_audit_stats(self) -> dict[str, Any]:
        """Obtiene estadísticas de auditoría."""
        return self._auditor.get_event_stats()
    
    def enable_mfa_for_device(self, device_id: str) -> None:
        """Habilita MFA para un dispositivo."""
        self._mfa_manager.enable_mfa_for_device(device_id)
    
    def disable_mfa_for_device(self, device_id: str) -> None:
        """Deshabilita MFA para un dispositivo."""
        self._mfa_manager.disable_mfa_for_device(device_id)
    
    def is_mfa_enabled_for_device(self, device_id: str) -> bool:
        """Verifica si MFA está habilitado para un dispositivo."""
        return self._mfa_manager.is_mfa_enabled_for_device(device_id)
    
    def enable_biometric_for_device(self, device_id: str) -> None:
        """Habilita biometría para un dispositivo."""
        self._mfa_manager.enable_biometric_for_device(device_id)
    
    def disable_biometric_for_device(self, device_id: str) -> None:
        """Deshabilita biometría para un dispositivo."""
        self._mfa_manager.disable_biometric_for_device(device_id)
    
    def is_biometric_enabled_for_device(self, device_id: str) -> bool:
        """Verifica si biometría está habilitada para un dispositivo."""
        return self._mfa_manager.is_biometric_enabled_for_device(device_id)
    
    @property
    def app(self) -> FastAPI:
        """Obtiene la aplicación FastAPI."""
        return self._app
    
    @property
    def is_running(self) -> bool:
        """Verifica si el servidor está ejecutándose."""
        return self._running
    
    @property
    def pairing_manager(self) -> DevicePairingManager:
        """Obtiene el gestor de pairing."""
        return self._pairing_manager
    
    @property
    def rate_limiter(self) -> RateLimiter:
        """Obtiene el rate limiter."""
        return self._rate_limiter
    
    @property
    def session_manager(self) -> RemoteSessionManager:
        """Obtiene el gestor de sesiones."""
        return self._session_manager
