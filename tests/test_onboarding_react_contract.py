"""Contrato del onboarding React ↔ backend, sin micrófonos ni TTS reales."""

import asyncio
from pathlib import Path

import numpy as np

from backend.voice.onboarding.manager import OnboardingManager
from backend.voice.onboarding.state import (
    OnboardingStateManager,
    OnboardingStatus,
    OnboardingStep,
)


def test_onboarding_progress_persists_without_audio(tmp_path):
    state_file = tmp_path / "onboarding_state.json"
    state = OnboardingStateManager(state_file)
    assert state.is_first_run()
    state.start_onboarding()
    state.mark_step_completed(OnboardingStep.WELCOME)

    resumed = OnboardingStateManager(state_file)
    assert resumed.state.status == OnboardingStatus.IN_PROGRESS
    assert OnboardingStep.WELCOME in resumed.state.completed_steps
    assert resumed.state.current_step == OnboardingStep.WELCOME


def test_onboarding_identity_confirmation_is_observable(tmp_path):
    manager = OnboardingManager(
        state_manager=OnboardingStateManager(tmp_path / "onboarding.json"),
    )

    async def run():
        task = asyncio.create_task(manager._wait_for_user_response(timeout=1.0))
        await asyncio.sleep(0.03)
        assert manager.get_status()["waiting_for_user"] is True
        manager.notify_user_response()
        assert await task is True
        assert manager.get_status()["waiting_for_user"] is False

    asyncio.run(run())


def test_onboarding_transcription_passes_sample_rate_as_keyword(tmp_path):
    class FakeSTT:
        def transcribe(self, data, *, sample_rate):
            assert sample_rate == 16000
            assert data.size == 16000
            return "Me llamo Diego"

    manager = OnboardingManager(
        state_manager=OnboardingStateManager(tmp_path / "onboarding.json"),
        stt_engine=FakeSTT(),
    )
    text = asyncio.run(
        manager._transcribe_audio(np.zeros(16000, dtype=np.float32))
    )
    assert text == "Me llamo Diego"


def test_react_frontend_retains_onboarding_entry_points():
    root = Path(__file__).resolve().parents[1]
    app = (root / "frontend-next/src/App.tsx").read_text(encoding="utf-8")
    welcome = (root / "frontend-next/src/Onboarding.tsx").read_text(encoding="utf-8")
    assert 'import Onboarding from "./Onboarding"' in app
    assert '"/onboarding/status"' in app
    assert "Abrir onboarding" in app
    assert '"/onboarding/begin"' in welcome
    assert '"/onboarding/finish"' in welcome
    assert '"/onboarding/user_response"' in welcome
    assert '"/onboarding/start"' not in welcome  # no auto-run of physical tests
