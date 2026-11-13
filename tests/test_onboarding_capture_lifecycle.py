import asyncio
import json
from pathlib import Path
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from backend.voice.onboarding.manager import OnboardingCancelled, OnboardingManager, _evaluate_resistance_results
from backend.voice import audio as audio_module
from backend.voice.onboarding.state import (
    OnboardingStateManager,
    OnboardingStatus,
    OnboardingStep,
)
from backend.voice.state import VoiceState, VoiceStateManager
from backend.voice.speaker.verification import SpeakerVerifier
from backend.voice.speaker.profiles import SpeakerProfileManager


class FakeInputDevice:
    index = 4
    name = "AVerMedia AM310"
    max_input_channels = 1
    stable_id = "avermedia-am310"


class FakeAudioManager:
    sample_rate = 16000

    def __init__(self, *, active=True, emit_audio=True, signal=0.05):
        self.input_device = 4
        self.is_capturing = active
        self.emit_audio = emit_audio
        self.signal = signal
        self.listeners = set()
        self.started = 0
        self.stopped = 0

    def list_devices(self):
        return [FakeInputDevice()]

    def set_devices(self, *, input_device=None, output_device=None):
        if input_device is not None:
            self.input_device = input_device

    def start_capture(self, callback):
        self.started += 1
        self.is_capturing = True
        self.callback = callback

    def stop_capture(self):
        self.stopped += 1
        self.is_capturing = False
        self.callback = None

    def restart_capture(self):
        callback = self.callback
        if callback is None:
            return
        self.stop_capture()
        self.start_capture(callback)

    def add_capture_listener(self, listener):
        self.listeners.add(listener)
        if self.emit_audio:
            def feed():
                block = np.full(512, self.signal, dtype=np.float32)
                for _ in range(20):
                    time.sleep(0.005)
                    if listener in self.listeners:
                        listener(block, time.monotonic(), None)
            threading.Thread(target=feed, daemon=True).start()

    def remove_capture_listener(self, listener):
        self.listeners.discard(listener)


class FakeVoiceRuntime:
    def __init__(self, audio):
        self._audio = audio
        self.state = VoiceStateManager(VoiceState.STANDBY)
        self.config = SimpleNamespace(user_id="default", wake_mode="whisper")
        self.stopped = 0
        self.started = 0
        self._speak_cancel = threading.Event()

    def stop(self):
        self.stopped += 1
        self._speak_cancel.set()
        self._audio.stop_capture()
        self.state.set(VoiceState.DISABLED)

    def start(self):
        self.started += 1
        self._audio.start_capture(lambda *_args: None)
        self.state.set(VoiceState.STANDBY if self.config.wake_mode == "whisper" else VoiceState.LISTENING)

@pytest.mark.asyncio
async def test_capture_uses_shared_audio_stream_and_removes_listener(tmp_path):
    audio = FakeAudioManager(active=True)
    manager = OnboardingManager(
        audio_manager=audio,
        state_manager=OnboardingStateManager(state_file=tmp_path / "state.json"),
    )

    captured = await manager._capture_audio_sample(duration=0.5, sample_rate=16000)

    assert captured is not None
    assert captured.size == 8000
    assert np.sqrt(np.mean(captured ** 2)) > 0.002
    assert audio.started == 0
    assert audio.stopped == 0
    assert not audio.listeners
    status = manager.get_status()
    assert status["capture_active"] is False
    assert status["capture_progress"] == 1.0
    assert status["capture_level"] > 0.0


@pytest.mark.asyncio
async def test_capture_starts_and_stops_temporary_audio_stream(tmp_path):
    audio = FakeAudioManager(active=False)
    manager = OnboardingManager(
        audio_manager=audio,
        state_manager=OnboardingStateManager(state_file=tmp_path / "state.json"),
    )

    captured = await manager._capture_audio_sample(duration=0.5, sample_rate=16000)

    assert captured is not None
    assert audio.started == 1
    assert audio.stopped == 1
    assert not audio.listeners
    assert not audio.is_capturing


def test_single_step_retry_enters_in_progress_from_failed_state(tmp_path):
    state = OnboardingStateManager(state_file=tmp_path / "state.json")
    state.fail_onboarding()
    state.begin_step(OnboardingStep.WELCOME)

    assert state.state.status is OnboardingStatus.IN_PROGRESS
    assert state.state.current_step is OnboardingStep.WELCOME
    assert OnboardingStep.WELCOME not in state.state.failed_steps


def test_full_onboarding_can_restart_after_a_failed_attempt(tmp_path):
    state = OnboardingStateManager(state_file=tmp_path / "state.json")
    state.fail_onboarding()
    state.start_onboarding()

    assert state.state.status is OnboardingStatus.IN_PROGRESS
    assert state.state.current_step is OnboardingStep.WELCOME


def test_cancel_releases_an_active_capture_wait(tmp_path):
    audio = FakeAudioManager(active=True, emit_audio=False)
    manager = OnboardingManager(
        audio_manager=audio,
        state_manager=OnboardingStateManager(state_file=tmp_path / "state.json"),
    )
    manager._state_manager.begin_step(OnboardingStep.WELCOME)
    manager._is_running = True
    wakeup = threading.Event()
    manager._active_capture_wakeup = wakeup

    assert manager.cancel_onboarding() is True
    assert manager._cancel_event.is_set()
    assert wakeup.is_set()
    assert manager.state.status is OnboardingStatus.PAUSED


@pytest.mark.asyncio
async def test_onboarding_pauses_normal_voice_worker_and_restores_it(tmp_path):
    audio = FakeAudioManager(active=True)
    voice = FakeVoiceRuntime(audio)
    manager = OnboardingManager(
        audio_manager=audio,
        voice_manager=voice,
        state_manager=OnboardingStateManager(state_file=tmp_path / "state.json"),
    )

    await manager._suspend_voice_runtime()
    assert voice.stopped == 1
    assert voice.state.state is VoiceState.DISABLED
    assert audio.is_capturing is True

    sample = await manager._capture_audio_sample(duration=0.5, sample_rate=16000)
    assert sample is not None
    assert audio.started == 1
    assert audio.stopped == 1

    # La escucha normal solo se reactiva tras completar el onboarding.
    manager._state_manager.complete_onboarding()
    await manager._restore_voice_runtime()
    assert voice.started == 1
    assert voice.state.state is VoiceState.STANDBY
    assert audio.is_capturing is True
    assert manager._voice_paused_for_onboarding is False



def test_onboarding_state_round_trips_identity_through_atomic_persistence(tmp_path):
    state_file = tmp_path / "onboarding_state.json"
    manager = OnboardingStateManager(state_file=state_file)
    manager.state.user_name = "Diego"
    manager.state.user_id = "user_123"
    manager._save_state()

    restored = OnboardingStateManager(state_file=state_file)

    assert restored.state.user_name == "Diego"
    assert restored.state.user_id == "user_123"


def test_corrupt_onboarding_state_is_not_silently_reset(tmp_path):
    state_file = tmp_path / "onboarding_state.json"
    original = "{invalid onboarding state"
    state_file.write_text(original, encoding="utf-8")

    with pytest.raises(RuntimeError, match="archivo original se conserva"):
        OnboardingStateManager(state_file=state_file)

    assert state_file.read_text(encoding="utf-8") == original


def test_full_retry_preserves_identity_but_clears_partial_biometrics_and_results(tmp_path):
    state = OnboardingStateManager(state_file=tmp_path / "state.json")
    state.set_user_info("Diego", "user_old")
    state.set_devices(input_device="4", output_device="7")
    state.set_primary_speaker("speaker_old")
    state.add_registered_speaker("speaker_old")
    state.set_test_result("microphone_test", {"rms": 0.05})
    state.set_diagnostics({"overall_score": 0.9})
    state.mark_step_completed(OnboardingStep.IDENTITY)
    state.fail_onboarding()

    state.start_onboarding()

    # La identidad personal ya se guardó en ProfileStore y debe sobrevivir
    # a un reintento; los datos biométricos parciales sí se reconstruyen.
    assert state.state.user_name == "Diego"
    assert state.state.user_id == "user_old"
    assert state.state.primary_speaker_id is None
    assert state.state.registered_speakers == []
    assert state.state.test_results == {}
    assert state.state.diagnostics == {}
    assert state.state.completed_steps == set()
    assert state.state.selected_input_device == "4"
    assert state.state.selected_output_device == "7"


def test_step_progress_updates_global_progress_and_retry_resets_step(tmp_path):
    state = OnboardingStateManager(state_file=tmp_path / "state.json")
    state.begin_step(OnboardingStep.WELCOME)
    state.update_step_progress(50)
    assert 0 < state.state.progress_percent < 100

    state.mark_step_completed(OnboardingStep.WELCOME)
    state.begin_step(OnboardingStep.WELCOME)
    assert OnboardingStep.WELCOME not in state.state.completed_steps
    state.update_step_progress(25)
    assert state.state.progress_percent < (1 / len(OnboardingStep)) * 100


@pytest.mark.asyncio
async def test_manual_completion_step_marks_onboarding_completed(tmp_path):
    state = OnboardingStateManager(state_file=tmp_path / "state.json")
    manager = OnboardingManager(
        audio_manager=FakeAudioManager(active=False),
        state_manager=state,
    )

    async def complete_step():
        state.mark_step_completed(OnboardingStep.COMPLETION)

    manager._run_completion_step = complete_step
    result = await manager.run_single_step(OnboardingStep.COMPLETION)

    assert result.success is True
    assert manager.state.status is OnboardingStatus.COMPLETED


@pytest.mark.asyncio
async def test_ambient_calibration_accepts_silence_without_weakening_voice_gate(tmp_path):
    audio = FakeAudioManager(active=True, signal=0.0)
    manager = OnboardingManager(
        audio_manager=audio,
        state_manager=OnboardingStateManager(state_file=tmp_path / "state.json"),
    )

    ambient = await manager._capture_audio_sample(
        duration=0.5,
        sample_rate=16000,
        allow_silence=True,
    )
    assert ambient is not None
    assert np.max(np.abs(ambient)) == 0.0
    assert manager._validate_audio_quality(ambient, 16000, allow_silence=True) is True
    assert manager._validate_audio_quality(ambient, 16000) is False


@pytest.mark.asyncio
async def test_selected_microphone_restarts_exclusive_onboarding_stream(tmp_path):
    audio = FakeAudioManager(active=True)
    audio.callback = lambda *_args: None
    manager = OnboardingManager(
        audio_manager=audio,
        state_manager=OnboardingStateManager(state_file=tmp_path / "state.json"),
    )
    manager._onboarding_capture_stream_started = True
    original_starts = audio.started
    original_stops = audio.stopped

    await manager._restart_onboarding_capture_stream()

    assert audio.started == original_starts + 1
    assert audio.stopped == original_stops + 1
    assert audio.is_capturing is True


def test_audio_manager_opens_mono_input_with_one_channel(monkeypatch):
    class FakeStream:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.active = False

        def start(self):
            self.active = True

        def stop(self):
            self.active = False

        def close(self):
            self.active = False

    class FakeSoundDevice:
        default = SimpleNamespace(device=(4, 8))

        def __init__(self):
            self.stream = None

        def query_devices(self, index):
            return {
                "default_samplerate": 48000,
                "max_input_channels": 1,
            }

        def InputStream(self, **kwargs):
            self.stream = FakeStream(**kwargs)
            return self.stream

    fake_sd = FakeSoundDevice()
    monkeypatch.setattr(audio_module, "sd", fake_sd)
    manager = audio_module.AudioManager(input_device=4)

    manager.start_capture(lambda *_args: None)

    assert fake_sd.stream is not None
    assert fake_sd.stream.kwargs["channels"] == 1
    manager.close()


def test_audio_manager_capture_listener_survives_primary_callback_error(monkeypatch):
    class FakeSoundDevice:
        default = SimpleNamespace(device=(4, 8))

        def query_devices(self, index):
            return {
                "default_samplerate": 16000,
                "max_input_channels": 1,
            }

    monkeypatch.setattr(audio_module, "sd", FakeSoundDevice())
    manager = audio_module.AudioManager(input_device=4, sample_rate=16000)
    received = []
    manager._callback = lambda *_args: (_ for _ in ()).throw(RuntimeError("primary callback failed"))
    manager.add_capture_listener(lambda block, *_args: received.append(block.copy()))

    manager._on_audio(
        np.full((512, 1), 0.05, dtype=np.float32),
        512,
        None,
        None,
    )

    assert len(received) == 1
    assert received[0].shape == (512,)
    assert float(np.mean(received[0])) == pytest.approx(0.05)


def test_audio_manager_capture_listener_receives_blocks_without_primary_callback(monkeypatch):
    class FakeSoundDevice:
        default = SimpleNamespace(device=(4, 8))

        def query_devices(self, index):
            return {
                "default_samplerate": 16000,
                "max_input_channels": 1,
            }

    monkeypatch.setattr(audio_module, "sd", FakeSoundDevice())
    manager = audio_module.AudioManager(input_device=4, sample_rate=16000)
    received = []
    manager.add_capture_listener(lambda block, *_args: received.append(block.copy()))

    manager._on_audio(
        np.full((512, 1), 0.04, dtype=np.float32),
        512,
        None,
        None,
    )

    assert len(received) == 1
    assert float(np.mean(received[0])) == pytest.approx(0.04)





@pytest.mark.asyncio
async def test_active_capture_restarts_when_configured_microphone_differs(tmp_path):
    audio = FakeAudioManager(active=True)
    audio.callback = lambda *_args: None
    audio.input_device = 1
    manager = OnboardingManager(
        audio_manager=audio,
        state_manager=OnboardingStateManager(state_file=tmp_path / "state.json"),
    )

    captured = await manager._capture_audio_sample(duration=0.5, sample_rate=16000)

    assert captured is not None
    assert audio.input_device == 4
    assert audio.stopped == 1
    assert audio.started == 1
    assert audio.is_capturing is True
    assert not audio.listeners


@pytest.mark.asyncio
async def test_speech_aware_capture_stops_after_speech_and_trailing_silence(tmp_path):
    audio = FakeAudioManager(active=True, emit_audio=False)

    def add_listener(listener):
        audio.listeners.add(listener)

        def feed():
            speech = np.full(512, 0.05, dtype=np.float32)
            silence = np.zeros(512, dtype=np.float32)
            # 512/16000 s por bloque: simular ritmo real de 32 ms.
            for block in [speech] * 30 + [silence] * 22:
                time.sleep(0.032)
                if listener in audio.listeners:
                    listener(block, time.monotonic(), None)

        threading.Thread(target=feed, daemon=True).start()

    audio.add_capture_listener = add_listener
    manager = OnboardingManager(
        audio_manager=audio,
        state_manager=OnboardingStateManager(state_file=tmp_path / "state.json"),
    )

    captured = await manager._capture_audio_sample(
        duration=3.0,
        sample_rate=16000,
        speech_aware=True,
    )

    assert captured is not None
    assert 1.0 <= captured.size / 16000 < 3.0
    assert not audio.listeners


@pytest.mark.asyncio
async def test_speech_aware_capture_rejects_silence_without_waiting_for_full_phrase(tmp_path):
    audio = FakeAudioManager(active=True, emit_audio=False)

    def add_listener(listener):
        audio.listeners.add(listener)

        def feed():
            silence = np.zeros(512, dtype=np.float32)
            for _ in range(40):
                time.sleep(0.005)
                if listener in audio.listeners:
                    listener(silence, time.monotonic(), None)

        threading.Thread(target=feed, daemon=True).start()

    audio.add_capture_listener = add_listener
    manager = OnboardingManager(
        audio_manager=audio,
        state_manager=OnboardingStateManager(state_file=tmp_path / "state.json"),
    )

    captured = await manager._capture_audio_sample(
        duration=1.0,
        sample_rate=16000,
        speech_aware=True,
    )

    assert captured is None
    assert "No detecté voz" in manager._current_error
    assert not audio.listeners




def test_speaker_verifier_prepare_loads_model_without_extracting_embedding(monkeypatch):
    verifier = SpeakerVerifier.__new__(SpeakerVerifier)
    verifier._lock = threading.RLock()
    loaded = []
    monkeypatch.setattr(verifier, "_load_model", lambda: loaded.append(True))

    verifier.prepare()

    assert loaded == [True]




def test_speaker_registration_default_accepts_normalized_microphone_audio(tmp_path, monkeypatch):
    verifier = SpeakerVerifier.__new__(SpeakerVerifier)
    verifier._embeddings = {}
    verifier._model_cache_dir = tmp_path
    verifier._lock = threading.RLock()
    monkeypatch.setattr(
        verifier,
        "extract_embedding",
        lambda _audio, sample_rate=16000: np.array([1.0, 0.0], dtype=np.float32),
    )

    sample = np.full(16000, 0.02, dtype=np.float32)
    registered = verifier.register_speaker("speaker_test", [sample])

    assert registered.sample_count == 1
    stored = json.loads(
        (tmp_path / "embeddings.json").read_text(encoding="utf-8")
    )
    assert stored["speaker_test"]["sample_count"] == 1


def test_speaker_registration_rejects_clipped_or_invalid_audio(tmp_path, monkeypatch):
    verifier = SpeakerVerifier.__new__(SpeakerVerifier)
    verifier._embeddings = {}
    verifier._model_cache_dir = tmp_path
    verifier._lock = threading.RLock()
    monkeypatch.setattr(
        verifier,
        "extract_embedding",
        lambda *_args, **_kwargs: np.array([1.0, 0.0], dtype=np.float32),
    )

    with pytest.raises(ValueError, match="No valid audio samples"):
        verifier.register_speaker(
            "speaker_test",
            [np.ones(16000, dtype=np.float32)],
        )
    with pytest.raises(ValueError, match="sample_rate"):
        verifier.register_speaker(
            "speaker_test",
            [np.full(16000, 0.02, dtype=np.float32)],
            sample_rate=0,
        )


def test_corrupt_biometric_embedding_file_is_not_silently_treated_as_empty(tmp_path):
    path = tmp_path / "embeddings.json"
    original = "{invalid biometric json"
    path.write_text(original, encoding="utf-8")
    verifier = SpeakerVerifier.__new__(SpeakerVerifier)
    verifier._model_cache_dir = tmp_path
    verifier._embeddings = {}

    with pytest.raises(RuntimeError, match="archivo original se conserva"):
        verifier._load_embeddings()

    assert path.read_text(encoding="utf-8") == original


def test_speaker_profile_file_uses_atomic_json_and_round_trips(tmp_path):
    manager = SpeakerProfileManager(tmp_path)
    manager.create_profile("speaker_1", "Diego", is_primary=True)

    restored = SpeakerProfileManager(tmp_path)
    profile = restored.get_profile("speaker_1")

    assert profile is not None
    assert profile.name == "Diego"
    assert profile.is_primary is True


def test_corrupt_speaker_profile_file_is_not_silently_treated_as_empty(tmp_path):
    path = tmp_path / "profiles.json"
    original = "{invalid profile json"
    path.write_text(original, encoding="utf-8")

    with pytest.raises(RuntimeError, match="archivo original se conserva"):
        SpeakerProfileManager(tmp_path)

    assert path.read_text(encoding="utf-8") == original




@pytest.mark.asyncio
async def test_speech_aware_capture_accepts_weak_voice_that_matches_quality_floor(tmp_path):
    audio = FakeAudioManager(active=True, emit_audio=False)

    weak_voice = np.zeros(512, dtype=np.float32)
    weak_voice[:70] = 0.006
    assert float(np.sqrt(np.mean(np.square(weak_voice)))) < 0.0025
    assert float(np.sqrt(np.mean(np.square(weak_voice)))) >= 0.002
    assert float(np.max(np.abs(weak_voice))) >= 0.005

    def add_listener(listener):
        audio.listeners.add(listener)

        def feed():
            silence = np.zeros(512, dtype=np.float32)
            for block in [weak_voice] * 20 + [silence] * 22:
                time.sleep(0.032)
                if listener in audio.listeners:
                    listener(block, time.monotonic(), None)

        threading.Thread(target=feed, daemon=True).start()

    audio.add_capture_listener = add_listener
    manager = OnboardingManager(
        audio_manager=audio,
        state_manager=OnboardingStateManager(state_file=tmp_path / "state.json"),
    )

    captured = await manager._capture_audio_sample(
        duration=3.0,
        sample_rate=16000,
        speech_aware=True,
    )

    assert captured is not None
    assert captured.size / 16000 < 1.0
    assert not audio.listeners


def test_onboarding_biometric_registration_uses_same_rms_floor_as_capture():
    source = (
        Path(__file__).resolve().parents[1]
        / "backend/voice/onboarding/manager.py"
    ).read_text(encoding="utf-8")
    start = source.index("async def _run_biometric_training_step")
    end = source.index("async def _run_microphone_setup_step", start)
    step = source[start:end]

    assert "quality_threshold=0.002" in step
    assert "quality_threshold=0.005" not in step


def test_biometric_retry_model_warmup_happens_before_phrase_capture():
    source = (
        Path(__file__).resolve().parents[1]
        / "backend/voice/onboarding/manager.py"
    ).read_text(encoding="utf-8")
    start = source.index("async def _run_biometric_training_step")
    end = source.index("async def _run_microphone_setup_step", start)
    step = source[start:end]
    assert step.index("prepare_speaker()") < step.index("for i, phrase in enumerate(phrases)")


def test_resistance_scoring_accepts_expected_positive_and_negative_results():
    results = {
        "user_only": {"captured": True, "is_verified": True},
        "user_with_noise": {"captured": True, "is_verified": True},
        "different_voice": {"captured": True, "is_verified": False},
        "jarvis_speaking": {"captured": True, "is_verified": False},
    }

    passed, passed_count, success_rate = _evaluate_resistance_results(results)

    assert passed is True
    assert passed_count == 4
    assert success_rate == 1.0


def test_resistance_scoring_fails_closed_when_capture_is_missing():
    results = {
        "user_only": {"captured": True, "is_verified": True},
        "user_with_noise": {"captured": True, "is_verified": True},
        "different_voice": {"captured": True, "is_verified": False},
        "jarvis_speaking": {
            "captured": False,
            "is_verified": False,
            "error": "mic timeout",
        },
    }

    passed, passed_count, success_rate = _evaluate_resistance_results(results)

    assert passed is False
    assert passed_count == 3
    assert success_rate == 0.75


def test_resistance_scoring_rejects_external_voice_false_acceptance():
    results = {
        "user_only": {"captured": True, "is_verified": True},
        "user_with_noise": {"captured": True, "is_verified": True},
        "different_voice": {"captured": True, "is_verified": True},
        "jarvis_speaking": {"captured": True, "is_verified": False},
    }

    passed, passed_count, success_rate = _evaluate_resistance_results(results)

    assert passed is False
    assert passed_count == 3
    assert success_rate == 0.75


@pytest.mark.asyncio
async def test_onboarding_tts_preserves_disabled_voice_state(tmp_path):
    class FakeSpeechVoice:
        def __init__(self):
            self.state = VoiceStateManager(VoiceState.DISABLED)

        def speak_text(self, _text):
            self.state.set(VoiceState.SPEAKING)
            self.state.set(VoiceState.STANDBY)

    voice = FakeSpeechVoice()
    manager = OnboardingManager(
        voice_manager=voice,
        state_manager=OnboardingStateManager(state_file=tmp_path / "state.json"),
    )

    await manager._speak("Prueba de estado TTS")

    assert voice.state.state is VoiceState.DISABLED


@pytest.mark.asyncio
async def test_cancel_during_capture_removes_listener_and_closes_temporary_stream(tmp_path):
    audio = FakeAudioManager(active=False, emit_audio=False)
    state = OnboardingStateManager(state_file=tmp_path / "state.json")
    state.begin_step(OnboardingStep.BIOMETRIC_TRAINING)
    manager = OnboardingManager(audio_manager=audio, state_manager=state)
    manager._is_running = True

    capture_task = asyncio.create_task(
        manager._capture_audio_sample(duration=2.0, sample_rate=16000)
    )
    for _ in range(50):
        if manager._capture_active:
            break
        await asyncio.sleep(0.01)

    assert manager._capture_active is True
    assert len(audio.listeners) == 1
    assert manager.cancel_onboarding() is True

    with pytest.raises(OnboardingCancelled):
        await capture_task

    assert manager._capture_active is False
    assert not audio.listeners
    assert audio.is_capturing is False


def test_biometric_and_microphone_steps_propagate_explicit_cancellation():
    manager = (
        Path(__file__).resolve().parents[1]
        / "backend/voice/onboarding/manager.py"
    ).read_text(encoding="utf-8")

    biometric_start = manager.index("async def _run_biometric_training_step")
    microphone_start = manager.index("async def _run_microphone_setup_step", biometric_start)
    biometric = manager[biometric_start:microphone_start]
    microphone_end = manager.index("async def _run_environmental_calibration_step", microphone_start)
    microphone = manager[microphone_start:microphone_end]

    assert "except OnboardingCancelled:" in biometric
    assert "except OnboardingCancelled:" in microphone


def test_audio_manager_reopens_inactive_stale_input_stream(monkeypatch):
    class FakeStream:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.active = False
            self.stopped = 0
            self.closed = 0

        def start(self):
            self.active = True

        def stop(self):
            self.stopped += 1
            self.active = False

        def close(self):
            self.closed += 1
            self.active = False

    class FakeSoundDevice:
        default = SimpleNamespace(device=(4, 8))

        def __init__(self):
            self.streams = []

        def query_devices(self, index):
            return {
                "default_samplerate": 16000,
                "max_input_channels": 1,
            }

        def InputStream(self, **kwargs):
            stream = FakeStream(**kwargs)
            self.streams.append(stream)
            return stream

    fake_sd = FakeSoundDevice()
    monkeypatch.setattr(audio_module, "sd", fake_sd)
    manager = audio_module.AudioManager(input_device=4, sample_rate=16000)
    callback = lambda *_args: None

    manager.start_capture(callback)
    first_stream = fake_sd.streams[0]
    assert manager.is_capturing is True

    # Simula un cierre inesperado de PortAudio: el objeto permanece asignado,
    # pero la captura real ya no está activa.
    first_stream.active = False
    assert manager.is_capturing is False

    manager.start_capture(callback)

    assert len(fake_sd.streams) == 2
    assert first_stream.stopped == 1
    assert first_stream.closed == 1
    assert manager._stream is fake_sd.streams[1]
    assert manager.is_capturing is True
    manager.close()


@pytest.mark.asyncio
async def test_recovered_onboarding_stream_stays_open_until_runtime_restore(tmp_path):
    audio = FakeAudioManager(active=False)
    state = OnboardingStateManager(state_file=tmp_path / "state.json")
    manager = OnboardingManager(audio_manager=audio, state_manager=state)
    manager._onboarding_capture_stream_started = True

    captured = await manager._capture_audio_sample(duration=0.5, sample_rate=16000)

    assert captured is not None
    assert audio.started == 1
    assert audio.stopped == 0
    assert audio.is_capturing is True
    assert manager._onboarding_capture_stream_started is True


@pytest.mark.asyncio
async def test_completion_restores_speaker_verification_as_required(tmp_path):
    class VerificationVoice:
        def __init__(self):
            self.config = SimpleNamespace(user_id="alice", wake_mode="whisper")
            self.state = VoiceStateManager(VoiceState.DISABLED)
            self.required = None

        def configure_speaker_verification(self, verifier, profiles, *, required):
            self.required = required

    state = OnboardingStateManager(state_file=tmp_path / "state.json")
    voice = VerificationVoice()
    manager = OnboardingManager(
        voice_manager=voice,
        state_manager=state,
        speaker_verifier=object(),
        speaker_profile_manager=object(),
    )

    async def complete_step():
        state.mark_step_completed(OnboardingStep.COMPLETION)

    manager._run_completion_step = complete_step
    result = await manager.run_single_step(OnboardingStep.COMPLETION)

    assert result.success is True
    assert state.state.status is OnboardingStatus.COMPLETED
    assert voice.required is True


@pytest.mark.asyncio
async def test_cancelled_onboarding_does_not_restart_unverified_voice(tmp_path):
    audio = FakeAudioManager(active=True)
    voice = FakeVoiceRuntime(audio)
    state = OnboardingStateManager(state_file=tmp_path / "state.json")
    manager = OnboardingManager(
        audio_manager=audio,
        voice_manager=voice,
        state_manager=state,
    )

    await manager._suspend_voice_runtime()
    state.pause_onboarding()
    await manager._restore_voice_runtime()

    assert voice.started == 0
    assert voice.state.state is VoiceState.DISABLED
    assert manager._voice_paused_for_onboarding is False
