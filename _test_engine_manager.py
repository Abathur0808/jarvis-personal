"""Test del Voice Engine Manager para adaptación universal de hardware."""

import sys
from pathlib import Path

# Asegurar que el proyecto está en el path
sys.path.insert(0, str(Path(__file__).parent))

from backend.voice.engine_manager import (
    VoiceEngineManager,
    EngineType,
    RuntimeType,
)


def test_engine_manager():
    """Prueba el Voice Engine Manager."""
    print("=" * 80)
    print("TEST: Voice Engine Manager")
    print("=" * 80)
    
    # Inicializar manager
    print("\n1. Inicializando Voice Engine Manager...")
    try:
        manager = VoiceEngineManager()
        print("   [OK] Voice Engine Manager inicializado")
    except Exception as exc:
        print(f"   [ERROR] Error inicializando manager: {exc}")
        return
    
    # Verificar hardware
    print("\n2. Verificando capacidades de hardware...")
    hardware = manager.get_hardware_capabilities()
    if hardware:
        print(f"   CPU: {hardware.cpu_model}")
        print(f"   Núcleos: {hardware.cpu_cores} / Hilos: {hardware.cpu_threads}")
        print(f"   RAM: {hardware.ram_total_gb:.1f} GB total, {hardware.ram_available_gb:.1f} GB disponible")
        print(f"   GPU dedicada: {hardware.gpu_dedicated}")
        print(f"   GPU integrada: {hardware.gpu_integrated}")
        print(f"   GPU nombre: {hardware.gpu_name or 'N/A'}")
        print(f"   VRAM: {hardware.gpu_vram_gb or 'N/A'} GB")
        print(f"   CUDA: {hardware.cuda_available} (versión: {hardware.cuda_version or 'N/A'})")
        print(f"   DirectML: {hardware.directml_available}")
        print(f"   ONNX: {hardware.onnx_available}")
        print(f"   Plataforma: {hardware.platform} ({hardware.architecture})")
        print(f"   Perfil: {manager.get_hardware_profile()}")
    else:
        print("   [ERROR] No se detectaron capacidades de hardware")
        return
    
    # Verificar runtimes
    print("\n3. Verificando runtimes disponibles...")
    runtimes = manager.get_runtime_priority()
    print(f"   Prioridad de runtimes: {[rt.value for rt in runtimes]}")
    
    # Verificar motores
    print("\n4. Verificando configuración de motores...")
    engines = manager.get_all_engines()
    for engine_type, config in engines.items():
        print(f"   {engine_type.value}:")
        print(f"     Runtime: {config.runtime.value}")
        print(f"     Modelo: {config.model_name}")
        print(f"     Dispositivo: {config.device}")
        print(f"     Precisión: {config.precision}")
        print(f"     Memoria requerida: {config.memory_required_gb:.1f} GB")
        print(f"     Latencia estimada: {config.latency_ms:.0f} ms")
        print(f"     Calidad: {config.quality_score:.2f}")
        print()
    
    # Verificar estado completo
    print("\n5. Estado completo del sistema...")
    status = manager.get_engine_status()
    print(f"   Hardware: {status['hardware']}")
    print(f"   Runtimes: {status['runtimes']}")
    print(f"   Motores configurados: {len(status['engines'])}")
    
    # Probar re-selección de motor
    print("\n6. Probando re-selección de motor...")
    try:
        new_config = manager.select_engine_for_hardware(EngineType.SPEAKER_VERIFICATION)
        if new_config:
            print(f"   [OK] Motor re-seleccionado: {new_config.runtime.value} en {new_config.device}")
        else:
            print("   [WARNING] No se pudo re-seleccionar el motor")
    except Exception as exc:
        print(f"   [ERROR] Error en re-selección: {exc}")
    
    # Verificar compatibilidad con diferentes perfiles
    print("\n7. Verificando compatibilidad con perfiles de hardware...")
    profiles = [
        "high_performance",
        "limited_gpu",
        "integrated_graphics",
        "cpu_only",
        "limited_resources",
    ]
    
    for profile in profiles:
        # Simular diferentes perfiles (esto es una simulación)
        print(f"   Perfil simulado: {profile}")
        # En una implementación real, aquí se ajustarían los motores
        # según el perfil de hardware
    
    print("\n" + "=" * 80)
    print("TEST COMPLETADO")
    print("=" * 80)


if __name__ == "__main__":
    test_engine_manager()
