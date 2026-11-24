"""Regression: resistencia 2/2 sin falsos positivos y Fish sin sustituciones.

Sin micrófono real, API externa, PyTorch GPU ni grabaciones persistidas.
"""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from backend.voice.manager import VoiceManager
from backend.voice.onboarding.manager import OnboardingManager
from backend.voice.onboarding.state import OnboardingStateManager, OnboardingStep
from backend.voice.tts.base import TTSError


class Verifier:
    def __init__(self, matches):
        self.matches = iter(matches)

    def verify_speaker(self, audio, sample_rate=16000):
        yes = next(self.matches)
        return SimpleNamespace(
            is_verified=yes,
            confidence=1.0 if yes else 0.65,
            speaker_id="speaker_default" if yes else None,
            best_match_id="speaker_default",
            best_match_score=0.77 if yes else 0.325,
            threshold=0.5,
        )


@pytest.mark.asyncio
async def test_resistance_rejects_missing_one_of_two_samples(tmp_path, monkeypatch):
    state = OnboardingStateManager(tmp_path / "onboarding_state.json")
    state.set_user_info("Diego", "default")
    state.set_primary_speaker("speaker_default")
    manager = OnboardingManager(
        state_manager=state, audio_manager=object(),
        speaker_verifier=Verifier([True]),
    )
    spoken = []
    recordings = 0

    async def speak(text):
        spoken.append(text)
        return True

    async def capture(**kwargs):
        nonlocal recordings
        recordings += 1
        if recordings == 2:
            manager._last_capture_info = {"error": "invalid_signal", "rms": 0.0}
            return None
        return np.full(16000, 0.03, dtype=np.float32)

    monkeypatch.setattr(manager, "_speak", speak)
    monkeypatch.setattr(manager, "_capture_audio_sample", capture)
    await manager._run_resistance_tests_step()
    assert manager.state.user_name == "Diego"
    assert manager.state.primary_speaker_id == "speaker_default"
    assert OnboardingStep.RESISTANCE_TESTS in state.state.failed_steps
    results = state.state.test_results["resistance_tests"]
    assert results["sample_1"]["is_verified"]
    assert results["sample_2"]["reason"] == "invalid_signal"


@pytest.mark.asyncio
async def test_resistance_passes_only_both_matches(tmp_path, monkeypatch):
    state = OnboardingStateManager(tmp_path / "onboarding_state.json")
    state.set_user_info("Diego", "default")
    state.set_primary_speaker("speaker_default")
    manager = OnboardingManager(
        state_manager=state, audio_manager=object(),
        speaker_verifier=Verifier([True, True]),
    )

    async def speak(text):
        return True

    async def capture(**kwargs):
        return np.full(16000, 0.03, dtype=np.float32)

    monkeypatch.setattr(manager, "_speak", speak)
    monkeypatch.setattr(manager, "_capture_audio_sample", capture)
    await manager._run_resistance_tests_step()
    assert OnboardingStep.RESISTANCE_TESTS in state.state.completed_steps
    assert len(manager.get_status()["resistance_results"]) == 2


@pytest.mark.asyncio
async def test_resistance_does_not_record_if_fish_voice_fails(tmp_path, monkeypatch):
    state = OnboardingStateManager(tmp_path / "onboarding_state.json")
    state.set_user_info("Diego", "default")
    state.set_primary_speaker("speaker_default")
    manager = OnboardingManager(
        state_manager=state, audio_manager=object(),
        speaker_verifier=Verifier([]),
    )

    async def speak(text):
        manager._show_error("Fish Audio indisponible")
        return False

    async def capture(**kwargs):
        raise AssertionError("No grabar cuando Fish no habló")

    monkeypatch.setattr(manager, "_speak", speak)
    monkeypatch.setattr(manager, "_capture_audio_sample", capture)
    await manager._run_resistance_tests_step()
    assert OnboardingStep.RESISTANCE_TESTS in state.state.failed_steps
    assert state.state.primary_speaker_id == "speaker_default"


@pytest.mark.asyncio
async def test_onboarding_chooses_fish_strict_not_fallback(tmp_path):
    state = OnboardingStateManager(tmp_path / "onboarding_state.json")
    used = []

    class DummyVoice:
        config = SimpleNamespace(tts_provider="fish")
        _last_error = "fish HTTP 429"

        def speak_text(self, text):
            used.append("fallback")
            return True

        def speak_text_strict_fish(self, text):
            used.append("fish")
            return False

    manager = OnboardingManager(state_manager=state, voice_manager=DummyVoice())
    assert await manager._speak("Hola") is False
    assert used == ["fish"]
    assert "Fish Audio" in manager.get_status()["last_error"]


def test_strict_fish_does_not_use_fallback():
    manager = VoiceManager.__new__(VoiceManager)
    fish = SimpleNamespace(sample_rate=24000)
    manager._tts_engines = {"fish_strict": fish}
    manager.config = SimpleNamespace(tts_provider="fish", private_mode=False)
    manager._last_tts_sample_rate = 16000
    manager.metrics = {"tts_ms_total": 0}
    manager._pick_tts = lambda: (_ for _ in ()).throw(
        AssertionError("Fallback chain is forbidden in guided Fish speech")
    )

    def broken(_text):
        raise TTSError("Fish sin conexión")

    fish.synthesize = broken
    with pytest.raises(TTSError, match="Fish sin conexión"):
        manager._synthesize_with_rate("hola", strict_fish=True)


@pytest.mark.asyncio
async def test_energetic_trim_cannot_change_failed_biometric_authorization(
    tmp_path, monkeypatch,
):
    """Aunque el recorte puntuara alto, NO relajar la identidad por ello."""
    state = OnboardingStateManager(tmp_path / "onboarding_state.json")
    state.set_user_info("Diego", "default")
    state.set_primary_speaker("speaker_default")
    manager = OnboardingManager(
        state_manager=state, audio_manager=object(),
        # Por muestra: la comprobación oficial falla, el recorte mejora.
        speaker_verifier=Verifier([False, True, False, True]),
    )
    sample_rate = 16000
    t = np.arange(sample_rate * 2, dtype=np.float32) / sample_rate
    utterance = (0.03 * np.sin(2 * np.pi * 210 * t)).astype(np.float32)
    sample = np.concatenate([
        np.zeros(sample_rate, dtype=np.float32),
        utterance,
        np.zeros(2 * sample_rate, dtype=np.float32),
    ])

    async def speak(_):
        return True

    async def capture(**_):
        return sample

    monkeypatch.setattr(manager, "_speak", speak)
    monkeypatch.setattr(manager, "_capture_audio_sample", capture)
    await manager._run_resistance_tests_step()
    results = state.state.test_results["resistance_tests"]
    assert results["sample_1"]["focused_similarity_diagnostic_only"] > .5
    assert results["sample_1"]["is_verified"] is False
    assert results["sample_2"]["is_verified"] is False
    assert "signal" in results["sample_1"]
    assert OnboardingStep.RESISTANCE_TESTS in state.state.failed_steps
    assert state.state.primary_speaker_id == "speaker_default"
