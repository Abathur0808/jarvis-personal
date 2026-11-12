"""Evaluación de MFA y biometría para JARVIS.

Implementa evaluación de autenticación multifactor y biometría.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable


class MFAMethod(Enum):
    """Métodos de MFA."""
    TOTP = "totp"  # Time-based One-Time Password
    SMS = "sms"  # SMS
    EMAIL = "email"  # Email
    PUSH = "push"  # Push notification
    BIOMETRIC = "biometric"  # Biometría (Face ID, Touch ID, etc.)
    HARDWARE_KEY = "hardware_key"  # YubiKey, etc.


class BiometricType(Enum):
    """Tipos de biometría."""
    FACE_ID = "face_id"  # iOS Face ID
    TOUCH_ID = "touch_id"  # iOS Touch ID
    FINGERPRINT = "fingerprint"  # Android fingerprint
    FACE_RECOGNITION = "face_recognition"  # Android face recognition
    IRIS = "iris"  # Iris recognition


@dataclass
class MFAConfig:
    """Configuración de MFA."""
    
    # Métodos habilitados
    enabled_methods: list[MFAMethod] = field(default_factory=lambda: [
        MFAMethod.TOTP,
        MFAMethod.BIOMETRIC,
    ])
    
    # Requisitos
    require_mfa_for_admin: bool = True
    require_mfa_for_sensitive_actions: bool = True
    require_mfa_for_new_devices: bool = True
    
    # TOTP
    totp_issuer: str = "JARVIS"
    totp_digits: int = 6
    totp_period: int = 30  # segundos
    
    # Biometría
    allow_biometric_fallback: bool = True  # Permitir fallback a otros métodos
    biometric_timeout_s: float = 30.0
    
    # Seguridad
    max_attempts: int = 3
    lockout_duration_s: float = 300.0  # 5 minutos
    
    # Desarrollo vs Producción
    is_production: bool = False


@dataclass
class MFAChallenge:
    """Desafío MFA."""
    
    # Identificación
    challenge_id: str
    device_id: str
    client_id: str
    method: MFAMethod
    
    # Estado
    created_at: float = field(default_factory=time.time)
    expires_at: float = field(default_factory=lambda: time.time() + 300)  # 5 minutos
    attempts: int = 0
    max_attempts: int = 3
    
    # Datos del desafío
    challenge_data: dict[str, Any] = field(default_factory=dict)
    
    # Resultado
    verified: bool = False
    verified_at: float | None = None
    error_message: str | None = None
    
    def is_expired(self) -> bool:
        """Verifica si el desafío ha expirado."""
        return time.time() > self.expires_at
    
    def is_locked(self) -> bool:
        """Verifica si el desafío está bloqueado."""
        return self.attempts >= self.max_attempts
    
    def to_dict(self) -> dict[str, Any]:
        """Convierte a diccionario para serialización."""
        return {
            "challenge_id": self.challenge_id,
            "device_id": self.device_id,
            "client_id": self.client_id,
            "method": self.method.value,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "attempts": self.attempts,
            "max_attempts": self.max_attempts,
            "challenge_data": self.challenge_data,
            "verified": self.verified,
            "verified_at": self.verified_at,
            "error_message": self.error_message,
        }


class MFAManager:
    """Gestor de MFA."""
    
    def __init__(self, config: MFAConfig | None = None) -> None:
        self._config = config or MFAConfig()
        self._challenges: dict[str, MFAChallenge] = {}
        self._device_mfa_enabled: dict[str, bool] = {}
        self._device_biometric_enabled: dict[str, bool] = {}
        self._callbacks: list[Callable[[MFAChallenge], None]] = []
    
    def create_challenge(
        self,
        device_id: str,
        client_id: str,
        method: MFAMethod,
        challenge_data: dict[str, Any] | None = None,
    ) -> MFAChallenge:
        """Crea un desafío MFA."""
        import uuid
        
        challenge_id = str(uuid.uuid4())
        challenge = MFAChallenge(
            challenge_id=challenge_id,
            device_id=device_id,
            client_id=client_id,
            method=method,
            challenge_data=challenge_data or {},
        )
        
        self._challenges[challenge_id] = challenge
        
        # Notificar callbacks
        for callback in self._callbacks:
            try:
                callback(challenge)
            except Exception:
                pass
        
        return challenge
    
    def verify_challenge(
        self,
        challenge_id: str,
        verification_data: dict[str, Any],
    ) -> bool:
        """Verifica un desafío MFA."""
        challenge = self._challenges.get(challenge_id)
        if not challenge:
            return False
        
        # Verificar expiración
        if challenge.is_expired():
            challenge.error_message = "Challenge expired"
            return False
        
        # Verificar bloqueo
        if challenge.is_locked():
            challenge.error_message = "Challenge locked"
            return False
        
        # Incrementar intentos
        challenge.attempts += 1
        
        # Verificar según método
        verified = False
        if challenge.method == MFAMethod.TOTP:
            verified = self._verify_totp(challenge, verification_data)
        elif challenge.method == MFAMethod.BIOMETRIC:
            verified = self._verify_biometric(challenge, verification_data)
        elif challenge.method == MFAMethod.SMS:
            verified = self._verify_sms(challenge, verification_data)
        elif challenge.method == MFAMethod.EMAIL:
            verified = self._verify_email(challenge, verification_data)
        elif challenge.method == MFAMethod.PUSH:
            verified = self._verify_push(challenge, verification_data)
        elif challenge.method == MFAMethod.HARDWARE_KEY:
            verified = self._verify_hardware_key(challenge, verification_data)
        
        if verified:
            challenge.verified = True
            challenge.verified_at = time.time()
            challenge.error_message = None
        else:
            challenge.error_message = "Verification failed"
        
        return verified
    
    def _verify_totp(self, challenge: MFAChallenge, data: dict[str, Any]) -> bool:
        """Verifica TOTP."""
        # En producción, implementar verificación TOTP real
        # Usar pyotp o similar
        
        # Por ahora, simulación
        code = data.get("code", "")
        return len(code) == self._config.totp_digits and code.isdigit()
    
    def _verify_biometric(self, challenge: MFAChallenge, data: dict[str, Any]) -> bool:
        """Verifica biometría."""
        # La biometría se delega al sistema operativo del cliente
        # El backend solo recibe el resultado de la verificación
        
        # Verificar que el cliente reporta verificación exitosa
        return data.get("biometric_verified", False)
    
    def _verify_sms(self, challenge: MFAChallenge, data: dict[str, Any]) -> bool:
        """Verifica SMS."""
        # En producción, implementar verificación SMS real
        # Usar servicio de SMS
        
        # Por ahora, simulación
        code = data.get("code", "")
        return len(code) == 6 and code.isdigit()
    
    def _verify_email(self, challenge: MFAChallenge, data: dict[str, Any]) -> bool:
        """Verifica email."""
        # En producción, implementar verificación email real
        # Usar servicio de email
        
        # Por ahora, simulación
        code = data.get("code", "")
        return len(code) == 6 and code.isdigit()
    
    def _verify_push(self, challenge: MFAChallenge, data: dict[str, Any]) -> bool:
        """Verifica push notification."""
        # En producción, implementar verificación push real
        # Usar servicio de push notifications
        
        # Por ahora, simulación
        return data.get("push_approved", False)
    
    def _verify_hardware_key(self, challenge: MFAChallenge, data: dict[str, Any]) -> bool:
        """Verifica hardware key."""
        # En producción, implementar verificación hardware key real
        # Usar WebAuthn o similar
        
        # Por ahora, simulación
        return data.get("hardware_key_verified", False)
    
    def is_mfa_required(
        self,
        device_id: str,
        action: str = "default",
        permissions: set[str] | None = None,
    ) -> bool:
        """Verifica si MFA es requerido para una acción."""
        # Verificar si MFA está habilitado para el dispositivo
        if not self._device_mfa_enabled.get(device_id, False):
            return False
        
        # Verificar requisitos según acción
        if action == "admin" and self._config.require_mfa_for_admin:
            return True
        
        if action in ["sensitive", "delete", "modify"] and self._config.require_mfa_for_sensitive_actions:
            return True
        
        if action == "new_device" and self._config.require_mfa_for_new_devices:
            return True
        
        # Verificar permisos sensibles
        if permissions:
            sensitive_permissions = {"admin_access", "pc_control", "actions_execute"}
            if permissions & sensitive_permissions:
                return True
        
        return False
    
    def enable_mfa_for_device(self, device_id: str) -> None:
        """Habilita MFA para un dispositivo."""
        self._device_mfa_enabled[device_id] = True
    
    def disable_mfa_for_device(self, device_id: str) -> None:
        """Deshabilita MFA para un dispositivo."""
        self._device_mfa_enabled[device_id] = False
    
    def is_mfa_enabled_for_device(self, device_id: str) -> bool:
        """Verifica si MFA está habilitado para un dispositivo."""
        return self._device_mfa_enabled.get(device_id, False)
    
    def enable_biometric_for_device(self, device_id: str) -> None:
        """Habilita biometría para un dispositivo."""
        self._device_biometric_enabled[device_id] = True
    
    def disable_biometric_for_device(self, device_id: str) -> None:
        """Deshabilita biometría para un dispositivo."""
        self._device_biometric_enabled[device_id] = False
    
    def is_biometric_enabled_for_device(self, device_id: str) -> bool:
        """Verifica si biometría está habilitada para un dispositivo."""
        return self._device_biometric_enabled.get(device_id, False)
    
    def get_available_methods(self, device_id: str) -> list[MFAMethod]:
        """Obtiene métodos MFA disponibles para un dispositivo."""
        methods = []
        
        # Verificar métodos habilitados en configuración
        for method in self._config.enabled_methods:
            if method == MFAMethod.BIOMETRIC:
                if self.is_biometric_enabled_for_device(device_id):
                    methods.append(method)
            else:
                methods.append(method)
        
        return methods
    
    def cleanup_expired_challenges(self) -> int:
        """Limpia desafíos expirados."""
        expired = [
            cid for cid, challenge in self._challenges.items()
            if challenge.is_expired()
        ]
        
        for cid in expired:
            del self._challenges[cid]
        
        return len(expired)
    
    def add_callback(self, callback: Callable[[MFAChallenge], None]) -> None:
        """Añade un callback para desafíos MFA."""
        self._callbacks.append(callback)
    
    def remove_callback(self, callback: Callable[[MFAChallenge], None]) -> None:
        """Elimina un callback."""
        if callback in self._callbacks:
            self._callbacks.remove(callback)
    
    def get_challenge(self, challenge_id: str) -> MFAChallenge | None:
        """Obtiene un desafío por ID."""
        return self._challenges.get(challenge_id)
    
    def list_challenges(self, device_id: str | None = None) -> list[MFAChallenge]:
        """Lista desafíos."""
        if device_id:
            return [c for c in self._challenges.values() if c.device_id == device_id]
        return list(self._challenges.values())
