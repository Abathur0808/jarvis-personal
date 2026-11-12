"""Gestión de perfiles de ejecución.

Implementa RuntimeProfileManager para generar y gestionar perfiles de
ejecución basados en las capacidades detectadas del entorno.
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
)


class SystemRuntimeProfileManager:
    """Implementación de RuntimeProfileManager."""
    
    def __init__(self, profiles_dir: Path | None = None) -> None:
        self._profiles_dir = profiles_dir or Path("profiles")
        self._profiles_dir.mkdir(parents=True, exist_ok=True)
        self._profiles: dict[str, RuntimeProfile] = {}
        self._load_profiles()
    
    def generate_profile(self, environment: EnvironmentInfo) -> RuntimeProfile:
        """Genera un perfil basado en el entorno detectado."""
        # Generar hash del entorno para identificar el perfil
        env_hash = self._generate_environment_hash(environment)
        
        # Determinar configuración basada en capacidades
        config = self._determine_configuration(environment)
        
        # Crear perfil
        profile = RuntimeProfile(
            profile_id=f"profile_{env_hash[:8]}",
            profile_name=f"Auto Profile ({environment.platform.value})",
            version="1.0",
            sample_rate=config["sample_rate"],
            block_size=config["block_size"],
            channels=config["channels"],
            format=config["format"],
            vad_threshold_start=config["vad_threshold_start"],
            vad_threshold_end=config["vad_threshold_end"],
            vad_silence_ms=config["vad_silence_ms"],
            stt_model_size=config["stt_model_size"],
            stt_device=config["stt_device"],
            stt_compute_type=config["stt_compute_type"],
            tts_provider=config["tts_provider"],
            tts_voice=config["tts_voice"],
            llm_model=config["llm_model"],
            llm_context_size=config["llm_context_size"],
            max_concurrent_streams=config["max_concurrent_streams"],
            buffer_size_multiplier=config["buffer_size_multiplier"],
            created_at=time.time(),
            environment_hash=env_hash,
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
    
    def _determine_configuration(self, environment: EnvironmentInfo) -> dict[str, Any]:
        """Determina la configuración óptima basada en el entorno."""
        config = {
            "sample_rate": 16000,
            "block_size": 512,
            "channels": 1,
            "format": AudioFormat.FLOAT32,
            "vad_threshold_start": 0.015,
            "vad_threshold_end": 0.008,
            "vad_silence_ms": 900,
            "stt_model_size": "small",
            "stt_device": "auto",
            "stt_compute_type": "auto",
            "tts_provider": "fish",
            "tts_voice": "default",
            "llm_model": "auto",
            "llm_context_size": 4096,
            "max_concurrent_streams": 1,
            "buffer_size_multiplier": 1.0,
        }
        
        # Ajustar según memoria disponible
        if environment.available_memory_gb < 4:
            config["stt_model_size"] = "tiny"
            config["llm_context_size"] = 2048
            config["buffer_size_multiplier"] = 0.5
        elif environment.available_memory_gb < 8:
            config["stt_model_size"] = "base"
            config["llm_context_size"] = 3072
            config["buffer_size_multiplier"] = 0.75
        
        # Ajustar según GPU
        if environment.gpu_available:
            config["stt_device"] = "cuda"
            config["stt_compute_type"] = "float16"
        else:
            config["stt_device"] = "cpu"
            config["stt_compute_type"] = "int8"
        
        # Ajustar según plataforma
        if environment.platform.value == "ios" or environment.platform.value == "android":
            config["sample_rate"] = 16000
            config["block_size"] = 256  # Bloques más pequeños para móvil
            config["max_concurrent_streams"] = 1
        
        # Ajustar según CPU
        if environment.cpu_count < 2:
            config["stt_model_size"] = "tiny"
            config["max_concurrent_streams"] = 1
        
        return config
    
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
