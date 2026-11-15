"""Tests para el motor de ejecución adaptativo.

Verifica que el motor de adaptación funciona correctamente en diferentes escenarios.
"""

from __future__ import annotations

import numpy as np
import pytest
from unittest.mock import MagicMock, patch

from backend.voice.universal import (
    EnvironmentInfo,
    PlatformType,
    CapabilityStatus,
    RuntimeProfile,
    AudioFormat,
)
from backend.voice.universal.hardware_engine import HardwareCapabilityEngine
from backend.voice.universal.adaptive_profiles import AdaptiveRuntimeProfileEngine
from backend.voice.universal.supervisor import RuntimeSupervisor
from backend.voice.universal.safe_config import SafeConfigurationEngine


class TestHardwareCapabilityEngine:
    """Tests para el motor de capacidades de hardware."""
    
    def test_get_cpu_info(self):
        """Verifica que se puede obtener información de CPU."""
        engine = HardwareCapabilityEngine()
        cpu_info = engine.get_cpu_info()
        
        assert cpu_info["count_logical"] > 0
        assert cpu_info["count_physical"] > 0
        assert cpu_info["manufacturer"] != ""
        assert cpu_info["model"] != ""
        assert cpu_info["architecture"] != ""
    
    def test_get_memory_info(self):
        """Verifica que se puede obtener información de memoria."""
        engine = HardwareCapabilityEngine()
        mem_info = engine.get_memory_info()
        
        assert mem_info["total_bytes"] > 0
        assert mem_info["available_bytes"] > 0
        assert mem_info["total_gb"] > 0
        assert mem_info["available_gb"] > 0
        assert mem_info["pressure"] in ["low", "medium", "high", "critical"]
    
    def test_get_gpu_info(self):
        """Verifica que se puede obtener información de GPU."""
        engine = HardwareCapabilityEngine()
        gpu_info = engine.get_gpu_info()
        
        # GPU puede o no estar disponible
        assert "available" in gpu_info
        assert "manufacturer" in gpu_info
        assert "model" in gpu_info
        assert "provider" in gpu_info
        assert gpu_info["provider"] in ["nvidia", "amd", "intel", "none"]
    
    def test_get_storage_info(self):
        """Verifica que se puede obtener información de almacenamiento."""
        engine = HardwareCapabilityEngine()
        storage_info = engine.get_storage_info()
        
        assert storage_info["total_bytes"] > 0
        assert storage_info["free_bytes"] > 0
        assert storage_info["total_gb"] > 0
        assert storage_info["free_gb"] > 0
    
    def test_get_network_info(self):
        """Verifica que se puede obtener información de red."""
        engine = HardwareCapabilityEngine()
        network_info = engine.get_network_info()
        
        assert "is_connected" in network_info
        assert "connection_type" in network_info
        assert "active_interfaces" in network_info


class TestAdaptiveRuntimeProfileEngine:
    """Tests para el motor de perfiles adaptativos."""
    
    def test_evaluate_environment(self):
        """Verifica que se puede evaluar el entorno."""
        engine = AdaptiveRuntimeProfileEngine()
        
        env = EnvironmentInfo(
            platform=PlatformType.WINDOWS,
            platform_version="10.0",
            architecture="AMD64",
            cpu_count=8,
            cpu_name="Test CPU",
            total_memory_gb=16.0,
            available_memory_gb=8.0,
            total_disk_gb=500.0,
            available_disk_gb=200.0,
        )
        
        evaluation = engine.evaluate_environment(env)
        
        assert "environment_hash" in evaluation
        assert "capabilities" in evaluation
        assert "limitations" in evaluation
        assert "recommendations" in evaluation
        assert "profile_suggestion" in evaluation
        
        # Verificar capacidades
        assert "cpu" in evaluation["capabilities"]
        assert "memory" in evaluation["capabilities"]
        assert "gpu" in evaluation["capabilities"]
        assert "storage" in evaluation["capabilities"]
        assert "network" in evaluation["capabilities"]
    
    def test_generate_profile(self):
        """Verifica que se puede generar un perfil."""
        engine = AdaptiveRuntimeProfileEngine()
        
        env = EnvironmentInfo(
            platform=PlatformType.WINDOWS,
            platform_version="10.0",
            architecture="AMD64",
            cpu_count=8,
            cpu_name="Test CPU",
            total_memory_gb=16.0,
            available_memory_gb=8.0,
            total_disk_gb=500.0,
            available_disk_gb=200.0,
        )
        
        profile = engine.generate_profile(env)
        
        assert profile is not None
        assert profile.profile_id != ""
        assert profile.profile_name != ""
        assert profile.sample_rate == 16000
        assert profile.block_size > 0
        assert profile.channels == 1
    
    def test_profile_recommendations(self):
        """Verifica que las recomendaciones son correctas."""
        engine = AdaptiveRuntimeProfileEngine()
        
        # Mock hardware engine para retornar valores específicos
        with patch.object(engine._hardware_engine, 'get_memory_info') as mock_mem, \
             patch.object(engine._hardware_engine, 'get_gpu_info') as mock_gpu, \
             patch.object(engine._hardware_engine, 'get_cpu_info') as mock_cpu, \
             patch.object(engine._hardware_engine, 'get_storage_info') as mock_storage, \
             patch.object(engine._hardware_engine, 'get_network_info') as mock_network:
            
            # Configurar mocks para entorno con poca memoria
            mock_mem.return_value = {
                "total_bytes": 4 * 1024**3,
                "available_bytes": 2 * 1024**3,
                "used_bytes": 2 * 1024**3,
                "percent": 50.0,
                "total_gb": 4.0,
                "available_gb": 2.0,
                "used_gb": 2.0,
                "pressure": "medium",
            }
            
            mock_gpu.return_value = {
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
            
            mock_cpu.return_value = {
                "manufacturer": "Test",
                "model": "Test CPU",
                "count_logical": 4,
                "count_physical": 4,
                "freq_current_mhz": 2000.0,
                "freq_min_mhz": 1000.0,
                "freq_max_mhz": 3000.0,
                "percent": 10.0,
                "architecture": "AMD64",
                "is_64bit": True,
            }
            
            mock_storage.return_value = {
                "total_bytes": 100 * 1024**3,
                "used_bytes": 50 * 1024**3,
                "free_bytes": 50 * 1024**3,
                "percent": 50.0,
                "total_gb": 100.0,
                "used_gb": 50.0,
                "free_gb": 50.0,
            }
            
            mock_network.return_value = {
                "interfaces": [],
                "active_interfaces": ["eth0"],
                "total_bytes_sent": 0,
                "total_bytes_recv": 0,
                "is_connected": True,
                "connection_type": "ethernet",
            }
            
            # Entorno con poca memoria
            env_low_mem = EnvironmentInfo(
                platform=PlatformType.WINDOWS,
                platform_version="10.0",
                architecture="AMD64",
                cpu_count=4,
                cpu_name="Test CPU",
                total_memory_gb=4.0,
                available_memory_gb=2.0,
                total_disk_gb=100.0,
                available_disk_gb=50.0,
            )
            
            evaluation = engine.evaluate_environment(env_low_mem)
            
            # Verificar que se recomiendan modelos más pequeños
            assert evaluation["recommendations"]["stt_model_size"] in ["tiny", "base"]
            assert evaluation["recommendations"]["llm_context_size"] <= 3072
    
    def test_gpu_recommendations(self):
        """Verifica que las recomendaciones de GPU son correctas."""
        engine = AdaptiveRuntimeProfileEngine()
        
        # Mock GPU disponible
        with patch.object(engine._hardware_engine, 'get_gpu_info') as mock_gpu:
            mock_gpu.return_value = {
                "available": True,
                "manufacturer": "NVIDIA",
                "model": "RTX 3070",
                "memory_total_gb": 8.0,
                "memory_free_gb": 6.0,
                "provider": "nvidia",
                "cuda_available": True,
                "opencl_available": True,
                "vulkan_available": True,
            }
            
            env = EnvironmentInfo(
                platform=PlatformType.WINDOWS,
                platform_version="10.0",
                architecture="AMD64",
                cpu_count=8,
                cpu_name="Test CPU",
                total_memory_gb=16.0,
                available_memory_gb=8.0,
                total_disk_gb=500.0,
                available_disk_gb=200.0,
                gpu_available=True,
                gpu_name="RTX 3070",
                gpu_memory_gb=8.0,
            )
            
            evaluation = engine.evaluate_environment(env)
            
            # Verificar que se recomienda CUDA
            assert evaluation["recommendations"]["stt_device"] == "cuda"
            assert evaluation["recommendations"]["stt_compute_type"] == "float16"


class TestRuntimeSupervisor:
    """Tests para el supervisor de ejecución."""
    
    def test_start_stop(self):
        """Verifica que se puede iniciar y detener el supervisor."""
        supervisor = RuntimeSupervisor(check_interval_s=0.1)
        
        assert not supervisor.is_running
        supervisor.start()
        assert supervisor.is_running
        supervisor.stop()
        assert not supervisor.is_running
    
    def test_environment_check(self):
        """Verifica que se puede verificar el entorno."""
        supervisor = RuntimeSupervisor(check_interval_s=0.1)
        supervisor.start()
        
        # Forzar chequeo
        supervisor.force_check()
        
        env = supervisor.get_environment()
        assert env is not None
        
        supervisor.stop()
    
    def test_profile_change_callback(self):
        """Verifica que se puede registrar callback de cambio de perfil."""
        supervisor = RuntimeSupervisor(check_interval_s=0.1)
        
        callback_called = False
        def test_callback(old_profile, new_profile):
            nonlocal callback_called
            callback_called = True
        
        supervisor.set_profile_change_callback(test_callback)
        supervisor.start()
        
        # El callback se llamará cuando haya un cambio de perfil
        # Por ahora, solo verificamos que se puede registrar
        assert supervisor._profile_change_callback is not None
        
        supervisor.stop()


class TestSafeConfigurationEngine:
    """Tests para el motor de configuración segura."""
    
    def test_apply_profile(self):
        """Verifica que se puede aplicar un perfil."""
        engine = SafeConfigurationEngine()
        
        env = EnvironmentInfo(
            platform=PlatformType.WINDOWS,
            platform_version="10.0",
            architecture="AMD64",
            cpu_count=8,
            cpu_name="Test CPU",
            total_memory_gb=16.0,
            available_memory_gb=8.0,
            total_disk_gb=500.0,
            available_disk_gb=200.0,
        )
        
        profile = RuntimeProfile(
            profile_id="test_profile",
            profile_name="Test Profile",
            sample_rate=16000,
            block_size=512,
            channels=1,
            format=AudioFormat.FLOAT32,
            stt_model_size="small",
            stt_device="cpu",
            stt_compute_type="int8",
            tts_provider="fish",
            llm_context_size=4096,
        )
        
        result = engine.apply_profile(profile, env)
        assert result is True
        assert engine.get_current_profile() == profile
    
    def test_apply_invalid_profile(self):
        """Verifica que se rechaza un perfil inválido."""
        engine = SafeConfigurationEngine()
        
        env = EnvironmentInfo(
            platform=PlatformType.WINDOWS,
            platform_version="10.0",
            architecture="AMD64",
            cpu_count=8,
            cpu_name="Test CPU",
            total_memory_gb=16.0,
            available_memory_gb=8.0,
            total_disk_gb=500.0,
            available_disk_gb=200.0,
        )
        
        # Perfil inválido (sample_rate negativo)
        profile = RuntimeProfile(
            profile_id="invalid_profile",
            profile_name="Invalid Profile",
            sample_rate=-1,  # Inválido
            block_size=512,
            channels=1,
            format=AudioFormat.FLOAT32,
            stt_model_size="small",
            stt_device="cpu",
            stt_compute_type="int8",
            tts_provider="fish",
            llm_context_size=4096,
        )
        
        result = engine.apply_profile(profile, env)
        assert result is False
    
    def test_profile_restoration(self):
        """Verifica que se restaura el perfil anterior ante fallos."""
        engine = SafeConfigurationEngine()
        
        env = EnvironmentInfo(
            platform=PlatformType.WINDOWS,
            platform_version="10.0",
            architecture="AMD64",
            cpu_count=8,
            cpu_name="Test CPU",
            total_memory_gb=16.0,
            available_memory_gb=8.0,
            total_disk_gb=500.0,
            available_disk_gb=200.0,
        )
        
        # Aplicar perfil válido
        valid_profile = RuntimeProfile(
            profile_id="valid_profile",
            profile_name="Valid Profile",
            sample_rate=16000,
            block_size=512,
            channels=1,
            format=AudioFormat.FLOAT32,
            stt_model_size="small",
            stt_device="cpu",
            stt_compute_type="int8",
            tts_provider="fish",
            llm_context_size=4096,
        )
        
        engine.apply_profile(valid_profile, env)
        assert engine.get_current_profile() == valid_profile
        
        # Intentar aplicar perfil inválido
        invalid_profile = RuntimeProfile(
            profile_id="invalid_profile",
            profile_name="Invalid Profile",
            sample_rate=-1,
            block_size=512,
            channels=1,
            format=AudioFormat.FLOAT32,
            stt_model_size="small",
            stt_device="cpu",
            stt_compute_type="int8",
            tts_provider="fish",
            llm_context_size=4096,
        )
        
        result = engine.apply_profile(invalid_profile, env)
        assert result is False
        
        # Verificar que se restauró el perfil válido
        assert engine.get_current_profile() == valid_profile


class TestIntegration:
    """Tests de integración entre componentes."""
    
    def test_full_adaptive_workflow(self):
        """Verifica el flujo completo de adaptación."""
        # 1. Crear motor de hardware
        hardware_engine = HardwareCapabilityEngine()
        
        # 2. Crear motor de perfiles
        profile_engine = AdaptiveRuntimeProfileEngine()
        
        # 3. Crear supervisor
        supervisor = RuntimeSupervisor(check_interval_s=0.1)
        
        # 4. Crear motor de configuración segura
        config_engine = SafeConfigurationEngine()
        
        # 5. Descubrir entorno
        env = EnvironmentInfo(
            platform=PlatformType.WINDOWS,
            platform_version="10.0",
            architecture="AMD64",
            cpu_count=8,
            cpu_name="Test CPU",
            total_memory_gb=16.0,
            available_memory_gb=8.0,
            total_disk_gb=500.0,
            available_disk_gb=200.0,
        )
        
        # 6. Generar perfil
        profile = profile_engine.generate_profile(env)
        assert profile is not None
        
        # 7. Aplicar perfil
        assert profile.stt_device == "cpu"  # EnvironmentInfo declara gpu_available=False.
        result = config_engine.apply_profile(profile, env)
        assert result is True
        
        # 8. Iniciar supervisor
        supervisor.start()
        
        # 9. Verificar estado
        status = supervisor.get_status()
        assert status["running"] is True
        
        # 10. Detener supervisor
        supervisor.stop()
        assert not supervisor.is_running
    
    def test_environment_scenarios(self):
        """Verifica diferentes escenarios de entorno."""
        profile_engine = AdaptiveRuntimeProfileEngine()
        
        # Mock hardware engine para diferentes escenarios
        with patch.object(profile_engine._hardware_engine, 'get_memory_info') as mock_mem, \
             patch.object(profile_engine._hardware_engine, 'get_gpu_info') as mock_gpu, \
             patch.object(profile_engine._hardware_engine, 'get_cpu_info') as mock_cpu, \
             patch.object(profile_engine._hardware_engine, 'get_storage_info') as mock_storage, \
             patch.object(profile_engine._hardware_engine, 'get_network_info') as mock_network:
            
            # Configurar mocks base
            mock_cpu.return_value = {
                "manufacturer": "Test",
                "model": "Test CPU",
                "count_logical": 8,
                "count_physical": 8,
                "freq_current_mhz": 3000.0,
                "freq_min_mhz": 1000.0,
                "freq_max_mhz": 4000.0,
                "percent": 10.0,
                "architecture": "AMD64",
                "is_64bit": True,
            }
            
            mock_storage.return_value = {
                "total_bytes": 500 * 1024**3,
                "used_bytes": 250 * 1024**3,
                "free_bytes": 250 * 1024**3,
                "percent": 50.0,
                "total_gb": 500.0,
                "used_gb": 250.0,
                "free_gb": 250.0,
            }
            
            mock_network.return_value = {
                "interfaces": [],
                "active_interfaces": ["eth0"],
                "total_bytes_sent": 0,
                "total_bytes_recv": 0,
                "is_connected": True,
                "connection_type": "ethernet",
            }
            
            # Escenario 1: PC con recursos abundantes
            mock_mem.return_value = {
                "total_bytes": 32 * 1024**3,
                "available_bytes": 16 * 1024**3,
                "used_bytes": 16 * 1024**3,
                "percent": 50.0,
                "total_gb": 32.0,
                "available_gb": 16.0,
                "used_gb": 16.0,
                "pressure": "low",
            }
            
            mock_gpu.return_value = {
                "available": True,
                "manufacturer": "NVIDIA",
                "model": "RTX 4090",
                "memory_total_bytes": 24 * 1024**3,
                "memory_used_bytes": 8 * 1024**3,
                "memory_free_bytes": 16 * 1024**3,
                "memory_total_gb": 24.0,
                "memory_used_gb": 8.0,
                "memory_free_gb": 16.0,
                "driver_version": "525.60",
                "cuda_available": True,
                "cuda_version": "12.0",
                "opencl_available": True,
                "vulkan_available": True,
                "provider": "nvidia",
            }
            
            env_high_end = EnvironmentInfo(
                platform=PlatformType.WINDOWS,
                platform_version="10.0",
                architecture="AMD64",
                cpu_count=16,
                cpu_name="High-end CPU",
                total_memory_gb=32.0,
                available_memory_gb=16.0,
                total_disk_gb=1000.0,
                available_disk_gb=500.0,
                gpu_available=True,
                gpu_name="RTX 4090",
                gpu_memory_gb=24.0,
            )
            
            profile1 = profile_engine.generate_profile(env_high_end)
            assert profile1.stt_model_size in ["small", "medium", "large"]
            assert profile1.llm_context_size >= 4096
            
            # Escenario 2: PC con recursos limitados
            mock_mem.return_value = {
                "total_bytes": 4 * 1024**3,
                "available_bytes": 2 * 1024**3,
                "used_bytes": 2 * 1024**3,
                "percent": 50.0,
                "total_gb": 4.0,
                "available_gb": 2.0,
                "used_gb": 2.0,
                "pressure": "medium",
            }
            
            mock_gpu.return_value = {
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
            
            env_low_end = EnvironmentInfo(
                platform=PlatformType.WINDOWS,
                platform_version="10.0",
                architecture="AMD64",
                cpu_count=2,
                cpu_name="Low-end CPU",
                total_memory_gb=4.0,
                available_memory_gb=2.0,
                total_disk_gb=100.0,
                available_disk_gb=50.0,
            )
            
            profile2 = profile_engine.generate_profile(env_low_end)
            assert profile2.stt_model_size in ["tiny", "base"]
            assert profile2.llm_context_size <= 3072
            
            # Escenario 3: Entorno móvil
            mock_mem.return_value = {
                "total_bytes": 8 * 1024**3,
                "available_bytes": 4 * 1024**3,
                "used_bytes": 4 * 1024**3,
                "percent": 50.0,
                "total_gb": 8.0,
                "available_gb": 4.0,
                "used_gb": 4.0,
                "pressure": "medium",
            }
            
            env_mobile = EnvironmentInfo(
                platform=PlatformType.ANDROID,
                platform_version="13",
                architecture="arm64",
                cpu_count=8,
                cpu_name="Mobile CPU",
                total_memory_gb=8.0,
                available_memory_gb=4.0,
                total_disk_gb=128.0,
                available_disk_gb=64.0,
            )
            
            profile3 = profile_engine.generate_profile(env_mobile)
            assert profile3.block_size == 256  # Bloques más pequeños para móvil
            assert profile3.max_concurrent_streams == 1
