"""Pruebas unitarias para la alineación temporal de la calibración AEC3."""

from scripts.calibrate_aec3 import (
    _correct_delay_for_stream_origins,
    _telemetry_is_continuous,
)
from backend.voice.temporal_diag import TemporalTelemetry
from backend.voice.calibration_store import (
    CalibrationProfile,
    PROFILE_STATE_READY,
    PROFILE_STATE_STRUCTURAL,
)


def test_correct_delay_subtracts_capture_preroll():
    # La captura empezó 100 ms antes que la reproducción.
    assert abs(_correct_delay_for_stream_origins(285.8, 100.0, 100.1) - 185.8) < 1e-9


def test_correct_delay_accounts_for_capture_starting_later():
    # La captura empezó 25 ms después que la reproducción.
    assert abs(_correct_delay_for_stream_origins(180.0, 50.025, 50.0) - 205.0) < 1e-9


def test_telemetry_accepts_normal_callback_jitter():
    snapshot = {
        "counts": {"blocks": 20, "input_overflow": 0, "input_underflow": 0,
                   "output_overflow": 0, "output_underflow": 0,
                   "priming": 0, "other_flags": 0},
        "interval_s": {"max": 0.04, "p99": 0.025},
    }
    assert _telemetry_is_continuous(snapshot, 0.01)


def test_telemetry_rejects_multi_second_callback_gap():
    snapshot = {
        "counts": {"blocks": 20, "input_overflow": 0, "input_underflow": 0,
                   "output_overflow": 0, "output_underflow": 0,
                   "priming": 0, "other_flags": 0},
        "interval_s": {"max": 2.5, "p99": 0.03},
    }
    assert not _telemetry_is_continuous(snapshot, 0.01)


def test_telemetry_rejects_portaudio_overflow():
    snapshot = {
        "counts": {"blocks": 20, "input_overflow": 1, "input_underflow": 0,
                   "output_overflow": 0, "output_underflow": 0,
                   "priming": 0, "other_flags": 0},
        "interval_s": {"max": 0.03, "p99": 0.02},
    }
    assert not _telemetry_is_continuous(snapshot, 0.01)

def test_output_telemetry_uses_dac_timestamp_not_zero_adc_timestamp():
    class TimeInfo:
        currentTime = 100.0
        inputBufferAdcTime = 0.0
        outputBufferDacTime = 100.125

    telemetry = TemporalTelemetry()
    telemetry.record_callback(
        1.0, frames=128, time_info=TimeInfo(),
        buffer_timestamp="output_buffer_dac",
    )
    assert telemetry.snapshot()["pa_buffer_time"]["first"] == 100.125

def _valid_profile(**overrides):
    values = {
        "combination_id": "test-combination",
        "mic_stable_id": "WASAPI|mic",
        "out_stable_id": "MME|speaker",
        "sample_rate": 16000,
        "hostapi_in": "WASAPI",
        "hostapi_out": "MME",
        "aec3_delay_ms": 120.0,
        "total_observed_ms": 120.0,
        "aec3_alignment_delay_ms": 120.0,
        "separation_reliable": True,
        "schema_version": 2,
    }
    values.update(overrides)
    return CalibrationProfile(**values)


def test_legacy_v2_profile_without_alignment_proof_is_not_ready():
    assert _valid_profile().profile_state() == PROFILE_STATE_STRUCTURAL


def test_profile_requires_both_alignment_and_continuity_proofs():
    profile = _valid_profile(
        timestamp_alignment_valid=True,
        callback_continuity_valid=True,
    )
    assert profile.profile_state() == PROFILE_STATE_READY
