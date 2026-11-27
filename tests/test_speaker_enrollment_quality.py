"""Regresión del umbral de enrolamiento de voz.

Las pruebas sustituyen ECAPA-TDNN y la escritura de perfiles; no abren
micrófono, no reproducen sonido ni cargan pesos de SpeechBrain.
"""
from __future__ import annotations

import numpy as np
import pytest

from backend.voice.speaker.verification import SpeakerVerifier


def _fake_verifier() -> SpeakerVerifier:
    verifier = SpeakerVerifier.__new__(SpeakerVerifier)
    verifier._embeddings = {}
    verifier.extract_embedding = lambda audio, sample_rate=16000: np.array(
        [0.6, 0.8], dtype=np.float32
    )
    verifier._save_embeddings = lambda: None
    return verifier


def test_normal_speech_pcm_can_register_without_extreme_loudness():
    verifier = _fake_verifier()
    # Voz real de ~0.01 RMS: el antiguo filtro 0.3 la rechazaba.
    samples = [
        np.tile(np.array([0.012, -0.012], dtype=np.float32), 16000)
        for _ in range(3)
    ]
    enrolled = verifier.register_speaker("speaker_default", samples, sample_rate=16000)
    assert enrolled.sample_count == 3
    assert enrolled.speaker_id == "speaker_default"
    assert verifier.get_speaker_info("speaker_default")["sample_count"] == 3


def test_quiet_but_valid_recording_matches_onboarding_input_limits():
    verifier = _fake_verifier()
    # 0.003 RMS supera el mínimo de captura del onboarding.
    quiet = np.tile(np.array([0.003, -0.003], dtype=np.float32), 16000)
    enrolled = verifier.register_speaker("speaker_default", [quiet])
    assert enrolled.sample_count == 1


def test_silence_does_not_create_biometric_identity():
    verifier = _fake_verifier()
    with pytest.raises(ValueError, match="No valid audio samples after quality check") as exc:
        verifier.register_speaker("speaker_default", [np.zeros(16000, dtype=np.float32)])
    assert "rms_0.0000" in str(exc.value)
    assert "speaker_default" not in verifier._embeddings


def test_low_quality_samples_skipped_while_valid_sample_survives():
    verifier = _fake_verifier()
    valid = np.tile(np.array([0.009, -0.009], dtype=np.float32), 16000)
    short = valid[:500]
    nonfinite = np.full(16000, np.nan, dtype=np.float32)
    clipped = np.full(16000, 1.2, dtype=np.float32)
    enrolled = verifier.register_speaker(
        "speaker_default", [short, nonfinite, clipped, valid]
    )
    assert enrolled.sample_count == 1


def test_rejected_enrollment_preserves_an_existing_profile():
    verifier = _fake_verifier()
    good = np.tile(np.array([0.008, -0.008], dtype=np.float32), 16000)
    prior = verifier.register_speaker("speaker_default", [good])
    with pytest.raises(ValueError):
        verifier.register_speaker(
            "speaker_default", [np.zeros(16000, dtype=np.float32)]
        )
    assert verifier._embeddings["speaker_default"] is prior
