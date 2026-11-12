"""Motor de aplicación segura de configuración.

Implementa aplicación de perfiles con políticas explícitas y recuperación ante fallos.
"""

from __future__ import annotations

import time
from typing import Any, Callable

from backend.voice.universal import (
    RuntimeProfile,
    EnvironmentInfo,
    CapabilityStatus,
)


class SafeConfigurationEngine:
    """Motor de aplicación segura de configuración."""
    
    def __init__(self) -> None:
        self._current_profile: RuntimeProfile | None = None
        self._last_valid_profile: RuntimeProfile | None = None
        self._application_history: list[dict[str, Any]] = []
        self._max_history = 100
        
        # Callbacks
        self._profile_applied_callback: Callable[[RuntimeProfile], None] | None = None
        self._profile_failed_callback: Callable[[RuntimeProfile, Exception], None] | None = None
        self._profile_restored_callback: Callable[[RuntimeProfile], None] | None = None
    
    def apply_profile(
        self, 
        profile: RuntimeProfile, 
        environment: EnvironmentInfo
    ) -> bool:
        """Aplica un perfil de forma segura.
        
        Args:
            profile: Perfil a aplicar
            environment: Entorno actual
        
        Returns:
            True si la aplicación fue exitosa
        """
        application_start = time.time()
        
        try:
            # Validar perfil
            validation_result = self._validate_profile(profile, environment)
            if not validation_result["valid"]:
                self._log_application(
                    profile, 
                    "validation_failed", 
                    validation_result["errors"],
                    application_start
                )
                return False
            
            # Aplicar configuración
            self._apply_configuration(profile)
            
            # Verificar aplicación
            verification_result = self._verify_application(profile)
            if not verification_result["success"]:
                self._log_application(
                    profile, 
                    "verification_failed", 
                    verification_result["errors"],
                    application_start
                )
                # Restaurar perfil anterior
                self._restore_previous_profile()
                return False
            
            # Éxito
            self._current_profile = profile
            self._last_valid_profile = profile
            
            self._log_application(
                profile, 
                "success", 
                [],
                application_start
            )
            
            # Notificar
            if self._profile_applied_callback:
                try:
                    self._profile_applied_callback(profile)
                except Exception:
                    pass
            
            return True
            
        except Exception as exc:
            self._log_application(
                profile, 
                "exception", 
                [str(exc)],
                application_start
            )
            
            # Restaurar perfil anterior
            self._restore_previous_profile()
            
            # Notificar fallo
            if self._profile_failed_callback:
                try:
                    self._profile_failed_callback(profile, exc)
                except Exception:
                    pass
            
            return False
    
    def _validate_profile(
        self, 
        profile: RuntimeProfile, 
        environment: EnvironmentInfo
    ) -> dict[str, Any]:
        """Valida un perfil antes de aplicarlo."""
        errors = []
        
        # Validar sample rate
        if profile.sample_rate <= 0:
            errors.append("Sample rate debe ser positivo")
        
        # Validar block size
        if profile.block_size <= 0:
            errors.append("Block size debe ser positivo")
        
        # Validar canales
        if profile.channels <= 0:
            errors.append("Canales debe ser positivo")
        
        # Validar STT model
        valid_models = ["tiny", "base", "small", "medium", "large"]
        if profile.stt_model_size not in valid_models:
            errors.append(f"Modelo STT inválido: {profile.stt_model_size}")
        
        # Validar STT device
        valid_devices = ["auto", "cpu", "cuda"]
        if profile.stt_device not in valid_devices:
            errors.append(f"Dispositivo STT inválido: {profile.stt_device}")
        
        # Validar STT compute type
        valid_compute = ["auto", "int8", "float16", "float32"]
        if profile.stt_compute_type not in valid_compute:
            errors.append(f"Tipo de cómputo STT inválido: {profile.stt_compute_type}")
        
        # Validar TTS provider
        valid_providers = ["fish", "edge", "piper"]
        if profile.tts_provider not in valid_providers:
            errors.append(f"Proveedor TTS inválido: {profile.tts_provider}")
        
        # Validar contexto LLM
        if profile.llm_context_size <= 0:
            errors.append("Contexto LLM debe ser positivo")
        
        # Validar memoria disponible
        if environment.available_memory_gb < 1:
            errors.append("Memoria disponible insuficiente")
        
        # Validar GPU si se requiere
        if profile.stt_device == "cuda" and not environment.gpu_available:
            errors.append("GPU no disponible para CUDA")
        
        return {
            "valid": len(errors) == 0,
            "errors": errors,
        }
    
    def _apply_configuration(self, profile: RuntimeProfile) -> None:
        """Aplica la configuración del perfil."""
        # En una implementación real, aquí se aplicarían las configuraciones
        # a los componentes del sistema (AudioManager, VoiceManager, etc.)
        # Por ahora, solo simulamos la aplicación
        
        # Simular aplicación de configuración
        time.sleep(0.01)  # Simular tiempo de aplicación
    
    def _verify_application(self, profile: RuntimeProfile) -> dict[str, Any]:
        """Verifica que la aplicación fue exitosa."""
        errors = []
        
        # Verificar que el perfil es válido
        if profile.sample_rate <= 0:
            errors.append("Sample rate inválido después de aplicar")
        
        if profile.block_size <= 0:
            errors.append("Block size inválido después de aplicar")
        
        # En una implementación real, aquí se verificaría que los componentes
        # realmente están usando la configuración aplicada
        
        return {
            "success": len(errors) == 0,
            "errors": errors,
        }
    
    def _restore_previous_profile(self) -> None:
        """Restaura el perfil anterior válido."""
        if self._last_valid_profile is not None:
            try:
                # Restaurar perfil anterior
                self._apply_configuration(self._last_valid_profile)
                self._current_profile = self._last_valid_profile
                
                # Notificar restauración
                if self._profile_restored_callback:
                    try:
                        self._profile_restored_callback(self._last_valid_profile)
                    except Exception:
                        pass
            except Exception:
                # Si falla la restauración, mantener estado actual
                pass
    
    def _log_application(
        self, 
        profile: RuntimeProfile, 
        status: str, 
        errors: list[str],
        start_time: float
    ) -> None:
        """Registra una aplicación de perfil."""
        duration = time.time() - start_time
        
        log_entry = {
            "timestamp": time.time(),
            "profile_id": profile.profile_id,
            "profile_name": profile.profile_name,
            "status": status,
            "errors": errors,
            "duration_s": duration,
        }
        
        self._application_history.append(log_entry)
        
        # Mantener historial limitado
        if len(self._application_history) > self._max_history:
            self._application_history = self._application_history[-self._max_history:]
    
    def set_profile_applied_callback(
        self, 
        callback: Callable[[RuntimeProfile], None]
    ) -> None:
        """Establece callback para perfil aplicado."""
        self._profile_applied_callback = callback
    
    def set_profile_failed_callback(
        self, 
        callback: Callable[[RuntimeProfile, Exception], None]
    ) -> None:
        """Establece callback para perfil fallido."""
        self._profile_failed_callback = callback
    
    def set_profile_restored_callback(
        self, 
        callback: Callable[[RuntimeProfile], None]
    ) -> None:
        """Establece callback para perfil restaurado."""
        self._profile_restored_callback = callback
    
    def get_current_profile(self) -> RuntimeProfile | None:
        """Obtiene el perfil actual."""
        return self._current_profile
    
    def get_last_valid_profile(self) -> RuntimeProfile | None:
        """Obtiene el último perfil válido."""
        return self._last_valid_profile
    
    def get_application_history(self) -> list[dict[str, Any]]:
        """Obtiene el historial de aplicaciones."""
        return self._application_history.copy()
    
    def get_status(self) -> dict[str, Any]:
        """Obtiene el estado del motor."""
        return {
            "current_profile": self._current_profile.profile_id if self._current_profile else None,
            "last_valid_profile": self._last_valid_profile.profile_id if self._last_valid_profile else None,
            "application_count": len(self._application_history),
            "last_application": self._application_history[-1] if self._application_history else None,
        }
