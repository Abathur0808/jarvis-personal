"""Regresiones para pruebas verificables del onboarding de voz."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest

from backend.voice.onboarding.manager import OnboardingManager
from backend.voice.onboarding.state import OnboardingStep, OnboardingStatus
from backend.voice.wake.detector import WhisperWakeDetector


def _audio_manager():
    return SimpleNamespace(input_device=7)


def test_audio_quality_accepts_normal_usb_microphone_levels():
    sr = 16000
    t = np.arange(sr, dtype=np.float32) / sr
    voice = (0.035 * np.sin(2 * np.pi * 180 * t)).astype(np.float32)

    assert OnboardingManager._validate_audio_quality(None, voice, sr) is True


def test_audio_quality_rejects_silence_non_finite_and_sustained_clipping():
    sr = 16000
    silence = np.zeros(sr, dtype=np.float32)
    invalid = np.full(sr, np.nan, dtype=np.float32)
    clipped = np.ones(sr, dtype=np.float32)

    assert OnboardingManager._validate_audio_quality(None, silence, sr) is False
    assert OnboardingManager._validate_audio_quality(None, invalid, sr) is False
    assert OnboardingManager._validate_audio_quality(None, clipped, sr) is False


@pytest.mark.asyncio
async def test_transcribe_audio_passes_sample_rate_without_executor_kwargs():
    class FakeSTT:
        def transcribe(self, audio, sample_rate=0):
            assert sample_rate == 16000
            return "Hola JARVIS"

    onboarding = OnboardingManager(stt_engine=FakeSTT())
    result = await onboarding._transcribe_audio(
        np.zeros(16000, dtype=np.float32),
        sample_rate=16000,
    )

    assert result == "Hola JARVIS"


@pytest.mark.asyncio
async def test_wake_word_test_uses_runtime_detector_and_negative_control():
    state_manager = MagicMock()
    state_manager.state = SimpleNamespace(user_id="test_user")
    voice_manager = SimpleNamespace(
        _wake=WhisperWakeDetector(),
        config=SimpleNamespace(wake_mode="whisper"),
    )
    onboarding = OnboardingManager(
        audio_manager=_audio_manager(),
        voice_manager=voice_manager,
        stt_engine=object(),
        state_manager=state_manager,
    )
    onboarding._speak = AsyncMock()
    onboarding._show_instruction = MagicMock()
    onboarding._update_progress = MagicMock()
    onboarding._capture_audio_sample = AsyncMock(
        return_value=np.full(56000, 0.03, dtype=np.float32)
    )
    onboarding._transcribe_audio = AsyncMock(side_effect=[
        "JARVIS",
        "Hola JARVIS",
        "Yarvis, necesito ayuda",
        "Oye jarvis",
        "Hoy tengo una reunión y necesito organizar mi agenda",
    ])

    await onboarding._run_wake_word_setup_step()

    result = state_manager.set_test_result.call_args.args[1]
    assert result["tests_passed"] is True
    assert result["detection_rate"] == 1.0
    assert result["false_positive"] is False
    assert len(result["attempts"]) == 5
    state_manager.mark_step_completed.assert_called_once_with(
        OnboardingStep.WAKE_WORD_SETUP
    )


@pytest.mark.asyncio
async def test_wake_word_does_not_pass_when_stt_or_runtime_detector_is_missing():
    state_manager = MagicMock()
    state_manager.state = SimpleNamespace(user_id="test_user")
    onboarding = OnboardingManager(
        audio_manager=_audio_manager(),
        voice_manager=SimpleNamespace(config=SimpleNamespace(wake_mode="whisper")),
        stt_engine=None,
        state_manager=state_manager,
    )
    onboarding._speak = AsyncMock()
    onboarding._show_instruction = MagicMock()
    onboarding._update_progress = MagicMock()

    await onboarding._run_wake_word_setup_step()

    result = state_manager.set_test_result.call_args.args[1]
    assert result["status"] == "UNAVAILABLE"
    assert result["tests_passed"] is False
    state_manager.mark_step_failed.assert_called_once_with(
        OnboardingStep.WAKE_WORD_SETUP
    )


@pytest.mark.asyncio
async def test_single_step_returns_failure_when_step_was_marked_failed():
    state = SimpleNamespace(
        status=OnboardingStatus.FAILED,
        failed_steps={OnboardingStep.WELCOME},
        completed_steps=set(),
        to_dict=lambda: {"failed_steps": ["welcome"]},
    )
    state_manager = MagicMock()
    state_manager.state = state
    onboarding = OnboardingManager(state_manager=state_manager)
    onboarding._run_welcome_step = AsyncMock()

    result = await onboarding.run_single_step(OnboardingStep.WELCOME)

    assert result.success is False
    assert result.error == "step_not_passed:welcome"


@pytest.mark.asyncio
async def test_full_onboarding_stops_after_first_failed_step():
    state = SimpleNamespace(
        status=OnboardingStatus.FAILED,
        failed_steps={OnboardingStep.IDENTITY},
        completed_steps={OnboardingStep.WELCOME},
        to_dict=lambda: {"failed_steps": ["identity"], "completed_steps": ["welcome"]},
    )
    state_manager = MagicMock()
    state_manager.state = state
    onboarding = OnboardingManager(state_manager=state_manager)
    onboarding._run_welcome_step = AsyncMock()
    onboarding._run_identity_step = AsyncMock()
    onboarding._run_microphone_setup_step = AsyncMock()

    result = await onboarding.start_onboarding()

    assert result.success is False
    assert result.error == "step_not_passed:identity"
    onboarding._run_welcome_step.assert_awaited_once()
    onboarding._run_identity_step.assert_awaited_once()
    onboarding._run_microphone_setup_step.assert_not_awaited()
    state_manager.fail_onboarding.assert_called_once()


def test_capture_resampler_converts_am310_native_48khz_to_pipeline_16khz():
    source_rate = 48000
    t = np.arange(source_rate, dtype=np.float32) / source_rate
    native_audio = (0.04 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)

    converted = OnboardingManager._resample_capture(
        native_audio,
        source_rate,
        16000,
    )

    assert converted.dtype == np.float32
    assert np.all(np.isfinite(converted))
    assert abs(converted.size - 16000) < 100
