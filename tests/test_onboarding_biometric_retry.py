"""Reintentar ECAPA con cinco muestras existentes sin repetir la captura.

Prueba sin GPU, red ni micrófono real.
"""
from __future__ import annotations

import numpy as np
import pytest

from backend.voice.onboarding.manager import OnboardingManager
from backend.voice.onboarding.state import OnboardingStateManager, OnboardingStep


class SometimesFailsVerifier:
    def __init__(self) -> None:
        self.attempts = 0
        self.samples_seen: list[int] = []

    def register_speaker(self, *, speaker_id, audio_samples, sample_rate):
        self.attempts += 1
        self.samples_seen.append(len(audio_samples))
        if self.attempts == 1:
            raise RuntimeError("SpeechBrain cannot load model")
        return type("Embedding", (), {"sample_count": len(audio_samples)})()


@pytest.mark.asyncio
async def test_failed_enrollment_can_retry_five_samples_without_recording_again(tmp_path, monkeypatch):
    state = OnboardingStateManager(tmp_path / "onboarding.json")
    state.set_user_info("Diego", "default")
    verifier = SometimesFailsVerifier()
    manager = OnboardingManager(
        state_manager=state,
        speaker_verifier=verifier,
        speaker_profile_manager=type("Profiles", (), {
            "create_profile": lambda self, **kw: None
        })(),
        audio_manager=object(),
    )
    captures: list[float] = []

    async def speak(_text: str):
        return True

    async def capture(*, duration: float, sample_rate: int):
        captures.append(duration)
        return np.full(sample_rate, 0.004, dtype=np.float32)

    monkeypatch.setattr(manager, "_speak", speak)
    monkeypatch.setattr(manager, "_capture_audio_sample", capture)

    await manager._run_biometric_training_step()
    assert len(captures) == 5
    assert verifier.attempts == 1
    assert "biometric_training_last_error" in manager.state.test_results
    assert manager.get_status()["training_progress"]["retry_samples_available"]
    assert OnboardingStep.BIOMETRIC_TRAINING in manager.state.failed_steps

    await manager._run_biometric_training_step()
    assert len(captures) == 5  # NO vuelve a grabar
    assert verifier.attempts == 2
    assert verifier.samples_seen == [5, 5]
    assert not manager.get_status()["training_progress"]["retry_samples_available"]
    assert OnboardingStep.BIOMETRIC_TRAINING in manager.state.completed_steps
    assert manager.state.user_name == "Diego"
    assert manager.state.primary_speaker_id == "speaker_default"


@pytest.mark.asyncio
async def test_reset_does_not_persist_biometric_pcm(tmp_path):
    state_path = tmp_path / "onboarding.json"
    state = OnboardingStateManager(state_path)
    state.set_user_info("Diego", "default")
    manager = OnboardingManager(state_manager=state)
    manager._pending_biometric_samples = (
        "default", [np.full(16000, 0.01, dtype=np.float32)]
    )

    assert manager.get_status()["training_progress"]["retry_samples_available"]
    assert b"0.01" not in state_path.read_bytes()
    manager.reset_onboarding()
    assert manager._pending_biometric_samples is None


@pytest.mark.asyncio
async def test_ecapa_model_load_fails_before_five_recordings(tmp_path, monkeypatch):
    state = OnboardingStateManager(tmp_path / "onboarding.json")
    state.set_user_info("Diego", "default")

    class BrokenModel:
        def _load_model(self):
            raise RuntimeError("SpeechBrain incompatible with runtime")

    manager = OnboardingManager(
        state_manager=state, speaker_verifier=BrokenModel(), audio_manager=object(),
    )
    captures = []

    async def speak(_text):
        return True

    async def capture(**kwargs):
        captures.append(kwargs)
        return np.ones(16000, dtype=np.float32)

    monkeypatch.setattr(manager, "_speak", speak)
    monkeypatch.setattr(manager, "_capture_audio_sample", capture)

    await manager._run_biometric_training_step()
    assert captures == []
    assert manager.state.user_name == "Diego"
    assert manager.get_status()["training_progress"]["phase"] == "error"
    assert "SpeechBrain incompatible" in manager.get_status()["last_error"]
    assert OnboardingStep.BIOMETRIC_TRAINING in manager.state.failed_steps
