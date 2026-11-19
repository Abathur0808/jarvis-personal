"""Contrato seguro del onboarding React: estado persistente y omisiones explícitas.

No se usa micrófono, altavoces, claves de API ni calibraciones físicas.
"""

from __future__ import annotations

import asyncio
import json

from backend.voice.onboarding.manager import OnboardingManager
from backend.voice.onboarding.state import (
    OnboardingState,
    OnboardingStateManager,
    OnboardingStatus,
    OnboardingStep,
)


def test_skip_is_persistent_and_not_a_hardware_verification(tmp_path):
    state_path = tmp_path / "onboarding.json"
    states = OnboardingStateManager(state_path)
    states.start_onboarding()
    states.mark_step_completed(OnboardingStep.WELCOME)
    states.skip_step(OnboardingStep.BIOMETRIC_TRAINING)

    assert OnboardingStep.BIOMETRIC_TRAINING in states.state.skipped_steps
    assert OnboardingStep.BIOMETRIC_TRAINING in states.state.completed_steps
    assert OnboardingStep.BIOMETRIC_TRAINING not in states.state.failed_steps
    assert states.state.status is OnboardingStatus.IN_PROGRESS

    reopened = OnboardingStateManager(state_path)
    assert OnboardingStep.BIOMETRIC_TRAINING in reopened.state.skipped_steps
    assert OnboardingStep.BIOMETRIC_TRAINING in reopened.state.completed_steps
    assert reopened.state.progress_percent > 0
    data = json.loads(state_path.read_text())
    assert "biometric_training" in data["skipped_steps"]


def test_legacy_onboarding_state_without_skips_is_supported():
    previous = OnboardingState.from_dict({
        "status": "in_progress",
        "completed_steps": ["welcome"],
        "current_step": "identity",
    })
    assert previous.skipped_steps == set()
    assert previous.completed_steps == {OnboardingStep.WELCOME}


def test_reset_clears_skips_but_not_unrelated_files(tmp_path):
    state_path = tmp_path / "onboarding.json"
    existing_preferences = tmp_path / "voice_config.json"
    existing_preferences.write_text('{"tts_provider":"fish"}')
    states = OnboardingStateManager(state_path)
    states.start_onboarding()
    states.skip_step(OnboardingStep.ENVIRONMENTAL_CALIBRATION)
    states.reset_onboarding()

    assert states.state.status == OnboardingStatus.NOT_STARTED
    assert not states.state.skipped_steps
    assert existing_preferences.read_text() == '{"tts_provider":"fish"}'


def test_manager_exposes_instructions_without_starting_audio(tmp_path):
    states = OnboardingStateManager(tmp_path / "onboarding.json")
    manager = OnboardingManager(state_manager=states)
    manager._show_instruction("Por favor, confirme desde la pantalla.")
    assert manager.get_status()["instruction"].startswith("Por favor")
    assert manager.get_status()["waiting_for_user"] is False
    assert manager.get_status()["is_running"] is False

    async def simulated_welcome():
        manager._show_instruction("Bienvenido, señor.")
        states.update_step(OnboardingStep.WELCOME)
        states.mark_step_completed(OnboardingStep.WELCOME)

    manager._run_welcome_step = simulated_welcome
    result = asyncio.run(manager.run_single_step(OnboardingStep.WELCOME))
    assert result.success is True
    assert manager.get_status()["instruction"] == "Bienvenido, señor."
    assert manager.get_status()["is_running"] is False
    assert OnboardingStep.WELCOME in states.state.completed_steps
