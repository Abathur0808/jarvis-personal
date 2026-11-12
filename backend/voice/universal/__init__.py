"""Capa universal de hardware y dispositivos para JARVIS.

Esta capa abstrae la detección, selección y gestión de dispositivos de audio
y hardware, permitiendo que JARVIS funcione en diferentes plataformas y
entornos sin modificar el núcleo del sistema.

Componentes principales:
- AudioInputAdapter: Abstracción para fuentes de entrada de audio.
- AudioOutputAdapter: Abstracción para destinos de salida de audio.
- AudioDeviceDiscovery: Descubrimiento de dispositivos disponibles.
- AudioCapabilityInspector: Inspección de capacidades de dispositivos.
- AudioHotplugMonitor: Monitoreo de conexión/desconexión de dispositivos.
- EnvironmentDiscovery: Descubrimiento del entorno de ejecución.
- HardwareCapabilityProvider: Proveedor de capacidades de hardware.
- RuntimeProfileManager: Gestión de perfiles de ejecución.

NO modifica el pipeline existente de MARK 7.11. Es una capa de abstracción
que permite incorporar nuevos proveedores sin cambiar el núcleo.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Protocol, runtime_checkable

import numpy as np


# ---------------------------------------------------------------------------
# Enums y tipos básicos
# ---------------------------------------------------------------------------


class PlatformType(Enum):
    """Tipos de plataforma soportados."""
    WINDOWS = "windows"
    LINUX = "linux"
    MACOS = "macos"
    IOS = "ios"
    ANDROID = "android"
    UNKNOWN = "unknown"


class DeviceType(Enum):
    """Tipos de dispositivos de audio."""
    INPUT = "input"
    OUTPUT = "output"
    INPUT_OUTPUT = "input_output"


class CapabilityStatus(Enum):
    """Estado de una capacidad."""
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    NOT_CHECKED = "not_checked"
    REQUIRES_PERMISSION = "requires_permission"
    ERROR = "error"


class AudioFormat(Enum):
    """Formatos de audio soportados."""
    FLOAT32 = "float32"
    FLOAT64 = "float64"
    INT16 = "int16"
    INT24 = "int24"
    INT32 = "int32"
    UINT8 = "uint8"


# ---------------------------------------------------------------------------
# Esquemas de datos
# ---------------------------------------------------------------------------


@dataclass
class AudioDeviceCapabilities:
    """Capacidades de un dispositivo de audio."""
    
    # Identificación
    stable_id: str
    name: str
    device_type: DeviceType
    platform: PlatformType
    
    # Capacidades de audio
    sample_rates: list[int] = field(default_factory=list)
    channels: list[int] = field(default_factory=list)
    formats: list[AudioFormat] = field(default_factory=list)
    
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
    
    def to_dict(self) -> dict[str, Any]:
        """Convierte a diccionario para serialización."""
        return {
            "stable_id": self.stable_id,
            "name": self.name,
            "device_type": self.device_type.value,
            "platform": self.platform.value,
            "sample_rates": self.sample_rates,
            "channels": self.channels,
            "formats": [f.value for f in self.formats],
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
        }


@dataclass
class EnvironmentInfo:
    """Información del entorno de ejecución."""
    
    # Plataforma
    platform: PlatformType
    platform_version: str
    architecture: str  # x86_64, arm64, etc.
    
    # CPU
    cpu_count: int
    cpu_name: str
    cpu_freq_mhz: float | None = None
    
    # Memoria
    total_memory_gb: float = 0.0
    available_memory_gb: float = 0.0
    
    # GPU
    gpu_available: bool = False
    gpu_name: str = ""
    gpu_memory_gb: float | None = None
    
    # Almacenamiento
    total_disk_gb: float = 0.0
    available_disk_gb: float = 0.0
    
    # Red
    network_available: bool = True
    network_type: str = ""  # ethernet, wifi, etc.
    
    # Permisos
    microphone_permission: CapabilityStatus = CapabilityStatus.NOT_CHECKED
    camera_permission: CapabilityStatus = CapabilityStatus.NOT_CHECKED
    
    # Dependencias
    dependencies: dict[str, CapabilityStatus] = field(default_factory=dict)
    
    def to_dict(self) -> dict[str, Any]:
        """Convierte a diccionario para serialización."""
        return {
            "platform": self.platform.value,
            "platform_version": self.platform_version,
            "architecture": self.architecture,
            "cpu_count": self.cpu_count,
            "cpu_name": self.cpu_name,
            "cpu_freq_mhz": self.cpu_freq_mhz,
            "total_memory_gb": self.total_memory_gb,
            "available_memory_gb": self.available_memory_gb,
            "gpu_available": self.gpu_available,
            "gpu_name": self.gpu_name,
            "gpu_memory_gb": self.gpu_memory_gb,
            "total_disk_gb": self.total_disk_gb,
            "available_disk_gb": self.available_disk_gb,
            "network_available": self.network_available,
            "network_type": self.network_type,
            "microphone_permission": self.microphone_permission.value,
            "camera_permission": self.camera_permission.value,
            "dependencies": {k: v.value for k, v in self.dependencies.items()},
        }


@dataclass
class RuntimeProfile:
    """Perfil de ejecución basado en capacidades detectadas."""
    
    # Identificación
    profile_id: str
    profile_name: str
    version: str = "1.0"
    
    # Configuración de audio
    sample_rate: int = 16000
    block_size: int = 512
    channels: int = 1
    format: AudioFormat = AudioFormat.FLOAT32
    
    # Configuración de procesamiento
    vad_threshold_start: float = 0.015
    vad_threshold_end: float = 0.008
    vad_silence_ms: int = 900
    
    # Configuración de STT
    stt_model_size: str = "small"
    stt_device: str = "auto"
    stt_compute_type: str = "auto"
    
    # Configuración de TTS
    tts_provider: str = "fish"
    tts_voice: str = "default"
    
    # Configuración de LLM
    llm_model: str = "auto"
    llm_context_size: int = 4096
    
    # Configuración de rendimiento
    max_concurrent_streams: int = 1
    buffer_size_multiplier: float = 1.0
    
    # Metadatos
    created_at: float = field(default_factory=lambda: __import__('time').time())
    environment_hash: str = ""
    
    def to_dict(self) -> dict[str, Any]:
        """Convierte a diccionario para serialización."""
        return {
            "profile_id": self.profile_id,
            "profile_name": self.profile_name,
            "version": self.version,
            "sample_rate": self.sample_rate,
            "block_size": self.block_size,
            "channels": self.channels,
            "format": self.format.value,
            "vad_threshold_start": self.vad_threshold_start,
            "vad_threshold_end": self.vad_threshold_end,
            "vad_silence_ms": self.vad_silence_ms,
            "stt_model_size": self.stt_model_size,
            "stt_device": self.stt_device,
            "stt_compute_type": self.stt_compute_type,
            "tts_provider": self.tts_provider,
            "tts_voice": self.tts_voice,
            "llm_model": self.llm_model,
            "llm_context_size": self.llm_context_size,
            "max_concurrent_streams": self.max_concurrent_streams,
            "buffer_size_multiplier": self.buffer_size_multiplier,
            "created_at": self.created_at,
            "environment_hash": self.environment_hash,
        }


# ---------------------------------------------------------------------------
# Protocolos (interfaces)
# ---------------------------------------------------------------------------


@runtime_checkable
class AudioInputAdapter(Protocol):
    """Interfaz para adaptadores de entrada de audio."""
    
    def start_capture(
        self, 
        callback: Callable[[np.ndarray, float, Any], None]
    ) -> None:
        """Inicia la captura de audio.
        
        Args:
            callback: Función que recibe (bloque, timestamp, status).
        """
        ...
    
    def stop_capture(self) -> None:
        """Detiene la captura de audio."""
        ...
    
    def get_capabilities(self) -> AudioDeviceCapabilities:
        """Devuelve las capacidades del dispositivo."""
        ...
    
    def is_available(self) -> bool:
        """Verifica si el dispositivo está disponible."""
        ...


@runtime_checkable
class AudioOutputAdapter(Protocol):
    """Interfaz para adaptadores de salida de audio."""
    
    def play(
        self, 
        audio: np.ndarray, 
        *, 
        sample_rate: int | None = None,
        cancel_check: Callable[[], bool] | None = None
    ) -> None:
        """Reproduce audio.
        
        Args:
            audio: Array de audio float32 mono.
            sample_rate: Frecuencia de muestreo del audio.
            cancel_check: Función para verificar cancelación.
        """
        ...
    
    def stop_playback(self) -> None:
        """Detiene la reproducción."""
        ...
    
    def get_capabilities(self) -> AudioDeviceCapabilities:
        """Devuelve las capacidades del dispositivo."""
        ...
    
    def is_available(self) -> bool:
        """Verifica si el dispositivo está disponible."""
        ...


@runtime_checkable
class AudioDeviceDiscovery(Protocol):
    """Interfaz para descubrimiento de dispositivos de audio."""
    
    def discover_input_devices(self) -> list[AudioDeviceCapabilities]:
        """Descubre dispositivos de entrada disponibles."""
        ...
    
    def discover_output_devices(self) -> list[AudioDeviceCapabilities]:
        """Descubre dispositivos de salida disponibles."""
        ...
    
    def discover_all_devices(self) -> list[AudioDeviceCapabilities]:
        """Descubre todos los dispositivos disponibles."""
        ...


@runtime_checkable
class AudioHotplugMonitor(Protocol):
    """Interfaz para monitoreo de conexión/desconexión de dispositivos."""
    
    def start_monitoring(self) -> None:
        """Inicia el monitoreo de dispositivos."""
        ...
    
    def stop_monitoring(self) -> None:
        """Detiene el monitoreo de dispositivos."""
        ...
    
    def add_listener(self, callback: Callable[[str, AudioDeviceCapabilities], None]) -> None:
        """Añade un listener para eventos de dispositivos.
        
        Args:
            callback: Función que recibe (evento, capacidades).
                      evento: 'added' | 'removed' | 'changed'
        """
        ...
    
    def remove_listener(self, callback: Callable[[str, AudioDeviceCapabilities], None]) -> None:
        """Elimina un listener."""
        ...


@runtime_checkable
class EnvironmentDiscovery(Protocol):
    """Interfaz para descubrimiento del entorno de ejecución."""
    
    def discover_environment(self) -> EnvironmentInfo:
        """Descubre información del entorno actual."""
        ...
    
    def check_permissions(self) -> dict[str, CapabilityStatus]:
        """Verifica permisos del sistema."""
        ...
    
    def check_dependencies(self) -> dict[str, CapabilityStatus]:
        """Verifica dependencias del sistema."""
        ...


@runtime_checkable
class HardwareCapabilityProvider(Protocol):
    """Interfaz para proveedor de capacidades de hardware."""
    
    def get_cpu_info(self) -> dict[str, Any]:
        """Devuelve información de la CPU."""
        ...
    
    def get_memory_info(self) -> dict[str, Any]:
        """Devuelve información de la memoria."""
        ...
    
    def get_gpu_info(self) -> dict[str, Any]:
        """Devuelve información de la GPU."""
        ...
    
    def get_storage_info(self) -> dict[str, Any]:
        """Devuelve información del almacenamiento."""
        ...


@runtime_checkable
class RuntimeProfileManager(Protocol):
    """Interfaz para gestión de perfiles de ejecución."""
    
    def generate_profile(self, environment: EnvironmentInfo) -> RuntimeProfile:
        """Genera un perfil basado en el entorno."""
        ...
    
    def get_profile(self, profile_id: str) -> RuntimeProfile | None:
        """Obtiene un perfil por ID."""
        ...
    
    def list_profiles(self) -> list[RuntimeProfile]:
        """Lista todos los perfiles disponibles."""
        ...
    
    def save_profile(self, profile: RuntimeProfile) -> None:
        """Guarda un perfil."""
        ...
    
    def load_profile(self, profile_id: str) -> RuntimeProfile | None:
        """Carga un perfil desde almacenamiento."""
        ...


# ---------------------------------------------------------------------------
# Tipos de audio remoto (clientes móviles)
# ---------------------------------------------------------------------------

from backend.voice.universal.remote_audio import (
    RemoteAudioConfig,
    RemoteAudioFormat,
    RemoteAudioQuality,
    RemoteClientType,
    RemoteConnectionState,
    RemoteAudioSession,
    RemoteAudioPacket,
    RemoteAudioSource,
    RemoteAudioTransport,
    MockRemoteAudioSource,
)

__all__ = [
    # Enums
    "PlatformType",
    "DeviceType",
    "CapabilityStatus",
    "AudioFormat",
    "RemoteClientType",
    "RemoteAudioFormat",
    "RemoteAudioCodec",
    "RemoteConnectionState",
    "RemoteAudioQuality",
    # Dataclasses
    "AudioDeviceCapabilities",
    "EnvironmentInfo",
    "RuntimeProfile",
    "RemoteAudioPacket",
    "RemoteAudioSession",
    "RemoteAudioConfig",
    # Protocols
    "AudioInputAdapter",
    "AudioOutputAdapter",
    "AudioDeviceDiscovery",
    "AudioHotplugMonitor",
    "EnvironmentDiscovery",
    "HardwareCapabilityProvider",
    "RuntimeProfileManager",
    "RemoteAudioSource",
    "RemoteAudioTransport",
    # Implementations
    "MockRemoteAudioSource",
]
