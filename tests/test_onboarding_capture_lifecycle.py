import asyncio
import threading
import time

import numpy as np
import pytest

from backend.voice.onboarding.manager import OnboardingManager
from backend.voice.onboarding.state import (
    OnboardingStateManager,
    OnboardingStatus,
    OnboardingStep,
)


class FakeInputDevice:
    index = 4
    name = "AVerMedia AM310"
    max_input_channels = 1
    stable_id = "avermedia-am310"


class FakeAudioManager:
    sample_rate = 16000

    def __init__(self, *, active=True, emit_audio=True):
        self.input_device = 4
        self.is_capturing = active
        self.emit_audio = emit_audio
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

    def add_capture_listener(self, listener):
        self.listeners.add(listener)
        if self.emit_audio:
            def feed():
                block = np.full(512, 0.05, dtype=np.float32)
                for _ in range(5):
                    time.sleep(0.005)
                    if listener in self.listeners:
                        listener(block, time.monotonic(), None)
            threading.Thread(target=feed, daemon=True).start()

    def remove_capture_listener(self, listener):
        self.listeners.discard(listener)


@pytest.mark.asyncio
async def test_capture_uses_shared_audio_stream_and_removes_listener(tmp_path):
    audio = FakeAudioManager(active=True)
    manager = OnboardingManager(
        audio_manager=audio,
        state_manager=OnboardingStateManager(state_file=tmp_path / "state.json"),
    )

    captured = await manager._capture_audio_sample(duration=0.1, sample_rate=16000)

    assert captured is not None
    assert captured.size == 1600
    assert np.sqrt(np.mean(captured ** 2)) > 0.002
    assert audio.started == 0
    assert audio.stopped == 0
    assert not audio.listeners


@pytest.mark.asyncio
async def test_capture_starts_and_stops_temporary_audio_stream(tmp_path):
    audio = FakeAudioManager(active=False)
    manager = OnboardingManager(
        audio_manager=audio,
        state_manager=OnboardingStateManager(state_file=tmp_path / "state.json"),
    )

    captured = await manager._capture_audio_sample(duration=0.1, sample_rate=16000)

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
    manager.state_manager = None
    manager._state_manager.begin_step(OnboardingStep.WELCOME)
    manager._is_running = True
    wakeup = threading.Event()
    manager._active_capture_wakeup = wakeup

    assert manager.cancel_onboarding() is True
    assert manager._cancel_event.is_set()
    assert wakeup.is_set()
    assert manager.state.status is OnboardingStatus.PAUSED
