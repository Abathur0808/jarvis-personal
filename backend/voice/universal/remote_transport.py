"""Transporte de audio remoto para clientes móviles.

Implementa WebSocket y WebRTC para streaming de audio en tiempo real.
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

from backend.voice.universal import (
    RemoteAudioConfig,
    RemoteAudioFormat,
    RemoteAudioQuality,
    RemoteClientType,
    RemoteConnectionState,
    RemoteAudioSession,
)


class TransportType(Enum):
    """Tipos de transporte disponibles."""
    WEBSOCKET = "websocket"
    WEBRTC = "webrtc"
    UDP = "udp"


class PacketType(Enum):
    """Tipos de paquetes de audio."""
    AUDIO = "audio"
    CONTROL = "control"
    AUTH = "auth"
    HEARTBEAT = "heartbeat"


@dataclass
class AudioPacket:
    """Paquete de audio para transporte."""
    
    # Identificación
    session_id: str
    packet_id: int
    timestamp: float
    sequence_number: int
    
    # Audio
    audio_data: bytes
    sample_rate: int
    channels: int
    format: RemoteAudioFormat
    codec: str
    
    # Metadatos
    packet_type: PacketType = PacketType.AUDIO
    is_keyframe: bool = False
    duration_ms: float = 0.0
    
    # Estado
    sent_at: float = field(default_factory=time.time)
    received_at: float | None = None
    
    def to_bytes(self) -> bytes:
        """Convierte el paquete a bytes para transmisión."""
        # En una implementación real, aquí se serializaría el paquete
        # Por ahora, simulamos con JSON + audio data
        header = {
            "session_id": self.session_id,
            "packet_id": self.packet_id,
            "timestamp": self.timestamp,
            "sequence_number": self.sequence_number,
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "format": self.format.value,
            "codec": self.codec,
            "packet_type": self.packet_type.value,
            "is_keyframe": self.is_keyframe,
            "duration_ms": self.duration_ms,
        }
        
        header_bytes = json.dumps(header).encode('utf-8')
        header_len = len(header_bytes).to_bytes(4, 'big')
        
        return header_len + header_bytes + self.audio_data
    
    @classmethod
    def from_bytes(cls, data: bytes) -> "AudioPacket":
        """Crea un paquete desde bytes recibidos."""
        # Leer longitud del header
        header_len = int.from_bytes(data[:4], 'big')
        header_bytes = data[4:4+header_len]
        audio_data = data[4+header_len:]
        
        header = json.loads(header_bytes.decode('utf-8'))
        
        return cls(
            session_id=header["session_id"],
            packet_id=header["packet_id"],
            timestamp=header["timestamp"],
            sequence_number=header["sequence_number"],
            audio_data=audio_data,
            sample_rate=header["sample_rate"],
            channels=header["channels"],
            format=RemoteAudioFormat(header["format"]),
            codec=header["codec"],
            packet_type=PacketType(header["packet_type"]),
            is_keyframe=header["is_keyframe"],
            duration_ms=header["duration_ms"],
        )


class WebSocketTransport:
    """Transporte WebSocket para audio remoto."""
    
    def __init__(self, config: RemoteAudioConfig) -> None:
        self._config = config
        self._connected = False
        self._websocket = None
        self._receive_callback: Callable[[bytes], None] | None = None
        self._packet_counter = 0
        self._sequence_counter = 0
    
    async def connect(self, host: str, port: int) -> bool:
        """Conecta al servidor WebSocket."""
        try:
            # En una implementación real, usaría websockets library
            # Por ahora, simulamos la conexión
            self._connected = True
            return True
        except Exception:
            self._connected = False
            return False
    
    async def disconnect(self) -> None:
        """Desconecta del servidor."""
        self._connected = False
        self._websocket = None
    
    async def send_audio(
        self, 
        session_id: str, 
        audio: np.ndarray, 
        sample_rate: int
    ) -> bool:
        """Envía audio por WebSocket."""
        if not self._connected:
            return False
        
        try:
            # Convertir audio a bytes
            audio_bytes = audio.tobytes()
            
            # Crear paquete
            packet = AudioPacket(
                session_id=session_id,
                packet_id=self._packet_counter,
                timestamp=time.time(),
                sequence_number=self._sequence_counter,
                audio_data=audio_bytes,
                sample_rate=sample_rate,
                channels=1,
                format=RemoteAudioFormat.PCM_FLOAT32,
                codec="raw_pcm",
            )
            
            self._packet_counter += 1
            self._sequence_counter += 1
            
            # Enviar paquete
            packet_bytes = packet.to_bytes()
            # En implementación real: await self._websocket.send(packet_bytes)
            
            return True
        except Exception:
            return False
    
    async def receive_audio(self) -> bytes | None:
        """Recibe audio del servidor."""
        if not self._connected:
            return None
        
        try:
            # En implementación real: data = await self._websocket.recv()
            # Por ahora, simulamos
            return None
        except Exception:
            return None
    
    def set_receive_callback(self, callback: Callable[[bytes], None]) -> None:
        """Establece callback para audio recibido."""
        self._receive_callback = callback
    
    @property
    def is_connected(self) -> bool:
        """Verifica si está conectado."""
        return self._connected


class WebRTCTransport:
    """Transporte WebRTC para audio remoto."""
    
    def __init__(self, config: RemoteAudioConfig) -> None:
        self._config = config
        self._connected = False
        self._peer_connection = None
        self._data_channel = None
        self._receive_callback: Callable[[bytes], None] | None = None
        self._packet_counter = 0
        self._sequence_counter = 0
    
    async def connect(self, host: str, port: int) -> bool:
        """Conecta al servidor WebRTC."""
        try:
            # En una implementación real, usaría aiortc o similar
            # Por ahora, simulamos la conexión
            self._connected = True
            return True
        except Exception:
            self._connected = False
            return False
    
    async def disconnect(self) -> None:
        """Desconecta del servidor."""
        self._connected = False
        self._peer_connection = None
        self._data_channel = None
    
    async def send_audio(
        self, 
        session_id: str, 
        audio: np.ndarray, 
        sample_rate: int
    ) -> bool:
        """Envía audio por WebRTC."""
        if not self._connected:
            return False
        
        try:
            # Convertir audio a bytes
            audio_bytes = audio.tobytes()
            
            # Crear paquete
            packet = AudioPacket(
                session_id=session_id,
                packet_id=self._packet_counter,
                timestamp=time.time(),
                sequence_number=self._sequence_counter,
                audio_data=audio_bytes,
                sample_rate=sample_rate,
                channels=1,
                format=RemoteAudioFormat.PCM_FLOAT32,
                codec="raw_pcm",
            )
            
            self._packet_counter += 1
            self._sequence_counter += 1
            
            # Enviar paquete
            packet_bytes = packet.to_bytes()
            # En implementación real: await self._data_channel.send(packet_bytes)
            
            return True
        except Exception:
            return False
    
    async def receive_audio(self) -> bytes | None:
        """Recibe audio del servidor."""
        if not self._connected:
            return None
        
        try:
            # En implementación real: data = await self._data_channel.recv()
            # Por ahora, simulamos
            return None
        except Exception:
            return None
    
    def set_receive_callback(self, callback: Callable[[bytes], None]) -> None:
        """Establece callback para audio recibido."""
        self._receive_callback = callback
    
    @property
    def is_connected(self) -> bool:
        """Verifica si está conectado."""
        return self._connected


class RemoteAudioTransportManager:
    """Gestor de transporte de audio remoto."""
    
    def __init__(self, config: RemoteAudioConfig) -> None:
        self._config = config
        self._transport: WebSocketTransport | WebRTCTransport | None = None
        self._sessions: dict[str, RemoteAudioSession] = {}
        self._audio_buffers: dict[str, list[np.ndarray]] = {}
        self._connected = False
        
        # Inicializar transporte según configuración
        if config.transport == "websocket":
            self._transport = WebSocketTransport(config)
        elif config.transport == "webrtc":
            self._transport = WebRTCTransport(config)
        else:
            # Default a WebSocket
            self._transport = WebSocketTransport(config)
    
    async def connect(self, host: str, port: int) -> bool:
        """Conecta al servidor."""
        if self._transport is None:
            return False
        
        success = await self._transport.connect(host, port)
        if success:
            self._connected = True
        return success
    
    async def disconnect(self) -> None:
        """Desconecta del servidor."""
        if self._transport:
            await self._transport.disconnect()
        self._connected = False
        self._sessions.clear()
        self._audio_buffers.clear()
    
    def create_session(
        self, 
        client_id: str, 
        client_type: RemoteClientType
    ) -> str:
        """Crea una nueva sesión de audio remoto."""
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
    
    def destroy_session(self, session_id: str) -> None:
        """Destruye una sesión."""
        if session_id in self._sessions:
            del self._sessions[session_id]
            del self._audio_buffers[session_id]
    
    async def send_audio(
        self, 
        session_id: str, 
        audio: np.ndarray, 
        sample_rate: int
    ) -> bool:
        """Envía audio a un cliente remoto."""
        if not self._connected or self._transport is None:
            return False
        
        if session_id not in self._sessions:
            return False
        
        session = self._sessions[session_id]
        session.packets_received += 1
        session.bytes_received += audio.nbytes
        session.last_packet_time = time.time()
        session.last_activity = time.time()
        
        return await self._transport.send_audio(session_id, audio, sample_rate)
    
    async def receive_audio(self, session_id: str) -> np.ndarray | None:
        """Recibe audio de un cliente remoto."""
        if session_id not in self._audio_buffers:
            return None
        
        buffer = self._audio_buffers[session_id]
        if not buffer:
            return None
        
        return buffer.pop(0)
    
    def add_audio_to_buffer(self, session_id: str, audio: np.ndarray) -> None:
        """Añade audio al buffer de una sesión (para testing)."""
        if session_id in self._audio_buffers:
            self._audio_buffers[session_id].append(audio)
    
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
    
    @property
    def is_connected(self) -> bool:
        """Verifica si está conectado."""
        return self._connected
    
    def get_config(self) -> RemoteAudioConfig:
        """Obtiene la configuración actual."""
        return self._config
    
    def set_config(self, config: RemoteAudioConfig) -> None:
        """Establece la configuración."""
        self._config = config
        # Reinicializar transporte si cambió el tipo
        if config.transport == "websocket":
            self._transport = WebSocketTransport(config)
        elif config.transport == "webrtc":
            self._transport = WebRTCTransport(config)
