"""Motor de perfiles de ejecución adaptativos.

Implementa selección automática de perfiles basada en capacidades detectadas.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

from backend.voice.universal import (
    AudioFormat,
    EnvironmentInfo,
    RuntimeProfile,
    RuntimeProfileManager,
    CapabilityStatus,
)
from backend.voice.universal.hardware_engine import HardwareCapabilityEngine


class AdaptiveRuntimeProfileEngine:
    """Motor de perfiles de ejecución adaptativos."""
    
    def __init__(self, profiles_dir: Path | None = None) -> None:
        self._profiles_dir = profiles_dir or Path("profiles")
        self._profiles_dir.mkdir(parents=True, exist_ok=True)
        self._profiles: dict[str, RuntimeProfile] = {}
        self._hardware_engine = HardwareCapabilityEngine()
        self._load_profiles()
    
    def evaluate_environment(self, environment: EnvironmentInfo) -> dict[str, Any]:
        """Evalúa el entorno y devuelve recomendaciones."""
        evaluation = {
            "environment_hash": self._generate_environment_hash(environment),
            "timestamp": time.time(),
            "capabilities": {},
            "limitations": [],
            "recommendations": {},
            "profile_suggestion": None,
        }
        
        # Evaluar CPU
        cpu_info = self._hardware_engine.get_cpu_info()
        evaluation["capabilities"]["cpu"] = {
            "available": True,
            "count_logical": cpu_info["count_logical"],
            "count_physical": cpu_info["count_physical"],
            "manufacturer": cpu_info["manufacturer"],
            "model": cpu_info["model"],
            "freq_mhz": cpu_info["freq_current_mhz"],
            "percent": cpu_info["percent"],
        }
        
        # Evaluar memoria
        mem_info = self._hardware_engine.get_memory_info()
        evaluation["capabilities"]["memory"] = {
            "available": True,
            "total_gb": mem_info["total_gb"],
            "available_gb": mem_info["available_gb"],
            "used_gb": mem_info["used_gb"],
            "percent": mem_info["percent"],
            "pressure": mem_info["pressure"],
        }
        
        # Evaluar GPU
        gpu_info = self._hardware_engine.get_gpu_info()
        evaluation["capabilities"]["gpu"] = {
            "available": gpu_info["available"],
            "manufacturer": gpu_info["manufacturer"],
            "model": gpu_info["model"],
            "memory_total_gb": gpu_info["memory_total_gb"],
            "memory_free_gb": gpu_info["memory_free_gb"],
            "provider": gpu_info["provider"],
            "cuda_available": gpu_info["cuda_available"],
            "opencl_available": gpu_info["opencl_available"],
            "vulkan_available": gpu_info["vulkan_available"],
        }
        
        # Evaluar almacenamiento
        storage_info = self._hardware_engine.get_storage_info()
        evaluation["capabilities"]["storage"] = {
            "available": True,
            "total_gb": storage_info["total_gb"],
            "free_gb": storage_info["free_gb"],
            "percent": storage_info["percent"],
        }
        
        # Evaluar red
        network_info = self._hardware_engine.get_network_info()
        evaluation["capabilities"]["network"] = {
            "available": network_info["is_connected"],
            "connection_type": network_info["connection_type"],
            "active_interfaces": network_info["active_interfaces"],
        }
        
        # Identificar limitaciones
        self._identify_limitations(evaluation)
        
        # Generar recomendaciones
        self._generate_recommendations(evaluation, environment)
        
        # Sugerir perfil
        evaluation["profile_suggestion"] = self._suggest_profile(evaluation, environment)
        
        return evaluation
    
    def _identify_limitations(self, evaluation: dict[str, Any]) -> None:
        """Identifica limitaciones del entorno."""
        limitations = []
        
        # Limitaciones de CPU
        cpu = evaluation["capabilities"]["cpu"]
        if cpu["count_logical"] < 2:
            limitations.append("CPU con pocos núcleos")
        if cpu["freq_mhz"] and cpu["freq_mhz"] < 2000:
            limitations.append("CPU de baja frecuencia")
        
        # Limitaciones de memoria
        mem = evaluation["capabilities"]["memory"]
        if mem["total_gb"] < 4:
            limitations.append("Memoria limitada (< 4 GB)")
        elif mem["total_gb"] < 8:
            limitations.append("Memoria moderada (< 8 GB)")
        if mem["pressure"] == "high":
            limitations.append("Alta presión de memoria")
        elif mem["pressure"] == "critical":
            limitations.append("Presión crítica de memoria")
        
        # Limitaciones de GPU
        gpu = evaluation["capabilities"]["gpu"]
        if not gpu["available"]:
            limitations.append("Sin GPU dedicada")
        elif gpu["memory_free_gb"] < 2:
            limitations.append("GPU con poca memoria libre")
        
        # Limitaciones de almacenamiento
        storage = evaluation["capabilities"]["storage"]
        if storage["free_gb"] < 10:
            limitations.append("Almacenamiento limitado")
        
        # Limitaciones de red
        network = evaluation["capabilities"]["network"]
        if not network["available"]:
            limitations.append("Sin conexión de red")
        
        evaluation["limitations"] = limitations
    
    def _generate_recommendations(
        self, 
        evaluation: dict[str, Any], 
        environment: EnvironmentInfo
    ) -> None:
        """Genera recomendaciones basadas en la evaluación."""
        recommendations = {}
        
        # Recomendaciones de STT
        mem = evaluation["capabilities"]["memory"]
        gpu = evaluation["capabilities"]["gpu"]
        cpu = evaluation["capabilities"]["cpu"]
        
        if environment.gpu_available and gpu["available"] and gpu["cuda_available"]:
            recommendations["stt_model_size"] = "small"
            recommendations["stt_device"] = "cuda"
            recommendations["stt_compute_type"] = "float16"
        elif environment.gpu_available and gpu["available"] and gpu["opencl_available"]:
            recommendations["stt_model_size"] = "small"
            recommendations["stt_device"] = "cpu"
            recommendations["stt_compute_type"] = "int8"
        else:
            if mem["total_gb"] < 4:
                recommendations["stt_model_size"] = "tiny"
            elif mem["total_gb"] < 8:
                recommendations["stt_model_size"] = "base"
            else:
                recommendations["stt_model_size"] = "small"
            recommendations["stt_device"] = "cpu"
            recommendations["stt_compute_type"] = "int8"
        
        # Recomendaciones de LLM
        if mem["total_gb"] < 4:
            recommendations["llm_context_size"] = 2048
        elif mem["total_gb"] < 8:
            recommendations["llm_context_size"] = 3072
        else:
            recommendations["llm_context_size"] = 4096
        
        # Recomendaciones de audio
        if environment.platform.value in ["ios", "android"]:
            recommendations["block_size"] = 256
            recommendations["max_concurrent_streams"] = 1
        else:
            recommendations["block_size"] = 512
            recommendations["max_concurrent_streams"] = 1
        
        # Recomendaciones de buffer
        if mem["pressure"] == "high" or mem["pressure"] == "critical":
            recommendations["buffer_size_multiplier"] = 0.5
        elif mem["total_gb"] < 8:
            recommendations["buffer_size_multiplier"] = 0.75
        else:
            recommendations["buffer_size_multiplier"] = 1.0
        
        evaluation["recommendations"] = recommendations
    
    def _suggest_profile(
        self, 
        evaluation: dict[str, Any], 
        environment: EnvironmentInfo
    ) -> dict[str, Any]:
        """Sugiere un perfil basado en la evaluación."""
        recommendations = evaluation["recommendations"]
        
        profile = {
            "profile_id": f"adaptive_{evaluation['environment_hash'][:8]}",
            "profile_name": f"Adaptive Profile ({environment.platform.value})",
            "version": "1.0",
            "sample_rate": 16000,
            "block_size": recommendations.get("block_size", 512),
            "channels": 1,
            "format": AudioFormat.FLOAT32,
            "vad_threshold_start": 0.015,
            "vad_threshold_end": 0.008,
            "vad_silence_ms": 900,
            "stt_model_size": recommendations.get("stt_model_size", "small"),
            "stt_device": recommendations.get("stt_device", "auto"),
            "stt_compute_type": recommendations.get("stt_compute_type", "auto"),
            "tts_provider": "fish",
            "tts_voice": "default",
            "llm_model": "auto",
            "llm_context_size": recommendations.get("llm_context_size", 4096),
            "max_concurrent_streams": recommendations.get("max_concurrent_streams", 1),
            "buffer_size_multiplier": recommendations.get("buffer_size_multiplier", 1.0),
            "created_at": time.time(),
            "environment_hash": evaluation["environment_hash"],
            "evaluation": evaluation,
        }
        
        return profile
    
    def generate_profile(self, environment: EnvironmentInfo) -> RuntimeProfile:
        """Genera un perfil basado en el entorno."""
        evaluation = self.evaluate_environment(environment)
        profile_data = evaluation["profile_suggestion"]
        
        # Crear RuntimeProfile
        profile = RuntimeProfile(
            profile_id=profile_data["profile_id"],
            profile_name=profile_data["profile_name"],
            version=profile_data["version"],
            sample_rate=profile_data["sample_rate"],
            block_size=profile_data["block_size"],
            channels=profile_data["channels"],
            format=profile_data["format"],
            vad_threshold_start=profile_data["vad_threshold_start"],
            vad_threshold_end=profile_data["vad_threshold_end"],
            vad_silence_ms=profile_data["vad_silence_ms"],
            stt_model_size=profile_data["stt_model_size"],
            stt_device=profile_data["stt_device"],
            stt_compute_type=profile_data["stt_compute_type"],
            tts_provider=profile_data["tts_provider"],
            tts_voice=profile_data["tts_voice"],
            llm_model=profile_data["llm_model"],
            llm_context_size=profile_data["llm_context_size"],
            max_concurrent_streams=profile_data["max_concurrent_streams"],
            buffer_size_multiplier=profile_data["buffer_size_multiplier"],
            created_at=profile_data["created_at"],
            environment_hash=profile_data["environment_hash"],
        )
        
        # Guardar perfil
        self.save_profile(profile)
        
        return profile
    
    def get_profile(self, profile_id: str) -> RuntimeProfile | None:
        """Obtiene un perfil por ID."""
        return self._profiles.get(profile_id)
    
    def list_profiles(self) -> list[RuntimeProfile]:
        """Lista todos los perfiles disponibles."""
        return list(self._profiles.values())
    
    def save_profile(self, profile: RuntimeProfile) -> None:
        """Guarda un perfil."""
        self._profiles[profile.profile_id] = profile
        
        # Guardar en disco
        profile_file = self._profiles_dir / f"{profile.profile_id}.json"
        with open(profile_file, "w") as f:
            json.dump(profile.to_dict(), f, indent=2)
    
    def load_profile(self, profile_id: str) -> RuntimeProfile | None:
        """Carga un perfil desde almacenamiento."""
        if profile_id in self._profiles:
            return self._profiles[profile_id]
        
        # Intentar cargar desde disco
        profile_file = self._profiles_dir / f"{profile_id}.json"
        if profile_file.exists():
            try:
                with open(profile_file, "r") as f:
                    data = json.load(f)
                
                profile = RuntimeProfile(
                    profile_id=data["profile_id"],
                    profile_name=data["profile_name"],
                    version=data.get("version", "1.0"),
                    sample_rate=data.get("sample_rate", 16000),
                    block_size=data.get("block_size", 512),
                    channels=data.get("channels", 1),
                    format=AudioFormat(data.get("format", "float32")),
                    vad_threshold_start=data.get("vad_threshold_start", 0.015),
                    vad_threshold_end=data.get("vad_threshold_end", 0.008),
                    vad_silence_ms=data.get("vad_silence_ms", 900),
                    stt_model_size=data.get("stt_model_size", "small"),
                    stt_device=data.get("stt_device", "auto"),
                    stt_compute_type=data.get("stt_compute_type", "auto"),
                    tts_provider=data.get("tts_provider", "fish"),
                    tts_voice=data.get("tts_voice", "default"),
                    llm_model=data.get("llm_model", "auto"),
                    llm_context_size=data.get("llm_context_size", 4096),
                    max_concurrent_streams=data.get("max_concurrent_streams", 1),
                    buffer_size_multiplier=data.get("buffer_size_multiplier", 1.0),
                    created_at=data.get("created_at", time.time()),
                    environment_hash=data.get("environment_hash", ""),
                )
                
                self._profiles[profile_id] = profile
                return profile
            except Exception:
                return None
        
        return None
    
    def _generate_environment_hash(self, environment: EnvironmentInfo) -> str:
        """Genera un hash único para el entorno."""
        # Crear string con características relevantes del entorno
        env_str = f"{environment.platform.value}_{environment.architecture}_{environment.cpu_count}_{environment.total_memory_gb:.1f}"
        return hashlib.md5(env_str.encode()).hexdigest()
    
    def _load_profiles(self) -> None:
        """Carga perfiles desde disco."""
        for profile_file in self._profiles_dir.glob("*.json"):
            try:
                with open(profile_file, "r") as f:
                    data = json.load(f)
                
                profile = RuntimeProfile(
                    profile_id=data["profile_id"],
                    profile_name=data["profile_name"],
                    version=data.get("version", "1.0"),
                    sample_rate=data.get("sample_rate", 16000),
                    block_size=data.get("block_size", 512),
                    channels=data.get("channels", 1),
                    format=AudioFormat(data.get("format", "float32")),
                    vad_threshold_start=data.get("vad_threshold_start", 0.015),
                    vad_threshold_end=data.get("vad_threshold_end", 0.008),
                    vad_silence_ms=data.get("vad_silence_ms", 900),
                    stt_model_size=data.get("stt_model_size", "small"),
                    stt_device=data.get("stt_device", "auto"),
                    stt_compute_type=data.get("stt_compute_type", "auto"),
                    tts_provider=data.get("tts_provider", "fish"),
                    tts_voice=data.get("tts_voice", "default"),
                    llm_model=data.get("llm_model", "auto"),
                    llm_context_size=data.get("llm_context_size", 4096),
                    max_concurrent_streams=data.get("max_concurrent_streams", 1),
                    buffer_size_multiplier=data.get("buffer_size_multiplier", 1.0),
                    created_at=data.get("created_at", time.time()),
                    environment_hash=data.get("environment_hash", ""),
                )
                
                self._profiles[profile.profile_id] = profile
            except Exception:
                # Ignorar archivos corruptos
                pass
    
    def delete_profile(self, profile_id: str) -> bool:
        """Elimina un perfil."""
        if profile_id in self._profiles:
            del self._profiles[profile_id]
            
            # Eliminar archivo
            profile_file = self._profiles_dir / f"{profile_id}.json"
            if profile_file.exists():
                profile_file.unlink()
            
            return True
        return False
    
    def get_default_profile(self) -> RuntimeProfile | None:
        """Obtiene el perfil por defecto."""
        # Buscar perfil más reciente
        if not self._profiles:
            return None
        
        return max(self._profiles.values(), key=lambda p: p.created_at)
