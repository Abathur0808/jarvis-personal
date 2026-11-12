"""Supervisor de ejecución en tiempo real.

Monitorea cambios en el entorno y adapta la configuración automáticamente.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

from backend.voice.universal import (
    EnvironmentInfo,
    RuntimeProfile,
    CapabilityStatus,
)
from backend.voice.universal.environment import SystemEnvironmentDiscovery
from backend.voice.universal.hardware_engine import HardwareCapabilityEngine
from backend.voice.universal.adaptive_profiles import AdaptiveRuntimeProfileEngine


class RuntimeSupervisor:
    """Supervisor de ejecución que monitorea y adapta el entorno."""
    
    def __init__(
        self,
        *,
        check_interval_s: float = 30.0,
        change_threshold: float = 0.1,
        debounce_time_s: float = 5.0,
    ) -> None:
        self._check_interval = check_interval_s
        self._change_threshold = change_threshold
        self._debounce_time = debounce_time_s
        
        # Componentes
        self._environment_discovery = SystemEnvironmentDiscovery()
        self._hardware_engine = HardwareCapabilityEngine()
        self._profile_engine = AdaptiveRuntimeProfileEngine()
        
        # Estado
        self._environment: EnvironmentInfo | None = None
        self._current_profile: RuntimeProfile | None = None
        self._last_check: float = 0.0
        self._last_change: float = 0.0
        self._pending_change: bool = False
        self._change_count: int = 0
        
        # Callbacks
        self._profile_change_callback: Callable[[RuntimeProfile, RuntimeProfile], None] | None = None
        self._environment_change_callback: Callable[[EnvironmentInfo, EnvironmentInfo], None] | None = None
        
        # Hilo de supervisión
        self._supervisor_thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._running = False
    
    def start(self) -> None:
        """Inicia el supervisor."""
        if self._running:
            return
        
        self._running = True
        self._stop_event.clear()
        
        # Hacer chequeo inicial
        self._check_environment()
        
        # Iniciar hilo de supervisión
        self._supervisor_thread = threading.Thread(
            target=self._supervisor_loop,
            name="runtime-supervisor",
            daemon=True,
        )
        self._supervisor_thread.start()
    
    def stop(self) -> None:
        """Detiene el supervisor."""
        if not self._running:
            return
        
        self._running = False
        self._stop_event.set()
        
        if self._supervisor_thread is not None:
            self._supervisor_thread.join(timeout=2.0)
            self._supervisor_thread = None
    
    def _supervisor_loop(self) -> None:
        """Bucle principal del supervisor."""
        while not self._stop_event.is_set():
            try:
                self._check_environment()
            except Exception:
                # Ignorar errores y continuar
                pass
            
            self._stop_event.wait(self._check_interval)
    
    def _check_environment(self) -> None:
        """Verifica cambios en el entorno."""
        now = time.time()
        
        # Evitar chequeos muy frecuentes
        if now - self._last_check < self._check_interval * 0.5:
            return
        
        self._last_check = now
        
        # Descubrir entorno actual
        try:
            new_environment = self._environment_discovery.discover_environment()
        except Exception:
            return
        
        # Comparar con entorno anterior
        if self._environment is not None:
            changes = self._detect_changes(self._environment, new_environment)
            
            if changes:
                self._handle_changes(changes, new_environment)
        
        # Actualizar entorno
        self._environment = new_environment
    
    def _detect_changes(
        self, 
        old: EnvironmentInfo, 
        new: EnvironmentInfo
    ) -> dict[str, Any]:
        """Detecta cambios significativos en el entorno."""
        changes = {}
        
        # Cambios en memoria
        mem_change = abs(new.available_memory_gb - old.available_memory_gb) / max(old.available_memory_gb, 1)
        if mem_change > self._change_threshold:
            changes["memory"] = {
                "old": old.available_memory_gb,
                "new": new.available_memory_gb,
                "change": mem_change,
            }
        
        # Cambios en GPU
        if old.gpu_available != new.gpu_available:
            changes["gpu"] = {
                "old": old.gpu_available,
                "new": new.gpu_available,
            }
        
        # Cambios en red
        if old.network_available != new.network_available:
            changes["network"] = {
                "old": old.network_available,
                "new": new.network_available,
            }
        
        # Cambios en permisos
        if old.microphone_permission != new.microphone_permission:
            changes["microphone_permission"] = {
                "old": old.microphone_permission.value,
                "new": new.microphone_permission.value,
            }
        
        return changes
    
    def _handle_changes(
        self, 
        changes: dict[str, Any], 
        environment: EnvironmentInfo
    ) -> None:
        """Maneja cambios detectados."""
        now = time.time()
        
        # Debounce: evitar cambios muy frecuentes
        if now - self._last_change < self._debounce_time:
            self._pending_change = True
            return
        
        self._last_change = now
        self._change_count += 1
        
        # Notificar cambio de entorno
        if self._environment_change_callback:
            try:
                self._environment_change_callback(self._environment, environment)
            except Exception:
                pass
        
        # Evaluar si se necesita nuevo perfil
        if self._should_update_profile(changes):
            self._update_profile(environment)
    
    def _should_update_profile(self, changes: dict[str, Any]) -> bool:
        """Determina si se debe actualizar el perfil."""
        # Cambios críticos que requieren nuevo perfil
        critical_changes = ["memory", "gpu", "network"]
        
        for change in critical_changes:
            if change in changes:
                return True
        
        return False
    
    def _update_profile(self, environment: EnvironmentInfo) -> None:
        """Actualiza el perfil de ejecución."""
        try:
            # Generar nuevo perfil
            new_profile = self._profile_engine.generate_profile(environment)
            
            # Notificar cambio de perfil
            if self._profile_change_callback and self._current_profile:
                try:
                    self._profile_change_callback(self._current_profile, new_profile)
                except Exception:
                    pass
            
            # Actualizar perfil actual
            self._current_profile = new_profile
            
        except Exception:
            # Si falla, mantener perfil anterior
            pass
    
    def set_profile_change_callback(
        self, 
        callback: Callable[[RuntimeProfile, RuntimeProfile], None]
    ) -> None:
        """Establece callback para cambios de perfil."""
        self._profile_change_callback = callback
    
    def set_environment_change_callback(
        self, 
        callback: Callable[[EnvironmentInfo, EnvironmentInfo], None]
    ) -> None:
        """Establece callback para cambios de entorno."""
        self._environment_change_callback = callback
    
    def get_current_profile(self) -> RuntimeProfile | None:
        """Obtiene el perfil actual."""
        return self._current_profile
    
    def get_environment(self) -> EnvironmentInfo | None:
        """Obtiene el entorno actual."""
        return self._environment
    
    def force_check(self) -> None:
        """Fuerza un chequeo inmediato."""
        self._check_environment()
    
    def get_status(self) -> dict[str, Any]:
        """Obtiene el estado del supervisor."""
        return {
            "running": self._running,
            "check_interval": self._check_interval,
            "change_threshold": self._change_threshold,
            "debounce_time": self._debounce_time,
            "last_check": self._last_check,
            "last_change": self._last_change,
            "change_count": self._change_count,
            "pending_change": self._pending_change,
            "current_profile": self._current_profile.profile_id if self._current_profile else None,
            "environment": self._environment.to_dict() if self._environment else None,
        }
    
    @property
    def is_running(self) -> bool:
        """Verifica si el supervisor está ejecutándose."""
        return self._running
