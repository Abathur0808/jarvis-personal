"""Audio de referencia independiente de marca/SO, sin tocar los equipos.

El análisis de energía es diagnóstico; nunca autentica una voz.
"""
from __future__ import annotations

import numpy as np
import pytest

from backend.voice.speaker.portable_audio import (
    analyze_voice_signal, focus_active_region,
)


def test_portable_voice_signal_does_not_require_loud_usb_microphone():
    sr = 16000
    t = np.arange(2 * sr) / sr
    quiet_voice = (0.009 * np.sin(2 * np.pi * 210 * t)).astype(np.float32)
    audio = np.concatenate([np.zeros(sr, dtype=np.float32),
                            quiet_voice,
                            np.zeros(2 * sr, dtype=np.float32)])
    report = analyze_voice_signal(audio, sr).to_dict()
    assert report["seconds"] == pytest.approx(5, abs=0.002)
    assert report["active_seconds"] >= 1.8
    assert report["peak"] > 0.003
    focused = focus_active_region(audio, sr)
    assert focused is not None
    assert 2 * sr <= focused.size < 3 * sr
    # La onda se conserva: no ganancia artificial ni cambios de timbre.
    assert focused.dtype == np.float32


def test_constant_device_noise_is_not_confused_with_energy_activity():
    sample = np.full(5 * 16000, 0.004, dtype=np.float32)
    report = analyze_voice_signal(sample).to_dict()
    assert report["active_fraction"] == 0.0
    assert focus_active_region(sample) is None


def test_finite_and_physical_pcm_checks_are_generic():
    for bad in (
        np.array([np.nan], dtype=np.float32),
        np.array([1.3], dtype=np.float32),
        np.array([], dtype=np.float32),
    ):
        with pytest.raises(ValueError):
            analyze_voice_signal(bad)
    with pytest.raises(ValueError):
        focus_active_region(np.array([1.3], dtype=np.float32))


def test_focus_is_diagnostic_not_a_speaker_authenticator():
    # PCM puede ser de cualquier fuente acústica (incluido televisor);
    # el helper no devuelve is_verified, speaker_id ni un resultado PASS.
    report = analyze_voice_signal(np.ones(16000, dtype=np.float32) * .01)
    assert "is_verified" not in report.to_dict()
    assert "speaker_id" not in report.to_dict()
