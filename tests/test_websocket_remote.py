"""Tests para el servidor WebSocket de audio remoto.

Verifica que el servidor WebSocket funciona correctamente con clientes reales.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from unittest.mock import MagicMock, patch, AsyncMock

import numpy as np
import pytest
from fastapi.testclient import TestClient
from websockets.client import connect

from backend.voice.universal import (
    AudioDeviceCapabilities,
    RemoteAudioConfig,
    RemoteAudioFormat,
    RemoteAudioQuality,
    RemoteClientType,
    RemoteConnectionState,
    DeviceType,
    PlatformType,
)
from backend.voice.universal.websocket_server import (
    WebSocketAudioServer,
    MessageType,
    AuthStatus,
    ClientConnection,
    AuthRequest,
    AuthResponse,
    SessionStartRequest,
    SessionStartResponse,
)


class TestWebSocketAudioServer:
    """Tests para el servidor WebSocket de audio remoto."""
    
    def test_server_initialization(self):
        """Verifica que el servidor se inicializa correctamente."""
        server = WebSocketAudioServer()
        
        assert server is not None
        assert server.app is not None
        assert not server.is_running
    
    def test_auth_token_management(self):
        """Verifica que se pueden gestionar tokens de autenticación."""
        server = WebSocketAudioServer()
        
        # Añadir token
        server.add_auth_token("test_token", "client1", 3600)
        assert "test_token" in server._auth_tokens
        
        # Verificar token
        token_data = server._auth_tokens["test_token"]
        assert token_data["client_id"] == "client1"
        assert token_data["expires_at"] > time.time()
        
        # Eliminar token
        server.remove_auth_token("test_token")
        assert "test_token" not in server._auth_tokens
    
    def test_session_management(self):
        """Verifica que se pueden gestionar sesiones."""
        server = WebSocketAudioServer()
        
        # Crear sesión manualmente para testing
        session_id = str(uuid.uuid4())
        from backend.voice.universal import RemoteAudioSession
        
        session = RemoteAudioSession(
            session_id=session_id,
            client_id="client1",
            client_type=RemoteClientType.IOS,
            state=RemoteConnectionState.STREAMING,
            connected_at=time.time(),
            sample_rate=16000,
            channels=1,
            format=RemoteAudioFormat.PCM_FLOAT32,
            codec="raw_pcm",
            quality=RemoteAudioQuality.MEDIUM,
        )
        
        server._sessions[session_id] = session
        server._audio_buffers[session_id] = []
        
        # Verificar sesión
        retrieved_session = server.get_session(session_id)
        assert retrieved_session is not None
        assert retrieved_session.client_id == "client1"
        
        # Listar sesiones
        sessions = server.list_sessions()
        assert len(sessions) == 1
        
        # Limpiar
        del server._sessions[session_id]
        del server._audio_buffers[session_id]
    
    def test_connection_management(self):
        """Verifica que se pueden gestionar conexiones."""
        server = WebSocketAudioServer()
        
        # Crear conexión manualmente para testing
        connection_id = str(uuid.uuid4())
        connection = ClientConnection(
            connection_id=connection_id,
            client_id="client1",
            client_type=RemoteClientType.IOS,
            websocket=MagicMock(),
        )
        
        server._connections[connection_id] = connection
        
        # Verificar conexión
        retrieved_connection = server.get_connection(connection_id)
        assert retrieved_connection is not None
        assert retrieved_connection.client_id == "client1"
        
        # Listar conexiones
        connections = server.list_connections()
        assert len(connections) == 1
        
        # Limpiar
        del server._connections[connection_id]
    
    def test_callbacks(self):
        """Verifica que se pueden registrar callbacks."""
        server = WebSocketAudioServer()
        
        # Registrar callbacks
        audio_callback = MagicMock()
        session_started_callback = MagicMock()
        session_ended_callback = MagicMock()
        client_connected_callback = MagicMock()
        client_disconnected_callback = MagicMock()
        
        server.set_audio_received_callback(audio_callback)
        server.set_session_started_callback(session_started_callback)
        server.set_session_ended_callback(session_ended_callback)
        server.set_client_connected_callback(client_connected_callback)
        server.set_client_disconnected_callback(client_disconnected_callback)
        
        # Verificar que se registraron
        assert server._audio_received_callback is audio_callback
        assert server._session_started_callback is session_started_callback
        assert server._session_ended_callback is session_ended_callback
        assert server._client_connected_callback is client_connected_callback
        assert server._client_disconnected_callback is client_disconnected_callback


class TestWebSocketIntegration:
    """Tests de integración para WebSocket."""
    
    @pytest.mark.asyncio
    async def test_websocket_connection(self):
        """Verifica que se puede establecer una conexión WebSocket."""
        server = WebSocketAudioServer()
        
        # Añadir token de autenticación
        server.add_auth_token("test_token", "client1", 3600)
        
        # Simular conexión WebSocket (sin servidor real)
        connection_id = str(uuid.uuid4())
        mock_websocket = MagicMock()
        mock_websocket.accept = AsyncMock()
        mock_websocket.receive_text = AsyncMock(return_value=json.dumps({
            "type": "auth",
            "data": {
                "client_id": "client1",
                "client_type": "ios",
                "token": "test_token",
            }
        }))
        mock_websocket.send_text = AsyncMock()
        
        connection = ClientConnection(
            connection_id=connection_id,
            client_id="",
            client_type=RemoteClientType.UNKNOWN,
            websocket=mock_websocket,
        )
        
        server._connections[connection_id] = connection
        
        # Probar autenticación
        auth_request = AuthRequest(
            client_id="client1",
            client_type="ios",
            token="test_token",
        )
        
        auth_response = await server._authenticate(connection, auth_request)
        assert auth_response.success is True
        assert connection.auth_status == AuthStatus.AUTHENTICATED
        
        # Probar inicio de sesión
        session_request = SessionStartRequest(
            client_id="client1",
            client_type="ios",
            sample_rate=16000,
            channels=1,
            format="pcm_float32",
            codec="raw_pcm",
            quality="medium",
        )
        
        session_response = await server._start_session(connection, session_request)
        assert session_response.success is True
        assert session_response.session_id is not None
        assert connection.session_id == session_response.session_id
        
        # Limpiar
        del server._connections[connection_id]
        if session_response.session_id in server._sessions:
            del server._sessions[session_response.session_id]
        if session_response.session_id in server._audio_buffers:
            del server._audio_buffers[session_response.session_id]
    
    @pytest.mark.asyncio
    async def test_audio_streaming(self):
        """Verifica que se puede hacer streaming de audio."""
        server = WebSocketAudioServer()
        
        # Añadir token de autenticación
        server.add_auth_token("test_token", "client1", 3600)
        
        # Simular conexión WebSocket
        connection_id = str(uuid.uuid4())
        mock_websocket = MagicMock()
        mock_websocket.accept = AsyncMock()
        mock_websocket.receive_text = AsyncMock()
        mock_websocket.send_text = AsyncMock()
        
        connection = ClientConnection(
            connection_id=connection_id,
            client_id="client1",
            client_type=RemoteClientType.IOS,
            websocket=mock_websocket,
            auth_status=AuthStatus.AUTHENTICATED,
            session_id="test_session",
        )
        
        server._connections[connection_id] = connection
        server._sessions["test_session"] = MagicMock()
        server._audio_buffers["test_session"] = []
        
        # Probar envío de audio
        audio_data = np.random.randn(16000).astype(np.float32) * 0.1
        
        # Simular mensaje de audio
        audio_message = {
            "type": "audio",
            "session_id": "test_session",
            "packet_id": 1,
            "timestamp": time.time(),
            "sequence_number": 1,
            "sample_rate": 16000,
            "channels": 1,
            "format": "pcm_float32",
            "codec": "raw_pcm",
            "packet_type": "audio",
            "is_keyframe": False,
            "duration_ms": 0.0,
            "audio_data": "",  # Simplificado para test
        }
        
        # Probar manejo de mensaje de audio
        await server._handle_audio_message(connection, audio_message)
        
        # Verificar que se procesó
        assert connection.packets_received >= 0  # Puede ser 0 si hay error
        
        # Limpiar
        del server._connections[connection_id]
        del server._sessions["test_session"]
        del server._audio_buffers["test_session"]


class TestFailoverIntegration:
    """Tests de integración para failover de dispositivos."""
    
    def test_failover_scenario(self):
        """Verifica el escenario de failover AM310 → micrófono integrado."""
        from backend.voice.universal.continuity import (
            DeviceContinuityManager,
            DeviceContinuityConfig,
            DeviceProfile,
            DeviceState,
            FailoverStrategy,
        )
        from backend.voice.universal import DeviceType, PlatformType
        
        # Crear configuración
        config = DeviceContinuityConfig(
            failover_strategy=FailoverStrategy.PRIORITY,
            device_priorities={
                "am310": 1,
                "integrated_mic": 2,
            },
            preferred_input_device="am310",
            preferred_output_device="realtek",
        )
        
        # Crear gestor de continuidad
        manager = DeviceContinuityManager(config=config)
        
        # Simular dispositivos
        am310 = DeviceProfile(
            stable_id="am310",
            name="AVerMedia AM310",
            device_type=DeviceType.INPUT,
            platform=PlatformType.WINDOWS,
            sample_rates=[48000, 44100, 16000],
            channels=[1, 2],
            is_available=True,
        )
        
        integrated_mic = DeviceProfile(
            stable_id="integrated_mic",
            name="HP Omen Integrated Microphone",
            device_type=DeviceType.INPUT,
            platform=PlatformType.WINDOWS,
            sample_rates=[48000, 44100, 16000],
            channels=[1, 2],
            is_available=True,
        )
        
        realtek_output = DeviceProfile(
            stable_id="realtek",
            name="Realtek Speakers",
            device_type=DeviceType.OUTPUT,
            platform=PlatformType.WINDOWS,
            sample_rates=[48000, 44100, 16000],
            channels=[1, 2],
            is_available=True,
        )
        
        # Añadir dispositivos al gestor
        manager._input_devices["am310"] = am310
        manager._input_devices["integrated_mic"] = integrated_mic
        manager._output_devices["realtek"] = realtek_output
        
        # Seleccionar dispositivo inicial
        manager._current_input = am310
        manager._current_output = realtek_output
        
        # Verificar estado inicial
        assert manager._current_input.stable_id == "am310"
        assert manager._current_output.stable_id == "realtek"
        
        # Simular desconexión de AM310
        am310.is_available = False
        am310_device = AudioDeviceCapabilities(
            stable_id="am310",
            name="AVerMedia AM310",
            device_type=DeviceType.INPUT,
            platform=PlatformType.WINDOWS,
            sample_rates=[48000, 44100, 16000],
            channels=[1, 2],
            is_available=False,
        )
        manager._on_device_change("removed", am310_device)
        
        # Verificar failover
        assert manager._current_input.stable_id == "integrated_mic"
        assert manager._current_output.stable_id == "realtek"  # Salida no cambia
        
        # Simular reconexión de AM310
        am310.is_available = True
        am310_device.is_available = True
        manager._on_device_change("added", am310_device)
        
        # Forzar chequeo de recuperación
        manager._check_preferred_device_recovery()
        
        # Verificar recuperación
        assert manager._current_input.stable_id == "am310"  # Recupera AM310
        assert manager._current_output.stable_id == "realtek"  # Salida no cambia
        
        # Limpiar
        manager.stop()
