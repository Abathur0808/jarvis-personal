"""Regresión: un conflicto cuDNN en Windows no debe matar el onboarding.

CuDNN puede abortar Python fuera de los bloques try/except de
FasterWhisperSTT. Estas pruebas cubren política STT y captura compartida.
No requieren CUDA, GPU, red, micrófono ni reproducciones.
"""
from __future__ import annotations

import queue
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from backend.voice.stt import whisper as stt_module
from backend.voice.stt.whisper import FasterWhisperSTT
from backend.voice.manager import VoiceManager
from backend.voice.onboarding.manager import OnboardingManager
from backend.voice.onboarding.state import OnboardingStateManager, OnboardingStep


def test_windows_auto_stt_does_not_probe_gpu_or_load_cudnn(monkeypatch):
    monkeypatch.setattr(
        stt_module, "os", SimpleNamespace(name="nt"),
    )

    def forbidden_cuda_probe():
        raise AssertionError("Unproven CUDA must not be probed in Windows auto")

    monkeypatch.setattr(stt_module, "cuda_available", forbidden_cuda_probe)
    engine = FasterWhisperSTT(model_size="small", device="auto")
    assert engine._resolve_device() == ("cpu", "int8")


def test_explicit_cuda_is_not_silently_disabled(monkeypatch):
    monkeypatch.setattr(stt_module, "os", SimpleNamespace(name="nt"))
    engine = FasterWhisperSTT(model_size="small", device="cuda")
    assert engine._resolve_device() == ("cuda", "float16")


def test_paused_voice_callback_keeps_mic_readable_but_skips_vad():
    voice = VoiceManager.__new__(VoiceManager)
    voice._mic_level = 0.0
    voice._onboarding_audio_pause = threading.Event()
    voice._onboarding_audio_pause.set()
    voice._vad = SimpleNamespace(process=lambda block: (_ for _ in ()).throw(
        AssertionError("VAD must not run during guided recording")
    ))
    # AudioManager capture tap is invoked before this callback; the
    # real microphone remains active and its buffers are still collected.
    voice._on_audio_block(np.ones(512, dtype=np.float32))
    assert voice._mic_level > 0


@pytest.mark.asyncio
async def test_biometric_step_restores_stt_even_when_step_fails(tmp_path, monkeypatch):
    store = OnboardingStateManager(tmp_path / "onboarding.json")
    store.set_user_info("Diego", "default")
    calls = []

    class FakeVoice:
        def pause_for_onboarding(self):
            calls.append("pause")

        def resume_after_onboarding(self):
            calls.append("resume")

    manager = OnboardingManager(state_manager=store, voice_manager=FakeVoice())

    async def fail():
        calls.append("train")
        manager._show_error("Error biométrico controlado")
        store.mark_step_failed(OnboardingStep.BIOMETRIC_TRAINING)

    monkeypatch.setattr(manager, "_run_biometric_training_step", fail)
    result = await manager.run_single_step(OnboardingStep.BIOMETRIC_TRAINING)
    assert not result.success
    assert calls == ["pause", "train", "resume"]
    assert manager.state.user_name == "Diego"
