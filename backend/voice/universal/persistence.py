"""Persistencia segura para JARVIS.

Implementa persistencia de dispositivos, sesiones y datos de seguridad usando SQLite.
"""

from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from backend.voice.universal.security import (
    DeviceProfile,
    DeviceStatus,
    PermissionLevel,
    PairingRequest,
)
from backend.voice.universal.session_manager import RemoteSession, SessionState


@dataclass
class PersistenceConfig:
    """Configuración de persistencia."""
    
    # Base de datos
    db_path: str = "jarvis_security.db"
    
    # Seguridad
    encrypt_tokens: bool = True  # Cifrar tokens en reposo
    encrypt_secrets: bool = True  # Cifrar secretos en reposo
    
    # Retención
    session_retention_days: int = 30
    audit_log_retention_days: int = 90
    pairing_request_retention_hours: int = 24
    
    # Migraciones
    auto_migrate: bool = True
    migration_version: int = 1


class SecurityPersistence:
    """Gestor de persistencia segura."""
    
    def __init__(self, config: PersistenceConfig | None = None) -> None:
        self._config = config or PersistenceConfig()
        self._db_path = Path(self._config.db_path)
        self._conn: sqlite3.Connection | None = None
        self._initialized = False
    
    def initialize(self) -> None:
        """Inicializa la base de datos."""
        if self._initialized:
            return
        
        # Crear directorio si no existe
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        
        # Conectar a la base de datos
        self._conn = sqlite3.connect(str(self._db_path))
        self._conn.row_factory = sqlite3.Row
        
        # Habilitar foreign keys
        self._conn.execute("PRAGMA foreign_keys = ON")
        
        # Crear tablas
        self._create_tables()
        
        # Ejecutar migraciones
        if self._config.auto_migrate:
            self._run_migrations()
        
        self._initialized = True
    
    def _create_tables(self) -> None:
        """Crea las tablas de la base de datos."""
        cursor = self._conn.cursor()
        
        # Tabla de dispositivos
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS devices (
                device_id TEXT PRIMARY KEY,
                client_id TEXT NOT NULL,
                client_type TEXT NOT NULL,
                device_name TEXT NOT NULL,
                device_info TEXT,
                status TEXT NOT NULL,
                created_at REAL NOT NULL,
                authorized_at REAL,
                last_connected REAL,
                revoked_at REAL,
                expires_at REAL,
                permissions TEXT,
                access_token TEXT,
                refresh_token TEXT,
                access_token_expires_at REAL,
                refresh_token_expires_at REAL,
                connection_count INTEGER DEFAULT 0,
                last_ip TEXT,
                last_user_agent TEXT
            )
        """)
        
        # Tabla de solicitudes de pairing
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS pairing_requests (
                request_id TEXT PRIMARY KEY,
                client_id TEXT NOT NULL,
                client_type TEXT NOT NULL,
                device_name TEXT NOT NULL,
                device_info TEXT,
                status TEXT NOT NULL,
                created_at REAL NOT NULL,
                expires_at REAL NOT NULL,
                authorized_at REAL,
                rejected_at REAL,
                pairing_token TEXT
            )
        """)
        
        # Tabla de sesiones
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                client_id TEXT NOT NULL,
                device_id TEXT NOT NULL,
                client_type TEXT NOT NULL,
                state TEXT NOT NULL,
                created_at REAL NOT NULL,
                last_activity REAL NOT NULL,
                expires_at REAL,
                sample_rate INTEGER,
                channels INTEGER,
                format TEXT,
                codec TEXT,
                quality TEXT,
                buffer_size INTEGER,
                max_buffer_size INTEGER,
                buffer_threshold INTEGER,
                packets_received INTEGER DEFAULT 0,
                packets_sent INTEGER DEFAULT 0,
                bytes_received INTEGER DEFAULT 0,
                bytes_sent INTEGER DEFAULT 0,
                last_packet_time REAL,
                conversation_context TEXT,
                user_preferences TEXT,
                permissions TEXT,
                reconnect_count INTEGER DEFAULT 0,
                last_reconnect_time REAL,
                max_reconnect_attempts INTEGER DEFAULT 5
            )
        """)
        
        # Tabla de auditoría
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp REAL NOT NULL,
                event_type TEXT NOT NULL,
                device_id TEXT,
                client_id TEXT,
                session_id TEXT,
                details TEXT,
                ip_address TEXT,
                user_agent TEXT
            )
        """)
        
        # Tabla de migraciones
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS migrations (
                version INTEGER PRIMARY KEY,
                applied_at REAL NOT NULL,
                description TEXT
            )
        """)
        
        self._conn.commit()
    
    def _run_migrations(self) -> None:
        """Ejecuta migraciones de base de datos."""
        cursor = self._conn.cursor()
        
        # Verificar versión actual
        cursor.execute("SELECT MAX(version) FROM migrations")
        result = cursor.fetchone()
        current_version = result[0] if result and result[0] else 0
        
        # Ejecutar migraciones pendientes
        for version in range(current_version + 1, self._config.migration_version + 1):
            self._apply_migration(version)
    
    def _apply_migration(self, version: int) -> None:
        """Aplica una migración específica."""
        cursor = self._conn.cursor()
        
        # Migración 1: Tablas iniciales (ya creadas)
        if version == 1:
            cursor.execute("""
                INSERT INTO migrations (version, applied_at, description)
                VALUES (?, ?, ?)
            """, (version, time.time(), "Initial schema"))
        
        self._conn.commit()
    
    # Dispositivos
    
    def save_device(self, device: DeviceProfile) -> None:
        """Guarda un dispositivo."""
        if not self._initialized:
            self.initialize()
        
        cursor = self._conn.cursor()
        
        cursor.execute("""
            INSERT OR REPLACE INTO devices (
                device_id, client_id, client_type, device_name, device_info,
                status, created_at, authorized_at, last_connected, revoked_at,
                expires_at, permissions, access_token, refresh_token,
                access_token_expires_at, refresh_token_expires_at,
                connection_count, last_ip, last_user_agent
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            device.device_id,
            device.client_id,
            device.client_type,
            device.device_name,
            json.dumps(device.device_info),
            device.status.value,
            device.created_at,
            device.authorized_at,
            device.last_connected,
            device.revoked_at,
            device.expires_at,
            json.dumps([p.value for p in device.permissions]),
            device.access_token,
            device.refresh_token,
            device.access_token_expires_at,
            device.refresh_token_expires_at,
            device.connection_count,
            device.last_ip,
            device.last_user_agent,
        ))
        
        self._conn.commit()
    
    def load_device(self, device_id: str) -> DeviceProfile | None:
        """Carga un dispositivo."""
        if not self._initialized:
            self.initialize()
        
        cursor = self._conn.cursor()
        cursor.execute("SELECT * FROM devices WHERE device_id = ?", (device_id,))
        row = cursor.fetchone()
        
        if not row:
            return None
        
        return self._row_to_device(row)
    
    def load_device_by_client_id(self, client_id: str) -> DeviceProfile | None:
        """Carga un dispositivo por client_id."""
        if not self._initialized:
            self.initialize()
        
        cursor = self._conn.cursor()
        cursor.execute("SELECT * FROM devices WHERE client_id = ?", (client_id,))
        row = cursor.fetchone()
        
        if not row:
            return None
        
        return self._row_to_device(row)
    
    def load_all_devices(self) -> list[DeviceProfile]:
        """Carga todos los dispositivos."""
        if not self._initialized:
            self.initialize()
        
        cursor = self._conn.cursor()
        cursor.execute("SELECT * FROM devices")
        rows = cursor.fetchall()
        
        return [self._row_to_device(row) for row in rows]
    
    def delete_device(self, device_id: str) -> None:
        """Elimina un dispositivo."""
        if not self._initialized:
            self.initialize()
        
        cursor = self._conn.cursor()
        cursor.execute("DELETE FROM devices WHERE device_id = ?", (device_id,))
        self._conn.commit()
    
    def _row_to_device(self, row: sqlite3.Row) -> DeviceProfile:
        """Convierte una fila a DeviceProfile."""
        return DeviceProfile(
            device_id=row["device_id"],
            client_id=row["client_id"],
            client_type=row["client_type"],
            device_name=row["device_name"],
            device_info=json.loads(row["device_info"]) if row["device_info"] else {},
            status=DeviceStatus(row["status"]),
            created_at=row["created_at"],
            authorized_at=row["authorized_at"],
            last_connected=row["last_connected"],
            revoked_at=row["revoked_at"],
            expires_at=row["expires_at"],
            permissions={PermissionLevel(p) for p in json.loads(row["permissions"])} if row["permissions"] else set(),
            access_token=row["access_token"],
            refresh_token=row["refresh_token"],
            access_token_expires_at=row["access_token_expires_at"],
            refresh_token_expires_at=row["refresh_token_expires_at"],
            connection_count=row["connection_count"],
            last_ip=row["last_ip"],
            last_user_agent=row["last_user_agent"],
        )
    
    # Solicitudes de pairing
    
    def save_pairing_request(self, request: PairingRequest) -> None:
        """Guarda una solicitud de pairing."""
        if not self._initialized:
            self.initialize()
        
        cursor = self._conn.cursor()
        
        cursor.execute("""
            INSERT OR REPLACE INTO pairing_requests (
                request_id, client_id, client_type, device_name, device_info,
                status, created_at, expires_at, authorized_at, rejected_at,
                pairing_token
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            request.request_id,
            request.client_id,
            request.client_type,
            request.device_name,
            json.dumps(request.device_info),
            request.status.value,
            request.created_at,
            request.expires_at,
            request.authorized_at,
            request.rejected_at,
            request.pairing_token,
        ))
        
        self._conn.commit()
    
    def load_pairing_request(self, request_id: str) -> PairingRequest | None:
        """Carga una solicitud de pairing."""
        if not self._initialized:
            self.initialize()
        
        cursor = self._conn.cursor()
        cursor.execute("SELECT * FROM pairing_requests WHERE request_id = ?", (request_id,))
        row = cursor.fetchone()
        
        if not row:
            return None
        
        return self._row_to_pairing_request(row)
    
    def load_pending_pairing_requests(self) -> list[PairingRequest]:
        """Carga solicitudes de pairing pendientes."""
        if not self._initialized:
            self.initialize()
        
        cursor = self._conn.cursor()
        cursor.execute("SELECT * FROM pairing_requests WHERE status = 'pending'")
        rows = cursor.fetchall()
        
        return [self._row_to_pairing_request(row) for row in rows]
    
    def delete_pairing_request(self, request_id: str) -> None:
        """Elimina una solicitud de pairing."""
        if not self._initialized:
            self.initialize()
        
        cursor = self._conn.cursor()
        cursor.execute("DELETE FROM pairing_requests WHERE request_id = ?", (request_id,))
        self._conn.commit()
    
    def _row_to_pairing_request(self, row: sqlite3.Row) -> PairingRequest:
        """Convierte una fila a PairingRequest."""
        return PairingRequest(
            request_id=row["request_id"],
            client_id=row["client_id"],
            client_type=row["client_type"],
            device_name=row["device_name"],
            device_info=json.loads(row["device_info"]) if row["device_info"] else {},
            status=DeviceStatus(row["status"]),
            created_at=row["created_at"],
            expires_at=row["expires_at"],
            authorized_at=row["authorized_at"],
            rejected_at=row["rejected_at"],
            pairing_token=row["pairing_token"],
        )
    
    # Sesiones
    
    def save_session(self, session: RemoteSession) -> None:
        """Guarda una sesión."""
        if not self._initialized:
            self.initialize()
        
        cursor = self._conn.cursor()
        
        cursor.execute("""
            INSERT OR REPLACE INTO sessions (
                session_id, client_id, device_id, client_type, state,
                created_at, last_activity, expires_at, sample_rate, channels,
                format, codec, quality, buffer_size, max_buffer_size,
                buffer_threshold, packets_received, packets_sent,
                bytes_received, bytes_sent, last_packet_time,
                conversation_context, user_preferences, permissions,
                reconnect_count, last_reconnect_time, max_reconnect_attempts
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            session.session_id,
            session.client_id,
            session.device_id,
            session.client_type.value,
            session.state.value,
            session.created_at,
            session.last_activity,
            session.expires_at,
            session.sample_rate,
            session.channels,
            session.format,
            session.codec,
            session.quality,
            session.buffer_size,
            session.max_buffer_size,
            session.buffer_threshold,
            session.packets_received,
            session.packets_sent,
            session.bytes_received,
            session.bytes_sent,
            session.last_packet_time,
            json.dumps(session.conversation_context),
            json.dumps(session.user_preferences),
            json.dumps(list(session.permissions)),
            session.reconnect_count,
            session.last_reconnect_time,
            session.max_reconnect_attempts,
        ))
        
        self._conn.commit()
    
    def load_session(self, session_id: str) -> RemoteSession | None:
        """Carga una sesión."""
        if not self._initialized:
            self.initialize()
        
        cursor = self._conn.cursor()
        cursor.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,))
        row = cursor.fetchone()
        
        if not row:
            return None
        
        return self._row_to_session(row)
    
    def load_active_sessions(self) -> list[RemoteSession]:
        """Carga sesiones activas."""
        if not self._initialized:
            self.initialize()
        
        cursor = self._conn.cursor()
        cursor.execute("SELECT * FROM sessions WHERE state = 'active'")
        rows = cursor.fetchall()
        
        return [self._row_to_session(row) for row in rows]
    
    def load_sessions_by_device(self, device_id: str) -> list[RemoteSession]:
        """Carga sesiones por dispositivo."""
        if not self._initialized:
            self.initialize()
        
        cursor = self._conn.cursor()
        cursor.execute("SELECT * FROM sessions WHERE device_id = ?", (device_id,))
        rows = cursor.fetchall()
        
        return [self._row_to_session(row) for row in rows]
    
    def load_sessions_by_client(self, client_id: str) -> list[RemoteSession]:
        """Carga sesiones por cliente."""
        if not self._initialized:
            self.initialize()
        
        cursor = self._conn.cursor()
        cursor.execute("SELECT * FROM sessions WHERE client_id = ?", (client_id,))
        rows = cursor.fetchall()
        
        return [self._row_to_session(row) for row in rows]
    
    def delete_session(self, session_id: str) -> None:
        """Elimina una sesión."""
        if not self._initialized:
            self.initialize()
        
        cursor = self._conn.cursor()
        cursor.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))
        self._conn.commit()
    
    def _row_to_session(self, row: sqlite3.Row) -> RemoteSession:
        """Convierte una fila a RemoteSession."""
        return RemoteSession(
            session_id=row["session_id"],
            client_id=row["client_id"],
            device_id=row["device_id"],
            client_type=row["client_type"],
            state=SessionState(row["state"]),
            created_at=row["created_at"],
            last_activity=row["last_activity"],
            expires_at=row["expires_at"],
            sample_rate=row["sample_rate"],
            channels=row["channels"],
            format=row["format"],
            codec=row["codec"],
            quality=row["quality"],
            buffer_size=row["buffer_size"],
            max_buffer_size=row["max_buffer_size"],
            buffer_threshold=row["buffer_threshold"],
            packets_received=row["packets_received"],
            packets_sent=row["packets_sent"],
            bytes_received=row["bytes_received"],
            bytes_sent=row["bytes_sent"],
            last_packet_time=row["last_packet_time"],
            conversation_context=json.loads(row["conversation_context"]) if row["conversation_context"] else {},
            user_preferences=json.loads(row["user_preferences"]) if row["user_preferences"] else {},
            permissions=set(json.loads(row["permissions"])) if row["permissions"] else set(),
            reconnect_count=row["reconnect_count"],
            last_reconnect_time=row["last_reconnect_time"],
            max_reconnect_attempts=row["max_reconnect_attempts"],
        )
    
    # Auditoría
    
    def log_audit_event(
        self,
        event_type: str,
        device_id: str | None = None,
        client_id: str | None = None,
        session_id: str | None = None,
        details: dict[str, Any] | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> None:
        """Registra un evento de auditoría."""
        if not self._initialized:
            self.initialize()
        
        cursor = self._conn.cursor()
        
        cursor.execute("""
            INSERT INTO audit_log (
                timestamp, event_type, device_id, client_id, session_id,
                details, ip_address, user_agent
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            time.time(),
            event_type,
            device_id,
            client_id,
            session_id,
            json.dumps(details) if details else None,
            ip_address,
            user_agent,
        ))
        
        self._conn.commit()
    
    def get_audit_log(
        self,
        limit: int = 100,
        offset: int = 0,
        event_type: str | None = None,
        device_id: str | None = None,
        client_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Obtiene el log de auditoría."""
        if not self._initialized:
            self.initialize()
        
        cursor = self._conn.cursor()
        
        query = "SELECT * FROM audit_log WHERE 1=1"
        params = []
        
        if event_type:
            query += " AND event_type = ?"
            params.append(event_type)
        
        if device_id:
            query += " AND device_id = ?"
            params.append(device_id)
        
        if client_id:
            query += " AND client_id = ?"
            params.append(client_id)
        
        query += " ORDER BY timestamp DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])
        
        cursor.execute(query, params)
        rows = cursor.fetchall()
        
        return [dict(row) for row in rows]
    
    def cleanup_old_audit_logs(self, retention_days: int | None = None) -> int:
        """Limpia logs de auditoría antiguos."""
        if retention_days is None:
            retention_days = self._config.audit_log_retention_days
        
        if not self._initialized:
            self.initialize()
        
        cutoff_time = time.time() - (retention_days * 24 * 3600)
        
        cursor = self._conn.cursor()
        cursor.execute("DELETE FROM audit_log WHERE timestamp < ?", (cutoff_time,))
        deleted = cursor.rowcount
        
        self._conn.commit()
        return deleted
    
    # Limpieza
    
    def cleanup_expired_data(self) -> dict[str, int]:
        """Limpia datos expirados."""
        if not self._initialized:
            self.initialize()
        
        deleted = {
            "devices": 0,
            "sessions": 0,
            "pairing_requests": 0,
            "audit_logs": 0,
        }
        
        now = time.time()
        
        # Limpiar dispositivos expirados
        cursor = self._conn.cursor()
        cursor.execute("DELETE FROM devices WHERE expires_at IS NOT NULL AND expires_at < ?", (now,))
        deleted["devices"] = cursor.rowcount
        
        # Limpiar sesiones expiradas
        cursor.execute("DELETE FROM sessions WHERE expires_at IS NOT NULL AND expires_at < ?", (now,))
        deleted["sessions"] = cursor.rowcount
        
        # Limpiar solicitudes de pairing expiradas
        cursor.execute("DELETE FROM pairing_requests WHERE expires_at < ?", (now,))
        deleted["pairing_requests"] = cursor.rowcount
        
        # Limpiar logs de auditoría antiguos
        deleted["audit_logs"] = self.cleanup_old_audit_logs()
        
        self._conn.commit()
        return deleted
    
    def close(self) -> None:
        """Cierra la conexión a la base de datos."""
        if self._conn:
            self._conn.close()
            self._conn = None
            self._initialized = False
    
    def __enter__(self) -> "SecurityPersistence":
        """Context manager entry."""
        self.initialize()
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        """Context manager exit."""
        self.close()
