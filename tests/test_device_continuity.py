"""Tests para la continuidad de dispositivos de audio.

Verifica que el sistema de continuidad funciona correctamente en diferentes escenarios.
"""

from __future__ import annotations

import time
import numpy as np
import pytest
from unittest.mock import MagicMock, patch

from backend.voice.universal import (
    AudioDeviceCapabilities,
    DeviceType,
    PlatformType,
    RemoteAudioConfig,
    RemoteAudioFormat,
    RemoteAudioQuality,
    RemoteClientType,
    RemoteConnectionState,
)
from backend.voice.universal.continuity import (
    DeviceContinuityManager,
    DeviceContinuityConfig,
    DeviceProfile,
    DeviceState,
    FailoverStrategy,
)
from backend.voice.universal.remote_transport import (
    RemoteAudioTransportManager,
    WebSocketTransport,
    WebRTCTransport,
    AudioPacket,
    PacketType,
)


class TestDeviceContinuityManager:
    """Tests para el gestor de continuidad de dispositivos."""
    
    def test_initialization(self):
        """Verifica que el gestor se inicializa correctamente."""
        manager = DeviceContinuityManager()
        
        assert manager.is_running
        assert manager.get_current_input() is not None or manager.get_current_output() is not None
    
    def test_device_discovery(self):
        """Verifica que se pueden descubrir dispositivos."""
        manager = DeviceContinuityManager()
        
        input_devices = manager.get_input_devices()
        output_devices = manager.get_output_devices()
        
        assert isinstance(input_devices, list)
        assert isinstance(output_devices, list)
    
    def test_failover_strategy(self):
        """Verifica que se puede cambiar la estrategia de failover."""
        manager = DeviceContinuityManager()
        
        # Cambiar a estrategia de estabilidad
        manager.set_failover_strategy(FailoverStrategy.STABILITY)
        assert manager._config.failover_strategy == FailoverStrategy.STABILITY
        
        # Cambiar a estrategia de rendimiento
        manager.set_failover_strategy(FailoverStrategy.PERFORMANCE)
        assert manager._config.failover_strategy == FailoverStrategy.PERFORMANCE
    
    def test_device_priority(self):
        """Verifica que se puede establecer prioridad de dispositivos."""
        manager = DeviceContinuityManager()
        
        # Establecer prioridad
        manager.set_device_priority("test_device", 1)
        assert manager._config.device_priorities["test_device"] == 1
    
    def test_preferred_devices(self):
        """Verifica que se pueden establecer dispositivos preferidos."""
        manager = DeviceContinuityManager()
        
        # Establecer dispositivo preferido
        manager.set_preferred_input("preferred_input")
        assert manager._config.preferred_input_device == "preferred_input"
        
        manager.set_preferred_output("preferred_output")
        assert manager._config.preferred_output_device == "preferred_output"
    
    def test_device_change_handling(self):
        """Verifica que se manejan cambios de dispositivos."""
        manager = DeviceContinuityManager()
        
        # Simular cambio de dispositivo
        device = AudioDeviceCapabilities(
            stable_id="test|device",
            name="Test Device",
            device_type=DeviceType.INPUT,
            platform=PlatformType.WINDOWS,
            sample_rates=[16000, 48000],
            channels=[1, 2],
        )
        
        # El callback debe ser llamado
        callback_called = False
        def test_callback(event, profile):
            nonlocal callback_called
            callback_called = True
        
        manager.set_device_change_callback(test_callback)
        manager._on_device_change("added", device)
        
        assert callback_called
    
    def test_failover_callback(self):
        """Verifica que se puede registrar callback de failover."""
        manager = DeviceContinuityManager()
        
        callback_called = False
        def test_callback(old_device, new_device):
            nonlocal callback_called
            callback_called = True
        
        manager.set_failover_callback(test_callback)
        assert manager._failover_callback is not None
    
    def test_status(self):
        """Verifica que se puede obtener el estado."""
        manager = DeviceContinuityManager()
        
        status = manager.get_status()
        
        assert "state" in status
        assert "current_input" in status
        assert "current_output" in status
        assert "input_devices" in status
        assert "output_devices" in status
        assert "failover_count" in status
        assert "recovery_count" in status


class TestRemoteAudioTransport:
    """Tests para el transporte de audio remoto."""
    
    def test_websocket_transport(self):
        """Verifica que se puede crear un transporte WebSocket."""
        config = RemoteAudioConfig(transport="websocket")
        transport = WebSocketTransport(config)
        
        assert transport is not None
        assert not transport.is_connected
    
    def test_webrtc_transport(self):
        """Verifica que se puede crear un transporte WebRTC."""
        config = RemoteAudioConfig(transport="webrtc")
        transport = WebRTCTransport(config)
        
        assert transport is not None
        assert not transport.is_connected
    
    def test_transport_manager(self):
        """Verifica que se puede crear un gestor de transporte."""
        config = RemoteAudioConfig(transport="websocket")
        manager = RemoteAudioTransportManager(config)
        
        assert manager is not None
        assert not manager.is_connected
    
    def test_session_management(self):
        """Verifica que se pueden gestionar sesiones."""
        config = RemoteAudioConfig()
        manager = RemoteAudioTransportManager(config)
        
        # Crear sesión
        session_id = manager.create_session("client1", RemoteClientType.IOS)
        assert session_id != ""
        
        # Obtener sesión
        session = manager.get_session(session_id)
        assert session is not None
        assert session.client_id == "client1"
        assert session.client_type == RemoteClientType.IOS
        
        # Listar sesiones
        sessions = manager.list_sessions()
        assert len(sessions) == 1
        
        # Destruir sesión
        manager.destroy_session(session_id)
        assert manager.get_session(session_id) is None
    
    def test_audio_packet(self):
        """Verifica que se pueden crear paquetes de audio."""
        # Crear paquete
        audio_data = np.random.randn(16000).astype(np.float32) * 0.1
        packet = AudioPacket(
            session_id="test_session",
            packet_id=1,
            timestamp=time.time(),
            sequence_number=1,
            audio_data=audio_data.tobytes(),
            sample_rate=16000,
            channels=1,
            format=RemoteAudioFormat.PCM_FLOAT32,
            codec="raw_pcm",
        )
        
        # Convertir a bytes y de vuelta
        packet_bytes = packet.to_bytes()
        packet2 = AudioPacket.from_bytes(packet_bytes)
        
        assert packet2.session_id == packet.session_id
        assert packet2.packet_id == packet.packet_id
        assert packet2.sample_rate == packet.sample_rate
        assert packet2.channels == packet.channels
    
    def test_authentication(self):
        """Verifica que se puede autenticar una sesión."""
        config = RemoteAudioConfig()
        manager = RemoteAudioTransportManager(config)
        
        session_id = manager.create_session("client1", RemoteClientType.ANDROID)
        
        # Autenticar
        result = manager.authenticate(session_id, "test_token")
        assert result is True
        
        session = manager.get_session(session_id)
        assert session.authenticated is True
        assert session.auth_token == "test_token"
        assert session.state == RemoteConnectionState.AUTHENTICATED


class TestIntegration:
    """Tests de integración entre componentes."""
    
    def test_full_continuity_workflow(self):
        """Verifica el flujo completo de continuidad."""
        # 1. Crear gestor de continuidad
        manager = DeviceContinuityManager()
        
        # 2. Verificar dispositivos iniciales
        assert manager.get_current_input() is not None or manager.get_current_output() is not None
        
        # 3. Simular cambio de dispositivo
        device = AudioDeviceCapabilities(
            stable_id="test|new_device",
            name="New Device",
            device_type=DeviceType.INPUT,
            platform=PlatformType.WINDOWS,
            sample_rates=[16000, 48000],
            channels=[1, 2],
        )
        
        manager._on_device_change("added", device)
        
        # 4. Verificar que el dispositivo fue añadido
        input_devices = manager.get_input_devices()
        assert any(d.stable_id == "test|new_device" for d in input_devices)
        
        # 5. Detener gestor
        manager.stop()
        assert not manager.is_running
    
    def test_remote_audio_workflow(self):
        """Verifica el flujo completo de audio remoto."""
        import asyncio
        
        # 1. Crear gestor de transporte
        config = RemoteAudioConfig(transport="websocket")
        manager = RemoteAudioTransportManager(config)
        
        # 2. Crear sesión
        session_id = manager.create_session("test_client", RemoteClientType.IOS)
        assert session_id != ""
        
        # 3. Autenticar
        result = manager.authenticate(session_id, "auth_token")
        assert result is True
        
        # 4. Enviar audio
        audio = np.random.randn(16000).astype(np.float32) * 0.1
        # Simular envío (no conectado)
        # result = await manager.send_audio(session_id, audio, 16000)
        # assert result is False  # No conectado
        
        # 5. Añadir audio al buffer para recibir
        manager.add_audio_to_buffer(session_id, audio)
        received = asyncio.run(manager.receive_audio(session_id))
        assert received is not None
        assert received.shape == audio.shape
        
        # 6. Destruir sesión
        manager.destroy_session(session_id)
        assert manager.get_session(session_id) is None
    
    def test_failover_scenario(self):
        """Verifica el escenario de failover."""
        manager = DeviceContinuityManager()
        
        # Simular dispositivo actual
        current_device = DeviceProfile(
            stable_id="current_device",
            name="Current Device",
            device_type=DeviceType.INPUT,
            platform=PlatformType.WINDOWS,
            sample_rates=[16000],
            channels=[1],
            is_available=True,
        )
        
        manager._current_input = current_device
        
        # Simular failover
        new_device = DeviceProfile(
            stable_id="new_device",
            name="New Device",
            device_type=DeviceType.INPUT,
            platform=PlatformType.WINDOWS,
            sample_rates=[16000],
            channels=[1],
            is_available=True,
        )
        
        manager._input_devices["new_device"] = new_device
        
        # Forzar failover
        manager._initiate_failover()
        
        # Verificar que el failover se registró
        status = manager.get_status()
        assert status["failover_count"] > 0
