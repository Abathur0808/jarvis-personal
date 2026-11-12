"""Contrato para fuentes de audio remotas (clientes móviles).

Define las interfaces y modelos para permitir que clientes iOS y Android
se conecten a JARVIS como fuentes de audio remotas, compartiendo el mismo
BrainManager, memoria, identidad y contexto.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Protocol, runtime_checkable

import numpy as np


# ---------------------------------------------------------------------------
# Enums y tipos básicos
# ---------------------------------------------------------------------------


class RemoteClientType(Enum):
    """Tipos de clientes remotos."""
    IOS = "ios"
    ANDROID = "android"
    WEB = "web"
    DESKTOP = "desktop"
    UNKNOWN = "unknown"


class RemoteAudioFormat(Enum):
    """Formatos de audio remotos."""
    PCM_FLOAT32 = "pcm_float32"
    PCM_INT16 = "pcm_int16"
    PCM_INT24 = "pcm_int24"
    PCM_INT32 = "pcm_int32"
    OPUS = "opus"
    AAC = "aac"
    MP3 = "mp3"


class RemoteAudioCodec(Enum):
    """Codecs de audio remotos."""
    RAW_PCM = "raw_pcm"
    OPUS = "opus"
    AAC = "aac"
    MP3 = "mp3"


class RemoteConnectionState(Enum):
    """Estados de conexión remota."""
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    AUTHENTICATING = "authenticating"
    AUTHENTICATED = "authenticated"
    STREAMING = "streaming"
    ERROR = "error"
    RECONNECTING = "reconnecting"


class RemoteAudioQuality(Enum):
    """Calidad de audio remoto."""
    LOW = "low"  # 8kHz, mono, baja calidad
    MEDIUM = "medium"  # 16kHz, mono, calidad media
    HIGH = "high"  # 44.1kHz, stereo, alta calidad
    ULTRA = "ultra"  # 48kHz, stereo, calidad ultra


# ---------------------------------------------------------------------------
# Esquemas de datos
# ---------------------------------------------------------------------------


@dataclass
class RemoteAudioPacket:
    """Paquete de audio remoto."""
    
    # Identificación
    session_id: str
    client_id: str
    packet_id: int
    timestamp: float
    
    # Audio
    audio_data: np.ndarray
    sample_rate: int
    channels: int
    format: RemoteAudioFormat
    codec: RemoteAudioCodec
    
    # Metadatos
    sequence_number: int
    is_keyframe: bool = False
    duration_ms: float = 0.0
    
    # Estado
    received_at: float = field(default_factory=time.time)
    processed: bool = False
    
    def to_dict(self) -> dict[str, Any]:
        """Convierte a diccionario para serialización."""
        return {
            "session_id": self.session_id,
            "client_id": self.client_id,
            "packet_id": self.packet_id,
            "timestamp": self.timestamp,
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "format": self.format.value,
            "codec": self.codec.value,
            "sequence_number": self.sequence_number,
            "is_keyframe": self.is_keyframe,
            "duration_ms": self.duration_ms,
            "received_at": self.received_at,
            "processed": self.processed,
        }


@dataclass
class RemoteAudioSession:
    """Sesión de audio remoto."""
    
    # Identificación
    session_id: str
    client_id: str
    client_type: RemoteClientType
    
    # Estado
    state: RemoteConnectionState = RemoteConnectionState.DISCONNECTED
    connected_at: float | None = None
    last_activity: float = field(default_factory=time.time)
    
    # Configuración de audio
    sample_rate: int = 16000
    channels: int = 1
    format: RemoteAudioFormat = RemoteAudioFormat.PCM_FLOAT32
    codec: RemoteAudioCodec = RemoteAudioCodec.RAW_PCM
    quality: RemoteAudioQuality = RemoteAudioQuality.MEDIUM
    
    # Buffering
    buffer_size: int = 1024
    max_buffer_size: int = 8192
    buffer_threshold: int = 512
    
    # Estadísticas
    packets_received: int = 0
    packets_dropped: int = 0
    bytes_received: int = 0
    last_packet_time: float | None = None
    
    # Autenticación
    authenticated: bool = False
    auth_token: str | None = None
    auth_expires_at: float | None = None
    
    def to_dict(self) -> dict[str, Any]:
        """Convierte a diccionario para serialización."""
        return {
            "session_id": self.session_id,
            "client_id": self.client_id,
            "client_type": self.client_type.value,
            "state": self.state.value,
            "connected_at": self.connected_at,
            "last_activity": self.last_activity,
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "format": self.format.value,
            "codec": self.codec.value,
            "quality": self.quality.value,
            "buffer_size": self.buffer_size,
            "max_buffer_size": self.max_buffer_size,
            "buffer_threshold": self.buffer_threshold,
            "packets_received": self.packets_received,
            "packets_dropped": self.packets_dropped,
            "bytes_received": self.bytes_received,
            "last_packet_time": self.last_packet_time,
            "authenticated": self.authenticated,
            "auth_token": self.auth_token,
            "auth_expires_at": self.auth_expires_at,
        }


@dataclass
class RemoteAudioConfig:
    """Configuración de audio remoto."""
    
    # Transporte
    transport: str = "websocket"  # websocket, webrtc, udp
    encryption: bool = True
    compression: bool = False
    
    # Audio
    sample_rate: int = 16000
    channels: int = 1
    format: RemoteAudioFormat = RemoteAudioFormat.PCM_FLOAT32
    codec: RemoteAudioCodec = RemoteAudioCodec.RAW_PCM
    quality: RemoteAudioQuality = RemoteAudioQuality.MEDIUM
    
    # Buffering
    buffer_size: int = 1024
    max_buffer_size: int = 8192
    buffer_threshold: int = 512
    
    # Timeouts
    connection_timeout_s: float = 30.0
    idle_timeout_s: float = 300.0
    packet_timeout_s: float = 5.0
    
    # Reconexión
    max_reconnect_attempts: int = 5
    reconnect_delay_s: float = 1.0
    reconnect_backoff: float = 2.0
    
    def to_dict(self) -> dict[str, Any]:
        """Convierte a diccionario para serialización."""
        return {
            "transport": self.transport,
            "encryption": self.encryption,
            "compression": self.compression,
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "format": self.format.value,
            "codec": self.codec.value,
            "quality": self.quality.value,
            "buffer_size": self.buffer_size,
            "max_buffer_size": self.max_buffer_size,
            "buffer_threshold": self.buffer_threshold,
            "connection_timeout_s": self.connection_timeout_s,
            "idle_timeout_s": self.idle_timeout_s,
            "packet_timeout_s": self.packet_timeout_s,
            "max_reconnect_attempts": self.max_reconnect_attempts,
            "reconnect_delay_s": self.reconnect_delay_s,
            "reconnect_backoff": self.reconnect_backoff,
        }


# ---------------------------------------------------------------------------
# Protocolos (interfaces)
# ---------------------------------------------------------------------------


@runtime_checkable
class RemoteAudioSource(Protocol):
    """Interfaz para fuentes de audio remotas."""
    
    def connect(self, client_id: str, client_type: RemoteClientType) -> str:
        """Conecta un cliente remoto.
        
        Args:
            client_id: Identificador único del cliente.
            client_type: Tipo de cliente (iOS, Android, etc.).
        
        Returns:
            session_id: Identificador de sesión.
        """
        ...
    
    def disconnect(self, session_id: str) -> None:
        """Desconecta una sesión."""
        ...
    
    def send_audio(self, session_id: str, audio: np.ndarray, sample_rate: int) -> None:
        """Envía audio a un cliente remoto.
        
        Args:
            session_id: Identificador de sesión.
            audio: Array de audio float32.
            sample_rate: Frecuencia de muestreo.
        """
        ...
    
    def receive_audio(self, session_id: str) -> np.ndarray | None:
        """Recibe audio de un cliente remoto.
        
        Args:
            session_id: Identificador de sesión.
        
        Returns:
            Array de audio float32 o None si no hay audio disponible.
        """
        ...
    
    def get_session(self, session_id: str) -> RemoteAudioSession | None:
        """Obtiene información de una sesión."""
        ...
    
    def list_sessions(self) -> list[RemoteAudioSession]:
        """Lista todas las sesiones activas."""
        ...
    
    def authenticate(self, session_id: str, token: str) -> bool:
        """Autentica una sesión.
        
        Args:
            session_id: Identificador de sesión.
            token: Token de autenticación.
        
        Returns:
            True si la autenticación fue exitosa.
        """
        ...
    
    def get_config(self) -> RemoteAudioConfig:
        """Obtiene la configuración actual."""
        ...
    
    def set_config(self, config: RemoteAudioConfig) -> None:
        """Establece la configuración."""
        ...


@runtime_checkable
class RemoteAudioTransport(Protocol):
    """Interfaz para transportes de audio remoto."""
    
    def connect(self, host: str, port: int) -> bool:
        """Conecta al servidor."""
        ...
    
    def disconnect(self) -> None:
        """Desconecta del servidor."""
        ...
    
    def send(self, data: bytes) -> bool:
        """Envía datos."""
        ...
    
    def receive(self) -> bytes | None:
        """Recibe datos."""
        ...
    
    def is_connected(self) -> bool:
        """Verifica si está conectado."""
        ...


# ---------------------------------------------------------------------------
# Implementación básica (mock para testing)
# ---------------------------------------------------------------------------


class MockRemoteAudioSource:
    """Implementación mock de RemoteAudioSource para testing."""
    
    def __init__(self, config: RemoteAudioConfig | None = None) -> None:
        self._config = config or RemoteAudioConfig()
        self._sessions: dict[str, RemoteAudioSession] = {}
        self._audio_buffers: dict[str, list[np.ndarray]] = {}
    
    def connect(
        self, 
        client_id: str, 
        client_type: RemoteClientType
    ) -> str:
        """Conecta un cliente remoto."""
        session_id = str(uuid.uuid4())
        
        session = RemoteAudioSession(
            session_id=session_id,
            client_id=client_id,
            client_type=client_type,
            state=RemoteConnectionState.CONNECTED,
            connected_at=time.time(),
            sample_rate=self._config.sample_rate,
            channels=self._config.channels,
            format=self._config.format,
            codec=self._config.codec,
            quality=self._config.quality,
            buffer_size=self._config.buffer_size,
            max_buffer_size=self._config.max_buffer_size,
            buffer_threshold=self._config.buffer_threshold,
        )
        
        self._sessions[session_id] = session
        self._audio_buffers[session_id] = []
        
        return session_id
    
    def disconnect(self, session_id: str) -> None:
        """Desconecta una sesión."""
        if session_id in self._sessions:
            self._sessions[session_id].state = RemoteConnectionState.DISCONNECTED
            del self._sessions[session_id]
            del self._audio_buffers[session_id]
    
    def send_audio(
        self, 
        session_id: str, 
        audio: np.ndarray, 
        sample_rate: int
    ) -> None:
        """Envía audio a un cliente remoto."""
        if session_id not in self._sessions:
            return
        
        session = self._sessions[session_id]
        session.packets_received += 1
        session.bytes_received += audio.nbytes
        session.last_packet_time = time.time()
        session.last_activity = time.time()
        
        # En una implementación real, aquí se enviaría el audio
        # por el transporte configurado
    
    def receive_audio(self, session_id: str) -> np.ndarray | None:
        """Recibe audio de un cliente remoto."""
        if session_id not in self._audio_buffers:
            return None
        
        buffer = self._audio_buffers[session_id]
        if not buffer:
            return None
        
        # Devolver el primer bloque disponible
        return buffer.pop(0)
    
    def get_session(self, session_id: str) -> RemoteAudioSession | None:
        """Obtiene información de una sesión."""
        return self._sessions.get(session_id)
    
    def list_sessions(self) -> list[RemoteAudioSession]:
        """Lista todas las sesiones activas."""
        return list(self._sessions.values())
    
    def authenticate(self, session_id: str, token: str) -> bool:
        """Autentica una sesión."""
        if session_id not in self._sessions:
            return False
        
        session = self._sessions[session_id]
        # En una implementación real, aquí se validaría el token
        session.authenticated = True
        session.auth_token = token
        session.auth_expires_at = time.time() + 3600  # 1 hora
        session.state = RemoteConnectionState.AUTHENTICATED
        
        return True
    
    def get_config(self) -> RemoteAudioConfig:
        """Obtiene la configuración actual."""
        return self._config
    
    def set_config(self, config: RemoteAudioConfig) -> None:
        """Establece la configuración."""
        self._config = config
    
    def add_audio_to_buffer(self, session_id: str, audio: np.ndarray) -> None:
        """Añade audio al buffer de una sesión (para testing)."""
        if session_id in self._audio_buffers:
            self._audio_buffers[session_id].append(audio)
