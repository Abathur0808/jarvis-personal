"""Pruebas de integración del onboarding vocal: cinco frases, TTS y nombre.

El hardware/servicios reales NO se usan: se comprueba la secuencia exacta.
"""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from backend.voice.onboarding.manager import OnboardingManager
from backend.voice.onboarding.state import (
    OnboardingStateManager, OnboardingStep,
)
from backend.voice.manager import VoiceManager


def make_manager(tmp_path):
    state = OnboardingStateManager(tmp_path / "onboarding.json")
    state.set_user_info("Diego", "default")
    registered = []

    class FakeSpeakerVerifier:
        def register_speaker(self, *, speaker_id, audio_samples, sample_rate):
            registered.append((speaker_id, len(audio_samples), sample_rate))
            return SimpleNamespace(sample_count=len(audio_samples))

    manager = OnboardingManager(
        state_manager=state,
        speaker_verifier=FakeSpeakerVerifier(),
        speaker_profile_manager=SimpleNamespace(create_profile=lambda **kwargs: None),
        audio_manager=SimpleNamespace(),
    )
    return manager, registered


@pytest.mark.asyncio
async def test_five_phrases_are_spoken_before_each_capture(tmp_path, monkeypatch):
    manager, registered = make_manager(tmp_path)
    events = []

    async def speak(text):
        events.append(("speak", text))
        return True

    async def record(*, duration, sample_rate):
        events.append(("record", duration))
        return np.full(sample_rate, 0.004, dtype=np.float32)

    monkeypatch.setattr(manager, "_speak", speak)
    monkeypatch.setattr(manager, "_capture_audio_sample", record)
    await manager._run_biometric_training_step()

    assert len([x for x in events if x[0] == "record"]) == 5
    assert len([x for x in events if x[0] == "speak"]) == 7
    for i in range(5):
        # Introduction, then alternating phrase announcements and captures.
        assert events[1 + i * 2][0] == "speak"
        assert events[2 + i * 2][0] == "record"
        assert "Diego" in events[1 + i * 2][1]
    assert registered == [("speaker_default", 5, 16000)]
    assert OnboardingStep.BIOMETRIC_TRAINING in manager.state.completed_steps
    assert manager.get_status()["training_progress"]["phase"] == "completed"


@pytest.mark.asyncio
async def test_no_audio_playback_means_no_unannounced_recording(tmp_path, monkeypatch):
    manager, registered = make_manager(tmp_path)
    spoken = []
    recorded = []

    async def speak(text):
        spoken.append(text)
        if len(spoken) == 2:
            manager._show_error("fish-audio: HTTP 503")
            return False
        return True

    async def record(*, duration, sample_rate):
        recorded.append(duration)
        return np.ones(sample_rate, dtype=np.float32)

    monkeypatch.setattr(manager, "_speak", speak)
    monkeypatch.setattr(manager, "_capture_audio_sample", record)
    await manager._run_biometric_training_step()

    assert len(spoken) == 2
    assert recorded == []
    assert registered == []
    assert manager.state.user_name == "Diego"  # Identidad conservada.
    assert manager.get_status()["training_progress"]["phase"] == "error"
    assert "pronunciar" in manager.get_status()["last_error"]
    assert OnboardingStep.BIOMETRIC_TRAINING in manager.state.failed_steps


@pytest.mark.asyncio
async def test_failed_capture_is_explained_and_not_retried_silently(tmp_path, monkeypatch):
    manager, registered = make_manager(tmp_path)
    captures = []

    async def speak(_text):
        return True

    async def capture(*, duration, sample_rate):
        captures.append(duration)
        manager._show_error("Micrófono sin voz suficiente, RMS 0.0001")
        return None

    monkeypatch.setattr(manager, "_speak", speak)
    monkeypatch.setattr(manager, "_capture_audio_sample", capture)
    await manager._run_biometric_training_step()

    assert captures == [5.0]
    assert registered == []
    assert "RMS 0.0001" in manager.get_status()["last_error"]
    assert OnboardingStep.BIOMETRIC_TRAINING in manager.state.failed_steps


@pytest.mark.asyncio
async def test_recognized_name_is_spoken_as_proposal_without_becoming_identity(
    tmp_path, monkeypatch
):
    state = OnboardingStateManager(tmp_path / "onboarding.json")
    manager = OnboardingManager(state_manager=state)
    spoken = []

    async def speak(text):
        spoken.append(text)
        return True

    async def capture(*, duration, sample_rate):
        return np.full(sample_rate, 0.01, dtype=np.float32)

    async def transcribe(*args, **kwargs):
        return "Me llamo Diego"

    async def ready(*args, **kwargs):
        return True

    monkeypatch.setattr(manager, "_speak", speak)
    monkeypatch.setattr(manager, "_capture_audio_sample", capture)
    monkeypatch.setattr(manager, "_transcribe_audio", transcribe)
    monkeypatch.setattr(manager, "_wait_for_user_response", ready)

    await manager._run_identity_step()
    proposal = manager.state.test_results["identity_capture"]
    assert proposal["candidate"] == "Diego"
    assert proposal["confirmed"] is False
    assert manager.state.user_name is None
    assert OnboardingStep.IDENTITY not in manager.state.failed_steps
    assert any("Diego" in s for s in spoken)


def test_fish_is_primary_with_existing_backup_but_private_remains_strict():
    manager = VoiceManager.__new__(VoiceManager)
    fish_chain = object()
    fish_strict = object()
    manager._tts_engines = {"fish": fish_chain, "fish_strict": fish_strict}
    manager.config = SimpleNamespace(tts_provider="fish", private_mode=False)
    assert manager._pick_tts() is fish_chain
    manager.config.private_mode = True
    assert manager._pick_tts() is fish_strict
