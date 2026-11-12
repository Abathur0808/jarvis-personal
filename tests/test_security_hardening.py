"""Tests para los componentes de seguridad de MARK 7.15.1.

Verifica WSS, validación de origen, persistencia, auditoría y MFA.
"""

from __future__ import annotations

import asyncio
import json
import ssl
import time
import uuid
from unittest.mock import MagicMock, patch, AsyncMock

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.voice.universal import (
    RemoteAudioConfig,
    RemoteAudioFormat,
    RemoteAudioQuality,
    RemoteClientType,
    RemoteConnectionState,
)
from backend.voice.universal.security import (
    DevicePairingManager,
    DeviceProfile,
    DeviceStatus,
    PermissionLevel,
    SecurityConfig,
)
from backend.voice.universal.rate_limiter import RateLimiter, RateLimitConfig
from backend.voice.universal.session_manager import RemoteSessionManager, SessionConfig
from backend.voice.universal.tls_config import TLSConfig, TLSMode, CertificateManager
from backend.voice.universal.origin_validator import OriginValidator, OriginConfig, OriginType
from backend.voice.universal.persistence import SecurityPersistence, PersistenceConfig
from backend.voice.universal.security_audit import SecurityAuditor, AuditConfig, SecurityEventType
from backend.voice.universal.mfa import MFAManager, MFAConfig, MFAMethod, MFAChallenge
from backend.voice.universal.secure_websocket_server import (
    SecureWebSocketAudioServer,
    MessageType,
    AuthStatus,
    SecureClientConnection,
)


class TestTLSConfig:
    """Tests para configuración TLS."""
    
    def test_tls_disabled(self):
        """Verifica que TLS puede estar deshabilitado en desarrollo."""
        config = TLSConfig(mode=TLSMode.DISABLED, is_production=False)
        errors = config.validate()
        assert len(errors) == 0
    
    def test_tls_disabled_production(self):
        """Verifica que TLS no puede estar deshabilitado en producción."""
        config = TLSConfig(mode=TLSMode.DISABLED, is_production=True)
        errors = config.validate()
        assert len(errors) > 0
        assert "TLS cannot be disabled in production mode" in errors
    
    def test_tls_self_signed(self):
        """Verifica configuración TLS autofirmada."""
        config = TLSConfig(
            mode=TLSMode.SELF_SIGNED,
            cert_file="certs/cert.pem",
            key_file="certs/key.pem",
            is_production=False,
        )
        errors = config.validate()
        # Los archivos no existen, pero la configuración es válida
        assert len(errors) > 0  # Errores por archivos no encontrados
    
    def test_tls_production_requirements(self):
        """Verifica requisitos de TLS en producción."""
        config = TLSConfig(
            mode=TLSMode.CA_SIGNED,
            cert_file="certs/cert.pem",
            key_file="certs/key.pem",
            verify_mode=ssl.CERT_NONE,
            check_hostname=False,
            is_production=True,
        )
        errors = config.validate()
        assert len(errors) > 0
        assert "Certificate verification cannot be disabled in production" in errors
        assert "Hostname checking cannot be disabled in production" in errors


class TestOriginValidator:
    """Tests para validación de origen."""
    
    def test_native_client_no_origin(self):
        """Verifica que clientes nativos sin Origin son permitidos."""
        config = OriginConfig(allow_native_clients=True)
        validator = OriginValidator(config)
        
        valid, error = validator.validate_origin(None, "ios", "127.0.0.1")
        assert valid
        assert error is None
    
    def test_native_client_with_origin(self):
        """Verifica que clientes nativos con Origin son validados."""
        config = OriginConfig(allow_native_clients=True)
        validator = OriginValidator(config)
        
        valid, error = validator.validate_origin("https://example.com", "ios", "127.0.0.1")
        assert valid
        assert error is None
    
    def test_web_client_valid_origin(self):
        """Verifica que clientes web con Origin válido son permitidos."""
        config = OriginConfig(
            allowed_origins=["https://example.com"],
            require_origin_for_web=True,
        )
        validator = OriginValidator(config)
        
        valid, error = validator.validate_origin("https://example.com", "web", "127.0.0.1")
        assert valid
        assert error is None
    
    def test_web_client_invalid_origin(self):
        """Verifica que clientes web con Origin inválido son rechazados."""
        config = OriginConfig(
            allowed_origins=["https://example.com"],
            allowed_hosts=["example.com"],
            require_origin_for_web=True,
        )
        validator = OriginValidator(config)
        
        valid, error = validator.validate_origin("https://malicious.com", "web", "127.0.0.1")
        assert not valid
        assert error is not None
    
    def test_web_client_no_origin(self):
        """Verifica que clientes web sin Origin son rechazados en producción."""
        config = OriginConfig(
            require_origin_for_web=True,
            is_production=True,
        )
        validator = OriginValidator(config)
        
        valid, error = validator.validate_origin(None, "web", "127.0.0.1")
        assert not valid
        assert error is not None
    
    def test_unknown_client(self):
        """Verifica que clientes desconocidos son manejados correctamente."""
        config = OriginConfig(is_production=True)
        validator = OriginValidator(config)
        
        valid, error = validator.validate_origin(None, "unknown", "127.0.0.1")
        assert not valid
        assert error is not None


class TestSecurityPersistence:
    """Tests para persistencia de seguridad."""
    
    def test_device_persistence(self):
        """Verifica que los dispositivos se persisten correctamente."""
        with SecurityPersistence(PersistenceConfig(db_path=":memory:")) as persistence:
            # Crear dispositivo
            device = DeviceProfile(
                device_id="device1",
                client_id="client1",
                client_type="ios",
                device_name="iPhone 14",
                status=DeviceStatus.AUTHORIZED,
                permissions={PermissionLevel.CONVERSATIONAL},
            )
            
            # Guardar
            persistence.save_device(device)
            
            # Cargar
            loaded = persistence.load_device("device1")
            assert loaded is not None
            assert loaded.device_id == "device1"
            assert loaded.client_id == "client1"
            assert loaded.status == DeviceStatus.AUTHORIZED
    
    def test_session_persistence(self):
        """Verifica que las sesiones se persisten correctamente."""
        from backend.voice.universal.session_manager import RemoteSession, SessionState
        
        with SecurityPersistence(PersistenceConfig(db_path=":memory:")) as persistence:
            # Crear sesión
            session = RemoteSession(
                session_id="session1",
                client_id="client1",
                device_id="device1",
                client_type=RemoteClientType.IOS,
                state=SessionState.ACTIVE,
            )
            
            # Guardar
            persistence.save_session(session)
            
            # Cargar
            loaded = persistence.load_session("session1")
            assert loaded is not None
            assert loaded.session_id == "session1"
            assert loaded.client_id == "client1"
            assert loaded.state == SessionState.ACTIVE
    
    def test_audit_log_persistence(self):
        """Verifica que los eventos de auditoría se persisten correctamente."""
        with SecurityPersistence(PersistenceConfig(db_path=":memory:")) as persistence:
            # Registrar evento
            persistence.log_audit_event(
                event_type="auth_success",
                device_id="device1",
                client_id="client1",
                details={"test": "data"},
            )
            
            # Obtener eventos
            events = persistence.get_audit_log()
            assert len(events) > 0
            assert events[0]["event_type"] == "auth_success"
            assert events[0]["device_id"] == "device1"


class TestSecurityAuditor:
    """Tests para auditoría de seguridad."""
    
    def test_event_logging(self):
        """Verifica que los eventos se registran correctamente."""
        with SecurityAuditor(AuditConfig(enable_persistence=False)) as auditor:
            # Registrar evento
            event = auditor.log_event(
                event_type=SecurityEventType.AUTH_SUCCESS,
                device_id="device1",
                client_id="client1",
                success=True,
            )
            
            assert event is not None
            assert event.event_type == SecurityEventType.AUTH_SUCCESS
            assert event.device_id == "device1"
            assert event.success is True
    
    def test_event_filtering(self):
        """Verifica que los eventos se filtran correctamente."""
        with SecurityAuditor(AuditConfig(
            enable_persistence=False,
            log_successful_auth=False,
        )) as auditor:
            # Intentar registrar evento de autenticación exitosa
            event = auditor.log_event(
                event_type=SecurityEventType.AUTH_SUCCESS,
                device_id="device1",
                client_id="client1",
                success=True,
            )
            
            # No debería registrarse
            assert event is None
            
            # Registrar evento de autenticación fallida
            event = auditor.log_event(
                event_type=SecurityEventType.AUTH_FAILED,
                device_id="device1",
                client_id="client1",
                success=False,
            )
            
            # Debería registrarse
            assert event is not None
    
    def test_event_stats(self):
        """Verifica que las estadísticas de eventos son correctas."""
        with SecurityAuditor(AuditConfig(enable_persistence=False)) as auditor:
            # Registrar varios eventos
            auditor.log_event(SecurityEventType.AUTH_SUCCESS, device_id="device1", success=True)
            auditor.log_event(SecurityEventType.AUTH_FAILED, device_id="device1", success=False)
            auditor.log_event(SecurityEventType.SESSION_CREATED, device_id="device1", success=True)
            
            # Obtener estadísticas
            stats = auditor.get_event_stats()
            
            assert stats["total_events"] == 3
            assert stats["by_success"]["success"] == 2
            assert stats["by_success"]["failed"] == 1


class TestMFAManager:
    """Tests para MFA."""
    
    def test_challenge_creation(self):
        """Verifica que se pueden crear desafíos MFA."""
        manager = MFAManager()
        
        challenge = manager.create_challenge(
            device_id="device1",
            client_id="client1",
            method=MFAMethod.TOTP,
        )
        
        assert challenge is not None
        assert challenge.device_id == "device1"
        assert challenge.method == MFAMethod.TOTP
        assert not challenge.verified
    
    def test_challenge_verification(self):
        """Verifica que se pueden verificar desafíos MFA."""
        manager = MFAManager()
        
        # Crear desafío
        challenge = manager.create_challenge(
            device_id="device1",
            client_id="client1",
            method=MFAMethod.TOTP,
        )
        
        # Verificar con código válido
        verified = manager.verify_challenge(
            challenge.challenge_id,
            {"code": "123456"},
        )
        
        assert verified
        assert challenge.verified
    
    def test_challenge_expiration(self):
        """Verifica que los desafíos expiran correctamente."""
        manager = MFAManager()
        
        # Crear desafío
        challenge = manager.create_challenge(
            device_id="device1",
            client_id="client1",
            method=MFAMethod.TOTP,
        )
        
        # Forzar expiración
        challenge.expires_at = time.time() - 1
        
        # Intentar verificar
        verified = manager.verify_challenge(
            challenge.challenge_id,
            {"code": "123456"},
        )
        
        assert not verified
        assert challenge.error_message == "Challenge expired"
    
    def test_mfa_requirement(self):
        """Verifica que MFA se requiere cuando corresponde."""
        manager = MFAManager(MFAConfig(require_mfa_for_admin=True))
        
        # Habilitar MFA para dispositivo
        manager.enable_mfa_for_device("device1")
        
        # Verificar que MFA es requerido para admin
        required = manager.is_mfa_required("device1", "admin")
        assert required
        
        # Verificar que MFA no es requerido para acción normal
        required = manager.is_mfa_required("device1", "default")
        assert not required


class TestSecureWebSocketServerSecurity:
    """Tests para el servidor WebSocket seguro con nuevos componentes."""
    
    def test_server_initialization_with_security(self):
        """Verifica que el servidor se inicializa con todos los componentes de seguridad."""
        server = SecureWebSocketAudioServer(
            tls_config=TLSConfig(mode=TLSMode.DISABLED),
            origin_config=OriginConfig(allow_native_clients=True),
            persistence_config=PersistenceConfig(db_path=":memory:"),
            audit_config=AuditConfig(enable_persistence=False),
            mfa_config=MFAConfig(),
        )
        
        assert server is not None
        assert server.get_tls_config() is not None
        assert server.get_origin_validator() is not None
        assert server.get_persistence() is not None
        assert server.get_auditor() is not None
        assert server.get_mfa_manager() is not None
    
    def test_origin_validation_integration(self):
        """Verifica que la validación de origen se integra correctamente."""
        server = SecureWebSocketAudioServer(
            origin_config=OriginConfig(
                allowed_origins=["https://example.com"],
                require_origin_for_web=True,
            ),
        )
        
        # Verificar que el validador está configurado
        validator = server.get_origin_validator()
        assert validator is not None
        
        # Verificar que se puede validar origen
        valid, error = validator.validate_origin("https://example.com", "web", "127.0.0.1")
        assert valid
    
    def test_persistence_integration(self):
        """Verifica que la persistencia se integra correctamente."""
        server = SecureWebSocketAudioServer(
            persistence_config=PersistenceConfig(db_path=":memory:"),
        )
        
        # Verificar que la persistencia está configurada
        persistence = server.get_persistence()
        assert persistence is not None
        
        # Verificar que se puede guardar y cargar dispositivos
        device = DeviceProfile(
            device_id="device1",
            client_id="client1",
            client_type="ios",
            device_name="iPhone 14",
            status=DeviceStatus.AUTHORIZED,
        )
        
        persistence.save_device(device)
        loaded = persistence.load_device("device1")
        assert loaded is not None
        assert loaded.device_id == "device1"
    
    def test_audit_integration(self):
        """Verifica que la auditoría se integra correctamente."""
        server = SecureWebSocketAudioServer(
            audit_config=AuditConfig(enable_persistence=False),
        )
        
        # Verificar que el auditor está configurado
        auditor = server.get_auditor()
        assert auditor is not None
        
        # Verificar que se pueden registrar eventos
        event = auditor.log_event(
            event_type=SecurityEventType.AUTH_SUCCESS,
            device_id="device1",
            client_id="client1",
            success=True,
        )
        assert event is not None
    
    def test_mfa_integration(self):
        """Verifica que MFA se integra correctamente."""
        server = SecureWebSocketAudioServer(
            mfa_config=MFAConfig(require_mfa_for_admin=True),
        )
        
        # Verificar que el gestor MFA está configurado
        mfa_manager = server.get_mfa_manager()
        assert mfa_manager is not None
        
        # Verificar que se puede habilitar MFA para un dispositivo
        server.enable_mfa_for_device("device1")
        assert server.is_mfa_enabled_for_device("device1")
        
        # Verificar que MFA se requiere para admin
        required = mfa_manager.is_mfa_required("device1", "admin")
        assert required


class TestIntegration:
    """Tests de integración para todos los componentes de seguridad."""
    
    def test_full_security_workflow(self):
        """Verifica el flujo completo de seguridad."""
        server = SecureWebSocketAudioServer(
            tls_config=TLSConfig(mode=TLSMode.DISABLED),
            origin_config=OriginConfig(allow_native_clients=True),
            persistence_config=PersistenceConfig(db_path=":memory:"),
            audit_config=AuditConfig(enable_persistence=False),
            mfa_config=MFAConfig(),
        )
        
        # 1. Crear solicitud de pairing
        request = server.create_pairing_request(
            client_id="client1",
            client_type="ios",
            device_name="iPhone 14",
        )
        assert request is not None
        
        # 2. Autorizar pairing
        device = server.authorize_pairing_request(request.request_id)
        assert device is not None
        assert device.status == DeviceStatus.AUTHORIZED
        
        # 3. Verificar persistencia
        persistence = server.get_persistence()
        loaded_device = persistence.load_device(device.device_id)
        assert loaded_device is not None
        
        # 4. Verificar auditoría
        auditor = server.get_auditor()
        events = auditor.get_events()
        assert len(events) > 0
        
        # 5. Habilitar MFA
        server.enable_mfa_for_device(device.device_id)
        assert server.is_mfa_enabled_for_device(device.device_id)
        
        # 6. Verificar MFA requerido
        mfa_manager = server.get_mfa_manager()
        required = mfa_manager.is_mfa_required(device.device_id, "admin")
        assert required
    
    def test_security_isolation(self):
        """Verifica el aislamiento de seguridad entre dispositivos."""
        server = SecureWebSocketAudioServer(
            persistence_config=PersistenceConfig(db_path=":memory:"),
        )
        
        # Crear dos dispositivos
        request1 = server.create_pairing_request(
            client_id="client1",
            client_type="ios",
            device_name="iPhone 14",
        )
        device1 = server.authorize_pairing_request(request1.request_id)
        
        request2 = server.create_pairing_request(
            client_id="client2",
            client_type="android",
            device_name="Pixel 8",
        )
        device2 = server.authorize_pairing_request(request2.request_id)
        
        # Verificar que son dispositivos diferentes
        assert device1.device_id != device2.device_id
        assert device1.client_id != device2.client_id
        
        # Verificar que los tokens son diferentes
        assert device1.access_token != device2.access_token
        assert device1.refresh_token != device2.refresh_token
        
        # Verificar que los permisos son independientes
        server.pairing_manager.grant_permission(
            device1.device_id, PermissionLevel.MEMORY_ACCESS
        )
        assert server.pairing_manager.check_permission(
            device1.device_id, PermissionLevel.MEMORY_ACCESS
        )
        assert not server.pairing_manager.check_permission(
            device2.device_id, PermissionLevel.MEMORY_ACCESS
        )
