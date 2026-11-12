"""Descubrimiento del entorno de ejecución.

Implementa la interfaz EnvironmentDiscovery para detectar el entorno
actual de JARVIS: plataforma, CPU, memoria, GPU, almacenamiento, red,
permisos y dependencias.
"""

from __future__ import annotations

import platform
import sys
from typing import Any

try:
    import psutil
except ImportError:
    psutil = None  # type: ignore[assignment]

from backend.voice.universal import (
    CapabilityStatus,
    EnvironmentInfo,
    EnvironmentDiscovery,
    PlatformType,
)


class SystemEnvironmentDiscovery:
    """Implementación de EnvironmentDiscovery usando psutil y platform."""
    
    def __init__(self) -> None:
        self._environment_cache: EnvironmentInfo | None = None
    
    def discover_environment(self) -> EnvironmentInfo:
        """Descubre información completa del entorno."""
        if self._environment_cache is not None:
            return self._environment_cache
        
        # Plataforma
        platform_type = self._detect_platform()
        platform_version = platform.platform()
        architecture = platform.machine()
        
        # CPU
        cpu_info = self._get_cpu_info()
        
        # Memoria
        memory_info = self._get_memory_info()
        
        # GPU
        gpu_info = self._get_gpu_info()
        
        # Almacenamiento
        storage_info = self._get_storage_info()
        
        # Red
        network_info = self._get_network_info()
        
        # Permisos
        permissions = self.check_permissions()
        
        # Dependencias
        dependencies = self.check_dependencies()
        
        env = EnvironmentInfo(
            platform=platform_type,
            platform_version=platform_version,
            architecture=architecture,
            cpu_count=cpu_info.get("count", 1),
            cpu_name=cpu_info.get("name", "Unknown"),
            cpu_freq_mhz=cpu_info.get("freq_mhz"),
            total_memory_gb=memory_info.get("total_gb", 0.0),
            available_memory_gb=memory_info.get("available_gb", 0.0),
            gpu_available=gpu_info.get("available", False),
            gpu_name=gpu_info.get("name", ""),
            gpu_memory_gb=gpu_info.get("memory_gb"),
            total_disk_gb=storage_info.get("total_gb", 0.0),
            available_disk_gb=storage_info.get("available_gb", 0.0),
            network_available=network_info.get("available", True),
            network_type=network_info.get("type", ""),
            microphone_permission=permissions.get("microphone", CapabilityStatus.NOT_CHECKED),
            camera_permission=permissions.get("camera", CapabilityStatus.NOT_CHECKED),
            dependencies=dependencies,
        )
        
        self._environment_cache = env
        return env
    
    def check_permissions(self) -> dict[str, CapabilityStatus]:
        """Verifica permisos del sistema."""
        permissions = {}
        
        # Permiso de micrófono (Windows específico)
        if self._detect_platform() == PlatformType.WINDOWS:
            permissions["microphone"] = self._check_windows_microphone_permission()
        else:
            permissions["microphone"] = CapabilityStatus.AVAILABLE
        
        # Permiso de cámara (Windows específico)
        if self._detect_platform() == PlatformType.WINDOWS:
            permissions["camera"] = self._check_windows_camera_permission()
        else:
            permissions["camera"] = CapabilityStatus.AVAILABLE
        
        return permissions
    
    def check_dependencies(self) -> dict[str, CapabilityStatus]:
        """Verifica dependencias del sistema."""
        dependencies = {}
        
        # sounddevice
        try:
            import sounddevice  # noqa: F401
            dependencies["sounddevice"] = CapabilityStatus.AVAILABLE
        except ImportError:
            dependencies["sounddevice"] = CapabilityStatus.UNAVAILABLE
        
        # numpy
        try:
            import numpy  # noqa: F401
            dependencies["numpy"] = CapabilityStatus.AVAILABLE
        except ImportError:
            dependencies["numpy"] = CapabilityStatus.UNAVAILABLE
        
        # psutil
        if psutil is not None:
            dependencies["psutil"] = CapabilityStatus.AVAILABLE
        else:
            dependencies["psutil"] = CapabilityStatus.UNAVAILABLE
        
        # faster-whisper
        try:
            import faster_whisper  # noqa: F401
            dependencies["faster_whisper"] = CapabilityStatus.AVAILABLE
        except ImportError:
            dependencies["faster_whisper"] = CapabilityStatus.UNAVAILABLE
        
        return dependencies
    
    def _detect_platform(self) -> PlatformType:
        """Detecta el tipo de plataforma."""
        system = platform.system().lower()
        if system == "windows":
            return PlatformType.WINDOWS
        elif system == "linux":
            return PlatformType.LINUX
        elif system == "darwin":
            return PlatformType.MACOS
        elif system == "ios":
            return PlatformType.IOS
        elif system == "android":
            return PlatformType.ANDROID
        else:
            return PlatformType.UNKNOWN
    
    def _get_cpu_info(self) -> dict[str, Any]:
        """Obtiene información de la CPU."""
        info = {
            "count": 1,
            "name": "Unknown",
            "freq_mhz": None,
        }
        
        if psutil is not None:
            try:
                info["count"] = psutil.cpu_count(logical=True) or 1
                info["name"] = platform.processor() or "Unknown"
                
                # Frecuencia de CPU
                try:
                    freq = psutil.cpu_freq()
                    if freq:
                        info["freq_mhz"] = freq.current
                except Exception:
                    pass
            except Exception:
                pass
        else:
            # Fallback sin psutil
            info["count"] = os.cpu_count() or 1
            info["name"] = platform.processor() or "Unknown"
        
        return info
    
    def _get_memory_info(self) -> dict[str, Any]:
        """Obtiene información de la memoria."""
        info = {
            "total_gb": 0.0,
            "available_gb": 0.0,
        }
        
        if psutil is not None:
            try:
                mem = psutil.virtual_memory()
                info["total_gb"] = mem.total / (1024 ** 3)
                info["available_gb"] = mem.available / (1024 ** 3)
            except Exception:
                pass
        
        return info
    
    def _get_gpu_info(self) -> dict[str, Any]:
        """Obtiene información de la GPU."""
        info = {
            "available": False,
            "name": "",
            "memory_gb": None,
        }
        
        # Intentar detectar GPU (implementación básica)
        # En Windows, se podría usar wmi o pywin32
        # En Linux, se podría usar nvidia-smi o lspci
        # Por ahora, implementación básica
        
        return info
    
    def _get_storage_info(self) -> dict[str, Any]:
        """Obtiene información del almacenamiento."""
        info = {
            "total_gb": 0.0,
            "available_gb": 0.0,
        }
        
        if psutil is not None:
            try:
                disk = psutil.disk_usage("/")
                info["total_gb"] = disk.total / (1024 ** 3)
                info["available_gb"] = disk.free / (1024 ** 3)
            except Exception:
                pass
        
        return info
    
    def _get_network_info(self) -> dict[str, Any]:
        """Obtiene información de la red."""
        info = {
            "available": True,
            "type": "",
        }
        
        if psutil is not None:
            try:
                # Verificar si hay interfaces de red activas
                interfaces = psutil.net_if_addrs()
                if interfaces:
                    info["available"] = True
                    # Determinar tipo (simplificado)
                    info["type"] = "unknown"
            except Exception:
                info["available"] = False
        
        return info
    
    def _check_windows_microphone_permission(self) -> CapabilityStatus:
        """Verifica permiso de micrófono en Windows."""
        try:
            # Intentar acceder a dispositivos de audio
            import sounddevice as sd
            devices = sd.query_devices()
            input_devices = [d for d in devices if d["max_input_channels"] > 0]
            if input_devices:
                return CapabilityStatus.AVAILABLE
            else:
                return CapabilityStatus.UNAVAILABLE
        except Exception:
            return CapabilityStatus.ERROR
    
    def _check_windows_camera_permission(self) -> CapabilityStatus:
        """Verifica permiso de cámara en Windows."""
        # Implementación básica - en Windows se podría usar winrt
        return CapabilityStatus.NOT_CHECKED


# Importar os para cpu_count fallback
import os
