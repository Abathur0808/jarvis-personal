"""Motor de capacidades de hardware mejorado.

Implementa detección detallada de CPU, RAM y GPU con múltiples proveedores.
"""

from __future__ import annotations

import platform
import subprocess
from typing import Any

try:
    import psutil
except ImportError:
    psutil = None  # type: ignore[assignment]


class HardwareCapabilityEngine:
    """Motor de capacidades de hardware con múltiples proveedores."""
    
    def __init__(self) -> None:
        self._cpu_info: dict[str, Any] | None = None
        self._memory_info: dict[str, Any] | None = None
        self._gpu_info: dict[str, Any] | None = None
        self._storage_info: dict[str, Any] | None = None
        self._network_info: dict[str, Any] | None = None
    
    def get_cpu_info(self) -> dict[str, Any]:
        """Obtiene información detallada de la CPU."""
        if self._cpu_info is not None:
            return self._cpu_info
        
        info = {
            "manufacturer": "Unknown",
            "model": "Unknown",
            "count_logical": 1,
            "count_physical": 1,
            "freq_current_mhz": None,
            "freq_min_mhz": None,
            "freq_max_mhz": None,
            "percent": 0.0,
            "architecture": platform.machine(),
            "is_64bit": platform.architecture()[0] == "64bit",
        }
        
        if psutil is not None:
            try:
                info["count_logical"] = psutil.cpu_count(logical=True) or 1
                info["count_physical"] = psutil.cpu_count(logical=False) or 1
                info["model"] = platform.processor() or "Unknown"
                
                # Intentar obtener fabricante
                try:
                    if platform.system() == "Windows":
                        # En Windows, usar wmic o PowerShell
                        result = subprocess.run(
                            ["wmic", "cpu", "get", "Manufacturer,Name", "/format:csv"],
                            capture_output=True,
                            text=True,
                            timeout=5
                        )
                        if result.returncode == 0:
                            lines = result.stdout.strip().split('\n')
                            if len(lines) > 1:
                                parts = lines[1].split(',')
                                if len(parts) >= 3:
                                    info["manufacturer"] = parts[1].strip()
                                    info["model"] = parts[2].strip()
                    elif platform.system() == "Linux":
                        # En Linux, leer /proc/cpuinfo
                        with open("/proc/cpuinfo", "r") as f:
                            for line in f:
                                if line.startswith("vendor_id"):
                                    info["manufacturer"] = line.split(":")[1].strip()
                                elif line.startswith("model name"):
                                    info["model"] = line.split(":")[1].strip()
                                elif line.startswith("cpu MHz"):
                                    info["freq_current_mhz"] = float(line.split(":")[1].strip())
                except Exception:
                    pass
                
                # Frecuencia de CPU
                try:
                    freq = psutil.cpu_freq()
                    if freq:
                        info["freq_current_mhz"] = freq.current
                        info["freq_min_mhz"] = freq.min
                        info["freq_max_mhz"] = freq.max
                except Exception:
                    pass
                
                # Uso de CPU
                try:
                    info["percent"] = psutil.cpu_percent(interval=0.1)
                except Exception:
                    pass
            except Exception:
                pass
        else:
            import os
            info["count_logical"] = os.cpu_count() or 1
            info["count_physical"] = info["count_logical"]
        
        self._cpu_info = info
        return info
    
    def get_memory_info(self) -> dict[str, Any]:
        """Obtiene información detallada de la memoria."""
        if self._memory_info is not None:
            return self._memory_info
        
        info = {
            "total_bytes": 0,
            "available_bytes": 0,
            "used_bytes": 0,
            "percent": 0.0,
            "total_gb": 0.0,
            "available_gb": 0.0,
            "used_gb": 0.0,
            "pressure": "unknown",  # low, medium, high, critical
        }
        
        if psutil is not None:
            try:
                mem = psutil.virtual_memory()
                info["total_bytes"] = mem.total
                info["available_bytes"] = mem.available
                info["used_bytes"] = mem.used
                info["percent"] = mem.percent
                info["total_gb"] = mem.total / (1024 ** 3)
                info["available_gb"] = mem.available / (1024 ** 3)
                info["used_gb"] = mem.used / (1024 ** 3)
                
                # Determinar presión de memoria
                if mem.percent < 50:
                    info["pressure"] = "low"
                elif mem.percent < 75:
                    info["pressure"] = "medium"
                elif mem.percent < 90:
                    info["pressure"] = "high"
                else:
                    info["pressure"] = "critical"
            except Exception:
                pass
        
        self._memory_info = info
        return info
    
    def get_gpu_info(self) -> dict[str, Any]:
        """Obtiene información de la GPU con múltiples proveedores."""
        if self._gpu_info is not None:
            return self._gpu_info
        
        info = {
            "available": False,
            "manufacturer": "Unknown",
            "model": "Unknown",
            "memory_total_bytes": 0,
            "memory_used_bytes": 0,
            "memory_free_bytes": 0,
            "memory_total_gb": 0.0,
            "memory_used_gb": 0.0,
            "memory_free_gb": 0.0,
            "driver_version": "",
            "cuda_available": False,
            "cuda_version": "",
            "opencl_available": False,
            "vulkan_available": False,
            "provider": "none",  # nvidia, amd, intel, none
        }
        
        # Intentar NVIDIA con pynvml o nvidia-smi
        nvidia_info = self._get_nvidia_gpu_info()
        if nvidia_info.get("available"):
            info.update(nvidia_info)
            info["provider"] = "nvidia"
        
        # Intentar AMD
        amd_info = self._get_amd_gpu_info()
        if amd_info.get("available") and not info["available"]:
            info.update(amd_info)
            info["provider"] = "amd"
        
        # Intentar Intel
        intel_info = self._get_intel_gpu_info()
        if intel_info.get("available") and not info["available"]:
            info.update(intel_info)
            info["provider"] = "intel"
        
        # Verificar CUDA
        try:
            import torch
            if torch.cuda.is_available():
                info["cuda_available"] = True
                info["cuda_version"] = torch.version.cuda or ""
        except ImportError:
            pass
        
        # Verificar OpenCL
        try:
            import pyopencl as cl
            platforms = cl.get_platforms()
            if platforms:
                info["opencl_available"] = True
        except ImportError:
            pass
        
        # Verificar Vulkan
        try:
            import vulkan
            info["vulkan_available"] = True
        except ImportError:
            pass
        
        self._gpu_info = info
        return info
    
    def _get_nvidia_gpu_info(self) -> dict[str, Any]:
        """Obtiene información de GPU NVIDIA."""
        info = {
            "available": False,
            "manufacturer": "NVIDIA",
            "model": "Unknown",
            "memory_total_bytes": 0,
            "memory_used_bytes": 0,
            "memory_free_bytes": 0,
            "memory_total_gb": 0.0,
            "memory_used_gb": 0.0,
            "memory_free_gb": 0.0,
            "driver_version": "",
        }
        
        # Intentar con pynvml
        try:
            import pynvml
            pynvml.nvmlInit()
            device_count = pynvml.nvmlDeviceGetCount()
            if device_count > 0:
                handle = pynvml.nvmlDeviceGetHandleByIndex(0)
                info["available"] = True
                info["model"] = pynvml.nvmlDeviceGetName(handle)
                info["driver_version"] = pynvml.nvmlSystemGetDriverVersion()
                
                # Memoria
                mem_info = pynvml.nvmlDeviceGetMemoryInfo(handle)
                info["memory_total_bytes"] = mem_info.total
                info["memory_used_bytes"] = mem_info.used
                info["memory_free_bytes"] = mem_info.free
                info["memory_total_gb"] = mem_info.total / (1024 ** 3)
                info["memory_used_gb"] = mem_info.used / (1024 ** 3)
                info["memory_free_gb"] = mem_info.free / (1024 ** 3)
            pynvml.nvmlShutdown()
        except ImportError:
            # Fallback a nvidia-smi
            try:
                result = subprocess.run(
                    ["nvidia-smi", "--query-gpu=name,memory.total,memory.used,memory.free,driver_version", "--format=csv,noheader,nounits"],
                    capture_output=True,
                    text=True,
                    timeout=5
                )
                if result.returncode == 0 and result.stdout.strip():
                    lines = result.stdout.strip().split('\n')
                    if lines:
                        parts = [p.strip() for p in lines[0].split(',')]
                        if len(parts) >= 4:
                            info["available"] = True
                            info["model"] = parts[0]
                            info["memory_total_bytes"] = int(parts[1]) * 1024 * 1024
                            info["memory_used_bytes"] = int(parts[2]) * 1024 * 1024
                            info["memory_free_bytes"] = int(parts[3]) * 1024 * 1024
                            info["memory_total_gb"] = info["memory_total_bytes"] / (1024 ** 3)
                            info["memory_used_gb"] = info["memory_used_bytes"] / (1024 ** 3)
                            info["memory_free_gb"] = info["memory_free_bytes"] / (1024 ** 3)
                            info["driver_version"] = parts[4] if len(parts) > 4 else ""
            except Exception:
                pass
        except Exception:
            pass
        
        return info
    
    def _get_amd_gpu_info(self) -> dict[str, Any]:
        """Obtiene información de GPU AMD."""
        info = {
            "available": False,
            "manufacturer": "AMD",
            "model": "Unknown",
            "memory_total_bytes": 0,
            "memory_used_bytes": 0,
            "memory_free_bytes": 0,
            "memory_total_gb": 0.0,
            "memory_used_gb": 0.0,
            "memory_free_gb": 0.0,
            "driver_version": "",
        }
        
        # En Windows, usar wmic o PowerShell
        if platform.system() == "Windows":
            try:
                result = subprocess.run(
                    ["wmic", "path", "win32_VideoController", "get", "Name,AdapterRAM,DriverVersion", "/format:csv"],
                    capture_output=True,
                    text=True,
                    timeout=5
                )
                if result.returncode == 0:
                    lines = result.stdout.strip().split('\n')
                    for line in lines[1:]:
                        parts = line.split(',')
                        if len(parts) >= 4:
                            name = parts[2].strip()
                            if "AMD" in name or "Radeon" in name:
                                info["available"] = True
                                info["model"] = name
                                info["driver_version"] = parts[3].strip()
                                # AdapterRAM está en bytes
                                try:
                                    ram = int(parts[1].strip())
                                    info["memory_total_bytes"] = ram
                                    info["memory_total_gb"] = ram / (1024 ** 3)
                                except Exception:
                                    pass
                                break
            except Exception:
                pass
        
        # En Linux, usar lspci o rocm-smi
        elif platform.system() == "Linux":
            try:
                result = subprocess.run(
                    ["lspci", "-vmm", "-s", "$(lspci | grep -i vga | cut -d' ' -f1)"],
                    capture_output=True,
                    text=True,
                    timeout=5
                )
                if result.returncode == 0 and "AMD" in result.stdout:
                    info["available"] = True
                    # Parsear información básica
                    for line in result.stdout.split('\n'):
                        if line.startswith("Device:"):
                            info["model"] = line.split(":")[1].strip()
            except Exception:
                pass
        
        return info
    
    def _get_intel_gpu_info(self) -> dict[str, Any]:
        """Obtiene información de GPU Intel."""
        info = {
            "available": False,
            "manufacturer": "Intel",
            "model": "Unknown",
            "memory_total_bytes": 0,
            "memory_used_bytes": 0,
            "memory_free_bytes": 0,
            "memory_total_gb": 0.0,
            "memory_used_gb": 0.0,
            "memory_free_gb": 0.0,
            "driver_version": "",
        }
        
        # En Windows, usar wmic o PowerShell
        if platform.system() == "Windows":
            try:
                result = subprocess.run(
                    ["wmic", "path", "win32_VideoController", "get", "Name,AdapterRAM,DriverVersion", "/format:csv"],
                    capture_output=True,
                    text=True,
                    timeout=5
                )
                if result.returncode == 0:
                    lines = result.stdout.strip().split('\n')
                    for line in lines[1:]:
                        parts = line.split(',')
                        if len(parts) >= 4:
                            name = parts[2].strip()
                            if "Intel" in name or "HD Graphics" in name:
                                info["available"] = True
                                info["model"] = name
                                info["driver_version"] = parts[3].strip()
                                # AdapterRAM está en bytes
                                try:
                                    ram = int(parts[1].strip())
                                    info["memory_total_bytes"] = ram
                                    info["memory_total_gb"] = ram / (1024 ** 3)
                                except Exception:
                                    pass
                                break
            except Exception:
                pass
        
        # En Linux, usar lspci
        elif platform.system() == "Linux":
            try:
                result = subprocess.run(
                    ["lspci", "-vmm", "-s", "$(lspci | grep -i vga | cut -d' ' -f1)"],
                    capture_output=True,
                    text=True,
                    timeout=5
                )
                if result.returncode == 0 and "Intel" in result.stdout:
                    info["available"] = True
                    # Parsear información básica
                    for line in result.stdout.split('\n'):
                        if line.startswith("Device:"):
                            info["model"] = line.split(":")[1].strip()
            except Exception:
                pass
        
        return info
    
    def get_storage_info(self) -> dict[str, Any]:
        """Obtiene información del almacenamiento."""
        if self._storage_info is not None:
            return self._storage_info
        
        info = {
            "total_bytes": 0,
            "used_bytes": 0,
            "free_bytes": 0,
            "percent": 0.0,
            "total_gb": 0.0,
            "used_gb": 0.0,
            "free_gb": 0.0,
        }
        
        if psutil is not None:
            try:
                disk = psutil.disk_usage("/")
                info["total_bytes"] = disk.total
                info["used_bytes"] = disk.used
                info["free_bytes"] = disk.free
                info["percent"] = disk.percent
                info["total_gb"] = disk.total / (1024 ** 3)
                info["used_gb"] = disk.used / (1024 ** 3)
                info["free_gb"] = disk.free / (1024 ** 3)
            except Exception:
                pass
        
        self._storage_info = info
        return info
    
    def get_network_info(self) -> dict[str, Any]:
        """Obtiene información de la red."""
        if self._network_info is not None:
            return self._network_info
        
        info = {
            "interfaces": [],
            "active_interfaces": [],
            "total_bytes_sent": 0,
            "total_bytes_recv": 0,
            "is_connected": False,
            "connection_type": "unknown",
        }
        
        if psutil is not None:
            try:
                # Interfaces de red
                interfaces = psutil.net_if_addrs()
                stats = psutil.net_if_stats()
                
                for name, addrs in interfaces.items():
                    if name in stats:
                        is_up = stats[name].isup
                        interface_info = {
                            "name": name,
                            "is_up": is_up,
                            "addresses": [],
                        }
                        
                        for addr in addrs:
                            interface_info["addresses"].append({
                                "family": str(addr.family),
                                "address": addr.address,
                                "netmask": addr.netmask,
                            })
                        
                        info["interfaces"].append(interface_info)
                        if is_up:
                            info["active_interfaces"].append(name)
                            info["is_connected"] = True
                
                # Determinar tipo de conexión
                if info["active_interfaces"]:
                    # Intentar determinar si es WiFi o Ethernet
                    for iface in info["active_interfaces"]:
                        if "wifi" in iface.lower() or "wireless" in iface.lower():
                            info["connection_type"] = "wifi"
                            break
                        elif "eth" in iface.lower() or "ethernet" in iface.lower():
                            info["connection_type"] = "ethernet"
                            break
                    else:
                        info["connection_type"] = "unknown"
                
                # Estadísticas de red
                net_io = psutil.net_io_counters()
                if net_io:
                    info["total_bytes_sent"] = net_io.bytes_sent
                    info["total_bytes_recv"] = net_io.bytes_recv
            except Exception:
                pass
        
        self._network_info = info
        return info
    
    def clear_cache(self) -> None:
        """Limpia la caché de información."""
        self._cpu_info = None
        self._memory_info = None
        self._gpu_info = None
        self._storage_info = None
        self._network_info = None
