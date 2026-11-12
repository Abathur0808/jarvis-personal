"""Pruebas de permisos y clasificación de riesgo."""

from __future__ import annotations

from backend.users.permissions import (
    RiskLevel,
    allowed_for_profile,
    requires_approval,
)


def test_risk_levels():
    assert not requires_approval(RiskLevel.LOW)
    assert not requires_approval(RiskLevel.MEDIUM)
    assert requires_approval(RiskLevel.HIGH)
    assert requires_approval(RiskLevel.CRITICAL)


def test_profile_permissions():
    assert allowed_for_profile(RiskLevel.LOW, "restricted")
    assert not allowed_for_profile(RiskLevel.MEDIUM, "restricted")
    assert allowed_for_profile(RiskLevel.MEDIUM, "standard")
    assert not allowed_for_profile(RiskLevel.HIGH, "standard")
    assert allowed_for_profile(RiskLevel.CRITICAL, "admin")
