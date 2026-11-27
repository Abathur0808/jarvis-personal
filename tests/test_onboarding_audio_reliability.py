"""Regresiones del onboarding: audio nativo, silencio y orden seguro.

No abre micrófonos reales, no habla ni altera el perfil de Windows/Fish.
"""
from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np

from backend.voice.audio import AudioManager
from backend.voice.onboarding.manager import OnboardingManager
from backend.voice.onboarding.state import OnboardingStateManager, OnboardingStep


def test_first_real_step_is_microphone_before_identity():
    sequence = list(OnboardingStep)
    assert sequence[:4] == [
        OnboardingStep.WELCOME,
        OnboardingStep.MICROPHONE_SETUP,
        OnboardingStep.IDENTITY,
        OnboardingStep.BIOMETRIC_TRAINING,
    ]


def test_silence_is_valid_for_ambient_measurement(tmp_path):
    manager = OnboardingManager(state_manager=OnboardingStateManager(tmp_path / "state.json"))
    quiet = np.zeros(16000 * 3, dtype=np.float32)
    assert manager._validate_audio_quality(quiet, 16000, require_voice=False)
    assert not manager._validate_audio_quality(quiet, 16000, require_voice=True)
    human = np.ones(16000, dtype=np.float32) * 0.003
    assert manager._validate_audio_quality(human, 16000, require_voice=True)


def test_existing_audio_stream_can_feed_onboarding_without_second_stream():
    audio = AudioManager.__new__(AudioManager)
    audio.sample_rate = 16000
    audio._stream = SimpleNamespace(active=True)
    audio._sample_tap = None
    audio._sample_tap_lock = threading.Lock()

    def existing_audio_callback():
        while audio._sample_tap is None:
            time.sleep(.003)
        for _ in range(6):
            audio._send_capture_tap(np.full(512, .003, dtype=np.float32))
            time.sleep(.003)

    worker = threading.Thread(target=existing_audio_callback, daemon=True)
    worker.start()
    captured = audio.record_from_active_capture(.12)
    worker.join(timeout=2)
    assert captured.size == int(.12 * 16000)
    assert np.allclose(captured, .003)
    assert audio._sample_tap is None


def test_capture_reuses_active_stream_and_accepts_quiet_voice(tmp_path):
    class Audio:
        sample_rate = 16000
        _stream = SimpleNamespace(active=True)
        input_device = 17

        def record_from_active_capture(self, duration):
            return np.full(int(duration * 16000), .003, dtype=np.float32)

    manager = OnboardingManager(audio_manager=Audio(), state_manager=OnboardingStateManager(tmp_path / "state.json"))
    result = asyncio.run(manager._capture_audio_sample(duration=1.0))
    assert result is not None and result.size == 16000


def test_capture_native_samplerate_resamples_instead_of_forcing_16k(monkeypatch, tmp_path):
    import sounddevice

    seen = {}

    def record(n, *, samplerate, channels, dtype, device):
        seen.update(n=n, sr=samplerate, channels=channels, device=device)
        if samplerate == 16000:
            raise RuntimeError("Unsupported sample rate")
        return np.full((n, 1), .003, dtype=np.float32)

    monkeypatch.setattr(sounddevice, "rec", record)
    monkeypatch.setattr(sounddevice, "wait", lambda: None)

    class Audio:
        _stream = None
        input_device = 67
        _input_device_samplerate = staticmethod(lambda d: 48000)
        _resample = staticmethod(AudioManager._resample)

    manager = OnboardingManager(audio_manager=Audio(), state_manager=OnboardingStateManager(tmp_path / "state.json"))
    result = asyncio.run(manager._capture_audio_sample(duration=1, sample_rate=16000))
    assert result is not None
    assert result.size == 16000
    assert seen == {"n": 48000, "sr": 48000, "channels": 1, "device": 67}


def test_microphone_setup_does_not_select_first_device(tmp_path):
    selected = SimpleNamespace(
        index=67, name="AVerMedia AM310",
        max_input_channels=1, default_samplerate=48000,
        stable_id="Windows WASAPI|AVerMedia AM310",
    )
    first = SimpleNamespace(
        index=0, name="HDMI display",
        max_input_channels=1, default_samplerate=44100,
        stable_id="MME|HDMI display",
    )

    class Audio:
        input_device = 67
        output_device = 13
        list_devices = staticmethod(lambda: [first, selected])

        def set_devices(self, **kwargs):
            raise AssertionError("onboarding must never select a device implicitly")

    states = OnboardingStateManager(tmp_path / "state.json")
    manager = OnboardingManager(audio_manager=Audio(), state_manager=states)
    manager._speak = AsyncMock()
    manager._capture_audio_sample = AsyncMock(return_value=np.full(16000 * 3, .003, dtype=np.float32))
    asyncio.run(manager._run_microphone_setup_step())
    assert OnboardingStep.MICROPHONE_SETUP in states.state.completed_steps
    assert states.state.selected_input_device == selected.stable_id
    assert states.state.test_results["microphone_test"]["device_index"] == 67


def test_wake_word_is_transcribed_not_inferred_from_rms(tmp_path):
    states = OnboardingStateManager(tmp_path / "state.json")
    manager = OnboardingManager(
        state_manager=states, audio_manager=object(), stt_engine=object(),
        voice_manager=SimpleNamespace(config=SimpleNamespace(wake_mode="whisper")),
    )
    manager._speak = AsyncMock()
    manager._capture_audio_sample = AsyncMock(return_value=np.full(16000, .6, dtype=np.float32))
    manager._transcribe_audio = AsyncMock(side_effect=["Hola", "Mucho ruido"])
    asyncio.run(manager._run_wake_word_setup_step())
    assert OnboardingStep.WAKE_WORD_SETUP in states.state.failed_steps
    result = states.state.test_results["wake_word_setup"]
    assert result["successful_detections"] == 0
    assert result["wake_engine_verified"] is False

    manager._transcribe_audio = AsyncMock(side_effect=["Jarvis", "hola"])
    asyncio.run(manager._run_wake_word_setup_step())
    assert OnboardingStep.WAKE_WORD_SETUP in states.state.completed_steps
    assert not states.state.test_results["wake_word_setup"]["wake_engine_verified"]


def test_resistance_without_biometrics_is_skipped_honestly(tmp_path):
    states = OnboardingStateManager(tmp_path / "state.json")
    manager = OnboardingManager(state_manager=states)
    asyncio.run(manager._run_resistance_tests_step())
    assert OnboardingStep.RESISTANCE_TESTS in states.state.skipped_steps
    assert OnboardingStep.RESISTANCE_TESTS in states.state.completed_steps


def test_failed_step_returns_real_diagnostic_instead_of_success(tmp_path):
    states = OnboardingStateManager(tmp_path / "state.json")
    manager = OnboardingManager(state_manager=states)

    async def failing_microphone():
        states.mark_step_failed(OnboardingStep.MICROPHONE_SETUP)
        manager._show_error("No se puede abrir micrófono WASAPI 67")

    manager._run_microphone_setup_step = failing_microphone
    result = asyncio.run(manager.run_single_step(OnboardingStep.MICROPHONE_SETUP))
    assert result.success is False
    assert "WASAPI 67" in result.error


def test_device_selection_in_react_is_explicit():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    onboarding = (root / "frontend-next/src/Onboarding.tsx").read_text(encoding="utf-8")
    assert onboarding.index('{ id: "microphone_setup"') < onboarding.index('{ id: "identity"')
    assert '"/voice/devices"' in onboarding
    assert '"/voice/config", "POST", {input_device:micChoice}' in onboarding
    assert '"/onboarding/identity/text"' in onboarding
    assert "Aplicar elección" in onboarding


def test_onboarding_restores_original_16k_mono_capture_when_supported(monkeypatch, tmp_path):
    import sounddevice

    calls = []

    def record(n, *, samplerate, channels, dtype, device):
        calls.append((n, samplerate, channels, device))
        return np.full((n, channels), .006, dtype=np.float32)

    monkeypatch.setattr(sounddevice, "rec", record)
    monkeypatch.setattr(sounddevice, "wait", lambda: None)

    class Audio:
        _stream = None
        input_device = 67
        _input_device_samplerate = staticmethod(lambda _: 48000)
        _resample = staticmethod(AudioManager._resample)

    manager = OnboardingManager(
        audio_manager=Audio(),
        state_manager=OnboardingStateManager(tmp_path / "state.json")
    )
    audio = asyncio.run(manager._capture_audio_sample(duration=1.0))
    assert audio is not None and audio.size == 16000
    assert calls == [(16000, 16000, 1, 67)]
    assert manager.get_status()["capture_diagnostics"]["phase"] == "completed"


def test_voice_engine_uses_one_channel_for_mono_microphone(monkeypatch):
    import sounddevice
    created = []

    class FakeStream:
        def __init__(self, **kwargs):
            created.append(kwargs)
            self.active = False

        def start(self):
            self.active = True

        def stop(self):
            self.active = False

        def close(self):
            self.active = False

    monkeypatch.setattr(sounddevice, "query_devices",
                        lambda dev, kind: {"max_input_channels": 1})
    monkeypatch.setattr(sounddevice, "InputStream", FakeStream)

    audio = AudioManager.__new__(AudioManager)
    audio._stream = None
    audio._callback = None
    audio._lock = threading.Lock()
    audio._stereo_converter = SimpleNamespace(reset=lambda: None)
    audio.input_device = 67
    audio.sample_rate = 16000
    audio.block_size = 512
    audio.capture_sample_rate = None
    audio._capture_resampler = None
    audio._input_device_samplerate = lambda _: 48000

    audio.start_capture(lambda *args: None)
    try:
        assert len(created) == 1
        assert created[0]["channels"] == 1
        assert created[0]["samplerate"] == 48000
        assert audio._stream.active is True
    finally:
        audio.stop_capture()


def test_voice_engine_falls_back_once_if_stereo_stream_rejected(monkeypatch):
    import sounddevice
    created = []

    class FakeStream:
        def __init__(self, **kwargs):
            created.append(kwargs["channels"])
            if kwargs["channels"] == 2:
                raise RuntimeError("invalid channel count")
            self.active = False

        def start(self):
            self.active = True

        def stop(self):
            self.active = False

        def close(self):
            self.active = False

    monkeypatch.setattr(sounddevice, "query_devices",
                        lambda dev, kind: {"max_input_channels": 2})
    monkeypatch.setattr(sounddevice, "InputStream", FakeStream)

    audio = AudioManager.__new__(AudioManager)
    audio._stream = None
    audio._callback = None
    audio._lock = threading.Lock()
    audio._stereo_converter = SimpleNamespace(reset=lambda: None)
    audio.input_device = 67
    audio.sample_rate = 16000
    audio.block_size = 512
    audio.capture_sample_rate = None
    audio._capture_resampler = None
    audio._input_device_samplerate = lambda _: 48000

    audio.start_capture(lambda *args: None)
    try:
        assert created == [2, 1]
        assert audio._stream.active is True
    finally:
        audio.stop_capture()
