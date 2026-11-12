"""Administrador universal de audio.

Integra todos los componentes de la capa universal para proporcionar
gestión de audio adaptable al entorno.
"""

from __future__ import annotations

import time
from typing import Any, Callable

import numpy as np

from backend.voice.universal import (
    AudioDeviceCapabilities,
    AudioInputAdapter,
    AudioOutputAdapter,
    EnvironmentInfo,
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
    RemoteAudioSource,
    RemoteAudioConfig,
    RemoteClientType,
    MockRemoteAudioSource,
)


class UniversalAudioManager:
    """Administrador universal de audio que adapta al entorno."""
    
    def __init__(
        self,
        *,
        sample_rate: int = 16000,
        block_size: int = 512,
        input_device: str | None = None,
        output_device: str | None = None,
    ) -> None:
        # Componentes universales
        self._environment_discovery = SystemEnvironmentDiscovery()
        self._hardware_provider = SystemHardwareCapabilityProvider()
        self._device_discovery = SystemAudioDeviceDiscovery()
        self._capability_inspector = AudioCapabilityInspector(self._device_discovery)
        self._hotplug_monitor = SystemAudioHotplugMonitor(self._device_discovery)
        self._profile_manager = SystemRuntimeProfileManager()
        
        # Estado
        self._environment: EnvironmentInfo | None = None
        self._profile: RuntimeProfile | None = None
        self._input_adapter: AudioInputAdapter | None = None
        self._output_adapter: AudioOutputAdapter | None = None
        self._remote_source: RemoteAudioSource | None = None
        
        # Configuración
        self.sample_rate = sample_rate
        self.block_size = block_size
        self.input_device = input_device
        self.output_device = output_device
        
        # Callbacks
        self._audio_callback: Callable[[np.ndarray, float, Any], None] | None = None
        self._device_change_callback: Callable[[str, AudioDeviceCapabilities], None] | None = None
        
        # Inicializar
        self._initialize()
    
    def _initialize(self) -> None:
        """Inicializa el administrador universal."""
        # Descubrir entorno
        self._environment = self._environment_discovery.discover_environment()
        
        # Generar o cargar perfil
        self._profile = self._profile_manager.generate_profile(self._environment)
        
        # Aplicar configuración del perfil
        self._apply_profile(self._profile)
        
        # Iniciar monitoreo de dispositivos
        self._hotplug_monitor.add_listener(self._on_device_change)
        self._hotplug_monitor.start_monitoring()
    
    def _apply_profile(self, profile: RuntimeProfile) -> None:
        """Aplica un perfil de ejecución."""
        self.sample_rate = profile.sample_rate
        self.block_size = profile.block_size
        # Aplicar otras configuraciones según sea necesario
    
    def _on_device_change(
        self, 
        event: str, 
        device: AudioDeviceCapabilities
    ) -> None:
        """Maneja cambios en dispositivos."""
        if self._device_change_callback:
            self._device_change_callback(event, device)
        
        # Si el dispositivo activo cambió, notificar
        if event == "removed" and device.stable_id in [self.input_device, self.output_device]:
            # Intentar encontrar alternativa
            self._handle_device_removal(device)
    
    def _handle_device_removal(self, device: AudioDeviceCapabilities) -> None:
        """Maneja la remoción de un dispositivo."""
        # Buscar dispositivos alternativos
        if device.device_type.value in ["input", "input_output"]:
            alternatives = self._device_discovery.discover_input_devices()
            if alternatives:
                # Seleccionar el mejor alternativo
                best = self._select_best_device(alternatives)
                if best:
                    self.input_device = best.stable_id
                    # Reiniciar captura si está activa
                    if self._input_adapter:
                        self._restart_input_capture()
        
        elif device.device_type.value in ["output", "input_output"]:
            alternatives = self._device_discovery.discover_output_devices()
            if alternatives:
                best = self._select_best_device(alternatives)
                if best:
                    self.output_device = best.stable_id
                    # Reiniciar reproducción si está activa
                    if self._output_adapter:
                        self._restart_output_playback()
    
    def _select_best_device(
        self, 
        devices: list[AudioDeviceCapabilities]
    ) -> AudioDeviceCapabilities | None:
        """Selecciona el mejor dispositivo de una lista."""
        if not devices:
            return None
        
        # Priorizar por tipo de bus y disponibilidad
        usb_devices = [d for d in devices if d.bus_type == "USB"]
        if usb_devices:
            return usb_devices[0]
        
        bluetooth_devices = [d for d in devices if d.bus_type == "Bluetooth"]
        if bluetooth_devices:
            return bluetooth_devices[0]
        
        # Devolver el primero disponible
        return devices[0]
    
    def _restart_input_capture(self) -> None:
        """Reinicia la captura de entrada."""
        if self._audio_callback and self._input_adapter:
            self._input_adapter.stop_capture()
            self._input_adapter.start_capture(self._audio_callback)
    
    def _restart_output_playback(self) -> None:
        """Reinicia la reproducción de salida."""
        # En una implementación real, aquí se reiniciaría la reproducción
        pass
    
    # ------------------------------------------------------------------
    # API pública
    # ------------------------------------------------------------------
    
    def get_environment(self) -> EnvironmentInfo | None:
        """Obtiene información del entorno."""
        return self._environment
    
    def get_profile(self) -> RuntimeProfile | None:
        """Obtiene el perfil actual."""
        return self._profile
    
    def refresh_environment(self) -> EnvironmentInfo:
        """Refresca la información del entorno."""
        self._environment = self._environment_discovery.discover_environment()
        self._profile = self._profile_manager.generate_profile(self._environment)
        self._apply_profile(self._profile)
        return self._environment
    
    def discover_devices(self) -> dict[str, list[AudioDeviceCapabilities]]:
        """Descubre todos los dispositivos disponibles."""
        return {
            "input": self._device_discovery.discover_input_devices(),
            "output": self._device_discovery.discover_output_devices(),
            "all": self._device_discovery.discover_all_devices(),
        }
    
    def inspect_device(self, stable_id: str) -> AudioDeviceCapabilities | None:
        """Inspecciona un dispositivo específico."""
        return self._capability_inspector.inspect_device(stable_id)
    
    def test_device(self, stable_id: str) -> dict[str, Any]:
        """Prueba un dispositivo."""
        return self._capability_inspector.test_device(stable_id)
    
    def set_device_change_callback(
        self, 
        callback: Callable[[str, AudioDeviceCapabilities], None]
    ) -> None:
        """Establece callback para cambios de dispositivos."""
        self._device_change_callback = callback
    
    # ------------------------------------------------------------------
    # Captura y reproducción (delegación a adaptadores)
    # ------------------------------------------------------------------
    
    def start_capture(
        self, 
        callback: Callable[[np.ndarray, float, Any], None]
    ) -> None:
        """Inicia la captura de audio."""
        self._audio_callback = callback
        
        # Crear adaptador de entrada si no existe
        if self._input_adapter is None:
            self._input_adapter = self._create_input_adapter()
        
        if self._input_adapter:
            self._input_adapter.start_capture(callback)
    
    def stop_capture(self) -> None:
        """Detiene la captura de audio."""
        if self._input_adapter:
            self._input_adapter.stop_capture()
        self._audio_callback = None
    
    def play(
        self, 
        audio: np.ndarray, 
        *,
        sample_rate: int | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> None:
        """Reproduce audio."""
        if self._output_adapter:
            self._output_adapter.play(audio, sample_rate=sample_rate, cancel_check=cancel_check)
    
    def stop_playback(self) -> None:
        """Detiene la reproducción."""
        if self._output_adapter:
            self._output_adapter.stop_playback()
    
    # ------------------------------------------------------------------
    # Fuentes remotas (móviles)
    # ------------------------------------------------------------------
    
    def connect_remote_client(
        self, 
        client_id: str, 
        client_type: RemoteClientType,
        config: RemoteAudioConfig | None = None,
    ) -> str:
        """Conecta un cliente remoto."""
        if self._remote_source is None:
            self._remote_source = MockRemoteAudioSource(config)
        
        return self._remote_source.connect(client_id, client_type)
    
    def disconnect_remote_client(self, session_id: str) -> None:
        """Desconecta un cliente remoto."""
        if self._remote_source:
            self._remote_source.disconnect(session_id)
    
    def send_audio_to_remote(
        self, 
        session_id: str, 
        audio: np.ndarray, 
        sample_rate: int,
    ) -> None:
        """Envía audio a un cliente remoto."""
        if self._remote_source:
            self._remote_source.send_audio(session_id, audio, sample_rate)
    
    def receive_audio_from_remote(self, session_id: str) -> np.ndarray | None:
        """Recibe audio de un cliente remoto."""
        if self._remote_source:
            return self._remote_source.receive_audio(session_id)
        return None
    
    # ------------------------------------------------------------------
    # Adaptadores internos
    # ------------------------------------------------------------------
    
    def _create_input_adapter(self) -> AudioInputAdapter | None:
        """Crea un adaptador de entrada basado en el dispositivo seleccionado."""
        # Por ahora, devolver None - en una implementación real,
        # aquí se crearía el adaptador específico para el dispositivo
        return None
    
    def _create_output_adapter(self) -> AudioOutputAdapter | None:
        """Crea un adaptador de salida basado en el dispositivo seleccionado."""
        # Por ahora, devolver None - en una implementación real,
        # aquí se crearía el adaptador específico para el dispositivo
        return None
    
    def close(self) -> None:
        """Cierra el administrador y libera recursos."""
        self.stop_capture()
        self.stop_playback()
        self._hotplug_monitor.stop_monitoring()
