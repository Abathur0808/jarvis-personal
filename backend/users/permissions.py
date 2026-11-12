"""Clasificación de riesgo y permisos de acciones.

Inspirado en dodaios/safety/risk_tier.py (Apache-2.0), reescrito de
forma mínima para la Fase 1. La Fase 4 lo conectará al ejecutor de
herramientas.
"""

from __future__ import annotations

from enum import Enum


class RiskLevel(str, Enum):
    LOW = "low"            # consultar info del sistema, hora, estado
    MEDIUM = "medium"      # abrir apps, acciones reversibles
    HIGH = "high"          # modificar archivos, configuraciones
    CRITICAL = "critical"  # eliminar datos, compras, acciones irreversibles


# Qué niveles exige aprobación explícita del usuario
APPROVAL_REQUIRED = {RiskLevel.HIGH, RiskLevel.CRITICAL}


def requires_approval(level: RiskLevel) -> bool:
    return level in APPROVAL_REQUIRED


def allowed_for_profile(level: RiskLevel, permissions: str) -> bool:
    """Decide si un perfil puede ejecutar una acción de cierto riesgo.

    - restricted: solo LOW.
    - standard: hasta MEDIUM.
    - admin: todos los niveles (HIGH/CRITICAL aún piden aprobación).
    """
    order = [RiskLevel.LOW, RiskLevel.MEDIUM, RiskLevel.HIGH, RiskLevel.CRITICAL]
    level_idx = order.index(level)
    max_by_profile = {
        "restricted": 0,
        "standard": 1,
        "admin": 3,
    }.get(permissions, 0)
    return level_idx <= max_by_profile
