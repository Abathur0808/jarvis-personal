"""Gestor de continuidad de dispositivos de audio.

Implementa failover automático entre dispositivos de entrada y salida,
manteniendo la continuidad del pipeline de audio sin reiniciar JARVIS.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable

import numpy as np

from backend.voice.universal import (
    AudioDeviceCapabilities,
    DeviceType,
    PlatformType,
)
from backend.voice.universal.discovery import SystemAudioDeviceDiscovery
from backend.voice.universal.hotplug import SystemAudioHotplugMonitor


class DeviceState(Enum):
    """Estados de un dispositivo de audio."""
    DEVICE_AVAILABLE = "device_available"
    DEVICE_UNAVAILABLE = "device_unavailable"
    CONNECTING = "connecting"
    CAPTURING = "capturing"
    RECOVERING = "recovering"
    ERROR = "error"


class FailoverStrategy(Enum):
    """Estrategias de failover."""
    PRIORITY = "priority"  # Usar orden de prioridad
    STABILITY = "stability"  # Usar dispositivo más estable
    PERFORMANCE = "performance"  # Usar dispositivo de mejor rendimiento
    USER_PREFERENCE = "user_preference"  # Respetar preferencia del usuario


@dataclass
class DeviceProfile:
    """Perfil de capacidades de un dispositivo específico."""
    
    stable_id: str
    name: str
    device_type: DeviceType
    platform: PlatformType
    
    # Capacidades de audio
    sample_rates: list[int] = field(default_factory=list)
    channels: list[int] = field(default_factory=list)
    formats: list[str] = field(default_factory=list)
    
    # Capacidades de buffer
    min_buffer_size: int | None = None
    max_buffer_size: int | None = None
    preferred_buffer_size: int | None = None
    
    # Capacidades de latencia
    min_latency_ms: float | None = None
    max_latency_ms: float | None = None
    
    # Estado
    is_available: bool = True
    requires_permission: bool = False
    permission_granted: bool = False
    
    # Metadatos
    manufacturer: str = ""
    model: str = ""
    bus_type: str = ""  # USB, Bluetooth, PCIe, etc.
    
    # Métricas de rendimiento
    stability_score: float = 1.0  # 0.0 a 1.0
    performance_score: float = 1.0  # 0.0 a 1.0
    last_used: float = 0.0
    error_count: int = 0
    
    def to_dict(self) -> dict[str, Any]:
        """Convierte a diccionario para serialización."""
        return {
            "stable_id": self.stable_id,
            "name": self.name,
            "device_type": self.device_type.value,
            "platform": self.platform.value,
            "sample_rates": self.sample_rates,
            "channels": self.channels,
            "formats": self.formats,
            "min_buffer_size": self.min_buffer_size,
            "max_buffer_size": self.max_buffer_size,
            "preferred_buffer_size": self.preferred_buffer_size,
            "min_latency_ms": self.min_latency_ms,
            "max_latency_ms": self.max_latency_ms,
            "is_available": self.is_available,
            "requires_permission": self.requires_permission,
            "permission_granted": self.permission_granted,
            "manufacturer": self.manufacturer,
            "model": self.model,
            "bus_type": self.bus_type,
            "stability_score": self.stability_score,
            "performance_score": self.performance_score,
            "last_used": self.last_used,
            "error_count": self.error_count,
        }


@dataclass
class DeviceContinuityConfig:
    """Configuración del gestor de continuidad."""
    
    # Estrategia de failover
    failover_strategy: FailoverStrategy = FailoverStrategy.PRIORITY
    
    # Prioridades de dispositivos (stable_id -> prioridad)
    device_priorities: dict[str, int] = field(default_factory=dict)
    
    # Timeouts
    device_check_timeout_s: float = 5.0
    failover_timeout_s: float = 10.0
    recovery_timeout_s: float = 30.0
    
    # Reintentos
    max_failover_attempts: int = 3
    max_recovery_attempts: int = 5
    
    # Backoff
    failover_backoff_s: float = 1.0
    recovery_backoff_s: float = 2.0
    
    # Umbrales
    min_stability_score: float = 0.5
    min_performance_score: float = 0.5
    max_error_count: int = 10
    
    # Preferencias de usuario
    preferred_input_device: str | None = None
    preferred_output_device: str | None = None
    
    # Auto-recuperación
    auto_recover: bool = True
    recovery_check_interval_s: float = 5.0


class DeviceContinuityManager:
    """Gestor de continuidad de dispositivos de audio.
    
    Maneja failover automático entre dispositivos de entrada y salida,
    manteniendo la continuidad del pipeline de audio sin reiniciar JARVIS.
    """
    
    def __init__(
        self,
        config: DeviceContinuityConfig | None = None,
        discovery: SystemAudioDeviceDiscovery | None = None,
        hotplug: SystemAudioHotplugMonitor | None = None,
    ) -> None:
        self._config = config or DeviceContinuityConfig()
        self._discovery = discovery or SystemAudioDeviceDiscovery()
        self._hotplug = hotplug or SystemAudioHotplugMonitor(self._discovery)
        
        # Estado de dispositivos
        self._input_devices: dict[str, DeviceProfile] = {}
        self._output_devices: dict[str, DeviceProfile] = {}
        self._current_input: DeviceProfile | None = None
        self._current_output: DeviceProfile | None = None
        
        # Estado de continuidad
        self._state = DeviceState.DEVICE_AVAILABLE
        self._failover_count = 0
        self._recovery_count = 0
        self._last_failover_time = 0.0
        self._last_recovery_time = 0.0
        
        # Callbacks
        self._device_change_callback: Callable[[str, DeviceProfile], None] | None = None
        self._failover_callback: Callable[[DeviceProfile, DeviceProfile], None] | None = None
        self._recovery_callback: Callable[[DeviceProfile], None] | None = None
        self._error_callback: Callable[[str, Exception], None] | None = None
        
        # Hilo de supervisión
        self._supervisor_thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._running = False
        
        # Inicializar
        self._initialize()
    
    def _initialize(self) -> None:
        """Inicializa el gestor de continuidad."""
        # Descubrir dispositivos iniciales
        self._discover_devices()
        
        # Configurar hotplug
        self._hotplug.add_listener(self._on_device_change)
        self._hotplug.start_monitoring()
        
        # Iniciar supervisión
        self._start_supervisor()
    
    def _discover_devices(self) -> None:
        """Descubre todos los dispositivos disponibles."""
        # Limpiar caché para forzar redescubrimiento
        self._discovery.clear_cache()
        
        # Descubrir dispositivos de entrada
        input_devices = self._discovery.discover_input_devices()
        for device in input_devices:
            profile = self._create_device_profile(device)
            self._input_devices[profile.stable_id] = profile
        
        # Descubrir dispositivos de salida
        output_devices = self._discovery.discover_output_devices()
        for device in output_devices:
            profile = self._create_device_profile(device)
            self._output_devices[profile.stable_id] = profile
        
        # Seleccionar dispositivos iniciales
        self._select_initial_devices()
    
    def _create_device_profile(self, device: AudioDeviceCapabilities) -> DeviceProfile:
        """Crea un perfil de dispositivo a partir de capacidades."""
        return DeviceProfile(
            stable_id=device.stable_id,
            name=device.name,
            device_type=device.device_type,
            platform=device.platform,
            sample_rates=device.sample_rates,
            channels=device.channels,
            formats=[f.value for f in device.formats],
            min_buffer_size=device.min_buffer_size,
            max_buffer_size=device.max_buffer_size,
            preferred_buffer_size=device.preferred_buffer_size,
            min_latency_ms=device.min_latency_ms,
            max_latency_ms=device.max_latency_ms,
            is_available=device.is_available,
            requires_permission=device.requires_permission,
            permission_granted=device.permission_granted,
            manufacturer=device.manufacturer,
            model=device.model,
            bus_type=device.bus_type,
            stability_score=1.0,
            performance_score=1.0,
            last_used=0.0,
            error_count=0,
        )
    
    def _select_initial_devices(self) -> None:
        """Selecciona los dispositivos iniciales."""
        # Seleccionar dispositivo de entrada
        if self._config.preferred_input_device:
            self._current_input = self._input_devices.get(self._config.preferred_input_device)
        
        if self._current_input is None:
            self._current_input = self._select_best_device(
                list(self._input_devices.values()),
                DeviceType.INPUT
            )
        
        # Seleccionar dispositivo de salida
        if self._config.preferred_output_device:
            self._current_output = self._output_devices.get(self._config.preferred_output_device)
        
        if self._current_output is None:
            self._current_output = self._select_best_device(
                list(self._output_devices.values()),
                DeviceType.OUTPUT
            )
    
    def _select_best_device(
        self, 
        devices: list[DeviceProfile], 
        device_type: DeviceType
    ) -> DeviceProfile | None:
        """Selecciona el mejor dispositivo según la estrategia configurada."""
        if not devices:
            return None
        
        # Filtrar dispositivos disponibles
        available_devices = [d for d in devices if d.is_available]
        if not available_devices:
            return None
        
        # Aplicar estrategia de selección
        if self._config.failover_strategy == FailoverStrategy.PRIORITY:
            return self._select_by_priority(available_devices)
        elif self._config.failover_strategy == FailoverStrategy.STABILITY:
            return self._select_by_stability(available_devices)
        elif self._config.failover_strategy == FailoverStrategy.PERFORMANCE:
            return self._select_by_performance(available_devices)
        elif self._config.failover_strategy == FailoverStrategy.USER_PREFERENCE:
            return self._select_by_user_preference(available_devices)
        else:
            return available_devices[0]
    
    def _select_by_priority(self, devices: list[DeviceProfile]) -> DeviceProfile | None:
        """Selecciona por prioridad configurada."""
        # Ordenar por prioridad (menor número = mayor prioridad)
        sorted_devices = sorted(
            devices,
            key=lambda d: self._config.device_priorities.get(d.stable_id, 999)
        )
        return sorted_devices[0] if sorted_devices else None
    
    def _select_by_stability(self, devices: list[DeviceProfile]) -> DeviceProfile | None:
        """Selecciona por estabilidad."""
        # Ordenar por stability_score (mayor = más estable)
        sorted_devices = sorted(
            devices,
            key=lambda d: d.stability_score,
            reverse=True
        )
        return sorted_devices[0] if sorted_devices else None
    
    def _select_by_performance(self, devices: list[DeviceProfile]) -> DeviceProfile | None:
        """Selecciona por rendimiento."""
        # Ordenar por performance_score (mayor = mejor rendimiento)
        sorted_devices = sorted(
            devices,
            key=lambda d: d.performance_score,
            reverse=True
        )
        return sorted_devices[0] if sorted_devices else None
    
    def _select_by_user_preference(self, devices: list[DeviceProfile]) -> DeviceProfile | None:
        """Selecciona por preferencia del usuario."""
        # Usar preferencia configurada si está disponible
        if self._config.preferred_input_device:
            for device in devices:
                if device.stable_id == self._config.preferred_input_device:
                    return device
        
        # Si no, usar el primero disponible
        return devices[0] if devices else None
    
    def _on_device_change(
        self, 
        event: str, 
        device: AudioDeviceCapabilities
    ) -> None:
        """Maneja cambios en dispositivos."""
        # Actualizar estado del dispositivo
        if device.device_type in [DeviceType.INPUT, DeviceType.INPUT_OUTPUT]:
            self._update_input_device(device, event)
        elif device.device_type in [DeviceType.OUTPUT, DeviceType.INPUT_OUTPUT]:
            self._update_output_device(device, event)
        
        # Notificar callback
        if self._device_change_callback:
            try:
                profile = self._input_devices.get(device.stable_id) or self._output_devices.get(device.stable_id)
                if profile:
                    self._device_change_callback(event, profile)
            except Exception:
                pass
    
    def _update_input_device(
        self, 
        device: AudioDeviceCapabilities, 
        event: str
    ) -> None:
        """Actualiza el estado de un dispositivo de entrada."""
        if event == "added":
            profile = self._create_device_profile(device)
            self._input_devices[profile.stable_id] = profile
        elif event == "removed":
            if device.stable_id in self._input_devices:
                del self._input_devices[device.stable_id]
                # Si era el dispositivo actual, iniciar failover
                if self._current_input and self._current_input.stable_id == device.stable_id:
                    self._initiate_failover()
        elif event == "changed":
            if device.stable_id in self._input_devices:
                profile = self._create_device_profile(device)
                self._input_devices[device.stable_id] = profile
    
    def _update_output_device(
        self, 
        device: AudioDeviceCapabilities, 
        event: str
    ) -> None:
        """Actualiza el estado de un dispositivo de salida."""
        if event == "added":
            profile = self._create_device_profile(device)
            self._output_devices[profile.stable_id] = profile
        elif event == "removed":
            if device.stable_id in self._output_devices:
                del self._output_devices[device.stable_id]
                # Si era el dispositivo actual, iniciar failover
                if self._current_output and self._current_output.stable_id == device.stable_id:
                    self._initiate_failover()
        elif event == "changed":
            if device.stable_id in self._output_devices:
                profile = self._create_device_profile(device)
                self._output_devices[device.stable_id] = profile
    
    def _initiate_failover(self) -> None:
        """Inicia el proceso de failover."""
        now = time.time()
        
        # Verificar límites de failover
        if self._failover_count >= self._config.max_failover_attempts:
            self._handle_error("Max failover attempts reached")
            return
        
        # Verificar backoff
        if now - self._last_failover_time < self._config.failover_backoff_s:
            return
        
        self._last_failover_time = now
        self._failover_count += 1
        self._state = DeviceState.RECOVERING
        
        # Intentar failover de entrada
        if self._current_input is None or not self._current_input.is_available:
            new_input = self._select_best_device(
                list(self._input_devices.values()),
                DeviceType.INPUT
            )
            if new_input and new_input != self._current_input:
                old_input = self._current_input
                self._current_input = new_input
                self._notify_failover(old_input, new_input)
        
        # Intentar failover de salida
        if self._current_output is None or not self._current_output.is_available:
            new_output = self._select_best_device(
                list(self._output_devices.values()),
                DeviceType.OUTPUT
            )
            if new_output and new_output != self._current_output:
                old_output = self._current_output
                self._current_output = new_output
                self._notify_failover(old_output, new_output)
        
        # Si no hay dispositivos disponibles, marcar como error
        if self._current_input is None and self._current_output is None:
            self._state = DeviceState.ERROR
            self._handle_error("No devices available")
        else:
            self._state = DeviceState.DEVICE_AVAILABLE
    
    def _notify_failover(
        self, 
        old_device: DeviceProfile | None, 
        new_device: DeviceProfile
    ) -> None:
        """Notifica un failover."""
        if self._failover_callback:
            try:
                self._failover_callback(old_device, new_device)
            except Exception:
                pass
    
    def _handle_error(self, message: str) -> None:
        """Maneja un error."""
        if self._error_callback:
            try:
                self._error_callback(message, Exception(message))
            except Exception:
                pass
    
    def _start_supervisor(self) -> None:
        """Inicia el hilo de supervisión."""
        if self._supervisor_thread is not None:
            return
        
        self._stop_event.clear()
        self._supervisor_thread = threading.Thread(
            target=self._supervisor_loop,
            name="device-continuity-supervisor",
            daemon=True,
        )
        self._supervisor_thread.start()
        self._running = True
    
    def _supervisor_loop(self) -> None:
        """Bucle principal del supervisor."""
        while not self._stop_event.is_set():
            try:
                self._check_device_health()
            except Exception:
                pass
            
            self._stop_event.wait(self._config.recovery_check_interval_s)
    
    def _check_device_health(self) -> None:
        """Verifica la salud de los dispositivos."""
        # Verificar dispositivo de entrada actual
        if self._current_input and not self._current_input.is_available:
            self._initiate_failover()
        
        # Verificar dispositivo de salida actual
        if self._current_output and not self._current_output.is_available:
            self._initiate_failover()
        
        # Verificar si hay dispositivos disponibles que no están siendo usados
        if self._current_input is None:
            available_inputs = [d for d in self._input_devices.values() if d.is_available]
            if available_inputs:
                self._current_input = self._select_best_device(available_inputs, DeviceType.INPUT)
        
        if self._current_output is None:
            available_outputs = [d for d in self._output_devices.values() if d.is_available]
            if available_outputs:
                self._current_output = self._select_best_device(available_outputs, DeviceType.OUTPUT)
        
        # Verificar si el dispositivo preferido está disponible y deberíamos recuperarlo
        self._check_preferred_device_recovery()
    
    def _check_preferred_device_recovery(self) -> None:
        """Verifica si el dispositivo preferido debería ser recuperado."""
        # Verificar dispositivo de entrada preferido
        if self._config.preferred_input_device:
            preferred_input = self._input_devices.get(self._config.preferred_input_device)
            if (preferred_input and 
                preferred_input.is_available and 
                self._current_input and 
                self._current_input.stable_id != preferred_input.stable_id):
                # Recuperar dispositivo preferido si está disponible
                self._current_input = preferred_input
                self._notify_recovery(preferred_input)
        
        # Verificar dispositivo de salida preferido
        if self._config.preferred_output_device:
            preferred_output = self._output_devices.get(self._config.preferred_output_device)
            if (preferred_output and 
                preferred_output.is_available and 
                self._current_output and 
                self._current_output.stable_id != preferred_output.stable_id):
                # Recuperar dispositivo preferido si está disponible
                self._current_output = preferred_output
                self._notify_recovery(preferred_output)
    
    def _notify_recovery(self, device: DeviceProfile) -> None:
        """Notifica una recuperación de dispositivo."""
        if self._recovery_callback:
            try:
                self._recovery_callback(device)
            except Exception:
                pass
    
    def stop(self) -> None:
        """Detiene el gestor de continuidad."""
        self._running = False
        self._stop_event.set()
        
        if self._supervisor_thread is not None:
            self._supervisor_thread.join(timeout=2.0)
            self._supervisor_thread = None
        
        self._hotplug.stop_monitoring()
    
    # ------------------------------------------------------------------
    # API pública
    # ------------------------------------------------------------------
    
    def get_current_input(self) -> DeviceProfile | None:
        """Obtiene el dispositivo de entrada actual."""
        return self._current_input
    
    def get_current_output(self) -> DeviceProfile | None:
        """Obtiene el dispositivo de salida actual."""
        return self._current_output
    
    def get_input_devices(self) -> list[DeviceProfile]:
        """Obtiene todos los dispositivos de entrada."""
        return list(self._input_devices.values())
    
    def get_output_devices(self) -> list[DeviceProfile]:
        """Obtiene todos los dispositivos de salida."""
        return list(self._output_devices.values())
    
    def set_preferred_input(self, stable_id: str) -> None:
        """Establece el dispositivo de entrada preferido."""
        self._config.preferred_input_device = stable_id
        if stable_id in self._input_devices:
            self._current_input = self._input_devices[stable_id]
    
    def set_preferred_output(self, stable_id: str) -> None:
        """Establece el dispositivo de salida preferido."""
        self._config.preferred_output_device = stable_id
        if stable_id in self._output_devices:
            self._current_output = self._output_devices[stable_id]
    
    def set_device_priority(self, stable_id: str, priority: int) -> None:
        """Establece la prioridad de un dispositivo."""
        self._config.device_priorities[stable_id] = priority
    
    def set_failover_strategy(self, strategy: FailoverStrategy) -> None:
        """Establece la estrategia de failover."""
        self._config.failover_strategy = strategy
    
    def set_device_change_callback(
        self, 
        callback: Callable[[str, DeviceProfile], None]
    ) -> None:
        """Establece callback para cambios de dispositivos."""
        self._device_change_callback = callback
    
    def set_failover_callback(
        self, 
        callback: Callable[[DeviceProfile, DeviceProfile], None]
    ) -> None:
        """Establece callback para failover."""
        self._failover_callback = callback
    
    def set_recovery_callback(
        self, 
        callback: Callable[[DeviceProfile], None]
    ) -> None:
        """Establece callback para recuperación."""
        self._recovery_callback = callback
    
    def set_error_callback(
        self, 
        callback: Callable[[str, Exception], None]
    ) -> None:
        """Establece callback para errores."""
        self._error_callback = callback
    
    def get_status(self) -> dict[str, Any]:
        """Obtiene el estado del gestor de continuidad."""
        return {
            "state": self._state.value,
            "current_input": self._current_input.to_dict() if self._current_input else None,
            "current_output": self._current_output.to_dict() if self._current_output else None,
            "input_devices": len(self._input_devices),
            "output_devices": len(self._output_devices),
            "failover_count": self._failover_count,
            "recovery_count": self._recovery_count,
            "last_failover_time": self._last_failover_time,
            "last_recovery_time": self._last_recovery_time,
            "running": self._running,
        }
    
    @property
    def is_running(self) -> bool:
        """Verifica si el gestor está ejecutándose."""
        return self._running
