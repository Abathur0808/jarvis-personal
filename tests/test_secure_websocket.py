"""Tests para el servidor WebSocket seguro.

Verifica que el servidor WebSocket seguro funciona correctamente con
autenticación, autorización, rate limiting y gestión de sesiones.
"""

from __future__ import annotations

import asyncio
import json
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
from backend.voice.universal.secure_websocket_server import (
    SecureWebSocketAudioServer,
    MessageType,
    AuthStatus,
    SecureClientConnection,
    PairingRequestMessage,
    PairingResponseMessage,
    AuthRequestMessage,
    TokenRefreshRequest,
)


class TestDevicePairingManager:
    """Tests para el gestor de pairing de dispositivos."""
    
    def test_pairing_request_creation(self):
        """Verifica que se pueden crear solicitudes de pairing."""
        manager = DevicePairingManager()
        
        request = manager.create_pairing_request(
            client_id="client1",
            client_type="ios",
            device_name="iPhone 14",
            device_info={"model": "iPhone 14", "os_version": "iOS 17.0"},
        )
        
        assert request is not None
        assert request.client_id == "client1"
        assert request.client_type == "ios"
        assert request.device_name == "iPhone 14"
        assert request.status == DeviceStatus.PENDING
        assert request.pairing_token is not None
    
    def test_pairing_authorization(self):
        """Verifica que se pueden autorizar solicitudes de pairing."""
        manager = DevicePairingManager()
        
        # Crear solicitud
        request = manager.create_pairing_request(
            client_id="client1",
            client_type="ios",
            device_name="iPhone 14",
        )
        
        # Autorizar
        device = manager.authorize_pairing_request(request.request_id)
        
        assert device is not None
        assert device.client_id == "client1"
        assert device.status == DeviceStatus.AUTHORIZED
        assert device.access_token is not None
        assert device.refresh_token is not None
        assert len(device.permissions) > 0
    
    def test_pairing_rejection(self):
        """Verifica que se pueden rechazar solicitudes de pairing."""
        manager = DevicePairingManager()
        
        # Crear solicitud
        request = manager.create_pairing_request(
            client_id="client1",
            client_type="ios",
            device_name="iPhone 14",
        )
        
        # Rechazar
        manager.reject_pairing_request(request.request_id)
        
        # Verificar estado
        updated_request = manager._pairing_requests[request.request_id]
        assert updated_request.status == DeviceStatus.REVOKED
    
    def test_device_revocation(self):
        """Verifica que se pueden revocar dispositivos."""
        manager = DevicePairingManager()
        
        # Crear y autorizar dispositivo
        request = manager.create_pairing_request(
            client_id="client1",
            client_type="ios",
            device_name="iPhone 14",
        )
        device = manager.authorize_pairing_request(request.request_id)
        
        # Revocar
        manager.revoke_device(device.device_id)
        
        # Verificar estado
        updated_device = manager.get_device(device.device_id)
        assert updated_device.status == DeviceStatus.REVOKED
        assert updated_device.access_token is None
        assert updated_device.refresh_token is None
    
    def test_token_validation(self):
        """Verifica que se pueden validar tokens."""
        manager = DevicePairingManager()
        
        # Crear y autorizar dispositivo
        request = manager.create_pairing_request(
            client_id="client1",
            client_type="ios",
            device_name="iPhone 14",
        )
        device = manager.authorize_pairing_request(request.request_id)
        
        # Validar access token
        validated_device = manager.validate_access_token(device.access_token)
        assert validated_device is not None
        assert validated_device.device_id == device.device_id
        
        # Validar refresh token
        validated_device = manager.validate_refresh_token(device.refresh_token)
        assert validated_device is not None
        assert validated_device.device_id == device.device_id
    
    def test_token_refresh(self):
        """Verifica que se pueden renovar tokens."""
        manager = DevicePairingManager()
        
        # Crear y autorizar dispositivo
        request = manager.create_pairing_request(
            client_id="client1",
            client_type="ios",
            device_name="iPhone 14",
        )
        device = manager.authorize_pairing_request(request.request_id)
        
        # Guardar token original
        original_access_token = device.access_token
        
        # Renovar access token
        result = manager.refresh_access_token(device.refresh_token)
        assert result is not None
        
        new_access_token, expires_at = result
        assert new_access_token != original_access_token
        assert expires_at > time.time()
    
    def test_permission_checking(self):
        """Verifica que se pueden verificar permisos."""
        manager = DevicePairingManager()
        
        # Crear y autorizar dispositivo
        request = manager.create_pairing_request(
            client_id="client1",
            client_type="ios",
            device_name="iPhone 14",
        )
        device = manager.authorize_pairing_request(request.request_id)
        
        # Verificar permiso por defecto
        assert manager.check_permission(device.device_id, PermissionLevel.CONVERSATIONAL)
        assert manager.check_permission(device.device_id, PermissionLevel.AUDIO_SEND)
        assert manager.check_permission(device.device_id, PermissionLevel.AUDIO_RECEIVE)
        
        # Verificar permiso no otorgado
        assert not manager.check_permission(device.device_id, PermissionLevel.ADMIN_ACCESS)
    
    def test_permission_granting(self):
        """Verifica que se pueden otorgar permisos."""
        manager = DevicePairingManager()
        
        # Crear y autorizar dispositivo
        request = manager.create_pairing_request(
            client_id="client1",
            client_type="ios",
            device_name="iPhone 14",
        )
        device = manager.authorize_pairing_request(request.request_id)
        
        # Otorgar permiso
        manager.grant_permission(device.device_id, PermissionLevel.MEMORY_ACCESS)
        
        # Verificar permiso
        assert manager.check_permission(device.device_id, PermissionLevel.MEMORY_ACCESS)
    
    def test_permission_revocation(self):
        """Verifica que se pueden revocar permisos."""
        manager = DevicePairingManager()
        
        # Crear y autorizar dispositivo
        request = manager.create_pairing_request(
            client_id="client1",
            client_type="ios",
            device_name="iPhone 14",
        )
        device = manager.authorize_pairing_request(request.request_id)
        
        # Revocar permiso
        manager.revoke_permission(device.device_id, PermissionLevel.CONVERSATIONAL)
        
        # Verificar permiso
        assert not manager.check_permission(device.device_id, PermissionLevel.CONVERSATIONAL)


class TestRateLimiter:
    """Tests para el rate limiter."""
    
    def test_auth_rate_limit(self):
        """Verifica rate limiting para autenticación."""
        limiter = RateLimiter()
        
        # Verificar límite
        for i in range(5):
            result = limiter.check_auth_attempt("client1")
            assert result.allowed
        
        # Exceder límite
        result = limiter.check_auth_attempt("client1")
        assert not result.allowed
        assert "Rate limit exceeded" in result.reason
    
    def test_pairing_rate_limit(self):
        """Verifica rate limiting para pairing."""
        limiter = RateLimiter()
        
        # Verificar límite
        for i in range(10):
            result = limiter.check_pairing_request("client1")
            assert result.allowed
        
        # Exceder límite
        result = limiter.check_pairing_request("client1")
        assert not result.allowed
    
    def test_message_rate_limit(self):
        """Verifica rate limiting para mensajes."""
        limiter = RateLimiter()
        
        # Verificar límite
        for i in range(100):
            result = limiter.check_message("client1")
            assert result.allowed
        
        # Exceder límite
        result = limiter.check_message("client1")
        assert not result.allowed
    
    def test_audio_packet_rate_limit(self):
        """Verifica rate limiting para paquetes de audio."""
        limiter = RateLimiter()
        
        # Verificar límite
        for i in range(50):
            result = limiter.check_audio_packet("client1")
            assert result.allowed
        
        # Exceder límite
        result = limiter.check_audio_packet("client1")
        assert not result.allowed
    
    def test_brute_force_protection(self):
        """Verifica protección contra fuerza bruta."""
        limiter = RateLimiter()
        
        # Verificar límite
        for i in range(5):
            result = limiter.check_brute_force("client1")
            assert result.allowed
        
        # Exceder límite
        result = limiter.check_brute_force("client1")
        assert not result.allowed
        assert "Brute force detected" in result.reason
    
    def test_flood_protection(self):
        """Verifica protección contra flood."""
        limiter = RateLimiter()
        
        # Verificar límite
        for i in range(1000):
            result = limiter.check_flood("client1")
            assert result.allowed
        
        # Exceder límite
        result = limiter.check_flood("client1")
        assert not result.allowed
        assert "Flood detected" in result.reason
    
    def test_packet_size_limit(self):
        """Verifica límite de tamaño de paquete."""
        limiter = RateLimiter()
        
        # Verificar paquete pequeño
        result = limiter.check_packet_size(1024)
        assert result.allowed
        
        # Verificar paquete grande
        result = limiter.check_packet_size(2 * 1024 * 1024)  # 2 MB
        assert not result.allowed
        assert "Packet too large" in result.reason


class TestRemoteSessionManager:
    """Tests para el gestor de sesiones remotas."""
    
    def test_session_creation(self):
        """Verifica que se pueden crear sesiones."""
        manager = RemoteSessionManager()
        
        session = manager.create_session(
            client_id="client1",
            device_id="device1",
            client_type=RemoteClientType.IOS,
        )
        
        assert session is not None
        assert session.client_id == "client1"
        assert session.device_id == "device1"
        assert session.state.value == "active"
    
    def test_session_retrieval(self):
        """Verifica que se pueden recuperar sesiones."""
        manager = RemoteSessionManager()
        
        # Crear sesión
        session = manager.create_session(
            client_id="client1",
            device_id="device1",
            client_type=RemoteClientType.IOS,
        )
        
        # Recuperar por ID
        retrieved = manager.get_session(session.session_id)
        assert retrieved is not None
        assert retrieved.session_id == session.session_id
        
        # Recuperar por cliente
        retrieved = manager.get_session_by_client("client1")
        assert retrieved is not None
        assert retrieved.client_id == "client1"
        
        # Recuperar por dispositivo
        retrieved = manager.get_session_by_device("device1")
        assert retrieved is not None
        assert retrieved.device_id == "device1"
    
    def test_session_ending(self):
        """Verifica que se pueden terminar sesiones."""
        manager = RemoteSessionManager()
        
        # Crear sesión
        session = manager.create_session(
            client_id="client1",
            device_id="device1",
            client_type=RemoteClientType.IOS,
        )
        
        # Terminar sesión
        manager.end_session(session.session_id)
        
        # Verificar que no existe
        assert manager.get_session(session.session_id) is None
    
    def test_session_reconnection(self):
        """Verifica que se pueden reconectar sesiones."""
        manager = RemoteSessionManager()
        
        # Crear sesión
        session = manager.create_session(
            client_id="client1",
            device_id="device1",
            client_type=RemoteClientType.IOS,
        )
        
        # Reconectar
        result = manager.reconnect_session(session.session_id)
        assert result is True
        assert session.reconnect_count == 1
    
    def test_session_limits(self):
        """Verifica límites de sesiones."""
        manager = RemoteSessionManager()
        
        # Crear múltiples sesiones para el mismo dispositivo
        for i in range(3):
            session = manager.create_session(
                client_id=f"client{i}",
                device_id="device1",
                client_type=RemoteClientType.IOS,
            )
        
        # Intentar crear otra sesión para el mismo dispositivo
        with pytest.raises(Exception, match="Session limit exceeded"):
            manager.create_session(
                client_id="client4",
                device_id="device1",
                client_type=RemoteClientType.IOS,
            )
    
    def test_conversation_context(self):
        """Verifica que se puede gestionar el contexto conversacional."""
        manager = RemoteSessionManager()
        
        # Crear sesión
        session = manager.create_session(
            client_id="client1",
            device_id="device1",
            client_type=RemoteClientType.IOS,
        )
        
        # Actualizar contexto
        context = {"topic": "weather", "location": "New York"}
        manager.update_conversation_context(session.session_id, context)
        
        # Recuperar contexto
        retrieved = manager.get_conversation_context(session.session_id)
        assert retrieved["topic"] == "weather"
        assert retrieved["location"] == "New York"
    
    def test_user_preferences(self):
        """Verifica que se pueden gestionar las preferencias de usuario."""
        manager = RemoteSessionManager()
        
        # Crear sesión
        session = manager.create_session(
            client_id="client1",
            device_id="device1",
            client_type=RemoteClientType.IOS,
        )
        
        # Actualizar preferencias
        preferences = {"language": "es", "voice": "default"}
        manager.update_user_preferences(session.session_id, preferences)
        
        # Recuperar preferencias
        retrieved = manager.get_user_preferences(session.session_id)
        assert retrieved["language"] == "es"
        assert retrieved["voice"] == "default"
    
    def test_permission_management(self):
        """Verifica que se pueden gestionar permisos de sesión."""
        manager = RemoteSessionManager()
        
        # Crear sesión
        session = manager.create_session(
            client_id="client1",
            device_id="device1",
            client_type=RemoteClientType.IOS,
        )
        
        # Otorgar permiso
        manager.grant_permission(session.session_id, "audio_send")
        assert manager.check_permission(session.session_id, "audio_send")
        
        # Revocar permiso
        manager.revoke_permission(session.session_id, "audio_send")
        assert not manager.check_permission(session.session_id, "audio_send")


class TestSecureWebSocketAudioServer:
    """Tests para el servidor WebSocket seguro."""
    
    def test_server_initialization(self):
        """Verifica que el servidor se inicializa correctamente."""
        server = SecureWebSocketAudioServer()
        
        assert server is not None
        assert server.app is not None
        assert not server.is_running
        assert server.pairing_manager is not None
        assert server.rate_limiter is not None
        assert server.session_manager is not None
    
    def test_pairing_request_creation(self):
        """Verifica que se pueden crear solicitudes de pairing."""
        server = SecureWebSocketAudioServer()
        
        request = server.create_pairing_request(
            client_id="client1",
            client_type="ios",
            device_name="iPhone 14",
            device_info={"model": "iPhone 14"},
        )
        
        assert request is not None
        assert request.client_id == "client1"
        assert request.status == DeviceStatus.PENDING
    
    def test_pairing_authorization(self):
        """Verifica que se pueden autorizar solicitudes de pairing."""
        server = SecureWebSocketAudioServer()
        
        # Crear solicitud
        request = server.create_pairing_request(
            client_id="client1",
            client_type="ios",
            device_name="iPhone 14",
        )
        
        # Autorizar
        device = server.authorize_pairing_request(request.request_id)
        
        assert device is not None
        assert device.status == DeviceStatus.AUTHORIZED
        assert device.access_token is not None
    
    def test_device_revocation(self):
        """Verifica que se pueden revocar dispositivos."""
        server = SecureWebSocketAudioServer()
        
        # Crear y autorizar dispositivo
        request = server.create_pairing_request(
            client_id="client1",
            client_type="ios",
            device_name="iPhone 14",
        )
        device = server.authorize_pairing_request(request.request_id)
        
        # Revocar
        server.revoke_device(device.device_id)
        
        # Verificar estado
        updated_device = server.pairing_manager.get_device(device.device_id)
        assert updated_device.status == DeviceStatus.REVOKED
    
    def test_session_management(self):
        """Verifica que se pueden gestionar sesiones."""
        server = SecureWebSocketAudioServer()
        
        # Crear sesión
        session = server.session_manager.create_session(
            client_id="client1",
            device_id="device1",
            client_type=RemoteClientType.IOS,
        )
        
        # Verificar sesión
        assert session is not None
        assert session.client_id == "client1"
        
        # Listar sesiones
        sessions = server.list_sessions()
        assert len(sessions) == 1
        
        # Terminar sesión
        server.session_manager.end_session(session.session_id)
        assert len(server.list_sessions()) == 0
    
    def test_rate_limiting(self):
        """Verifica que el rate limiting funciona."""
        server = SecureWebSocketAudioServer()
        
        # Verificar rate limiting de autenticación
        for i in range(5):
            result = server.rate_limiter.check_auth_attempt("client1")
            assert result.allowed
        
        # Exceder límite
        result = server.rate_limiter.check_auth_attempt("client1")
        assert not result.allowed
    
    def test_connection_management(self):
        """Verifica que se pueden gestionar conexiones."""
        server = SecureWebSocketAudioServer()
        
        # Crear conexión manualmente para testing
        connection_id = str(uuid.uuid4())
        connection = SecureClientConnection(
            connection_id=connection_id,
            client_id="client1",
            device_id="device1",
            client_type=RemoteClientType.IOS,
            websocket=MagicMock(),
        )
        
        server._connections[connection_id] = connection
        
        # Verificar conexión
        retrieved = server.get_connection(connection_id)
        assert retrieved is not None
        assert retrieved.client_id == "client1"
        
        # Listar conexiones
        connections = server.list_connections()
        assert len(connections) == 1
        
        # Limpiar
        del server._connections[connection_id]
    
    def test_callbacks(self):
        """Verifica que se pueden registrar callbacks."""
        server = SecureWebSocketAudioServer()
        
        # Registrar callbacks
        audio_callback = MagicMock()
        session_started_callback = MagicMock()
        session_ended_callback = MagicMock()
        client_connected_callback = MagicMock()
        client_disconnected_callback = MagicMock()
        pairing_requested_callback = MagicMock()
        pairing_approved_callback = MagicMock()
        pairing_rejected_callback = MagicMock()
        
        server.set_audio_received_callback(audio_callback)
        server.set_session_started_callback(session_started_callback)
        server.set_session_ended_callback(session_ended_callback)
        server.set_client_connected_callback(client_connected_callback)
        server.set_client_disconnected_callback(client_disconnected_callback)
        server.set_pairing_requested_callback(pairing_requested_callback)
        server.set_pairing_approved_callback(pairing_approved_callback)
        server.set_pairing_rejected_callback(pairing_rejected_callback)
        
        # Verificar que se registraron
        assert server._audio_received_callback is audio_callback
        assert server._session_started_callback is session_started_callback
        assert server._session_ended_callback is session_ended_callback
        assert server._client_connected_callback is client_connected_callback
        assert server._client_disconnected_callback is client_disconnected_callback
        assert server._pairing_requested_callback is pairing_requested_callback
        assert server._pairing_approved_callback is pairing_approved_callback
        assert server._pairing_rejected_callback is pairing_rejected_callback


class TestIntegration:
    """Tests de integración para el sistema de seguridad."""
    
    def test_full_pairing_workflow(self):
        """Verifica el flujo completo de pairing."""
        server = SecureWebSocketAudioServer()
        
        # 1. Crear solicitud de pairing
        request = server.create_pairing_request(
            client_id="client1",
            client_type="ios",
            device_name="iPhone 14",
            device_info={"model": "iPhone 14", "os_version": "iOS 17.0"},
        )
        assert request.status == DeviceStatus.PENDING
        
        # 2. Autorizar pairing
        device = server.authorize_pairing_request(request.request_id)
        assert device.status == DeviceStatus.AUTHORIZED
        assert device.access_token is not None
        assert device.refresh_token is not None
        
        # 3. Verificar permisos
        assert server.pairing_manager.check_permission(
            device.device_id, PermissionLevel.CONVERSATIONAL
        )
        
        # 4. Revocar dispositivo
        server.revoke_device(device.device_id)
        assert server.pairing_manager.get_device(device.device_id).status == DeviceStatus.REVOKED
    
    def test_full_session_workflow(self):
        """Verifica el flujo completo de sesión."""
        server = SecureWebSocketAudioServer()
        
        # 1. Crear sesión
        session = server.session_manager.create_session(
            client_id="client1",
            device_id="device1",
            client_type=RemoteClientType.IOS,
        )
        assert session.state.value == "active"
        
        # 2. Actualizar actividad
        server.session_manager.update_activity(session.session_id)
        
        # 3. Añadir audio al buffer
        audio = np.random.randn(16000).astype(np.float32) * 0.1
        server.session_manager.add_audio_to_buffer(session.session_id, audio)
        
        # 4. Recuperar audio
        retrieved = server.session_manager.get_audio_from_buffer(session.session_id)
        assert retrieved is not None
        assert retrieved.shape == audio.shape
        
        # 5. Actualizar estadísticas
        server.session_manager.update_session_stats(
            session.session_id,
            packets_received=1,
            bytes_received=len(audio.tobytes())
        )
        
        # 6. Terminar sesión
        server.session_manager.end_session(session.session_id)
        assert server.session_manager.get_session(session.session_id) is None
    
    def test_rate_limiting_integration(self):
        """Verifica la integración de rate limiting."""
        server = SecureWebSocketAudioServer()
        
        # Verificar rate limiting de autenticación
        for i in range(5):
            result = server.rate_limiter.check_auth_attempt("client1")
            assert result.allowed
        
        # Exceder límite
        result = server.rate_limiter.check_auth_attempt("client1")
        assert not result.allowed
        
        # Verificar rate limiting de pairing
        for i in range(10):
            result = server.rate_limiter.check_pairing_request("client1")
            assert result.allowed
        
        # Exceder límite
        result = server.rate_limiter.check_pairing_request("client1")
        assert not result.allowed
    
    def test_security_isolation(self):
        """Verifica el aislamiento de seguridad entre dispositivos."""
        server = SecureWebSocketAudioServer()
        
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
        # Otorgar permiso solo a device1
        server.pairing_manager.grant_permission(
            device1.device_id, PermissionLevel.MEMORY_ACCESS
        )
        
        # Verificar que device1 tiene el permiso
        assert server.pairing_manager.check_permission(
            device1.device_id, PermissionLevel.MEMORY_ACCESS
        )
        
        # Verificar que device2 NO tiene el permiso
        assert not server.pairing_manager.check_permission(
            device2.device_id, PermissionLevel.MEMORY_ACCESS
        )
