"""Proveedor de capacidades de hardware.

Implementa la interfaz HardwareCapabilityProvider para detectar y reportar
capacidades del hardware del sistema: CPU, memoria, GPU, almacenamiento.
"""

from __future__ import annotations

import platform
from typing import Any

try:
    import psutil
except ImportError:
    psutil = None  # type: ignore[assignment]

from backend.voice.universal import HardwareCapabilityProvider


class SystemHardwareCapabilityProvider:
    """Implementación de HardwareCapabilityProvider usando psutil."""
    
    def get_cpu_info(self) -> dict[str, Any]:
        """Devuelve información detallada de la CPU."""
        info = {
            "count_logical": 1,
            "count_physical": 1,
            "name": "Unknown",
            "freq_current_mhz": None,
            "freq_min_mhz": None,
            "freq_max_mhz": None,
            "percent": 0.0,
        }
        
        if psutil is not None:
            try:
                info["count_logical"] = psutil.cpu_count(logical=True) or 1
                info["count_physical"] = psutil.cpu_count(logical=False) or 1
                info["name"] = platform.processor() or "Unknown"
                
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
        
        return info
    
    def get_memory_info(self) -> dict[str, Any]:
        """Devuelve información detallada de la memoria."""
        info = {
            "total_bytes": 0,
            "available_bytes": 0,
            "used_bytes": 0,
            "percent": 0.0,
            "total_gb": 0.0,
            "available_gb": 0.0,
            "used_gb": 0.0,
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
            except Exception:
                pass
        
        return info
    
    def get_gpu_info(self) -> dict[str, Any]:
        """Devuelve información de la GPU."""
        info = {
            "available": False,
            "name": "",
            "memory_total_bytes": 0,
            "memory_used_bytes": 0,
            "memory_free_bytes": 0,
            "memory_total_gb": 0.0,
            "memory_used_gb": 0.0,
            "memory_free_gb": 0.0,
            "driver_version": "",
            "cuda_available": False,
            "cuda_version": "",
        }
        
        # Intentar detectar GPU NVIDIA con nvidia-smi
        try:
            import subprocess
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
                        info["name"] = parts[0]
                        info["memory_total_bytes"] = int(parts[1]) * 1024 * 1024  # MB to bytes
                        info["memory_used_bytes"] = int(parts[2]) * 1024 * 1024
                        info["memory_free_bytes"] = int(parts[3]) * 1024 * 1024
                        info["memory_total_gb"] = info["memory_total_bytes"] / (1024 ** 3)
                        info["memory_used_gb"] = info["memory_used_bytes"] / (1024 ** 3)
                        info["memory_free_gb"] = info["memory_free_bytes"] / (1024 ** 3)
                        info["driver_version"] = parts[4] if len(parts) > 4 else ""
        except Exception:
            pass
        
        # Verificar CUDA
        try:
            import torch
            if torch.cuda.is_available():
                info["cuda_available"] = True
                info["cuda_version"] = torch.version.cuda or ""
        except ImportError:
            pass
        
        return info
    
    def get_storage_info(self) -> dict[str, Any]:
        """Devuelve información del almacenamiento."""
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
        
        return info
    
    def get_network_info(self) -> dict[str, Any]:
        """Devuelve información de la red."""
        info = {
            "interfaces": [],
            "active_interfaces": [],
            "total_bytes_sent": 0,
            "total_bytes_recv": 0,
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
                
                # Estadísticas de red
                net_io = psutil.net_io_counters()
                if net_io:
                    info["total_bytes_sent"] = net_io.bytes_sent
                    info["total_bytes_recv"] = net_io.bytes_recv
            except Exception:
                pass
        
        return info
