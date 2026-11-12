"""Tests para la capa universal de hardware y dispositivos.

Verifica que todos los componentes universales funcionan correctamente
en diferentes escenarios simulados.
"""

from __future__ import annotations

import numpy as np
import pytest
from unittest.mock import MagicMock, patch

from backend.voice.universal import (
    AudioDeviceCapabilities,
    AudioFormat,
    CapabilityStatus,
    DeviceType,
    EnvironmentInfo,
    PlatformType,
    RemoteAudioConfig,
    RemoteAudioFormat,
    RemoteAudioQuality,
    RemoteClientType,
    RemoteConnectionState,
    RuntimeProfile,
)
from backend.voice.universal.environment import SystemEnvironmentDiscovery
from backend.voice.universal.hardware import SystemHardwareCapabilityProvider
from backend.voice.universal.discovery import (
    SystemAudioDeviceDiscovery,
    AudioCapabilityInspector,
)
from backend.voice.universal.hotplug import SystemAudioHotplugMonitor
from backend.voice.universal.profiles import SystemRuntimeProfileManager
from backend.voice.universal.remote_audio import (
    MockRemoteAudioSource,
    RemoteAudioSession,
)
from backend.voice.universal.manager import UniversalAudioManager


class TestEnvironmentDiscovery:
    """Tests para descubrimiento del entorno."""
    
    def test_discover_environment(self):
        """Verifica que se puede descubrir el entorno."""
        discovery = SystemEnvironmentDiscovery()
        env = discovery.discover_environment()
        
        assert env is not None
        assert env.platform in [PlatformType.WINDOWS, PlatformType.LINUX, PlatformType.MACOS]
        assert env.cpu_count > 0
        assert env.total_memory_gb > 0
        assert env.total_disk_gb > 0
    
    def test_check_permissions(self):
        """Verifica que se pueden comprobar permisos."""
        discovery = SystemEnvironmentDiscovery()
        permissions = discovery.check_permissions()
        
        assert "microphone" in permissions
        assert "camera" in permissions
        assert permissions["microphone"] in [
            CapabilityStatus.AVAILABLE,
            CapabilityStatus.UNAVAILABLE,
            CapabilityStatus.NOT_CHECKED,
            CapabilityStatus.ERROR,
        ]
    
    def test_check_dependencies(self):
        """Verifica que se pueden comprobar dependencias."""
        discovery = SystemEnvironmentDiscovery()
        dependencies = discovery.check_dependencies()
        
        assert "sounddevice" in dependencies
        assert "numpy" in dependencies
        assert "psutil" in dependencies


class TestHardwareCapabilityProvider:
    """Tests para proveedor de capacidades de hardware."""
    
    def test_get_cpu_info(self):
        """Verifica que se puede obtener información de CPU."""
        provider = SystemHardwareCapabilityProvider()
        cpu_info = provider.get_cpu_info()
        
        assert cpu_info["count_logical"] > 0
        assert cpu_info["count_physical"] > 0
        assert cpu_info["name"] != ""
    
    def test_get_memory_info(self):
        """Verifica que se puede obtener información de memoria."""
        provider = SystemHardwareCapabilityProvider()
        mem_info = provider.get_memory_info()
        
        assert mem_info["total_bytes"] > 0
        assert mem_info["available_bytes"] > 0
        assert mem_info["total_gb"] > 0
    
    def test_get_gpu_info(self):
        """Verifica que se puede obtener información de GPU."""
        provider = SystemHardwareCapabilityProvider()
        gpu_info = provider.get_gpu_info()
        
        # GPU puede o no estar disponible
        assert "available" in gpu_info
        assert "name" in gpu_info
    
    def test_get_storage_info(self):
        """Verifica que se puede obtener información de almacenamiento."""
        provider = SystemHardwareCapabilityProvider()
        storage_info = provider.get_storage_info()
        
        assert storage_info["total_bytes"] > 0
        assert storage_info["free_bytes"] > 0


class TestAudioDeviceDiscovery:
    """Tests para descubrimiento de dispositivos de audio."""
    
    def test_discover_input_devices(self):
        """Verifica que se pueden descubrir dispositivos de entrada."""
        discovery = SystemAudioDeviceDiscovery()
        devices = discovery.discover_input_devices()
        
        assert isinstance(devices, list)
        for device in devices:
            assert device.device_type in [DeviceType.INPUT, DeviceType.INPUT_OUTPUT]
            assert device.stable_id != ""
            assert device.name != ""
    
    def test_discover_output_devices(self):
        """Verifica que se pueden descubrir dispositivos de salida."""
        discovery = SystemAudioDeviceDiscovery()
        devices = discovery.discover_output_devices()
        
        assert isinstance(devices, list)
        for device in devices:
            assert device.device_type in [DeviceType.OUTPUT, DeviceType.INPUT_OUTPUT]
            assert device.stable_id != ""
            assert device.name != ""
    
    def test_discover_all_devices(self):
        """Verifica que se pueden descubrir todos los dispositivos."""
        discovery = SystemAudioDeviceDiscovery()
        devices = discovery.discover_all_devices()
        
        assert isinstance(devices, list)
        assert len(devices) > 0
        for device in devices:
            assert device.stable_id != ""
            assert device.name != ""


class TestAudioCapabilityInspector:
    """Tests para inspección de capacidades de dispositivos."""
    
    def test_inspect_device(self):
        """Verifica que se puede inspeccionar un dispositivo."""
        inspector = AudioCapabilityInspector()
        devices = inspector.inspect_all_devices()
        
        assert isinstance(devices, list)
        for device in devices:
            assert device.stable_id != ""
            assert device.name != ""
            assert len(device.sample_rates) > 0
            assert len(device.channels) > 0
    
    def test_test_device(self):
        """Verifica que se puede probar un dispositivo."""
        inspector = AudioCapabilityInspector()
        devices = inspector.inspect_all_devices()
        
        if devices:
            device = devices[0]
            result = inspector.test_device(device.stable_id)
            
            assert "stable_id" in result
            assert "available" in result
            assert "can_capture" in result
            assert "can_play" in result


class TestAudioHotplugMonitor:
    """Tests para monitoreo de hotplug de dispositivos."""
    
    def test_start_stop_monitoring(self):
        """Verifica que se puede iniciar y detener el monitoreo."""
        monitor = SystemAudioHotplugMonitor(poll_interval_s=0.1)
        
        assert not monitor.is_monitoring
        monitor.start_monitoring()
        assert monitor.is_monitoring
        monitor.stop_monitoring()
        assert not monitor.is_monitoring
    
    def test_add_remove_listener(self):
        """Verifica que se pueden añadir y eliminar listeners."""
        monitor = SystemAudioHotplugMonitor(poll_interval_s=0.1)
        
        callback = MagicMock()
        monitor.add_listener(callback)
        
        # Simular evento
        device = AudioDeviceCapabilities(
            stable_id="test|device",
            name="Test Device",
            device_type=DeviceType.INPUT,
            platform=PlatformType.WINDOWS,
        )
        monitor._notify_listeners("added", device)
        
        callback.assert_called_once_with("added", device)
        
        monitor.remove_listener(callback)


class TestRuntimeProfileManager:
    """Tests para gestión de perfiles de ejecución."""
    
    def test_generate_profile(self):
        """Verifica que se puede generar un perfil."""
        manager = SystemRuntimeProfileManager()
        
        env = EnvironmentInfo(
            platform=PlatformType.WINDOWS,
            platform_version="10.0",
            architecture="AMD64",
            cpu_count=8,
            cpu_name="Test CPU",
            total_memory_gb=16.0,
            available_memory_gb=8.0,
            total_disk_gb=500.0,
            available_disk_gb=200.0,
        )
        
        profile = manager.generate_profile(env)
        
        assert profile is not None
        assert profile.profile_id != ""
        assert profile.profile_name != ""
        assert profile.sample_rate == 16000
        assert profile.block_size == 512
    
    def test_save_load_profile(self):
        """Verifica que se puede guardar y cargar un perfil."""
        manager = SystemRuntimeProfileManager()
        
        env = EnvironmentInfo(
            platform=PlatformType.WINDOWS,
            platform_version="10.0",
            architecture="AMD64",
            cpu_count=8,
            cpu_name="Test CPU",
            total_memory_gb=16.0,
            available_memory_gb=8.0,
            total_disk_gb=500.0,
            available_disk_gb=200.0,
        )
        
        profile = manager.generate_profile(env)
        profile_id = profile.profile_id
        
        # Cargar perfil
        loaded = manager.load_profile(profile_id)
        assert loaded is not None
        assert loaded.profile_id == profile_id
    
    def test_list_profiles(self):
        """Verifica que se pueden listar perfiles."""
        manager = SystemRuntimeProfileManager()
        
        profiles = manager.list_profiles()
        assert isinstance(profiles, list)


class TestRemoteAudioSource:
    """Tests para fuentes de audio remotas."""
    
    def test_connect_disconnect(self):
        """Verifica que se puede conectar y desconectar un cliente."""
        source = MockRemoteAudioSource()
        
        session_id = source.connect("client1", RemoteClientType.IOS)
        assert session_id != ""
        
        session = source.get_session(session_id)
        assert session is not None
        assert session.client_id == "client1"
        assert session.client_type == RemoteClientType.IOS
        assert session.state == RemoteConnectionState.CONNECTED
        
        source.disconnect(session_id)
        assert source.get_session(session_id) is None
    
    def test_send_receive_audio(self):
        """Verifica que se puede enviar y recibir audio."""
        source = MockRemoteAudioSource()
        
        session_id = source.connect("client1", RemoteClientType.ANDROID)
        
        # Enviar audio
        audio = np.random.randn(16000).astype(np.float32) * 0.1
        source.send_audio(session_id, audio, 16000)
        
        # Verificar estadísticas
        session = source.get_session(session_id)
        assert session.packets_received == 1
        assert session.bytes_received == audio.nbytes
        
        # Añadir audio al buffer para recibir
        source.add_audio_to_buffer(session_id, audio)
        received = source.receive_audio(session_id)
        assert received is not None
        assert received.shape == audio.shape
    
    def test_authenticate(self):
        """Verifica que se puede autenticar una sesión."""
        source = MockRemoteAudioSource()
        
        session_id = source.connect("client1", RemoteClientType.IOS)
        
        # Autenticar
        result = source.authenticate(session_id, "test_token")
        assert result is True
        
        session = source.get_session(session_id)
        assert session.authenticated is True
        assert session.auth_token == "test_token"
        assert session.state == RemoteConnectionState.AUTHENTICATED


class TestUniversalAudioManager:
    """Tests para el administrador universal de audio."""
    
    def test_initialization(self):
        """Verifica que el administrador se inicializa correctamente."""
        manager = UniversalAudioManager()
        
        assert manager.get_environment() is not None
        assert manager.get_profile() is not None
    
    def test_discover_devices(self):
        """Verifica que se pueden descubrir dispositivos."""
        manager = UniversalAudioManager()
        
        devices = manager.discover_devices()
        
        assert "input" in devices
        assert "output" in devices
        assert "all" in devices
        assert isinstance(devices["input"], list)
        assert isinstance(devices["output"], list)
        assert isinstance(devices["all"], list)
    
    def test_refresh_environment(self):
        """Verifica que se puede refrescar el entorno."""
        manager = UniversalAudioManager()
        
        env1 = manager.get_environment()
        env2 = manager.refresh_environment()
        
        assert env1 is not None
        assert env2 is not None
        assert env1.platform == env2.platform
    
    def test_remote_client_connection(self):
        """Verifica que se puede conectar un cliente remoto."""
        manager = UniversalAudioManager()
        
        session_id = manager.connect_remote_client(
            "client1", 
            RemoteClientType.IOS
        )
        
        assert session_id != ""
        
        # Desconectar
        manager.disconnect_remote_client(session_id)


class TestIntegration:
    """Tests de integración entre componentes."""
    
    def test_full_workflow(self):
        """Verifica el flujo completo de trabajo."""
        # 1. Crear administrador
        manager = UniversalAudioManager()
        
        # 2. Descubrir entorno
        env = manager.get_environment()
        assert env is not None
        
        # 3. Obtener perfil
        profile = manager.get_profile()
        assert profile is not None
        
        # 4. Descubrir dispositivos
        devices = manager.discover_devices()
        assert len(devices["all"]) > 0
        
        # 5. Conectar cliente remoto
        session_id = manager.connect_remote_client(
            "test_client", 
            RemoteClientType.ANDROID
        )
        assert session_id != ""
        
        # 6. Desconectar cliente
        manager.disconnect_remote_client(session_id)
        
        # 7. Cerrar administrador
        manager.close()
    
    def test_device_change_handling(self):
        """Verifica el manejo de cambios de dispositivos."""
        manager = UniversalAudioManager()
        
        # Simular cambio de dispositivo
        device = AudioDeviceCapabilities(
            stable_id="test|device",
            name="Test Device",
            device_type=DeviceType.INPUT,
            platform=PlatformType.WINDOWS,
        )
        
        # El callback debe ser llamado
        callback_called = False
        def test_callback(event, dev):
            nonlocal callback_called
            callback_called = True
        
        manager.set_device_change_callback(test_callback)
        manager._on_device_change("added", device)
        
        assert callback_called
