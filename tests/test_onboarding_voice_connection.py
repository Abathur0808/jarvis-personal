"""Garantías de conexión real entre onboarding y el motor de conversación.

No se requiere hardware, credenciales de Fish, Whisper ni GPU.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.voice.onboarding.manager import OnboardingManager
from backend.voice.onboarding.state import OnboardingStateManager, OnboardingStep


@pytest.mark.asyncio
async def test_completing_onboarding_starts_real_voice_capture(tmp_path, monkeypatch):
    device = SimpleNamespace(_stream=None)
    started = []

    def start_voice():
        started.append(True)
        device._stream = SimpleNamespace(active=True)

    voice = SimpleNamespace(_audio=device, start=start_voice)
    manager = OnboardingManager(
        voice_manager=voice,
        state_manager=OnboardingStateManager(tmp_path / "onboarding.json"),
    )

    async def skip_speaking(_text):
        return None

    monkeypatch.setattr(manager, "_speak", skip_speaking)
    await manager._run_completion_step()

    assert started == [True]
    assert OnboardingStep.COMPLETION in manager.state.completed_steps
    assert OnboardingStep.COMPLETION not in manager.state.failed_steps


@pytest.mark.asyncio
async def test_onboarding_does_not_claim_success_without_microphone(tmp_path, monkeypatch):
    device = SimpleNamespace(_stream=None)
    voice = SimpleNamespace(_audio=device, start=lambda: None)
    manager = OnboardingManager(
        voice_manager=voice,
        state_manager=OnboardingStateManager(tmp_path / "onboarding.json"),
    )

    async def skip_speaking(_text):
        return None

    monkeypatch.setattr(manager, "_speak", skip_speaking)
    await manager._run_completion_step()

    assert OnboardingStep.COMPLETION not in manager.state.completed_steps
    assert OnboardingStep.COMPLETION in manager.state.failed_steps
    assert "capturando" in manager.get_status()["last_error"]


@pytest.mark.asyncio
async def test_onboarding_exposes_actual_open_errors(tmp_path):
    def fail_start():
        raise RuntimeError("could not open input")

    manager = OnboardingManager(
        voice_manager=SimpleNamespace(
            _audio=SimpleNamespace(_stream=None), start=fail_start
        ),
        state_manager=OnboardingStateManager(tmp_path / "onboarding.json"),
    )

    assert not await manager._restore_voice_state()
    assert "could not open input" in manager.get_status()["last_error"]


@pytest.mark.asyncio
async def test_missing_voice_engine_is_not_considered_onboarded(tmp_path):
    manager = OnboardingManager(
        state_manager=OnboardingStateManager(tmp_path / "onboarding.json"),
    )
    assert not await manager._restore_voice_state()
    assert "no disponible" in manager.get_status()["last_error"].lower()
