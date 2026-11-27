"""Pruebas focalizadas del reconocimiento de nombre sin hardware ni TTS real."""
from __future__ import annotations

import asyncio
import queue
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np

from backend.voice.audio import AudioManager
from backend.voice.onboarding.manager import OnboardingManager
from backend.voice.onboarding.state import OnboardingStateManager, OnboardingStep


def _setup(tmp_path):
    states = OnboardingStateManager(tmp_path / "setup.json")
    manager = OnboardingManager(state_manager=states)
    manager._speak = AsyncMock()
    manager._wait_for_user_response = AsyncMock(return_value=True)
    return manager, states


def test_name_capture_starts_without_post_confirmation_tts(tmp_path):
    manager, states = _setup(tmp_path)
    audio = np.full(7 * 16000, 0.012, dtype=np.float32)
    manager._capture_audio_sample = AsyncMock(return_value=audio)
    manager._transcribe_audio = AsyncMock(return_value="Me llamo Diego")

    asyncio.run(manager._run_identity_step())

    # Only initial instructions before confirmation. No second voice line
    # saying "ahora di tu nombre" after the user starts speaking.
    assert manager._speak.await_count == 2
    manager._capture_audio_sample.assert_awaited_once_with(
        duration=7.0, sample_rate=16000,
    )
    assert manager._transcribe_audio.await_count == 1
    assert manager.get_status()["identity_capture"]["candidate"] == "Diego"
    assert states.state.user_name is None  # Require explicit confirmation.


def test_name_capture_failure_preserves_specific_microphone_error(tmp_path):
    manager, states = _setup(tmp_path)

    async def failed_capture(*args, **kwargs):
        manager._show_error(
            "No se pudo capturar desde el micrófono seleccionado: "
            "PortAudio -9996 (device=67)"
        )
        return None

    manager._capture_audio_sample = AsyncMock(side_effect=failed_capture)
    manager._transcribe_audio = AsyncMock()

    asyncio.run(manager._run_identity_step())

    assert "PortAudio -9996" in manager.get_status()["last_error"]
    assert OnboardingStep.IDENTITY in states.state.failed_steps
    manager._transcribe_audio.assert_not_awaited()
    assert "No pude capturar tu voz" not in manager.get_status()["last_error"]


def test_name_capture_reports_actual_pcm_level_if_signal_too_low(tmp_path):
    class ExistingCapture:
        input_device = 67
        sample_rate = 16000
        _stream = SimpleNamespace(active=True)

        def record_from_active_capture(self, duration):
            return np.zeros(int(duration * self.sample_rate), dtype=np.float32)

    manager = OnboardingManager(
        state_manager=OnboardingStateManager(tmp_path / "setup.json"),
        audio_manager=ExistingCapture(),
    )
    result = asyncio.run(manager._capture_audio_sample(duration=1.0))
    assert result is None
    info = manager.get_status()["capture_diagnostics"]
    assert info["source"] == "active_stream"
    assert info["rms"] == 0.0
    assert info["peak"] == 0.0
    assert info["error"] == "invalid_signal"
    assert "RMS 0.00000" in manager.get_status()["last_error"]


def test_name_capture_reports_pcm_callback_exception_without_silence():
    audio = AudioManager.__new__(AudioManager)
    audio._callback = lambda *args: (_ for _ in ()).throw(RuntimeError("callback failed"))
    audio._sample_tap = queue.Queue(maxsize=6)
    audio._capture_resampler = None
    audio._last_capture_callback_error = None
    audio._clipping_detected = False
    audio._clipping_count = 0
    audio._clipping_peak = 0.0

    block = np.full(512, 0.01, dtype=np.float32)
    audio._on_audio(block, len(block), None, None)

    np.testing.assert_array_equal(audio._sample_tap.get_nowait(), block)
    assert "callback failed" in audio._last_capture_callback_error


def test_name_capture_tap_accepts_active_stream_even_without_main_listener():
    audio = AudioManager.__new__(AudioManager)
    audio._callback = None
    audio._sample_tap = queue.Queue(maxsize=6)
    audio._capture_resampler = None
    audio._last_capture_callback_error = None
    audio._clipping_detected = False
    audio._clipping_count = 0
    audio._clipping_peak = 0.0

    block = np.full(512, 0.01, dtype=np.float32)
    audio._on_audio(block, len(block), None, None)
    np.testing.assert_array_equal(audio._sample_tap.get_nowait(), block)


def test_react_shows_capture_diagnostics_and_corrected_recording_instructions():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    react = (root / "frontend-next/src/Onboarding.tsx").read_text("utf-8")
    backend = (root / "backend/voice/onboarding/manager.py").read_text("utf-8")

    assert "capture_diagnostics" in react and "capture_diagnostics" in backend
    assert "Empezar grabación de nombre (7 s)" in react
    assert "Espere a que aparezca GRABANDO" in react
    assert "GRABANDO · DIGA SU NOMBRE AHORA" in react
