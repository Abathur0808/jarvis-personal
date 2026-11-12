"""Descubrimiento y análisis de dispositivos de audio.

Implementa AudioDeviceDiscovery y AudioCapabilityInspector para detectar
dispositivos de audio disponibles y analizar sus capacidades.
"""

from __future__ import annotations

from typing import Any

import numpy as np

try:
    import sounddevice as sd
except ImportError:
    sd = None  # type: ignore[assignment]

from backend.voice.universal import (
    AudioDeviceCapabilities,
    AudioDeviceDiscovery,
    AudioFormat,
    DeviceType,
    PlatformType,
)


class SystemAudioDeviceDiscovery:
    """Implementación de AudioDeviceDiscovery usando sounddevice."""
    
    def __init__(self) -> None:
        self._device_cache: list[AudioDeviceCapabilities] | None = None
    
    def discover_input_devices(self) -> list[AudioDeviceCapabilities]:
        """Descubre dispositivos de entrada disponibles."""
        devices = self.discover_all_devices()
        return [d for d in devices if d.device_type in (DeviceType.INPUT, DeviceType.INPUT_OUTPUT)]
    
    def discover_output_devices(self) -> list[AudioDeviceCapabilities]:
        """Descubre dispositivos de salida disponibles."""
        devices = self.discover_all_devices()
        return [d for d in devices if d.device_type in (DeviceType.OUTPUT, DeviceType.INPUT_OUTPUT)]
    
    def discover_all_devices(self) -> list[AudioDeviceCapabilities]:
        """Descubre todos los dispositivos disponibles."""
        if self._device_cache is not None:
            return self._device_cache
        
        if sd is None:
            return []
        
        devices = []
        try:
            hostapis = sd.query_hostapis()
            raw_devices = sd.query_devices()
            
            for i, dev in enumerate(raw_devices):
                hapi = int(dev.get("hostapi", -1))
                hname = ""
                if 0 <= hapi < len(hostapis):
                    hname = hostapis[hapi].get("name", "")
                
                # Determinar tipo de dispositivo
                max_input = dev.get("max_input_channels", 0)
                max_output = dev.get("max_output_channels", 0)
                
                if max_input > 0 and max_output > 0:
                    device_type = DeviceType.INPUT_OUTPUT
                elif max_input > 0:
                    device_type = DeviceType.INPUT
                elif max_output > 0:
                    device_type = DeviceType.OUTPUT
                else:
                    continue  # Dispositivo sin canales
                
                # Crear capacidades
                capabilities = AudioDeviceCapabilities(
                    stable_id=f"{hname}|{dev['name']}",
                    name=dev["name"],
                    device_type=device_type,
                    platform=self._detect_platform(),
                    sample_rates=[int(dev.get("default_samplerate", 44100))],
                    channels=list(range(1, max(max_input, max_output) + 1)),
                    formats=[AudioFormat.FLOAT32],  # sounddevice usa float32
                    min_buffer_size=64,
                    max_buffer_size=8192,
                    preferred_buffer_size=512,
                    min_latency_ms=None,
                    max_latency_ms=None,
                    is_available=True,
                    requires_permission=False,
                    permission_granted=True,
                    manufacturer="",
                    model="",
                    bus_type=self._detect_bus_type(dev["name"]),
                )
                
                devices.append(capabilities)
        
        except Exception:
            pass
        
        self._device_cache = devices
        return devices
    
    def _detect_platform(self) -> PlatformType:
        """Detecta la plataforma actual."""
        import platform
        system = platform.system().lower()
        if system == "windows":
            return PlatformType.WINDOWS
        elif system == "linux":
            return PlatformType.LINUX
        elif system == "darwin":
            return PlatformType.MACOS
        else:
            return PlatformType.UNKNOWN
    
    def _detect_bus_type(self, device_name: str) -> str:
        """Detecta el tipo de bus del dispositivo por su nombre."""
        name_lower = device_name.lower()
        
        if "usb" in name_lower:
            return "USB"
        elif "bluetooth" in name_lower or "bt" in name_lower:
            return "Bluetooth"
        elif "hdmi" in name_lower or "display" in name_lower:
            return "HDMI"
        elif "pci" in name_lower:
            return "PCIe"
        elif "realtek" in name_lower or "intel" in name_lower:
            return "Integrated"
        else:
            return "Unknown"
    
    def clear_cache(self) -> None:
        """Limpia la caché de dispositivos."""
        self._device_cache = None


class AudioCapabilityInspector:
    """Inspecciona capacidades detalladas de dispositivos de audio."""
    
    def __init__(self, discovery: SystemAudioDeviceDiscovery | None = None) -> None:
        self._discovery = discovery or SystemAudioDeviceDiscovery()
    
    def inspect_device(self, stable_id: str) -> AudioDeviceCapabilities | None:
        """Inspecciona un dispositivo específico por su stable_id."""
        devices = self._discovery.discover_all_devices()
        for device in devices:
            if device.stable_id == stable_id:
                return self._enhance_capabilities(device)
        return None
    
    def inspect_all_devices(self) -> list[AudioDeviceCapabilities]:
        """Inspecciona todos los dispositivos disponibles."""
        devices = self._discovery.discover_all_devices()
        return [self._enhance_capabilities(d) for d in devices]
    
    def _enhance_capabilities(self, device: AudioDeviceCapabilities) -> AudioDeviceCapabilities:
        """Mejora las capacidades de un dispositivo con información adicional."""
        # Intentar obtener más información del dispositivo
        try:
            # Buscar el índice del dispositivo
            devices = sd.query_devices()
            for i, dev in enumerate(devices):
                if dev["name"] == device.name:
                    # Obtener información adicional
                    device.min_buffer_size = self._get_min_buffer_size(i)
                    device.max_buffer_size = self._get_max_buffer_size(i)
                    device.preferred_buffer_size = self._get_preferred_buffer_size(i)
                    break
        except Exception:
            pass
        
        return device
    
    def _get_min_buffer_size(self, device_index: int) -> int | None:
        """Obtiene el tamaño mínimo de buffer del dispositivo."""
        try:
            # sounddevice no expone directamente esto, usar valor por defecto
            return 64
        except Exception:
            return None
    
    def _get_max_buffer_size(self, device_index: int) -> int | None:
        """Obtiene el tamaño máximo de buffer del dispositivo."""
        try:
            # sounddevice no expone directamente esto, usar valor por defecto
            return 8192
        except Exception:
            return None
    
    def _get_preferred_buffer_size(self, device_index: int) -> int | None:
        """Obtiene el tamaño preferido de buffer del dispositivo."""
        try:
            # sounddevice no expone directamente esto, usar valor por defecto
            return 512
        except Exception:
            return None
    
    def test_device(self, stable_id: str) -> dict[str, Any]:
        """Prueba un dispositivo para verificar su funcionalidad."""
        result = {
            "stable_id": stable_id,
            "available": False,
            "can_capture": False,
            "can_play": False,
            "sample_rate_supported": False,
            "channels_supported": False,
            "error": None,
        }
        
        try:
            # Buscar el dispositivo
            devices = sd.query_devices()
            device_index = None
            for i, dev in enumerate(devices):
                if f"{sd.query_hostapis()[dev['hostapi']]['name']}|{dev['name']}" == stable_id:
                    device_index = i
                    break
            
            if device_index is None:
                result["error"] = "Dispositivo no encontrado"
                return result
            
            result["available"] = True
            
            # Probar captura (si es dispositivo de entrada)
            if devices[device_index]["max_input_channels"] > 0:
                try:
                    # Intentar abrir un stream de captura breve
                    stream = sd.InputStream(
                        device=device_index,
                        channels=1,
                        samplerate=16000,
                        blocksize=512,
                        dtype="float32",
                    )
                    stream.start()
                    stream.stop()
                    stream.close()
                    result["can_capture"] = True
                except Exception as e:
                    result["error"] = f"Error de captura: {e}"
            
            # Probar reproducción (si es dispositivo de salida)
            if devices[device_index]["max_output_channels"] > 0:
                try:
                    # Intentar abrir un stream de salida breve
                    stream = sd.OutputStream(
                        device=device_index,
                        channels=1,
                        samplerate=16000,
                        blocksize=512,
                        dtype="float32",
                    )
                    stream.start()
                    stream.stop()
                    stream.close()
                    result["can_play"] = True
                except Exception as e:
                    result["error"] = f"Error de reproducción: {e}"
            
            # Verificar sample rate
            try:
                info = sd.query_devices(device_index)
                if info["default_samplerate"] > 0:
                    result["sample_rate_supported"] = True
            except Exception:
                pass
            
            # Verificar canales
            try:
                info = sd.query_devices(device_index)
                if info["max_input_channels"] > 0 or info["max_output_channels"] > 0:
                    result["channels_supported"] = True
            except Exception:
                pass
        
        except Exception as e:
            result["error"] = str(e)
        
        return result
