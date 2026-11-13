"""Pruebas unitarias para la alineación temporal de la calibración AEC3."""

import numpy as np

from scripts.calibrate_aec3 import (
    _align_capture_to_output_start,
    _telemetry_is_continuous,
    make_sweep,
)
from backend.voice.xcorrelate import estimate_delay
from backend.voice.temporal_diag import TemporalTelemetry
from backend.voice.calibration_store import (
    CalibrationProfile,
    PROFILE_STATE_READY,
    PROFILE_STATE_STRUCTURAL,
)


def test_capture_is_cropped_to_dac_start_before_cross_correlation():
    sr = 16000
    ref = make_sweep(0.5, sr)
    pre_roll = int(0.125 * sr)
    acoustic_delay = int(0.025 * sr)
    captured = np.zeros(pre_roll + acoustic_delay + ref.size + sr // 4, dtype=np.float32)
    captured[pre_roll + acoustic_delay:pre_roll + acoustic_delay + ref.size] = ref
    aligned = _align_capture_to_output_start(captured, 10.0, 10.125, sr)
    assert aligned is not None
    aligned_capture, offset_samples = aligned
    assert offset_samples == pre_roll
    result = estimate_delay(ref, aligned_capture, sr, max_lag_s=0.1)
    assert abs(result["delay_ms"] - 25.0) <= 1.0

def test_capture_alignment_rejects_output_timestamp_before_capture():
    captured = np.zeros(16000, dtype=np.float32)
    assert _align_capture_to_output_start(captured, 10.1, 10.0, 16000) is None

def test_capture_alignment_rejects_offset_beyond_captured_audio():
    captured = np.zeros(16000, dtype=np.float32)
    assert _align_capture_to_output_start(captured, 10.0, 11.1, 16000) is None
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
