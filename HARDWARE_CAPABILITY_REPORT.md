# Informe de Capacidades de Hardware

## Resumen

Este documento describe las capacidades de hardware detectadas por el `HardwareCapabilityEngine` de MARK 7.13.

## CPU

### Información Detectada
- **Fabricante**: Intel, AMD, etc.
- **Modelo**: Nombre del procesador
- **Núcleos lógicos**: Número de hilos
- **Núcleos físicos**: Número de núcleos reales
- **Frecuencia**: Actual, mínima, máxima (MHz)
- **Uso**: Porcentaje de uso en tiempo real
- **Arquitectura**: x86_64, arm64, etc.

### Métodos de Detección
- **Windows**: `wmic cpu get Manufacturer,Name`
- **Linux**: `/proc/cpuinfo`
- **macOS**: `platform.processor()`
- **Fallback**: `platform.machine()` y `os.cpu_count()`

### Ejemplo
```python
{
    "manufacturer": "Intel",
    "model": "Intel(R) Core(TM) i7-10700K CPU @ 3.80GHz",
    "count_logical": 16,
    "count_physical": 8,
    "freq_current_mhz": 3800.0,
    "freq_min_mhz": 800.0,
    "freq_max_mhz": 5000.0,
    "percent": 15.2,
    "architecture": "AMD64",
    "is_64bit": True,
}
```

## RAM

### Información Detectada
- **Total**: Memoria total en bytes y GB
- **Disponible**: Memoria disponible en bytes y GB
- **Usada**: Memoria usada en bytes y GB
- **Porcentaje**: Porcentaje de uso
- **Presión**: low, medium, high, critical

### Niveles de Presión
- **Low**: < 50% de uso
- **Medium**: 50-75% de uso
- **High**: 75-90% de uso
- **Critical**: > 90% de uso

### Ejemplo
```python
{
    "total_bytes": 34359738368,  # 32 GB
    "available_bytes": 17179869184,  # 16 GB
    "used_bytes": 17179869184,  # 16 GB
    "percent": 50.0,
    "total_gb": 32.0,
    "available_gb": 16.0,
    "used_gb": 16.0,
    "pressure": "low",
}
```

## GPU

### Proveedores Soportados
- **NVIDIA**: pynvml, nvidia-smi
- **AMD**: wmic (Windows), lspci (Linux)
- **Intel**: wmic (Windows), lspci (Linux)
- **Sin GPU**: Detección de GPU integrada

### Información Detectada
- **Fabricante**: NVIDIA, AMD, Intel
- **Modelo**: Nombre de la GPU
- **Memoria**: Total, usada, libre (bytes y GB)
- **Driver**: Versión del driver
- **CUDA**: Disponibilidad y versión
- **OpenCL**: Disponibilidad
- **Vulkan**: Disponibilidad
- **Proveedor**: nvidia, amd, intel, none

### Ejemplo NVIDIA
```python
{
    "available": True,
    "manufacturer": "NVIDIA",
    "model": "NVIDIA GeForce RTX 3070",
    "memory_total_bytes": 8589934592,  # 8 GB
    "memory_used_bytes": 2147483648,  # 2 GB
    "memory_free_bytes": 6442450944,  # 6 GB
    "memory_total_gb": 8.0,
    "memory_used_gb": 2.0,
    "memory_free_gb": 6.0,
    "driver_version": "525.60.13",
    "cuda_available": True,
    "cuda_version": "12.0",
    "opencl_available": True,
    "vulkan_available": True,
    "provider": "nvidia",
}
```

### Ejemplo Sin GPU
```python
{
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
    "provider": "none",
}
```

## Almacenamiento

### Información Detectada
- **Total**: Almacenamiento total en bytes y GB
- **Usado**: Almacenamiento usado en bytes y GB
- **Libre**: Almacenamiento libre en bytes y GB
- **Porcentaje**: Porcentaje de uso

### Ejemplo
```python
{
    "total_bytes": 536870912000,  # 500 GB
    "used_bytes": 268435456000,  # 250 GB
    "free_bytes": 268435456000,  # 250 GB
    "percent": 50.0,
    "total_gb": 500.0,
    "used_gb": 250.0,
    "free_gb": 250.0,
}
```

## Red

### Información Detectada
- **Interfaces**: Lista de interfaces de red
- **Activas**: Interfaces activas
- **Conectado**: Si hay conexión
- **Tipo**: ethernet, wifi, unknown
- **Tráfico**: Bytes enviados y recibidos

### Ejemplo
```python
{
    "interfaces": [
        {
            "name": "eth0",
            "is_up": True,
            "addresses": [
                {
                    "family": "AddressFamily.AF_INET",
                    "address": "192.168.1.100",
                    "netmask": "255.255.255.0",
                }
            ],
        }
    ],
    "active_interfaces": ["eth0"],
    "total_bytes_sent": 1024000,
    "total_bytes_recv": 2048000,
    "is_connected": True,
    "connection_type": "ethernet",
}
```

## Limitaciones

### GPU AMD/Intel
- Implementación básica
- Puede no detectar todas las GPUs
- Memoria puede ser estimada

### GPU NVIDIA
- Completa con pynvml/nvidia-smi
- Requiere drivers instalados
- Puede fallar si no hay CUDA

### CPU
- Fabricante puede ser "Unknown" en algunas plataformas
- Frecuencia puede no estar disponible en todos los sistemas

### Memoria
- Presión es estimación basada en porcentaje
- No considera swap o memoria comprimida

## Recomendaciones

### Para Mejorar Detección
1. **GPU AMD**: Integrar ROCm para mejor detección
2. **GPU Intel**: Integrar Intel GPU APIs
3. **CPU**: Usar librerías específicas por plataforma
4. **Memoria**: Considerar swap y memoria comprimida

### Para Producción
1. **Caching**: Cachear resultados para evitar llamadas frecuentes
2. **Fallbacks**: Implementar fallbacks para cada proveedor
3. **Validación**: Validar datos antes de usar
4. **Logging**: Registrar errores de detección
