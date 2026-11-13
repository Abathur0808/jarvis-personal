"""Regresiones para la selección de micrófono durante el onboarding."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from backend.voice.onboarding.manager import OnboardingManager


def _device(index: int, name: str, stable_id: str):
    return SimpleNamespace(
        index=index,
        name=name,
        stable_id=stable_id,
        max_input_channels=1,
        default_samplerate=48000.0,
    )


def test_onboarding_keeps_configured_avermedia_instead_of_sound_mapper():
    configured = _device(
        67,
        "Micrófono (AVerMedia AM310 USB Microphone)",
        "Windows WASAPI|Micrófono (AVerMedia AM310 USB Microphone)",
    )
    sound_mapper = _device(
        0,
        "Asignador de sonido Microsoft - Input",
        "MME|Asignador de sonido Microsoft - Input",
    )
    voice_manager = SimpleNamespace(
        config=SimpleNamespace(
            input_device=67,
            input_device_id=configured.stable_id,
        )
    )
    audio_manager = SimpleNamespace(input_device=0)

    onboarding = OnboardingManager(
        audio_manager=audio_manager,
        voice_manager=voice_manager,
    )

    selected = onboarding._select_configured_input_device([sound_mapper, configured])

    assert selected is configured


def test_onboarding_prefers_physical_avermedia_when_no_device_is_configured():
    sound_mapper = _device(
        0,
        "Asignador de sonido Microsoft - Input",
        "MME|Asignador de sonido Microsoft - Input",
    )
    avermedia = _device(
        105,
        "Micrófono (AVerMedia AM310 USB Microphone)",
        "Windows WDM-KS|Micrófono (AVerMedia AM310 USB Microphone)",
    )
    onboarding = OnboardingManager(
        audio_manager=SimpleNamespace(input_device=None),
    )

    with patch(
        "backend.voice.onboarding.manager.AudioManager.default_input_device",
        return_value=0,
    ):
        selected = onboarding._select_configured_input_device([sound_mapper, avermedia])

    assert selected is avermedia
