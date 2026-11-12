"""Servidor WebSocket para audio remoto.

Implementa un servidor WebSocket real con FastAPI para streaming de audio
bidireccional entre clientes móviles y JARVIS.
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


class MessageType(Enum):
    """Tipos de mensajes del protocolo."""
    AUTH = "auth"
    SESSION_START = "session_start"
    SESSION_END = "session_end"
    AUDIO = "audio"
    CONTROL = "control"
    HEARTBEAT = "heartbeat"
    ERROR = "error"


class AuthStatus(Enum):
    """Estados de autenticación."""
    PENDING = "pending"
    AUTHENTICATED = "authenticated"
    REJECTED = "rejected"
    EXPIRED = "expired"


@dataclass
class ClientConnection:
    """Conexión de cliente WebSocket."""
    
    # Identificación
    connection_id: str
    client_id: str
    client_type: RemoteClientType
    websocket: WebSocket
    
    # Estado
    auth_status: AuthStatus = AuthStatus.PENDING
    session_id: str | None = None
    connected_at: float = field(default_factory=time.time)
    last_activity: float = field(default_factory=time.time)
    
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
    auth_token: str | None = None
    auth_expires_at: float | None = None
    
    def to_dict(self) -> dict[str, Any]:
        """Convierte a diccionario para serialización."""
        return {
            "connection_id": self.connection_id,
            "client_id": self.client_id,
            "client_type": self.client_type.value,
            "auth_status": self.auth_status.value,
            "session_id": self.session_id,
            "connected_at": self.connected_at,
            "last_activity": self.last_activity,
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
            "auth_token": self.auth_token,
            "auth_expires_at": self.auth_expires_at,
        }


class AuthRequest(BaseModel):
    """Solicitud de autenticación."""
    client_id: str
    client_type: str
    token: str
    device_info: dict[str, Any] | None = None


class AuthResponse(BaseModel):
    """Respuesta de autenticación."""
    success: bool
    session_id: str | None = None
    error: str | None = None
    expires_at: float | None = None


class SessionStartRequest(BaseModel):
    """Solicitud de inicio de sesión."""
    client_id: str
    client_type: str
    sample_rate: int = 16000
    channels: int = 1
    format: str = "pcm_float32"
    codec: str = "raw_pcm"
    quality: str = "medium"


class SessionStartResponse(BaseModel):
    """Respuesta de inicio de sesión."""
    success: bool
    session_id: str | None = None
    error: str | None = None


class AudioPacketMessage(BaseModel):
    """Mensaje de audio."""
    session_id: str
    packet_id: int
    timestamp: float
    sequence_number: int
    sample_rate: int
    channels: int
    format: str
    codec: str
    packet_type: str
    is_keyframe: bool = False
    duration_ms: float = 0.0
    audio_data: str  # Base64 encoded


class ControlMessage(BaseModel):
    """Mensaje de control."""
    session_id: str
    action: str
    data: dict[str, Any] | None = None


class WebSocketAudioServer:
    """Servidor WebSocket para audio remoto."""
    
    def __init__(self, config: RemoteAudioConfig | None = None) -> None:
        self._config = config or RemoteAudioConfig()
        self._app = FastAPI(title="JARVIS Remote Audio Server")
        self._connections: dict[str, ClientConnection] = {}
        self._sessions: dict[str, RemoteAudioSession] = {}
        self._audio_buffers: dict[str, list[np.ndarray]] = {}
        self._auth_tokens: dict[str, dict[str, Any]] = {}  # token -> {client_id, expires_at}
        self._running = False
        
        # Callbacks
        self._audio_received_callback: Callable[[str, np.ndarray, int], None] | None = None
        self._session_started_callback: Callable[[str, RemoteAudioSession], None] | None = None
        self._session_ended_callback: Callable[[str], None] | None = None
        self._client_connected_callback: Callable[[str, ClientConnection], None] | None = None
        self._client_disconnected_callback: Callable[[str], None] | None = None
        
        # Configurar CORS
        self._app.add_middleware(
            CORSMiddleware,
            allow_origins=["*"],  # En producción, restringir a dominios específicos
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )
        
        # Configurar rutas
        self._setup_routes()
    
    def _setup_routes(self) -> None:
        """Configura las rutas del servidor."""
        
        @self._app.websocket("/ws/audio")
        async def websocket_audio(websocket: WebSocket):
            await self._handle_websocket(websocket)
        
        @self._app.get("/health")
        async def health_check():
            return {"status": "healthy", "connections": len(self._connections)}
        
        @self._app.get("/sessions")
        async def list_sessions():
            return {"sessions": [s.to_dict() for s in self._sessions.values()]}
        
        @self._app.get("/connections")
        async def list_connections():
            return {"connections": [c.to_dict() for c in self._connections.values()]}
    
    async def _handle_websocket(self, websocket: WebSocket) -> None:
        """Maneja una conexión WebSocket."""
        await websocket.accept()
        
        connection_id = str(uuid.uuid4())
        connection = ClientConnection(
            connection_id=connection_id,
            client_id="",
            client_type=RemoteClientType.UNKNOWN,
            websocket=websocket,
        )
        
        self._connections[connection_id] = connection
        
        try:
            # Esperar mensaje de autenticación
            auth_message = await websocket.receive_text()
            auth_data = json.loads(auth_message)
            
            if auth_data.get("type") != MessageType.AUTH.value:
                await websocket.send_text(json.dumps({
                    "type": MessageType.ERROR.value,
                    "error": "Expected auth message"
                }))
                return
            
            # Autenticar
            auth_request = AuthRequest(**auth_data.get("data", {}))
            auth_response = await self._authenticate(connection, auth_request)
            
            if not auth_response.success:
                await websocket.send_text(json.dumps({
                    "type": MessageType.ERROR.value,
                    "error": auth_response.error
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
            
            session_request = SessionStartRequest(**session_data.get("data", {}))
            session_response = await self._start_session(connection, session_request)
            
            if not session_response.success:
                await websocket.send_text(json.dumps({
                    "type": MessageType.ERROR.value,
                    "error": session_response.error
                }))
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
    
    async def _authenticate(
        self, 
        connection: ClientConnection, 
        request: AuthRequest
    ) -> AuthResponse:
        """Autentica un cliente."""
        try:
            # Validar token
            token_data = self._auth_tokens.get(request.token)
            if not token_data:
                return AuthResponse(success=False, error="Invalid token")
            
            # Verificar expiración
            if time.time() > token_data["expires_at"]:
                return AuthResponse(success=False, error="Token expired")
            
            # Verificar client_id
            if token_data["client_id"] != request.client_id:
                return AuthResponse(success=False, error="Client ID mismatch")
            
            # Actualizar conexión
            connection.client_id = request.client_id
            connection.client_type = RemoteClientType(request.client_type)
            connection.auth_status = AuthStatus.AUTHENTICATED
            connection.auth_token = request.token
            connection.auth_expires_at = token_data["expires_at"]
            
            return AuthResponse(
                success=True,
                expires_at=token_data["expires_at"]
            )
            
        except Exception as e:
            return AuthResponse(success=False, error=str(e))
    
    async def _start_session(
        self, 
        connection: ClientConnection, 
        request: SessionStartRequest
    ) -> SessionStartResponse:
        """Inicia una sesión de audio."""
        try:
            # Crear sesión
            session_id = str(uuid.uuid4())
            
            session = RemoteAudioSession(
                session_id=session_id,
                client_id=connection.client_id,
                client_type=connection.client_type,
                state=RemoteConnectionState.STREAMING,
                connected_at=time.time(),
                sample_rate=request.sample_rate,
                channels=request.channels,
                format=RemoteAudioFormat(request.format),
                codec=request.codec,
                quality=RemoteAudioQuality(request.quality),
                buffer_size=self._config.buffer_size,
                max_buffer_size=self._config.max_buffer_size,
                buffer_threshold=self._config.buffer_threshold,
            )
            
            self._sessions[session_id] = session
            self._audio_buffers[session_id] = []
            
            # Actualizar conexión
            connection.session_id = session_id
            connection.sample_rate = request.sample_rate
            connection.channels = request.channels
            connection.format = RemoteAudioFormat(request.format)
            connection.codec = request.codec
            connection.quality = RemoteAudioQuality(request.quality)
            
            # Notificar callback
            if self._session_started_callback:
                try:
                    self._session_started_callback(session_id, session)
                except Exception:
                    pass
            
            return SessionStartResponse(success=True, session_id=session_id)
            
        except Exception as e:
            return SessionStartResponse(success=False, error=str(e))
    
    async def _message_loop(self, connection: ClientConnection) -> None:
        """Bucle principal de mensajes."""
        while True:
            try:
                message = await connection.websocket.receive_text()
                data = json.loads(message)
                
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
        connection: ClientConnection, 
        data: dict[str, Any]
    ) -> None:
        """Maneja un mensaje de audio."""
        try:
            # Validar sesión
            if not connection.session_id:
                await connection.websocket.send_text(json.dumps({
                    "type": MessageType.ERROR.value,
                    "error": "No active session"
                }))
                return
            
            # Decodificar audio
            audio_data = data.get("audio_data", "")
            if not audio_data:
                await connection.websocket.send_text(json.dumps({
                    "type": MessageType.ERROR.value,
                    "error": "Missing audio_data"
                }))
                return
            
            # Convertir de Base64 a bytes
            import base64
            audio_bytes = base64.b64decode(audio_data)
            
            # Convertir a numpy array
            audio_array = np.frombuffer(audio_bytes, dtype=np.float32)
            
            # Actualizar estadísticas
            connection.packets_received += 1
            connection.bytes_received += len(audio_bytes)
            connection.last_packet_time = time.time()
            connection.last_activity = time.time()
            
            # Actualizar sesión
            session = self._sessions.get(connection.session_id)
            if session:
                session.packets_received += 1
                session.bytes_received += len(audio_bytes)
                session.last_packet_time = time.time()
                session.last_activity = time.time()
            
            # Añadir al buffer
            if connection.session_id in self._audio_buffers:
                self._audio_buffers[connection.session_id].append(audio_array)
            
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
        connection: ClientConnection, 
        data: dict[str, Any]
    ) -> None:
        """Maneja un mensaje de control."""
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
    
    async def _handle_heartbeat(self, connection: ClientConnection) -> None:
        """Maneja un mensaje de heartbeat."""
        connection.last_activity = time.time()
        
        await connection.websocket.send_text(json.dumps({
            "type": MessageType.HEARTBEAT.value,
            "timestamp": time.time()
        }))
    
    async def _handle_session_end(self, connection: ClientConnection) -> None:
        """Maneja el fin de una sesión."""
        if connection.session_id:
            await self._end_session(connection.session_id)
    
    async def _end_session(self, session_id: str) -> None:
        """Termina una sesión."""
        if session_id in self._sessions:
            session = self._sessions[session_id]
            session.state = RemoteConnectionState.DISCONNECTED
            
            # Limpiar buffers
            if session_id in self._audio_buffers:
                del self._audio_buffers[session_id]
            
            # Notificar callback
            if self._session_ended_callback:
                try:
                    self._session_ended_callback(session_id)
                except Exception:
                    pass
            
            del self._sessions[session_id]
    
    async def _cleanup_connection(self, connection_id: str) -> None:
        """Limpia una conexión."""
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
    
    def add_auth_token(self, token: str, client_id: str, expires_in_s: float = 3600) -> None:
        """Añade un token de autenticación."""
        self._auth_tokens[token] = {
            "client_id": client_id,
            "expires_at": time.time() + expires_in_s,
        }
    
    def remove_auth_token(self, token: str) -> None:
        """Elimina un token de autenticación."""
        if token in self._auth_tokens:
            del self._auth_tokens[token]
    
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
        callback: Callable[[str, ClientConnection], None]
    ) -> None:
        """Establece callback para cliente conectado."""
        self._client_connected_callback = callback
    
    def set_client_disconnected_callback(
        self, 
        callback: Callable[[str], None]
    ) -> None:
        """Establece callback para cliente desconectado."""
        self._client_disconnected_callback = callback
    
    async def send_audio_to_client(
        self, 
        session_id: str, 
        audio: np.ndarray, 
        sample_rate: int
    ) -> bool:
        """Envía audio a un cliente."""
        # Encontrar conexión por session_id
        connection = None
        for conn in self._connections.values():
            if conn.session_id == session_id:
                connection = conn
                break
        
        if not connection:
            return False
        
        try:
            # Convertir audio a bytes
            audio_bytes = audio.tobytes()
            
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
            
            return True
            
        except Exception:
            return False
    
    def get_session(self, session_id: str) -> RemoteAudioSession | None:
        """Obtiene información de una sesión."""
        return self._sessions.get(session_id)
    
    def list_sessions(self) -> list[RemoteAudioSession]:
        """Lista todas las sesiones activas."""
        return list(self._sessions.values())
    
    def get_connection(self, connection_id: str) -> ClientConnection | None:
        """Obtiene información de una conexión."""
        return self._connections.get(connection_id)
    
    def list_connections(self) -> list[ClientConnection]:
        """Lista todas las conexiones activas."""
        return list(self._connections.values())
    
    @property
    def app(self) -> FastAPI:
        """Obtiene la aplicación FastAPI."""
        return self._app
    
    @property
    def is_running(self) -> bool:
        """Verifica si el servidor está ejecutándose."""
        return self._running
