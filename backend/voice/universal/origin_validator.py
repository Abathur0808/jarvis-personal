"""Validación de origen para JARVIS.

Implementa validación de origen y configuración de hosts permitidos.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any
from urllib.parse import urlparse


class OriginType(Enum):
    """Tipos de origen."""
    WEB = "web"  # Navegador web
    NATIVE = "native"  # Cliente nativo (iOS, Android)
    UNKNOWN = "unknown"  # Origen desconocido


@dataclass
class OriginConfig:
    """Configuración de validación de origen."""
    
    # Orígenes permitidos
    allowed_origins: list[str] = field(default_factory=lambda: ["*"])
    allowed_hosts: list[str] = field(default_factory=lambda: ["*"])
    allowed_schemes: list[str] = field(default_factory=lambda: ["http", "https", "ws", "wss"])
    
    # Políticas
    allow_native_clients: bool = True  # Permitir clientes nativos sin Origin
    require_origin_for_web: bool = True  # Requerir Origin para clientes web
    validate_origin_format: bool = True  # Validar formato de Origin
    
    # Seguridad
    reject_unknown_origins: bool = True  # Rechazar orígenes desconocidos
    log_rejected_origins: bool = True  # Registrar orígenes rechazados
    
    # Desarrollo vs Producción
    is_production: bool = False
    
    def validate(self) -> list[str]:
        """Valida la configuración."""
        errors = []
        
        if self.is_production:
            if "*" in self.allowed_origins:
                errors.append("Wildcard origins not allowed in production")
            if "*" in self.allowed_hosts:
                errors.append("Wildcard hosts not allowed in production")
            if not self.require_origin_for_web:
                errors.append("Origin required for web clients in production")
        
        return errors


class OriginValidator:
    """Validador de origen."""
    
    def __init__(self, config: OriginConfig | None = None) -> None:
        self._config = config or OriginConfig()
        self._rejected_origins: list[dict[str, Any]] = []
    
    def validate_origin(
        self, 
        origin: str | None, 
        client_type: str = "unknown",
        remote_addr: str | None = None
    ) -> tuple[bool, str | None]:
        """Valida un origen."""
        # Determinar tipo de cliente
        origin_type = self._determine_origin_type(client_type, origin)
        
        # Validar según tipo
        if origin_type == OriginType.NATIVE:
            return self._validate_native_client(origin, remote_addr)
        elif origin_type == OriginType.WEB:
            return self._validate_web_client(origin, remote_addr)
        else:
            return self._validate_unknown_client(origin, remote_addr)
    
    def _determine_origin_type(
        self, 
        client_type: str, 
        origin: str | None
    ) -> OriginType:
        """Determina el tipo de origen."""
        # Clientes nativos no envían Origin
        if client_type in ["ios", "android", "native"]:
            return OriginType.NATIVE
        
        # Clientes web envían Origin
        if origin:
            return OriginType.WEB
        
        return OriginType.UNKNOWN
    
    def _validate_native_client(
        self, 
        origin: str | None, 
        remote_addr: str | None
    ) -> tuple[bool, str | None]:
        """Valida cliente nativo."""
        # Clientes nativos no envían Origin
        if origin:
            # Si envían Origin, validarlo
            return self._validate_origin_format(origin)
        
        # Sin Origin, permitir si está configurado
        if self._config.allow_native_clients:
            return True, None
        
        return False, "Native clients not allowed"
    
    def _validate_web_client(
        self, 
        origin: str | None, 
        remote_addr: str | None
    ) -> tuple[bool, str | None]:
        """Valida cliente web."""
        if not origin:
            if self._config.require_origin_for_web:
                return False, "Origin required for web clients"
            return True, None
        
        # Validar formato
        format_valid, format_error = self._validate_origin_format(origin)
        if not format_valid:
            return False, format_error
        
        # Validar contra lista permitida
        if not self._is_origin_allowed(origin):
            self._log_rejected_origin(origin, remote_addr, "Origin not in allowed list")
            return False, "Origin not allowed"
        
        return True, None
    
    def _validate_unknown_client(
        self, 
        origin: str | None, 
        remote_addr: str | None
    ) -> tuple[bool, str | None]:
        """Valida cliente desconocido."""
        if origin:
            # Si envían Origin, validarlo
            format_valid, format_error = self._validate_origin_format(origin)
            if not format_valid:
                return False, format_error
            
            if not self._is_origin_allowed(origin):
                self._log_rejected_origin(origin, remote_addr, "Unknown client origin not allowed")
                return False, "Origin not allowed"
        
        # Sin Origin, rechazar si es producción
        if self._config.is_production and self._config.reject_unknown_origins:
            self._log_rejected_origin(origin, remote_addr, "Unknown client without origin")
            return False, "Unknown client not allowed"
        
        return True, None
    
    def _validate_origin_format(self, origin: str) -> tuple[bool, str | None]:
        """Valida formato de Origin."""
        if not self._config.validate_origin_format:
            return True, None
        
        try:
            parsed = urlparse(origin)
            
            # Verificar esquema
            if parsed.scheme not in self._config.allowed_schemes:
                return False, f"Scheme not allowed: {parsed.scheme}"
            
            # Verificar host
            if not parsed.netloc:
                return False, "Invalid origin format"
            
            # Verificar que no hay path
            if parsed.path and parsed.path != "/":
                return False, "Origin should not have path"
            
            return True, None
            
        except Exception as e:
            return False, f"Invalid origin format: {e}"
    
    def _is_origin_allowed(self, origin: str) -> bool:
        """Verifica si un origen está permitido."""
        # Verificar wildcard
        if "*" in self._config.allowed_origins:
            return True
        
        # Verificar coincidencia exacta
        if origin in self._config.allowed_origins:
            return True
        
        # Verificar por host
        try:
            parsed = urlparse(origin)
            host = parsed.netloc
            
            if "*" in self._config.allowed_hosts:
                return True
            
            if host in self._config.allowed_hosts:
                return True
            
            # Verificar subdominios
            for allowed_host in self._config.allowed_hosts:
                if allowed_host.startswith("*."):
                    domain = allowed_host[2:]
                    if host.endswith(domain):
                        return True
        
        except Exception:
            pass
        
        return False
    
    def _log_rejected_origin(
        self, 
        origin: str | None, 
        remote_addr: str | None, 
        reason: str
    ) -> None:
        """Registra un origen rechazado."""
        if self._config.log_rejected_origins:
            self._rejected_origins.append({
                "origin": origin,
                "remote_addr": remote_addr,
                "reason": reason,
                "timestamp": __import__('time').time(),
            })
    
    def get_rejected_origins(self) -> list[dict[str, Any]]:
        """Obtiene orígenes rechazados."""
        return self._rejected_origins.copy()
    
    def clear_rejected_origins(self) -> None:
        """Limpia orígenes rechazados."""
        self._rejected_origins.clear()
    
    def set_allowed_origins(self, origins: list[str]) -> None:
        """Establece orígenes permitidos."""
        self._config.allowed_origins = origins
    
    def set_allowed_hosts(self, hosts: list[str]) -> None:
        """Establece hosts permitidos."""
        self._config.allowed_hosts = hosts
    
    def set_production_mode(self, is_production: bool) -> None:
        """Establece modo producción."""
        self._config.is_production = is_production
