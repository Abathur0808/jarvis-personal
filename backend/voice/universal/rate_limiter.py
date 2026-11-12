"""Rate limiting y protección contra abuso para JARVIS.

Implementa límites configurables para prevenir abuso del sistema.
"""

from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any


@dataclass
class RateLimitConfig:
    """Configuración de rate limiting."""
    
    # Límites por tipo de operación
    max_auth_attempts_per_minute: int = 5
    max_pairing_requests_per_hour: int = 10
    max_connections_per_device: int = 3
    max_messages_per_second: int = 100
    max_packet_size_bytes: int = 1024 * 1024  # 1 MB
    max_audio_packets_per_second: int = 50
    max_session_creations_per_minute: int = 10
    max_reconnections_per_minute: int = 5
    
    # Protección contra abuso
    brute_force_threshold: int = 5
    brute_force_window_s: float = 300  # 5 minutos
    flood_threshold: int = 1000
    flood_window_s: float = 60  # 1 minuto
    
    # Límites por origen
    max_connections_per_ip: int = 10
    max_sessions_per_ip: int = 5
    
    # Límites globales
    max_total_connections: int = 100
    max_total_sessions: int = 50


@dataclass
class RateLimitResult:
    """Resultado de verificación de rate limit."""
    allowed: bool
    remaining: int
    reset_time: float
    reason: str | None = None


class RateLimiter:
    """Rate limiter para proteger contra abuso."""
    
    def __init__(self, config: RateLimitConfig | None = None) -> None:
        self._config = config or RateLimitConfig()
        self._attempts: dict[str, list[float]] = defaultdict(list)
        self._connections: dict[str, list[float]] = defaultdict(list)
        self._sessions: dict[str, list[float]] = defaultdict(list)
        self._messages: dict[str, list[float]] = defaultdict(list)
        self._audio_packets: dict[str, list[float]] = defaultdict(list)
        self._brute_force: dict[str, list[float]] = defaultdict(list)
        self._flood: dict[str, list[float]] = defaultdict(list)
    
    def check_auth_attempt(self, client_id: str) -> RateLimitResult:
        """Verifica rate limit para intentos de autenticación."""
        return self._check_rate_limit(
            key=f"auth:{client_id}",
            limit=self._config.max_auth_attempts_per_minute,
            window_s=60.0,
            operation="auth_attempt"
        )
    
    def check_pairing_request(self, client_id: str) -> RateLimitResult:
        """Verifica rate limit para solicitudes de pairing."""
        return self._check_rate_limit(
            key=f"pairing:{client_id}",
            limit=self._config.max_pairing_requests_per_hour,
            window_s=3600.0,
            operation="pairing_request"
        )
    
    def check_connection(self, client_id: str) -> RateLimitResult:
        """Verifica rate limit para conexiones."""
        return self._check_rate_limit(
            key=f"connection:{client_id}",
            limit=self._config.max_reconnections_per_minute,
            window_s=60.0,
            operation="connection"
        )
    
    def check_message(self, client_id: str) -> RateLimitResult:
        """Verifica rate limit para mensajes."""
        return self._check_rate_limit(
            key=f"message:{client_id}",
            limit=self._config.max_messages_per_second,
            window_s=1.0,
            operation="message"
        )
    
    def check_audio_packet(self, client_id: str) -> RateLimitResult:
        """Verifica rate limit para paquetes de audio."""
        return self._check_rate_limit(
            key=f"audio:{client_id}",
            limit=self._config.max_audio_packets_per_second,
            window_s=1.0,
            operation="audio_packet"
        )
    
    def check_session_creation(self, client_id: str) -> RateLimitResult:
        """Verifica rate limit para creación de sesiones."""
        return self._check_rate_limit(
            key=f"session:{client_id}",
            limit=self._config.max_session_creations_per_minute,
            window_s=60.0,
            operation="session_creation"
        )
    
    def check_brute_force(self, client_id: str) -> RateLimitResult:
        """Verifica protección contra fuerza bruta."""
        now = time.time()
        window_start = now - self._config.brute_force_window_s
        
        # Limpiar intentos antiguos
        self._brute_force[client_id] = [
            t for t in self._brute_force[client_id] if t > window_start
        ]
        
        # Verificar umbral
        if len(self._brute_force[client_id]) >= self._config.brute_force_threshold:
            return RateLimitResult(
                allowed=False,
                remaining=0,
                reset_time=window_start + self._config.brute_force_window_s,
                reason="Brute force detected"
            )
        
        # Registrar intento
        self._brute_force[client_id].append(now)
        
        return RateLimitResult(
            allowed=True,
            remaining=self._config.brute_force_threshold - len(self._brute_force[client_id]),
            reset_time=window_start + self._config.brute_force_window_s
        )
    
    def check_flood(self, client_id: str) -> RateLimitResult:
        """Verifica protección contra flood."""
        now = time.time()
        window_start = now - self._config.flood_window_s
        
        # Limpiar intentos antiguos
        self._flood[client_id] = [
            t for t in self._flood[client_id] if t > window_start
        ]
        
        # Verificar umbral
        if len(self._flood[client_id]) >= self._config.flood_threshold:
            return RateLimitResult(
                allowed=False,
                remaining=0,
                reset_time=window_start + self._config.flood_window_s,
                reason="Flood detected"
            )
        
        # Registrar intento
        self._flood[client_id].append(now)
        
        return RateLimitResult(
            allowed=True,
            remaining=self._config.flood_threshold - len(self._flood[client_id]),
            reset_time=window_start + self._config.flood_window_s
        )
    
    def check_packet_size(self, size_bytes: int) -> RateLimitResult:
        """Verifica tamaño de paquete."""
        if size_bytes > self._config.max_packet_size_bytes:
            return RateLimitResult(
                allowed=False,
                remaining=0,
                reset_time=time.time(),
                reason="Packet too large"
            )
        
        return RateLimitResult(
            allowed=True,
            remaining=self._config.max_packet_size_bytes - size_bytes,
            reset_time=time.time()
        )
    
    def check_global_connections(self, current_count: int) -> RateLimitResult:
        """Verifica límite global de conexiones."""
        if current_count >= self._config.max_total_connections:
            return RateLimitResult(
                allowed=False,
                remaining=0,
                reset_time=time.time(),
                reason="Global connection limit reached"
            )
        
        return RateLimitResult(
            allowed=True,
            remaining=self._config.max_total_connections - current_count,
            reset_time=time.time()
        )
    
    def check_global_sessions(self, current_count: int) -> RateLimitResult:
        """Verifica límite global de sesiones."""
        if current_count >= self._config.max_total_sessions:
            return RateLimitResult(
                allowed=False,
                remaining=0,
                reset_time=time.time(),
                reason="Global session limit reached"
            )
        
        return RateLimitResult(
            allowed=True,
            remaining=self._config.max_total_sessions - current_count,
            reset_time=time.time()
        )
    
    def _check_rate_limit(
        self, 
        key: str, 
        limit: int, 
        window_s: float, 
        operation: str
    ) -> RateLimitResult:
        """Verifica rate limit genérico."""
        now = time.time()
        window_start = now - window_s
        
        # Limpiar intentos antiguos
        self._attempts[key] = [
            t for t in self._attempts[key] if t > window_start
        ]
        
        # Verificar límite
        if len(self._attempts[key]) >= limit:
            return RateLimitResult(
                allowed=False,
                remaining=0,
                reset_time=window_start + window_s,
                reason=f"Rate limit exceeded for {operation}"
            )
        
        # Registrar intento
        self._attempts[key].append(now)
        
        return RateLimitResult(
            allowed=True,
            remaining=limit - len(self._attempts[key]),
            reset_time=window_start + window_s
        )
    
    def reset_client(self, client_id: str) -> None:
        """Resetea todos los límites para un cliente."""
        keys_to_remove = [
            k for k in self._attempts.keys() if k.endswith(f":{client_id}")
        ]
        for key in keys_to_remove:
            del self._attempts[key]
        
        # Limpiar otras estructuras
        for store in [self._connections, self._sessions, self._messages, 
                     self._audio_packets, self._brute_force, self._flood]:
            if client_id in store:
                del store[client_id]
    
    def get_stats(self) -> dict[str, Any]:
        """Obtiene estadísticas del rate limiter."""
        return {
            "total_attempts": sum(len(v) for v in self._attempts.values()),
            "total_connections": sum(len(v) for v in self._connections.values()),
            "total_sessions": sum(len(v) for v in self._sessions.values()),
            "total_messages": sum(len(v) for v in self._messages.values()),
            "total_audio_packets": sum(len(v) for v in self._audio_packets.values()),
            "brute_force_attempts": sum(len(v) for v in self._brute_force.values()),
            "flood_attempts": sum(len(v) for v in self._flood.values()),
        }
