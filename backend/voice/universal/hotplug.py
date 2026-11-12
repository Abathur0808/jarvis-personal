"""Monitoreo de conexión/desconexión de dispositivos de audio.

Implementa AudioHotplugMonitor para detectar cambios en los dispositivos
de audio disponibles en tiempo real.
"""

from __future__ import annotations

import threading
import time
from typing import Callable

from backend.voice.universal import (
    AudioDeviceCapabilities,
    AudioHotplugMonitor,
)
from backend.voice.universal.discovery import SystemAudioDeviceDiscovery


class SystemAudioHotplugMonitor:
    """Implementación de AudioHotplugMonitor usando sondeo periódico.
    
    NOTA: Esta es una implementación básica que usa sondeo. Para una
    implementación más robusta, se podría integrar con audio-hotplug
    o las APIs nativas del sistema operativo.
    """
    
    def __init__(
        self,
        discovery: SystemAudioDeviceDiscovery | None = None,
        poll_interval_s: float = 2.0,
    ) -> None:
        self._discovery = discovery or SystemAudioDeviceDiscovery()
        self._poll_interval = poll_interval_s
        self._listeners: list[Callable[[str, AudioDeviceCapabilities], None]] = []
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._monitor_thread: threading.Thread | None = None
        self._last_devices: dict[str, AudioDeviceCapabilities] = {}
        self._running = False
    
    def start_monitoring(self) -> None:
        """Inicia el monitoreo de dispositivos."""
        if self._running:
            return
        
        self._running = True
        self._stop_event.clear()
        
        # Inicializar estado actual
        self._update_device_state()
        
        # Iniciar hilo de monitoreo
        self._monitor_thread = threading.Thread(
            target=self._monitor_loop,
            name="audio-hotplug-monitor",
            daemon=True,
        )
        self._monitor_thread.start()
    
    def stop_monitoring(self) -> None:
        """Detiene el monitoreo de dispositivos."""
        if not self._running:
            return
        
        self._running = False
        self._stop_event.set()
        
        if self._monitor_thread is not None:
            self._monitor_thread.join(timeout=2.0)
            self._monitor_thread = None
    
    def add_listener(
        self, 
        callback: Callable[[str, AudioDeviceCapabilities], None]
    ) -> None:
        """Añade un listener para eventos de dispositivos."""
        with self._lock:
            self._listeners.append(callback)
    
    def remove_listener(
        self, 
        callback: Callable[[str, AudioDeviceCapabilities], None]
    ) -> None:
        """Elimina un listener."""
        with self._lock:
            try:
                self._listeners.remove(callback)
            except ValueError:
                pass
    
    def _monitor_loop(self) -> None:
        """Bucle principal de monitoreo."""
        while not self._stop_event.is_set():
            try:
                self._check_for_changes()
            except Exception:
                # Ignorar errores y continuar
                pass
            
            self._stop_event.wait(self._poll_interval)
    
    def _check_for_changes(self) -> None:
        """Verifica cambios en los dispositivos."""
        current_devices = self._get_current_devices()
        
        # Detectar dispositivos añadidos
        for stable_id, device in current_devices.items():
            if stable_id not in self._last_devices:
                self._notify_listeners("added", device)
        
        # Detectar dispositivos eliminados
        for stable_id, device in self._last_devices.items():
            if stable_id not in current_devices:
                self._notify_listeners("removed", device)
        
        # Detectar dispositivos modificados (capacidades cambiadas)
        for stable_id, device in current_devices.items():
            if stable_id in self._last_devices:
                old_device = self._last_devices[stable_id]
                if self._device_changed(old_device, device):
                    self._notify_listeners("changed", device)
        
        # Actualizar estado
        self._last_devices = current_devices
    
    def _get_current_devices(self) -> dict[str, AudioDeviceCapabilities]:
        """Obtiene los dispositivos actuales."""
        devices = self._discovery.discover_all_devices()
        return {d.stable_id: d for d in devices}
    
    def _update_device_state(self) -> None:
        """Actualiza el estado inicial de dispositivos."""
        self._last_devices = self._get_current_devices()
    
    def _device_changed(
        self, 
        old: AudioDeviceCapabilities, 
        new: AudioDeviceCapabilities
    ) -> bool:
        """Verifica si un dispositivo ha cambiado."""
        # Comparar campos relevantes
        return (
            old.name != new.name or
            old.device_type != new.device_type or
            old.sample_rates != new.sample_rates or
            old.channels != new.channels or
            old.is_available != new.is_available
        )
    
    def _notify_listeners(
        self, 
        event: str, 
        device: AudioDeviceCapabilities
    ) -> None:
        """Notifica a los listeners."""
        with self._lock:
            listeners = list(self._listeners)
        
        for listener in listeners:
            try:
                listener(event, device)
            except Exception:
                # Un listener con error no debe afectar a otros
                pass
    
    @property
    def is_monitoring(self) -> bool:
        """Verifica si el monitoreo está activo."""
        return self._running
    
    def get_current_devices(self) -> dict[str, AudioDeviceCapabilities]:
        """Obtiene los dispositivos actuales."""
        return self._get_current_devices()
