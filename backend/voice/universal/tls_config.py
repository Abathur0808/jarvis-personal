"""Configuración TLS/WSS para JARVIS.

Implementa soporte para WebSocket Secure (WSS) con TLS.
"""

from __future__ import annotations

import ssl
import os
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


class TLSMode(Enum):
    """Modos de TLS."""
    DISABLED = "disabled"  # Solo para desarrollo local
    SELF_SIGNED = "self_signed"  # Certificado autofirmado
    CA_SIGNED = "ca_signed"  # Certificado firmado por CA
    CUSTOM = "custom"  # Certificado personalizado


@dataclass
class TLSConfig:
    """Configuración TLS para WSS."""
    
    # Modo TLS
    mode: TLSMode = TLSMode.DISABLED
    
    # Rutas de certificados
    cert_file: str | None = None
    key_file: str | None = None
    ca_file: str | None = None
    
    # Configuración SSL
    ssl_version: int = ssl.PROTOCOL_TLS_SERVER
    cipher_suites: str = "ECDHE+AESGCM:ECDHE+CHACHA20:DHE+AESGCM:DHE+CHACHA20:!aNULL:!MD5:!DSS"
    
    # Verificación
    verify_mode: int = ssl.CERT_NONE  # ssl.CERT_REQUIRED en producción
    check_hostname: bool = False  # True en producción
    
    # Timeouts
    handshake_timeout_s: float = 10.0
    session_timeout_s: float = 300.0
    
    # Seguridad
    require_client_cert: bool = False  # mTLS en producción
    allowed_protocols: list[str] = field(default_factory=lambda: ["TLSv1.2", "TLSv1.3"])
    
    # Desarrollo vs Producción
    is_production: bool = False
    
    def validate(self) -> list[str]:
        """Valida la configuración TLS."""
        errors = []
        
        if self.mode == TLSMode.DISABLED and self.is_production:
            errors.append("TLS cannot be disabled in production mode")
        
        if self.mode != TLSMode.DISABLED:
            if not self.cert_file:
                errors.append("Certificate file is required for TLS")
            if not self.key_file:
                errors.append("Key file is required for TLS")
            
            if self.cert_file and not Path(self.cert_file).exists():
                errors.append(f"Certificate file not found: {self.cert_file}")
            
            if self.key_file and not Path(self.key_file).exists():
                errors.append(f"Key file not found: {self.key_file}")
        
        if self.is_production:
            if self.verify_mode == ssl.CERT_NONE:
                errors.append("Certificate verification cannot be disabled in production")
            if not self.check_hostname:
                errors.append("Hostname checking cannot be disabled in production")
            if self.ssl_version < ssl.PROTOCOL_TLSv1_2:
                errors.append("TLS version must be at least TLSv1.2 in production")
        
        return errors
    
    def create_ssl_context(self) -> ssl.SSLContext | None:
        """Crea un contexto SSL."""
        if self.mode == TLSMode.DISABLED:
            return None
        
        context = ssl.SSLContext(self.ssl_version)
        
        # Cargar certificado y clave
        if self.cert_file and self.key_file:
            context.load_cert_chain(self.cert_file, self.key_file)
        
        # Cargar CA si está configurado
        if self.ca_file:
            context.load_verify_locations(self.ca_file)
        
        # Configurar cifrado
        context.set_ciphers(self.cipher_suites)
        
        # Configurar verificación
        context.verify_mode = self.verify_mode
        context.check_hostname = self.check_hostname
        
        # Configurar protocolos
        if hasattr(context, 'minimum_version'):
            context.minimum_version = ssl.TLSVersion.TLSv1_2
        if hasattr(context, 'maximum_version'):
            context.maximum_version = ssl.TLSVersion.TLSv1_3
        
        return context


class CertificateManager:
    """Gestor de certificados TLS."""
    
    def __init__(self, cert_dir: str = "certs") -> None:
        self._cert_dir = Path(cert_dir)
        self._cert_dir.mkdir(exist_ok=True)
    
    def generate_self_signed_cert(
        self, 
        hostname: str = "localhost",
        days_valid: int = 365
    ) -> tuple[str, str]:
        """Genera un certificado autofirmado."""
        # En producción, usar cryptography o similar
        # Por ahora, devolver rutas de ejemplo
        cert_file = self._cert_dir / "cert.pem"
        key_file = self._cert_dir / "key.pem"
        
        # TODO: Implementar generación real de certificados
        # Usar cryptography library o openssl
        
        return str(cert_file), str(key_file)
    
    def load_certificates(self, cert_file: str, key_file: str) -> tuple[str, str]:
        """Carga certificados existentes."""
        return cert_file, key_file
    
    def validate_certificates(self, cert_file: str, key_file: str) -> bool:
        """Valida certificados."""
        try:
            # Verificar que los archivos existen
            if not Path(cert_file).exists():
                return False
            if not Path(key_file).exists():
                return False
            
            # Verificar que son archivos PEM válidos
            with open(cert_file, 'r') as f:
                cert_content = f.read()
                if "BEGIN CERTIFICATE" not in cert_content:
                    return False
            
            with open(key_file, 'r') as f:
                key_content = f.read()
                if "BEGIN PRIVATE KEY" not in key_content and "BEGIN RSA PRIVATE KEY" not in key_content:
                    return False
            
            return True
        except Exception:
            return False
    
    def get_cert_info(self, cert_file: str) -> dict[str, Any]:
        """Obtiene información del certificado."""
        try:
            # En producción, usar cryptography para parsear certificado
            # Por ahora, devolver información básica
            return {
                "file": cert_file,
                "exists": Path(cert_file).exists(),
                "size": Path(cert_file).stat().st_size if Path(cert_file).exists() else 0,
            }
        except Exception:
            return {"file": cert_file, "exists": False}
