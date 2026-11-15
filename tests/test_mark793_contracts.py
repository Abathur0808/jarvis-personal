"""Tests MARK 7.9.3 — Corrección del contrato temporal AEC3.

Verifica:
- stream_delay_ms es int (no float) para AudioProcessor.
- stream_delay_ms=None omite el argumento.
- Valores inválidos son rechazados.
- far_delay_ms (antes stream_delay_ms) es el retardo de FarEndBuffer.
- Los setters solo modifican su respectivo retardo.
- Perfiles sin medición real de stream_delay_ms no reciben estimaciones.
"""

from __future__ import annotations

import pytest

from backend.voice.full_duplex import (
    AEC3Engine,
    FullDuplexConfig,
    FullDuplexEngine,
    _AEC3_AVAILABLE,
)
from backend.voice.calibration_store import (
    CalibrationProfile,
    PROFILE_STATE_PENDING,
    PROFILE_STATE_READY,
    PROFILE_STATE_STRUCTURAL,
)

pytestmark = pytest.mark.skipif(not _AEC3_AVAILABLE, reason="pywebrtc_audio no disponible")


# ---------------------------------------------------------------------------
# FASE 4.1 — Construcción real de AudioProcessor
# ---------------------------------------------------------------------------


def test_aec3_engine_constructs_with_real_audioprocessor():
    """AEC3Engine construye AudioProcessor real con pywebrtc_audio."""
    eng = AEC3Engine(16000, delay_ms=40.0)
    assert eng._ap is not None
    assert eng.far_delay_ms == pytest.approx(40.0)


def test_aec3_engine_stream_delay_ms_none_omits_argument():
    """stream_delay_ms=None no pasa el argumento a AudioProcessor."""
    eng = AEC3Engine(16000, delay_ms=40.0, stream_delay_ms=None)
    # _ap_stream_delay_ms debe ser None
    assert eng._ap_stream_delay_ms is None
    # AudioProcessor usa su default (0)
    assert eng._ap.stream_delay_ms == 0


def test_aec3_engine_stream_delay_ms_valid_int():
    """stream_delay_ms=50 (int) llega correctamente a AudioProcessor."""
    eng = AEC3Engine(16000, delay_ms=40.0, stream_delay_ms=50)
    assert eng._ap_stream_delay_ms == 50
    assert eng._ap.stream_delay_ms == 50


def test_aec3_engine_stream_delay_ms_rejects_float():
    """stream_delay_ms=50.7 (float) es rechazado."""
    with pytest.raises(ValueError, match="stream_delay_ms debe ser int"):
        AEC3Engine(16000, delay_ms=40.0, stream_delay_ms=50.7)


def test_aec3_engine_stream_delay_ms_rejects_negative():
    """stream_delay_ms=-10 es rechazado."""
    with pytest.raises(ValueError, match="no puede ser negativo"):
        AEC3Engine(16000, delay_ms=40.0, stream_delay_ms=-10)


def test_aec3_engine_stream_delay_ms_rejects_bool():
    """stream_delay_ms=True es rechazado (bool no es int válido)."""
    with pytest.raises(ValueError, match="stream_delay_ms debe ser int"):
        AEC3Engine(16000, delay_ms=40.0, stream_delay_ms=True)


def test_aec3_engine_stream_delay_ms_zero_is_valid():
    """stream_delay_ms=0 es válido (WebRTC auto)."""
    eng = AEC3Engine(16000, delay_ms=40.0, stream_delay_ms=0)
    assert eng._ap_stream_delay_ms == 0
    assert eng._ap.stream_delay_ms == 0


# ---------------------------------------------------------------------------
# FASE 4.2 — Separación de retardos
# ---------------------------------------------------------------------------


def test_far_delay_ms_does_not_affect_stream_delay_ms():
    """Cambiar far_delay_ms no modifica stream_delay_ms de AudioProcessor."""
    eng = AEC3Engine(16000, delay_ms=40.0, stream_delay_ms=50)
    ap_before = eng._ap
    ap_stream_before = eng._ap.stream_delay_ms

    eng.set_delay_ms(90.0)  # Cambia far_delay_ms

    # far_delay_ms cambió
    assert eng.far_delay_ms == pytest.approx(90.0)
    # stream_delay_ms de AudioProcessor NO cambió
    assert eng._ap.stream_delay_ms == ap_stream_before
    # El objeto AudioProcessor es el mismo (no se recreó)
    assert eng._ap is ap_before


def test_set_delay_ms_only_affects_far_delay():
    """set_delay_ms solo modifica far_delay_ms, no stream_delay_ms."""
    eng = AEC3Engine(16000, delay_ms=40.0, stream_delay_ms=50)
    eng.set_delay_ms(100.0)
    assert eng.far_delay_ms == pytest.approx(100.0)
    assert eng._ap_stream_delay_ms == 50  # Sin cambios
    assert eng._ap.stream_delay_ms == 50


def test_full_duplex_set_aec_delay_ms_only_affects_far():
    """FullDuplexEngine.set_aec_delay_ms solo afecta far_delay_ms."""
    fd = FullDuplexEngine(
        FullDuplexConfig(aec_delay_ms=40.0, stream_delay_ms=50)
    )
    fd.set_aec_delay_ms(75.0)
    assert fd.config.aec_delay_ms == pytest.approx(75.0)
    assert fd.aec.far_delay_ms == pytest.approx(75.0)
    # stream_delay_ms no cambia (es inmutable tras construcción)
    assert fd.aec._ap_stream_delay_ms == 50
    assert fd.aec._ap.stream_delay_ms == 50


# ---------------------------------------------------------------------------
# FASE 4.3 — Validación de stream_delay_ms
# ---------------------------------------------------------------------------


def test_validate_stream_delay_ms_none():
    """_validate_stream_delay_ms(None) devuelve None."""
    assert AEC3Engine._validate_stream_delay_ms(None) is None


def test_validate_stream_delay_ms_valid_int():
    """_validate_stream_delay_ms(50) devuelve 50."""
    assert AEC3Engine._validate_stream_delay_ms(50) == 50


def test_validate_stream_delay_ms_zero():
    """_validate_stream_delay_ms(0) devuelve 0."""
    assert AEC3Engine._validate_stream_delay_ms(0) == 0


def test_validate_stream_delay_ms_rejects_float():
    """_validate_stream_delay_ms(50.7) lanza ValueError."""
    with pytest.raises(ValueError, match="debe ser int"):
        AEC3Engine._validate_stream_delay_ms(50.7)


def test_validate_stream_delay_ms_rejects_negative():
    """_validate_stream_delay_ms(-1) lanza ValueError."""
    with pytest.raises(ValueError, match="no puede ser negativo"):
        AEC3Engine._validate_stream_delay_ms(-1)


def test_validate_stream_delay_ms_rejects_bool():
    """_validate_stream_delay_ms(True) lanza ValueError."""
    with pytest.raises(ValueError, match="debe ser int"):
        AEC3Engine._validate_stream_delay_ms(True)


# ---------------------------------------------------------------------------
# FASE 4.4 — Perfiles de calibración
# ---------------------------------------------------------------------------


def test_calibration_profile_stream_delay_ms_int():
    """CalibrationProfile acepta stream_delay_ms como int."""
    p = CalibrationProfile(
        combination_id="test",
        mic_stable_id="mic",
        out_stable_id="out",
        sample_rate=16000,
        hostapi_in="WASAPI",
        hostapi_out="WASAPI",
        aec3_delay_ms=100.0,
        stream_delay_ms=50,  # int
        schema_version=2,
    )
    assert p.stream_delay_ms == 50
    assert p.validate() == []


def test_calibration_profile_stream_delay_ms_rejects_float():
    """CalibrationProfile rechaza stream_delay_ms como float."""
    p = CalibrationProfile(
        combination_id="test",
        mic_stable_id="mic",
        out_stable_id="out",
        sample_rate=16000,
        hostapi_in="WASAPI",
        hostapi_out="WASAPI",
        aec3_delay_ms=100.0,
        stream_delay_ms=50.7,  # float, debe ser rechazado
        schema_version=2,
    )
    errors = p.validate()
    assert any("stream_delay_ms" in e for e in errors)


def test_calibration_profile_stream_delay_ms_none_is_valid():
    """CalibrationProfile acepta stream_delay_ms=None."""
    p = CalibrationProfile(
        combination_id="test",
        mic_stable_id="mic",
        out_stable_id="out",
        sample_rate=16000,
        hostapi_in="WASAPI",
        hostapi_out="WASAPI",
        aec3_delay_ms=100.0,
        stream_delay_ms=None,
        schema_version=2,
    )
    assert p.stream_delay_ms is None
    assert p.validate() == []


def test_calibration_profile_stream_delay_ms_negative_rejected():
    """CalibrationProfile rechaza stream_delay_ms negativo."""
    p = CalibrationProfile(
        combination_id="test",
        mic_stable_id="mic",
        out_stable_id="out",
        sample_rate=16000,
        hostapi_in="WASAPI",
        hostapi_out="WASAPI",
        aec3_delay_ms=100.0,
        stream_delay_ms=-10,
        schema_version=2,
    )
    errors = p.validate()
    assert any("stream_delay_ms" in e for e in errors)


def test_calibration_profile_from_dict_stream_delay_ms_int():
    """from_dict convierte stream_delay_ms a int si es válido."""
    data = {
        "combination_id": "test",
        "mic_stable_id": "mic",
        "out_stable_id": "out",
        "sample_rate": 16000,
        "hostapi_in": "WASAPI",
        "hostapi_out": "WASAPI",
        "aec3_delay_ms": 100.0,
        "stream_delay_ms": 50,
        "schema_version": 2,
    }
    p = CalibrationProfile.from_dict(data)
    assert p.stream_delay_ms == 50


def test_calibration_profile_from_dict_stream_delay_ms_float_becomes_none():
    """from_dict convierte stream_delay_ms float a None (inválido)."""
    data = {
        "combination_id": "test",
        "mic_stable_id": "mic",
        "out_stable_id": "out",
        "sample_rate": 16000,
        "hostapi_in": "WASAPI",
        "hostapi_out": "WASAPI",
        "aec3_delay_ms": 100.0,
        "stream_delay_ms": 50.7,  # float -> None
        "schema_version": 2,
    }
    p = CalibrationProfile.from_dict(data)
    assert p.stream_delay_ms is None


# ---------------------------------------------------------------------------
# FASE 4.5 — Estados de perfil
# ---------------------------------------------------------------------------


def test_profile_state_ready_requires_separation_reliable():
    """El estado ready exige separación fiable y evidencia temporal completa."""
    p = CalibrationProfile(
        combination_id="test",
        mic_stable_id="mic",
        out_stable_id="out",
        sample_rate=16000,
        hostapi_in="WASAPI",
        hostapi_out="WASAPI",
        aec3_delay_ms=100.0,
        total_observed_ms=100.0,
        aec3_alignment_delay_ms=100.0,
        stream_delay_ms=None,  # None es válido
        separation_reliable=True,
        timestamp_alignment_valid=True,
        callback_continuity_valid=True,
        schema_version=2,
    )
    assert p.profile_state() == PROFILE_STATE_READY


def test_profile_state_structural_without_separation():
    """profile_state() == 'structural' si separation_reliable=False."""
    p = CalibrationProfile(
        combination_id="test",
        mic_stable_id="mic",
        out_stable_id="out",
        sample_rate=16000,
        hostapi_in="WASAPI",
        hostapi_out="WASAPI",
        aec3_delay_ms=100.0,
        total_observed_ms=100.0,
        aec3_alignment_delay_ms=100.0,
        stream_delay_ms=None,
        separation_reliable=False,
        schema_version=2,
    )
    assert p.profile_state() == PROFILE_STATE_STRUCTURAL


def test_profile_state_pending_for_v1():
    """profile_state() == 'pending' para schema_version=1."""
    p = CalibrationProfile(
        combination_id="test",
        mic_stable_id="mic",
        out_stable_id="out",
        sample_rate=16000,
        hostapi_in="WASAPI",
        hostapi_out="WASAPI",
        aec3_delay_ms=100.0,
        schema_version=1,  # antiguo
    )
    assert p.profile_state() == PROFILE_STATE_PENDING


# ---------------------------------------------------------------------------
# FASE 4.6 — Compatibilidad con perfiles históricos
# ---------------------------------------------------------------------------


def test_historical_profile_19b978c69535cc31_unchanged():
    """El perfil histórico no se modifica y queda en pending."""
    # Simular carga del perfil histórico (schema_version=1 implícito)
    data = {
        "combination_id": "19b978c69535cc31",
        "mic_stable_id": "WASAPI|AVerMedia AM310",
        "out_stable_id": "WASAPI|Realtek Speaker",
        "sample_rate": 16000,
        "hostapi_in": "WASAPI",
        "hostapi_out": "WASAPI",
        "aec3_delay_ms": 289.5,
        "confidence": 0.897,
        "valid": True,
        # Sin campos nuevos -> schema_version=1
    }
    p = CalibrationProfile.from_dict(data)
    assert p.schema_version == 1
    assert p.stream_delay_ms is None
    assert p.separation_reliable is False
    assert p.profile_state() == PROFILE_STATE_PENDING
    # aec3_delay_ms se mantiene (no se pierde información histórica)
    assert p.aec3_delay_ms == 289.5
